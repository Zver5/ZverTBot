from unittest.mock import patch

import pytest

import services.xray.config_manager as cm


def sample_config():
    return {
        "inbounds": [
            {
                "protocol": "vless",
                "settings": {
                    "clients": [
                        {
                            "id": "uuid-1",
                            "email": "user1",
                            "flow": "xtls-rprx-vision",
                            "level": 0,
                        }
                    ]
                },
            },
            {
                "protocol": "vless",
                "settings": {
                    "clients": [
                        {
                            "id": "uuid-1",
                            "email": "user1",
                            "flow": "xtls-rprx-vision",
                            "level": 0,
                        }
                    ]
                },
            },
            {"protocol": "vmess", "settings": {}},
        ]
    }


def test_get_vless_inbounds():
    config = sample_config()

    result = cm.get_vless_inbounds(config)

    assert len(result) == 2
    assert all(x["protocol"] == "vless" for x in result)


def test_get_all_vless_clients():
    config = sample_config()

    result = cm.get_all_vless_clients(config)

    assert result == ["user1"]


def test_add_client_to_all_inbounds():
    config = sample_config()

    count = cm.add_client_to_all_inbounds(config, "user2", "uuid-2")

    assert count == 2

    for inbound in cm.get_vless_inbounds(config):
        emails = [x["email"] for x in inbound["settings"]["clients"]]
        assert "user2" in emails





def test_add_client_to_empty_inbound_uses_vision_flow():
    config = {
        "inbounds": [
            {"protocol": "vless", "settings": {"clients": []}},
        ]
    }

    assert cm.add_client_to_all_inbounds(config, "first", "uuid-first") == 1
    assert config["inbounds"][0]["settings"]["clients"] == [
        {
            "id": "uuid-first",
            "email": "first",
            "level": 0,
            "flow": "xtls-rprx-vision",
        }
    ]


def test_add_client_preserves_explicit_none_flow():
    config = {
        "inbounds": [
            {
                "protocol": "vless",
                "settings": {"clients": [{"id": "old", "email": "old", "flow": ""}]},
            },
        ]
    }

    cm.add_client_to_all_inbounds(config, "new", "uuid-new")

    assert "flow" not in config["inbounds"][0]["settings"]["clients"][-1]


def test_add_client_rejects_mixed_existing_flows_without_partial_changes():
    config = {
        "inbounds": [
            {
                "protocol": "vless",
                "settings": {
                    "clients": [
                        {
                            "id": "old-vision",
                            "email": "old-vision",
                            "flow": "xtls-rprx-vision",
                        },
                        {"id": "old-none", "email": "old-none"},
                    ]
                },
            },
            {"protocol": "vless", "settings": {"clients": []}},
        ]
    }

    with pytest.raises(ValueError, match="разные значения Flow"):
        cm.add_client_to_all_inbounds(config, "new", "uuid-new")

    assert all(
        all(client.get("email") != "new" for client in inbound["settings"]["clients"])
        for inbound in config["inbounds"]
    )


def test_remove_client_from_all_inbounds():
    config = sample_config()

    removed = cm.remove_client_from_all_inbounds(config, "user1")

    assert removed == 2

    for inbound in cm.get_vless_inbounds(config):
        assert inbound["settings"]["clients"] == []


def test_rename_client_in_config():
    config = sample_config()

    result = cm.rename_client_in_config(config, "user1", "new_user")

    assert result is True

    assert all(
        client["email"] != "user1"
        for inbound in cm.get_vless_inbounds(config)
        for client in inbound.get("settings", {}).get("clients", [])
    )
    assert any(
        client["email"] == "new_user"
        for inbound in cm.get_vless_inbounds(config)
        for client in inbound.get("settings", {}).get("clients", [])
    )


def test_rename_missing_client():
    config = sample_config()

    result = cm.rename_client_in_config(config, "none", "new")

    assert result is False


