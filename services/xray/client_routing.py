"""Generic per-client routing primitives for the Xray server.

This module knows about Xray inbounds, users, routing rules and outbound tags.
It deliberately has no dependency on VPN cascade lifecycle or registry state.
"""

from copy import deepcopy

from services.xray.routing_manager import (
    RULE_DEFAULTS,
    build_policy_rules,
    ensure_vless_inbound_tags,
    is_api_route,
)


def discover_vless_clients(config: dict) -> list[dict]:
    """Return VLESS users and every inbound tag/port where each user exists."""
    if not isinstance(config, dict):
        raise ValueError("Некорректная конфигурация Xray")

    normalized = deepcopy(config)
    ensure_vless_inbound_tags(normalized)
    inbounds = normalized.get("inbounds", [])
    if not isinstance(inbounds, list):
        raise ValueError("Секция inbounds должна быть списком")

    clients = {}
    for inbound in inbounds:
        if not isinstance(inbound, dict) or inbound.get("protocol") != "vless":
            continue
        tag = inbound.get("tag")
        port = inbound.get("port")
        settings = inbound.get("settings", {})
        entries = settings.get("clients", []) if isinstance(settings, dict) else []
        if not isinstance(tag, str) or not tag or not isinstance(entries, list):
            continue

        for client in entries:
            if not isinstance(client, dict):
                continue
            name = client.get("email")
            client_id = client.get("id")
            if (
                not isinstance(name, str)
                or not name
                or not isinstance(client_id, str)
                or not client_id
            ):
                continue
            item = clients.setdefault(
                name,
                {"name": name, "ids": set(), "inbound_tags": [], "ports": []},
            )
            item["ids"].add(client_id)
            if tag not in item["inbound_tags"]:
                item["inbound_tags"].append(tag)
            if port not in item["ports"]:
                item["ports"].append(port)

    result = []
    for name, item in clients.items():
        if len(item["ids"]) != 1:
            raise ValueError(
                f"Имя клиента {name!r} используется несколькими UUID. "
                "Автоматическое переключение небезопасно."
            )
        result.append(
            {
                "name": name,
                "inbound_tags": item["inbound_tags"],
                "ports": item["ports"],
            }
        )
    return sorted(result, key=lambda item: item["name"].casefold())


def _find_client(config: dict, client_name: str) -> dict:
    matches = [
        item for item in discover_vless_clients(config)
        if item["name"] == client_name
    ]
    if len(matches) != 1:
        raise ValueError("Клиент не найден или его имя неоднозначно")
    return matches[0]


def _rules(config: dict) -> list:
    routing = config.get("routing", {})
    if not isinstance(routing, dict):
        raise ValueError("Секция routing должна быть объектом")
    rules = routing.get("rules", [])
    if not isinstance(rules, list) or any(
        not isinstance(rule, dict) for rule in rules
    ):
        raise ValueError("routing.rules должен быть списком объектов")
    return rules


def _matches_client_scope(rule: dict, inbound_tags: set, client_name: str) -> bool:
    rule_tags = rule.get("inboundTag")
    if rule_tags is not None:
        if not isinstance(rule_tags, list) or any(
            not isinstance(tag, str) or not tag for tag in rule_tags
        ):
            raise ValueError("Некорректный inboundTag в routing rule")
        if not inbound_tags.intersection(rule_tags):
            return False
    rule_users = rule.get("user")
    if rule_users is None:
        return True
    if not isinstance(rule_users, list) or any(
        not isinstance(user, str) or not user for user in rule_users
    ):
        raise ValueError("Некорректный user в routing rule")
    return client_name in rule_users


def _is_precedence_rule(rule: dict) -> bool:
    all_enabled = {key: True for key in RULE_DEFAULTS}
    policy_rules = [item for _, item in build_policy_rules(all_enabled)]
    return is_api_route(rule) or rule in policy_rules


def inspect_client_outbound_route(
    config: dict,
    outbound_tag: str,
    client_name: str,
    client: dict | None = None,
) -> dict:
    """Inspect whether one VLESS client is effectively assigned to an outbound."""
    if not isinstance(config, dict):
        raise ValueError("Некорректная конфигурация Xray")
    if not isinstance(outbound_tag, str) or not outbound_tag:
        raise ValueError("Некорректный outbound tag")

    outbounds = config.get("outbounds", [])
    if not isinstance(outbounds, list):
        raise ValueError("Секция outbounds должна быть списком")
    outbound_count = sum(
        isinstance(item, dict) and item.get("tag") == outbound_tag
        for item in outbounds
    )
    if outbound_count != 1:
        return {
            "outbound_present": False,
            "route_present": False,
            "route_count": 0,
            "effective": False,
        }

    client = client or _find_client(config, client_name)
    if (
        not isinstance(client, dict)
        or client.get("name") != client_name
        or not isinstance(client.get("inbound_tags"), list)
        or not client["inbound_tags"]
        or any(
            not isinstance(tag, str) or not tag
            for tag in client["inbound_tags"]
        )
    ):
        raise ValueError("Некорректные данные VLESS-клиента")

    expected = {
        "type": "field",
        "inboundTag": client["inbound_tags"],
        "user": [client_name],
        "outboundTag": outbound_tag,
    }
    rules = _rules(config)
    positions = [i for i, rule in enumerate(rules) if rule == expected]
    effective = len(positions) == 1
    conflict = False
    if positions:
        for rule in rules[:positions[0]]:
            if isinstance(rule, dict) and not _is_precedence_rule(rule):
                if _matches_client_scope(
                    rule, set(client["inbound_tags"]), client_name
                ):
                    effective = False
                    break
        conflict = not effective
    else:
        effective = False
        conflict = any(
            isinstance(rule, dict)
            and not _is_precedence_rule(rule)
            and _matches_client_scope(
                rule, set(client["inbound_tags"]), client_name
            )
            for rule in rules
        )

    return {
        "outbound_present": True,
        "route_present": bool(positions),
        "route_count": len(positions),
        "effective": effective,
        "conflict": conflict,
    }


