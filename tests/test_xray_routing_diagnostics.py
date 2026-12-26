from copy import deepcopy

import pytest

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


def test_reverse_virtual_tags_are_valid_routing_targets():
    config = sample_config()
    config["reverse"] = {
        "bridges": [{"tag": "reverse-bridge", "domain": "reverse.example"}],
        "portals": [{"tag": "reverse-portal", "domain": "reverse.example"}],
    }
    config["routing"]["rules"].append(
        {
            "type": "field",
            "inboundTag": ["reverse-bridge"],
            "outboundTag": "reverse-portal",
        }
    )

    codes = {issue["code"] for issue in diagnose_xray_routing(config)}

    assert "missing_inbound" not in codes
    assert "missing_outbound" not in codes


def test_api_tag_is_recognized_as_generated_outbound():
    config = sample_config()
    config["api"] = {"tag": "api", "services": ["StatsService"]}
    config["routing"]["rules"].append(
        {"type": "field", "outboundTag": "api"}
    )

    issues = diagnose_xray_routing(config)

    assert not any(
        issue["code"] == "missing_outbound" and issue.get("tag") == "api"
        for issue in issues
    )


def test_reports_api_tag_collision_with_explicit_outbound():
    config = sample_config()
    config["api"] = {"tag": "proxy", "services": ["StatsService"]}

    issues = diagnose_xray_routing(config)

    assert any(
        issue["code"] == "duplicate_tag" and issue["path"] == "api.tag"
        for issue in issues
    )


def test_reports_missing_proxy_settings_outbound():
    config = sample_config()
    config["outbounds"][1]["proxySettings"] = {"tag": "missing-hop"}

    issues = diagnose_xray_routing(config)

    assert any(
        issue["code"] == "missing_proxy_outbound"
        and issue["path"] == "outbounds[1].proxySettings.tag"
        for issue in issues
    )


def test_reports_malformed_proxy_settings():
    config = sample_config()
    config["outbounds"][1]["proxySettings"] = []

    issues = diagnose_xray_routing(config)

    assert any(issue["code"] == "invalid_proxy_settings" for issue in issues)


@pytest.mark.parametrize("section", ["observatory", "burstObservatory"])
def test_reports_unmatched_observatory_selector(section):
    config = sample_config()
    config[section] = {"subjectSelector": ["missing-prefix"]}

    issues = diagnose_xray_routing(config)

    assert any(
        issue["code"] == "unmatched_observatory_selector"
        and issue["path"] == f"{section}.subjectSelector[0]"
        for issue in issues
    )


def test_observatory_prefix_selector_matches_outbound_tags():
    config = sample_config()
    config["observatory"] = {"subjectSelector": ["pro"]}

    issues = diagnose_xray_routing(config)

    assert not any(
        issue["code"] == "unmatched_observatory_selector"
        for issue in issues
    )



def test_reports_self_referencing_proxy_settings_cycle():
    config = sample_config()
    config["outbounds"][1]["proxySettings"] = {"tag": "proxy"}

    issues = diagnose_xray_routing(config)

    assert any(
        issue["code"] == "proxy_settings_cycle"
        and issue["cycle"] == ["proxy", "proxy"]
        for issue in issues
    )


def test_reports_multi_hop_proxy_settings_cycle_but_allows_acyclic_chains():
    config = sample_config()
    config["outbounds"].append(
        {"tag": "hop", "protocol": "socks", "proxySettings": {"tag": "proxy"}}
    )
    config["outbounds"][1]["proxySettings"] = {"tag": "hop"}

    issues = diagnose_xray_routing(config)

    cycles = [issue for issue in issues if issue["code"] == "proxy_settings_cycle"]
    assert len(cycles) == 1
    assert cycles[0]["cycle"] == ["proxy", "hop", "proxy"]


def test_reports_duplicate_balancer_tags():
    config = sample_config()
    config["routing"]["balancers"] = [
        {"tag": "pool", "selector": ["proxy"]},
        {"tag": "pool", "selector": ["direct"]},
    ]

    issues = diagnose_xray_routing(config)

    assert any(
        issue["code"] == "duplicate_balancer_tag"
        and issue["path"] == "routing.balancers[1].tag"
        and issue["related_path"] == "routing.balancers[0].tag"
        for issue in issues
    )


@pytest.mark.parametrize(
    ("section", "expected_code"),
    [
        ("reverse", "invalid_reverse"),
        ("api", "invalid_api"),
        ("observatory", "invalid_observatory"),
        ("burstObservatory", "invalid_observatory"),
    ],
)
def test_reports_explicit_null_optional_sections(section, expected_code):
    config = sample_config()
    config[section] = None

    issues = diagnose_xray_routing(config)

    assert any(
        issue["code"] == expected_code and issue["path"] == section
        for issue in issues
    )


@pytest.mark.parametrize(
    ("target_field", "expected_code"),
    [
        ("outboundTag", "invalid_outbound_target"),
        ("balancerTag", "invalid_balancer_target"),
    ],
)
def test_reports_explicit_null_routing_targets(target_field, expected_code):
    config = sample_config()
    config["routing"]["rules"] = [{ "type": "field", target_field: None }]

    issues = diagnose_xray_routing(config)

    assert any(
        issue["code"] == expected_code
        and issue["path"] == f"routing.rules[0].{target_field}"
        for issue in issues
    )
    assert not any(issue["code"] == "missing_target" for issue in issues)


