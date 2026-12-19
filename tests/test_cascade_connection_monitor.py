from datetime import datetime

from services.cascade import connection_monitor as monitor

CHAIN_ID = "11111111111111111111111111111111"
TAG = f"zvertbot-cascade-{CHAIN_ID}"

CREDENTIALS = {
    "address": "203.0.113.10",
    "port": 443,
    "uuid": "11111111-1111-4111-8111-111111111111",
    "flow": "",
    "server_name": "example.com",
    "public_key": "public-key",
    "short_id": "12345678",
}

OUTBOUND = {"tag": TAG, "protocol": "vless"}


def setup_monitor(monkeypatch, *, chain=None, config=None):
    if chain is None:
        chain = {"enabled": True, "status": "active"}

    if config is None:
        config = {"outbounds": [OUTBOUND]}

    saved = []
    deleted = []

    monkeypatch.setattr(
        monitor,
        "load_registry",
        lambda: {"chains": {CHAIN_ID: chain}},
    )
    monkeypatch.setattr(
        monitor.config_manager,
        "load_xray_config",
        lambda: config,
    )
    monkeypatch.setattr(
        monitor,
        "get_cascade_credentials",
        lambda chain_id: CREDENTIALS,
    )
    monkeypatch.setattr(
        monitor,
        "build_cascade_outbound",
        lambda **kwargs: OUTBOUND,
    )
    monkeypatch.setattr(
        monitor,
        "save_connection_check",
        lambda chain_id, result: saved.append((chain_id, result)),
    )
    monkeypatch.setattr(
        monitor,
        "delete_connection_check",
        lambda chain_id: deleted.append(chain_id),
    )
    monkeypatch.setattr(
        monitor,
        "check_cascade_outbound",
        lambda outbound: {"success": True, "message": "OK"},
    )

    return saved, deleted


def test_monitor_intervals():
    assert monitor.INITIAL_DELAY == 30
    assert monitor.CHECK_INTERVAL == 25 * 60


def test_active_chain_is_checked_and_result_saved(monkeypatch):
    saved, deleted = setup_monitor(monkeypatch)

    monitor.run_connection_checks()

    assert len(saved) == 1
    chain_id, result = saved[0]
    assert chain_id == CHAIN_ID
    assert result["success"] is True
    assert result["message"] == "OK"
    assert datetime.fromisoformat(result["checked_at"]).tzinfo is not None
    assert deleted == []


def test_inactive_chain_skips_xray_config_read(monkeypatch):
    saved, deleted = setup_monitor(
        monkeypatch,
        chain={"enabled": False, "status": "active"},
    )
    config_reads = []

    def track_config_read():
        config_reads.append(True)
        return {"outbounds": [OUTBOUND]}

    monkeypatch.setattr(
        monitor.config_manager,
        "load_xray_config",
        track_config_read,
    )

    monitor.run_connection_checks()

    assert saved == []
    assert deleted == []
    assert config_reads == []


def test_empty_registry_skips_xray_config_read(monkeypatch):
    saved, deleted = setup_monitor(monkeypatch)
    config_reads = []

    monkeypatch.setattr(
        monitor,
        "load_registry",
        lambda: {"chains": {}},
    )

    def track_config_read():
        config_reads.append(True)
        return {"outbounds": [OUTBOUND]}

    monkeypatch.setattr(
        monitor.config_manager,
        "load_xray_config",
        track_config_read,
    )

    monitor.run_connection_checks()

    assert saved == []
    assert deleted == []
    assert config_reads == []


def test_outbound_mismatch_deletes_old_result(monkeypatch):
    saved, deleted = setup_monitor(
        monkeypatch,
        config={"outbounds": [{"tag": TAG, "protocol": "freedom"}]},
    )

    monitor.run_connection_checks()

    assert saved == []
    assert deleted == [CHAIN_ID]


def test_xray_config_read_error_preserves_old_result(monkeypatch):
    saved, deleted = setup_monitor(monkeypatch)

    def fail():
        raise OSError("temporary read error")

    monkeypatch.setattr(monitor.config_manager, "load_xray_config", fail)

    monitor.run_connection_checks()

    assert saved == []
    assert deleted == []


def test_failed_network_check_is_saved_as_down(monkeypatch):
    saved, deleted = setup_monitor(monkeypatch)
    monkeypatch.setattr(
        monitor,
        "check_cascade_outbound",
        lambda outbound: {"success": False, "message": "HTTPS failed"},
    )

    monitor.run_connection_checks()

    assert len(saved) == 1
    assert saved[0][1]["success"] is False
    assert saved[0][1]["message"] == "HTTPS failed"
    assert deleted == []


def test_credentials_read_error_preserves_old_result(monkeypatch):
    saved, deleted = setup_monitor(monkeypatch)

    def fail(chain_id):
        raise OSError("temporary credentials read error")

    monkeypatch.setattr(monitor, "get_cascade_credentials", fail)

    monitor.run_connection_checks()

    assert saved == []
    assert deleted == []


def test_missing_credentials_delete_old_result(monkeypatch):
    saved, deleted = setup_monitor(monkeypatch)
    monkeypatch.setattr(
        monitor,
        "get_cascade_credentials",
        lambda chain_id: None,
    )

    monitor.run_connection_checks()

    assert saved == []
    assert deleted == [CHAIN_ID]
