import json
import stat

import pytest

from services import client_delete_journal as journal


def test_prepare_delete_persists_private_awg_identity_without_secrets(
    tmp_path,
    monkeypatch,
):
    path = tmp_path / "client_delete_journal.json"
    monkeypatch.setattr(journal, "JOURNAL_PATH", path)

    record = journal.prepare_delete(
        "awg",
        "alice",
        public_key="PUBLIC_KEY",
        ip="10.66.66.10",
    )

    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored == record
    assert stored["phase"] == "prepared"
    assert stored["public_key"] == "PUBLIC_KEY"
    assert stored["ip"] == "10.66.66.10"
    assert "private_key" not in stored
    assert "password" not in stored
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_prepare_delete_refuses_to_overwrite_pending_operation(
    tmp_path,
    monkeypatch,
):
    path = tmp_path / "client_delete_journal.json"
    monkeypatch.setattr(journal, "JOURNAL_PATH", path)
    first = journal.prepare_delete("vless", "alice")

    with pytest.raises(RuntimeError, match="незавершённое удаление"):
        journal.prepare_delete("hysteria", "bob")

    assert journal.load_pending_delete() == first


def test_load_pending_delete_fails_closed_on_corrupt_json(tmp_path, monkeypatch):
    path = tmp_path / "client_delete_journal.json"
    path.write_text("{broken", encoding="utf-8")
    path.chmod(0o600)
    monkeypatch.setattr(journal, "JOURNAL_PATH", path)

    with pytest.raises(RuntimeError, match="Не удалось прочитать журнал"):
        journal.load_pending_delete()


def test_load_pending_delete_rejects_symlink(tmp_path, monkeypatch):
    target = tmp_path / "target.json"
    target.write_text("{}", encoding="utf-8")
    path = tmp_path / "client_delete_journal.json"
    path.symlink_to(target)
    monkeypatch.setattr(journal, "JOURNAL_PATH", path)

    with pytest.raises(RuntimeError, match="символьной ссылкой"):
        journal.load_pending_delete()


def test_recovery_finishes_prepared_operation_and_clears_journal(
    tmp_path,
    monkeypatch,
):
    path = tmp_path / "client_delete_journal.json"
    monkeypatch.setattr(journal, "JOURNAL_PATH", path)
    record = journal.prepare_delete("vless", "alice")
    recovered_protocols = []
    cleaned_metadata = []
    phases = []
    original_set_phase = journal.set_delete_phase

    def track_phase(operation_id, phase):
        phases.append(phase)
        original_set_phase(operation_id, phase)

    monkeypatch.setattr(journal, "set_delete_phase", track_phase)
    monkeypatch.setattr(
        journal,
        "_recover_protocol",
        lambda pending: recovered_protocols.append(pending["protocol"]),
    )

    import services.client_service as client_service

    monkeypatch.setattr(
        client_service,
        "_remove_client_metadata",
        lambda username, proto=None: cleaned_metadata.append((username, proto)),
    )

    assert journal.recover_pending_client_delete() is True
    assert recovered_protocols == ["vless"]
    assert phases == ["protocol_applied", "metadata_applied", "committed"]
    assert cleaned_metadata == [("alice", "vless")]
    assert journal.load_pending_delete() is None
    assert record["operation_id"]


def test_recovery_only_clears_metadata_applied_operation(
    tmp_path,
    monkeypatch,
):
    path = tmp_path / "client_delete_journal.json"
    monkeypatch.setattr(journal, "JOURNAL_PATH", path)
    record = journal.prepare_delete("vless", "alice")
    journal.set_delete_phase(record["operation_id"], "protocol_applied")
    journal.set_delete_phase(record["operation_id"], "metadata_applied")

    def unexpected_recovery(_record):
        raise AssertionError("protocol recovery must not be repeated")

    monkeypatch.setattr(journal, "_recover_protocol", unexpected_recovery)

    assert journal.recover_pending_client_delete() is True
    assert journal.load_pending_delete() is None


