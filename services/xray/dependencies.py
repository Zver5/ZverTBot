"""Dependency inspection and safe removal planning for Xray tags.

Destructive operations fail closed when a relevant configuration section is
malformed or a dependency cannot be removed without changing another resource.
"""


def _selector_matches(selector, outbound_tag):
    """Xray balancer selectors are tag prefixes, not only exact tag matches."""
    return selector == outbound_tag or outbound_tag.startswith(selector)


def inspect_outbound_dependencies(config, outbound_tag):
    """Return every supported reference to an outbound tag.

    References covered:
    - routing.rules[].outboundTag
    - routing.rules[].balancerTag -> routing.balancers[].tag
    - routing.balancers[].selector (prefix matching)
    - outbounds[].proxySettings.tag
    - observatory.subjectSelector
    - burstObservatory.subjectSelector

    Malformed sections are reported as errors so callers can fail closed.
    """
    if not isinstance(config, dict):
        raise ValueError("Конфигурация Xray должна быть объектом")
    if not isinstance(outbound_tag, str) or not outbound_tag.strip():
        raise ValueError("Тег outbound должен быть непустой строкой")
    if outbound_tag != outbound_tag.strip():
        raise ValueError("Тег outbound не должен содержать пробелы по краям")

    report = {
        "outbound_tag": outbound_tag,
        "direct_rules": [],
        "balancers": [],
        "balancer_rules": [],
        "balancer_fallbacks": [],
        "proxy_settings": [],
        "observatories": [],
        "reverse_portals": [],
        "api_outbound": [],
    }

    api = config.get("api")
    if "api" in config:
        if not isinstance(api, dict):
            raise ValueError("Секция api должна быть объектом")
        api_tag = api.get("tag")
        if api_tag is not None and (
            not isinstance(api_tag, str) or not api_tag.strip()
        ):
            raise ValueError("api.tag должен быть непустой строкой")
        if api_tag == outbound_tag:
            report["api_outbound"].append({"tag": api_tag})

    reverse = config.get("reverse")
    if "reverse" in config:
        if not isinstance(reverse, dict):
            raise ValueError("Секция reverse должна быть объектом")
        portals = reverse.get("portals", [])
        if not isinstance(portals, list):
            raise ValueError("reverse.portals должен быть списком")
        portal_tags = set()
        for index, portal in enumerate(portals):
            if not isinstance(portal, dict):
                raise ValueError(f"Некорректный reverse.portals[{index}]")
            tag = portal.get("tag")
            if (
                not isinstance(tag, str)
                or not tag.strip()
                or tag != tag.strip()
            ):
                raise ValueError(
                    f"Некорректный тег reverse.portals[{index}]"
                )
            if tag in portal_tags:
                raise ValueError(f"Дублирующийся reverse portal tag {tag!r}")
            portal_tags.add(tag)
            if tag == outbound_tag:
                report["reverse_portals"].append(
                    {"index": index, "tag": tag}
                )

    routing = config.get("routing", {})
    if not isinstance(routing, dict):
        raise ValueError("Секция routing должна быть объектом")

    rules = routing.get("rules", [])
    if not isinstance(rules, list):
        raise ValueError("routing.rules должен быть списком")
    for index, rule in enumerate(rules):
        if not isinstance(rule, dict):
            raise ValueError(f"Некорректное routing.rules[{index}]")
        if "outboundTag" in rule:
            target = rule["outboundTag"]
            if not isinstance(target, str) or not target.strip():
                raise ValueError(
                    f"Некорректный outboundTag в routing.rules[{index}]"
                )
        if "balancerTag" in rule:
            target = rule["balancerTag"]
            if not isinstance(target, str) or not target.strip():
                raise ValueError(
                    f"Некорректный balancerTag в routing.rules[{index}]"
                )
        if "outboundTag" in rule and "balancerTag" in rule:
            raise ValueError(
                f"routing.rules[{index}] одновременно задаёт outboundTag и balancerTag"
            )
        if rule.get("outboundTag") == outbound_tag:
            report["direct_rules"].append({"index": index, "rule": rule})

    balancers = routing.get("balancers", [])
    if not isinstance(balancers, list):
        raise ValueError("routing.balancers должен быть списком")
    balancer_tags = set()
    for index, balancer in enumerate(balancers):
        if not isinstance(balancer, dict):
            raise ValueError(f"Некорректный routing.balancers[{index}]")
        fallback_tag = balancer.get("fallbackTag")
        if fallback_tag is not None:
            if not isinstance(fallback_tag, str) or not fallback_tag.strip():
                raise ValueError(
                    f"Некорректный fallbackTag у балансировщика #{index + 1}"
                )
            if fallback_tag == outbound_tag:
                report["balancer_fallbacks"].append(
                    {"index": index, "tag": balancer.get("tag")}
                )
        balancer_tag = balancer.get("tag")
        if not isinstance(balancer_tag, str) or not balancer_tag.strip():
            raise ValueError(
                f"Некорректный тег routing.balancers[{index}]"
            )
        if balancer_tag in balancer_tags:
            raise ValueError(f"Дублирующийся тег балансировщика {balancer_tag!r}")
        balancer_tags.add(balancer_tag)

        selector = balancer.get("selector", [])
        if not isinstance(selector, list):
            raise ValueError(
                f"Некорректный selector у балансировщика {balancer_tag!r}"
            )
        matches = []
        for item in selector:
            if not isinstance(item, str) or not item.strip():
                raise ValueError(
                    f"Некорректный selector у балансировщика {balancer_tag!r}"
                )
            if _selector_matches(item, outbound_tag):
                matches.append(item)
        if matches:
            report["balancers"].append(
                {
                    "index": index,
                    "tag": balancer_tag,
                    "selectors": matches,
                }
            )

    matching_balancer_tags = {item["tag"] for item in report["balancers"]}
    for index, rule in enumerate(rules):
        if rule.get("balancerTag") in matching_balancer_tags:
            report["balancer_rules"].append({"index": index, "rule": rule})

    outbounds = config.get("outbounds", [])
    if not isinstance(outbounds, list):
        raise ValueError("Секция outbounds должна быть списком")
    outbound_tags = set()
    for index, outbound in enumerate(outbounds):
        if not isinstance(outbound, dict):
            raise ValueError(f"Некорректный outbounds[{index}]")
        tag = outbound.get("tag")
        if not isinstance(tag, str) or not tag.strip() or tag != tag.strip():
            raise ValueError(f"Некорректный тег outbounds[{index}]")
        if tag in outbound_tags:
            raise ValueError(f"Дублирующийся тег outbound {tag!r}")
        outbound_tags.add(tag)
        if "proxySettings" not in outbound:
            continue
        proxy_settings = outbound["proxySettings"]
        if not isinstance(proxy_settings, dict):
            raise ValueError(f"Некорректный proxySettings у outbounds[{index}]")
        proxy_tag = proxy_settings.get("tag")
        if not isinstance(proxy_tag, str) or not proxy_tag.strip():
            raise ValueError(
                f"Некорректный proxySettings.tag у outbounds[{index}]"
            )
        if proxy_tag == outbound_tag:
            report["proxy_settings"].append(
                {"index": index, "proxy_tag": proxy_tag}
            )

    for section in ("observatory", "burstObservatory"):
        if section not in config:
            continue
        observatory = config[section]
        if not isinstance(observatory, dict):
            raise ValueError(f"Секция {section} должна быть объектом")
        selectors = observatory.get("subjectSelector", [])
        if not isinstance(selectors, list):
            raise ValueError(f"{section}.subjectSelector должен быть списком")
        matches = []
        for item in selectors:
            if not isinstance(item, str) or not item.strip():
                raise ValueError(f"Некорректный {section}.subjectSelector")
            if _selector_matches(item, outbound_tag):
                matches.append(item)
        if matches:
            report["observatories"].append(
                {"section": section, "selectors": matches}
            )

    return report


