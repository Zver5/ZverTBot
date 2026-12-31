import stat
from copy import deepcopy

from services import xray_mutation_journal as journal


def sample_config():
    return {
        "inbounds": [
            {
                "protocol": "vless",
                "settings": {
                    "clients": [
                        {
                            "id": "123e4567-e89b-12d3-a456-426614174000",
                            "email": "alice",
                        }
                    ]
                },
            }
        ],
        "outbounds": [],
    }


def setup_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(journal, "JOURNAL_PATH", tmp_path / "xray_mutation.json")
    monkeypatch.setattr(journal, "SNAPSHOT_DIR", tmp_path / "snapshots")


def test_prepare_writes_private_xray_snapshot_and_journal(tmp_path, monkeypatch):
    setup_paths(tmp_path, monkeypatch)
    config = sample_config()

    record = journal.prepare_xray_mutation(
        "bob",
        config,
        service_was_active=True,
    )

    snapshot_path = journal.SNAPSHOT_DIR / record["snapshot_file"]
    assert stat.S_IMODE(journal.JOURNAL_PATH.stat().st_mode) == 0o600
    assert stat.S_IMODE(snapshot_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(journal.SNAPSHOT_DIR.stat().st_mode) == 0o700
    assert journal.load_xray_snapshot(record) == config
    assert journal.has_pending_xray_mutation()


def test_committed_xray_journal_is_not_pending_and_can_be_cleared(
    tmp_path,
    monkeypatch,
):
    setup_paths(tmp_path, monkeypatch)
    record = journal.prepare_xray_mutation(
        "bob",
        sample_config(),
        service_was_active=False,
    )

    journal.set_xray_mutation_phase(record["operation_id"], "committed")

    assert journal.has_pending_xray_mutation() is False
    journal.clear_pending_xray_mutation(record["operation_id"])
    assert journal.load_pending_xray_mutation() is None


def test_recovery_restores_xray_config_and_active_service_state(
    tmp_path,
    monkeypatch,
):
    setup_paths(tmp_path, monkeypatch)
    original = sample_config()
    record = journal.prepare_xray_mutation(
        "alice",
        original,
        service_was_active=True,
    )
    current = deepcopy(original)
    current["inbounds"][0]["settings"]["clients"].append(
        {
            "id": "123e4567-e89b-12d3-a456-426614174001",
            "email": "bob",
        }
    )
    state = {"config": current, "service": "inactive"}
    from services.xray import config_manager, config_transaction
    from utils import service_control

    monkeypatch.setattr(config_manager, "load_xray_config", lambda: deepcopy(state["config"]))
    monkeypatch.setattr(
        config_transaction,
        "apply_xray_config",
        lambda candidate, **_kwargs: state.update(config=deepcopy(candidate)),
    )
    monkeypatch.setattr(
        service_control,
        "get_service_state",
        lambda _service: state["service"],
    )

    def run_systemctl(action, _service, **_kwargs):
        state["service"] = "active" if action == "start" else "inactive"

    monkeypatch.setattr(service_control, "run_systemctl", run_systemctl)

    assert journal.recover_pending_xray_mutation() is True
    assert state["config"] == original
    assert state["service"] == "active"
    assert journal.load_pending_xray_mutation() is None
    assert not (journal.SNAPSHOT_DIR / record["snapshot_file"]).exists()


def test_recovery_failure_keeps_xray_journal_for_retry(tmp_path, monkeypatch):
    setup_paths(tmp_path, monkeypatch)
    record = journal.prepare_xray_mutation(
        "alice",
        sample_config(),
        service_was_active=True,
    )
    from services.xray import config_manager, config_transaction
    from utils import service_control

    monkeypatch.setattr(config_manager, "load_xray_config", sample_config)
    monkeypatch.setattr(config_transaction, "apply_xray_config", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(service_control, "get_service_state", lambda _service: "inactive")
    monkeypatch.setattr(
        service_control,
        "run_systemctl",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("start unavailable")),
    )

    import pytest

    with pytest.raises(RuntimeError, match="start unavailable"):
        journal.recover_pending_xray_mutation()

    pending = journal.load_pending_xray_mutation()
    assert pending is not None
    assert pending["operation_id"] == record["operation_id"]
    assert pending["phase"] == "prepared"
