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
        if tag != tag.strip():
            issues.append({
                "severity": "error",
                "code": "noncanonical_tag",
                "path": f"{section}[{index}].tag",
                "tag": tag,
                "message": "Тег ресурса содержит пробелы по краям",
            })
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

    if not values:
        issues.append({
            "severity": "error",
            "code": "empty_tag_reference",
            "path": path,
            "message": "Список ссылок на теги не может быть пустым",
        })
        return []
    if any(
        not isinstance(item, str)
        or not item.strip()
        or item != item.strip()
        for item in values
    ):
        issues.append({
            "severity": "error",
            "code": "invalid_tag_reference",
            "path": path,
            "message": "Ссылка содержит пустой или некорректный тег",
        })
        return []
    seen = set()
    duplicates = []
    for item in values:
        if item in seen and item not in duplicates:
            duplicates.append(item)
        seen.add(item)
    if duplicates:
        issues.append({
            "severity": "warning",
            "code": "duplicate_tag_reference",
            "path": path,
            "tags": duplicates,
            "message": "Список ссылок содержит повторяющиеся теги",
        })
    return values


def diagnose_xray_routing(config):
    """Return deterministic diagnostics without mutating the supplied config."""
    if not isinstance(config, dict):
        raise ValueError("Конфигурация Xray должна быть объектом")

    snapshot = deepcopy(config)
    issues = []
    inbound_tags = _tag_set(snapshot.get("inbounds", []), "inbounds", issues)
    outbound_tags = _tag_set(snapshot.get("outbounds", []), "outbounds", issues)

    # Reverse bridge/portal tags are virtual routing endpoints, not entries in
    # the ordinary inbound/outbound arrays.
    explicit_outbound_tags = set(outbound_tags)
    reverse = snapshot.get("reverse")
    if "reverse" in snapshot:
        if not isinstance(reverse, dict):
            issues.append({
                "severity": "error",
                "code": "invalid_reverse",
                "path": "reverse",
                "message": "Секция reverse должна быть объектом",
            })
        else:
            for section, known_tags, label in (
                ("bridges", inbound_tags, "inbound"),
                ("portals", outbound_tags, "outbound"),
            ):
                entries = reverse.get(section, [])
                if not isinstance(entries, list):
                    issues.append({
                        "severity": "error",
                        "code": "invalid_reverse_section",
                        "path": f"reverse.{section}",
                        "message": f"reverse.{section} должен быть списком",
                    })
                    continue
                for index, entry in enumerate(entries):
                    path = f"reverse.{section}[{index}]"
                    if not isinstance(entry, dict):
                        issues.append({
                            "severity": "error",
                            "code": "invalid_reverse_resource",
                            "path": path,
                            "message": "Элемент reverse должен быть объектом",
                        })
                        continue
                    tag = entry.get("tag")
                    if not isinstance(tag, str) or not tag.strip():
                        issues.append({
                            "severity": "error",
                            "code": "missing_tag",
                            "path": f"{path}.tag",
                            "message": "У reverse-ресурса отсутствует непустой tag",
                        })
                        continue
                    if tag != tag.strip():
                        issues.append({
                            "severity": "error",
                            "code": "noncanonical_tag",
                            "path": f"{path}.tag",
                            "tag": tag,
                            "message": "Reverse tag содержит пробелы по краям",
                        })
                    if tag in known_tags:
                        issues.append({
                            "severity": "error",
                            "code": "duplicate_tag",
                            "path": f"{path}.tag",
                            "tag": tag,
                            "message": (
                                f"Reverse tag {tag!r} конфликтует с другим "
                                f"{label} tag"
                            ),
                        })
                    known_tags.add(tag)

    api = snapshot.get("api")
    if "api" in snapshot:
        if not isinstance(api, dict):
            issues.append({
                "severity": "error",
                "code": "invalid_api",
                "path": "api",
                "message": "Секция api должна быть объектом",
            })
        else:
            api_tag = api.get("tag")
            if (
                not isinstance(api_tag, str)
                or not api_tag.strip()
                or api_tag != api_tag.strip()
            ):
                issues.append({
                    "severity": "error",
                    "code": "invalid_api_tag",
                    "path": "api.tag",
                    "message": "api.tag должен быть непустой строкой",
                })
            else:
                if api_tag in outbound_tags:
                    issues.append({
                        "severity": "error",
                        "code": "duplicate_tag",
                        "path": "api.tag",
                        "tag": api_tag,
                        "message": (
                            f"api.tag {api_tag!r} конфликтует с обычным outbound"
                        ),
                    })
                outbound_tags.add(api_tag)


    # proxySettings.tag is a hard reference to another real outbound.
    outbounds = snapshot.get("outbounds", [])
    if isinstance(outbounds, list):
        for index, outbound in enumerate(outbounds):
            if not isinstance(outbound, dict) or "proxySettings" not in outbound:
                continue
            path = f"outbounds[{index}].proxySettings"
            proxy_settings = outbound.get("proxySettings")
            if not isinstance(proxy_settings, dict):
                issues.append({
                    "severity": "error",
                    "code": "invalid_proxy_settings",
                    "path": path,
                    "message": "proxySettings должен быть объектом",
                })
                continue
            proxy_tag = proxy_settings.get("tag")
            if not isinstance(proxy_tag, str) or not proxy_tag.strip():
                issues.append({
                    "severity": "error",
                    "code": "invalid_proxy_outbound",
                    "path": f"{path}.tag",
                    "message": "proxySettings.tag должен быть непустой строкой",
                })
            elif proxy_tag not in explicit_outbound_tags:
                issues.append({
                    "severity": "error",
                    "code": "missing_proxy_outbound",
                    "path": f"{path}.tag",
                    "tag": proxy_tag,
                    "message": (
                        f"proxySettings ссылается на отсутствующий outbound "
                        f"{proxy_tag!r}"
                    ),
                })

    # proxySettings forms a directed chain between outbounds. Missing targets
    # are reported above; cycles are invalid because Xray cannot resolve a
    # stable egress path through a loop.
    outbound_entries = snapshot.get("outbounds", [])
    outbound_by_tag = {}
    if isinstance(outbound_entries, list):
        for index, outbound in enumerate(outbound_entries):
            if not isinstance(outbound, dict):
                continue
            tag = outbound.get("tag")
            if isinstance(tag, str) and tag.strip():
                outbound_by_tag.setdefault(tag, []).append((index, outbound))

    unique_outbounds = {
        tag: entries[0]
        for tag, entries in outbound_by_tag.items()
        if len(entries) == 1
    }
    proxy_edges = {}
    for tag, (_index, outbound) in unique_outbounds.items():
        proxy_settings = outbound.get("proxySettings")
        if not isinstance(proxy_settings, dict):
            continue
        target = proxy_settings.get("tag")
        if isinstance(target, str) and target in unique_outbounds:
            proxy_edges[tag] = target

    completed = set()
    for start_tag in unique_outbounds:
        if start_tag in completed:
            continue
        chain = []
        positions = {}
        current = start_tag
        while current in proxy_edges and current not in completed:
            if current in positions:
                cycle = chain[positions[current]:] + [current]
                source_tag = chain[-1]
                source_index = unique_outbounds[source_tag][0]
                issues.append({
                    "severity": "error",
                    "code": "proxy_settings_cycle",
                    "path": (
                        f"outbounds[{source_index}].proxySettings.tag"
                    ),
                    "tag": current,
                    "cycle": cycle,
                    "message": (
                        "Циклическая зависимость proxySettings: "
                        + " → ".join(cycle)
                    ),
                })
                break
            positions[current] = len(chain)
            chain.append(current)
            current = proxy_edges[current]
        completed.update(chain)

    # Observatory selectors use prefix matching against actual outbound tags.
    for section in ("observatory", "burstObservatory"):
        if section not in snapshot:
            continue
        observatory = snapshot[section]
        if not isinstance(observatory, dict):
            issues.append({
                "severity": "error",
                "code": "invalid_observatory",
                "path": section,
                "message": f"Секция {section} должна быть объектом",
            })
            continue
        selectors = observatory.get("subjectSelector", [])
        if not isinstance(selectors, list):
            issues.append({
                "severity": "error",
                "code": "invalid_observatory_selector",
                "path": f"{section}.subjectSelector",
                "message": f"{section}.subjectSelector должен быть списком",
            })
            continue
        seen_selectors = {}
        for index, prefix in enumerate(selectors):
            path = f"{section}.subjectSelector[{index}]"
            if (
                not isinstance(prefix, str)
                or not prefix.strip()
                or prefix != prefix.strip()
            ):
                issues.append({
                    "severity": "error",
                    "code": "invalid_observatory_selector",
                    "path": path,
                    "message": "Selector должен быть непустой строкой",
                })
            else:
                if prefix in seen_selectors:
                    issues.append({
                        "severity": "warning",
                        "code": "duplicate_observatory_selector",
                        "path": path,
                        "related_path": seen_selectors[prefix],
                        "tag": prefix,
                        "message": (
                            f"Selector {prefix!r} повторяется и не добавляет "
                            "нового поведения"
                        ),
                    })
                else:
                    seen_selectors[prefix] = path
                if not any(
                    tag.startswith(prefix) for tag in explicit_outbound_tags
                ):
                    issues.append({
                        "severity": "error",
                        "code": "unmatched_observatory_selector",
                        "path": path,
                        "tag": prefix,
                        "message": (
                            f"Selector {prefix!r} не выбирает ни одного outbound"
                        ),
                    })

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

        has_outbound_target = "outboundTag" in rule
        has_balancer_target = "balancerTag" in rule
        outbound_tag = rule.get("outboundTag")
        balancer_tag = rule.get("balancerTag")

        if has_outbound_target and outbound_tag is None:
            issues.append({
                "severity": "error",
                "code": "invalid_outbound_target",
                "path": f"{path}.outboundTag",
                "message": "outboundTag не может иметь значение null",
            })
        if has_balancer_target and balancer_tag is None:
            issues.append({
                "severity": "error",
                "code": "invalid_balancer_target",
                "path": f"{path}.balancerTag",
                "message": "balancerTag не может иметь значение null",
            })

        if has_outbound_target and has_balancer_target:
            issues.append({
                "severity": "error",
                "code": "ambiguous_target",
                "path": path,
                "message": "Правило одновременно задаёт outboundTag и balancerTag",
            })
        elif has_outbound_target and outbound_tag is not None:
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
        elif has_balancer_target and balancer_tag is not None:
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
        elif not has_outbound_target and not has_balancer_target:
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
        seen_balancer_tags = {}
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
            balancer_tag = balancer.get("tag")
            if (
                not isinstance(balancer_tag, str)
                or not balancer_tag.strip()
                or balancer_tag != balancer_tag.strip()
            ):
                issues.append({
                    "severity": "error",
                    "code": "invalid_balancer_tag",
                    "path": f"{path}.tag",
                    "message": "У балансировщика отсутствует непустой tag",
                })
            elif balancer_tag in seen_balancer_tags:
                issues.append({
                    "severity": "error",
                    "code": "duplicate_balancer_tag",
                    "path": f"{path}.tag",
                    "tag": balancer_tag,
                    "related_path": seen_balancer_tags[balancer_tag],
                    "message": (
                        f"Тег балансировщика {balancer_tag!r} "
                        "используется повторно"
                    ),
                })
            else:
                seen_balancer_tags[balancer_tag] = f"{path}.tag"

            fallback_tag = balancer.get("fallbackTag")
            if fallback_tag is not None:
                if (
                    not isinstance(fallback_tag, str)
                    or not fallback_tag.strip()
                    or fallback_tag != fallback_tag.strip()
                ):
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
            seen_selectors = {}
            for selector_index, prefix in enumerate(selector):
                selector_path = f"{path}.selector[{selector_index}]"
                if (
                    not isinstance(prefix, str)
                    or not prefix.strip()
                    or prefix != prefix.strip()
                ):
                    issues.append({
                        "severity": "error",
                        "code": "invalid_selector",
                        "path": selector_path,
                        "message": "Selector содержит пустой или некорректный префикс",
                    })
                    continue
                if prefix in seen_selectors:
                    issues.append({
                        "severity": "warning",
                        "code": "duplicate_selector",
                        "path": selector_path,
                        "related_path": seen_selectors[prefix],
                        "tag": prefix,
                        "message": (
                            f"Selector {prefix!r} повторяется и не добавляет "
                            "нового поведения"
                        ),
                    })
                else:
                    seen_selectors[prefix] = selector_path
                if not any(tag.startswith(prefix) for tag in outbound_tags):
                    issues.append({
                        "severity": "error",
                        "code": "unmatched_selector",
                        "path": selector_path,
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