def _is_managed_client_route_rule(
    rule: dict, inbound_tags: list[str], client_name: str, outbound_tags: set
) -> bool:
    """Recognize a simple per-user route, including legacy partial inbound scopes."""
    if not isinstance(rule, dict) or not set(rule).issubset(
        {"type", "inboundTag", "user", "outboundTag"}
    ):
        return False
    rule_inbounds = rule.get("inboundTag")
    if rule_inbounds is not None and (
        not isinstance(rule_inbounds, list)
        or not rule_inbounds
        or any(not isinstance(tag, str) or not tag for tag in rule_inbounds)
        or not set(rule_inbounds).issubset(inbound_tags)
    ):
        return False
    return (
        rule.get("type") == "field"
        and rule.get("user") == [client_name]
        and rule.get("outboundTag") in outbound_tags
    )


def can_replace_client_outbound_route(config: dict, client: dict) -> bool:
    """Return whether conflicting rules are safe to replace as a client route."""
    if not isinstance(config, dict) or not isinstance(client, dict):
        return False
    client_name = client.get("name")
    inbound_tags = client.get("inbound_tags")
    if (
        not isinstance(client_name, str)
        or not client_name
        or not isinstance(inbound_tags, list)
        or not inbound_tags
        or any(not isinstance(tag, str) or not tag for tag in inbound_tags)
    ):
        return False

    outbounds = config.get("outbounds", [])
    if not isinstance(outbounds, list):
        raise ValueError("Секция outbounds должна быть списком")
    outbound_tags = {
        item.get("tag")
        for item in outbounds
        if isinstance(item, dict)
        and isinstance(item.get("tag"), str)
        and item.get("tag")
    }
    scoped_rules = []
    for rule in _rules(config):
        if _is_precedence_rule(rule):
            continue
        if _matches_client_scope(rule, set(inbound_tags), client_name):
            scoped_rules.append(rule)

    return bool(scoped_rules) and all(
        _is_managed_client_route_rule(
            rule, inbound_tags, client_name, outbound_tags
        )
        for rule in scoped_rules
    )


def build_client_outbound_route_candidate(
    config: dict,
    outbound_tag: str,
    client_name: str,
    *,
    enabled: bool,
    allow_cascade: bool = False,
) -> tuple[dict, str, bool]:
    """Build an idempotent route change for a VLESS client and any Xray outbound."""
    if not isinstance(config, dict):
        raise ValueError("Некорректная конфигурация Xray")
    if not isinstance(outbound_tag, str) or not outbound_tag:
        raise ValueError("Некорректный outbound tag")
    if type(enabled) is not bool:
        raise ValueError("Состояние маршрута должно быть логическим")

    outbounds = config.get("outbounds", [])
    if not isinstance(outbounds, list):
        raise ValueError("Секция outbounds должна быть списком")
    outbound_count = sum(
        isinstance(item, dict) and item.get("tag") == outbound_tag
        for item in outbounds
    )
    if outbound_count != 1:
        raise ValueError("Outbound отсутствует или имеет неоднозначный tag")

    candidate = deepcopy(config)
    ensure_vless_inbound_tags(candidate)
    client = _find_client(candidate, client_name)
    expected = {
        "type": "field",
        "inboundTag": client["inbound_tags"],
        "user": [client_name],
        "outboundTag": outbound_tag,
    }
    rules = _rules(candidate)
    cascade_routes = [
        rule for rule in rules
        if rule.get("type") == "field"
        and rule.get("inboundTag") == client["inbound_tags"]
        and rule.get("user") == [client_name]
        and isinstance(rule.get("outboundTag"), str)
        and rule["outboundTag"].startswith("zvertbot-cascade-")
    ]
    if cascade_routes and not allow_cascade:
        raise ValueError(
            "Индивидуальный маршрут управляется VPN-каскадом. "
            "Изменяйте его через мастер каскадов."
        )
    outbound_tags = {
        item.get("tag")
        for item in outbounds
        if isinstance(item, dict)
        and isinstance(item.get("tag"), str)
        and item.get("tag")
    }
    managed_client_rules = [
        rule
        for rule in rules
        if _is_managed_client_route_rule(
            rule, client["inbound_tags"], client_name, outbound_tags
        )
    ]
    exact = [rule for rule in managed_client_rules
             if rule.get("outboundTag") == outbound_tag]

    if enabled and len(exact) == 1 and len(managed_client_rules) == 1:
        state = inspect_client_outbound_route(
            candidate, outbound_tag, client_name, client
        )
        if state["effective"]:
            return candidate, outbound_tag, candidate != config
    if not enabled and not managed_client_rules:
        return deepcopy(config), outbound_tag, False

    candidate_rules = candidate.setdefault("routing", {}).setdefault("rules", [])
    candidate_rules[:] = [
        rule for rule in candidate_rules if rule not in managed_client_rules
    ]
    if enabled:
        all_enabled = {key: True for key in RULE_DEFAULTS}
        policy_rules = [
            rule for _, rule in build_policy_rules(all_enabled)
        ]
        precedence = [
            rule for rule in candidate_rules
            if is_api_route(rule) or rule in policy_rules
        ]
        remaining = [
            rule for rule in candidate_rules
            if not is_api_route(rule) and rule not in policy_rules
        ]
        candidate_rules[:] = precedence + [expected] + remaining
        return candidate, outbound_tag, True

    return candidate, outbound_tag, True
