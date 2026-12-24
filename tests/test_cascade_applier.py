import json

import pytest

from services.cascade import applier

CHAIN_ID = "bbe323723f324cf2b0dbbde9bad3eeed"

CONNECTION = {
    "address": "192.0.2.10",
    "port": 2097,
    "uuid": "11111111-1111-4111-8111-111111111111",
    "flow": "xtls-rprx-vision",
    "server_name": "speed.cloudflare.com",
    "public_key": "Xm3kOItCRU6rvXVyMJnNW62NULnT1XFpJtYw7b8pzhc",
    "short_id": "e7d2a3e7a69d4cf0",
}


def sample_config():
    return {
        "inbounds": [
            {
                "tag": "vless-in",
                "port": 50837,
                "protocol": "vless",
                "settings": {"clients": []},
            }
        ],
        "outbounds": [
            {"tag": "direct", "protocol": "freedom"},
            {"tag": "block", "protocol": "blackhole"},
        ],
        "routing": {"rules": []},
    }


def test_build_candidate_adds_only_cascade_outbound():
    original = sample_config()

    candidate, tag = applier.build_cascade_candidate(original, CONNECTION, CHAIN_ID)

    assert tag == f"zvertbot-cascade-{CHAIN_ID}"
    assert len(candidate["outbounds"]) == 3
    assert candidate["outbounds"][-1]["protocol"] == "vless"
    assert candidate["outbounds"][-1]["settings"]["vnext"][0]["port"] == 2097
    assert candidate["routing"] == original["routing"]
    assert len(original["outbounds"]) == 2


def test_build_candidate_rejects_duplicate_outbound():
    config = sample_config()
    config["outbounds"].append(
        {"tag": f"zvertbot-cascade-{CHAIN_ID}", "protocol": "vless"}
    )

    with pytest.raises(ValueError, match="уже существует"):
        applier.build_cascade_candidate(config, CONNECTION, CHAIN_ID)


def test_build_candidate_rejects_invalid_chain_id():
    with pytest.raises(ValueError, match="ID каскада"):
        applier.build_cascade_candidate(sample_config(), CONNECTION, "bad id")


def test_apply_candidate_creates_backup_and_saves_config(tmp_path, monkeypatch):
    config_file = tmp_path / "config.json"
    original = sample_config()
    config_file.write_text(json.dumps(original), encoding="utf-8")

    monkeypatch.setattr(applier.config_manager, "XRAY_CONF", config_file)
    monkeypatch.setattr(
        applier.config_manager, "validate_xray_config", lambda _config: True
    )

    candidate, _ = applier.build_cascade_candidate(original, CONNECTION, CHAIN_ID)

    backup = applier.apply_cascade_candidate(candidate, original)

    assert config_file.exists()
    assert json.loads(config_file.read_text(encoding="utf-8")) == candidate
    assert json.loads(open(backup, encoding="utf-8").read()) == original


def test_apply_candidate_restores_original_after_save_error(tmp_path, monkeypatch):
    config_file = tmp_path / "config.json"
    original = sample_config()
    original_text = json.dumps(original)
    config_file.write_text(original_text, encoding="utf-8")

    monkeypatch.setattr(applier.config_manager, "XRAY_CONF", config_file)
    monkeypatch.setattr(
        applier.config_manager, "validate_xray_config", lambda _config: True
    )

    def broken_save(_candidate):
        config_file.write_text("broken", encoding="utf-8")
        raise OSError("simulated save failure")

    monkeypatch.setattr(applier.config_manager, "save_xray_config", broken_save)

    candidate, _ = applier.build_cascade_candidate(original, CONNECTION, CHAIN_ID)

    with pytest.raises(OSError, match="simulated save failure"):
        applier.apply_cascade_candidate(candidate, original)

    assert config_file.read_text(encoding="utf-8") == original_text


def test_apply_candidate_rejects_changed_config(tmp_path, monkeypatch):
    config_file = tmp_path / "config.json"
    original = sample_config()
    config_file.write_text(json.dumps(original), encoding="utf-8")

    changed = sample_config()
    changed["log"] = {"loglevel": "debug"}

    monkeypatch.setattr(applier.config_manager, "XRAY_CONF", config_file)
    monkeypatch.setattr(
        applier.config_manager,
        "load_xray_config",
        lambda: changed,
    )

    candidate, _ = applier.build_cascade_candidate(original, CONNECTION, CHAIN_ID)

    with pytest.raises(RuntimeError, match="изменилась"):
        applier.apply_cascade_candidate(candidate, original)

    assert json.loads(config_file.read_text(encoding="utf-8")) == original


