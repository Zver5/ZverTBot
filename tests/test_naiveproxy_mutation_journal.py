import stat
from copy import deepcopy

from services import naiveproxy_mutation_journal as journal
from services.native_mutation import NativeJournalPublicationError


def sample_config(users=None):
    return {
        "host": "203.0.113.10",
        "port": 8443,
        "certificate": "/etc/hysteria/certs/current/fullchain.pem",
        "private_key": "/etc/hysteria/certs/current/privkey.pem",
        "web_root": "/var/www/naiveproxy",
        "users": dict(users or {"alice": "p" * 32}),
    }


def setup_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(
        journal,
        "JOURNAL_PATH",
        tmp_path / "naiveproxy_mutation.json",
    )
    monkeypatch.setattr(journal, "SNAPSHOT_DIR", tmp_path / "snapshots")


def test_prepare_writes_private_naiveproxy_snapshot_and_metadata_journal(
    tmp_path,
    monkeypatch,
):
    setup_paths(tmp_path, monkeypatch)
    config = sample_config()
    caddyfile = "old Caddyfile with password " + "p" * 32

    record = journal.prepare_naiveproxy_mutation(
        "bob",
        config,
        caddyfile,
        service_was_active=True,
    )

    snapshot_path = journal.SNAPSHOT_DIR / record["snapshot_file"]
    assert stat.S_IMODE(journal.JOURNAL_PATH.stat().st_mode) == 0o600
    assert stat.S_IMODE(snapshot_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(journal.SNAPSHOT_DIR.stat().st_mode) == 0o700
    stored = journal.load_naiveproxy_snapshot(record)
    assert stored == {"config": config, "caddyfile": caddyfile}
    assert journal.has_pending_naiveproxy_mutation()


def test_committed_naiveproxy_journal_can_be_cleared(tmp_path, monkeypatch):
    setup_paths(tmp_path, monkeypatch)
    record = journal.prepare_naiveproxy_mutation(
        "bob",
        sample_config(),
        "old Caddyfile",
        service_was_active=False,
    )

    journal.set_naiveproxy_mutation_phase(record["operation_id"], "committed")

    assert journal.has_pending_naiveproxy_mutation() is False
    journal.clear_pending_naiveproxy_mutation(record["operation_id"])
    assert journal.load_pending_naiveproxy_mutation() is None


def test_snapshot_is_removed_before_terminal_journal(tmp_path, monkeypatch):
    setup_paths(tmp_path, monkeypatch)
    record = journal.prepare_naiveproxy_mutation(
        "bob", sample_config(), "old Caddyfile", service_was_active=False
    )
    journal.set_naiveproxy_mutation_phase(record["operation_id"], "committed")
    snapshot_path = journal.SNAPSHOT_DIR / record["snapshot_file"]
    journal_path = journal.JOURNAL_PATH
    fsync_states = []
    original_fsync = journal.os.fsync

    def observe_fsync(fd):
        fsync_states.append((snapshot_path.exists(), journal_path.exists()))
        original_fsync(fd)

    monkeypatch.setattr(journal.os, "fsync", observe_fsync)
    journal.clear_pending_naiveproxy_mutation(record["operation_id"])

    assert fsync_states == [(False, True), (False, False)]


def test_recovery_restores_json_caddyfile_and_active_service_state(
    tmp_path,
    monkeypatch,
):
    setup_paths(tmp_path, monkeypatch)
    original_config = sample_config()
    original_caddyfile = "old-caddyfile"
    record = journal.prepare_naiveproxy_mutation(
        "bob",
        original_config,
        original_caddyfile,
        service_was_active=True,
    )
    state = {
        "config": sample_config({"alice": "p" * 32, "bob": "q" * 32}),
        "active": False,
        "caddyfile": "partially-applied",
        "restarts": 0,
    }

    from services.naiveproxy import client_manager, config_manager

    caddyfile = tmp_path / "Caddyfile"
    caddyfile.write_text(state["caddyfile"], encoding="utf-8")
    monkeypatch.setattr(client_manager, "CADDYFILE", caddyfile)
    monkeypatch.setattr(
        config_manager,
        "load_naive_config",
        lambda: deepcopy(state["config"]),
    )
    monkeypatch.setattr(
        config_manager,
        "save_naive_config",
        lambda value: state.update(config=deepcopy(value)),
    )
    monkeypatch.setattr(client_manager, "_service_is_active", lambda: state["active"])

    def atomic_write(path, value, *, mode=None):
        path.write_text(value, encoding="utf-8")
        state["caddyfile"] = value

    def restart():
        state["active"] = True
        state["restarts"] += 1

    monkeypatch.setattr(journal, "atomic_write", atomic_write)
    monkeypatch.setattr(client_manager, "_restart_service", restart)

    assert journal.recover_pending_naiveproxy_mutation() is True
    assert state["config"] == original_config
    assert caddyfile.read_text(encoding="utf-8") == original_caddyfile
    assert state["active"] is True
    assert state["restarts"] == 1
    assert journal.load_pending_naiveproxy_mutation() is None
    assert not (journal.SNAPSHOT_DIR / record["snapshot_file"]).exists()


def test_recovery_failure_keeps_naiveproxy_journal_for_retry(
    tmp_path,
    monkeypatch,
):
    setup_paths(tmp_path, monkeypatch)
    record = journal.prepare_naiveproxy_mutation(
        "bob",
        sample_config(),
        "old-caddyfile",
        service_was_active=True,
    )
    from services.naiveproxy import client_manager, config_manager

    caddyfile = tmp_path / "Caddyfile"
    caddyfile.write_text("changed", encoding="utf-8")
    monkeypatch.setattr(client_manager, "CADDYFILE", caddyfile)
    monkeypatch.setattr(config_manager, "load_naive_config", sample_config)
    monkeypatch.setattr(config_manager, "save_naive_config", lambda _value: None)
    monkeypatch.setattr(client_manager, "_service_is_active", lambda: False)
    monkeypatch.setattr(
        client_manager,
        "_restart_service",
        lambda: (_ for _ in ()).throw(RuntimeError("restart unavailable")),
    )
    monkeypatch.setattr(
        journal,
        "atomic_write",
        lambda path, value: path.write_text(value, encoding="utf-8"),
    )

    import pytest

    with pytest.raises(RuntimeError, match="restart unavailable"):
        journal.recover_pending_naiveproxy_mutation()

    pending = journal.load_pending_naiveproxy_mutation()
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
        journal.prepare_naiveproxy_mutation(
            "bob", sample_config(), "old Caddyfile", service_was_active=False
        )

    assert error.value.operation_id
    pending = journal.load_pending_naiveproxy_mutation()
    assert pending is not None
    assert journal.load_naiveproxy_snapshot(pending) == {
        "config": sample_config(),
        "caddyfile": "old Caddyfile",
    }

