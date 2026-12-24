"""Conservative status display for an active VPN cascade."""

import re
from datetime import datetime, timedelta, timezone

from services.cascade.config_builder import build_cascade_outbound
from services.cascade.connection_status import get_connection_check
from services.cascade.credentials import get_cascade_credentials
from services.cascade.location import format_cascade_location
from services.cascade.repository import load_registry
from services.cascade.routing import inspect_client_route
from services.xray.client_routing import (
    discover_vless_clients as discover_cascade_clients,
)
from services.xray import config_manager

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

        try:
            route_state = inspect_client_route(config, chain_id, name, client)
        except (TypeError, ValueError):
            continue

        if route_state["effective"]:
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
    """Build a readable route using the configured node names."""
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
    entry_name = str(entry.get("name") or "Входящий")
    exit_name = str(exit_node.get("name") or "Выходящий")
    return f"{entry_flag} {entry_name} → {exit_flag} {exit_name}"



def _chain_block(chain_id, chain, registry, config, now):
    if (
        not isinstance(chain_id, str)
        or not CHAIN_ID_RE.fullmatch(chain_id)
        or not isinstance(chain, dict)
    ):
        return None

    route = _chain_route(chain, registry)
    if chain.get("enabled") is not True:
        status = "⚪ Не используется"
    elif _chain_is_healthy(chain_id, chain, registry, config, now):
        status = "✅ Работает"
    else:
        status = "⚠️ Требует внимания"
    return route, status


def _active_count_label(count):
    last_two = count % 100
    last_digit = count % 10
    if last_digit == 1 and not 11 <= last_two <= 14:
        return f"{count} активен"
    if 2 <= last_digit <= 4 and not 12 <= last_two <= 14:
        return f"{count} активны"
    return f"{count} активных"



def get_home_cascade_block():
    """Return a compact cascade summary for the administrator home screen."""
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
        active_count = 0

        for chain_id, chain in chains.items():
            if not isinstance(chain_id, str) or not chain_id:
                continue
            block = _chain_block(chain_id, chain, registry, config, now)
            if block:
                route, status = block
                if status == "✅ Работает":
                    active_count += 1
                blocks.append(f"{route} {status}")

        if not blocks:
            return None

        heading = f"🔀 Каскады · {_active_count_label(active_count)}"
        return "\n".join([heading, *blocks])

    except Exception:
        # Ошибка чтения статуса не должна ломать главное меню.
        return None