def test_reports_both_routing_target_keys_even_when_one_is_null():
    config = sample_config()
    config["routing"]["rules"] = [
        {"type": "field", "outboundTag": None, "balancerTag": "pool"}
    ]
    config["routing"]["balancers"] = [
        {"tag": "pool", "selector": ["proxy"]}
    ]

    codes = {
        issue["code"] for issue in diagnose_xray_routing(config)
    }

    assert "invalid_outbound_target" in codes
    assert "ambiguous_target" in codes


def test_reports_empty_inbound_tag_list():
    config = sample_config()
    config["routing"]["rules"][0]["inboundTag"] = []

    issues = diagnose_xray_routing(config)

    assert any(
        issue["code"] == "empty_tag_reference"
        and issue["path"] == "routing.rules[0].inboundTag"
        for issue in issues
    )


def test_reports_whitespace_only_inbound_tag():
    config = sample_config()
    config["routing"]["rules"][0]["inboundTag"] = ["   "]

    issues = diagnose_xray_routing(config)

    assert any(
        issue["code"] == "invalid_tag_reference"
        and issue["path"] == "routing.rules[0].inboundTag"
        for issue in issues
    )



def test_reports_whitespace_only_balancer_selector():
    config = sample_config()
    config["routing"]["balancers"] = [
        {"tag": "pool", "selector": ["   "]}
    ]

    issues = diagnose_xray_routing(config)

    assert any(
        issue["code"] == "invalid_selector"
        and issue["path"] == "routing.balancers[0].selector[0]"
        for issue in issues
    )
    assert not any(
        issue["code"] == "unmatched_selector"
        and issue["path"] == "routing.balancers[0].selector[0]"
        for issue in issues
    )



def test_reports_duplicate_balancer_selectors_without_rejecting_valid_target():
    config = sample_config()
    config["routing"]["balancers"] = [
        {"tag": "pool", "selector": ["proxy", "proxy"]}
    ]

    issues = diagnose_xray_routing(config)

    assert any(
        issue["code"] == "duplicate_selector"
        and issue["path"] == "routing.balancers[0].selector[1]"
        and issue["related_path"] == "routing.balancers[0].selector[0]"
        for issue in issues
    )
    assert not any(issue["code"] == "unmatched_selector" for issue in issues)


@pytest.mark.parametrize("section", ["observatory", "burstObservatory"])
def test_reports_duplicate_observatory_selectors(section):
    config = sample_config()
    config[section] = {"subjectSelector": ["pro", "pro"]}

    issues = diagnose_xray_routing(config)

    assert any(
        issue["code"] == "duplicate_observatory_selector"
        and issue["path"] == f"{section}.subjectSelector[1]"
        and issue["related_path"] == f"{section}.subjectSelector[0]"
        for issue in issues
    )


def test_reports_duplicate_inbound_tag_references():
    config = sample_config()
    config["routing"]["rules"][0]["inboundTag"] = [
        "vless-in",
        "vless-in",
    ]

    issues = diagnose_xray_routing(config)

    assert any(
        issue["code"] == "duplicate_tag_reference"
        and issue["path"] == "routing.rules[0].inboundTag"
        and issue["tags"] == ["vless-in"]
        for issue in issues
    )
    assert not any(issue["code"] == "missing_inbound" for issue in issues)


@pytest.mark.parametrize(
    ("section", "resource", "path"),
    [
        ("inbounds", {"tag": " vless-in ", "protocol": "vless"}, "inbounds[0].tag"),
        ("outbounds", {"tag": " proxy ", "protocol": "freedom"}, "outbounds[1].tag"),
    ],
)
def test_reports_noncanonical_resource_tags(section, resource, path):
    config = sample_config()
    config[section][0 if section == "inbounds" else 1] = resource

    issues = diagnose_xray_routing(config)

    assert any(
        issue["code"] == "noncanonical_tag" and issue["path"] == path
        for issue in issues
    )


def test_reports_whitespace_padded_inbound_tag_reference():
    config = sample_config()
    config["routing"]["rules"][0]["inboundTag"] = [" vless-in "]

    issues = diagnose_xray_routing(config)

    assert any(
        issue["code"] == "invalid_tag_reference"
        and issue["path"] == "routing.rules[0].inboundTag"
        for issue in issues
    )
    assert not any(issue["code"] == "missing_inbound" for issue in issues)


@pytest.mark.parametrize(
    ("section", "value", "expected_code", "path"),
    [
        ("api", {"tag": " api "}, "invalid_api_tag", "api.tag"),
        (
            "reverse",
            {"bridges": [{"tag": " bridge "}]},
            "noncanonical_tag",
            "reverse.bridges[0].tag",
        ),
        (
            "observatory",
            {"subjectSelector": [" proxy "]},
            "invalid_observatory_selector",
            "observatory.subjectSelector[0]",
        ),
    ],
)
def test_reports_noncanonical_virtual_tags_and_selectors(
    section, value, expected_code, path
):
    config = sample_config()
    config[section] = value

    issues = diagnose_xray_routing(config)

    assert any(
        issue["code"] == expected_code and issue["path"] == path
        for issue in issues
    )


def test_reports_noncanonical_balancer_tag_fallback_and_selector():
    config = sample_config()
    config["routing"]["balancers"] = [
        {
            "tag": " pool ",
            "selector": [" proxy "],
            "fallbackTag": " direct ",
        }
    ]

    issues = diagnose_xray_routing(config)
    paths = {issue["path"] for issue in issues}

    assert "routing.balancers[0].tag" in paths
    assert "routing.balancers[0].selector[0]" in paths
    assert "routing.balancers[0].fallbackTag" in paths
