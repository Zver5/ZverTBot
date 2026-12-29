import json

import pytest

from services.xray import config_transaction


def _config():
    return {
        "inbounds": [
            {
                "tag": "vless-in",
                "protocol": "vless",
                "settings": {"clients": [{"id": "uuid-1", "email": "alice"}]},
            }
        ],
        "outbounds": [{"tag": "direct", "protocol": "freedom"}],
    }


@pytest.fixture
def transaction_env(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    original = _config()
    path.write_text(json.dumps(original), encoding="utf-8")
    state = {"service": "active", "restarts": 0, "stops": 0}

    monkeypatch.setattr(config_transaction.config_manager, "XRAY_CONF", path)
    monkeypatch.setattr(
        config_transaction.config_manager,
        "load_xray_config",
        lambda: json.loads(path.read_text(encoding="utf-8")),
    )
    monkeypatch.setattr(
        config_transaction.config_manager,
        "save_xray_config",
        lambda candidate: path.write_text(
            json.dumps(candidate), encoding="utf-8"
        ),
    )
    monkeypatch.setattr(
        config_transaction,
        "get_service_state",
        lambda service: state["service"],
    )

    def restart(service):
        state["restarts"] += 1

    def systemctl(action, service, **kwargs):
        if action == "stop":
            state["stops"] += 1
            state["service"] = "inactive"

    monkeypatch.setattr(config_transaction, "restart_service", restart)
    monkeypatch.setattr(config_transaction, "run_systemctl", systemctl)
    return path, original, state


def test_apply_xray_config_creates_backup_and_restarts(transaction_env):
    path, original, state = transaction_env
    candidate = _config()
    candidate["outbounds"].append({"tag": "proxy", "protocol": "freedom"})

    result = config_transaction.apply_xray_config(
        candidate,
        expected_config=original,
        require_active=True,
    )

    assert result["changed"] is True
    assert result["backup"]
    assert json.loads(path.read_text(encoding="utf-8")) == candidate
    assert json.loads(
        __import__("pathlib").Path(result["backup"]).read_text(encoding="utf-8")
    ) == original
    assert state["restarts"] == 1


def test_pending_cascade_recovery_blocks_all_xray_config_changes(
    transaction_env, monkeypatch
):
    path, original, state = transaction_env
    candidate = _config()
    candidate["outbounds"].append({"tag": "proxy", "protocol": "freedom"})
    monkeypatch.setattr(
        config_transaction,
        "load_pending_cascade_recovery",
        lambda: {
            "chain_id": "chain-123",
            "failure_type": "rollback_failed",
        },
    )

    with pytest.raises(RuntimeError, match="заблокированы до ручной проверки"):
        config_transaction.apply_xray_config(candidate)

    assert json.loads(path.read_text(encoding="utf-8")) == original
    assert state["restarts"] == 0


def test_unreadable_cascade_recovery_journal_fails_closed(
    transaction_env, monkeypatch
):
    path, original, state = transaction_env

    def fail_journal_read():
        raise RuntimeError("journal is unreadable")

    monkeypatch.setattr(
        config_transaction, "load_pending_cascade_recovery", fail_journal_read
    )

    with pytest.raises(RuntimeError, match="не удалось проверить журнал"):
        config_transaction.apply_xray_config(_config())

    assert json.loads(path.read_text(encoding="utf-8")) == original
    assert state["restarts"] == 0


def test_backup_failure_leaves_existing_config_unchanged(
    transaction_env, monkeypatch
):
    path, original, state = transaction_env
    candidate = _config()
    candidate["outbounds"].append({"tag": "proxy", "protocol": "freedom"})

    def fail_backup(_path):
        raise OSError("backup failed")

    monkeypatch.setattr(config_transaction, "create_config_backup", fail_backup)

    with pytest.raises(RuntimeError, match="конфигурация не изменялась") as exc_info:
        config_transaction.apply_xray_config(
            candidate,
            service_policy="restart",
        )

    assert isinstance(exc_info.value.__cause__, OSError)
    assert "backup failed" in str(exc_info.value.__cause__)
    assert json.loads(path.read_text(encoding="utf-8")) == original
    assert state["restarts"] == 0


def test_apply_xray_config_rejects_stale_candidate_without_writing(
    transaction_env,
):
    path, original, state = transaction_env
    candidate = _config()
    candidate["outbounds"].append({"tag": "proxy", "protocol": "freedom"})
    expected = _config()
    expected["outbounds"].append({"tag": "stale", "protocol": "freedom"})

    with pytest.raises(RuntimeError, match="изменилась"):
        config_transaction.apply_xray_config(candidate, expected_config=expected)

    assert json.loads(path.read_text(encoding="utf-8")) == original
    assert state["restarts"] == 0


def test_apply_xray_config_rejects_inactive_service_when_required(
    transaction_env,
):
    path, original, state = transaction_env
    state["service"] = "inactive"
    candidate = _config()
    candidate["outbounds"].append({"tag": "proxy", "protocol": "freedom"})

    with pytest.raises(RuntimeError, match="не активен"):
        config_transaction.apply_xray_config(candidate, require_active=True)

    assert json.loads(path.read_text(encoding="utf-8")) == original
    assert state["restarts"] == 0


def test_apply_xray_config_restores_backup_when_restart_fails(
    transaction_env, monkeypatch
):
    path, original, state = transaction_env
    candidate = _config()
    candidate["outbounds"].append({"tag": "proxy", "protocol": "freedom"})

    def fail_once(service):
        state["restarts"] += 1
        if state["restarts"] == 1:
            raise RuntimeError("restart failed")

    monkeypatch.setattr(config_transaction, "restart_service", fail_once)

    with pytest.raises(RuntimeError, match="исходная конфигурация восстановлена"):
        config_transaction.apply_xray_config(candidate)

    assert json.loads(path.read_text(encoding="utf-8")) == original
    assert state["restarts"] == 2


def test_apply_xray_config_stops_service_if_failed_restart_started_it(
    transaction_env, monkeypatch
):
    path, original, state = transaction_env
    state["service"] = "inactive"
    candidate = _config()
    candidate["outbounds"].append({"tag": "proxy", "protocol": "freedom"})

    def start_then_fail(service):
        state["restarts"] += 1
        state["service"] = "active"
        raise RuntimeError("restart failed")

    monkeypatch.setattr(config_transaction, "restart_service", start_then_fail)

    with pytest.raises(RuntimeError, match="исходная конфигурация восстановлена"):
        config_transaction.apply_xray_config(candidate)

    assert json.loads(path.read_text(encoding="utf-8")) == original
    assert state["stops"] == 1
    assert state["service"] == "inactive"


def test_apply_xray_config_returns_noop_without_backup_or_restart(transaction_env):
    _, original, state = transaction_env

    result = config_transaction.apply_xray_config(original)

    assert result == {"changed": False, "backup": None}
    assert state["restarts"] == 0


def test_after_restart_failure_rolls_back_without_stopping_unknown_prior_state(
    transaction_env, monkeypatch
):
    path, original, state = transaction_env
    state["service"] = "unknown"
    candidate = _config()
    candidate["outbounds"].append({"tag": "proxy", "protocol": "freedom"})

    def restart(service):
        state["restarts"] += 1
        state["service"] = "active"

    monkeypatch.setattr(config_transaction, "restart_service", restart)

    def fail_commit():
        raise RuntimeError("post-restart commit failed")

    with pytest.raises(RuntimeError, match="исходная конфигурация восстановлена"):
        config_transaction.apply_xray_config(
            candidate,
            after_restart=fail_commit,
        )

    assert json.loads(path.read_text(encoding="utf-8")) == original
    assert state["restarts"] == 2
    assert state["stops"] == 0
    assert state["service"] == "active"



def test_apply_xray_config_requires_active_even_for_noop(transaction_env):
    _, original, state = transaction_env
    state["service"] = "inactive"

    with pytest.raises(RuntimeError, match="не активен"):
        config_transaction.apply_xray_config(original, require_active=True)

    assert state["restarts"] == 0


def test_apply_xray_config_creates_and_starts_new_service(
    transaction_env, monkeypatch
):
    path, original, state = transaction_env
    path.unlink()
    state["service"] = "inactive"
    candidate = _config()
    starts = []

    def systemctl(action, service, **kwargs):
        if action == "start":
            starts.append(service)
            state["service"] = "active"
        elif action == "stop":
            state["stops"] += 1
            state["service"] = "inactive"

    monkeypatch.setattr(config_transaction, "run_systemctl", systemctl)

    result = config_transaction.apply_xray_config(
        candidate,
        allow_create=True,
        expect_missing=True,
        service_policy="start-if-inactive",
        verify_ports=[2096],
        listener_check=lambda port: port == 2096,
    )

    assert result == {"changed": True, "backup": None}
    assert json.loads(path.read_text(encoding="utf-8")) == candidate
    assert starts == ["xray"]
    assert state["restarts"] == 0
    assert state["service"] == "active"


def test_new_xray_config_rolls_back_and_stops_service_on_listener_failure(
    transaction_env, monkeypatch
):
    path, _original, state = transaction_env
    path.unlink()
    state["service"] = "inactive"

    def systemctl(action, service, **kwargs):
        if action == "start":
            state["service"] = "active"
        elif action == "stop":
            state["stops"] += 1
            state["service"] = "inactive"

    monkeypatch.setattr(config_transaction, "run_systemctl", systemctl)

    with pytest.raises(RuntimeError, match="не открыл TCP/2096"):
        config_transaction.apply_xray_config(
            _config(),
            allow_create=True,
            expect_missing=True,
            service_policy="start-if-inactive",
            verify_ports=[2096],
            listener_check=lambda _port: False,
        )

    assert not path.exists()
    assert state["stops"] == 1
    assert state["service"] == "inactive"


def test_preserve_service_policy_keeps_inactive_xray_stopped(
    transaction_env,
):
    path, _original, state = transaction_env
    state["service"] = "inactive"
    candidate = _config()
    candidate["outbounds"].append({"tag": "proxy", "protocol": "freedom"})
    committed = []

    result = config_transaction.apply_xray_config(
        candidate,
        service_policy="preserve",
        on_commit=lambda: committed.append(True),
    )

    assert result["changed"] is True
    assert state["restarts"] == 0
    assert state["service"] == "inactive"
    assert committed == [True]


def test_expect_missing_rejects_existing_xray_config(transaction_env):
    path, original, state = transaction_env

    with pytest.raises(RuntimeError, match="появилась после подготовки"):
        config_transaction.apply_xray_config(
            _config(),
            allow_create=True,
            expect_missing=True,
        )

    assert json.loads(path.read_text(encoding="utf-8")) == original
    assert state["restarts"] == 0



def test_on_commit_failure_rolls_back_xray_config_and_service(transaction_env):
    path, original, state = transaction_env
    candidate = _config()
    candidate["outbounds"].append({"tag": "proxy", "protocol": "freedom"})

    def fail_commit():
        raise RuntimeError("metadata commit failed")

    with pytest.raises(RuntimeError, match="исходная конфигурация восстановлена"):
        config_transaction.apply_xray_config(
            candidate,
            expected_config=original,
            on_commit=fail_commit,
        )

    assert json.loads(path.read_text(encoding="utf-8")) == original
    assert state["restarts"] == 2


def test_preserve_policy_rejects_unknown_service_state_before_writing(
    transaction_env,
):
    path, original, state = transaction_env
    state["service"] = "unknown"
    candidate = _config()
    candidate["outbounds"].append({"tag": "proxy", "protocol": "freedom"})

    with pytest.raises(RuntimeError, match="состояние Xray"):
        config_transaction.apply_xray_config(
            candidate,
            service_policy="preserve",
        )

    assert json.loads(path.read_text(encoding="utf-8")) == original
    assert state["restarts"] == 0


def test_matching_cascade_operation_may_apply_xray_config_during_intent(
    transaction_env, monkeypatch
):
    path, original, state = transaction_env
    candidate = _config()
    candidate["outbounds"].append({"tag": "cascade", "protocol": "freedom"})
    operation_id = "a" * 32
    monkeypatch.setattr(
        config_transaction,
        "load_pending_cascade_recovery",
        lambda: {
            "schema_version": 2,
            "operation_id": operation_id,
            "action": "cascade_setup",
            "chain_id": "chain-123",
            "status": "in_progress",
            "failure_type": None,
            "created_at": "2026-12-28T12:00:00+00:00",
            "details": "Preparing cascade",
        },
    )

    result = config_transaction.apply_xray_config(
        candidate,
        cascade_operation_id=operation_id,
    )

    assert result["changed"] is True
    assert state["restarts"] == 1
    assert json.loads(path.read_text(encoding="utf-8")) == candidate


def test_different_xray_operation_cannot_bypass_cascade_intent(
    transaction_env, monkeypatch
):
    path, original, state = transaction_env
    operation_id = "a" * 32
    monkeypatch.setattr(
        config_transaction,
        "load_pending_cascade_recovery",
        lambda: {
            "operation_id": operation_id,
            "chain_id": "chain-123",
            "status": "in_progress",
            "failure_type": None,
        },
    )

    with pytest.raises(RuntimeError, match="заблокированы до ручной проверки"):
        config_transaction.apply_xray_config(
            _config(),
            cascade_operation_id="b" * 32,
        )

    assert json.loads(path.read_text(encoding="utf-8")) == original
    assert state["restarts"] == 0



def test_partial_config_write_failure_restores_backup_and_service(
    transaction_env, monkeypatch
):
    path, original, state = transaction_env
    candidate = _config()
    candidate["outbounds"].append({"tag": "proxy", "protocol": "freedom"})

    def partial_write_then_fail(config):
        path.write_text(json.dumps(config), encoding="utf-8")
        raise OSError("disk full after partial write")

    monkeypatch.setattr(
        config_transaction.config_manager,
        "save_xray_config",
        partial_write_then_fail,
    )

    with pytest.raises(
        RuntimeError,
        match="исходная конфигурация восстановлена",
    ) as exc_info:
        config_transaction.apply_xray_config(candidate)

    assert isinstance(exc_info.value.__cause__, OSError)
    assert "disk full after partial write" in str(exc_info.value.__cause__)
    assert json.loads(path.read_text(encoding="utf-8")) == original
    assert state["restarts"] == 2
    assert state["service"] == "active"
