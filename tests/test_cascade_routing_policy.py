import pytest

from services.xray import routing_manager as routing_policy


def sample_config():
    return {
        "inbounds": [
            {
                "tag": "vless-in",
                "port": 50837,
                "protocol": "vless",
                "settings": {
                    "clients": [{"id": "uuid-1", "email": "alice"}],
                },
            },
            {"tag": "api", "protocol": "dokodemo-door"},
        ],
        "outbounds": [
            {"tag": "direct", "protocol": "freedom"},
            {"tag": "block", "protocol": "blackhole"},
            {
                "tag": "zvertbot-cascade-" + "a" * 32,
                "protocol": "vless",
            },
        ],
        "routing": {
            "rules": [
                {
                    "type": "field",
                    "inboundTag": ["api"],
                    "outboundTag": "api",
                },
                {
                    "type": "field",
                    "inboundTag": ["vless-in"],
                    "user": ["alice"],
                    "outboundTag": "zvertbot-cascade-" + "a" * 32,
                },
                {
                    "type": "field",
                    "domain": ["example.org"],
                    "outboundTag": "direct",
                },
            ]
        },
    }


def test_default_policy_has_safe_private_ip_setting():
    assert routing_policy.RULE_DEFAULTS["private_ip_block"] is False
    assert routing_policy.RULE_DEFAULTS["ru_ip_direct"] is True
    assert routing_policy.RULE_DEFAULTS["ru_domain_direct"] is True


def test_policy_rules_are_in_priority_order_and_use_real_outbound_tags():
    settings = {key: True for key in routing_policy.RULE_DEFAULTS}
    rules = routing_policy.build_policy_rules(settings)
    assert [key for key, _ in rules] == [
        "ads_block",
        "bittorrent_block",
        "private_ip_block",
        "ru_ip_direct",
        "ru_domain_direct",
    ]
    assert all(rule["outboundTag"] == "block" for _, rule in rules[:3])
    assert all(rule["outboundTag"] == "direct" for _, rule in rules[3:])
    assert all("enabled" not in rule for _, rule in rules)


def test_policy_candidate_orders_api_policy_de_and_preserves_other_rules():
    config = sample_config()
    settings = {key: True for key in routing_policy.RULE_DEFAULTS}
    candidate = routing_policy.build_routing_policy_candidate(config, settings)
    rules = candidate["routing"]["rules"]

    assert rules[0]["outboundTag"] == "api"
    assert rules[1]["domain"] == ["geosite:category-ads-all"]
    assert rules[2]["protocol"] == ["bittorrent"]
    assert rules[3]["ip"] == ["geoip:private"]
    assert rules[4]["ip"] == ["geoip:ru"]
    assert rules[5]["domain"] == [
        r"regexp:.*\.ru$",
        r"regexp:.*\.su$",
        r"regexp:.*\.xn--p1ai$",
    ]
    assert all("ext:" not in value for value in rules[5]["domain"])
    assert rules[5]["outboundTag"] == "direct"
    assert rules[6]["outboundTag"].startswith("zvertbot-cascade-")
    assert rules[7]["domain"] == ["example.org"]
    assert rules[8] == {
        "type": "field",
        "inboundTag": ["vless-in"],
        "outboundTag": "direct",
    }
    assert config["routing"]["rules"][0]["outboundTag"] == "api"


def test_policy_candidate_omits_disabled_rules_and_keeps_private_off():
    config = sample_config()
    settings = dict(routing_policy.RULE_DEFAULTS)
    settings["ads_block"] = False
    settings["bittorrent_block"] = False
    candidate = routing_policy.build_routing_policy_candidate(config, settings)
    rules = candidate["routing"]["rules"]

    assert not any(rule.get("protocol") == ["bittorrent"] for rule in rules)
    assert not any(rule.get("domain") == ["geosite:category-ads-all"] for rule in rules)
    assert not any(rule.get("ip") == ["geoip:private"] for rule in rules)
    assert rules[1]["ip"] == ["geoip:ru"]