def test_save_and_load_xray_config(tmp_path, monkeypatch):
    config_file = tmp_path / "config.json"

    monkeypatch.setattr(cm, "XRAY_CONF", config_file)

    data = sample_config()

    monkeypatch.setattr(
        cm,
        "validate_xray_config",
        lambda config: True,
    )

    cm.save_xray_config(data)

    loaded = cm.load_xray_config()

    assert loaded == data


def test_validate_xray_config_invalid_empty():
    assert cm.validate_xray_config_structure({}) is False


def test_validate_xray_config_invalid_inbounds_type():
    config = {"inbounds": {}}

    assert cm.validate_xray_config_structure(config) is False


def test_validate_xray_config_rejects_duplicate_inbound_tags():
    config = sample_config()
    config["inbounds"][0]["tag"] = "duplicate"
    config["inbounds"][1]["tag"] = "duplicate"

    assert cm.validate_xray_config_structure(config) is False


def test_validate_xray_config_rejects_duplicate_outbound_tags():
    config = sample_config()
    config["outbounds"] = [
        {"tag": "duplicate", "protocol": "freedom"},
        {"tag": "duplicate", "protocol": "blackhole"},
    ]

    assert cm.validate_xray_config_structure(config) is False


def test_validate_xray_config_rejects_non_object_inbound():
    config = {"inbounds": [None, {"protocol": "vless", "settings": {"clients": []}}]}

    assert cm.validate_xray_config_structure(config) is False


def test_get_vless_inbounds_skips_malformed_items():
    config = {"inbounds": [None, "invalid", {"protocol": "vless"}]}

    assert cm.get_vless_inbounds(config) == [{"protocol": "vless"}]


def test_save_xray_config_preserves_all_existing_settings(tmp_path, monkeypatch):
    config_file = tmp_path / "config.json"
    monkeypatch.setattr(cm, "XRAY_CONF", config_file)
    config = {
        "inbounds": [
            {"protocol": "vless", "settings": {"clients": []}},
            {"protocol": "dokodemo-door", "tag": "custom-api", "port": 10086},
        ],
        "api": {"tag": "custom-api", "services": ["HandlerService"]},
        "routing": {"rules": [{"type": "field", "outboundTag": "custom"}]},
        "outbounds": [{"protocol": "freedom", "tag": "custom"}],
        "policy": {"levels": {"7": {"statsUserUplink": False}}},
        "log": {"loglevel": "debug", "access": "custom-access.log"},
        "stats": {"custom": True},
    }
    monkeypatch.setattr(cm, "validate_xray_config", lambda _config: True)

    cm.save_xray_config(config)

    assert cm.load_xray_config() == config


def test_is_xray_example_template_matches_installer_template():
    import json
    from pathlib import Path

    template_path = (
        Path(__file__).resolve().parents[1]
        / "deploy/botinstaller/examples/xray.config.example.json"
    )
    template = json.loads(template_path.read_text(encoding="utf-8"))

    assert cm.is_xray_example_template(template) is True


def test_is_xray_example_template_accepts_dynamic_port():
    import json
    from pathlib import Path

    template_path = (
        Path(__file__).resolve().parents[1]
        / "deploy/botinstaller/examples/xray.config.example.json"
    )
    template = json.loads(template_path.read_text(encoding="utf-8"))
    dynamic_port = 38471

    for inbound in template["inbounds"]:
        if inbound.get("protocol") == "vless" and inbound["port"] != 443:
            inbound["port"] = dynamic_port

    assert cm.is_xray_example_template(template) is True


def test_is_xray_example_template_rejects_duplicate_or_invalid_ports():
    import json
    from pathlib import Path

    template_path = (
        Path(__file__).resolve().parents[1]
        / "deploy/botinstaller/examples/xray.config.example.json"
    )
    original = json.loads(template_path.read_text(encoding="utf-8"))

    duplicate = json.loads(json.dumps(original))
    for inbound in duplicate["inbounds"]:
        if inbound.get("protocol") == "vless" and inbound["port"] != 443:
            inbound["port"] = 443
    assert cm.is_xray_example_template(duplicate) is False

    invalid = json.loads(json.dumps(original))
    for inbound in invalid["inbounds"]:
        if inbound.get("protocol") == "vless" and inbound["port"] != 443:
            inbound["port"] = 70000
    assert cm.is_xray_example_template(invalid) is False


