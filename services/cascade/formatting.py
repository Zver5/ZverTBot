"""Shared display formatting for VPN cascade routes."""


def _country_flag(node):
    location = str(node.get("location", "")).strip().upper()
    if len(location) == 2 and location.isascii() and location.isalpha():
        return "".join(chr(127397 + ord(letter)) for letter in location)
    return "🖥"


def format_cascade_route_label(chain, nodes, *, include_icon=True):
    """Return the canonical cascade label used across all admin cards."""
    node_ids = chain.get("node_ids", [])
    if isinstance(node_ids, list) and len(node_ids) >= 2:
        entry = nodes.get(node_ids[0], {})
        exit_node = nodes.get(node_ids[1], {})
        if isinstance(entry, dict) and isinstance(exit_node, dict):
            entry_name = str(entry.get("name") or "").strip()
            exit_name = str(exit_node.get("name") or "").strip()
            if entry_name and exit_name:
                route = (
                    f"{_country_flag(entry)} {entry_name} → "
                    f"{_country_flag(exit_node)} {exit_name}"
                )
            else:
                route = ""
        else:
            route = ""
    else:
        route = ""

    if not route:
        route = str(chain.get("name") or "Каскад без названия").strip()

    return f"🔀 {route}" if include_icon else route


def format_registered_cascade_route(registry, chain_id):
    """Format a cascade route from its registry entry using the canonical label."""
    if not isinstance(registry, dict):
        return "🔀 Каскад"
    chains = registry.get("chains", {})
    nodes = registry.get("nodes", {})
    chain = chains.get(chain_id) if isinstance(chains, dict) else None
    if not isinstance(chain, dict):
        return "🔀 Каскад"
    return format_cascade_route_label(chain, nodes if isinstance(nodes, dict) else {})