def test_policy_candidate_uses_ip_on_demand_for_geoip_rules():
    config = sample_config()
    settings = dict(routing_policy.RULE_DEFAULTS)

    candidate = routing_policy.build_routing_policy_candidate(config, settings)

    assert candidate["routing"]["domainStrategy"] == "IPOnDemand"
    assert "domainStrategy" not in config["routing"]


def test_policy_candidate_replaces_ip_if_non_match_with_fallback_rule():
    config = sample_config()
    config["routing"]["domainStrategy"] = "IPIfNonMatch"
    settings = dict(routing_policy.RULE_DEFAULTS)

    candidate = routing_policy.build_routing_policy_candidate(config, settings)

    assert candidate["routing"]["domainStrategy"] == "IPOnDemand"
    assert candidate["routing"]["rules"][-1]["outboundTag"] == "direct"


def test_policy_candidate_preserves_domain_strategy_without_ip_policy():
    config = sample_config()
    config["routing"]["domainStrategy"] = "AsIs"
    settings = {key: False for key in routing_policy.RULE_DEFAULTS}

    candidate = routing_policy.build_routing_policy_candidate(config, settings)

    assert candidate["routing"]["domainStrategy"] == "AsIs"


def test_policy_candidate_requires_direct_and_block_outbounds():
    config = sample_config()
    config["outbounds"] = [
        item for item in config["outbounds"] if item["tag"] != "block"
    ]
    settings = {key: True for key in routing_policy.RULE_DEFAULTS}
    with pytest.raises(ValueError, match="outbound direct или block"):
        routing_policy.build_routing_policy_candidate(config, settings)


def test_policy_candidate_is_idempotent():
    config = sample_config()
    settings = {key: True for key in routing_policy.RULE_DEFAULTS}
    once = routing_policy.build_routing_policy_candidate(config, settings)
    twice = routing_policy.build_routing_policy_candidate(once, settings)
    assert twice == once


def test_policy_assigns_tag_to_legacy_vless_inbound():
    config = sample_config()
    del config["inbounds"][0]["tag"]
    settings = {key: True for key in routing_policy.RULE_DEFAULTS}

    candidate = routing_policy.build_routing_policy_candidate(config, settings)

    generated_tag = candidate["inbounds"][0]["tag"]
    assert generated_tag == "zvertbot-vless-in-50837"
    assert candidate["routing"]["rules"][-1] == {
        "type": "field",
        "inboundTag": [generated_tag],
        "outboundTag": "direct",
    }
    assert "tag" not in config["inbounds"][0]


def test_policy_assigns_unique_tags_when_vless_inbounds_share_port():
    config = sample_config()
    del config["inbounds"][0]["tag"]
    config["inbounds"].append(
        {
            "protocol": "vless",
            "port": 50837,
            "settings": {"clients": [{"id": "uuid-2", "email": "bob"}]},
        }
    )

    tags = routing_policy.ensure_vless_inbound_tags(config)

    assert tags == ["zvertbot-vless-in-50837", "zvertbot-vless-in-50837-2"]


def test_policy_rejects_duplicate_existing_vless_inbound_tags():
    config = sample_config()
    config["inbounds"].append(
        {
            "tag": "vless-in",
            "protocol": "vless",
            "port": 50838,
            "settings": {"clients": [{"id": "uuid-2", "email": "bob"}]},
        }
    )

    with pytest.raises(ValueError, match="Тег inbound .* более одного раза"):
        routing_policy.ensure_vless_inbound_tags(config)


def test_policy_rejects_tag_collision_between_vless_and_other_inbound():
    config = sample_config()
    config["inbounds"][1]["tag"] = "vless-in"

    with pytest.raises(ValueError, match="Тег inbound .* более одного раза"):
        routing_policy.ensure_vless_inbound_tags(config)


def test_client_route_insert_index_places_de_after_policy_rules():
    rules = [
        {"type": "field", "inboundTag": ["api"], "outboundTag": "api"},
        *[
            rule
            for _, rule in routing_policy.build_policy_rules(
                {key: True for key in routing_policy.RULE_DEFAULTS}
            )
        ],
        {"type": "field", "domain": ["custom"], "outboundTag": "direct"},
    ]
    assert routing_policy.client_route_insert_index(rules) == 6


