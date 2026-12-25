"""Read-only diagnostics for server-wide Xray routing configuration."""

from collections import Counter
from copy import deepcopy


def _tag_set(resources, section, issues):
    if not isinstance(resources, list):
        issues.append({
            "severity": "error",
            "code": "invalid_section",
            "path": section,
            "message": f"Секция {section} должна быть списком",
        })
        return set()

    tags = []
    for index, resource in enumerate(resources):
        if not isinstance(resource, dict):
            issues.append({
                "severity": "error",
                "code": "invalid_resource",
                "path": f"{section}[{index}]",
                "message": "Ресурс должен быть объектом",
            })
            continue
        tag = resource.get("tag")
        if not isinstance(tag, str) or not tag.strip():
            issues.append({
                "severity": "error",
                "code": "missing_tag",
                "path": f"{section}[{index}].tag",
                "message": "У ресурса отсутствует непустой tag",
            })
            continue
        tags.append(tag)

    for tag, count in Counter(tags).items():
        if count > 1:
            issues.append({
                "severity": "error",
                "code": "duplicate_tag",
                "path": section,
                "tag": tag,
                "message": f"Тег {tag!r} используется {count} раз",
            })
    return set(tags)


def _as_tags(value, path, issues):
    if isinstance(value, str):
        values = [value]
    elif isinstance(value, list):
        values = value
    else:
        issues.append({
            "severity": "error",
            "code": "invalid_tag_reference",
            "path": path,
            "message": "Ожидалась строка или список тегов",
        })
        return []

    if any(not isinstance(item, str) or not item for item in values):
        issues.append({
            "severity": "error",
            "code": "invalid_tag_reference",
            "path": path,
            "message": "Ссылка содержит пустой или некорректный тег",
        })
        return []
    return values