def test_apply_candidate_stops_when_validation_fails(tmp_path, monkeypatch):
    config_file = tmp_path / "config.json"
    original = sample_config()
    config_file.write_text(json.dumps(original), encoding="utf-8")

    monkeypatch.setattr(applier.config_manager, "XRAY_CONF", config_file)
    monkeypatch.setattr(
        applier.config_manager, "validate_xray_config", lambda _config: False
    )
    save = pytest.MonkeyPatch()
    save.setattr(
        applier.config_manager,
        "save_xray_config",
        lambda _config: pytest.fail("save must not be called"),
    )

    candidate, _ = applier.build_cascade_candidate(original, CONNECTION, CHAIN_ID)

    try:
        with pytest.raises(ValueError, match="не прошёл проверку"):
            applier.apply_cascade_candidate(candidate, original)
    finally:
        save.undo()

    assert json.loads(config_file.read_text(encoding="utf-8")) == original
    assert list(tmp_path.glob("config.json.bak-*")) == []


def test_apply_candidate_stops_when_backup_creation_fails(tmp_path, monkeypatch):
    config_file = tmp_path / "config.json"
    original = sample_config()
    original_text = json.dumps(original)
    config_file.write_text(original_text, encoding="utf-8")

    monkeypatch.setattr(applier.config_manager, "XRAY_CONF", config_file)
    monkeypatch.setattr(
        applier.config_manager, "validate_xray_config", lambda _config: True
    )

    def broken_backup(_path):
        raise OSError("backup creation failed")

    monkeypatch.setattr(applier, "_create_backup", broken_backup)
    save = pytest.MonkeyPatch()
    save.setattr(
        applier.config_manager,
        "save_xray_config",
        lambda _config: pytest.fail("save must not be called"),
    )

    candidate, _ = applier.build_cascade_candidate(original, CONNECTION, CHAIN_ID)

    try:
        with pytest.raises(OSError, match="backup creation failed"):
            applier.apply_cascade_candidate(candidate, original)
    finally:
        save.undo()

    assert config_file.read_text(encoding="utf-8") == original_text


def test_apply_candidate_reports_rollback_failure_and_keeps_backup(
    tmp_path, monkeypatch
):
    config_file = tmp_path / "config.json"
    original = sample_config()
    original_text = json.dumps(original)
    config_file.write_text(original_text, encoding="utf-8")

    monkeypatch.setattr(applier.config_manager, "XRAY_CONF", config_file)
    monkeypatch.setattr(
        applier.config_manager, "validate_xray_config", lambda _config: True
    )

    def broken_save(_candidate):
        config_file.write_text("broken", encoding="utf-8")
        raise OSError("save failed")

    def broken_rollback(_path, _content):
        raise OSError("rollback failed")

    monkeypatch.setattr(applier.config_manager, "save_xray_config", broken_save)
    monkeypatch.setattr(applier, "atomic_write", broken_rollback)

    candidate, _ = applier.build_cascade_candidate(original, CONNECTION, CHAIN_ID)

    with pytest.raises(RuntimeError, match="ошибка восстановления") as error:
        applier.apply_cascade_candidate(candidate, original)

    backup_path = error.value.args[0].split("резервная копия: ", 1)[1]
    backup = tmp_path / backup_path.split("/")[-1]

    assert backup.is_file()
    assert backup.read_text(encoding="utf-8") == original_text
    assert config_file.read_text(encoding="utf-8") == "broken"


def test_apply_candidate_backup_permissions_are_restricted(tmp_path, monkeypatch):
    config_file = tmp_path / "config.json"
    original = sample_config()
    config_file.write_text(json.dumps(original), encoding="utf-8")

    monkeypatch.setattr(applier.config_manager, "XRAY_CONF", config_file)
    monkeypatch.setattr(
        applier.config_manager, "validate_xray_config", lambda _config: True
    )

    candidate, _ = applier.build_cascade_candidate(original, CONNECTION, CHAIN_ID)
    backup_path = applier.apply_cascade_candidate(candidate, original)

    backup = tmp_path / backup_path.split("/")[-1]
    assert backup.stat().st_mode & 0o777 == 0o600


