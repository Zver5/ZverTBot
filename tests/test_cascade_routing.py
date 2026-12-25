from copy import deepcopy

import pytest

from services.cascade import routing
from services.xray.client_routing import can_replace_client_outbound_route

from services.cascade.routing import (
    build_client_route_candidate,
    discover_cascade_clients,
    inspect_client_route,
)

CHAIN_ID = "bbe323723f324cf2b0dbbde9bad3eeed"
TAG = f"zvertbot-cascade-{CHAIN_ID}"


def sample_config():
    return {
        "inbounds": [
            {
                "tag": "vless-reality-50837",
                "port": 50837,
                "protocol": "vless",
                "settings": {
                    "clients": [
                        {"id": "uuid-xray", "email": "xray"},
                        {"id": "uuid-other", "email": "other"},
                    ]
                },
            },
            {
                "tag": "vless-reality-50838",
                "port": 50838,
                "protocol": "vless",
                "settings": {"clients": [{"id": "uuid-xray", "email": "xray"}]},
            },
        ],
        "outbounds": [
            {"tag": "direct", "protocol": "freedom"},
            {"tag": TAG, "protocol": "vless"},
        ],
        "routing": {"rules": []},
    }


def test_discover_clients_maps_names_to_inbound_tags():
    clients = discover_cascade_clients(sample_config())

    xray = next(item for item in clients if item["name"] == "xray")
    assert xray["inbound_tags"] == [
        "vless-reality-50837",
        "vless-reality-50838",
    ]
    assert xray["ports"] == [50837, 50838]


def test_discover_clients_supports_legacy_inbound_without_tag():
    config = sample_config()
    del config["inbounds"][0]["tag"]

    clients = discover_cascade_clients(config)

    xray = next(item for item in clients if item["name"] == "xray")
    assert xray["inbound_tags"] == [
        "zvertbot-vless-in-50837",
        "vless-reality-50838",
    ]
    assert "tag" not in config["inbounds"][0]


def test_discover_clients_rejects_duplicate_name_with_different_uuids():
    config = sample_config()
    config["inbounds"][1]["settings"]["clients"][0]["id"] = "uuid-different"
    config["inbounds"][1]["settings"]["clients"][0]["email"] = "xray"

    with pytest.raises(ValueError, match="несколькими UUID"):
        discover_cascade_clients(config)


def test_inspect_route_is_read_only_and_reports_actual_rule():
    config = sample_config()
    before = deepcopy(config)

    state = inspect_client_route(config, CHAIN_ID, "xray")

    assert state == {
        "outbound_present": True,
        "route_present": False,
        "route_count": 0,
        "effective": False,
        "conflict": False,
    }
    assert config == before

    routed, _, _ = build_client_route_candidate(
        config, CHAIN_ID, "xray", enabled=True
    )
    config["routing"]["rules"] = routed["routing"]["rules"]

    assert inspect_client_route(config, CHAIN_ID, "xray")["effective"] is True


def test_build_enable_candidate_routes_only_selected_client():
    original = sample_config()

    candidate, tag, changed = build_client_route_candidate(
        original, CHAIN_ID, "xray", enabled=True
    )

    assert changed is True
    assert tag == TAG
    assert candidate["routing"]["rules"][0] == {
        "type": "field",
        "inboundTag": ["vless-reality-50837", "vless-reality-50838"],
        "user": ["xray"],
        "outboundTag": TAG,
    }
    assert original["routing"]["rules"] == []


def test_build_enable_candidate_adds_tag_to_legacy_inbound():
    original = sample_config()
    del original["inbounds"][0]["tag"]

    candidate, _, changed = build_client_route_candidate(
        original, CHAIN_ID, "xray", enabled=True
    )

    assert changed is True
    assert candidate["inbounds"][0]["tag"] == "zvertbot-vless-in-50837"
    assert candidate["routing"]["rules"][0]["inboundTag"] == [
        "zvertbot-vless-in-50837",
        "vless-reality-50838",
    ]


def test_build_enable_adopts_existing_exact_rule():
    config = sample_config()
    rule = {
        "type": "field",
        "inboundTag": ["vless-reality-50837", "vless-reality-50838"],
        "user": ["xray"],
        "outboundTag": TAG,
    }
    config["routing"]["rules"].append(rule)

    candidate, _, changed = build_client_route_candidate(
        config, CHAIN_ID, "xray", enabled=True
    )

    assert changed is False
    assert candidate == config
    assert candidate["routing"]["rules"].count(rule) == 1


def test_build_enable_preserves_other_client_route_rules():
    config = sample_config()
    unrelated = {
        "type": "field",
        "inboundTag": ["vless-reality-50837"],
        "user": ["FIN"],
        "outboundTag": TAG,
    }
    config["routing"]["rules"].append(unrelated)

    candidate, _, changed = build_client_route_candidate(
        config, CHAIN_ID, "xray", enabled=True
    )

    assert changed is True
    assert unrelated in candidate["routing"]["rules"]


