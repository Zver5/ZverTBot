"""Central routing policy and rule-order manager for the whole Xray server.

This module is deliberately independent from VPN cascade lifecycle code.
"""

import re
from copy import deepcopy

from config.paths import DATA_DIR
from data.storage import _save_json, update_json
from utils.client_operation_lock import client_operation_lock

ROUTING_POLICY_PATH = DATA_DIR / "vpn_routing_policy.json"

RULE_DEFAULTS = {
    "ru_ip_direct": True,
    "ru_domain_direct": True,
    "ads_block": True,
    "bittorrent_block": True,
    "private_ip_block": False,
}

RULE_LABELS = {
    "ru_ip_direct": "Российские IP → DIRECT",
    "ru_domain_direct": "Российские домены → DIRECT",
    "ads_block": "Реклама → BLOCK",
    "bittorrent_block": "BitTorrent → BLOCK",
    "private_ip_block": "Частные IP → BLOCK",
}

_DEFAULT_POLICY = {
    "schema_version": 1,
    "desired": deepcopy(RULE_DEFAULTS),
    "applied": {key: False for key in RULE_DEFAULTS},
}


def _validate_policy(policy):
    if not isinstance(policy, dict) or policy.get("schema_version") != 1:
        raise ValueError("Неподдерживаемый формат политики маршрутизации")
    for section in ("desired", "applied"):
        values = policy.get(section)
        if not isinstance(values, dict) or set(values) != set(RULE_DEFAULTS):
            raise ValueError(f"Повреждён раздел {section} политики маршрутизации")
        if any(type(value) is not bool for value in values.values()):
            raise ValueError(f"Некорректные значения в разделе {section}")
    return policy


@client_operation_lock
def load_routing_policy():
    from data.storage import _load_json
    from services.xray.routing_applier import recover_pending_policy_metadata

    recover_pending_policy_metadata()
    stored = _load_json(str(ROUTING_POLICY_PATH), _DEFAULT_POLICY)
    return deepcopy(_validate_policy(stored))


@client_operation_lock
def set_desired_rule(rule_key, enabled):
    from services.xray.routing_applier import recover_pending_policy_metadata

    recover_pending_policy_metadata()
    if rule_key not in RULE_DEFAULTS:
        raise ValueError("Неизвестное правило маршрутизации")
    if type(enabled) is not bool:
        raise ValueError("Состояние правила должно быть логическим")

    def update(current):
        policy = _validate_policy(current)
        policy["desired"][rule_key] = enabled
        return policy

    return update_json(ROUTING_POLICY_PATH, _DEFAULT_POLICY, update)


def restore_routing_policy(snapshot):
    """Restore a previously captured, validated routing-policy snapshot."""
    validated = _validate_policy(deepcopy(snapshot))
    _save_json(str(ROUTING_POLICY_PATH), validated)
    return deepcopy(validated)


def mark_policy_applied(desired):
    if not isinstance(desired, dict) or set(desired) != set(RULE_DEFAULTS):
        raise ValueError("Некорректная политика для сохранения")
    if any(type(value) is not bool for value in desired.values()):
        raise ValueError("Некорректные состояния правил")

    def update(current):
        policy = _validate_policy(current)
        if policy["desired"] != desired:
            raise RuntimeError(
                "Желаемая политика изменилась во время применения. Повторите операцию."
            )
        policy["applied"] = dict(desired)
        return policy

    return update_json(ROUTING_POLICY_PATH, _DEFAULT_POLICY, update)


def build_policy_rules(settings):
    """Build supported Xray rules in strict policy priority order."""
    if not isinstance(settings, dict) or set(settings) != set(RULE_DEFAULTS):
        raise ValueError("Некорректные настройки политики маршрутизации")
    if any(type(value) is not bool for value in settings.values()):
        raise ValueError("Состояния правил должны быть логическими")

    definitions = {
        "ads_block": {
            "type": "field",
            "domain": ["geosite:category-ads-all"],
            "outboundTag": "block",
        },
        "bittorrent_block": {
            "type": "field",
            "protocol": ["bittorrent"],
            "outboundTag": "block",
        },
        "private_ip_block": {
            "type": "field",
            "ip": ["geoip:private"],
            "outboundTag": "block",
        },
        "ru_ip_direct": {
            "type": "field",
            "ip": ["geoip:ru"],
            "outboundTag": "direct",
        },
        "ru_domain_direct": {
            "type": "field",
            "domain": [
                r"regexp:.*\.ru$",
                r"regexp:.*\.su$",
                r"regexp:.*\.xn--p1ai$",
            ],
            "outboundTag": "direct",
        },
    }
    order = (
        "ads_block",
        "bittorrent_block",
        "private_ip_block",
        "ru_ip_direct",
        "ru_domain_direct",
    )
    return [(key, deepcopy(definitions[key])) for key in order if settings[key]]


