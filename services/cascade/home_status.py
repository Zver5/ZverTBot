"""Conservative status display for an active VPN cascade."""

import re
from datetime import datetime, timedelta, timezone

from services.cascade.config_builder import build_cascade_outbound
from services.cascade.connection_status import get_connection_check
from services.cascade.credentials import get_cascade_credentials
from services.cascade.location import format_cascade_location
from services.cascade.repository import load_registry
from services.cascade.routing import discover_cascade_clients
from services.xray import config_manager
from services.xray.routing_manager import (
    RULE_DEFAULTS,
    build_policy_rules,
    is_api_route,
)

CHAIN_ID_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}")
CHECK_MAX_AGE = timedelta(minutes=60)


def _country_flag(location):
    formatted = format_cascade_location(location)
    if not isinstance(formatted, str):
        return None

    parts = formatted.split(maxsplit=1)
    if not parts:
        return None

    flag = parts[0]
    if (
        len(flag) == 2
        and all(0x1F1E6 <= ord(char) <= 0x1F1FF for char in flag)
    ):
        return flag

    return None


def _check_is_fresh(check, now):
    if not isinstance(check, dict) or check.get("success") is not True:
        return False

    checked_at = check.get("checked_at")
    if not isinstance(checked_at, str) or not checked_at:
        return False

    try:
        parsed = datetime.fromisoformat(checked_at.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return False

    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return False

    parsed = parsed.astimezone(timezone.utc)
    age = now - parsed

    return timedelta(0) <= age <= CHECK_MAX_AGE


def _rule_may_intercept_client(rule, inbound_tags, client_name):
    """Conservatively determine whether an earlier rule can catch this client."""
    if not isinstance(rule, dict):
        return True

    rule_tags = rule.get("inboundTag")

    # A rule without inboundTag can apply to any inbound.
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


def _has_effective_client_route(rules, expected_rule, inbound_tags, client_name):
    """Verify that no unexpected earlier rule can intercept the client."""
    matching_positions = [
        index
        for index, rule in enumerate(rules)
        if rule == expected_rule
    ]

    if len(matching_positions) != 1:
        return False

    all_enabled = {key: True for key in RULE_DEFAULTS}
    known_policy_rules = [
        rule for _, rule in build_policy_rules(all_enabled)
    ]

    route_position = matching_positions[0]

    for rule in rules[:route_position]:
        if is_api_route(rule):
            continue

        if rule in known_policy_rules:
            continue

        if _rule_may_intercept_client(rule, inbound_tags, client_name):
            return False

    return True


def _contains_expected(actual, expected):
    """Match required Xray fields while tolerating harmless extra parameters."""
    if isinstance(expected, dict):
        return (
            isinstance(actual, dict)
            and all(
                key in actual and _contains_expected(actual[key], value)
                for key, value in expected.items()
            )
        )
    if isinstance(expected, list):
        return (
            isinstance(actual, list)
            and len(actual) == len(expected)
            and all(
                _contains_expected(actual_item, expected_item)
                for actual_item, expected_item in zip(actual, expected)
            )
        )
    return actual == expected


def _chain_is_healthy(chain_id, chain, registry, config, now):
    if (
        not isinstance(chain_id, str)
        or not CHAIN_ID_RE.fullmatch(chain_id)
    ):
        return False

    if not isinstance(chain, dict):
        return False

    if chain.get("enabled") is not True or chain.get("status") != "active":
        return False

    node_ids = chain.get("node_ids")
    if not isinstance(node_ids, (list, tuple)) or len(node_ids) != 2:
        return False

    nodes = registry.get("nodes")
    if not isinstance(nodes, dict):
        return False

    entry = nodes.get(node_ids[0])
    exit_node = nodes.get(node_ids[1])

    if not isinstance(entry, dict) or not isinstance(exit_node, dict):
        return False

    entry_flag = _country_flag(entry.get("location"))
    exit_flag = _country_flag(exit_node.get("location"))

    if not entry_flag or not exit_flag:
        return False

    credentials = get_cascade_credentials(chain_id)
    if not isinstance(credentials, dict):
        return False

    expected_tag = f"zvertbot-cascade-{chain_id}"

    try:
        expected_outbound = build_cascade_outbound(
            tag=expected_tag,
            address=credentials["address"],
            port=credentials["port"],
            uuid=credentials["uuid"],
            flow=credentials["flow"],
            server_name=credentials["server_name"],
            public_key=credentials["public_key"],
            short_id=credentials["short_id"],
            spider_x=credentials.get("spider_x", ""),
        )
    except (KeyError, TypeError, ValueError):
        return False

    outbounds = config.get("outbounds")
    if not isinstance(outbounds, list):
        return False

    matching_outbounds = [
        item for item in outbounds
        if isinstance(item, dict) and item.get("tag") == expected_tag
    ]

    if len(matching_outbounds) != 1:
        return False

    if not _contains_expected(matching_outbounds[0], expected_outbound):
        return False

    routing = config.get("routing")
    if not isinstance(routing, dict):
        return False

    rules = routing.get("rules")
    if not isinstance(rules, list):
        return False

    try:
        clients = discover_cascade_clients(config)
    except Exception:
        return False

    routed = False

    for client in clients:
        if not isinstance(client, dict):
            continue

        name = client.get("name")
        inbound_tags = client.get("inbound_tags")

        if (
            not isinstance(name, str)
            or not name
            or not isinstance(inbound_tags, list)
            or not inbound_tags
            or not all(isinstance(tag, str) and tag for tag in inbound_tags)
        ):
            continue

        expected_rule = {
            "type": "field",
            "inboundTag": inbound_tags,
            "user": [name],
            "outboundTag": expected_tag,
        }

        if _has_effective_client_route(
            rules,
            expected_rule,
            set(inbound_tags),
            name,
        ):
            routed = True
            break

    if not routed:
        return False

    try:
        check = get_connection_check(chain_id)
    except Exception:
        return False

    if not _check_is_fresh(check, now):
        return False

    return True


def _chain_route(chain, registry):
    """Build a readable route even when the chain is currently disabled."""
    node_ids = chain.get("node_ids") if isinstance(chain, dict) else None
    nodes = registry.get("nodes") if isinstance(registry, dict) else None
    if (
        not isinstance(node_ids, (list, tuple))
        or len(node_ids) != 2
        or not isinstance(nodes, dict)
    ):
        return "🖥 Входящий → 🖥 Выходящий"
    entry = nodes.get(node_ids[0])
    exit_node = nodes.get(node_ids[1])
    if not isinstance(entry, dict) or not isinstance(exit_node, dict):
        return "🖥 Входящий → 🖥 Выходящий"
    entry_flag = _country_flag(entry.get("location")) or "🖥"
    exit_flag = _country_flag(exit_node.get("location")) or "🖥"
    return f"{entry_flag} Входящий → {exit_flag} Выходящий"


def _chain_block(chain_id, chain, registry, config, now):
    if (
        not isinstance(chain_id, str)
        or not CHAIN_ID_RE.fullmatch(chain_id)
        or not isinstance(chain, dict)
    ):
        return None
    route = _chain_route(chain, registry)
    if chain.get("enabled") is not True:
        status = "⚪️"
    elif _chain_is_healthy(chain_id, chain, registry, config, now):
        status = "🟢"
    else:
        status = "🔴"
    return f"{route} {status}"


def get_home_cascade_block():
    """Return a grouped summary of configured cascade chains and their status."""
    try:
        registry = load_registry()
        if not isinstance(registry, dict):
            return None

        chains = registry.get("chains")
        if not isinstance(chains, dict) or not chains:
            return None

        config = config_manager.load_xray_config()
        if not isinstance(config, dict):
            return None

        now = datetime.now(timezone.utc)
        blocks = []
        counts = {"🟢": 0, "🔴": 0, "⚪️": 0}

        for chain_id, chain in chains.items():
            if not isinstance(chain_id, str) or not chain_id:
                continue

            block = _chain_block(chain_id, chain, registry, config, now)
            if block:
                status = block.rsplit(" ", 1)[-1]
                counts[status] += 1
                blocks.append(block)

        if not blocks:
            return None

        summary = ["🔀 VPN-каскады"]
        if counts["🟢"]:
            summary.append(f"🟢 Работают: {counts['🟢']}")
        if counts["🔴"]:
            summary.append(f"🔴 Требуют внимания: {counts['🔴']}")
        if counts["⚪️"]:
            summary.append(f"⚪️ Не активированы: {counts['⚪️']}")

        return "\n".join(summary + [""] + blocks)

    except Exception:
        # Ошибка чтения статуса не должна ломать главное меню.
        return None