def diagnose_xray_routing(config):
    """Return deterministic diagnostics without mutating the supplied config."""
    if not isinstance(config, dict):
        raise ValueError("Конфигурация Xray должна быть объектом")

    snapshot = deepcopy(config)
    issues = []
    inbound_tags = _tag_set(snapshot.get("inbounds", []), "inbounds", issues)
    outbound_tags = _tag_set(snapshot.get("outbounds", []), "outbounds", issues)

    routing = snapshot.get("routing", {})
    if not isinstance(routing, dict):
        return issues + [{
            "severity": "error",
            "code": "invalid_routing",
            "path": "routing",
            "message": "Секция routing должна быть объектом",
        }]

    rules = routing.get("rules", [])
    if not isinstance(rules, list):
        return issues + [{
            "severity": "error",
            "code": "invalid_rules",
            "path": "routing.rules",
            "message": "routing.rules должен быть списком",
        }]

    seen = {}
    for index, rule in enumerate(rules):
        path = f"routing.rules[{index}]"
        if not isinstance(rule, dict):
            issues.append({
                "severity": "error",
                "code": "invalid_rule",
                "path": path,
                "message": "Правило маршрутизации должно быть объектом",
            })
            continue

        signature = repr(sorted(
            (key, repr(value)) for key, value in rule.items()
        ))
        if signature in seen:
            issues.append({
                "severity": "warning",
                "code": "duplicate_rule",
                "path": path,
                "related_path": f"routing.rules[{seen[signature]}]",
                "message": "Полный дубликат правила: оно не добавляет нового поведения",
            })
        else:
            seen[signature] = index

        if "inboundTag" in rule:
            refs = _as_tags(rule["inboundTag"], f"{path}.inboundTag", issues)
            for tag in refs:
                if tag not in inbound_tags:
                    issues.append({
                        "severity": "error",
                        "code": "missing_inbound",
                        "path": f"{path}.inboundTag",
                        "tag": tag,
                        "message": (
                            "Правило ссылается на отсутствующий inbound "
                            f"{tag!r}"
                        ),
                    })

        outbound_tag = rule.get("outboundTag")
        balancer_tag = rule.get("balancerTag")
        if outbound_tag is not None and balancer_tag is not None:
            issues.append({
                "severity": "error",
                "code": "ambiguous_target",
                "path": path,
                "message": "Правило одновременно задаёт outboundTag и balancerTag",
            })
        elif outbound_tag is not None:
            if (
                not isinstance(outbound_tag, str)
                or outbound_tag not in outbound_tags
            ):
                issues.append({
                    "severity": "error",
                    "code": "missing_outbound",
                    "path": f"{path}.outboundTag",
                    "tag": outbound_tag,
                    "message": (
                        "Правило ссылается на отсутствующий outbound "
                        f"{outbound_tag!r}"
                    ),
                })
        elif balancer_tag is not None:
            balancers = routing.get("balancers", [])
            known = {
                item.get("tag")
                for item in balancers
                if isinstance(item, dict) and isinstance(item.get("tag"), str)
            } if isinstance(balancers, list) else set()
            if not isinstance(balancer_tag, str) or balancer_tag not in known:
                issues.append({
                    "severity": "error",
                    "code": "missing_balancer",
                    "path": f"{path}.balancerTag",
                    "tag": balancer_tag,
                    "message": (
                        "Правило ссылается на отсутствующий balancer "
                        f"{balancer_tag!r}"
                    ),
                })
        else:
            issues.append({
                "severity": "warning",
                "code": "missing_target",
                "path": path,
                "message": "У правила не задан outboundTag или balancerTag",
            })

    balancers = routing.get("balancers", [])
    if not isinstance(balancers, list):
        issues.append({
            "severity": "error",
            "code": "invalid_balancers",
            "path": "routing.balancers",
            "message": "routing.balancers должен быть списком",
        })
    else:
        for index, balancer in enumerate(balancers):
            path = f"routing.balancers[{index}]"
            if not isinstance(balancer, dict):
                issues.append({
                    "severity": "error",
                    "code": "invalid_balancer",
                    "path": path,
                    "message": "Балансировщик должен быть объектом",
                })
                continue
            fallback_tag = balancer.get("fallbackTag")
            if fallback_tag is not None:
                if not isinstance(fallback_tag, str) or not fallback_tag.strip():
                    issues.append({
                        "severity": "error",
                        "code": "invalid_fallback_outbound",
                        "path": f"{path}.fallbackTag",
                        "tag": fallback_tag,
                        "message": "fallbackTag должен быть непустым тегом outbound",
                    })
                elif fallback_tag not in outbound_tags:
                    issues.append({
                        "severity": "error",
                        "code": "missing_fallback_outbound",
                        "path": f"{path}.fallbackTag",
                        "tag": fallback_tag,
                        "message": (
                            "Балансировщик ссылается на отсутствующий "
                            "fallback outbound "
                            f"{fallback_tag!r}"
                        ),
                    })

            selector = balancer.get("selector", [])
            if not isinstance(selector, list) or not selector:
                issues.append({
                    "severity": "error",
                    "code": "invalid_selector",
                    "path": f"{path}.selector",
                    "message": "У балансировщика отсутствует непустой selector",
                })
                continue
            for prefix in selector:
                if not isinstance(prefix, str) or not prefix:
                    issues.append({
                        "severity": "error",
                        "code": "invalid_selector",
                        "path": f"{path}.selector",
                        "message": "Selector содержит некорректный префикс",
                    })
                elif not any(tag.startswith(prefix) for tag in outbound_tags):
                    issues.append({
                        "severity": "error",
                        "code": "unmatched_selector",
                        "path": f"{path}.selector",
                        "tag": prefix,
                        "message": (
                            f"Selector {prefix!r} не выбирает ни одного outbound"
                        ),
                    })

    domain_strategy = routing.get("domainStrategy", "AsIs")
    if not isinstance(domain_strategy, str) or domain_strategy not in {
        "AsIs",
        "IPIfNonMatch",
        "IPOnDemand",
    }:
        issues.append({
            "severity": "error",
            "code": "invalid_domain_strategy",
            "path": "routing.domainStrategy",
            "message": "Некорректное значение routing.domainStrategy",
        })

    ip_rules = [
        index for index, rule in enumerate(rules)
        if isinstance(rule, dict) and "ip" in rule
    ]
    if ip_rules and domain_strategy == "AsIs":
        issues.append({
            "severity": "warning",
            "code": "ip_rules_without_resolution",
            "path": "routing.domainStrategy",
            "message": (
                "Есть IP-правила при domainStrategy=AsIs; доменные назначения "
                "могут не разрешаться для IP-сопоставления"
            ),
        })

    return issues