def test_failed_recovery_keeps_journal_for_manual_or_next_startup_retry(
    tmp_path,
    monkeypatch,
):
    path = tmp_path / "client_delete_journal.json"
    monkeypatch.setattr(journal, "JOURNAL_PATH", path)
    record = journal.prepare_delete("vless", "alice")

    def fail_recovery(_record):
        raise RuntimeError("protocol unavailable")

    monkeypatch.setattr(journal, "_recover_protocol", fail_recovery)

    with pytest.raises(RuntimeError, match="protocol unavailable"):
        journal.recover_pending_client_delete()

    pending = journal.load_pending_delete()
    assert pending is not None
    assert pending["operation_id"] == record["operation_id"]
    assert pending["phase"] == "prepared"


def test_awg_recovery_finishes_runtime_config_and_registry_cleanup(
    monkeypatch,
):
    from types import SimpleNamespace

    from data import storage
    from services.awg import config_manager, runtime

    registry = {"alice": {"pubkey": "PUBLIC_KEY", "ip": "10.66.66.10"}}
    configured_peer = SimpleNamespace(public_key="PUBLIC_KEY")
    configured_peers = [configured_peer]
    calls = []

    monkeypatch.setattr(storage, "load_awg_registry", lambda: dict(registry))
    monkeypatch.setattr(
        storage,
        "save_awg_registry",
        lambda updated: (registry.clear(), registry.update(updated)),
    )
    monkeypatch.setattr(config_manager, "load_awg_config", lambda: "config")
    monkeypatch.setattr(
        config_manager,
        "parse_awg_peers",
        lambda _config: list(configured_peers),
    )
    monkeypatch.setattr(
        config_manager,
        "remove_peer_from_config",
        lambda public_key: (
            calls.append(("config", public_key)),
            configured_peers.clear(),
            True,
        )[-1],
    )
    monkeypatch.setattr(
        runtime,
        "_parse_show_output",
        lambda output: {"PUBLIC_KEY": object()} if output else {},
    )
    monkeypatch.setattr(journal.shutil, "which", lambda _name: "/usr/bin/awg")

    show_calls = 0

    def fake_run(command, **kwargs):
        nonlocal show_calls
        calls.append(tuple(command))
        if command[-2:] == ["show", "awg0"]:
            show_calls += 1
            output = "peer output" if show_calls == 1 else ""
            return SimpleNamespace(returncode=0, stdout=output, stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(journal.subprocess, "run", fake_run)

    journal._recover_awg(
        {
            "username": "alice",
            "public_key": "PUBLIC_KEY",
            "ip": "10.66.66.10",
        }
    )

    assert calls == [
        ("/usr/bin/awg", "show", "awg0"),
        ("/usr/bin/awg", "set", "awg0", "peer", "PUBLIC_KEY", "remove"),
        ("/usr/bin/awg", "show", "awg0"),
        ("config", "PUBLIC_KEY"),
    ]
    assert registry == {}


def test_awg_recovery_keeps_persistent_state_when_runtime_peer_remains(
    monkeypatch,
):
    from types import SimpleNamespace

    import pytest

    from data import storage
    from services.awg import config_manager, runtime

    registry = {"alice": {"pubkey": "PUBLIC_KEY", "ip": "10.66.66.10"}}
    configured_peer = SimpleNamespace(public_key="PUBLIC_KEY")
    calls = []

    monkeypatch.setattr(storage, "load_awg_registry", lambda: dict(registry))
    monkeypatch.setattr(
        storage,
        "save_awg_registry",
        lambda updated: (registry.clear(), registry.update(updated)),
    )
    monkeypatch.setattr(config_manager, "load_awg_config", lambda: "config")
    monkeypatch.setattr(
        config_manager, "parse_awg_peers", lambda _config: [configured_peer]
    )
    monkeypatch.setattr(
        config_manager,
        "remove_peer_from_config",
        lambda public_key: calls.append(("config", public_key)) or True,
    )
    monkeypatch.setattr(
        runtime, "_parse_show_output", lambda _output: {"PUBLIC_KEY": object()}
    )
    monkeypatch.setattr(journal.shutil, "which", lambda _name: "/usr/bin/awg")

    def fake_run(command, **kwargs):
        calls.append(tuple(command))
        return SimpleNamespace(returncode=0, stdout="peer output", stderr="")

    monkeypatch.setattr(journal.subprocess, "run", fake_run)

    with pytest.raises(RuntimeError, match="остался в runtime"):
        journal._recover_awg(
            {
                "username": "alice",
                "public_key": "PUBLIC_KEY",
                "ip": "10.66.66.10",
            }
        )

    assert registry == {"alice": {"pubkey": "PUBLIC_KEY", "ip": "10.66.66.10"}}
    assert calls == [
        ("/usr/bin/awg", "show", "awg0"),
        ("/usr/bin/awg", "set", "awg0", "peer", "PUBLIC_KEY", "remove"),
        ("/usr/bin/awg", "show", "awg0"),
    ]


def test_awg_recovery_skips_already_removed_peer(
    monkeypatch,
):
    from types import SimpleNamespace

    from data import storage
    from services.awg import config_manager, runtime

    registry = {}
    calls = []
    monkeypatch.setattr(storage, "load_awg_registry", lambda: registry)
    monkeypatch.setattr(
        storage,
        "save_awg_registry",
        lambda _updated: calls.append("registry"),
    )
    monkeypatch.setattr(config_manager, "load_awg_config", lambda: "config")
    monkeypatch.setattr(config_manager, "parse_awg_peers", lambda _config: [])
    monkeypatch.setattr(
        config_manager,
        "remove_peer_from_config",
        lambda _public_key: (_ for _ in ()).throw(
            AssertionError("absent peer must not be removed")
        ),
    )
    monkeypatch.setattr(runtime, "_parse_show_output", lambda _output: {})
    monkeypatch.setattr(journal.shutil, "which", lambda _name: "/usr/bin/awg")
    monkeypatch.setattr(
        journal.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0,
            stdout="",
            stderr="",
        ),
    )

    journal._recover_awg(
        {
            "username": "alice",
            "public_key": "PUBLIC_KEY",
            "ip": "10.66.66.10",
        }
    )

    assert calls == []


