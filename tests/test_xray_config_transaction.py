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
