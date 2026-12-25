from copy import deepcopy

import pytest

from services.xray import client_routing
from services.xray.client_routing import (
    build_client_outbound_route_candidate,
    can_replace_client_outbound_route,
    discover_vless_clients,
    inspect_client_outbound_route,
)

OUTBOUND = "proxy-main"


def sample_config():
    return {
        "inbounds": [
            {
                "tag": "vless-in",
                "protocol": "vless",
                "port": 443,
                "settings": {
                    "clients": [
                        {"id": "uuid-alice", "email": "alice"},
                        {"id": "uuid-bob", "email": "bob"},
                    ]
                },
            },
            {"tag": "api", "protocol": "dokodemo-door"},
        ],
        "outbounds": [
            {"tag": "direct", "protocol": "freedom"},
            {"tag": OUTBOUND, "protocol": "socks"},
        ],
        "routing": {
            "rules": [
                {"type": "field", "inboundTag": ["api"], "outboundTag": "api"},
            ]
        },
    }


def test_discover_vless_clients_is_protocol_level_and_read_only():
    config = sample_config()
    original = deepcopy(config)

    clients = discover_vless_clients(config)

    assert [item["name"] for item in clients] == ["alice", "bob"]
    assert clients[0]["inbound_tags"] == ["vless-in"]
    assert clients[0]["ports"] == [443]
    assert config == original


def test_discover_vless_clients_rejects_same_name_with_different_ids():
    config = sample_config()
    config["inbounds"][0]["settings"]["clients"][1]["email"] = "alice"

    with pytest.raises(ValueError, match="несколькими UUID"):
        discover_vless_clients(config)


def test_generic_route_can_target_non_cascade_outbound():
    config = sample_config()

    candidate, tag, changed = build_client_outbound_route_candidate(
        config, OUTBOUND, "alice", enabled=True
    )

    assert changed is True
    assert tag == OUTBOUND
    assert candidate["routing"]["rules"][1] == {
        "type": "field",
        "inboundTag": ["vless-in"],
        "user": ["alice"],
        "outboundTag": OUTBOUND,
    }
    assert config["routing"]["rules"] == [
        {"type": "field", "inboundTag": ["api"], "outboundTag": "api"}
    ]


def test_generic_route_keeps_global_policy_before_client_route():
    config = sample_config()
    policy = {
        "type": "field",
        "domain": ["geosite:category-ads-all"],
        "outboundTag": "block",
    }
    custom = {
        "type": "field",
        "inboundTag": ["vless-in"],
        "outboundTag": "direct",
    }
    config["outbounds"].append({"tag": "block", "protocol": "blackhole"})
    config["routing"]["rules"].extend([custom, policy])

    candidate, _, changed = build_client_outbound_route_candidate(
        config, OUTBOUND, "alice", enabled=True
    )

    assert changed is True
    rules = candidate["routing"]["rules"]
    assert rules[0]["outboundTag"] == "api"
    assert rules[1] == policy
    assert rules[2]["user"] == ["alice"]
    assert rules[3] == custom


def test_generic_route_inspection_detects_shadowing_rule():
    config = sample_config()
    broad = {
        "type": "field",
        "inboundTag": ["vless-in"],
        "outboundTag": "direct",
    }
    exact = {
        "type": "field",
        "inboundTag": ["vless-in"],
        "user": ["alice"],
        "outboundTag": OUTBOUND,
    }
    config["routing"]["rules"].extend([broad, exact])

    state = inspect_client_outbound_route(config, OUTBOUND, "alice")

    assert state["route_present"] is True
    assert state["effective"] is False
    assert state["conflict"] is True


def test_generic_route_removal_only_removes_exact_client_rule():
    config = sample_config()
    exact = {
        "type": "field",
        "inboundTag": ["vless-in"],
        "user": ["alice"],
        "outboundTag": OUTBOUND,
    }
    other = {
        "type": "field",
        "inboundTag": ["vless-in"],
        "user": ["bob"],
        "outboundTag": OUTBOUND,
    }
    config["routing"]["rules"].extend([exact, other])

    candidate, _, changed = build_client_outbound_route_candidate(
        config, OUTBOUND, "alice", enabled=False
    )

    assert changed is True
    assert candidate["routing"]["rules"] == [
        {"type": "field", "inboundTag": ["api"], "outboundTag": "api"},
        other,
    ]


def test_generic_route_rejects_duplicate_outbound_tags():
    config = sample_config()
    config["outbounds"].append({"tag": OUTBOUND, "protocol": "freedom"})

    with pytest.raises(ValueError, match="неоднозначный"):
        build_client_outbound_route_candidate(
            config, OUTBOUND, "alice", enabled=True
        )