def test_awg_recovery_fails_closed_when_runtime_state_is_ambiguous(
    monkeypatch,
):
    from types import SimpleNamespace

    import pytest

    from data import storage
    from services.awg import config_manager

    registry = {"alice": {"pubkey": "PUBLIC_KEY", "ip": "10.66.66.10"}}
    calls = []
    monkeypatch.setattr(storage, "load_awg_registry", lambda: dict(registry))
    monkeypatch.setattr(
        storage,
        "save_awg_registry",
        lambda _updated: calls.append("registry"),
    )
    monkeypatch.setattr(config_manager, "load_awg_config", lambda: "config")
    monkeypatch.setattr(config_manager, "parse_awg_peers", lambda _config: [])
    monkeypatch.setattr(journal.shutil, "which", lambda _name: "/usr/bin/awg")

    def fake_run(command, **kwargs):
        if command[:3] == ["/usr/bin/awg", "show", "awg0"]:
            return SimpleNamespace(returncode=1, stdout="", stderr="device error")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(journal.subprocess, "run", fake_run)

    with pytest.raises(RuntimeError, match="достоверно определить состояние AWG"):
        journal._recover_awg(
            {
                "username": "alice",
                "public_key": "PUBLIC_KEY",
                "ip": "10.66.66.10",
            }
        )

    assert registry == {"alice": {"pubkey": "PUBLIC_KEY", "ip": "10.66.66.10"}}
    assert calls == []