def test_apply_candidate_rejects_routing_changes(tmp_path, monkeypatch):
    config_file = tmp_path / "config.json"
    original = sample_config()
    config_file.write_text(json.dumps(original), encoding="utf-8")

    monkeypatch.setattr(applier.config_manager, "XRAY_CONF", config_file)
    monkeypatch.setattr(
        applier.config_manager, "validate_xray_config", lambda _config: True
    )

    candidate, _ = applier.build_cascade_candidate(original, CONNECTION, CHAIN_ID)
    candidate["routing"]["rules"].append({"type": "field", "outboundTag": "direct"})

    with pytest.raises(ValueError, match="за пределами"):
        applier.apply_cascade_candidate(candidate, original)

    assert json.loads(config_file.read_text(encoding="utf-8")) == original
    assert list(tmp_path.glob("config.json.bak-*")) == []


def test_apply_candidate_rejects_inbound_changes(tmp_path, monkeypatch):
    config_file = tmp_path / "config.json"
    original = sample_config()
    config_file.write_text(json.dumps(original), encoding="utf-8")

    monkeypatch.setattr(applier.config_manager, "XRAY_CONF", config_file)
    monkeypatch.setattr(
        applier.config_manager, "validate_xray_config", lambda _config: True
    )

    candidate, _ = applier.build_cascade_candidate(original, CONNECTION, CHAIN_ID)
    candidate["inbounds"][0]["port"] = 12345

    with pytest.raises(ValueError, match="за пределами"):
        applier.apply_cascade_candidate(candidate, original)

    assert json.loads(config_file.read_text(encoding="utf-8")) == original


def test_apply_candidate_rejects_multiple_added_outbounds(tmp_path, monkeypatch):
    config_file = tmp_path / "config.json"
    original = sample_config()
    config_file.write_text(json.dumps(original), encoding="utf-8")

    monkeypatch.setattr(applier.config_manager, "XRAY_CONF", config_file)
    monkeypatch.setattr(
        applier.config_manager, "validate_xray_config", lambda _config: True
    )

    candidate, _ = applier.build_cascade_candidate(original, CONNECTION, CHAIN_ID)
    candidate["outbounds"].append({"tag": "direct-copy", "protocol": "freedom"})

    with pytest.raises(ValueError, match="ровно один outbound"):
        applier.apply_cascade_candidate(candidate, original)

    assert json.loads(config_file.read_text(encoding="utf-8")) == original


def test_build_replacement_candidate_preserves_tag_and_routes():
    original = sample_config()
    tag = f"zvertbot-cascade-{CHAIN_ID}"
    original["outbounds"].append(applier.build_cascade_outbound(tag=tag, **CONNECTION))
    original["routing"]["rules"].append(
        {
            "type": "field",
            "inboundTag": ["vless-in"],
            "user": ["alice"],
            "outboundTag": tag,
        }
    )
    original_managed = dict(original["outbounds"][-1])
    candidate, returned_tag = applier.build_cascade_replacement_candidate(
        original, CONNECTION, CHAIN_ID
    )
    assert returned_tag == tag
    assert (
        candidate["outbounds"][-1]["settings"]["vnext"][0]["address"]
        == CONNECTION["address"]
    )
    assert candidate["routing"] == original["routing"]
    assert original["outbounds"][-1] == original_managed


def test_build_replacement_requires_existing_managed_outbound():
    with pytest.raises(ValueError, match="ровно один outbound"):
        applier.build_cascade_replacement_candidate(
            sample_config(), CONNECTION, CHAIN_ID
        )


def test_build_removal_removes_owned_route_and_preserves_unrelated_fin_rule():
    original = sample_config()
    tag = f"zvertbot-cascade-{CHAIN_ID}"
    original["outbounds"].append(applier.build_cascade_outbound(tag=tag, **CONNECTION))
    cascade_rule = {
        "type": "field",
        "inboundTag": ["zvertbot-vless-in-2097"],
        "user": ["ZverXF3"],
        "outboundTag": tag,
    }
    fin_rule = {
        "type": "field",
        "inboundTag": ["vless-fin"],
        "user": ["FIN"],
        "outboundTag": "fin",
    }
    original["routing"]["rules"] = [cascade_rule, fin_rule]

    candidate, returned_tag = applier.build_cascade_removal_candidate(
        original, CHAIN_ID
    )

    assert returned_tag == tag
    assert candidate["routing"]["rules"] == [fin_rule]
    assert candidate["outbounds"] == original["outbounds"][:-1]
    assert original["routing"]["rules"] == [cascade_rule, fin_rule]