def test_generic_route_is_idempotent():
    config = sample_config()
    once, _, changed = build_client_outbound_route_candidate(
        config, OUTBOUND, "alice", enabled=True
    )
    twice, _, changed_again = build_client_outbound_route_candidate(
        once, OUTBOUND, "alice", enabled=True
    )

    assert changed is True
    assert changed_again is False
    assert twice == once


def test_generic_route_inspection_reports_conflict_without_exact_route():
    config = sample_config()
    config["routing"]["rules"].append(
        {
            "type": "field",
            "inboundTag": ["vless-in"],
            "outboundTag": "direct",
        }
    )

    state = inspect_client_outbound_route(config, OUTBOUND, "alice")

    assert state["route_present"] is False
    assert state["effective"] is False
    assert state["conflict"] is True


def test_discover_vless_clients_skips_non_string_client_ids():
    config = {
        "inbounds": [
            {
                "tag": "vless-in",
                "protocol": "vless",
                "settings": {
                    "clients": [
                        {"email": "broken", "id": []},
                        {
                            "email": "alice",
                            "id": "11111111-1111-4111-8111-111111111111",
                        },
                    ]
                },
            }
        ],
        "outbounds": [{"tag": "direct", "protocol": "freedom"}],
    }

    clients = client_routing.discover_vless_clients(config)

    assert [client["name"] for client in clients] == ["alice"]


def test_inspect_client_route_rejects_malformed_client_inbound_tags():
    config = {
        "inbounds": [],
        "outbounds": [{"tag": "proxy", "protocol": "freedom"}],
        "routing": {"rules": []},
    }

    with pytest.raises(ValueError, match="данные VLESS-клиента"):
        client_routing.inspect_client_outbound_route(
            config,
            "proxy",
            "alice",
            {"name": "alice", "inbound_tags": [["bad"]]},
        )


@pytest.mark.parametrize(
    "malformed_rule",
    [
        "not-an-object",
        {"type": "field", "inboundTag": ["vless-in", None], "outboundTag": "direct"},
        {"type": "field", "user": [["alice"]], "outboundTag": "direct"},
    ],
)
def test_inspect_client_route_fails_closed_on_malformed_rules(malformed_rule):
    config = sample_config()
    config["routing"]["rules"].append(malformed_rule)

    with pytest.raises(ValueError, match="routing.rules|inboundTag|user"):
        inspect_client_outbound_route(config, OUTBOUND, "alice")


def test_generic_route_switch_replaces_previous_individual_route():
    config = sample_config()
    first, _, _ = build_client_outbound_route_candidate(
        config, OUTBOUND, "alice", enabled=True
    )

    switched, _, changed = build_client_outbound_route_candidate(
        first, "direct", "alice", enabled=True
    )

    client_rules = [
        rule for rule in switched["routing"]["rules"]
        if rule.get("user") == ["alice"]
    ]
    assert changed is True
    assert len(client_rules) == 1
    assert client_rules[0]["outboundTag"] == "direct"


def test_generic_route_reset_removes_individual_route():
    config = sample_config()
    assigned, _, _ = build_client_outbound_route_candidate(
        config, OUTBOUND, "alice", enabled=True
    )

    reset, _, changed = build_client_outbound_route_candidate(
        assigned, "direct", "alice", enabled=False
    )

    assert changed is True
    assert not any(
        rule.get("user") == ["alice"]
        for rule in reset["routing"]["rules"]
    )


def test_generic_route_does_not_override_cascade_managed_route():
    config = sample_config()
    cascade_tag = "zvertbot-cascade-chain1"
    config["outbounds"].append({"tag": cascade_tag, "protocol": "vless"})
    config["routing"]["rules"].append({
        "type": "field",
        "inboundTag": ["vless-in"],
        "user": ["alice"],
        "outboundTag": cascade_tag,
    })

    with pytest.raises(ValueError, match="управляется VPN-каскадом"):
        build_client_outbound_route_candidate(
            config, OUTBOUND, "alice", enabled=True
        )


def test_safe_individual_route_can_be_replaced_by_cascade():
    config = sample_config()
    client = discover_vless_clients(config)[0]
    config["routing"]["rules"].append({
        "type": "field",
        "inboundTag": ["vless-in"],
        "user": ["alice"],
        "outboundTag": "direct",
    })

    assert can_replace_client_outbound_route(config, client) is True


def test_broad_rule_is_not_safe_to_replace_as_individual_route():
    config = sample_config()
    client = discover_vless_clients(config)[0]
    config["routing"]["rules"].append({
        "type": "field",
        "inboundTag": ["vless-in"],
        "outboundTag": "direct",
    })

    assert can_replace_client_outbound_route(config, client) is False
