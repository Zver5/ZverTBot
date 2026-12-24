import json
from pathlib import Path

import pytest

from services.cascade import routing_applier
from services.xray import config_transaction
from services.xray import client_routing_applier

CHAIN_ID = "bbe323723f324cf2b0dbbde9bad3eeed"
TAG = f"zvertbot-cascade-{CHAIN_ID}"


def sample_config():
    return {
        "inbounds": [
            {
                "tag": "vless-reality-50837",
                "port": 50837,
                "protocol": "vless",
                "settings": {"clients": [{"id": "uuid-xray", "email": "xray"}]},
            }
        ],
        "outbounds": [
            {"tag": "direct", "protocol": "freedom"},
            {"tag": TAG, "protocol": "vless"},
        ],
        "routing": {"rules": []},
    }


@pytest.fixture
def setup_apply(tmp_path, monkeypatch):
    config_path = tmp_path / "config.json"
    original = sample_config()
    config_path.write_text(
        json.dumps(original, ensure_ascii=False),
        encoding="utf-8",
    )

    monkeypatch.setattr(
        client_routing_applier.config_manager,
        "XRAY_CONF",
        config_path,
    )
    monkeypatch.setattr(
        client_routing_applier.config_manager,
        "load_xray_config",
        lambda: json.loads(config_path.read_text(encoding="utf-8")),
    )
    monkeypatch.setattr(
        client_routing_applier.config_manager,
        "validate_xray_config",
        lambda config: True,
    )
    def save_config(config):
        if not client_routing_applier.config_manager.validate_xray_config(config):
            raise ValueError("Новая конфигурация не прошла проверку Xray")
        config_path.write_text(
            json.dumps(config, ensure_ascii=False),
            encoding="utf-8",
        )

    monkeypatch.setattr(
        client_routing_applier.config_manager,
        "save_xray_config",
        save_config,
    )
    monkeypatch.setattr(
        config_transaction,
        "get_service_state",
        lambda service: "active",
    )
    monkeypatch.setattr(
        routing_applier,
        "get_connection_check",
        lambda chain_id: {"success": True},
    )

    restarts = []
    monkeypatch.setattr(
        config_transaction,
        "restart_service",
        lambda service: restarts.append(service),
    )

    return config_path, original, restarts


def test_enable_route_saves_and_restarts(setup_apply):
    path, original, restarts = setup_apply

    result = routing_applier.apply_client_cascade_route(
        CHAIN_ID,
        "xray",
        enabled=True,
    )

    saved = json.loads(path.read_text(encoding="utf-8"))
    assert result["changed"] is True
    assert result["enabled"] is True
    assert result["outbound_tag"] == TAG
    assert saved["routing"]["rules"][0] == {
        "type": "field",
        "inboundTag": ["vless-reality-50837"],
        "user": ["xray"],
        "outboundTag": TAG,
    }
    assert restarts == ["xray"]
    assert result["backup"]


@pytest.mark.parametrize(
    "check_result",
    [None, {"success": False}],
)
def test_enable_route_requires_successful_connection_check(
    setup_apply,
    monkeypatch,
    check_result,
):
    path, original, restarts = setup_apply
    monkeypatch.setattr(
        routing_applier,
        "get_connection_check",
        lambda chain_id: check_result,
    )

    with pytest.raises(RuntimeError, match="последняя проверка соединения"):
        routing_applier.apply_client_cascade_route(
            CHAIN_ID,
            "xray",
            enabled=True,
        )

    assert json.loads(path.read_text(encoding="utf-8")) == original
    assert restarts == []


def test_disable_route_is_allowed_after_failed_connection_check(
    setup_apply,
    monkeypatch,
):
    path, original, restarts = setup_apply
    original["routing"]["rules"] = [
        {
            "type": "field",
            "inboundTag": ["vless-reality-50837"],
            "user": ["xray"],
            "outboundTag": TAG,
        }
    ]
    path.write_text(json.dumps(original), encoding="utf-8")

    monkeypatch.setattr(
        routing_applier,
        "get_connection_check",
        lambda chain_id: {"success": False},
    )

    result = routing_applier.apply_client_cascade_route(
        CHAIN_ID,
        "xray",
        enabled=False,
    )

    saved = json.loads(path.read_text(encoding="utf-8"))
    assert result["changed"] is True
    assert saved["routing"]["rules"] == []
    assert restarts == ["xray"]