def test_is_xray_example_template_does_not_match_custom_config():
    import json
    from pathlib import Path

    template_path = (
        Path(__file__).resolve().parents[1]
        / "deploy/botinstaller/examples/xray.config.example.json"
    )
    template = json.loads(template_path.read_text(encoding="utf-8"))
    template["inbounds"][1]["settings"]["clients"][0]["email"] = "real-user"

    assert cm.is_xray_example_template(template) is False


def test_validate_xray_config_valid_minimal():
    config = {"inbounds": [{"protocol": "vless", "settings": {"clients": []}}]}

    assert cm.validate_xray_config_structure(config) is True


def test_validate_xray_config_rejects_empty_client():
    config = {"inbounds": [{"protocol": "vless", "settings": {"clients": [{}]}}]}

    assert cm.validate_xray_config_structure(config) is False


def test_validate_xray_config_rejects_client_without_email():
    config = {
        "inbounds": [{"protocol": "vless", "settings": {"clients": [{"id": "uuid-1"}]}}]
    }

    assert cm.validate_xray_config_structure(config) is False


def test_validate_xray_config_rejects_client_without_id():
    config = {
        "inbounds": [
            {"protocol": "vless", "settings": {"clients": [{"email": "user1"}]}}
        ]
    }

    assert cm.validate_xray_config_structure(config) is False


def test_load_xray_config_file_not_found(tmp_path, monkeypatch):
    config_file = tmp_path / "missing.json"
    monkeypatch.setattr(cm, "XRAY_CONF", config_file)

    try:
        cm.load_xray_config()
        assert False, "Expected FileNotFoundError"
    except FileNotFoundError as exc:
        assert "Xray config не найден" in str(exc)


def test_load_xray_config_invalid_json(tmp_path, monkeypatch):
    config_file = tmp_path / "config.json"
    config_file.write_text("{invalid json")
    monkeypatch.setattr(cm, "XRAY_CONF", config_file)

    try:
        cm.load_xray_config()
        assert False, "Expected ValueError"
    except ValueError as exc:
        assert "Поврежден Xray config" in str(exc)


def test_load_xray_config_requires_json_object(tmp_path, monkeypatch):
    config_file = tmp_path / "config.json"
    config_file.write_text("[]")
    monkeypatch.setattr(cm, "XRAY_CONF", config_file)

    try:
        cm.load_xray_config()
        assert False, "Expected ValueError"
    except ValueError as exc:
        assert "Xray config должен быть JSON объектом" in str(exc)


def test_validate_xray_config_rejects_non_dict():
    assert cm.validate_xray_config_structure([]) is False


def test_validate_xray_config_rejects_non_dict_settings():
    config = {
        "inbounds": [
            {
                "protocol": "vless",
                "settings": [],
            }
        ]
    }

    assert cm.validate_xray_config_structure(config) is False


def test_validate_xray_config_rejects_non_list_clients():
    config = {
        "inbounds": [
            {
                "protocol": "vless",
                "settings": {
                    "clients": {},
                },
            }
        ]
    }

    assert cm.validate_xray_config_structure(config) is False


def test_validate_xray_config_rejects_non_dict_client():
    config = {
        "inbounds": [
            {
                "protocol": "vless",
                "settings": {
                    "clients": ["invalid"],
                },
            }
        ]
    }

    assert cm.validate_xray_config_structure(config) is False


def test_save_xray_config_rejects_invalid_structure():
    try:
        cm.save_xray_config({})
        assert False, "Expected ValueError"
    except ValueError as exc:
        assert "Некорректная структура Xray config" in str(exc)