def test_vless_recovery_cleans_stale_user_routing_selector(
    monkeypatch,
):
    from copy import deepcopy

    from services.xray import config_manager, config_transaction

    original = {
        "inbounds": [],
        "routing": {
            "rules": [
                {
                    "type": "field",
                    "user": ["alice"],
                    "outboundTag": "proxy",
                }
            ]
        },
    }
    applied = []
    monkeypatch.setattr(
        config_manager,
        "load_xray_config",
        lambda: deepcopy(original),
    )
    monkeypatch.setattr(
        config_manager,
        "remove_client_from_all_inbounds",
        lambda _config, _username: 0,
    )
    monkeypatch.setattr(
        config_transaction,
        "apply_xray_config",
        lambda candidate, **kwargs: applied.append(candidate),
    )

    journal._recover_protocol({"protocol": "vless", "username": "alice"})

    assert len(applied) == 1
    assert applied[0]["routing"]["rules"] == []


def test_vless_prepared_recovery_restarts_active_service_when_config_is_already_saved(
    monkeypatch,
):
    from services.xray import config_manager
    from utils import service_control

    original = {"inbounds": [], "routing": {"rules": []}}
    restarts = []
    monkeypatch.setattr(config_manager, "load_xray_config", lambda: original)
    monkeypatch.setattr(
        config_manager,
        "remove_client_from_all_inbounds",
        lambda _config, _username: 0,
    )
    monkeypatch.setattr(service_control, "get_service_state", lambda _name: "active")
    monkeypatch.setattr(
        service_control,
        "restart_service",
        lambda name: restarts.append(name),
    )

    journal._recover_protocol(
        {"protocol": "vless", "username": "alice", "phase": "prepared"}
    )

    assert restarts == ["xray"]


def test_hysteria_recovery_reapplies_config_when_user_already_absent(
    monkeypatch,
):
    from services.hysteria import client_manager, config_manager

    config = {"auth": {"userpass": {}}}
    saved = []
    monkeypatch.setattr(config_manager, "load_hysteria_config", lambda: config)
    monkeypatch.setattr(config_manager, "get_hysteria_users", lambda _config: {})
    monkeypatch.setattr(
        config_manager,
        "save_hysteria_config",
        lambda updated: saved.append(updated),
    )
    monkeypatch.setattr(client_manager, "_service_is_active", lambda: False)

    journal._recover_protocol(
        {"protocol": "hysteria", "username": "alice", "phase": "prepared"}
    )

    assert saved == [config]


def test_naiveproxy_recovery_reapplies_config_when_user_already_absent(
    monkeypatch,
    tmp_path,
):
    from services.naiveproxy import client_manager, config_manager

    config = {"users": {"bob": "password"}}
    saved = []
    caddyfile = tmp_path / "Caddyfile"
    monkeypatch.setattr(client_manager, "CADDYFILE", caddyfile)
    monkeypatch.setattr(config_manager, "load_naive_config", lambda: config)
    monkeypatch.setattr(
        config_manager,
        "save_naive_config",
        lambda updated: saved.append(updated),
    )
    monkeypatch.setattr(config_manager, "build_caddyfile", lambda _config: "caddy")
    monkeypatch.setattr(client_manager, "_service_is_active", lambda: False)

    from utils import atomic

    monkeypatch.setattr(
        atomic,
        "atomic_write",
        lambda path, value: path.write_text(value, encoding="utf-8"),
    )

    journal._recover_protocol(
        {"protocol": "naiveproxy", "username": "alice", "phase": "prepared"}
    )

    assert saved == [config]
    assert caddyfile.read_text(encoding="utf-8") == "caddy"


def test_hysteria_recovery_restarts_active_service_after_config_write(
    monkeypatch,
):
    from services.hysteria import client_manager, config_manager

    config = {"auth": {"userpass": {}}}
    restarts = []
    monkeypatch.setattr(config_manager, "load_hysteria_config", lambda: config)
    monkeypatch.setattr(config_manager, "get_hysteria_users", lambda _config: {})
    monkeypatch.setattr(config_manager, "save_hysteria_config", lambda _config: None)
    monkeypatch.setattr(client_manager, "_service_is_active", lambda: True)
    monkeypatch.setattr(
        client_manager,
        "_restart_service",
        lambda: restarts.append(True),
    )

    journal._recover_protocol(
        {"protocol": "hysteria", "username": "alice", "phase": "prepared"}
    )

    assert restarts == [True]


