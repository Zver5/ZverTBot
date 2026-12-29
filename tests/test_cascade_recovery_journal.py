import json
import os

import pytest

from services.cascade import recovery_journal


def test_recovery_journal_records_and_loads_a_valid_incident(tmp_path, monkeypatch):
    path = tmp_path / "vpn_cascade_recovery.json"
    monkeypatch.setattr(recovery_journal, "JOURNAL_PATH", path)

    record = recovery_journal.record_cascade_recovery_required(
        "chain-123",
        "rollback_failed",
        "ОШИБКИ ОТКАТА: восстановление config.json",
    )

    assert recovery_journal.load_pending_cascade_recovery() == record
    assert recovery_journal.has_pending_cascade_recovery() is True
    assert os.stat(path).st_mode & 0o777 == 0o600


def test_recovery_journal_rejects_overwriting_an_unresolved_incident(
    tmp_path, monkeypatch
):
    path = tmp_path / "vpn_cascade_recovery.json"
    monkeypatch.setattr(recovery_journal, "JOURNAL_PATH", path)
    original = recovery_journal.record_cascade_recovery_required(
        "chain-123", "cleanup_failed", "registry cleanup failed"
    )

    with pytest.raises(RuntimeError, match="Нельзя перезаписать"):
        recovery_journal.record_cascade_recovery_required(
            "chain-456", "rollback_failed", "another failure"
        )

    assert recovery_journal.load_pending_cascade_recovery() == original


def test_recovery_journal_clear_requires_matching_operation_and_chain(
    tmp_path, monkeypatch
):
    path = tmp_path / "vpn_cascade_recovery.json"
    monkeypatch.setattr(recovery_journal, "JOURNAL_PATH", path)
    record = recovery_journal.record_cascade_recovery_required(
        "chain-123", "rollback_failed", "rollback failed"
    )

    with pytest.raises(RuntimeError, match="чужой"):
        recovery_journal.clear_pending_cascade_recovery(
            record["operation_id"], "chain-456"
        )

    assert path.exists()
    recovery_journal.clear_pending_cascade_recovery(
        record["operation_id"], "chain-123"
    )
    assert recovery_journal.load_pending_cascade_recovery() is None
    assert not path.exists()


def test_manual_cascade_acknowledgement_can_clear_other_pending_journal(
    tmp_path, monkeypatch
):
    from services import client_delete_journal

    path = tmp_path / "vpn_cascade_recovery.json"
    monkeypatch.setattr(recovery_journal, "JOURNAL_PATH", path)
    record = recovery_journal.record_cascade_recovery_required(
        "chain-123", "rollback_failed", "rollback failed"
    )
    monkeypatch.setattr(
        client_delete_journal, "has_pending_delete", lambda: True
    )

    recovery_journal.clear_pending_cascade_recovery(
        record["operation_id"], record["chain_id"]
    )

    assert recovery_journal.load_pending_cascade_recovery() is None


def test_recovery_journal_rejects_symlink_and_corrupt_json(tmp_path, monkeypatch):
    path = tmp_path / "vpn_cascade_recovery.json"
    target = tmp_path / "target.json"
    target.write_text("{}", encoding="utf-8")
    path.symlink_to(target)
    monkeypatch.setattr(recovery_journal, "JOURNAL_PATH", path)

    with pytest.raises(RuntimeError, match="символьной ссылкой"):
        recovery_journal.load_pending_cascade_recovery()

    path.unlink()
    path.write_text("{broken", encoding="utf-8")
    path.chmod(0o600)
    with pytest.raises(RuntimeError, match="Не удалось прочитать"):
        recovery_journal.load_pending_cascade_recovery()


def test_recovery_journal_sanitizes_control_characters(tmp_path, monkeypatch):
    path = tmp_path / "vpn_cascade_recovery.json"
    monkeypatch.setattr(recovery_journal, "JOURNAL_PATH", path)

    record = recovery_journal.record_cascade_recovery_required(
        "chain-123", "rollback_failed", "bad\x00diagnostic"
    )

    assert record["details"] == "bad diagnostic"
    assert recovery_journal.load_pending_cascade_recovery() == record


def test_recovery_journal_records_intent_and_completes_only_matching_operation(
    tmp_path, monkeypatch
):
    path = tmp_path / "vpn_cascade_recovery.json"
    monkeypatch.setattr(recovery_journal, "JOURNAL_PATH", path)

    record = recovery_journal.begin_cascade_operation(
        "chain-123", "Preparing Entry -> Exit for alice"
    )

    assert record["status"] == "in_progress"
    assert record["failure_type"] is None
    assert recovery_journal.load_pending_cascade_recovery() == record

    with pytest.raises(RuntimeError, match="чужой"):
        recovery_journal.complete_cascade_operation(
            "0" * 32, "chain-123"
        )

    assert path.exists()
    recovery_journal.complete_cascade_operation(
        record["operation_id"], "chain-123"
    )
    assert recovery_journal.load_pending_cascade_recovery() is None
    assert not path.exists()


