from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from services import client_rename_journal as journal


def _targets(**overrides):
    result = {
        "usage": False,
        "usage_new_exists": False,
        "xray": False,
        "awg": False,
        "hysteria": False,
        "naiveproxy": False,
        "naiveproxy_traffic": False,
        "bindings_before": {},
        "service_states": {},
    }
    result.update(overrides)
    return result


def _prepare(monkeypatch, tmp_path, targets):
    path = tmp_path / "client_rename_journal.json"
    monkeypatch.setattr(journal, "JOURNAL_PATH", path)
    record = journal.prepare_client_rename("alice", "bob", targets)
    return path, record


def test_prepare_loads_private_record_and_clear_fsyncs_directory(
    monkeypatch, tmp_path
):
    import stat

    real_atomic_write = journal.atomic_write
    write_modes = []

    def capture_atomic_write(path, content, *, mode=None):
        write_modes.append(mode)
        return real_atomic_write(path, content, mode=mode)

    monkeypatch.setattr(journal, "atomic_write", capture_atomic_write)
    path, record = _prepare(monkeypatch, tmp_path, _targets())

    assert write_modes == [0o600]
    assert journal.load_pending_client_rename() == record
    assert stat.S_IMODE(path.stat().st_mode) == 0o600

    journal.clear_pending_client_rename(record["operation_id"])

    assert journal.load_pending_client_rename() is None


def test_load_rejects_symlink_journal(monkeypatch, tmp_path):
    path = tmp_path / "client_rename_journal.json"
    target = tmp_path / "target.json"
    target.write_text("{}", encoding="utf-8")
    path.symlink_to(target)
    monkeypatch.setattr(journal, "JOURNAL_PATH", path)

    with pytest.raises(RuntimeError, match="не может быть ссылкой"):
        journal.load_pending_client_rename()


def test_usage_recovery_preserves_renamed_data_and_restores_overwritten_name(
    monkeypatch,
):
    from data import traffic

    state = {
        "clients": {
            "bob": {"up": 150, "down": 20},
            "other": {"up": 1, "down": 2},
        }
    }
    saved = []
    monkeypatch.setattr(traffic, "load_usage_strict", lambda: state)
    monkeypatch.setattr(traffic, "save_usage_strict", lambda value: saved.append(value))

    record = {
        "old_name": "alice",
        "new_name": "bob",
        "targets": {
            "usage": True,
            "usage_new_exists": True,
            "usage_new_value": {"up": 5, "down": 6},
        },
    }

    journal._restore_usage(record)

    assert state["clients"] == {
        "alice": {"up": 150, "down": 20},
        "bob": {"up": 5, "down": 6},
        "other": {"up": 1, "down": 2},
    }
    assert saved == [state]


def test_usage_recovery_is_idempotent_when_usage_rename_never_started(
    monkeypatch,
):
    from data import traffic

    state = {"clients": {"alice": {"up": 1}, "bob": {"up": 2}}}
    save = Mock()
    monkeypatch.setattr(traffic, "load_usage_strict", lambda: state)
    monkeypatch.setattr(traffic, "save_usage_strict", save)

    journal._restore_usage(
        {
            "old_name": "alice",
            "new_name": "bob",
            "targets": {
                "usage": True,
                "usage_new_exists": True,
                "usage_new_value": {"up": 2},
            },
        }
    )

    save.assert_not_called()
    assert state["clients"] == {"alice": {"up": 1}, "bob": {"up": 2}}


