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
        {"index": 1, "outbound_tag": "proxy-hop"}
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
