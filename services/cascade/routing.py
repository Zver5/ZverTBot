"""Client-specific routing helpers for VPN cascades."""

import re
from copy import deepcopy

from services.xray.routing_manager import (
    RULE_DEFAULTS,
    build_policy_rules,
    ensure_vless_inbound_tags,
    is_api_route,
)


def discover_cascade_clients(config: dict) -> list[dict]:
    """Discover VLESS clients and the inbound tags where they are configured."""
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
            if not isinstance(name, str) or not name or not client_id:
                continue

            item = clients.setdefault(
                name,
                {
                    "name": name,
                    "ids": set(),
                    "inbound_tags": [],
                    "ports": [],
                },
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

    return sorted(result, key=lambda item: item["name"].lower())


def _cascade_tag(chain_id: str) -> str:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}", str(chain_id)):
        raise ValueError("Некорректный ID каскада")
    return f"zvertbot-cascade-{chain_id}"


def _find_client(config: dict, client_name: str) -> dict:
    matches = [
        item for item in discover_cascade_clients(config) if item["name"] == client_name
    ]
    if len(matches) != 1:
        raise ValueError("Клиент не найден или его имя неоднозначно")
    return matches[0]


def _rules(config: dict) -> list:
    routing = config.get("routing", {})
    if not isinstance(routing, dict):
        raise ValueError("Секция routing должна быть объектом")
    rules = routing.get("rules", [])
    if not isinstance(rules, list):
        raise ValueError("routing.rules должен быть списком")
    return rules


def _matches_client_scope(rule: dict, inbound_tags: set, client_name: str) -> bool:
    rule_tags = rule.get("inboundTag")
    if rule_tags is not None:
        if not isinstance(rule_tags, list) or not inbound_tags.intersection(rule_tags):
            return False

    rule_users = rule.get("user")
    if rule_users is None:
        return True
    return isinstance(rule_users, list) and client_name in rule_users


def _is_precedence_policy_rule(rule: dict) -> bool:
    """Recognize global policy/API rules that intentionally precede client routes."""
    enabled = {key: True for key in RULE_DEFAULTS}
    policy_rules = [item for _, item in build_policy_rules(enabled)]
    return is_api_route(rule) or rule in policy_rules


def inspect_client_route(
    config: dict, chain_id: str, client_name: str, client: dict | None = None
) -> dict:
    """Read the exact Xray rule assigned to one client and cascade."""
    if not isinstance(config, dict):
        raise ValueError("Некорректная конфигурация Xray")

    tag = _cascade_tag(chain_id)
    outbounds = config.get("outbounds", [])
    if not isinstance(outbounds, list):
        raise ValueError("Секция outbounds должна быть списком")
    outbound_present = sum(
        isinstance(item, dict) and item.get("tag") == tag for item in outbounds
    ) == 1
    if not outbound_present:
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
    ):
        raise ValueError("Некорректные данные VLESS-клиента")
    expected = {
        "type": "field",
        "inboundTag": client["inbound_tags"],
        "user": [client_name],
        "outboundTag": tag,
    }
    rules = _rules(config)
    positions = [index for index, rule in enumerate(rules) if rule == expected]
    conflict = False
    effective = len(positions) == 1
    if positions:
        for rule in rules[: positions[0]]:
            if isinstance(rule, dict) and not _is_precedence_policy_rule(rule):
                if _matches_client_scope(
                    rule, set(client["inbound_tags"]), client_name
                ):
                    effective = False
                    break
        conflict = not effective
    else:
        conflict = any(
            isinstance(rule, dict)
            and not _is_precedence_policy_rule(config, rule)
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


def build_client_route_candidate(
    config: dict,
    chain_id: str,
    client_name: str,
    *,
    enabled: bool,
) -> tuple[dict, str, bool]:
    """Prepare a client-specific route change without writing the config."""
    if not isinstance(config, dict):
        raise ValueError("Некорректная конфигурация Xray")

    tag = _cascade_tag(chain_id)
    outbounds = config.get("outbounds", [])
    if not isinstance(outbounds, list) or not any(
        isinstance(item, dict) and item.get("tag") == tag for item in outbounds
    ):
        raise ValueError("Outbound этого каскада отсутствует в конфигурации Xray")

    candidate = deepcopy(config)
    ensure_vless_inbound_tags(candidate)
    client = _find_client(candidate, client_name)
    expected_rule = {
        "type": "field",
        "inboundTag": client["inbound_tags"],
        "user": [client_name],
        "outboundTag": tag,
    }

    rules = _rules(candidate)
    exact = [rule for rule in rules if rule == expected_rule]

    if enabled and exact:
        state = inspect_client_route(candidate, chain_id, client_name, client)
        if state["effective"] and state["route_count"] == 1:
            return candidate, tag, candidate != config

    if not enabled and not exact:
        return deepcopy(config), tag, False

    if enabled:
        # An explicit per-client assignment must take precedence over broader
        # inbound/user rules. Keep those rules intact for every other client;
        # global policy and API rules retain their higher priority.
        candidate_rules = candidate.setdefault("routing", {}).setdefault("rules", [])
        candidate_rules[:] = [rule for rule in candidate_rules if rule != expected_rule]

        # Normalize precedence even when a legacy/custom rule was stored
        # before a global rule. API and global policy rules must always win;
        # an explicit client route must precede every other custom rule.
        policy_rules = [
            rule
            for _, rule in build_policy_rules(
                {key: True for key in RULE_DEFAULTS}
            )
        ]
        precedence_rules = [
            rule
            for rule in candidate_rules
            if is_api_route(rule) or rule in policy_rules
        ]
        remaining_rules = [
            rule
            for rule in candidate_rules
            if not is_api_route(rule) and rule not in policy_rules
        ]
        candidate_rules[:] = precedence_rules + remaining_rules
        candidate_rules.insert(len(precedence_rules), expected_rule)
        return candidate, tag, True

    candidate.setdefault("routing", {})["rules"] = [
        rule for rule in rules if rule != expected_rule
    ]
    return candidate, tag, True