def test_add_client_skips_inbound_without_clients():
    config = {
        "inbounds": [
            {
                "protocol": "vless",
                "settings": {},
            },
            {
                "protocol": "vless",
                "settings": {
                    "clients": [],
                },
            },
        ]
    }

    count = cm.add_client_to_all_inbounds(config, "user1", "uuid-1")

    assert count == 1
    assert config["inbounds"][1]["settings"]["clients"][0]["email"] == "user1"


def test_remove_client_skips_inbound_without_clients():
    config = {
        "inbounds": [
            {
                "protocol": "vless",
                "settings": {},
            },
            {
                "protocol": "vless",
                "settings": {
                    "clients": [
                        {
                            "id": "uuid-1",
                            "email": "user1",
                        }
                    ]
                },
            },
        ]
    }

    removed = cm.remove_client_from_all_inbounds(config, "user1")

    assert removed == 1
    assert config["inbounds"][1]["settings"]["clients"] == []


def test_rename_client_skips_inbound_without_clients():
    config = {
        "inbounds": [
            {
                "protocol": "vless",
                "settings": {},
            },
            {
                "protocol": "vless",
                "settings": {
                    "clients": [
                        {
                            "id": "uuid-1",
                            "email": "user1",
                        }
                    ]
                },
            },
        ]
    }

    result = cm.rename_client_in_config(
        config,
        "user1",
        "renamed",
    )

    assert result is True
    assert config["inbounds"][1]["settings"]["clients"][0]["email"] == "renamed"


def test_validate_xray_config_rejects_invalid_structure(monkeypatch):
    config = {}
    monkeypatch.setattr(
        cm,
        "validate_xray_config_structure",
        lambda value: False,
    )

    assert cm.validate_xray_config(config) is False


def test_save_xray_config_rejects_xray_validation_failure(monkeypatch):
    config = sample_config()
    monkeypatch.setattr(
        cm,
        "validate_xray_config",
        lambda value: False,
    )

    try:
        cm.save_xray_config(config)
        assert False, "Expected ValueError"
    except ValueError as exc:
        assert str(exc) == "Конфиг Xray не прошёл проверку"


def test_validate_xray_config_success(tmp_path, monkeypatch):
    config_file = tmp_path / "config.json"
    monkeypatch.setattr(cm, "XRAY_CONF", config_file)

    result = type("Result", (), {"returncode": 0, "stderr": ""})()

    with patch(
        "services.xray.config_manager.subprocess.run",
        return_value=result,
    ) as mock_run:
        assert cm.validate_xray_config(sample_config()) is True

    args = mock_run.call_args.args[0]
    assert args[:4] == ["xray", "run", "-test", "-config"]
    assert not __import__("os").path.exists(args[4])


def test_validate_xray_config_xray_rejects(tmp_path, monkeypatch):
    config_file = tmp_path / "config.json"
    monkeypatch.setattr(cm, "XRAY_CONF", config_file)

    result = type(
        "Result",
        (),
        {"returncode": 1, "stderr": "invalid config"},
    )()

    with patch("services.xray.config_manager.subprocess.run", return_value=result):
        assert cm.validate_xray_config(sample_config()) is False


def test_validate_xray_config_subprocess_exception(tmp_path, monkeypatch):
    config_file = tmp_path / "config.json"
    monkeypatch.setattr(cm, "XRAY_CONF", config_file)

    with patch(
        "services.xray.config_manager.subprocess.run",
        side_effect=RuntimeError("xray failed"),
    ):
        assert cm.validate_xray_config(sample_config()) is False