def test_disable_route_removes_only_selected_route(setup_apply):
    path, original, restarts = setup_apply
    original["routing"]["rules"] = [
        {
            "type": "field",
            "inboundTag": ["vless-reality-50837"],
            "user": ["xray"],
            "outboundTag": TAG,
        },
        {
            "type": "field",
            "inboundTag": ["vless-reality-50837"],
            "user": ["other"],
            "outboundTag": "direct",
        },
    ]
    path.write_text(json.dumps(original), encoding="utf-8")

    result = routing_applier.apply_client_cascade_route(
        CHAIN_ID,
        "xray",
        enabled=False,
    )

    saved = json.loads(path.read_text(encoding="utf-8"))
    assert result["changed"] is True
    assert len(saved["routing"]["rules"]) == 1
    assert saved["routing"]["rules"][0]["user"] == ["other"]
    assert restarts == ["xray"]


def test_existing_exact_route_is_adopted_without_restart(setup_apply):
    path, original, restarts = setup_apply
    original["routing"]["rules"] = [
        {
            "type": "field",
            "inboundTag": ["vless-reality-50837"],
            "user": ["xray"],
            "outboundTag": TAG,
        }
    ]
    path.write_text(json.dumps(original), encoding="utf-8")

    result = routing_applier.apply_client_cascade_route(
        CHAIN_ID,
        "xray",
        enabled=True,
    )

    assert result["changed"] is False
    assert result["backup"] is None
    assert restarts == []


def test_inactive_xray_rejects_operation_without_changes(
    setup_apply,
    monkeypatch,
):
    path, original, restarts = setup_apply
    monkeypatch.setattr(
        config_transaction,
        "get_service_state",
        lambda service: "inactive",
    )

    with pytest.raises(RuntimeError, match="не активен"):
        routing_applier.apply_client_cascade_route(
            CHAIN_ID,
            "xray",
            enabled=True,
        )

    assert json.loads(path.read_text(encoding="utf-8")) == original
    assert restarts == []


def test_invalid_candidate_is_not_saved(setup_apply, monkeypatch):
    path, original, restarts = setup_apply
    monkeypatch.setattr(
        client_routing_applier.config_manager,
        "validate_xray_config",
        lambda config: False,
    )

    with pytest.raises(ValueError, match="проверку Xray"):
        routing_applier.apply_client_cascade_route(
            CHAIN_ID,
            "xray",
            enabled=True,
        )

    assert json.loads(path.read_text(encoding="utf-8")) == original
    assert restarts == []


def test_restart_failure_restores_original_config(
    setup_apply,
    monkeypatch,
):
    path, original, restarts = setup_apply
    calls = []

    def fail_first_restart(service):
        calls.append(service)
        if len(calls) == 1:
            raise RuntimeError("restart failed")

    monkeypatch.setattr(
        config_transaction,
        "restart_service",
        fail_first_restart,
    )

    with pytest.raises(RuntimeError, match="исходная конфигурация восстановлена"):
        routing_applier.apply_client_cascade_route(
            CHAIN_ID,
            "xray",
            enabled=True,
        )

    restored = json.loads(path.read_text(encoding="utf-8"))
    assert restored == original
    assert calls == ["xray", "xray"]


def test_save_failure_restores_backup(setup_apply, monkeypatch):
    path, original, restarts = setup_apply

    def fail_save(config):
        path.write_text("broken", encoding="utf-8")
        raise RuntimeError("save failed")

    monkeypatch.setattr(
        client_routing_applier.config_manager,
        "save_xray_config",
        fail_save,
    )

    with pytest.raises(RuntimeError, match="исходная конфигурация восстановлена"):
        routing_applier.apply_client_cascade_route(
            CHAIN_ID,
            "xray",
            enabled=True,
        )

    assert json.loads(path.read_text(encoding="utf-8")) == original
    assert restarts == []


def test_backup_has_restricted_permissions(setup_apply):
    result = routing_applier.apply_client_cascade_route(
        CHAIN_ID,
        "xray",
        enabled=True,
    )

    backup = result["backup"]
    assert backup
    assert (Path(backup).stat().st_mode & 0o777) == 0o600