def test_build_enable_overrides_broad_inbound_route_for_selected_client():
    config = sample_config()
    generic = {
        "type": "field",
        "inboundTag": ["vless-reality-50837"],
        "outboundTag": "direct",
    }
    config["routing"]["rules"].append(generic)

    candidate, _, changed = build_client_route_candidate(
        config, CHAIN_ID, "xray", enabled=True
    )

    assert changed is True
    assert candidate["routing"]["rules"][0]["user"] == ["xray"]
    assert candidate["routing"]["rules"][0]["outboundTag"] == TAG
    assert candidate["routing"]["rules"][1] == generic
    assert inspect_client_route(candidate, CHAIN_ID, "xray")["effective"] is True
    assert config["routing"]["rules"] == [generic]


def test_build_enable_overrides_existing_user_rule_without_inbound_scope():
    config = sample_config()
    existing = {"type": "field", "user": ["xray"], "outboundTag": "direct"}
    config["routing"]["rules"].append(existing)

    candidate, _, changed = build_client_route_candidate(
        config, CHAIN_ID, "xray", enabled=True
    )

    assert changed is True
    assert candidate["routing"]["rules"][0]["user"] == ["xray"]
    assert candidate["routing"]["rules"][0]["outboundTag"] == TAG
    assert candidate["routing"]["rules"][1] == existing
    assert inspect_client_route(candidate, CHAIN_ID, "xray")["effective"] is True


def test_build_enable_keeps_global_policy_ahead_of_client_route():
    config = sample_config()
    policy = {
        "type": "field",
        "domain": ["geosite:category-ads-all"],
        "outboundTag": "block",
    }
    generic = {
        "type": "field",
        "inboundTag": ["vless-reality-50837"],
        "outboundTag": "direct",
    }
    config["routing"]["rules"] = [policy, generic]

    candidate, _, changed = build_client_route_candidate(
        config, CHAIN_ID, "xray", enabled=True
    )

    assert changed is True
    assert candidate["routing"]["rules"] == [
        policy,
        {
            "type": "field",
            "inboundTag": ["vless-reality-50837", "vless-reality-50838"],
            "user": ["xray"],
            "outboundTag": TAG,
        },
        generic,
    ]
    assert inspect_client_route(candidate, CHAIN_ID, "xray")["effective"] is True


def test_build_enable_moves_global_policy_before_legacy_custom_rules():
    config = sample_config()
    policy = {
        "type": "field",
        "domain": ["geosite:category-ads-all"],
        "outboundTag": "block",
    }
    generic = {
        "type": "field",
        "inboundTag": ["vless-reality-50837"],
        "outboundTag": "direct",
    }
    config["routing"]["rules"] = [generic, policy]

    candidate, _, changed = build_client_route_candidate(
        config, CHAIN_ID, "xray", enabled=True
    )

    rules = candidate["routing"]["rules"]
    assert changed is True
    assert rules[0] == policy
    assert rules[1]["user"] == ["xray"]
    assert rules[1]["outboundTag"] == TAG
    assert rules[2] == generic
    assert inspect_client_route(candidate, CHAIN_ID, "xray")["effective"] is True


def test_inspect_ignores_another_users_rule_to_same_cascade_outbound():
    config = sample_config()
    fin_rule = {
        "type": "field",
        "inboundTag": ["vless-reality-50837"],
        "user": ["FIN"],
        "outboundTag": TAG,
    }
    config["routing"]["rules"].append(fin_rule)

    state = inspect_client_route(config, CHAIN_ID, "xray")

    assert state["route_present"] is False
    assert state["effective"] is False
    assert state["conflict"] is False


def test_build_disable_removes_only_exact_rule():
    config = sample_config()
    exact = {
        "type": "field",
        "inboundTag": ["vless-reality-50837", "vless-reality-50838"],
        "user": ["xray"],
        "outboundTag": TAG,
    }
    other = {
        "type": "field",
        "inboundTag": ["vless-reality-50837"],
        "user": ["other"],
        "outboundTag": "direct",
    }
    config["routing"]["rules"] = [exact, other]

    candidate, _, changed = build_client_route_candidate(
        config, CHAIN_ID, "xray", enabled=False
    )

    assert changed is True
    assert candidate["routing"]["rules"] == [other]
    assert config["routing"]["rules"] == [exact, other]


def test_build_disable_is_noop_when_exact_rule_absent():
    config = sample_config()

    candidate, _, changed = build_client_route_candidate(
        config, CHAIN_ID, "xray", enabled=False
    )

    assert changed is False
    assert candidate == config


def test_build_route_rejects_missing_outbound():
    config = sample_config()
    config["outbounds"] = [{"tag": "direct", "protocol": "freedom"}]

    with pytest.raises(ValueError, match="Outbound"):
        build_client_route_candidate(config, CHAIN_ID, "xray", enabled=True)


