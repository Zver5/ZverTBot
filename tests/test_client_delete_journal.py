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
