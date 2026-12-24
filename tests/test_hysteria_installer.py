import json
import subprocess

from services.hysteria import installer


class FakeFirewallTransaction:
    def __init__(self):
        self.committed = False
        self.rolled_back = False

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True


def patch_setup_dependencies(monkeypatch, tmp_path):
    config_path = tmp_path / "hysteria.json"
    transaction = FakeFirewallTransaction()
    saved = {}
    calls = []

    monkeypatch.setattr(installer, "SERVER_IP", "8.8.8.8")
    monkeypatch.setattr(
        installer.shutil,
        "which",
        lambda _name: "/usr/local/bin/hysteria",
    )
    monkeypatch.setattr(installer, "HYSTERIA_CONF", config_path)
    monkeypatch.setattr(installer, "HYSTERIA_CERT", tmp_path / "fullchain.pem")
    monkeypatch.setattr(installer, "HYSTERIA_KEY", tmp_path / "privkey.pem")
    monkeypatch.setattr(installer, "check_http_challenge_port", lambda *_args: None)
    monkeypatch.setattr(installer, "_ensure_service_file", lambda: None)
    monkeypatch.setattr(installer, "choose_udp_port", lambda: 26882)
    monkeypatch.setattr(
        installer,
        "prepare_hysteria_port",
        lambda old, new: transaction,
    )
    monkeypatch.setattr(installer, "ensure_ip_certificate", lambda _ip: None)
    monkeypatch.setattr(
        installer,
        "hysteria_get_link",
        lambda username: f"hysteria2://test-link#{username}",
    )
    monkeypatch.setattr(installer, "_set_config_permissions", lambda _path: None)

    def save(config):
        saved["config"] = config
        config_path.write_text(json.dumps(config), encoding="utf-8")

    monkeypatch.setattr(installer, "save_hysteria_config", save)

    def systemctl(*args):
        calls.append(args)

    monkeypatch.setattr(installer, "_systemctl", systemctl)
    monkeypatch.setattr(
        installer.subprocess,
        "run",
        lambda *_args, **_kwargs: subprocess.CompletedProcess(
            ["systemctl", "is-active"], 0, "active\n", ""
        ),
    )
    return config_path, transaction, saved, calls


def test_setup_hysteria_server_generates_port_and_commits_firewall(
    monkeypatch, tmp_path
):
    config_path, transaction, saved, calls = patch_setup_dependencies(
        monkeypatch, tmp_path
    )

    result = installer.setup_hysteria_server()

    assert result.created is True
    assert result.port == 26882
    assert "Порт: 26882" in result.message
    assert "Транспорт: UDP" in result.message
    assert "TLS-сертификат: Let's Encrypt установлен" in result.message
    assert "SNI: IP сервера" in result.message
    assert "Salamander: Включена" in result.message
    assert "Продление сертификата: Автоматическое" in result.message
    assert transaction.committed is True
    assert transaction.rolled_back is False
    assert config_path.is_file()
    assert saved["config"]["listen"] == "0.0.0.0:26882"
    assert saved["config"]["tls"]["sniGuard"] == "dns-san"
    assert saved["config"]["obfs"]["type"] == "salamander"
    assert list(saved["config"]["auth"]["userpass"]) == ["hysteria"]
    assert saved["config"]["auth"]["userpass"]["hysteria"]
    assert "Первый клиент создан: hysteria" in result.message
    assert "Ссылка подключения: hysteria2://test-link#hysteria" in result.message
    assert "Пароль:" not in result.message
    assert "hysteria2://test-link#hysteria" in result.message
    assert ("enable", "--now", "hysteria-server.service") in calls
    assert ("enable", "--now", "zvertbot-hysteria-cert-renew.timer") in calls


def test_setup_hysteria_server_rolls_back_on_service_failure(monkeypatch, tmp_path):
    config_path, transaction, _saved, calls = patch_setup_dependencies(
        monkeypatch, tmp_path
    )

    def fail_service(*args):
        calls.append(args)
        if args == ("enable", "--now", "hysteria-server.service"):
            raise RuntimeError("service start failed")

    monkeypatch.setattr(installer, "_systemctl", fail_service)

    try:
        installer.setup_hysteria_server()
    except RuntimeError as exc:
        assert "service start failed" in str(exc)
    else:
        raise AssertionError("setup should fail when systemd cannot start Hysteria")

    assert not config_path.exists()
    assert transaction.rolled_back is True


def test_choose_udp_port_probes_configured_server_address(monkeypatch):
    calls = []

    class FakeSocket:
        def __init__(self, family, kind):
            calls.append(("socket", family, kind))

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def bind(self, address):
            calls.append(("bind", address))

    monkeypatch.setattr(installer, "SERVER_IP", "198.51.100.10")
    monkeypatch.setattr(installer.secrets, "randbelow", lambda _limit: 0)
    monkeypatch.setattr(installer.socket, "socket", FakeSocket)

    assert installer.choose_udp_port(start=20000, end=20010) == 20000
    assert calls == [
        ("socket", installer.socket.AF_INET, installer.socket.SOCK_DGRAM),
        ("bind", ("198.51.100.10", 20000)),
    ]
