import pytest

from services.xray.dependencies import (
    build_inbound_removal_candidate,
    build_outbound_removal_candidate,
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


@pytest.mark.parametrize(
    "invalid_tag",
    [None, "", " proxy-hop ", 7],
)
def test_inspect_outbound_dependencies_rejects_noncanonical_resource_tags(
    invalid_tag,
):
    config = _config()
    config["outbounds"][1]["tag"] = invalid_tag

    with pytest.raises(ValueError, match="тег outbounds"):
        inspect_outbound_dependencies(config, "proxy-main")


def test_inspect_outbound_dependencies_rejects_duplicate_resource_tags():
    config = _config()
    config["outbounds"].append(
        {"tag": "proxy-hop", "protocol": "freedom"}
    )

    with pytest.raises(ValueError, match="Дублирующийся тег outbound"):
        inspect_outbound_dependencies(config, "proxy-main")


def test_build_outbound_removal_candidate_fails_closed_on_unrelated_duplicate_tag():
    config = _config()
    config["outbounds"].append(
        {"tag": "proxy-hop", "protocol": "freedom"}
    )

    with pytest.raises(ValueError, match="Дублирующийся тег outbound"):
        build_outbound_removal_candidate(config, "proxy-main")

    assert [item["tag"] for item in config["outbounds"]] == [
        "proxy-main",
        "proxy-hop",
        "proxy-hop",
    ]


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


def test_inspect_outbound_dependencies_finds_balancer_fallback_tag():
    config = _config()
    config["routing"]["balancers"] = [
        {
            "tag": "pool-main",
            "selector": ["proxy-backup"],
            "fallbackTag": "proxy-main",
        }
    ]

    report = inspect_outbound_dependencies(config, "proxy-main")

    assert report["balancer_fallbacks"] == [
        {"index": 0, "tag": "pool-main"}
    ]
    assert outbound_has_dependencies(report)


def test_inspect_outbound_dependencies_rejects_malformed_fallback_tag():
    config = _config()
    config["routing"]["balancers"] = [
        {"tag": "pool-main", "selector": ["proxy-"], "fallbackTag": []}
    ]

    with pytest.raises(ValueError, match="fallbackTag"):
        inspect_outbound_dependencies(config, "proxy-main")


def test_build_outbound_removal_candidate_blocks_fallback_tag_dependency():
    config = _config()
    config["routing"]["balancers"] = [
        {
            "tag": "pool-main",
            "selector": ["proxy-backup"],
            "fallbackTag": "proxy-main",
        }
    ]

    with pytest.raises(ValueError, match="fallbackTag"):
        build_outbound_removal_candidate(config, "proxy-main")


def test_inspect_outbound_dependencies_finds_proxy_settings_reference():
    config = _config()
    config["outbounds"][1]["proxySettings"] = {"tag": "proxy-main"}

    report = inspect_outbound_dependencies(config, "proxy-main")

    assert report["proxy_settings"] == [
        {"index": 1, "proxy_tag": "proxy-main"}
    ]


@pytest.mark.parametrize(
    "proxy_settings", [{}, {"tag": ""}, {"tag": None}, {"tag": []}]
)
def test_inspect_outbound_dependencies_rejects_malformed_proxy_settings_tag(
    proxy_settings,
):
    config = _config()
    config["outbounds"][1]["proxySettings"] = proxy_settings

    with pytest.raises(ValueError, match="proxySettings.tag"):
        inspect_outbound_dependencies(config, "proxy-main")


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

    with pytest.raises(ValueError, match="Дублирующийся тег outbound"):
        build_outbound_removal_candidate(config, "proxy-main")



def test_build_outbound_removal_keeps_selector_matching_prefixed_sibling():
    from services.xray.dependencies import build_outbound_removal_candidate

    config = _config()
    config["outbounds"].append(
        {"tag": "proxy-main-backup", "protocol": "freedom"}
    )
    config["routing"]["balancers"] = [
        {"tag": "pool-main", "selector": ["proxy-main"]}
    ]
    config["observatory"] = {"subjectSelector": ["proxy-main"]}

    candidate, _ = build_outbound_removal_candidate(config, "proxy-main")

    assert candidate["routing"]["balancers"] == config["routing"]["balancers"]
    assert candidate["observatory"]["subjectSelector"] == ["proxy-main"]


def _inbound_config():
    return {
        "inbounds": [
            {"tag": "vless-main", "protocol": "vless"},
            {"tag": "vless-backup", "protocol": "vless"},
        ],
        "outbounds": [{"tag": "direct", "protocol": "freedom"}],
        "routing": {
            "rules": [
                {
                    "type": "field",
                    "inboundTag": ["vless-main", "vless-backup"],
                    "outboundTag": "direct",
                },
                {
                    "type": "field",
                    "inboundTag": ["vless-main"],
                    "outboundTag": "direct",
                },
                {"type": "field", "outboundTag": "direct"},
            ]
        },
    }


@pytest.mark.parametrize("existing_tag", [" vless-main ", "vless-backup "])
def test_inspect_inbound_dependencies_rejects_whitespace_padded_existing_tags(
    existing_tag,
):
    from services.xray.dependencies import inspect_inbound_dependencies

    config = _inbound_config()
    config["inbounds"][1]["tag"] = existing_tag

    with pytest.raises(ValueError, match="пробелы по краям"):
        inspect_inbound_dependencies(config, "vless-main")


def test_build_inbound_removal_candidate_fails_closed_on_padded_existing_tag():
    from services.xray.dependencies import build_inbound_removal_candidate

    config = _inbound_config()
    config["inbounds"][1]["tag"] = " vless-backup "

    with pytest.raises(ValueError, match="пробелы по краям"):
        build_inbound_removal_candidate(config, "vless-main")

    assert len(config["inbounds"]) == 2


def test_inspect_inbound_dependencies_finds_routing_references():
    from services.xray.dependencies import inspect_inbound_dependencies

    config = _inbound_config()

    report = inspect_inbound_dependencies(config, "vless-main")

    assert [item["index"] for item in report["routing_rules"]] == [0, 1]


def test_build_inbound_removal_candidate_preserves_shared_route_for_other_inbound():
    from services.xray.dependencies import build_inbound_removal_candidate

    config = _inbound_config()

    candidate, _ = build_inbound_removal_candidate(config, "vless-main")

    assert [item["tag"] for item in candidate["inbounds"]] == ["vless-backup"]
    assert candidate["routing"]["rules"] == [
        {
            "type": "field",
            "inboundTag": ["vless-backup"],
            "outboundTag": "direct",
        },
        {"type": "field", "outboundTag": "direct"},
    ]
    assert config["routing"]["rules"][0]["inboundTag"] == [
        "vless-main",
        "vless-backup",
    ]


def test_build_inbound_removal_candidate_removes_rule_when_no_inbound_remains():
    from services.xray.dependencies import build_inbound_removal_candidate

    config = _inbound_config()
    config["routing"]["rules"] = [
        {
            "type": "field",
            "inboundTag": "vless-main",
            "outboundTag": "direct",
        }
    ]

    candidate, _ = build_inbound_removal_candidate(config, "vless-main")

    assert candidate["routing"]["rules"] == []


def test_build_inbound_removal_does_not_confuse_api_outbound_with_inbound():
    from services.xray.dependencies import build_inbound_removal_candidate

    config = _inbound_config()
    config["api"] = {
        "tag": "vless-main",
        "services": ["HandlerService"],
    }

    candidate, report = build_inbound_removal_candidate(config, "vless-main")

    assert [item["tag"] for item in candidate["inbounds"]] == ["vless-backup"]
    assert candidate["api"] == config["api"]
    assert report["routing_rules"][0]["index"] == 0


def test_inspect_inbound_dependencies_rejects_malformed_inbound_tag():
    from services.xray.dependencies import inspect_inbound_dependencies

    config = _inbound_config()
    config["routing"]["rules"][0]["inboundTag"] = [None]

    with pytest.raises(ValueError, match="inboundTag"):
        inspect_inbound_dependencies(config, "vless-main")


def test_inspect_inbound_dependencies_rejects_explicit_null_inbound_tag():
    from services.xray.dependencies import inspect_inbound_dependencies

    config = _inbound_config()
    config["routing"]["rules"][0]["inboundTag"] = None

    with pytest.raises(ValueError, match="inboundTag"):
        inspect_inbound_dependencies(config, "vless-main")


def test_build_inbound_removal_candidate_requires_unique_existing_tag():
    from services.xray.dependencies import build_inbound_removal_candidate

    config = _inbound_config()
    config["inbounds"].append({"tag": "vless-main", "protocol": "vless"})

    with pytest.raises(ValueError, match="Дублирующийся тег inbound"):
        build_inbound_removal_candidate(config, "vless-main")

def test_build_outbound_removal_preserves_absent_optional_keys():
    from services.xray.dependencies import build_outbound_removal_candidate

    config = _config()
    config["routing"] = {"domainStrategy": "IPIfNonMatch"}
    config["observatory"] = {"probeInterval": "1m"}

    candidate, _ = build_outbound_removal_candidate(config, "proxy-main")

    assert candidate["routing"] == {"domainStrategy": "IPIfNonMatch"}
    assert candidate["observatory"] == {"probeInterval": "1m"}

def test_build_outbound_removal_preserves_absent_rules_with_removed_balancer():
    from services.xray.dependencies import build_outbound_removal_candidate

    config = _config()
    config["routing"].pop("rules")
    config["routing"]["balancers"] = [
        {"tag": "pool-main", "selector": ["proxy-main"]}
    ]

    candidate, _ = build_outbound_removal_candidate(config, "proxy-main")

    assert candidate["routing"] == {"balancers": []}



def test_inspect_outbound_dependencies_finds_reverse_portal_tag_collision():
    config = _config()
    config["reverse"] = {
        "portals": [{"tag": "proxy-main", "domain": "reverse.example"}]
    }

    report = inspect_outbound_dependencies(config, "proxy-main")

    assert report["reverse_portals"] == [
        {"index": 0, "tag": "proxy-main"}
    ]
    assert outbound_has_dependencies(report)


def test_build_outbound_removal_candidate_blocks_reverse_portal_tag_collision():
    from services.xray.dependencies import build_outbound_removal_candidate

    config = _config()
    config["reverse"] = {
        "portals": [{"tag": "proxy-main", "domain": "reverse.example"}]
    }
    config["routing"]["rules"] = [
        {"type": "field", "outboundTag": "proxy-main"}
    ]

    with pytest.raises(ValueError, match="reverse portal"):
        build_outbound_removal_candidate(config, "proxy-main")

    assert config["routing"]["rules"] == [
        {"type": "field", "outboundTag": "proxy-main"}
    ]


def test_inspect_inbound_dependencies_finds_reverse_bridge_tag_collision():
    from services.xray.dependencies import inspect_inbound_dependencies

    config = _inbound_config()
    config["reverse"] = {
        "bridges": [{"tag": "vless-main", "domain": "reverse.example"}]
    }

    report = inspect_inbound_dependencies(config, "vless-main")

    assert report["reverse_bridges"] == [
        {"index": 0, "tag": "vless-main"}
    ]


def test_build_inbound_removal_candidate_blocks_reverse_bridge_tag_collision():
    from services.xray.dependencies import build_inbound_removal_candidate

    config = _inbound_config()
    config["reverse"] = {
        "bridges": [{"tag": "vless-main", "domain": "reverse.example"}]
    }

    with pytest.raises(ValueError, match="reverse bridge"):
        build_inbound_removal_candidate(config, "vless-main")

    assert config["inbounds"][0]["tag"] == "vless-main"


@pytest.mark.parametrize(
    "proxy_settings",
    [None, [], "", {"tag": ""}, {"tag": None}, {"tag": []}],
)
def test_inspect_outbound_dependencies_rejects_malformed_proxy_settings(
    proxy_settings,
):
    config = _config()
    config["outbounds"][1]["proxySettings"] = proxy_settings

    with pytest.raises(ValueError, match="proxySettings"):
        inspect_outbound_dependencies(config, "proxy-main")


@pytest.mark.parametrize(
    ("section", "payload"),
    [
        ("portals", [{"tag": "same"}, {"tag": "same"}]),
        ("bridges", [{"tag": "same"}, {"tag": "same"}]),
    ],
)
def test_reverse_tag_inspection_rejects_duplicate_tags(section, payload):
    from services.xray.dependencies import (
        inspect_inbound_dependencies,
        inspect_outbound_dependencies,
    )

    config = _config()
    config.update(
        {
            "inbounds": _inbound_config()["inbounds"],
            "reverse": {section: payload},
        }
    )

    inspector = (
        inspect_inbound_dependencies
        if section == "bridges"
        else inspect_outbound_dependencies
    )
    tag = "vless-main" if section == "bridges" else "proxy-main"

    with pytest.raises(ValueError, match="Дублирующийся reverse"):
        inspector(config, tag)


def test_inspect_outbound_dependencies_finds_generated_api_outbound():
    config = _config()
    config["api"] = {
        "tag": "proxy-main",
        "services": ["StatsService"],
    }

    report = inspect_outbound_dependencies(config, "proxy-main")

    assert report["api_outbound"] == [{"tag": "proxy-main"}]
    assert outbound_has_dependencies(report)


def test_build_outbound_removal_candidate_blocks_generated_api_outbound():
    from services.xray.dependencies import build_outbound_removal_candidate

    config = _config()
    config["api"] = {
        "tag": "proxy-main",
        "services": ["StatsService"],
    }

    with pytest.raises(ValueError, match="зарезервирован секцией api"):
        build_outbound_removal_candidate(config, "proxy-main")

    assert [item["tag"] for item in config["outbounds"]] == [
        "proxy-main",
        "proxy-hop",
    ]

@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("outboundTag", [], "outboundTag"),
        ("outboundTag", "", "outboundTag"),
        ("outboundTag", None, "outboundTag"),
        ("balancerTag", [], "balancerTag"),
        ("balancerTag", "", "balancerTag"),
        ("balancerTag", None, "balancerTag"),
    ],
)
def test_inspect_outbound_dependencies_rejects_malformed_routing_targets(
    field, value, message
):
    config = _config()
    config["routing"]["rules"] = [{"type": "field", field: value}]

    with pytest.raises(ValueError, match=message):
        inspect_outbound_dependencies(config, "proxy-main")