def test_build_route_rejects_unknown_client():
    with pytest.raises(ValueError, match="не найден"):
        build_client_route_candidate(sample_config(), CHAIN_ID, "missing", enabled=True)


def test_build_enable_repairs_existing_cascade_rule_shadowed_by_broad_rule():
    config = sample_config()
    broad = {
        "type": "field",
        "inboundTag": ["vless-reality-50837"],
        "outboundTag": "direct",
    }
    exact = {
        "type": "field",
        "inboundTag": ["vless-reality-50837", "vless-reality-50838"],
        "user": ["xray"],
        "outboundTag": TAG,
    }
    config["routing"]["rules"] = [broad, exact]

    candidate, _, changed = build_client_route_candidate(
        config, CHAIN_ID, "xray", enabled=True
    )

    assert changed is True
    assert candidate["routing"]["rules"] == [exact, broad]
    assert inspect_client_route(candidate, CHAIN_ID, "xray")["effective"] is True


def test_inspect_route_detects_earlier_broad_rule():
    config = sample_config()
    cascade_rule = {
        "type": "field",
        "inboundTag": ["vless-reality-50837", "vless-reality-50838"],
        "user": ["xray"],
        "outboundTag": TAG,
    }
    config["routing"]["rules"] = [
        {
            "type": "field",
            "inboundTag": ["vless-reality-50837"],
            "outboundTag": "direct",
        },
        cascade_rule,
    ]

    state = inspect_client_route(config, CHAIN_ID, "xray")

    assert state["route_present"] is True
    assert state["effective"] is False
    assert state["conflict"] is True


def test_inspect_route_detects_local_fallback_shadowing_cascade():
    config = sample_config()
    inbound_tags = ["vless-reality-50837", "vless-reality-50838"]
    cascade_rule = {
        "type": "field",
        "inboundTag": inbound_tags,
        "user": ["xray"],
        "outboundTag": TAG,
    }
    local_fallback = {
        "type": "field",
        "inboundTag": inbound_tags,
        "outboundTag": "direct",
    }
    config["routing"]["rules"] = [local_fallback, cascade_rule]

    state = inspect_client_route(config, CHAIN_ID, "xray")

    assert state["route_present"] is True
    assert state["effective"] is False
    assert state["conflict"] is True


def test_build_enable_places_client_route_before_local_fallback():
    config = sample_config()
    inbound_tags = [
        "vless-reality-50837",
        "vless-reality-50838",
    ]
    config["routing"]["rules"].append(
        {
            "type": "field",
            "inboundTag": inbound_tags,
            "outboundTag": "direct",
        }
    )

    candidate, _, changed = build_client_route_candidate(
        config, CHAIN_ID, "xray", enabled=True
    )

    assert changed is True
    assert candidate["routing"]["rules"][0]["user"] == ["xray"]
    assert candidate["routing"]["rules"][1]["outboundTag"] == "direct"


@pytest.mark.parametrize("chain_id", [None, 123, [], "bad id"])
def test_cascade_tag_rejects_invalid_chain_id(chain_id):
    with pytest.raises(ValueError, match="ID каскада"):
        routing._cascade_tag(chain_id)


def test_replace_managed_user_route_with_legacy_partial_inbound_scope():
    config = sample_config()
    legacy_rule = {
        "type": "field",
        "inboundTag": ["vless-reality-50837"],
        "user": ["xray"],
        "outboundTag": "direct",
    }
    config["routing"]["rules"].append(legacy_rule)
    client = next(
        item for item in discover_cascade_clients(config) if item["name"] == "xray"
    )

    assert can_replace_client_outbound_route(config, client) is True
    candidate, _, changed = build_client_route_candidate(
        config, CHAIN_ID, "xray", enabled=True
    )

    assert changed is True
    assert legacy_rule not in candidate["routing"]["rules"]
    assert candidate["routing"]["rules"][0] == {
        "type": "field",
        "inboundTag": [
            "vless-reality-50837",
            "vless-reality-50838",
        ],
        "user": ["xray"],
        "outboundTag": TAG,
    }


def test_replace_managed_user_route_without_inbound_scope():
    config = sample_config()
    legacy_rule = {
        "type": "field",
        "user": ["xray"],
        "outboundTag": "direct",
    }
    config["routing"]["rules"].append(legacy_rule)
    client = next(
        item for item in discover_cascade_clients(config) if item["name"] == "xray"
    )

    assert can_replace_client_outbound_route(config, client) is True
    candidate, _, changed = build_client_route_candidate(
        config, CHAIN_ID, "xray", enabled=True
    )

    assert changed is True
    assert legacy_rule not in candidate["routing"]["rules"]
    assert candidate["routing"]["rules"][0]["outboundTag"] == TAG