def outbound_has_dependencies(report):
    """Whether a dependency report contains any outbound references."""
    return any(
        report.get(key)
        for key in (
            "direct_rules",
            "balancers",
            "balancer_rules",
            "balancer_fallbacks",
            "proxy_settings",
            "observatories",
            "reverse_portals",
            "api_outbound",
        )
    )



def build_outbound_removal_candidate(config, outbound_tag):
    """Remove an outbound and clean references that can be removed safely.

    Direct routing rules targeting the outbound are removed. Exact selector
    entries are pruned; prefix selectors remain only when they still select
    another configured outbound. Empty balancers and their routing rules are
    removed together. Chained outbounds using proxySettings are deliberately
    blocked because silently changing their egress would be unsafe.
    """
    from copy import deepcopy

    report = inspect_outbound_dependencies(config, outbound_tag)
    if report["balancer_fallbacks"]:
        raise ValueError(
            "Нельзя удалить outbound: он используется как fallbackTag балансировщика"
        )
    if report["proxy_settings"]:
        raise ValueError(
            "Нельзя удалить outbound: от него зависит другое подключение "
            "через proxySettings"
        )
    if report["reverse_portals"]:
        raise ValueError(
            "Нельзя удалить outbound: этот tag используется reverse portal"
        )
    if report["api_outbound"]:
        raise ValueError(
            "Нельзя удалить outbound: этот tag зарезервирован секцией api"
        )

    outbounds = config.get("outbounds", [])
    if not isinstance(outbounds, list):
        raise ValueError("Секция outbounds должна быть списком")
    matches = [
        index
        for index, item in enumerate(outbounds)
        if isinstance(item, dict) and item.get("tag") == outbound_tag
    ]
    if len(matches) != 1:
        raise ValueError(
            "Outbound не найден или тег используется неоднозначно"
        )

    candidate = deepcopy(config)
    remaining_tags = {
        item.get("tag")
        for index, item in enumerate(outbounds)
        if index != matches[0]
        and isinstance(item, dict)
        and isinstance(item.get("tag"), str)
    }
    candidate["outbounds"].pop(matches[0])

    routing = candidate.get("routing")
    removed_balancers = set()
    if isinstance(routing, dict):
        rules = routing.get("rules", [])
        if not isinstance(rules, list):
            raise ValueError("routing.rules должен быть списком")
        if "rules" in routing:
            routing["rules"] = [
                rule
                for rule in rules
                if not (
                    isinstance(rule, dict)
                    and rule.get("outboundTag") == outbound_tag
                )
            ]

        balancers = routing.get("balancers", [])
        if not isinstance(balancers, list):
            raise ValueError("routing.balancers должен быть списком")
        kept_balancers = []
        for balancer in balancers:
            if not isinstance(balancer, dict):
                raise ValueError("Некорректная запись routing.balancers")
            selector = balancer.get("selector", [])
            if not isinstance(selector, list) or not selector:
                raise ValueError("Некорректный или пустой selector балансировщика")
            kept_selector = [
                item
                for item in selector
                if not (
                    isinstance(item, str)
                    and _selector_matches(item, outbound_tag)
                    and not any(
                        tag.startswith(item) for tag in remaining_tags
                    )
                )
            ]
            if kept_selector:
                updated = deepcopy(balancer)
                updated["selector"] = kept_selector
                kept_balancers.append(updated)
            elif any(
                isinstance(item, str) and _selector_matches(item, outbound_tag)
                for item in selector
            ):
                removed_balancers.add(balancer.get("tag"))
            else:
                kept_balancers.append(deepcopy(balancer))
        if "balancers" in routing:
            routing["balancers"] = kept_balancers
        if removed_balancers and "rules" in routing:
            routing["rules"] = [
                rule
                for rule in routing["rules"]
                if not (
                    isinstance(rule, dict)
                    and rule.get("balancerTag") in removed_balancers
                )
            ]

    for section in ("observatory", "burstObservatory"):
        observatory = candidate.get(section)
        if observatory is None:
            continue
        if not isinstance(observatory, dict):
            raise ValueError(f"Секция {section} должна быть объектом")
        selectors = observatory.get("subjectSelector", [])
        if not isinstance(selectors, list):
            raise ValueError(f"{section}.subjectSelector должен быть списком")
        if "subjectSelector" in observatory:
            observatory["subjectSelector"] = [
                item
                for item in selectors
                if not (
                    isinstance(item, str)
                    and _selector_matches(item, outbound_tag)
                    and not any(
                        tag.startswith(item) for tag in remaining_tags
                    )
                )
            ]

    return candidate, report




