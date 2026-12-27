import json

import pytest

from services.cascade import applier
from services.xray import config_transaction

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
    assert candidate["outbounds"][-1]["settings"]["port"] == 2097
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


def test_build_replacement_candidate_preserves_tag_and_routes():
    original = sample_config()
    tag = f"zvertbot-cascade-{CHAIN_ID}"
    original["outbounds"].append(
        applier.build_cascade_outbound(tag=tag, **CONNECTION)
    )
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
        candidate["outbounds"][-1]["settings"]["address"]
        == CONNECTION["address"]
    )
    assert candidate["routing"] == original["routing"]
    assert original["outbounds"][-1] == original_managed


def test_build_replacement_recreates_missing_managed_outbound():
    original = sample_config()

    candidate, returned_tag = applier.build_cascade_replacement_candidate(
        original, CONNECTION, CHAIN_ID
    )

    assert returned_tag == f"zvertbot-cascade-{CHAIN_ID}"
    assert len(candidate["outbounds"]) == len(original["outbounds"]) + 1
    assert candidate["outbounds"][-1]["tag"] == returned_tag
    assert candidate["outbounds"][-1]["settings"]["address"] == CONNECTION["address"]
    assert original["outbounds"] == sample_config()["outbounds"]


def test_build_replacement_rejects_ambiguous_managed_outbounds():
    original = sample_config()
    tag = f"zvertbot-cascade-{CHAIN_ID}"
    original["outbounds"].extend(
        [
            applier.build_cascade_outbound(tag=tag, **CONNECTION),
            applier.build_cascade_outbound(tag=tag, **CONNECTION),
        ]
    )

    with pytest.raises(ValueError, match="несколько выходных подключений"):
        applier.build_cascade_replacement_candidate(original, CONNECTION, CHAIN_ID)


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


def test_build_removal_cleans_multi_user_route_without_touching_other_rules():
    original = sample_config()
    tag = f"zvertbot-cascade-{CHAIN_ID}"
    original["outbounds"].append(applier.build_cascade_outbound(tag=tag, **CONNECTION))
    owned_by_xray_rule = {
        "type": "field",
        "inboundTag": ["vless-in"],
        "user": ["client-a", "client-b"],
        "outboundTag": tag,
    }
    unrelated = {"type": "field", "outboundTag": "direct"}
    original["routing"]["rules"] = [owned_by_xray_rule, unrelated]

    candidate, _ = applier.build_cascade_removal_candidate(original, CHAIN_ID)

    assert candidate["routing"]["rules"] == [unrelated]


def test_build_removal_prunes_target_from_shared_balancer():
    original = sample_config()
    tag = f"zvertbot-cascade-{CHAIN_ID}"
    original["outbounds"].append(applier.build_cascade_outbound(tag=tag, **CONNECTION))
    original["outbounds"].append(
        {"tag": "other-outbound", "protocol": "freedom"}
    )
    original["routing"]["balancers"] = [
        {"tag": "shared-balancer", "selector": [tag, "other-outbound"]}
    ]
    balancer_rule = {"type": "field", "balancerTag": "shared-balancer"}
    original["routing"]["rules"] = [balancer_rule]

    candidate, _ = applier.build_cascade_removal_candidate(original, CHAIN_ID)

    assert candidate["routing"]["balancers"] == [
        {"tag": "shared-balancer", "selector": ["other-outbound"]}
    ]
    assert candidate["routing"]["rules"] == [balancer_rule]


@pytest.mark.parametrize(
    ("section", "reference"),
    [
        ("proxySettings", {"tag": f"zvertbot-cascade-{CHAIN_ID}"}),
    ],
)
def test_build_removal_refuses_proxy_settings_reference(section, reference):
    original = sample_config()
    tag = f"zvertbot-cascade-{CHAIN_ID}"
    original["outbounds"].append(
        applier.build_cascade_outbound(tag=tag, **CONNECTION)
    )
    original["outbounds"][0][section] = reference

    with pytest.raises(ValueError, match="proxySettings"):
        applier.build_cascade_removal_candidate(original, CHAIN_ID)