def test_recovery_journal_promotes_intent_to_manual_recovery(tmp_path, monkeypatch):
    path = tmp_path / "vpn_cascade_recovery.json"
    monkeypatch.setattr(recovery_journal, "JOURNAL_PATH", path)
    intent = recovery_journal.begin_cascade_operation(
        "chain-123", "Preparing cascade"
    )

    failed = recovery_journal.record_cascade_recovery_required(
        "chain-123",
        "rollback_failed",
        "Xray config rollback failed",
        operation_id=intent["operation_id"],
    )

    assert failed["operation_id"] == intent["operation_id"]
    assert failed["status"] == "recovery_required"
    assert failed["failure_type"] == "rollback_failed"
    assert recovery_journal.load_pending_cascade_recovery() == failed

    with pytest.raises(RuntimeError, match="ручного восстановления"):
        recovery_journal.complete_cascade_operation(
            intent["operation_id"], "chain-123"
        )


def test_recovery_journal_supports_legacy_incident_records(tmp_path, monkeypatch):
    path = tmp_path / "vpn_cascade_recovery.json"
    monkeypatch.setattr(recovery_journal, "JOURNAL_PATH", path)
    legacy = {
        "schema_version": 1,
        "operation_id": "1" * 32,
        "action": "cascade_setup",
        "chain_id": "chain-legacy",
        "failure_type": "cleanup_failed",
        "created_at": "2026-12-28T12:00:00+00:00",
        "details": "legacy cleanup failure",
    }
    path.write_text(
        json.dumps(legacy),
        encoding="utf-8",
    )
    path.chmod(0o600)

    record = recovery_journal.load_pending_cascade_recovery()

    assert record["status"] == "recovery_required"
    assert record["failure_type"] == "cleanup_failed"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("schema_version", []),
        ("status", {}),
    ],
)
def test_recovery_journal_rejects_wrong_field_types(
    tmp_path, monkeypatch, field, value
):
    path = tmp_path / "vpn_cascade_recovery.json"
    monkeypatch.setattr(recovery_journal, "JOURNAL_PATH", path)
    record = {
        "schema_version": 2,
        "operation_id": "a" * 32,
        "action": "cascade_setup",
        "chain_id": "chain-123",
        "status": "in_progress",
        "failure_type": None,
        "created_at": "2026-12-28T12:00:00+00:00",
        "details": "Preparing cascade",
    }
    record[field] = value
    path.write_text(json.dumps(record), encoding="utf-8")
    path.chmod(0o600)

    with pytest.raises(RuntimeError):
        recovery_journal.load_pending_cascade_recovery()



def test_begin_operation_write_failure_leaves_no_intent(tmp_path, monkeypatch):
    path = tmp_path / "vpn_cascade_recovery.json"
    monkeypatch.setattr(recovery_journal, "JOURNAL_PATH", path)

    def fail_atomic_write(*args, **kwargs):
        raise OSError("atomic replace failed")

    monkeypatch.setattr(recovery_journal, "atomic_write", fail_atomic_write)

    with pytest.raises(OSError, match="atomic replace failed"):
        recovery_journal.begin_cascade_operation(
            "chain-123",
            "Preparing Entry -> Exit",
        )

    assert not path.exists()
    assert recovery_journal.load_pending_cascade_recovery() is None


def test_complete_operation_keeps_intent_when_unlink_fails(
    tmp_path, monkeypatch
):
    path = tmp_path / "vpn_cascade_recovery.json"
    monkeypatch.setattr(recovery_journal, "JOURNAL_PATH", path)
    intent = recovery_journal.begin_cascade_operation(
        "chain-123",
        "Preparing Entry -> Exit",
    )
    original_unlink = recovery_journal.Path.unlink

    def fail_journal_unlink(self, *args, **kwargs):
        if self == path:
            raise OSError("journal unlink failed")
        return original_unlink(self, *args, **kwargs)

    monkeypatch.setattr(
        recovery_journal.Path,
        "unlink",
        fail_journal_unlink,
    )

    with pytest.raises(OSError, match="journal unlink failed"):
        recovery_journal.complete_cascade_operation(
            intent["operation_id"],
            "chain-123",
        )

    assert path.exists()
    assert recovery_journal.load_pending_cascade_recovery() == intent


def test_failed_recovery_promotion_preserves_original_intent(
    tmp_path, monkeypatch
):
    path = tmp_path / "vpn_cascade_recovery.json"
    monkeypatch.setattr(recovery_journal, "JOURNAL_PATH", path)
    intent = recovery_journal.begin_cascade_operation(
        "chain-123",
        "Preparing Entry -> Exit",
    )

    def fail_atomic_write(*args, **kwargs):
        raise OSError("journal disk full")

    monkeypatch.setattr(recovery_journal, "atomic_write", fail_atomic_write)

    with pytest.raises(OSError, match="journal disk full"):
        recovery_journal.record_cascade_recovery_required(
            "chain-123",
            "rollback_failed",
            "Xray rollback failed",
            operation_id=intent["operation_id"],
        )

    pending = recovery_journal.load_pending_cascade_recovery()
    assert pending == intent
    assert pending["status"] == "in_progress"