def inspect_inbound_dependencies(config, inbound_tag):
    """Find routing and API references to an inbound tag; fail closed on bad data."""
    if not isinstance(config, dict):
        raise ValueError("Конфигурация Xray должна быть объектом")
    if not isinstance(inbound_tag, str) or not inbound_tag.strip():
        raise ValueError("Тег inbound должен быть непустой строкой")
    if inbound_tag != inbound_tag.strip():
        raise ValueError("Тег inbound не должен содержать пробелы по краям")

    inbounds = config.get("inbounds", [])
    if not isinstance(inbounds, list):
        raise ValueError("Секция inbounds должна быть списком")
    found_tags = set()
    for index, inbound in enumerate(inbounds):
        if not isinstance(inbound, dict):
            raise ValueError(f"Некорректный inbounds[{index}]")
        tag = inbound.get("tag")
        if tag is None:
            continue
        if not isinstance(tag, str) or not tag.strip():
            raise ValueError(f"Некорректный тег inbounds[{index}]")
        if tag != tag.strip():
            raise ValueError(
                f"Тег inbounds[{index}] не должен содержать пробелы по краям"
            )
        if tag in found_tags:
            raise ValueError(f"Дублирующийся тег inbound {tag!r}")
        found_tags.add(tag)

    routing = config.get("routing", {})
    if not isinstance(routing, dict):
        raise ValueError("Секция routing должна быть объектом")
    rules = routing.get("rules", [])
    if not isinstance(rules, list):
        raise ValueError("routing.rules должен быть списком")

    report = {
        "inbound_tag": inbound_tag,
        "routing_rules": [],
        "reverse_bridges": [],
    }

    reverse = config.get("reverse")
    if "reverse" in config:
        if not isinstance(reverse, dict):
            raise ValueError("Секция reverse должна быть объектом")
        bridges = reverse.get("bridges", [])
        if not isinstance(bridges, list):
            raise ValueError("reverse.bridges должен быть списком")
        bridge_tags = set()
        for index, bridge in enumerate(bridges):
            if not isinstance(bridge, dict):
                raise ValueError(f"Некорректный reverse.bridges[{index}]")
            tag = bridge.get("tag")
            if (
                not isinstance(tag, str)
                or not tag.strip()
                or tag != tag.strip()
            ):
                raise ValueError(
                    f"Некорректный тег reverse.bridges[{index}]"
                )
            if tag in bridge_tags:
                raise ValueError(f"Дублирующийся reverse bridge tag {tag!r}")
            bridge_tags.add(tag)
            if tag == inbound_tag:
                report["reverse_bridges"].append(
                    {"index": index, "tag": tag}
                )

    for index, rule in enumerate(rules):
        if not isinstance(rule, dict):
            raise ValueError(f"Некорректное routing.rules[{index}]")
        if "inboundTag" not in rule:
            continue
        tags = rule["inboundTag"]
        if isinstance(tags, str) and tags.strip() and tags == tags.strip():
            normalized = [tags]
        elif isinstance(tags, list) and tags and all(
            isinstance(item, str)
            and item.strip()
            and item == item.strip()
            for item in tags
        ):
            normalized = tags
        else:
            raise ValueError(f"Некорректный inboundTag в routing.rules[{index}]")
        if len(normalized) != len(set(normalized)):
            raise ValueError(
                f"Повторяющиеся значения inboundTag в routing.rules[{index}]"
            )
        if inbound_tag in normalized:
            report["routing_rules"].append(
                {"index": index, "rule": rule, "inbound_tags": normalized}
            )

    return report