def test_naiveproxy_recovery_restarts_when_legacy_admin_api_blocks_reload(
    monkeypatch,
    tmp_path,
):
    from services.naiveproxy import client_manager, config_manager
    from utils import atomic

    config = {"users": {"bob": "password"}}
    restarts = []
    monkeypatch.setattr(client_manager, "CADDYFILE", tmp_path / "Caddyfile")
    monkeypatch.setattr(config_manager, "load_naive_config", lambda: config)
    monkeypatch.setattr(config_manager, "save_naive_config", lambda _config: None)
    monkeypatch.setattr(config_manager, "build_caddyfile", lambda _config: "caddy")
    monkeypatch.setattr(
        atomic,
        "atomic_write",
        lambda path, value: path.write_text(value, encoding="utf-8"),
    )
    monkeypatch.setattr(client_manager, "_service_is_active", lambda: True)
    monkeypatch.setattr(
        client_manager,
        "_reload_service",
        lambda: (_ for _ in ()).throw(RuntimeError("Admin API disabled")),
    )
    monkeypatch.setattr(
        client_manager,
        "_restart_service",
        lambda: restarts.append(True),
    )

    journal._recover_protocol(
        {"protocol": "naiveproxy", "username": "alice", "phase": "prepared"}
    )

    assert restarts == [True]


def test_journal_rejects_backward_phase_and_uncommitted_clear(
    tmp_path,
    monkeypatch,
):
    path = tmp_path / "client_delete_journal.json"
    monkeypatch.setattr(journal, "JOURNAL_PATH", path)
    record = journal.prepare_delete("vless", "alice")

    with pytest.raises(RuntimeError, match="до фиксации"):
        journal.clear_pending_delete(record["operation_id"])
    with pytest.raises(RuntimeError, match="пропуск фазы"):
        journal.set_delete_phase(record["operation_id"], "committed")

    journal.set_delete_phase(record["operation_id"], "protocol_applied")
    journal.set_delete_phase(record["operation_id"], "metadata_applied")
    with pytest.raises(RuntimeError, match="обратный переход"):
        journal.set_delete_phase(record["operation_id"], "protocol_applied")

    journal.set_delete_phase(record["operation_id"], "committed")
    journal.clear_pending_delete(record["operation_id"])
    assert journal.load_pending_delete() is None


@pytest.mark.parametrize(
    "protocol,username,kwargs",
    [
        ([], "alice", {}),
        ("vless", "", {}),
        ("vless", "bad\nname", {}),
        ("awg", "alice", {"public_key": [], "ip": "10.66.66.10"}),
        ("awg", "alice", {"public_key": "PUBLIC_KEY", "ip": "not-an-ip"}),
        ("vless", "alice", {"public_key": "PUBLIC_KEY"}),
    ],
)
def test_prepare_delete_rejects_invalid_identity_before_writing(
    tmp_path, monkeypatch, protocol, username, kwargs
):
    path = tmp_path / "client_delete_journal.json"
    monkeypatch.setattr(journal, "JOURNAL_PATH", path)

    with pytest.raises(ValueError):
        journal.prepare_delete(protocol, username, **kwargs)

    assert not path.exists()


@pytest.mark.parametrize(
    "mutation",
    [
        {"operation_id": "not-a-uuid"},
        {"created_at": "not-a-date"},
        {"created_at": "2026-12-25T12:00:00"},
        {"username": "bad\nname"},
    ],
)
def test_load_pending_delete_rejects_malformed_record_fields(
    tmp_path, monkeypatch, mutation
):
    path = tmp_path / "client_delete_journal.json"
    monkeypatch.setattr(journal, "JOURNAL_PATH", path)
    record = journal.prepare_delete("vless", "alice")
    record.update(mutation)
    path.write_text(json.dumps(record), encoding="utf-8")
    path.chmod(0o600)

    with pytest.raises(RuntimeError):
        journal.load_pending_delete()


