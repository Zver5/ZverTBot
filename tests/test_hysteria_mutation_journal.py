import json
import stat
from copy import deepcopy

from services.native_mutation import NativeJournalPublicationError
from services import hysteria_mutation_journal as journal


def sample_config():
    return {
        "listen": "0.0.0.0:26882",
        "tls": {"cert": "/cert.pem", "key": "/key.pem", "sniGuard": "dns-san"},
        "auth": {"type": "userpass", "userpass": {"alice": "secret"}},
        "obfs": {"type": "salamander", "salamander": {"password": "obfs"}},
        "trafficStats": {"listen": "127.0.0.1:9999", "secret": "stats"},
    }


def setup_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(journal, "JOURNAL_PATH", tmp_path / "hysteria_mutation.json")
    monkeypatch.setattr(journal, "SNAPSHOT_DIR", tmp_path / "snapshots")


def test_prepare_writes_private_snapshot_and_metadata_only_journal(
    tmp_path,
    monkeypatch,
):
    setup_paths(tmp_path, monkeypatch)
    config = sample_config()

    record = journal.prepare_hysteria_mutation(
        "rotate",
        "alice",
        config,
        service_was_active=True,
    )

    snapshot_path = journal.SNAPSHOT_DIR / record["snapshot_file"]
    assert stat.S_IMODE(journal.JOURNAL_PATH.stat().st_mode) == 0o600
    assert stat.S_IMODE(snapshot_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(journal.SNAPSHOT_DIR.stat().st_mode) == 0o700
    stored_record = json.loads(journal.JOURNAL_PATH.read_text(encoding="utf-8"))
    assert "secret" not in json.dumps(stored_record)
    assert journal.load_hysteria_snapshot(record) == config
    assert journal.has_pending_hysteria_mutation()


def test_committed_journal_is_safe_to_clear_and_not_pending(tmp_path, monkeypatch):
    setup_paths(tmp_path, monkeypatch)
    record = journal.prepare_hysteria_mutation(
        "create",
        "bob",
        sample_config(),
        service_was_active=False,
    )

    journal.set_hysteria_mutation_phase(record["operation_id"], "committed")

    assert journal.has_pending_hysteria_mutation() is False
    journal.clear_pending_hysteria_mutation(record["operation_id"])
    assert journal.load_pending_hysteria_mutation() is None
    assert not (journal.SNAPSHOT_DIR / record["snapshot_file"]).exists()


def test_snapshot_is_removed_before_terminal_journal(tmp_path, monkeypatch):
    setup_paths(tmp_path, monkeypatch)
    record = journal.prepare_hysteria_mutation(
        "create", "bob", sample_config(), service_was_active=False
    )
    journal.set_hysteria_mutation_phase(record["operation_id"], "committed")
    snapshot_path = journal.SNAPSHOT_DIR / record["snapshot_file"]
    journal_path = journal.JOURNAL_PATH
    fsync_states = []
    original_fsync = journal.os.fsync

    def observe_fsync(fd):
        fsync_states.append((snapshot_path.exists(), journal_path.exists()))
        original_fsync(fd)

    monkeypatch.setattr(journal.os, "fsync", observe_fsync)
    journal.clear_pending_hysteria_mutation(record["operation_id"])

    assert fsync_states == [(False, True), (False, False)]


def test_recovery_restores_snapshot_and_original_active_state(
    tmp_path,
    monkeypatch,
):
    setup_paths(tmp_path, monkeypatch)
    original = sample_config()
    record = journal.prepare_hysteria_mutation(
        "rotate",
        "alice",
        original,
        service_was_active=True,
    )
    service = {"active": False, "restarts": 0}
    saved = {}

    from services import hysteria_mutation_journal as journal_module
    from services.hysteria import client_manager, config_manager

    monkeypatch.setattr(
        config_manager,
        "save_hysteria_config",
        lambda value: saved.update(config=deepcopy(value)),
    )
    monkeypatch.setattr(
        config_manager,
        "load_hysteria_config",
        lambda: deepcopy(saved["config"]),
    )
    monkeypatch.setattr(client_manager, "_service_is_active", lambda: service["active"])

    def restart():
        service["active"] = True
        service["restarts"] += 1

    monkeypatch.setattr(client_manager, "_restart_service", restart)
    monkeypatch.setattr(
        client_manager,
        "restore_hysteria_service_state",
        lambda active: service.update(active=active),
    )

    assert journal_module.recover_pending_hysteria_mutation() is True
    assert saved["config"] == original
    assert service == {"active": True, "restarts": 1}
    assert journal.load_pending_hysteria_mutation() is None
    assert not (journal.SNAPSHOT_DIR / record["snapshot_file"]).exists()


def test_recovery_failure_keeps_journal_for_retry(tmp_path, monkeypatch):
    setup_paths(tmp_path, monkeypatch)
    record = journal.prepare_hysteria_mutation(
        "create",
        "bob",
        sample_config(),
        service_was_active=True,
    )

    from services.hysteria import client_manager, config_manager

    monkeypatch.setattr(config_manager, "save_hysteria_config", lambda _value: None)
    monkeypatch.setattr(config_manager, "load_hysteria_config", sample_config)
    monkeypatch.setattr(client_manager, "_service_is_active", lambda: False)
    monkeypatch.setattr(
        client_manager,
        "_restart_service",
        lambda: (_ for _ in ()).throw(RuntimeError("restart unavailable")),
    )

    import pytest

    with pytest.raises(RuntimeError, match="restart unavailable"):
        journal.recover_pending_hysteria_mutation()

    pending = journal.load_pending_hysteria_mutation()
    assert pending is not None
    assert pending["operation_id"] == record["operation_id"]
    assert pending["phase"] == "prepared"


def test_prepare_preserves_snapshot_if_journal_write_fails_after_publish(
    tmp_path, monkeypatch
):
    import pytest

    setup_paths(tmp_path, monkeypatch)
    original_write = journal.atomic_write

    def fail_after_journal_publish(path, content, *, mode=None):
        original_write(path, content, mode=mode)
        if path == journal.JOURNAL_PATH:
            raise OSError("directory fsync failed after journal replacement")

    monkeypatch.setattr(journal, "atomic_write", fail_after_journal_publish)

    with pytest.raises(NativeJournalPublicationError) as error:
        journal.prepare_hysteria_mutation(
            "create", "bob", sample_config(), service_was_active=False
        )

    assert error.value.operation_id
    pending = journal.load_pending_hysteria_mutation()
    assert pending is not None
    assert journal.load_hysteria_snapshot(pending) == sample_config()