def build_inbound_removal_candidate(config, inbound_tag):
    """Remove an inbound and only its own inboundTag route matches."""
    from copy import deepcopy

    report = inspect_inbound_dependencies(config, inbound_tag)
    if report["reverse_bridges"]:
        raise ValueError(
            "Нельзя удалить inbound: этот tag используется reverse bridge"
        )

    inbounds = config.get("inbounds", [])
    matches = [
        index
        for index, inbound in enumerate(inbounds)
        if inbound.get("tag") == inbound_tag
    ]
    if len(matches) != 1:
        raise ValueError("Inbound не найден или тег используется неоднозначно")

    candidate = deepcopy(config)
    candidate["inbounds"].pop(matches[0])
    routing = candidate.get("routing")
    if isinstance(routing, dict):
        rules = routing.get("rules", [])
        kept_rules = []
        for rule in rules:
            tags = rule.get("inboundTag")
            if isinstance(tags, str):
                if tags == inbound_tag:
                    continue
            elif isinstance(tags, list) and inbound_tag in tags:
                remaining = [tag for tag in tags if tag != inbound_tag]
                if not remaining:
                    continue
                updated = deepcopy(rule)
                updated["inboundTag"] = remaining
                kept_rules.append(updated)
            else:
                kept_rules.append(rule)
        if "rules" in routing:
            routing["rules"] = kept_rules

    return candidate, report