def test_awg_recovery_verifies_persistent_config_before_returning(monkeypatch):
    from types import SimpleNamespace

    import pytest

    from data import storage
    from services.awg import config_manager, runtime

    registry = {"alice": {"pubkey": "PUBLIC_KEY", "ip": "10.66.66.10"}}
    configured_peer = SimpleNamespace(public_key="PUBLIC_KEY")
    calls = []
    monkeypatch.setattr(storage, "load_awg_registry", lambda: dict(registry))
    monkeypatch.setattr(
        storage,
        "save_awg_registry",
        lambda updated: (registry.clear(), registry.update(updated)),
    )
    monkeypatch.setattr(config_manager, "load_awg_config", lambda: "config")
    monkeypatch.setattr(
        config_manager, "parse_awg_peers", lambda _config: [configured_peer]
    )
    monkeypatch.setattr(
        config_manager,
        "remove_peer_from_config",
        lambda public_key: calls.append(("remove", public_key)) or True,
    )
    monkeypatch.setattr(runtime, "_parse_show_output", lambda _output: {})
    monkeypatch.setattr(journal.shutil, "which", lambda _name: "/usr/bin/awg")
    monkeypatch.setattr(
        journal.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0, stdout="", stderr=""
        ),
    )

    with pytest.raises(RuntimeError, match="still contains the deleted peer"):
        journal._recover_awg(
            {
                "username": "alice",
                "public_key": "PUBLIC_KEY",
                "ip": "10.66.66.10",
            }
        )

    assert registry == {}
    assert calls == [("remove", "PUBLIC_KEY")]

def test_recovery_retries_protocol_cleanup_when_metadata_commit_fails(
    tmp_path,
    monkeypatch,
):
    path = tmp_path / "client_delete_journal.json"
    monkeypatch.setattr(journal, "JOURNAL_PATH", path)
    record = journal.prepare_delete("vless", "alice")
    protocol_calls = []
    metadata_attempts = []

    monkeypatch.setattr(
        journal,
        "_recover_protocol",
        lambda pending: protocol_calls.append(pending["phase"]),
    )

    import services.client_service as client_service

    def remove_metadata(username, proto=None):
        metadata_attempts.append((username, proto))
        if len(metadata_attempts) == 1:
            raise RuntimeError("metadata store temporarily unavailable")

    monkeypatch.setattr(
        client_service,
        "_remove_client_metadata",
        remove_metadata,
    )

    with pytest.raises(RuntimeError, match="temporarily unavailable"):
        journal.recover_pending_client_delete()

    pending = journal.load_pending_delete()
    assert pending is not None
    assert pending["operation_id"] == record["operation_id"]
    assert pending["phase"] == "protocol_applied"

    assert journal.recover_pending_client_delete() is True

    assert protocol_calls == ["prepared", "protocol_applied"]
    assert metadata_attempts == [("alice", "vless"), ("alice", "vless")]
    assert journal.load_pending_delete() is None

