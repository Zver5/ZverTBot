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
    from services.cascade import connection_status, credentials, repository

    if chain is None:
        chain = {"enabled": True, "status": "active"}

    if config is None:
        config = {"outbounds": [OUTBOUND]}

    saved = []
    deleted = []

    registry = {"chains": {CHAIN_ID: chain}}
    monkeypatch.setattr(monitor, "load_registry", lambda: registry)
    monkeypatch.setattr(repository, "load_registry", lambda: registry)
    monkeypatch.setattr(
        monitor.config_manager,
        "load_xray_config",
        lambda: config,
    )
    monkeypatch.setattr(
        monitor, "get_cascade_credentials", lambda chain_id: CREDENTIALS
    )
    monkeypatch.setattr(
        credentials, "get_cascade_credentials", lambda chain_id: CREDENTIALS
    )
    monkeypatch.setattr(
        monitor,
        "build_cascade_outbound",
        lambda **kwargs: OUTBOUND,
    )
    monkeypatch.setattr(
        connection_status,
        "save_connection_check",
        lambda chain_id, result: saved.append((chain_id, result)),
    )
    monkeypatch.setattr(
        monitor,
        "delete_connection_check",
        lambda chain_id: deleted.append(chain_id),
    )
    monkeypatch.setattr(
        connection_status,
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

def test_invalidation_failure_for_one_chain_does_not_stop_other_checks(monkeypatch):
    first_id = CHAIN_ID
    second_id = "22222222222222222222222222222222"
    second_tag = f"zvertbot-cascade-{second_id}"
    saved = []
    deleted = []

    registry = {
        "chains": {
            first_id: {"enabled": True, "status": "active"},
            second_id: {"enabled": True, "status": "active"},
        }
    }
    from services.cascade import connection_status, repository

    monkeypatch.setattr(monitor, "load_registry", lambda: registry)
    monkeypatch.setattr(repository, "load_registry", lambda: registry)
    monkeypatch.setattr(
        monitor.config_manager,
        "load_xray_config",
        lambda: {"outbounds": [{"tag": second_tag, "protocol": "vless"}]},
    )
    monkeypatch.setattr(
        monitor,
        "get_cascade_credentials",
        lambda _: CREDENTIALS,
    )
    monkeypatch.setattr(
        monitor,
        "build_cascade_outbound",
        lambda **kwargs: {"tag": kwargs["tag"], "protocol": "vless"},
    )

    def invalidate(chain_id):
        deleted.append(chain_id)
        if chain_id == first_id:
            raise OSError("status storage unavailable")

    monkeypatch.setattr(monitor, "delete_connection_check", invalidate)
    monkeypatch.setattr(
        monitor,
        "check_cascade_outbound",
        lambda outbound: {"success": True, "message": "OK"},
    )
    monkeypatch.setattr(
        connection_status,
        "save_connection_check",
        lambda chain_id, result: saved.append((chain_id, result)),
    )

    monitor.run_connection_checks()

    assert deleted == [first_id]
    assert [chain_id for chain_id, _ in saved] == [second_id]


def test_monitor_discards_result_if_chain_deleted_during_check(monkeypatch):
    saved, _deleted = setup_monitor(monkeypatch)
    registry = {"chains": {CHAIN_ID: {"enabled": True, "status": "active"}}}
    from services.cascade import repository

    monkeypatch.setattr(monitor, "load_registry", lambda: registry)
    monkeypatch.setattr(repository, "load_registry", lambda: registry)

    def delete_chain_during_check(_outbound):
        registry["chains"].clear()
        return {"success": True, "message": "OK"}

    monkeypatch.setattr(
        monitor, "check_cascade_outbound", delete_chain_during_check
    )

    monitor.run_connection_checks()

    assert saved == []


def test_monitor_discards_result_if_credentials_change_during_check(monkeypatch):
    saved, _deleted = setup_monitor(monkeypatch)
    current = {"value": CREDENTIALS}
    from services.cascade import credentials as credential_store

    monkeypatch.setattr(
        monitor,
        "get_cascade_credentials",
        lambda chain_id: current["value"],
    )
    monkeypatch.setattr(
        credential_store,
        "get_cascade_credentials",
        lambda chain_id: current["value"],
    )

    def update_credentials_during_check(_outbound):
        current["value"] = {**CREDENTIALS, "address": "new.example.net"}
        return {"success": True, "message": "OK"}

    monkeypatch.setattr(
        monitor, "check_cascade_outbound", update_credentials_during_check
    )

    monitor.run_connection_checks()

    assert saved == []


def test_monitor_discards_result_if_chain_deactivated_during_check(monkeypatch):
    saved, _deleted = setup_monitor(monkeypatch)
    registry = {"chains": {CHAIN_ID: {"enabled": True, "status": "active"}}}
    from services.cascade import repository

    monkeypatch.setattr(monitor, "load_registry", lambda: registry)
    monkeypatch.setattr(repository, "load_registry", lambda: registry)

    def deactivate_chain_during_check(_outbound):
        registry["chains"][CHAIN_ID] = {"enabled": False, "status": "inactive"}
        return {"success": True, "message": "OK"}

    monkeypatch.setattr(
        monitor, "check_cascade_outbound", deactivate_chain_during_check
    )

    monitor.run_connection_checks()

    assert saved == []


def test_monitor_uses_shared_current_snapshot_guard(monkeypatch):
    saved, _deleted = setup_monitor(monkeypatch)
    registry = {"chains": {CHAIN_ID: {"enabled": True, "status": "active"}}}
    monkeypatch.setattr(monitor, "load_registry", lambda: registry)

    def delete_during_check(_outbound):
        registry["chains"].clear()
        return {"success": True, "message": "OK"}

    monkeypatch.setattr(monitor, "check_cascade_outbound", delete_during_check)
    monitor.run_connection_checks()

    assert saved == []
