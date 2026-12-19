import json
from pathlib import Path

import pytest

from services.cascade import wizard


@pytest.fixture
def cascade_apply_env(tmp_path, monkeypatch):
    config_path = tmp_path / "config.json"
    config_path.write_text("{}", encoding="utf-8")
    original = {
        "inbounds": [
            {
                "tag": "vless-in",
                "protocol": "vless",
                "port": 443,
                "settings": {
                    "clients": [
                        {
                            "email": "alice",
                            "id": "11111111-1111-4111-8111-111111111111",
                        },
                        {"email": "bob", "id": "22222222-2222-4222-8222-222222222222"},
                    ]
                },
            }
        ],
        "outbounds": [{"tag": "direct", "protocol": "freedom"}],
        "routing": {"rules": []},
    }
    config_path.write_text(json.dumps(original), encoding="utf-8")
    monkeypatch.setattr(wizard.config_manager, "XRAY_CONF", config_path)
    monkeypatch.setattr(
        wizard.config_manager,
        "load_xray_config",
        lambda: json.loads(config_path.read_text(encoding="utf-8")),
    )
    monkeypatch.setattr(
        wizard.config_manager,
        "save_xray_config",
        lambda config: config_path.write_text(json.dumps(config), encoding="utf-8"),
    )
    monkeypatch.setattr(
        wizard.config_manager, "validate_xray_config", lambda config: True
    )
    monkeypatch.setattr(wizard, "get_service_state", lambda service: "active")
    monkeypatch.setattr(wizard, "restart_service", lambda service: None)
    return config_path, original


def test_apply_cascade_setup_adds_outbound_and_selected_client_routes(
    cascade_apply_env,
):
    config_path, original = cascade_apply_env

    result = wizard.apply_cascade_setup(
        "a" * 32,
        {
            "address": "exit.example.net",
            "port": 443,
            "uuid": "33333333-3333-4333-8333-333333333333",
            "flow": "xtls-rprx-vision",
            "server_name": "www.example.net",
            "public_key": "public-key",
            "short_id": "abcd1234",
        },
        ["alice"],
    )

    config = json.loads(config_path.read_text(encoding="utf-8"))
    assert len(config["outbounds"]) == 2
    assert config["outbounds"][-1]["tag"] == result["outbound_tag"]
    rules = config["routing"]["rules"]
    assert any(
        rule.get("user") == ["alice"]
        and rule.get("outboundTag") == result["outbound_tag"]
        for rule in rules
    )
    assert not any(rule.get("user") == ["bob"] for rule in rules)
    assert Path(result["backup"]).is_file()
    assert result["clients"] == ["alice"]
    assert original["outbounds"] == [{"tag": "direct", "protocol": "freedom"}]


def test_apply_cascade_setup_rejects_empty_client_selection(cascade_apply_env):
    with pytest.raises(ValueError, match="хотя бы одного"):
        wizard.apply_cascade_setup("a" * 32, {}, [])


def test_apply_cascade_setup_rolls_back_when_restart_fails(
    cascade_apply_env, monkeypatch
):
    config_path, original = cascade_apply_env
    attempts = {"count": 0}

    def restart(service):
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise RuntimeError("restart failed")

    monkeypatch.setattr(wizard, "restart_service", restart)

    with pytest.raises(RuntimeError, match="исходная конфигурация восстановлена"):
        wizard.apply_cascade_setup(
            "b" * 32,
            {
                "address": "exit.example.net",
                "port": 443,
                "uuid": "33333333-3333-4333-8333-333333333333",
                "flow": "xtls-rprx-vision",
                "server_name": "www.example.net",
                "public_key": "public-key",
                "short_id": "abcd1234",
            },
            ["alice"],
        )

    assert json.loads(config_path.read_text(encoding="utf-8")) == original
    assert attempts["count"] == 2