def test_inspect_outbound_dependencies_rejects_ambiguous_routing_target():
    config = _config()
    config["routing"]["rules"] = [
        {
            "type": "field",
            "outboundTag": "proxy-main",
            "balancerTag": "pool-main",
        }
    ]

    with pytest.raises(ValueError, match="одновременно задаёт"):
        inspect_outbound_dependencies(config, "proxy-main")


@pytest.mark.parametrize(
    "rule",
    [
        {"type": "field", "outboundTag": []},
        {"type": "field", "outboundTag": ""},
        {"type": "field", "balancerTag": None},
        {
            "type": "field",
            "outboundTag": "proxy-main",
            "balancerTag": "pool-main",
        },
    ],
)
def test_build_outbound_removal_candidate_fails_closed_on_bad_routing_target(rule):
    config = _config()
    config["routing"]["rules"] = [rule]

    with pytest.raises(ValueError):
        build_outbound_removal_candidate(config, "proxy-main")

    assert [item["tag"] for item in config["outbounds"]] == [
        "proxy-main",
        "proxy-hop",
    ]
    assert config["routing"]["rules"] == [rule]



@pytest.mark.parametrize(
    "section",
    ["api", "reverse", "observatory", "burstObservatory"],
)
def test_inspect_outbound_dependencies_rejects_explicit_null_optional_section(
    section,
):
    config = _config()
    config[section] = None

    with pytest.raises(ValueError, match="Секция"):
        inspect_outbound_dependencies(config, "proxy-main")


