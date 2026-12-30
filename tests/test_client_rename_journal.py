import json
import stat

import pytest

from services import client_rename_journal as journal


def test_prepare_rename_persists_intent_with_private_permissions(tmp_path, monkeypatch):
    path = tmp_path / "client_rename_journal.json"
    monkeypatch.setattr(journal, "JOURNAL_PATH", path)

    record = journal.prepare_rename(
        "alice",
        "bob",
        ["vless", "awg"],
        awg_public_key="PUBLIC_KEY",
    )

    assert json.loads(path.read_text(encoding="utf-8")) == record
    assert record["phase"] == "prepared"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert "password" not in record
    assert "private_key" not in record


def test_prepare_rename_refuses_to_overwrite_pending_operation(tmp_path, monkeypatch):
    monkeypatch.setattr(
        journal,
        "JOURNAL_PATH",
        tmp_path / "client_rename_journal.json",
    )
    first = journal.prepare_rename("alice", "bob", ["vless"])

    with pytest.raises(RuntimeError, match="незавершённое переименование"):
        journal.prepare_rename("carol", "dave", ["awg"], awg_public_key="KEY")

    assert journal.load_pending_rename() == first


@pytest.mark.parametrize(
    "protocols,public_key",
    [
        (["awg"], None),
        (["vless", "vless"], None),
        (["invalid"], None),
        (["vless"], "unexpected"),
    ],
)
def test_prepare_rename_rejects_invalid_protocol_metadata(
    tmp_path,
    monkeypatch,
    protocols,
    public_key,
):
    monkeypatch.setattr(
        journal,
        "JOURNAL_PATH",
        tmp_path / "client_rename_journal.json",
    )

    kwargs = {}
    if public_key is not None:
        kwargs["awg_public_key"] = public_key
    with pytest.raises(RuntimeError):
        journal.prepare_rename("alice", "bob", protocols, **kwargs)

    assert journal.load_pending_rename() is None


def test_load_pending_rename_fails_closed_on_corrupt_json(tmp_path, monkeypatch):
    path = tmp_path / "client_rename_journal.json"
    path.write_text("{broken", encoding="utf-8")
    path.chmod(0o600)
    monkeypatch.setattr(journal, "JOURNAL_PATH", path)

    with pytest.raises(RuntimeError, match="Не удалось прочитать журнал"):
        journal.load_pending_rename()


def test_load_pending_rename_rejects_symlink(tmp_path, monkeypatch):
    target = tmp_path / "target.json"
    target.write_text("{}", encoding="utf-8")
    path = tmp_path / "client_rename_journal.json"
    path.symlink_to(target)
    monkeypatch.setattr(journal, "JOURNAL_PATH", path)

    with pytest.raises(RuntimeError, match="символьной ссылкой"):
        journal.load_pending_rename()


def test_recovery_rolls_forward_prepared_rename_and_clears_journal(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(
        journal,
        "JOURNAL_PATH",
        tmp_path / "client_rename_journal.json",
    )
    record = journal.prepare_rename("alice", "bob", ["vless"])
    recovered = []

    import services.client_service as client_service

    monkeypatch.setattr(
        client_service,
        "_recover_client_rename",
        lambda pending: recovered.append(pending["operation_id"]),
    )

    assert journal.recover_pending_client_rename() is True
    assert recovered == [record["operation_id"]]
    assert journal.load_pending_rename() is None


def test_recovery_keeps_journal_when_roll_forward_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(
        journal,
        "JOURNAL_PATH",
        tmp_path / "client_rename_journal.json",
    )
    record = journal.prepare_rename("alice", "bob", ["vless"])

    import services.client_service as client_service

    monkeypatch.setattr(
        client_service,
        "_recover_client_rename",
        lambda _pending: (_ for _ in ()).throw(RuntimeError("xray unavailable")),
    )

    with pytest.raises(RuntimeError, match="xray unavailable"):
        journal.recover_pending_client_rename()

    pending = journal.load_pending_rename()
    assert pending is not None
    assert pending["operation_id"] == record["operation_id"]
    assert pending["phase"] == "prepared"


def test_recovery_only_clears_committed_rename(tmp_path, monkeypatch):
    monkeypatch.setattr(
        journal,
        "JOURNAL_PATH",
        tmp_path / "client_rename_journal.json",
    )
    record = journal.prepare_rename("alice", "bob", ["vless"])
    journal.commit_rename(record["operation_id"])

    import services.client_service as client_service

    monkeypatch.setattr(
        client_service,
        "_recover_client_rename",
        lambda _pending: (_ for _ in ()).throw(AssertionError("already committed")),
    )

    assert journal.recover_pending_client_rename() is True
    assert journal.load_pending_rename() is None


def test_clear_pending_rename_requires_commit(tmp_path, monkeypatch):
    monkeypatch.setattr(
        journal,
        "JOURNAL_PATH",
        tmp_path / "client_rename_journal.json",
    )
    record = journal.prepare_rename("alice", "bob", [])

    with pytest.raises(RuntimeError, match="до фиксации"):
        journal.clear_pending_rename(record["operation_id"])

    journal.commit_rename(record["operation_id"])
    journal.clear_pending_rename(record["operation_id"])
    assert journal.load_pending_rename() is None

def test_prepare_rename_persists_metadata_presence_flags(tmp_path, monkeypatch):
    monkeypatch.setattr(
        journal,
        "JOURNAL_PATH",
        tmp_path / "client_rename_journal.json",
    )

    record = journal.prepare_rename(
        "alice",
        "bob",
        [],
        usage_present=True,
        bindings_present=True,
        bindings_target_present=True,
    )

    assert record["usage_present"] is True
    assert record["bindings_present"] is True
    assert record["bindings_target_present"] is True
