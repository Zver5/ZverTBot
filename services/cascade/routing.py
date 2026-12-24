"""Client-specific routing helpers for VPN cascades."""

import re
from copy import deepcopy

from services.xray.routing_manager import (
    RULE_DEFAULTS,
    build_policy_rules,
    client_route_insert_index,
    ensure_vless_inbound_tags,
    is_api_route,
    is_local_fallback_rule,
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
    if not isinstance(rule_tags, list) or not inbound_tags.intersection(rule_tags):
        return False

    rule_users = rule.get("user")
    if rule_users is None:
        return True
    return isinstance(rule_users, list) and client_name in rule_users



def _rule_may_intercept_client(rule, inbound_tags, client_name):
    """Conservatively detect an earlier rule that can catch this client."""
    if not isinstance(rule, dict):
        return True

    rule_tags = rule.get("inboundTag")
    if rule_tags is None:
        tags_match = True
    elif isinstance(rule_tags, list):
        if not all(isinstance(tag, str) and tag for tag in rule_tags):
            return True
        tags_match = bool(inbound_tags.intersection(rule_tags))
    else:
        return True

    if not tags_match:
        return False

    rule_users = rule.get("user")
    if rule_users is None:
        return True
    if not isinstance(rule_users, list):
        return True
    if not all(isinstance(user, str) and user for user in rule_users):
        return True
    return client_name in rule_users


def inspect_client_route(config: dict, chain_id: str, client_name: str) -> dict:
    """Inspect actual cascade routing without preparing or mutating a candidate."""
    if not isinstance(config, dict):
        raise ValueError("Некорректная конфигурация Xray")

    tag = _cascade_tag(chain_id)
    outbounds = config.get("outbounds", [])
    if not isinstance(outbounds, list):
        raise ValueError("Секция outbounds должна быть списком")
    outbound_count = sum(
        isinstance(item, dict) and item.get("tag") == tag for item in outbounds
    )
    if outbound_count != 1:
        return {
            "outbound_present": False,
            "route_present": False,
            "route_count": 0,
            "effective": False,
        }

    client = _find_client(config, client_name)
    expected_rule = {
        "type": "field",
        "inboundTag": client["inbound_tags"],
        "user": [client_name],
        "outboundTag": tag,
    }
    rules = _rules(config)
    matching_positions = [
        index for index, rule in enumerate(rules) if rule == expected_rule
    ]
    effective = len(matching_positions) == 1
    if effective:
        all_enabled = {key: True for key in RULE_DEFAULTS}
        policy_rules = [rule for _, rule in build_policy_rules(all_enabled)]
        route_position = matching_positions[0]
        for rule in rules[:route_position]:
            if is_api_route(rule) or rule in policy_rules:
                continue
            if _rule_may_intercept_client(
                rule, set(client["inbound_tags"]), client_name
            ):
                effective = False
                break

    return {
        "outbound_present": True,
        "route_present": bool(matching_positions),
        "route_count": len(matching_positions),
        "effective": effective,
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
    inbound_tags = set(client["inbound_tags"])
    expected_rule = {
        "type": "field",
        "inboundTag": client["inbound_tags"],
        "user": [client_name],
        "outboundTag": tag,
    }

    rules = _rules(candidate)
    exact = [rule for rule in rules if rule == expected_rule]

    if enabled and exact:
        return candidate, tag, candidate != config

    if not enabled and not exact:
        return deepcopy(config), tag, False

    if enabled:
        # A personalized rule for this exact client is authoritative. Generic
        # server policy and rules for other clients are independent and must
        # not be reported as cascade conflicts.
        for rule in rules:
            if not isinstance(rule, dict) or is_local_fallback_rule(candidate, rule):
                continue
            rule_users = rule.get("user")
            if (
                isinstance(rule_users, list)
                and client_name in rule_users
                and _matches_client_scope(rule, inbound_tags, client_name)
                and rule.get("outboundTag") != tag
            ):
                raise ValueError(
                    "Для этого клиента уже задано персональное правило "
                    "маршрутизации. Сначала измените именно его."
                )

        candidate_rules = candidate.setdefault("routing", {}).setdefault("rules", [])
        insert_at = client_route_insert_index(candidate_rules)
        candidate_rules.insert(insert_at, expected_rule)
        return candidate, tag, True

    candidate.setdefault("routing", {})["rules"] = [
        rule for rule in rules if rule != expected_rule
    ]
    return candidate, tag, True