def test_naiveproxy_traffic_recovery_merges_events_after_forward_rename(
    monkeypatch,
):
    from services.naiveproxy import traffic

    state = {
        "files": {"123": 789},
        "clients": {
            "bob": {"uplink": 105, "downlink": 260},
        },
    }
    saved = []
    monkeypatch.setattr(
        traffic, "collect_access_log_traffic", lambda *_args: None
    )
    monkeypatch.setattr(traffic, "load_naiveproxy_traffic_state", lambda: state)
    monkeypatch.setattr(
        traffic,
        "save_naiveproxy_traffic_state",
        lambda current: saved.append(current.copy()),
    )

    journal._restore_naiveproxy_traffic(
        {
            "old_name": "alice",
            "new_name": "bob",
            "targets": {
                "naiveproxy_traffic": True,
                "naiveproxy_traffic_before": {
                    "old": {"uplink": 100, "downlink": 250},
                    "new_exists": False,
                    "new": None,
                },
            },
        }
    )

    assert state == {
        "files": {"123": 789},
        "clients": {"alice": {"uplink": 105, "downlink": 260}},
    }
    assert saved == [state]


def test_naiveproxy_traffic_recovery_restores_preexisting_target_and_new_events(
    monkeypatch,
):
    from services.naiveproxy import traffic

    state = {
        "files": {"123": 789},
        "generation_id": "a" * 32,
        "clients": {"bob": {"uplink": 110, "downlink": 270}},
    }
    saved = []
    monkeypatch.setattr(traffic, "collect_access_log_traffic", lambda *_args: None)
    monkeypatch.setattr(traffic, "load_naiveproxy_traffic_state", lambda: state)
    monkeypatch.setattr(
        traffic,
        "save_naiveproxy_traffic_state",
        lambda current: saved.append(current.copy()),
    )

    journal._restore_naiveproxy_traffic(
        {
            "old_name": "alice",
            "new_name": "bob",
            "targets": {
                "naiveproxy_traffic": True,
                "naiveproxy_traffic_before": {
                    "old": {"uplink": 100, "downlink": 250},
                    "new_exists": True,
                    "new": {"uplink": 5, "downlink": 10},
                },
            },
        }
    )

    assert state["clients"] == {
        "alice": {"uplink": 105, "downlink": 260},
        "bob": {"uplink": 5, "downlink": 10},
    }
    assert state["generation_id"] == "a" * 32
    assert saved == [state]


def test_naiveproxy_traffic_recovery_restores_key_after_partial_write(monkeypatch):
    from services.naiveproxy import traffic

    state = {
        "files": {"123": 789},
        "clients": {"bob": {"uplink": 105, "downlink": 260}},
    }
    saved = []
    monkeypatch.setattr(traffic, "load_naiveproxy_traffic_state", lambda: state)
    monkeypatch.setattr(
        traffic,
        "save_naiveproxy_traffic_state",
        lambda current: saved.append(current.copy()),
    )

    journal._restore_naiveproxy_traffic(
        {
            "old_name": "alice",
            "new_name": "bob",
            "targets": {
                "naiveproxy_traffic": True,
                "naiveproxy_traffic_before": {
                    "old": {"uplink": 100, "downlink": 250},
                    "new_exists": False,
                    "new": None,
                },
            },
        }
    )

    assert state == {
        "files": {"123": 789},
        "clients": {"alice": {"uplink": 105, "downlink": 260}},
    }
    assert saved == [state]


def test_bindings_recovery_restores_only_affected_chats(monkeypatch):
    from data import storage

    current = {
        "100": ["bob", "other"],
        "200": ["unrelated"],
    }
    saved = []
    monkeypatch.setattr(storage, "load_client_bindings", lambda: current)
    monkeypatch.setattr(
        storage, "save_client_bindings", lambda value: saved.append(value)
    )

    journal._restore_bindings(
        {
            "targets": {
                "bindings_before": {"100": ["alice", "other"]},
            }
        }
    )

    assert current == {
        "100": ["alice", "other"],
        "200": ["unrelated"],
    }
    assert saved == [current]