def test_inspect_inbound_dependencies_rejects_explicit_null_reverse_section():
    from services.xray.dependencies import inspect_inbound_dependencies

    config = _inbound_config()
    config["reverse"] = None

    with pytest.raises(ValueError, match="reverse"):
        inspect_inbound_dependencies(config, "vless-main")


@pytest.mark.parametrize("inbound_tags", [[], ["vless-main", "vless-main"]])
def test_inspect_inbound_dependencies_rejects_empty_or_duplicate_tag_lists(
    inbound_tags,
):
    from services.xray.dependencies import inspect_inbound_dependencies

    config = _inbound_config()
    config["routing"]["rules"][0]["inboundTag"] = inbound_tags

    with pytest.raises(ValueError, match="inboundTag|Повторяющиеся"):
        inspect_inbound_dependencies(config, "vless-main")


def test_build_inbound_removal_candidate_fails_closed_on_empty_inbound_tag_list():
    from services.xray.dependencies import build_inbound_removal_candidate

    config = _inbound_config()
    config["routing"]["rules"][0]["inboundTag"] = []

    with pytest.raises(ValueError, match="inboundTag"):
        build_inbound_removal_candidate(config, "vless-main")

    assert [item["tag"] for item in config["inbounds"]] == [
        "vless-main",
        "vless-backup",
    ]