def test_validate_xray_config_cleanup_error(tmp_path, monkeypatch):
    config_file = tmp_path / "config.json"
    monkeypatch.setattr(cm, "XRAY_CONF", config_file)

    result = type("Result", (), {"returncode": 0, "stderr": ""})()

    with (
        patch("services.xray.config_manager.subprocess.run", return_value=result),
        patch(
            "services.xray.config_manager.Path.unlink",
            side_effect=OSError("cleanup failed"),
        ),
        patch("services.xray.config_manager.logger.error") as mock_error,
    ):
        assert cm.validate_xray_config(sample_config()) is True

    assert any(
        call.args[0] == "xray.config.cleanup_failed | error=%s"
        and str(call.args[1]) == "cleanup failed"
        for call in mock_error.call_args_list
    )


def test_get_xray_readiness_ready():
    config = sample_config()
    for inbound in config["inbounds"]:
        if inbound["protocol"] == "vless":
            inbound["streamSettings"] = {
                "network": "tcp",
                "security": "reality",
                "realitySettings": {
                    "serverNames": ["example.com"],
                    "privateKey": "private-key",
                    "shortIds": ["abcd1234"],
                },
            }

    ready, problems = cm.get_xray_readiness(config)

    assert ready is True
    assert problems == []


def test_get_xray_readiness_allows_empty_clients():
    config = sample_config()
    for inbound in config["inbounds"]:
        if inbound["protocol"] == "vless":
            inbound["settings"]["clients"] = []
            inbound["streamSettings"] = {
                "network": "tcp",
                "security": "reality",
                "realitySettings": {
                    "serverNames": ["example.com"],
                    "privateKey": "private-key",
                    "shortIds": ["abcd1234"],
                },
            }

    ready, problems = cm.get_xray_readiness(config)

    assert ready is True
    assert problems == []


def test_get_xray_readiness_detects_reality_template():
    config = sample_config()
    for inbound in config["inbounds"]:
        if inbound["protocol"] == "vless":
            inbound["streamSettings"] = {
                "network": "tcp",
                "security": "reality",
                "realitySettings": {
                    "serverNames": ["example.com"],
                    "privateKey": "REPLACE_WITH_XRAY_REALITY_PRIVATE_KEY",
                    "shortIds": ["abcd1234"],
                },
            }

    ready, problems = cm.get_xray_readiness(config)

    assert ready is False
    assert any("privateKey содержит шаблонное значение" in p for p in problems)


def test_get_xray_readiness_detects_missing_reality_fields():
    config = sample_config()
    for inbound in config["inbounds"]:
        if inbound["protocol"] == "vless":
            inbound["streamSettings"] = {
                "network": "tcp",
                "security": "reality",
                "realitySettings": {
                    "serverNames": [],
                    "privateKey": "",
                    "shortIds": [],
                },
            }

    ready, problems = cm.get_xray_readiness(config)

    assert ready is False
    assert any("не указан privateKey" in p for p in problems)
    assert any("не указан serverNames" in p for p in problems)
    assert any("не указан shortIds" in p for p in problems)


def test_get_all_clients_supports_all_xray_protocols():
    config = {
        "inbounds": [
            {
                "protocol": "vmess",
                "port": 443,
                "settings": {"clients": [{"email": "vmess-user", "id": "vmess-id"}]},
            },
            {
                "protocol": "vless",
                "port": 8443,
                "settings": {"clients": [{"email": "vless-user", "id": "vless-id"}]},
            },
            {
                "protocol": "shadowsocks",
                "port": 8388,
                "settings": {
                    "clients": [{"email": "ss-user", "id": "ss-id"}],
                },
            },
            {
                "protocol": "trojan",
                "port": 443,
                "settings": {"clients": [{"email": "trojan-user", "id": "trojan-id"}]},
            },
            {
                "protocol": "dokodemo-door",
                "port": 1234,
                "settings": {"clients": [{"email": "ignored", "id": "ignored-id"}]},
            },
        ]
    }

    clients = cm.get_all_clients(config)

    assert {(client["protocol"], client["name"]) for client in clients} == {
        ("vmess", "vmess-user"),
        ("vless", "vless-user"),
        ("shadowsocks", "ss-user"),
        ("trojan", "trojan-user"),
    }