@pytest.mark.parametrize("section", ["observatory", "burstObservatory"])
def test_build_removal_cleans_observatory_selector(section):
    original = sample_config()
    tag = f"zvertbot-cascade-{CHAIN_ID}"
    original["outbounds"].append(
        applier.build_cascade_outbound(tag=tag, **CONNECTION)
    )
    original[section] = {"subjectSelector": [tag]}

    candidate, _ = applier.build_cascade_removal_candidate(original, CHAIN_ID)

    assert candidate[section]["subjectSelector"] == []


def test_build_removal_cleans_non_cascade_direct_reference():
    original = sample_config()
    tag = f"zvertbot-cascade-{CHAIN_ID}"
    original["outbounds"].append(applier.build_cascade_outbound(tag=tag, **CONNECTION))
    target_rule = {
        "type": "field",
        "outboundTag": tag,
        "domain": ["example.com"],
    }
    unrelated_rule = {"type": "field", "outboundTag": "direct"}
    original["routing"]["rules"] = [target_rule, unrelated_rule]

    candidate, _ = applier.build_cascade_removal_candidate(original, CHAIN_ID)

    assert candidate["routing"]["rules"] == [unrelated_rule]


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
    monkeypatch.setattr(config_transaction, "get_service_state", lambda _s: "active")
    monkeypatch.setattr(config_transaction, "restart_service", lambda _s: None)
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
    monkeypatch.setattr(config_transaction, "get_service_state", lambda _s: "active")
    def fail_backup(_path):
        raise OSError("backup")

    monkeypatch.setattr(config_transaction, "create_config_backup", fail_backup)
    deleted = []
    monkeypatch.setattr(
        applier, "delete_connection_check", lambda chain_id: deleted.append(chain_id)
    )

    with pytest.raises(RuntimeError, match="backup") as exc_info:
        applier.remove_cascade_outbound(CHAIN_ID)

    assert isinstance(exc_info.value.__cause__, OSError)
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
    monkeypatch.setattr(config_transaction, "get_service_state", lambda _s: "active")
    attempts = {"count": 0}

    def restart(_service):
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise RuntimeError("restart failed")

    monkeypatch.setattr(config_transaction, "restart_service", restart)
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


def test_remove_outbound_removes_exact_managed_client_routes(monkeypatch):
    original = sample_config()
    tag = f"zvertbot-cascade-{CHAIN_ID}"
    original["inbounds"][0]["settings"]["clients"] = [
        {
            "email": "ZverXF3",
            "id": "11111111-1111-4111-8111-111111111111",
        }
    ]
    original["outbounds"].append(applier.build_cascade_outbound(tag=tag, **CONNECTION))
    original["routing"]["rules"].append(
        {
            "type": "field",
            "inboundTag": ["vless-in"],
            "user": ["ZverXF3"],
            "outboundTag": tag,
        }
    )
    monkeypatch.setattr(applier.config_manager, "load_xray_config", lambda: original)
    applied = {}

    def capture(candidate, current, operation, chain_id):
        applied.update(
            candidate=candidate,
            current=current,
            operation=operation,
            chain_id=chain_id,
        )
        return "/backup/xray.json"

    monkeypatch.setattr(applier, "_apply_managed_outbound_candidate", capture)

    backup = applier.remove_cascade_outbound(CHAIN_ID)

    assert backup == "/backup/xray.json"
    assert applied["operation"] == "remove"
    assert applied["chain_id"] == CHAIN_ID
    assert all(
        item.get("tag") != tag for item in applied["candidate"]["outbounds"]
    )
    assert applied["candidate"]["routing"]["rules"] == []
    assert original["routing"]["rules"][0]["outboundTag"] == tag


def test_remove_outbound_rejects_non_managed_direct_route(monkeypatch):
    original = sample_config()
    tag = f"zvertbot-cascade-{CHAIN_ID}"
    original["outbounds"].append(applier.build_cascade_outbound(tag=tag, **CONNECTION))
    original["routing"]["rules"].append(
        {
            "type": "field",
            "user": ["ZverXF3"],
            "outboundTag": tag,
        }
    )
    monkeypatch.setattr(applier.config_manager, "load_xray_config", lambda: original)
    monkeypatch.setattr(
        applier,
        "_apply_managed_outbound_candidate",
        lambda *args: pytest.fail("Unsafe route must block outbound deletion"),
    )

    with pytest.raises(ValueError, match="сторонние или нестандартные"):
        applier.remove_cascade_outbound(CHAIN_ID)