@pytest.mark.parametrize(
    "inbound_tags",
    [" vless-main ", ["vless-main", " vless-backup "]],
)
def test_inspect_inbound_dependencies_rejects_whitespace_padded_tags(
    inbound_tags,
):
    from services.xray.dependencies import inspect_inbound_dependencies

    config = _inbound_config()
    config["routing"]["rules"][0]["inboundTag"] = inbound_tags

    with pytest.raises(ValueError, match="inboundTag"):
        inspect_inbound_dependencies(config, "vless-main")


def test_build_inbound_removal_candidate_fails_closed_on_whitespace_padded_tag():
    from services.xray.dependencies import build_inbound_removal_candidate

    config = _inbound_config()
    config["routing"]["rules"][0]["inboundTag"] = ["vless-main", " vless-backup "]

    with pytest.raises(ValueError, match="inboundTag"):
        build_inbound_removal_candidate(config, "vless-main")

    assert [item["tag"] for item in config["inbounds"]] == [
        "vless-main",
        "vless-backup",
    ]

@pytest.mark.parametrize(
    ("inspector", "tag", "config_factory"),
    [
        ("inbound", " vless-main ", _inbound_config),
        ("outbound", " proxy-main ", _config),
    ],
)
def test_dependency_inspection_rejects_whitespace_padded_resource_tags(
    inspector, tag, config_factory
):
    from services.xray.dependencies import (
        inspect_inbound_dependencies,
        inspect_outbound_dependencies,
    )

    config = config_factory()
    check = (
        inspect_inbound_dependencies
        if inspector == "inbound"
        else inspect_outbound_dependencies
    )

    with pytest.raises(ValueError, match="пробелы по краям"):
        check(config, tag)