def test_policy_store_updates_desired_then_applied(tmp_path, monkeypatch):
    path = tmp_path / "policy.json"
    monkeypatch.setattr(routing_policy, "ROUTING_POLICY_PATH", path)

    policy = routing_policy.load_routing_policy()
    assert policy["desired"]["ru_ip_direct"] is True
    assert policy["applied"]["ru_ip_direct"] is False

    routing_policy.set_desired_rule("ru_ip_direct", False)
    policy = routing_policy.load_routing_policy()
    assert policy["desired"]["ru_ip_direct"] is False
    assert policy["applied"]["ru_ip_direct"] is False

    routing_policy.mark_policy_applied(policy["desired"])
    policy = routing_policy.load_routing_policy()
    assert policy["applied"] == policy["desired"]


def test_policy_store_rejects_unknown_key(tmp_path, monkeypatch):
    monkeypatch.setattr(routing_policy, "ROUTING_POLICY_PATH", tmp_path / "policy.json")
    with pytest.raises(ValueError, match="Неизвестное правило"):
        routing_policy.set_desired_rule("unknown", True)


def test_policy_enables_sniffing_for_domain_and_bittorrent_rules():
    config = sample_config()
    settings = dict(routing_policy.RULE_DEFAULTS)
    candidate = routing_policy.build_routing_policy_candidate(config, settings)

    sniffing = candidate["inbounds"][0]["sniffing"]
    assert sniffing["enabled"] is True
    assert sniffing["metadataOnly"] is False
    assert sniffing["routeOnly"] is True
    assert sniffing["destOverride"] == ["http", "tls", "quic"]
    assert "sniffing" not in config["inbounds"][0]


def test_policy_does_not_add_sniffing_when_domain_and_bittorrent_rules_disabled():
    config = sample_config()
    settings = dict(routing_policy.RULE_DEFAULTS)
    settings["ads_block"] = False
    settings["ru_domain_direct"] = False
    settings["bittorrent_block"] = False

    candidate = routing_policy.build_routing_policy_candidate(config, settings)

    assert "sniffing" not in candidate["inbounds"][0]


def test_policy_preserves_explicit_route_only_setting():
    config = sample_config()
    config["inbounds"][0]["sniffing"] = {
        "enabled": False,
        "destOverride": ["http"],
        "routeOnly": False,
        "custom": True,
    }
    settings = dict(routing_policy.RULE_DEFAULTS)

    candidate = routing_policy.build_routing_policy_candidate(config, settings)

    sniffing = candidate["inbounds"][0]["sniffing"]
    assert sniffing["enabled"] is True
    assert sniffing["routeOnly"] is False
    assert sniffing["custom"] is True
    assert sniffing["destOverride"] == ["http", "tls", "quic"]


def test_policy_candidate_preserves_unrelated_server_routes():
    config = sample_config()
    custom_rule = {
        "type": "field",
        "inboundTag": ["trojan-in"],
        "domain": ["geosite:geolocation-!cn"],
        "outboundTag": "proxy-main",
    }
    config["outbounds"].append({"tag": "proxy-main", "protocol": "freedom"})
    config["routing"]["rules"].insert(1, custom_rule)

    settings = {key: False for key in routing_policy.RULE_DEFAULTS}
    candidate = routing_policy.build_routing_policy_candidate(config, settings)

    rules = candidate["routing"]["rules"]
    cascade_route = next(
        rule
        for rule in rules
        if rule.get("outboundTag", "").startswith("zvertbot-cascade-")
    )
    assert custom_rule in rules
    assert rules.index(custom_rule) < rules.index(cascade_route)


def test_policy_enables_sniffing_when_only_ads_block_is_enabled():
    config = sample_config()
    settings = {key: False for key in routing_policy.RULE_DEFAULTS}
    settings["ads_block"] = True

    candidate = routing_policy.build_routing_policy_candidate(config, settings)

    sniffing = candidate["inbounds"][0]["sniffing"]
    assert sniffing["enabled"] is True
    assert sniffing["routeOnly"] is True
    assert sniffing["destOverride"] == ["http", "tls", "quic"]