def test_inspect_cascade_outbound_removal_returns_affected_clients():
    original = sample_config()
    tag = f"zvertbot-cascade-{CHAIN_ID}"
    original["inbounds"][0]["settings"]["clients"] = [
        {
            "email": "ZverXF3",
            "id": "11111111-1111-4111-8111-111111111111",
        }
    ]
    original["outbounds"].append(applier.build_cascade_outbound(tag=tag, **CONNECTION))
    original["routing"]["rules"].append(
        {
            "type": "field",
            "inboundTag": ["vless-in"],
            "user": ["ZverXF3"],
            "outboundTag": tag,
        }
    )

    assert applier.inspect_cascade_outbound_removal(original, CHAIN_ID) == [
        "ZverXF3"
    ]



def test_remove_outbound_restores_connection_check_after_partial_metadata_failure(
    monkeypatch,
):
    check = {
        "checked_at": "2026-12-25T12:00:00+00:00",
        "success": True,
        "message": "OK",
    }
    state = {"check": dict(check), "deleted": False}

    monkeypatch.setattr(
        applier,
        "get_connection_check",
        lambda _chain_id: dict(state["check"]) if state["check"] else None,
    )

    def delete_then_fail(_chain_id):
        state["check"] = None
        state["deleted"] = True
        raise OSError("metadata fsync failed")

    def restore(_chain_id, value):
        state["check"] = dict(value)

    monkeypatch.setattr(applier, "delete_connection_check", delete_then_fail)
    monkeypatch.setattr(applier, "save_connection_check", restore)

    with pytest.raises(OSError, match="metadata fsync failed"):
        applier._delete_connection_check_with_rollback(CHAIN_ID, check)

    assert state["deleted"] is True
    assert state["check"] == check


def test_remove_outbound_reports_failed_connection_check_rollback(monkeypatch):
    check = {
        "checked_at": "2026-12-25T12:00:00+00:00",
        "success": True,
        "message": "OK",
    }
    monkeypatch.setattr(
        applier, "delete_connection_check",
        lambda _chain_id: (_ for _ in ()).throw(OSError("delete failed")),
    )
    monkeypatch.setattr(
        applier, "save_connection_check",
        lambda *_args: (_ for _ in ()).throw(OSError("restore failed")),
    )

    with pytest.raises(RuntimeError, match="Не удалось восстановить результат"):
        applier._delete_connection_check_with_rollback(CHAIN_ID, check)


@pytest.mark.parametrize("chain_id", [None, 123, ["chain"]])
def test_build_candidate_rejects_non_string_chain_id(chain_id):
    with pytest.raises(ValueError, match="ID каскада"):
        applier.build_cascade_candidate(sample_config(), CONNECTION, chain_id)


def test_build_candidate_rejects_explicit_null_outbounds():
    with pytest.raises(ValueError, match="outbounds"):
        applier.build_cascade_candidate(
            {**sample_config(), "outbounds": None}, CONNECTION, CHAIN_ID
        )


def test_replacement_migrates_existing_legacy_managed_outbound():
    tag = f"zvertbot-cascade-{CHAIN_ID}"
    original = sample_config()
    original["outbounds"].append(
        {
            "tag": tag,
            "protocol": "vless",
            "settings": {
                "vnext": [
                    {
                        "address": "old.example.net",
                        "port": 443,
                        "users": [
                            {
                                "id": CONNECTION["uuid"],
                                "encryption": "none",
                                "flow": "xtls-rprx-vision",
                            }
                        ],
                    }
                ]
            },
            "streamSettings": {
                "network": "tcp",
                "security": "reality",
                "realitySettings": {
                    "serverName": "speed.cloudflare.com",
                    "fingerprint": "chrome",
                    "publicKey": CONNECTION["public_key"],
                    "shortId": CONNECTION["short_id"],
                },
            },
        }
    )

    candidate, returned_tag = applier.build_cascade_replacement_candidate(
        original, CONNECTION, CHAIN_ID
    )

    migrated = candidate["outbounds"][-1]
    assert returned_tag == tag
    assert migrated["settings"]["address"] == CONNECTION["address"]
    assert migrated["settings"]["id"] == CONNECTION["uuid"]
    assert migrated["streamSettings"]["realitySettings"]["password"] == (
        CONNECTION["public_key"]
    )
    assert "vnext" not in migrated["settings"]
    assert "publicKey" not in migrated["streamSettings"]["realitySettings"]