def test_awg_delete_recovery_retries_after_config_write_succeeds_but_raises(
    monkeypatch,
):
    from types import SimpleNamespace

    from data import storage
    from services.awg import config_manager, runtime

    registry = {"alice": {"pubkey": "PUBLIC_KEY", "ip": "10.66.66.10"}}
    configured = [SimpleNamespace(public_key="PUBLIC_KEY")]
    config_attempts = []

    monkeypatch.setattr(storage, "load_awg_registry", lambda: registry)
    monkeypatch.setattr(
        storage,
        "save_awg_registry",
        lambda value: (registry.clear(), registry.update(value)),
    )
    monkeypatch.setattr(config_manager, "load_awg_config", lambda: "config")
    monkeypatch.setattr(
        config_manager, "parse_awg_peers", lambda _config: list(configured)
    )

    def remove_peer(public_key):
        config_attempts.append(public_key)
        configured.clear()
        if len(config_attempts) == 1:
            raise OSError("config directory fsync failed after replace")
        return True

    monkeypatch.setattr(config_manager, "remove_peer_from_config", remove_peer)
    monkeypatch.setattr(runtime, "_parse_show_output", lambda _output: {})
    monkeypatch.setattr(journal.shutil, "which", lambda _name: "/usr/bin/awg")
    monkeypatch.setattr(
        journal.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0, stdout="", stderr=""
        ),
    )
    record = {
        "username": "alice",
        "public_key": "PUBLIC_KEY",
        "ip": "10.66.66.10",
    }

    with pytest.raises(OSError, match="fsync failed"):
        journal._recover_awg(record)

    # The config is already clean, but the registry remains until retry.
    assert configured == []
    assert registry == {
        "alice": {"pubkey": "PUBLIC_KEY", "ip": "10.66.66.10"}
    }

    journal._recover_awg(record)

    assert configured == []
    assert registry == {}
    assert config_attempts == ["PUBLIC_KEY"]


@pytest.mark.parametrize(
    ("protocol", "expected_saved"),
    [
        ("hysteria", {"auth": {"userpass": {"bob": "password-bob"}}}),
        ("naiveproxy", {"users": {"bob": "password-bob"}}),
    ],
)
def test_delete_recovery_preserves_inactive_protocol_service(
    protocol,
    expected_saved,
    monkeypatch,
):
    """Roll-forward recovery must not start a service that was already stopped."""
    from services import client_delete_journal as delete_journal

    service_calls = []
    saved_configs = []

    if protocol == "hysteria":
        from services.hysteria import client_manager, config_manager

        config = {
            "auth": {
                "userpass": {
                    "alice": "password-alice",
                    "bob": "password-bob",
                }
            }
        }
        monkeypatch.setattr(config_manager, "load_hysteria_config", lambda: config)
        monkeypatch.setattr(
            config_manager,
            "get_hysteria_users",
            lambda current: current["auth"]["userpass"],
        )
        monkeypatch.setattr(
            config_manager,
            "save_hysteria_config",
            lambda current: saved_configs.append(current.copy()),
        )
        monkeypatch.setattr(client_manager, "_service_is_active", lambda: False)
        monkeypatch.setattr(
            client_manager,
            "_restart_service",
            lambda: service_calls.append("restart"),
        )
    else:
        from services.naiveproxy import client_manager, config_manager
        from utils import atomic

        config = {
            "users": {
                "alice": "password-alice",
                "bob": "password-bob",
            }
        }
        monkeypatch.setattr(config_manager, "load_naive_config", lambda: config)
        monkeypatch.setattr(
            config_manager,
            "save_naive_config",
            lambda current: saved_configs.append(current.copy()),
        )
        monkeypatch.setattr(
            config_manager,
            "build_caddyfile",
            lambda current: "generated-caddyfile",
        )
        monkeypatch.setattr(
            client_manager,
            "_service_is_active",
            lambda: False,
        )
        monkeypatch.setattr(
            client_manager,
            "_reload_service",
            lambda: service_calls.append("reload"),
        )
        monkeypatch.setattr(
            client_manager,
            "_restart_service",
            lambda: service_calls.append("restart"),
        )
        monkeypatch.setattr(
            atomic,
            "atomic_write",
            lambda path, content: service_calls.append(("write", str(path), content)),
        )

    delete_journal._recover_protocol(
        {
            "protocol": protocol,
            "username": "alice",
            "phase": "prepared",
        }
    )

    assert saved_configs == [expected_saved]
    assert service_calls == (
        [] if protocol == "hysteria" else [
            ("write", str(client_manager.CADDYFILE), "generated-caddyfile")
        ]
    )