def test_build_removal_keeps_unrelated_routing_rules_unchanged():
    original = sample_config()
    tag = f"zvertbot-cascade-{CHAIN_ID}"
    original["outbounds"].append(applier.build_cascade_outbound(tag=tag, **CONNECTION))
    unrelated = {"type": "field", "outboundTag": "direct"}
    original["routing"]["rules"].append(unrelated)

    candidate, _ = applier.build_cascade_removal_candidate(original, CHAIN_ID)

    assert candidate["routing"]["rules"] == [unrelated]


def test_build_removal_refuses_multi_user_rule_even_with_managed_shape():
    original = sample_config()
    tag = f"zvertbot-cascade-{CHAIN_ID}"
    original["outbounds"].append(applier.build_cascade_outbound(tag=tag, **CONNECTION))
    original["routing"]["rules"].append(
        {
            "type": "field",
            "inboundTag": ["vless-in"],
            "user": ["client-a", "client-b"],
            "outboundTag": tag,
        }
    )

    with pytest.raises(ValueError, match="сторонним или нестандартным"):
        applier.build_cascade_removal_candidate(original, CHAIN_ID)


def test_build_removal_refuses_unknown_balancer_dependency():
    original = sample_config()
    tag = f"zvertbot-cascade-{CHAIN_ID}"
    original["outbounds"].append(applier.build_cascade_outbound(tag=tag, **CONNECTION))
    original["routing"]["balancers"] = [
        {"tag": "shared-balancer", "selector": [tag, "other-outbound"]}
    ]

    with pytest.raises(ValueError, match="балансировщиком"):
        applier.build_cascade_removal_candidate(original, CHAIN_ID)


def test_build_removal_refuses_unknown_direct_reference():
    original = sample_config()
    tag = f"zvertbot-cascade-{CHAIN_ID}"
    original["outbounds"].append(applier.build_cascade_outbound(tag=tag, **CONNECTION))
    original["routing"]["rules"].append(
        {"type": "field", "outboundTag": tag, "domain": ["example.com"]}
    )

    with pytest.raises(ValueError, match="сторонним или нестандартным"):
        applier.build_cascade_removal_candidate(original, CHAIN_ID)


def test_removal_validation_preserves_routing_without_rules_key():
    original = sample_config()
    tag = f"zvertbot-cascade-{CHAIN_ID}"
    original["outbounds"].append(applier.build_cascade_outbound(tag=tag, **CONNECTION))
    original["routing"] = {"domainStrategy": "IPIfNonMatch"}

    candidate, _ = applier.build_cascade_removal_candidate(original, CHAIN_ID)

    applier._validate_managed_outbound_delta(
        candidate, original, "remove", CHAIN_ID
    )
    assert candidate["routing"] == original["routing"]


def test_build_removal_removes_only_unused_managed_outbound():
    original = sample_config()
    tag = f"zvertbot-cascade-{CHAIN_ID}"
    original["outbounds"].append(applier.build_cascade_outbound(tag=tag, **CONNECTION))
    candidate, returned_tag = applier.build_cascade_removal_candidate(
        original, CHAIN_ID
    )
    assert returned_tag == tag
    assert len(candidate["outbounds"]) == len(original["outbounds"]) - 1
    assert candidate["outbounds"][-1]["tag"] == "block"
    assert candidate["routing"] == original["routing"]


def test_remove_outbound_saves_validated_candidate_and_backup(tmp_path, monkeypatch):
    config_file = tmp_path / "config.json"
    original = sample_config()
    tag = f"zvertbot-cascade-{CHAIN_ID}"
    original["outbounds"].append(applier.build_cascade_outbound(tag=tag, **CONNECTION))
    config_file.write_text(json.dumps(original), encoding="utf-8")
    monkeypatch.setattr(applier.config_manager, "XRAY_CONF", config_file)
    monkeypatch.setattr(applier.config_manager, "load_xray_config", lambda: original)
    monkeypatch.setattr(applier.config_manager, "validate_xray_config", lambda _c: True)
    monkeypatch.setattr(applier, "get_service_state", lambda _s: "active")
    monkeypatch.setattr(applier, "restart_service", lambda _s: None)
    monkeypatch.setattr(applier, "delete_connection_check", lambda _chain_id: None)
    backup = applier.remove_cascade_outbound(CHAIN_ID)
    saved = json.loads(config_file.read_text(encoding="utf-8"))
    assert all(item.get("tag") != tag for item in saved["outbounds"])
    assert json.loads(open(backup, encoding="utf-8").read()) == original