def ensure_vless_inbound_tags(config):
    """Assign stable tags to legacy VLESS inbounds that do not have one."""
    if not isinstance(config, dict):
        raise ValueError("Конфигурация Xray должна быть объектом")
    inbounds = config.get("inbounds", [])
    if not isinstance(inbounds, list):
        raise ValueError("Секция inbounds должна быть списком")

    used_tags = set()
    for index, inbound in enumerate(inbounds, start=1):
        if not isinstance(inbound, dict):
            continue
        tag = inbound.get("tag")
        if not isinstance(tag, str) or not tag.strip():
            continue
        if tag in used_tags:
            raise ValueError(
                f"Тег inbound {tag!r} используется более одного раза "
                f"(конфликт обнаружен на inbound #{index})"
            )
        used_tags.add(tag)

    assigned = []
    for index, inbound in enumerate(inbounds, start=1):
        if not isinstance(inbound, dict) or inbound.get("protocol") != "vless":
            continue
        tag = inbound.get("tag")
        if isinstance(tag, str) and tag.strip():
            if tag not in assigned:
                assigned.append(tag)
            continue

        port = inbound.get("port")
        token = str(port) if port is not None else f"inbound-{index}"
        token = re.sub(r"[^a-zA-Z0-9_-]+", "-", token).strip("-")
        token = token or f"inbound-{index}"
        base = f"zvertbot-vless-in-{token}"
        generated = base
        suffix = 2
        while generated in used_tags:
            generated = f"{base}-{suffix}"
            suffix += 1
        inbound["tag"] = generated
        used_tags.add(generated)
        assigned.append(generated)

    return assigned


def is_local_fallback_rule(config, rule):
    if not isinstance(config, dict) or not isinstance(rule, dict):
        return False
    normalized = deepcopy(config)
    tags = ensure_vless_inbound_tags(normalized)
    expected = {
        "type": "field",
        "inboundTag": tags,
        "outboundTag": "direct",
    }
    return bool(tags) and rule == expected


def is_api_route(rule):
    if not isinstance(rule, dict) or rule.get("outboundTag") != "api":
        return False
    tags = rule.get("inboundTag", [])
    if isinstance(tags, str):
        tags = [tags]
    return isinstance(tags, list) and "api" in tags


def _prepare_vless_sniffing(config, settings):
    """Enable safe route-only sniffing when domain/BitTorrent policy needs it."""
    if not any(
        settings[key]
        for key in ("ads_block", "ru_domain_direct", "bittorrent_block")
    ):
        return

    inbounds = config.get("inbounds", [])
    for inbound in inbounds:
        if not isinstance(inbound, dict) or inbound.get("protocol") != "vless":
            continue

        sniffing = inbound.get("sniffing")
        if sniffing is None:
            sniffing = {}
            inbound["sniffing"] = sniffing
        elif not isinstance(sniffing, dict):
            raise ValueError("VLESS inbound содержит некорректную секцию sniffing")

        sniffing["enabled"] = True
        sniffing["metadataOnly"] = False
        sniffing.setdefault("routeOnly", True)

        dest_override = sniffing.get("destOverride", [])
        if not isinstance(dest_override, list):
            raise ValueError("sniffing.destOverride должен быть списком")
        for protocol in ("http", "tls", "quic"):
            if protocol not in dest_override:
                dest_override.append(protocol)
        sniffing["destOverride"] = dest_override


def build_routing_policy_candidate(config, settings):
    """Apply global policy priority while preserving all unrelated server routes."""
    if not isinstance(config, dict):
        raise ValueError("Конфигурация Xray должна быть объектом")
    outbounds = config.get("outbounds", [])
    if not isinstance(outbounds, list):
        raise ValueError("Секция outbounds должна быть списком")
    tags = {
        item.get("tag")
        for item in outbounds
        if isinstance(item, dict) and isinstance(item.get("tag"), str)
    }
    enabled_rules = build_policy_rules(settings)
    inbounds = config.get("inbounds", [])
    if not isinstance(inbounds, list):
        raise ValueError("Секция inbounds должна быть списком")
    candidate = deepcopy(config)
    vless_tags = ensure_vless_inbound_tags(candidate)

    required_outbounds = {rule["outboundTag"] for _, rule in enabled_rules}
    if vless_tags:
        required_outbounds.add("direct")
    if not required_outbounds.issubset(tags):
        raise ValueError(
            "Для политики отсутствует обязательный outbound direct или block"
        )

    fallback_rule = (
        {
            "type": "field",
            "inboundTag": vless_tags,
            "outboundTag": "direct",
        }
        if vless_tags
        else None
    )

    routing = config.get("routing", {})
    if not isinstance(routing, dict):
        raise ValueError("Секция routing должна быть объектом")
    rules = routing.get("rules", [])
    if not isinstance(rules, list):
        raise ValueError("routing.rules должен быть списком")

    all_enabled = {key: True for key in RULE_DEFAULTS}
    all_policy_rules = [rule for _, rule in build_policy_rules(all_enabled)]
    api_rules = [rule for rule in rules if is_api_route(rule)]
    remaining = [
        rule
        for rule in rules
        if rule not in all_policy_rules
        and rule != fallback_rule
        and not is_local_fallback_rule(config, rule)
        and not is_api_route(rule)
    ]

    _prepare_vless_sniffing(candidate, settings)
    candidate_routing = candidate.setdefault("routing", {})
    if any("ip" in rule for _, rule in enabled_rules):
        # The inbound fallback matches every remaining VLESS request, so
        # IPIfNonMatch would never reach its DNS-based second routing pass.
        # Resolve domains when an IP rule is reached instead.
        candidate_routing["domainStrategy"] = "IPOnDemand"

    candidate_routing["rules"] = (
        deepcopy(api_rules)
        + [deepcopy(rule) for _, rule in enabled_rules]
        + deepcopy(remaining)
        + ([deepcopy(fallback_rule)] if fallback_rule else [])
    )
    return candidate


def client_route_insert_index(rules):
    """Place a client cascade route after API and active global policy rules."""
    index = 0
    all_enabled = {key: True for key in RULE_DEFAULTS}
    known_rules = [rule for _, rule in build_policy_rules(all_enabled)]
    for position, rule in enumerate(rules):
        if is_api_route(rule) or rule in known_rules:
            index = max(index, position + 1)
    return index