def test_awg_recovery_restores_registry_and_public_key_matched_peer(monkeypatch):
    from data import storage
    from services.awg import config_manager

    registry = {"bob": {"pubkey": "public-key", "ip": "10.0.0.2"}}
    content = {"peers": [SimpleNamespace(name="bob", public_key="public-key")]}
    saved_registry = []
    renamed = []

    monkeypatch.setattr(storage, "load_awg_registry", lambda: registry)
    monkeypatch.setattr(
        storage, "save_awg_registry", lambda value: saved_registry.append(value)
    )
    monkeypatch.setattr(config_manager, "load_awg_config", lambda: "config")
    monkeypatch.setattr(
        config_manager, "parse_awg_peers", lambda _config: content["peers"]
    )

    def rename(old, new):
        renamed.append((old, new))
        content["peers"] = [SimpleNamespace(name=new, public_key="public-key")]
        return True

    monkeypatch.setattr(config_manager, "rename_peer_in_config", rename)

    journal._restore_awg(
        {
            "old_name": "alice",
            "new_name": "bob",
            "targets": {"awg": True, "awg_public_key": "public-key"},
        }
    )

    assert registry == {"alice": {"pubkey": "public-key", "ip": "10.0.0.2"}}
    assert saved_registry == [registry]
    assert renamed == [("bob", "alice")]


def test_hysteria_recovery_reverses_name_and_restores_service_state(monkeypatch):
    from services.hysteria import client_manager, config_manager

    calls = []
    monkeypatch.setattr(config_manager, "load_hysteria_config", lambda: {})
    monkeypatch.setattr(
        config_manager, "get_hysteria_users", lambda _config: {"bob": "p"}
    )
    monkeypatch.setattr(
        client_manager,
        "restore_hysteria_user_name",
        lambda old, new, **kwargs: calls.append(
            ("rename", old, new, kwargs["service_was_active"])
        )
        or True,
    )
    monkeypatch.setattr(
        client_manager,
        "restore_hysteria_service_state",
        lambda active: calls.append(("service", active)),
    )

    journal._restore_hysteria(
        {
            "old_name": "alice",
            "new_name": "bob",
            "targets": {
                "hysteria": True,
                "service_states": {"hysteria": False},
            },
        }
    )

    assert calls == [("rename", "bob", "alice", False), ("service", False)]


def test_naiveproxy_recovery_reverses_name_and_restores_service_state(monkeypatch):
    from services.naiveproxy import client_manager, config_manager

    calls = []
    monkeypatch.setattr(
        config_manager, "load_naive_config", lambda: {"users": {"bob": "password"}}
    )
    monkeypatch.setattr(
        client_manager,
        "restore_naiveproxy_user_name",
        lambda old, new, **kwargs: calls.append(
            ("rename", old, new, kwargs["service_was_active"])
        )
        or True,
    )
    monkeypatch.setattr(
        client_manager,
        "restore_naiveproxy_service_state",
        lambda active: calls.append(("service", active)),
    )

    journal._restore_naiveproxy(
        {
            "old_name": "alice",
            "new_name": "bob",
            "targets": {
                "naiveproxy": True,
                "service_states": {"naiveproxy": True},
            },
        }
    )

    assert calls == [("rename", "bob", "alice", True), ("service", True)]


def test_xray_recovery_uses_preserve_policy_and_restores_service_state(monkeypatch):
    from services.xray import config_manager, config_transaction
    from utils import service_control

    current = {"inbounds": []}
    calls = []
    monkeypatch.setattr(config_manager, "load_xray_config", lambda: current)
    monkeypatch.setattr(config_manager, "get_all_vless_clients", lambda _cfg: ["bob"])
    monkeypatch.setattr(
        config_manager,
        "rename_client_in_config",
        lambda candidate, old, new: calls.append(("rename", old, new)) or True,
    )
    monkeypatch.setattr(
        config_transaction,
        "apply_xray_config",
        lambda candidate, **kwargs: calls.append(("apply", kwargs["service_policy"])),
    )
    monkeypatch.setattr(service_control, "get_service_state", lambda _service: "active")

    journal._restore_xray(
        {
            "old_name": "alice",
            "new_name": "bob",
            "targets": {
                "xray": True,
                "service_states": {"xray": True},
            },
        }
    )

    assert calls == [("rename", "bob", "alice"), ("apply", "preserve")]


