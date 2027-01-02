import pytest


@pytest.fixture(autouse=True)
def allow_vless_username(monkeypatch, tmp_path):
    from services.awg import client_manager as cm
    from services.awg import config_manager

    conf = tmp_path / "awg0.conf"
    conf.write_text(
        "[Interface]\n"
        "PrivateKey = REAL_PRIVATE_KEY\n"
        "Address = 10.66.66.1/24\n"
        "ListenPort = 58352\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(cm, "is_username_unique_vless", lambda username: True)
    monkeypatch.setattr(cm, "AWG_CONF", conf)
    monkeypatch.setattr(config_manager, "AWG_CONF", conf)
    monkeypatch.setattr(cm.shutil, "which", lambda name: "/usr/bin/awg")
    monkeypatch.setattr(cm, "get_awg_readiness", lambda config: (True, []))

    def valid_client_config(username):
        registry = cm.load_awg_registry()
        record = registry.get(username, {}) if isinstance(registry, dict) else {}
        address = (
            record.get("ip", "10.66.66.10")
            if isinstance(record, dict)
            else "10.66.66.10"
        )
        return (
            "[Interface]\n"
            "PrivateKey = CLIENT_PRIVATE_KEY\n"
            f"Address = {address}/24\n"
            "Jc = 5\nJmin = 10\nJmax = 50\n"
            "S1 = 1\nS2 = 2\nS3 = 3\nS4 = 4\n"
            "H1 = 5\nH2 = 6\nH3 = 7\nH4 = 8\n"
            "[Peer]\n"
            "PublicKey = SERVER_PUBLIC_KEY\n"
            "Endpoint = vpn.example:58352\n"
            "AllowedIPs = 0.0.0.0/0, ::/0\n"
        )

    monkeypatch.setattr(cm, "awg_get_config", valid_client_config)

    journal = {"record": None}

    def prepare_journal(username, public_key, ip, previous_config, previous_registry):
        record = {
            "operation_id": "f" * 32,
            "username": username,
            "public_key": public_key,
            "ip": ip,
            "config": previous_config,
            "registry": previous_registry,
            "phase": "prepared",
        }
        journal["record"] = record
        return record

    def set_journal_phase(operation_id, phase):
        assert journal["record"]["operation_id"] == operation_id
        journal["record"]["phase"] = phase

    def clear_journal(operation_id):
        assert journal["record"]["operation_id"] == operation_id
        assert journal["record"]["phase"] in {"committed", "rolled_back"}
        journal["record"] = None

    def remove_runtime(public_key):
        result = cm.subprocess.run(
            ["awg", "set", "awg0", "peer", public_key, "remove"],
            capture_output=True,
            text=True,
        )
        if getattr(result, "returncode", 0) != 0:
            raise RuntimeError(
                getattr(result, "stderr", "") or "runtime rollback failed"
            )

    monkeypatch.setattr(cm, "prepare_awg_mutation", prepare_journal)
    monkeypatch.setattr(cm, "set_awg_mutation_phase", set_journal_phase)
    monkeypatch.setattr(cm, "clear_pending_awg_mutation", clear_journal)
    monkeypatch.setattr(cm, "remove_awg_runtime_peer", remove_runtime)


def test_awg_add_user_not_ready(monkeypatch):
    from services.awg import client_manager as cm

    registry = {}
    calls = []

    monkeypatch.setattr(cm, "is_username_unique_awg", lambda username: True)
    monkeypatch.setattr(
        cm,
        "get_awg_readiness",
        lambda config: (
            False,
            [
                "PrivateKey содержит шаблонное значение",
                "не указан ListenPort",
            ],
        ),
    )
    monkeypatch.setattr(cm, "load_awg_registry", lambda: registry)
    monkeypatch.setattr(cm, "save_awg_registry", lambda data: registry.update(data))

    def fake_run(*args, **kwargs):
        calls.append(args[0])
        raise AssertionError("AWG command must not run")

    monkeypatch.setattr(cm.subprocess, "run", fake_run)

    native_result = cm.awg_add_user("testuser")

    assert native_result.success is False
    assert "Конфигурация AWG не готова" in native_result.message
    assert "PrivateKey содержит шаблонное значение" in native_result.message
    assert "не указан ListenPort" in native_result.message
    assert "Настройте awg0.conf" in native_result.message
    assert registry == {}
    assert calls == []


def test_awg_add_user_rejects_invalid_username_before_side_effects(monkeypatch):
    from services.awg import client_manager as cm

    def unexpected_command(*args, **kwargs):
        raise AssertionError("AWG commands must not run for an invalid username")

    monkeypatch.setattr(cm.subprocess, "run", unexpected_command)

    native_result = cm.awg_add_user("alice\n[Peer]")

    assert native_result.success is False
    assert "Некорректное имя клиента" in native_result.message


def test_awg_config_helpers_reject_invalid_names(monkeypatch):
    from services.awg import config_manager

    def unexpected_write(*args, **kwargs):
        raise AssertionError("Invalid names must be rejected before config writes")

    monkeypatch.setattr(config_manager, "load_awg_config", unexpected_write)

    with pytest.raises(ValueError, match="Некорректное имя клиента AWG"):
        config_manager.add_peer_to_config("alice\n[Peer]", "PUBLIC_KEY", "10.66.66.8")

    assert config_manager.rename_peer_in_config("alice", "bad/name") is False


def test_awg_add_user_success(monkeypatch):
    from services.awg import client_manager as cm

    registry = {}

    monkeypatch.setattr(cm, "is_username_unique_awg", lambda username: True)

    def fake_run(*args, **kwargs):
        class Result:
            stdout = "KEY123\n"

        return Result()

    monkeypatch.setattr(cm.subprocess, "run", fake_run)

    monkeypatch.setattr(cm, "find_free_awg_ip", lambda: "10.66.66.10")

    monkeypatch.setattr(cm, "load_awg_registry", lambda: registry)

    monkeypatch.setattr(cm, "save_awg_registry", lambda data: registry.update(data))

    monkeypatch.setattr(cm, "add_peer_to_config", lambda *args: None)

    native_result = cm.awg_add_user("testuser")

    assert native_result.success is True
    assert native_result.data.assigned_address == "10.66.66.10"
    assert "testuser" in registry
    assert registry["testuser"]["ip"] == "10.66.66.10"



def test_awg_add_user_config_export_failure_rolls_back_before_commit(monkeypatch):
    from services.awg import client_manager as cm

    registry = {}
    monkeypatch.setattr(cm, "is_username_unique_awg", lambda _username: True)
    monkeypatch.setattr(cm, "find_free_awg_ip", lambda: "10.66.66.10")
    monkeypatch.setattr(cm, "load_awg_registry", lambda: registry)

    def save_registry(data):
        registry.clear()
        registry.update(data)

    monkeypatch.setattr(cm, "save_awg_registry", save_registry)
    monkeypatch.setattr(cm, "add_peer_to_config", lambda *_args: None)
    monkeypatch.setattr(cm, "save_awg_config", lambda _config: None)
    monkeypatch.setattr(cm, "awg_get_config", lambda _username: None)

    calls = []

    def fake_run(args, **kwargs):
        calls.append(args)

        class Result:
            returncode = 0
            stderr = ""
            stdout = "PRIVKEY" if args == ["awg", "genkey"] else "PUBKEY"

        return Result()

    monkeypatch.setattr(cm.subprocess, "run", fake_run)

    native_result = cm.awg_add_user("testuser")

    assert native_result.success is False
    assert "конфигурацию клиента AWG" in native_result.message
    assert registry == {}
    assert calls[-1] == ["awg", "set", "awg0", "peer", "PUBKEY", "remove"]



def test_awg_add_user_rejects_nonempty_invalid_snapshot_before_commit(monkeypatch):
    from services.awg import client_manager as cm

    registry = {}
    calls = []
    monkeypatch.setattr(cm, "is_username_unique_awg", lambda _username: True)
    monkeypatch.setattr(cm, "find_free_awg_ip", lambda: "10.66.66.10")
    monkeypatch.setattr(cm, "load_awg_registry", lambda: registry)

    def save_registry(data):
        registry.clear()
        registry.update(data)

    monkeypatch.setattr(cm, "save_awg_registry", save_registry)
    monkeypatch.setattr(cm, "add_peer_to_config", lambda *_args: None)
    monkeypatch.setattr(cm, "save_awg_config", lambda _config: None)
    monkeypatch.setattr(
        cm,
        "awg_get_config",
        lambda _username: (
            "[Interface]\n"
            "PrivateKey = CLIENT_PRIVATE_KEY\n"
            "Address = 10.66.66.10/24\n"
            "Jc = 5\nJmin = 10\nJmax = 50\n"
            "S1 = 1\nS2 = 2\nS3 = 3\nS4 = 4\n"
            "H1 = 5\nH2 = 6\nH3 = 7\nH4 = 8\n"
            "[Peer]\n"
            "PublicKey = SERVER_PUBLIC_KEY\n"
            "Endpoint = :58352\n"
            "AllowedIPs = 0.0.0.0/0, ::/0\n"
        ),
    )

    def fake_run(args, **kwargs):
        calls.append(args)

        class Result:
            returncode = 0
            stderr = ""
            stdout = "PRIVKEY" if args == ["awg", "genkey"] else "PUBKEY"

        return Result()

    monkeypatch.setattr(cm.subprocess, "run", fake_run)

    native_result = cm.awg_add_user("testuser")

    assert native_result.success is False
    assert "invalid Endpoint" in native_result.message
    assert registry == {}
    assert calls[-1] == ["awg", "set", "awg0", "peer", "PUBKEY", "remove"]


def test_awg_add_user_runtime_failure_rolls_back_registry(monkeypatch):
    from services.awg import client_manager as cm

    registry = {}

    monkeypatch.setattr(cm, "is_username_unique_awg", lambda username: True)

    monkeypatch.setattr(cm, "find_free_awg_ip", lambda: "10.66.66.10")

    monkeypatch.setattr(cm, "load_awg_registry", lambda: registry)

    monkeypatch.setattr(cm, "save_awg_registry", lambda data: registry.update(data))

    def fake_run(args, **kwargs):
        class Result:
            stdout = "KEY123\n"
            returncode = 1 if "allowed-ips" in args else 0
            stderr = "runtime failure" if returncode else ""

        return Result()

    monkeypatch.setattr(cm.subprocess, "run", fake_run)

    native_result = cm.awg_add_user("testuser")

    assert native_result.success is False
    assert "Ошибка AWG runtime" in native_result.message
    assert "testuser" not in registry


def test_awg_add_user_config_failure_does_not_leave_partial_state(monkeypatch):
    from services.awg import client_manager as cm

    registry = {}

    monkeypatch.setattr(
        cm,
        "is_username_unique_awg",
        lambda username: True,
    )

    monkeypatch.setattr(
        cm,
        "find_free_awg_ip",
        lambda: "10.66.66.10",
    )

    monkeypatch.setattr(
        cm,
        "load_awg_registry",
        lambda: registry,
    )

    monkeypatch.setattr(
        cm,
        "save_awg_registry",
        lambda data: registry.update(data),
    )

    calls = []

    class Result:
        stdout = "KEY123\\n"
        returncode = 0
        stderr = ""

    def fake_run(*args, **kwargs):
        calls.append(args[0])
        return Result()

    monkeypatch.setattr(
        cm.subprocess,
        "run",
        fake_run,
    )

    def fail_add_peer(*args):
        raise RuntimeError("config write failure")

    monkeypatch.setattr(
        cm,
        "add_peer_to_config",
        fail_add_peer,
    )

    native_result = cm.awg_add_user("testuser")

    assert native_result.success is False
    assert "Ошибка AWG" in native_result.message
    assert "testuser" not in registry
    assert calls[-1] == [
        "awg",
        "set",
        "awg0",
        "peer",
        "KEY123\\n",
        "remove",
    ]


def test_awg_add_user_duplicate(monkeypatch):
    from services.awg import client_manager as cm

    monkeypatch.setattr(cm, "is_username_unique_awg", lambda username: False)

    native_result = cm.awg_add_user("testuser")

    assert native_result.success is False
    assert "Уже существует" in native_result.message


def test_awg_add_user_without_free_ip(monkeypatch):
    from services.awg import client_manager as cm

    monkeypatch.setattr(cm, "is_username_unique_awg", lambda username: True)

    monkeypatch.setattr(cm, "find_free_awg_ip", lambda: None)

    def fake_run(*args, **kwargs):
        class Result:
            stdout = "KEY\n"

        return Result()

    monkeypatch.setattr(cm.subprocess, "run", fake_run)

    native_result = cm.awg_add_user("testuser")

    assert native_result.success is False
    assert "Нет свободных IP" in native_result.message


def test_awg_del_user_success(monkeypatch):
    from services.awg import client_manager as cm

    registry = {"user1": {"pubkey": "PUB123", "ip": "10.66.66.10"}}

    monkeypatch.setattr(cm, "load_awg_registry", lambda: registry)

    def save_registry(data):
        registry.clear()
        registry.update(data)

    monkeypatch.setattr(cm, "save_awg_registry", save_registry)

    monkeypatch.setattr(cm.subprocess, "run", lambda *args, **kwargs: None)

    monkeypatch.setattr(cm, "remove_peer_from_config", lambda pub: True)

    native_result = cm.awg_del_user("USER1")

    assert native_result.success is True
    assert native_result.message == "Удалён"
    assert registry == {}


def test_awg_del_user_runtime_failure_keeps_registry(monkeypatch):
    from services.awg import client_manager as cm

    registry = {
        "user1": {
            "pubkey": "PUB123",
            "ip": "10.66.66.10",
        }
    }

    monkeypatch.setattr(
        cm,
        "load_awg_registry",
        lambda: registry,
    )

    monkeypatch.setattr(
        cm,
        "save_awg_registry",
        lambda data: registry.update(data),
    )

    class Result:
        returncode = 1
        stderr = "runtime delete failure"

    monkeypatch.setattr(
        cm.subprocess,
        "run",
        lambda *args, **kwargs: Result(),
    )

    native_result = cm.awg_del_user("user1")

    assert native_result.success is False
    assert "Ошибка AWG runtime" in native_result.message
    assert "user1" in registry
    assert registry["user1"]["pubkey"] == "PUB123"


def test_awg_del_user_config_failure_keeps_registry(monkeypatch):
    from services.awg import client_manager as cm

    registry = {
        "user1": {
            "pubkey": "PUB123",
            "ip": "10.66.66.10",
        }
    }

    monkeypatch.setattr(
        cm,
        "load_awg_registry",
        lambda: registry,
    )

    monkeypatch.setattr(
        cm,
        "save_awg_registry",
        lambda data: registry.update(data),
    )

    class Result:
        returncode = 0
        stderr = ""

    monkeypatch.setattr(
        cm.subprocess,
        "run",
        lambda *args, **kwargs: Result(),
    )

    monkeypatch.setattr(
        cm,
        "remove_peer_from_config",
        lambda pub: False,
    )

    native_result = cm.awg_del_user("user1")

    assert native_result.success is False
    assert "awg0.conf" in native_result.message
    assert "user1" in registry
    assert registry["user1"]["pubkey"] == "PUB123"


def test_awg_del_user_config_failure_restores_runtime_peer(monkeypatch):
    from services.awg import client_manager as cm

    registry = {
        "user1": {
            "pubkey": "PUB123",
            "ip": "10.66.66.10",
        }
    }
    calls = []

    monkeypatch.setattr(cm, "load_awg_registry", lambda: registry)
    monkeypatch.setattr(
        cm,
        "save_awg_registry",
        lambda data: registry.update(data),
    )

    class Result:
        returncode = 0
        stderr = ""

    def fake_run(cmd, *args, **kwargs):
        calls.append(cmd)
        return Result()

    monkeypatch.setattr(cm.subprocess, "run", fake_run)
    monkeypatch.setattr(cm, "remove_peer_from_config", lambda pub: False)

    native_result = cm.awg_del_user("user1")

    assert native_result.success is False
    assert "awg0.conf" in native_result.message
    assert calls == [
        ["awg", "set", "awg0", "peer", "PUB123", "remove"],
        ["awg", "set", "awg0", "peer", "PUB123", "allowed-ips", "10.66.66.10/32"],
    ]


def test_awg_del_user_logs_failed_runtime_rollback(monkeypatch):
    from services.awg import client_manager as cm

    registry = {
        "user1": {
            "pubkey": "PUB123",
            "ip": "10.66.66.10",
        }
    }
    commands = []
    errors = []

    monkeypatch.setattr(cm, "load_awg_registry", lambda: registry)
    monkeypatch.setattr(cm, "save_awg_registry", lambda data: registry.update(data))
    monkeypatch.setattr(cm, "remove_peer_from_config", lambda pub: False)

    class Result:
        def __init__(self, returncode, stderr=""):
            self.returncode = returncode
            self.stderr = stderr

    def fake_run(cmd, *args, **kwargs):
        commands.append(cmd)
        if "remove" in cmd:
            return Result(0)
        return Result(1, "rollback failed")

    monkeypatch.setattr(cm.subprocess, "run", fake_run)
    monkeypatch.setattr(
        cm.logger,
        "error",
        lambda message, *args: errors.append((message, args)),
    )

    native_result = cm.awg_del_user("user1")

    assert native_result.success is False
    assert "awg0.conf" in native_result.message
    assert commands[0][-1] == "remove"
    assert commands[1][-1] == "10.66.66.10/32"
    assert errors
    assert any(
        message == "awg.config.delete_failed | username=%s | reason=%s"
        and args == ("user1", "peer_not_removed")
        for message, args in errors
    )
    assert any(
        message == "awg.runtime.rollback_failed | username=%s | error=%s"
        and args == ("user1", "rollback failed")
        for message, args in errors
    )


def test_awg_del_user_missing(monkeypatch):
    from services.awg import client_manager as cm

    monkeypatch.setattr(cm, "load_awg_registry", dict)

    native_result = cm.awg_del_user("unknown")

    assert native_result.success is False
    assert "Не найден" in native_result.message


def test_awg_del_user_without_pubkey(monkeypatch):
    from services.awg import client_manager as cm

    monkeypatch.setattr(cm, "load_awg_registry", lambda: {"user": {}})

    native_result = cm.awg_del_user("user")

    assert native_result.success is False
    assert "Нет PublicKey" in native_result.message


def test_awg_add_user_awg_not_installed(monkeypatch):
    from services.awg import client_manager as cm

    monkeypatch.setattr(cm, "is_username_unique_awg", lambda u: True)
    monkeypatch.setattr(cm.shutil, "which", lambda cmd: None)

    native_result = cm.awg_add_user("test_user")

    assert native_result.success is False
    assert "AWG не установлен" in native_result.message


def test_awg_add_user_conf_not_found(monkeypatch, tmp_path):
    from services.awg import client_manager as cm

    monkeypatch.setattr(cm, "is_username_unique_awg", lambda u: True)
    monkeypatch.setattr(cm.shutil, "which", lambda cmd: "/usr/bin/awg")
    monkeypatch.setattr(cm, "AWG_CONF", tmp_path / "nonexistent.conf")

    native_result = cm.awg_add_user("test_user")

    assert native_result.success is False
    assert "Путь AWG не найден" in native_result.message


def test_awg_add_user_config_failure_rollback_fails(monkeypatch, tmp_path):
    from unittest.mock import Mock

    from services.awg import client_manager as cm

    # Создаем временный файл конфига
    conf_file = tmp_path / "awg0.conf"
    conf_file.write_text("# test config")

    monkeypatch.setattr(cm, "is_username_unique_awg", lambda u: True)
    monkeypatch.setattr(cm.shutil, "which", lambda cmd: "/usr/bin/awg")
    monkeypatch.setattr(cm, "AWG_CONF", conf_file)

    call_count = {"genkey": 0, "pubkey": 0, "set": 0, "rollback": 0}

    def fake_run(cmd, *args, **kwargs):
        result = Mock()
        if cmd == ["awg", "genkey"]:
            call_count["genkey"] += 1
            result.stdout = "private_key"
            result.returncode = 0
        elif cmd == ["awg", "pubkey"]:
            call_count["pubkey"] += 1
            result.stdout = "public_key"
            result.returncode = 0
        elif (
            cmd[:3] == ["awg", "set", "awg0"] and "peer" in cmd and "remove" not in cmd
        ):
            call_count["set"] += 1
            result.returncode = 0
        elif cmd[:3] == ["awg", "set", "awg0"] and "remove" in cmd:
            call_count["rollback"] += 1
            result.returncode = 1
            result.stderr = "rollback failed"
        return result

    monkeypatch.setattr(cm.subprocess, "run", fake_run)
    monkeypatch.setattr(cm, "find_free_awg_ip", lambda: "10.66.66.10")
    monkeypatch.setattr(cm, "load_awg_registry", lambda: {})
    monkeypatch.setattr(cm, "save_awg_registry", lambda r: None)
    monkeypatch.setattr(
        cm,
        "add_peer_to_config",
        lambda u, p, i: (_ for _ in ()).throw(Exception("config add failed")),
    )

    native_result = cm.awg_add_user("test_user")

    assert native_result.success is False
    assert "Ошибка AWG" in native_result.message
    assert call_count["rollback"] == 1


def test_awg_add_user_unexpected_exception(monkeypatch, tmp_path):
    from unittest.mock import Mock

    from services.awg import client_manager as cm

    # Создаем временный файл конфига
    conf_file = tmp_path / "awg0.conf"
    conf_file.write_text("# test config")

    monkeypatch.setattr(cm, "is_username_unique_awg", lambda u: True)
    monkeypatch.setattr(cm.shutil, "which", lambda cmd: "/usr/bin/awg")
    monkeypatch.setattr(cm, "AWG_CONF", conf_file)
    monkeypatch.setattr(
        cm.subprocess, "run", Mock(side_effect=RuntimeError("unexpected"))
    )

    native_result = cm.awg_add_user("test_user")

    assert native_result.success is False
    assert "Ошибка AWG" in native_result.message


def test_awg_del_user_unexpected_exception(monkeypatch):
    from unittest.mock import Mock

    from services.awg import client_manager as cm

    monkeypatch.setattr(
        cm,
        "load_awg_registry",
        lambda: {"test_user": {"pubkey": "pub", "ip": "10.66.66.10"}},
    )
    monkeypatch.setattr(
        cm.subprocess, "run", Mock(side_effect=RuntimeError("unexpected"))
    )

    native_result = cm.awg_del_user("test_user")

    assert native_result.success is False
    assert "Ошибка AWG" in native_result.message


def test_awg_add_user_duplicate_in_vless(monkeypatch):
    from services.awg import client_manager as cm

    monkeypatch.setattr(cm, "is_username_unique_awg", lambda username: True)
    monkeypatch.setattr(cm, "is_username_unique_vless", lambda username: False)

    native_result = cm.awg_add_user("testuser")

    assert native_result.success is False
    assert "Уже существует" in native_result.message



def test_awg_del_user_registry_save_failure_restores_runtime(monkeypatch):
    from services.awg import client_manager as cm

    registry = {"user1": {"pubkey": "PUB123", "ip": "10.66.66.10"}}
    save_calls = []
    commands = []

    monkeypatch.setattr(cm, "load_awg_registry", lambda: registry.copy())

    def save_registry(data):
        save_calls.append(data.copy())
        if len(save_calls) == 1:
            raise OSError("registry disk full")
        registry.clear()
        registry.update(data)

    monkeypatch.setattr(cm, "save_awg_registry", save_registry)
    monkeypatch.setattr(
        cm,
        "load_awg_config",
        lambda: "[Interface]\nPrivateKey = key\n",
    )
    monkeypatch.setattr(cm, "save_awg_config", lambda content: None)
    monkeypatch.setattr(cm, "remove_peer_from_config", lambda pub: True)

    class Result:
        returncode = 0
        stderr = ""

    monkeypatch.setattr(
        cm.subprocess,
        "run",
        lambda command, **kwargs: (commands.append(command) or Result()),
    )

    native_result = cm.awg_del_user("user1")

    assert native_result.success is False
    assert "registry disk full" in native_result.message
    assert registry == {"user1": {"pubkey": "PUB123", "ip": "10.66.66.10"}}
    assert commands == [
        ["awg", "set", "awg0", "peer", "PUB123", "remove"],
        [
            "awg", "set", "awg0", "peer", "PUB123",
            "allowed-ips", "10.66.66.10/32",
        ],
    ]


def test_awg_del_user_metadata_failure_restores_registry_and_runtime(monkeypatch):
    from services.awg import client_manager as cm

    registry = {"user1": {"pubkey": "PUB123", "ip": "10.66.66.10"}}
    commands = []

    monkeypatch.setattr(cm, "load_awg_registry", lambda: registry.copy())
    monkeypatch.setattr(
        cm,
        "save_awg_registry",
        lambda data: (registry.clear(), registry.update(data)),
    )
    monkeypatch.setattr(cm, "load_awg_config", lambda: "[Interface]\n")
    monkeypatch.setattr(cm, "save_awg_config", lambda content: None)
    monkeypatch.setattr(cm, "remove_peer_from_config", lambda pub: True)

    class Result:
        returncode = 0
        stderr = ""

    monkeypatch.setattr(
        cm.subprocess,
        "run",
        lambda command, **kwargs: (commands.append(command) or Result()),
    )

    native_result = cm.awg_del_user(
        "user1",
        on_commit=lambda: (_ for _ in ()).throw(RuntimeError("metadata failed")),
    )

    assert native_result.success is False
    assert "metadata failed" in native_result.message
    assert registry == {"user1": {"pubkey": "PUB123", "ip": "10.66.66.10"}}
    assert commands[-1] == [
        "awg", "set", "awg0", "peer", "PUB123",
        "allowed-ips", "10.66.66.10/32",
    ]



def test_awg_del_user_uses_config_ip_when_legacy_registry_has_no_ip(monkeypatch):
    from services.awg import client_manager as cm

    registry = {"user1": {"pubkey": "PUB123"}}
    commands = []
    config = (
        "[Interface]\nPrivateKey = key\n"
        "[Peer]\nPublicKey = PUB123\nAllowedIPs = 10.66.66.10/32\n"
    )

    monkeypatch.setattr(cm, "load_awg_registry", lambda: registry.copy())
    def save_registry(data):
        registry.clear()
        registry.update(data)

    monkeypatch.setattr(cm, "save_awg_registry", save_registry)
    monkeypatch.setattr(cm, "load_awg_config", lambda: config)
    monkeypatch.setattr(cm, "save_awg_config", lambda content: None)
    monkeypatch.setattr(cm, "remove_peer_from_config", lambda pub: True)

    class Result:
        returncode = 0
        stderr = ""

    monkeypatch.setattr(
        cm.subprocess,
        "run",
        lambda command, **kwargs: (commands.append(command) or Result()),
    )

    native_result = cm.awg_del_user("user1")

    assert native_result.success is True
    assert native_result.message == "Удалён"
    assert commands == [
        ["awg", "set", "awg0", "peer", "PUB123", "remove"],
    ]



def test_awg_del_user_rejects_duplicate_public_key_in_config(monkeypatch):
    from services.awg import client_manager as cm

    registry = {"user1": {"pubkey": "PUB123", "ip": "10.66.66.10"}}
    config = (
        "[Interface]\nPrivateKey = key\n"
        "[Peer]\nPublicKey = PUB123\nAllowedIPs = 10.66.66.10/32\n"
        "[Peer]\nPublicKey = PUB123\nAllowedIPs = 10.66.66.11/32\n"
    )

    monkeypatch.setattr(cm, "load_awg_registry", lambda: registry)
    monkeypatch.setattr(cm, "load_awg_config", lambda: config)
    monkeypatch.setattr(
        cm.subprocess,
        "run",
        lambda *args, **kwargs: pytest.fail("runtime must not be changed"),
    )

    native_result = cm.awg_del_user("user1")

    assert native_result.success is False
    assert "несколько peer" in native_result.message



def test_awg_del_user_rejects_case_insensitive_duplicate_registry_names(
    monkeypatch,
):
    from services.awg import client_manager as cm

    monkeypatch.setattr(
        cm,
        "load_awg_registry",
        lambda: {
            "Alice": {"pubkey": "PUB123", "ip": "10.66.66.10"},
            "alice": {"pubkey": "PUB456", "ip": "10.66.66.11"},
        },
    )
    monkeypatch.setattr(
        cm,
        "load_awg_config",
        lambda: pytest.fail("ambiguous registry must be rejected before config read"),
    )

    native_result = cm.awg_del_user("ALICE")

    assert native_result.success is False
    assert "несколько клиентов" in native_result.message



def test_awg_add_user_exposes_committed_native_outcome(monkeypatch):
    from services.awg import client_manager as cm
    from services.native_mutation import (
        NativeMutationResult,
        NativeMutationState,
    )

    registry = {}
    monkeypatch.setattr(cm, "is_username_unique_awg", lambda _username: True)
    monkeypatch.setattr(cm, "find_free_awg_ip", lambda: "10.66.66.10")
    monkeypatch.setattr(cm, "load_awg_registry", lambda: registry)
    monkeypatch.setattr(cm, "save_awg_registry", lambda data: registry.update(data))
    monkeypatch.setattr(cm, "add_peer_to_config", lambda *_args: None)

    def fake_run(args, **kwargs):
        class Result:
            returncode = 0
            stderr = ""
            stdout = "PRIVKEY" if args == ["awg", "genkey"] else "PUBKEY"

        return Result()

    monkeypatch.setattr(cm.subprocess, "run", fake_run)

    result = cm.awg_add_user("testuser")

    assert isinstance(result, NativeMutationResult)
    assert result.state is NativeMutationState.COMMITTED
    assert result.success is True
    assert result.data.assigned_address == "10.66.66.10"
    assert registry["testuser"]["pubkey"] == "PUBKEY"
    assert result.data.client_config.startswith("[Interface]\n")
    assert "Address = 10.66.66.10/24" in result.data.client_config


def test_awg_add_user_reports_uncertain_when_runtime_rollback_fails(monkeypatch):
    from services.awg import client_manager as cm
    from services.native_mutation import (
        NativeMutationResult,
        NativeMutationState,
    )

    registry = {}
    calls = []

    monkeypatch.setattr(cm, "is_username_unique_awg", lambda _username: True)
    monkeypatch.setattr(cm, "find_free_awg_ip", lambda: "10.66.66.10")
    monkeypatch.setattr(cm, "load_awg_registry", lambda: registry)
    monkeypatch.setattr(cm, "save_awg_registry", lambda data: registry.update(data))
    monkeypatch.setattr(
        cm,
        "add_peer_to_config",
        lambda *_args: (_ for _ in ()).throw(OSError("config write failed")),
    )

    def fake_run(args, **kwargs):
        calls.append(args)
        class Result:
            returncode = 1 if args[-1] == "remove" else 0
            stderr = "runtime rollback failed" if args[-1] == "remove" else ""
            stdout = "PRIVKEY" if args == ["awg", "genkey"] else "PUBKEY"

        return Result()

    monkeypatch.setattr(cm.subprocess, "run", fake_run)

    result = cm.awg_add_user("testuser")

    assert isinstance(result, NativeMutationResult)
    assert result.state is NativeMutationState.UNCERTAIN
    assert result.uncertain is True
    assert result.operation_id == "f" * 32
    assert "runtime rollback failed" in result.message
    assert calls[-1][-1] == "remove"

def test_awg_add_returns_uncertain_when_journal_publication_is_uncertain(
    monkeypatch, tmp_path
):
    from types import SimpleNamespace

    from services.awg import client_manager as cm
    from services.native_mutation import (
        NativeJournalPublicationError,
        NativeMutationState,
    )

    monkeypatch.setattr(cm, "is_username_unique_awg", lambda _username: True)
    monkeypatch.setattr(cm, "load_awg_config", lambda: "valid awg config")
    monkeypatch.setattr(cm, "load_awg_registry", lambda: {})
    monkeypatch.setattr(cm, "get_awg_readiness", lambda _config: (True, []))
    monkeypatch.setattr(cm, "find_free_awg_ip", lambda: "10.66.66.10")
    monkeypatch.setattr(
        cm.subprocess,
        "run",
        lambda command, **_kwargs: SimpleNamespace(
            stdout="private" if command[-1] == "genkey" else "public",
            stderr="",
            returncode=0,
        ),
    )

    def fail_prepare(*_args, **_kwargs):
        raise NativeJournalPublicationError("a" * 32)

    monkeypatch.setattr(cm, "prepare_awg_mutation", fail_prepare)

    result = cm.awg_add_user("bob")

    assert result.state is NativeMutationState.UNCERTAIN
    assert result.operation_id == "a" * 32
