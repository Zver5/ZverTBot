from copy import deepcopy

from services.xray.routing_diagnostics import diagnose_xray_routing


def sample_config():
    return {
        "inbounds": [{"tag": "vless-in", "protocol": "vless"}],
        "outbounds": [
            {"tag": "direct", "protocol": "freedom"},
            {"tag": "proxy", "protocol": "socks"},
        ],
        "routing": {
            "domainStrategy": "IPOnDemand",
            "rules": [
                {
                    "type": "field",
                    "inboundTag": ["vless-in"],
                    "outboundTag": "proxy",
                }
            ],
            "balancers": [],
        },
    }


def test_valid_routing_has_no_diagnostics_and_is_read_only():
    config = sample_config()
    original = deepcopy(config)

    assert diagnose_xray_routing(config) == []
    assert config == original


def test_reports_duplicate_resource_tags_and_dangling_references():
    config = sample_config()
    config["outbounds"].append({"tag": "proxy", "protocol": "freedom"})
    config["routing"]["rules"][0]["inboundTag"] = ["missing-in"]
    config["routing"]["rules"][0]["outboundTag"] = "missing-out"

    issues = diagnose_xray_routing(config)
    codes = {issue["code"] for issue in issues}

    assert {"duplicate_tag", "missing_inbound", "missing_outbound"} <= codes


def test_reports_duplicate_rules_and_ambiguous_targets():
    config = sample_config()
    rule = {
        "type": "field",
        "outboundTag": "direct",
        "balancerTag": "pool",
    }
    config["routing"]["rules"] = [rule, deepcopy(rule)]

    issues = diagnose_xray_routing(config)

    assert sum(issue["code"] == "duplicate_rule" for issue in issues) == 1
    assert sum(issue["code"] == "ambiguous_target" for issue in issues) == 2


def test_reports_missing_balancer_and_unmatched_selector():
    config = sample_config()
    config["routing"]["rules"][0] = {
        "type": "field",
        "balancerTag": "missing-pool",
    }
    config["routing"]["balancers"] = [
        {"tag": "pool", "selector": ["not-present"]}
    ]

    codes = {issue["code"] for issue in diagnose_xray_routing(config)}

    assert "missing_balancer" in codes
    assert "unmatched_selector" in codes


def test_reports_missing_balancer_fallback_outbound():
    config = sample_config()
    config["routing"]["balancers"] = [
        {
            "tag": "pool",
            "selector": ["proxy"],
            "fallbackTag": "missing-fallback",
        }
    ]

    issues = diagnose_xray_routing(config)

    assert any(
        issue["code"] == "missing_fallback_outbound"
        and issue["path"] == "routing.balancers[0].fallbackTag"
        for issue in issues
    )


def test_reports_malformed_balancer_fallback_outbound():
    config = sample_config()
    config["routing"]["balancers"] = [
        {"tag": "pool", "selector": ["proxy"], "fallbackTag": []}
    ]

    issues = diagnose_xray_routing(config)

    assert any(issue["code"] == "invalid_fallback_outbound" for issue in issues)


def test_warns_when_ip_rules_use_as_is_domain_strategy():
    config = sample_config()
    config["routing"]["domainStrategy"] = "AsIs"
    config["routing"]["rules"].append(
        {"type": "field", "ip": ["geoip:ru"], "outboundTag": "direct"}
    )

    issues = diagnose_xray_routing(config)

    assert any(issue["code"] == "ip_rules_without_resolution" for issue in issues)


def test_invalid_top_level_sections_fail_closed():
    issues = diagnose_xray_routing({"inbounds": {}, "outbounds": [], "routing": []})

    assert {issue["code"] for issue in issues} >= {
        "invalid_section",
        "invalid_routing",
    }

def test_reports_malformed_domain_strategy_without_crashing():
    config = sample_config()
    config["routing"]["domainStrategy"] = ["IPOnDemand"]

    issues = diagnose_xray_routing(config)

    assert any(issue["code"] == "invalid_domain_strategy" for issue in issues)

