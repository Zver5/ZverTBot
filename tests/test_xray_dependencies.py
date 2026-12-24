import pytest

from services.xray.dependencies import (
    inspect_outbound_dependencies,
    outbound_has_dependencies,
)


def _config():
    return {
        "outbounds": [
            {"tag": "proxy-main", "protocol": "freedom"},
            {"tag": "proxy-hop", "protocol": "socks"},
        ],
        "routing": {"rules": [], "balancers": []},
    }


def test_inspect_outbound_dependencies_finds_direct_routing_rule():
    config = _config()
    rule = {"type": "field", "outboundTag": "proxy-main"}
    config["routing"]["rules"].append(rule)

    report = inspect_outbound_dependencies(config, "proxy-main")

    assert report["direct_rules"] == [{"index": 0, "rule": rule}]
    assert outbound_has_dependencies(report)


def test_inspect_outbound_dependencies_matches_balancer_selector_prefix():
    config = _config()
    config["routing"]["balancers"] = [
        {"tag": "pool-main", "selector": ["proxy-"]}
    ]
    rule = {"type": "field", "balancerTag": "pool-main"}
    config["routing"]["rules"].append(rule)

    report = inspect_outbound_dependencies(config, "proxy-main")

    assert report["balancers"] == [
        {"index": 0, "tag": "pool-main", "selectors": ["proxy-"]}
    ]
    assert report["balancer_rules"] == [{"index": 0, "rule": rule}]


def test_inspect_outbound_dependencies_finds_proxy_settings_reference():
    config = _config()
    config["outbounds"][1]["proxySettings"] = {"tag": "proxy-main"}

    report = inspect_outbound_dependencies(config, "proxy-main")

    assert report["proxy_settings"] == [
        {"index": 1, "proxy_tag": "proxy-main"}
    ]


@pytest.mark.parametrize("section", ["observatory", "burstObservatory"])
def test_inspect_outbound_dependencies_finds_observatory_selector(section):
    config = _config()
    config[section] = {"subjectSelector": ["proxy-"]}

    report = inspect_outbound_dependencies(config, "proxy-main")

    assert report["observatories"] == [
        {"section": section, "selectors": ["proxy-"]}
    ]


def test_inspect_outbound_dependencies_rejects_malformed_balancer_selector():
    config = _config()
    config["routing"]["balancers"] = [
        {"tag": "pool-main", "selector": "proxy-"}
    ]

    with pytest.raises(ValueError, match="selector"):
        inspect_outbound_dependencies(config, "proxy-main")


def test_inspect_outbound_dependencies_rejects_duplicate_balancer_tags():
    config = _config()
    config["routing"]["balancers"] = [
        {"tag": "pool", "selector": ["proxy-main"]},
        {"tag": "pool", "selector": ["other"]},
    ]

    with pytest.raises(ValueError, match="Дублирующийся тег"):
        inspect_outbound_dependencies(config, "proxy-main")


def test_inspect_outbound_dependencies_returns_empty_report_when_unused():
    report = inspect_outbound_dependencies(_config(), "proxy-main")

    assert not outbound_has_dependencies(report)



def test_build_outbound_removal_candidate_cleans_direct_rules_and_preserves_others():
    from services.xray.dependencies import build_outbound_removal_candidate

    config = _config()
    target_rule = {"type": "field", "outboundTag": "proxy-main"}
    unrelated_rule = {"type": "field", "outboundTag": "proxy-hop"}
    config["routing"]["rules"] = [target_rule, unrelated_rule]

    candidate, report = build_outbound_removal_candidate(config, "proxy-main")

    assert [item["tag"] for item in candidate["outbounds"]] == ["proxy-hop"]
    assert candidate["routing"]["rules"] == [unrelated_rule]
    assert report["direct_rules"] == [{"index": 0, "rule": target_rule}]
    assert config["routing"]["rules"] == [target_rule, unrelated_rule]


def test_build_outbound_removal_candidate_prunes_exact_balancer_and_its_route():
    from services.xray.dependencies import build_outbound_removal_candidate

    config = _config()
    config["routing"]["balancers"] = [
        {"tag": "pool-main", "selector": ["proxy-main"]}
    ]
    balancer_rule = {"type": "field", "balancerTag": "pool-main"}
    unrelated_rule = {"type": "field", "outboundTag": "proxy-hop"}
    config["routing"]["rules"] = [balancer_rule, unrelated_rule]

    candidate, _ = build_outbound_removal_candidate(config, "proxy-main")

    assert candidate["routing"]["balancers"] == []
    assert candidate["routing"]["rules"] == [unrelated_rule]


def test_build_outbound_removal_candidate_preserves_prefix_for_sibling_outbounds():
    from services.xray.dependencies import build_outbound_removal_candidate

    config = _config()
    config["outbounds"].append(
        {"tag": "proxy-backup", "protocol": "freedom"}
    )
    config["routing"]["balancers"] = [
        {"tag": "pool-main", "selector": ["proxy-"]}
    ]
    config["routing"]["rules"] = [
        {"type": "field", "balancerTag": "pool-main"}
    ]

    candidate, _ = build_outbound_removal_candidate(config, "proxy-main")

    assert candidate["routing"]["balancers"] == [
        {"tag": "pool-main", "selector": ["proxy-"]}
    ]
    assert candidate["routing"]["rules"] == config["routing"]["rules"]


@pytest.mark.parametrize("section", ["observatory", "burstObservatory"])
def test_build_outbound_removal_candidate_cleans_unused_observatory_selector(section):
    from services.xray.dependencies import build_outbound_removal_candidate

    config = _config()
    config[section] = {"subjectSelector": ["proxy-main"]}

    candidate, _ = build_outbound_removal_candidate(config, "proxy-main")

    assert candidate[section]["subjectSelector"] == []


def test_build_outbound_removal_candidate_preserves_prefix_observatory_for_siblings():
    from services.xray.dependencies import build_outbound_removal_candidate

    config = _config()
    config["outbounds"].append(
        {"tag": "proxy-backup", "protocol": "freedom"}
    )
    config["observatory"] = {"subjectSelector": ["proxy-"]}

    candidate, _ = build_outbound_removal_candidate(config, "proxy-main")

    assert candidate["observatory"]["subjectSelector"] == ["proxy-"]


def test_build_outbound_removal_candidate_blocks_proxy_settings_dependents():
    from services.xray.dependencies import build_outbound_removal_candidate

    config = _config()
    config["outbounds"][1]["proxySettings"] = {"tag": "proxy-main"}

    with pytest.raises(ValueError, match="proxySettings"):
        build_outbound_removal_candidate(config, "proxy-main")


def test_build_outbound_removal_candidate_requires_unique_existing_tag():
    from services.xray.dependencies import build_outbound_removal_candidate

    config = _config()
    config["outbounds"].append(
        {"tag": "proxy-main", "protocol": "freedom"}
    )

    with pytest.raises(ValueError, match="не найден или"):
        build_outbound_removal_candidate(config, "proxy-main")