def test_recovery_keeps_journal_when_restore_fails(monkeypatch, tmp_path):
    path, record = _prepare(monkeypatch, tmp_path, _targets())
    monkeypatch.setattr(
        journal,
        "_restore_bindings",
        Mock(side_effect=RuntimeError("storage unavailable")),
    )

    with pytest.raises(RuntimeError, match="storage unavailable"):
        journal.recover_pending_client_rename()

    assert journal.load_pending_client_rename() == record


def test_recovery_retries_completed_steps_after_midway_failure(
    monkeypatch, tmp_path
):
    path, record = _prepare(monkeypatch, tmp_path, _targets())
    calls = []
    attempts = 0

    def restore_bindings(_record):
        calls.append("bindings")

    def restore_usage(_record):
        nonlocal attempts
        attempts += 1
        calls.append("usage")
        if attempts == 1:
            raise RuntimeError("usage store temporarily unavailable")

    monkeypatch.setattr(journal, "_restore_bindings", restore_bindings)
    monkeypatch.setattr(journal, "_restore_usage", restore_usage)

    with pytest.raises(RuntimeError, match="temporarily unavailable"):
        journal.recover_pending_client_rename()

    assert journal.load_pending_client_rename() == record
    assert path.exists()
    assert calls == ["bindings", "usage"]

    assert journal.recover_pending_client_rename() is True

    assert calls == ["bindings", "usage", "bindings", "usage"]
    assert journal.load_pending_client_rename() is None
    assert not path.exists()


def test_recovery_clears_journal_after_all_restore_steps(monkeypatch, tmp_path):
    path, record = _prepare(monkeypatch, tmp_path, _targets())

    assert journal.recover_pending_client_rename() is True
    assert journal.load_pending_client_rename() is None
    assert not path.exists()

def test_xray_recovery_restarts_active_service_if_config_is_already_restored(
    monkeypatch,
):
    from services.xray import config_manager, config_transaction
    from utils import service_control

    current = {"inbounds": []}
    restart = Mock()
    monkeypatch.setattr(config_manager, "load_xray_config", lambda: current)
    monkeypatch.setattr(config_manager, "get_all_vless_clients", lambda _cfg: ["alice"])
    apply = Mock()
    monkeypatch.setattr(config_transaction, "apply_xray_config", apply)
    monkeypatch.setattr(service_control, "get_service_state", lambda _service: "active")
    monkeypatch.setattr(service_control, "restart_service", restart)

    journal._restore_xray(
        {
            "old_name": "alice",
            "new_name": "bob",
            "targets": {
                "xray": True,
                "service_states": {"xray": True},
            },
        }
    )

    apply.assert_not_called()
    restart.assert_called_once_with("xray")


def test_naiveproxy_traffic_recovery_rejects_corrupt_counters_without_mutation(
    monkeypatch,
):
    from services.naiveproxy import traffic

    state = {
        "files": {"123": 789},
        "clients": {
            "alice": {"uplink": "100", "downlink": 250},
            "bob": {"uplink": 5, "downlink": 10},
        },
    }
    original = {
        "files": {"123": 789},
        "clients": {
            "alice": {"uplink": "100", "downlink": 250},
            "bob": {"uplink": 5, "downlink": 10},
        },
    }
    monkeypatch.setattr(traffic, "collect_access_log_traffic", lambda *_args: None)
    monkeypatch.setattr(traffic, "load_naiveproxy_traffic_state", lambda: state)
    save = Mock()
    monkeypatch.setattr(traffic, "save_naiveproxy_traffic_state", save)

    with pytest.raises(ValueError, match="счётчика NaiveProxy traffic"):
        journal._restore_naiveproxy_traffic(
            {
                "old_name": "alice",
                "new_name": "bob",
                "targets": {
                    "naiveproxy_traffic": True,
                    "naiveproxy_traffic_before": {
                        "old": {"uplink": 100, "downlink": 250},
                        "new_exists": False,
                        "new": None,
                    },
                },
            }
        )

    assert state == original
    save.assert_not_called()