def test_remove_outbound_does_not_invalidate_check_before_backup(tmp_path, monkeypatch):
    config_file = tmp_path / "config.json"
    original = sample_config()
    tag = f"zvertbot-cascade-{CHAIN_ID}"
    original["outbounds"].append(applier.build_cascade_outbound(tag=tag, **CONNECTION))
    config_file.write_text(json.dumps(original), encoding="utf-8")
    monkeypatch.setattr(applier.config_manager, "XRAY_CONF", config_file)
    monkeypatch.setattr(applier.config_manager, "load_xray_config", lambda: original)
    monkeypatch.setattr(applier.config_manager, "validate_xray_config", lambda _c: True)
    monkeypatch.setattr(applier, "get_service_state", lambda _s: "active")
    def fail_backup(_path):
        raise OSError("backup")

    monkeypatch.setattr(applier, "_create_backup", fail_backup)
    deleted = []
    monkeypatch.setattr(
        applier, "delete_connection_check", lambda chain_id: deleted.append(chain_id)
    )

    with pytest.raises(OSError, match="backup"):
        applier.remove_cascade_outbound(CHAIN_ID)

    assert deleted == []
    assert json.loads(config_file.read_text(encoding="utf-8")) == original


def test_remove_outbound_rolls_back_when_xray_restart_fails(tmp_path, monkeypatch):
    config_file = tmp_path / "config.json"
    original = sample_config()
    tag = f"zvertbot-cascade-{CHAIN_ID}"
    original["outbounds"].append(applier.build_cascade_outbound(tag=tag, **CONNECTION))
    config_file.write_text(json.dumps(original), encoding="utf-8")
    monkeypatch.setattr(applier.config_manager, "XRAY_CONF", config_file)
    monkeypatch.setattr(applier.config_manager, "load_xray_config", lambda: original)
    monkeypatch.setattr(applier.config_manager, "validate_xray_config", lambda _c: True)
    monkeypatch.setattr(applier, "get_service_state", lambda _s: "active")
    attempts = {"count": 0}

    def restart(_service):
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise RuntimeError("restart failed")

    monkeypatch.setattr(applier, "restart_service", restart)
    monkeypatch.setattr(applier, "delete_connection_check", lambda _chain_id: None)
    with pytest.raises(RuntimeError, match="исходная конфигурация восстановлена"):
        applier.remove_cascade_outbound(CHAIN_ID)

    assert json.loads(config_file.read_text(encoding="utf-8")) == original
    assert attempts["count"] == 2


def test_build_removal_recovers_orphaned_legacy_vless_outbound():
    original = sample_config()
    tag = f"zvertbot-cascade-{CHAIN_ID}"
    # Ownership is established by the bot's namespaced tag, not by requiring
    # the outbound to match the latest Reality schema byte-for-byte.
    original["outbounds"].append(
        {"tag": tag, "protocol": "vless", "settings": {"legacy": True}}
    )

    candidate, returned_tag = applier.build_cascade_removal_candidate(
        original, CHAIN_ID
    )

    assert returned_tag == tag
    assert all(item.get("tag") != tag for item in candidate["outbounds"])
    assert candidate["routing"] == original["routing"]


def test_replacement_preserves_optional_reality_spider_x():
    original = sample_config()
    tag = f"zvertbot-cascade-{CHAIN_ID}"
    connection = {**CONNECTION, "spider_x": "/custom/path"}
    original["outbounds"].append(
        applier.build_cascade_outbound(tag=tag, **connection)
    )

    candidate, returned_tag = applier.build_cascade_replacement_candidate(
        original, connection, CHAIN_ID
    )

    assert returned_tag == tag
    assert candidate["outbounds"][-1]["streamSettings"]["realitySettings"][
        "spiderX"
    ] == "/custom/path"
    assert applier._is_managed_cascade_outbound(candidate["outbounds"][-1], tag)


def test_build_candidate_accepts_chain_ids_supported_by_registry_model():
    candidate, tag = applier.build_cascade_candidate(
        sample_config(), CONNECTION, "chain-1"
    )

    assert tag == "zvertbot-cascade-chain-1"
    assert candidate["outbounds"][-1]["tag"] == tag
