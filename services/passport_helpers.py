"""Вспомогательные функции для проверки опциональных компонентов VPS."""


def is_xray_installed(binary, config_exists, unit_exists):
    """Определяет, установлен ли Xray как опциональный компонент."""
    return bool(binary or config_exists or unit_exists)


def is_awg_installed(binary, interfaces):
    """Определяет, установлен ли AmneziaWG как опциональный компонент."""
    return bool(binary or interfaces)


def traffic_timer_status(
    xray_installed,
    awg_installed,
    timer_enabled,
    timer_active,
    hysteria_installed=False,
):
    """Определяет статус сборщика трафика с учетом установленных протоколов."""
    if not (xray_installed or awg_installed or hysteria_installed):
        return "skip"

    if timer_enabled and timer_active:
        return "ok"

    return "warn"


def validate_xray_routing(config):
    """Проверяет уникальность тегов и ссылки routing без изменения config."""
    issues = []
    if not isinstance(config, dict):
        return ["корень конфигурации должен быть JSON-объектом"]

    tag_sets = {}
    for section in ("inbounds", "outbounds"):
        entries = config.get(section)
        if not isinstance(entries, list):
            issues.append(f"{section} должен быть списком")
            tag_sets[section] = set()
            continue
        tags = set()
        for index, item in enumerate(entries, start=1):
            if not isinstance(item, dict):
                issues.append(f"{section} #{index}: элемент должен быть объектом")
                continue
            tag = item.get("tag")
            if tag is None:
                continue
            if not isinstance(tag, str) or not tag.strip():
                issues.append(f"{section} #{index}: пустой или некорректный tag")
            elif tag in tags:
                issues.append(f"{section}: повторяющийся tag {tag!r}")
            else:
                tags.add(tag)
        tag_sets[section] = tags

    routing = config.get("routing", {})
    if not isinstance(routing, dict):
        return issues + ["routing должен быть JSON-объектом"]
    rules = routing.get("rules", [])
    if not isinstance(rules, list):
        return issues + ["routing.rules должен быть списком"]
    balancers = routing.get("balancers", [])
    if not isinstance(balancers, list):
        issues.append("routing.balancers должен быть списком")
        balancer_tags = set()
    else:
        balancer_tags = {
            item.get("tag") for item in balancers
            if isinstance(item, dict) and isinstance(item.get("tag"), str)
        }

    for index, rule in enumerate(rules, start=1):
        if not isinstance(rule, dict):
            issues.append(f"routing rule #{index}: правило должно быть объектом")
            continue
        target = rule.get("outboundTag")
        if target is not None and target != "api":
            if not isinstance(target, str) or target not in tag_sets["outbounds"]:
                issues.append(
                    f"routing rule #{index}: outboundTag {target!r} отсутствует"
                )
        balancer = rule.get("balancerTag")
        if balancer is not None and balancer not in balancer_tags:
            issues.append(
                f"routing rule #{index}: balancerTag {balancer!r} отсутствует"
            )
        inbound_refs = rule.get("inboundTag", [])
        if isinstance(inbound_refs, str):
            inbound_refs = [inbound_refs]
        if not isinstance(inbound_refs, list):
            issues.append(
                f"routing rule #{index}: inboundTag должен быть строкой или списком"
            )
            continue
        for tag in inbound_refs:
            if not isinstance(tag, str) or tag not in tag_sets["inbounds"]:
                issues.append(f"routing rule #{index}: inboundTag {tag!r} отсутствует")
    return issues


def validate_xray_routing_policy(config, policy):
    """Проверяет применённую глобальную политику и возвращает признак pending."""
    from services.xray.routing_manager import RULE_DEFAULTS, build_policy_rules

    if not isinstance(policy, dict) or policy.get("schema_version") != 1:
        return ["неподдерживаемый формат vpn_routing_policy.json"], False
    values = {}
    for section in ("desired", "applied"):
        current = policy.get(section)
        if not isinstance(current, dict) or set(current) != set(RULE_DEFAULTS):
            return [f"раздел {section} не соответствует текущей схеме"], False
        if any(type(value) is not bool for value in current.values()):
            return [f"раздел {section} содержит не логические значения"], False
        values[section] = current

    routing = config.get("routing", {}) if isinstance(config, dict) else {}
    rules = routing.get("rules", []) if isinstance(routing, dict) else []
    if not isinstance(rules, list):
        return (
            ["routing.rules должен быть списком"],
            values["desired"] != values["applied"],
        )

    expected = [rule for _key, rule in build_policy_rules(values["applied"])]
    positions = []
    issues = []
    for expected_rule in expected:
        try:
            positions.append(rules.index(expected_rule))
        except ValueError:
            issues.append(
                "не найдено применённое правило: "
                + str(expected_rule.get("outboundTag"))
            )
    if positions != sorted(positions):
        issues.append("нарушен порядок приоритетов глобальных правил")
    return issues, values["desired"] != values["applied"]