def test_loads_legacy_schema_v1_pending_rename_journal(monkeypatch, tmp_path):
    import json

    path = tmp_path / "client_rename_journal.json"
    record = {
        "schema_version": 1,
        "operation_id": "a" * 32,
        "action": "rename_client",
        "old_name": "alice",
        "new_name": "bob",
        "created_at": "2027-01-01T00:00:00+00:00",
        "targets": _targets(naiveproxy_traffic=True),
    }
    path.write_text(json.dumps(record), encoding="utf-8")
    path.chmod(0o600)
    monkeypatch.setattr(journal, "JOURNAL_PATH", path)

    assert journal.load_pending_client_rename() == record


def test_legacy_schema_v1_traffic_recovery_merges_old_and_new_keys(
    monkeypatch,
):
    from services.naiveproxy import traffic

    state = {
        "clients": {
            "alice": {"uplink": 100, "downlink": 200},
            "bob": {"uplink": 10, "downlink": 20},
        }
    }
    saved = []
    monkeypatch.setattr(
        traffic,
        "collect_access_log_traffic",
        lambda *_args: None,
    )
    monkeypatch.setattr(traffic, "load_naiveproxy_traffic_state", lambda: state)
    monkeypatch.setattr(
        traffic,
        "save_naiveproxy_traffic_state",
        lambda value: saved.append(value),
    )

    journal._restore_naiveproxy_traffic(
        {
            "schema_version": 1,
            "old_name": "alice",
            "new_name": "bob",
            "targets": {"naiveproxy_traffic": True},
        }
    )

    assert saved == [state]
    assert state["clients"] == {
        "alice": {"uplink": 110, "downlink": 220},
    }

def test_awg_recovery_retries_after_registry_restore_but_config_restore_fails(
    monkeypatch,
):
    from data import storage
    from services.awg import config_manager

    registry = {"bob": {"pubkey": "public-key", "ip": "10.0.0.2"}}
    peer_name = {"value": "bob"}
    attempts = []

    monkeypatch.setattr(storage, "load_awg_registry", lambda: registry)
    def save_registry(value):
        snapshot = {name: dict(entry) for name, entry in value.items()}
        registry.clear()
        registry.update(snapshot)

    monkeypatch.setattr(storage, "save_awg_registry", save_registry)
    monkeypatch.setattr(config_manager, "load_awg_config", lambda: "config")
    monkeypatch.setattr(
        config_manager,
        "parse_awg_peers",
        lambda _config: [
            SimpleNamespace(name=peer_name["value"], public_key="public-key")
        ],
    )

    def rename_peer(old_name, new_name):
        attempts.append((old_name, new_name))
        assert (old_name, new_name) == ("bob", "alice")
        # Simulate the atomic config replacement succeeding, followed by an
        # fsync/verification error that makes the caller believe it failed.
        peer_name["value"] = new_name
        if len(attempts) == 1:
            raise OSError("config fsync failed after replace")
        return True

    monkeypatch.setattr(config_manager, "rename_peer_in_config", rename_peer)
    record = {
        "old_name": "alice",
        "new_name": "bob",
        "targets": {"awg": True, "awg_public_key": "public-key"},
    }

    with pytest.raises(OSError, match="fsync failed after replace"):
        journal._restore_awg(record)

    # Both persistent stores may already contain the restored identity even
    # though the first recovery attempt raised after the config replacement.
    assert registry == {"alice": {"pubkey": "public-key", "ip": "10.0.0.2"}}
    assert peer_name["value"] == "alice"

    # A retry recognizes the fully restored state and does not rename twice.
    journal._restore_awg(record)

    assert registry == {"alice": {"pubkey": "public-key", "ip": "10.0.0.2"}}
    assert peer_name["value"] == "alice"
    assert attempts == [("bob", "alice")]