def test_normalize_xray_api_config_removes_legacy_outbound_and_preserves_users():
    config = {
        "inbounds": [
            {
                "protocol": "vless",
                "tag": "vless-in",
                "settings": {"clients": [{"id": "uuid-preserved", "email": "user"}]},
                "streamSettings": {
                    "security": "reality",
                    "realitySettings": {"privateKey": "keep-this-key"},
                },
            },
            {
                "protocol": "dokodemo-door",
                "tag": "api",
                "port": 10085,
            },
        ],
        "outbounds": [
            {"protocol": "freedom", "tag": "direct"},
            {"protocol": "freedom", "tag": "api"},
        ],
        "routing": {
            "rules": [
                {"type": "field", "inboundTag": ["api"], "outboundTag": "api"},
                {"type": "field", "domain": ["example.com"], "outboundTag": "direct"},
            ]
        },
    }

    normalized = cm.normalize_xray_api_config(config)

    assert normalized["api"] == {
        "tag": "api",
        "services": ["HandlerService", "LoggerService", "StatsService"],
    }
    assert normalized["inbounds"][0]["settings"]["clients"][0]["id"] == "uuid-preserved"
    reality = normalized["inbounds"][0]["streamSettings"]["realitySettings"]
    assert reality["privateKey"] == "keep-this-key"
    assert normalized["inbounds"][1] == {
        "listen": "127.0.0.1",
        "port": 10085,
        "protocol": "dokodemo-door",
        "settings": {"address": "127.0.0.1"},
        "tag": "api",
    }
    assert [item["tag"] for item in normalized["outbounds"]] == ["direct"]
    assert normalized["routing"]["rules"] == [
        {"type": "field", "domain": ["example.com"], "outboundTag": "direct"},
        {"type": "field", "inboundTag": ["api"], "outboundTag": "api"},
    ]
    # Нормализация не изменяет исходный объект.
    assert "api" not in config
    assert any(item.get("tag") == "api" for item in config["outbounds"])


def test_normalize_xray_config_enables_user_stats_and_access_log(monkeypatch, tmp_path):
    access_log = tmp_path / "xray-access.log"
    monkeypatch.setattr(cm, "XRAY_ACCESS_LOG", access_log)

    config = sample_config()
    config["inbounds"][0]["settings"]["clients"][0]["level"] = 3
    config["policy"] = {
        "levels": {"3": {"handshake": 10}},
        "system": {"statsInboundUplink": True},
    }
    config["log"] = {
        "loglevel": "info",
        "error": "/tmp/xray-error.log",
    }

    normalized = cm.normalize_xray_api_config(config)

    assert normalized["stats"] == {}
    assert normalized["policy"]["levels"]["3"] == {
        "handshake": 10,
        "statsUserUplink": True,
        "statsUserDownlink": True,
    }
    assert normalized["policy"]["system"] == {"statsInboundUplink": True}
    assert normalized["log"] == {
        "access": str(access_log),
        "loglevel": "info",
        "error": "/tmp/xray-error.log",
    }
    assert "stats" not in config
    assert "access" not in config["log"]


def test_normalize_xray_config_adds_default_level_when_no_vless_clients():
    config = {"inbounds": [{"protocol": "vless", "settings": {"clients": []}}]}

    normalized = cm.normalize_xray_api_config(config)

    assert normalized["policy"]["levels"]["0"]["statsUserUplink"] is True
    assert normalized["policy"]["levels"]["0"]["statsUserDownlink"] is True


def test_normalize_xray_api_config_is_idempotent():
    first = cm.normalize_xray_api_config(sample_config())
    second = cm.normalize_xray_api_config(first)
    assert second == first