@pytest.mark.parametrize(
    ("builder", "tag", "config_factory"),
    [
        ("inbound", " vless-main ", _inbound_config),
        ("outbound", " proxy-main ", _config),
    ],
)
def test_removal_candidate_rejects_whitespace_padded_resource_tags(
    builder, tag, config_factory
):
    config = config_factory()
    remove = (
        build_inbound_removal_candidate
        if builder == "inbound"
        else build_outbound_removal_candidate
    )

    with pytest.raises(ValueError, match="пробелы по краям"):
        remove(config, tag)

    if builder == "inbound":
        assert config["inbounds"][0]["tag"] == "vless-main"
    else:
        assert [item["tag"] for item in config["outbounds"]] == [
            "proxy-main",
            "proxy-hop",
        ]


@pytest.mark.parametrize(
    ("section", "tag", "target"),
    [
        ("portals", " proxy-main ", "proxy-main"),
        ("bridges", " vless-main ", "vless-main"),
    ],
)
def test_removal_fails_closed_on_whitespace_padded_reverse_tags(
    section, tag, target
):
    config = _config()
    config["inbounds"] = _inbound_config()["inbounds"]
    config["reverse"] = {
        section: [{"tag": tag, "domain": "reverse.example"}]
    }
    original = {
        "portals": build_outbound_removal_candidate,
        "bridges": build_inbound_removal_candidate,
    }[section]

    with pytest.raises(ValueError, match="Некорректный тег reverse"):
        original(config, target)

    assert config["reverse"][section][0]["tag"] == tag