def test_rename_vless_client_updates_only_matching_routing_selectors():
    config = {
        "inbounds": [
            {
                "protocol": "vless",
                "tag": "vless-in",
                "settings": {
                    "clients": [{"id": "uuid-1", "email": "old-user"}],
                },
            },
            {
                "protocol": "vmess",
                "tag": "vmess-in",
                "settings": {"clients": [{"id": "vmess-1", "email": "old-user"}]},
            },
        ],
        "routing": {
            "rules": [
                {
                    "type": "field",
                    "inboundTag": ["vless-in"],
                    "user": ["old-user"],
                    "outboundTag": "proxy",
                },
                {
                    "type": "field",
                    "inboundTag": ["vless-in"],
                    "user": ["old-user", "other-user"],
                    "outboundTag": "direct",
                },
                {
                    "type": "field",
                    "inboundTag": ["vmess-in"],
                    "user": ["old-user"],
                    "outboundTag": "block",
                },
            ],
        },
    }

    assert cm.rename_client_in_config(config, "old-user", "new-user") is True

    rules = config["routing"]["rules"]
    assert rules[0]["user"] == ["new-user"]
    assert rules[1]["user"] == ["new-user", "other-user"]
    assert rules[2]["user"] == ["old-user"]


def test_remove_vless_client_cleans_routing_without_widening_shared_rules():
    config = {
        "inbounds": [
            {
                "protocol": "vless",
                "tag": "vless-in",
                "settings": {
                    "clients": [{"id": "uuid-1", "email": "target-user"}],
                },
            },
            {
                "protocol": "vmess",
                "tag": "vmess-in",
                "settings": {"clients": [{"id": "vmess-1", "email": "target-user"}]},
            },
        ],
        "routing": {
            "rules": [
                {
                    "type": "field",
                    "user": ["target-user"],
                    "outboundTag": "proxy",
                },
                {
                    "type": "field",
                    "inboundTag": ["vless-in"],
                    "user": ["target-user"],
                    "outboundTag": "proxy",
                },
                {
                    "type": "field",
                    "inboundTag": ["vless-in"],
                    "user": ["target-user", "other-user"],
                    "outboundTag": "direct",
                },
                {
                    "type": "field",
                    "inboundTag": ["vmess-in"],
                    "user": ["target-user"],
                    "outboundTag": "block",
                },
                {
                    "type": "field",
                    "domain": ["example.com"],
                    "outboundTag": "direct",
                },
            ],
        },
    }

    assert cm.remove_client_from_all_inbounds(config, "target-user") == 1

    rules = config["routing"]["rules"]
    assert len(rules) == 4
    # The unscoped selector is ambiguous because another protocol has the
    # same email; leave it untouched instead of changing that client's route.
    assert rules[0]["user"] == ["target-user"]
    # The VLESS-only selector is removed, and shared selectors retain others.
    assert rules[1]["user"] == ["other-user"]
    assert rules[2]["user"] == ["target-user"]
    assert rules[3]["domain"] == ["example.com"]
    assert config["inbounds"][1]["settings"]["clients"][0]["email"] == "target-user"


def test_vless_route_sync_preserves_scalar_user_shape_on_rename():
    config = {
        "inbounds": [
            {
                "protocol": "vless",
                "tag": "vless-in",
                "settings": {"clients": [{"id": "uuid-1", "email": "old-user"}]},
            }
        ],
        "routing": {
            "rules": [
                {
                    "type": "field",
                    "user": "old-user",
                    "outboundTag": "proxy",
                }
            ]
        },
    }

    assert cm.rename_client_in_config(config, "old-user", "new-user") is True
    assert config["routing"]["rules"][0]["user"] == "new-user"



def test_remove_vless_client_removes_unscoped_selector_when_identity_is_unique():
    config = {
        "inbounds": [
            {
                "protocol": "vless",
                "tag": "vless-in",
                "settings": {"clients": [{"id": "uuid-1", "email": "target-user"}]},
            }
        ],
        "routing": {
            "rules": [
                {
                    "type": "field",
                    "user": ["target-user"],
                    "outboundTag": "proxy",
                }
            ]
        },
    }

    assert cm.remove_client_from_all_inbounds(config, "target-user") == 1
    assert config["routing"]["rules"] == []
