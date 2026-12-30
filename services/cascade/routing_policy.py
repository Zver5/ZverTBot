"""Backward-compatible public imports for the Xray-wide routing manager."""

from services.xray.routing_manager import (
    ROUTING_POLICY_PATH,
    RULE_DEFAULTS,
    RULE_LABELS,
    build_policy_rules,
    build_routing_policy_candidate,
    client_route_insert_index,
    ensure_vless_inbound_tags,
    is_api_route,
    is_local_fallback_rule,
    load_routing_policy,
    mark_policy_applied,
    restore_routing_policy,
    set_desired_rule,
)

__all__ = [
    "ROUTING_POLICY_PATH",
    "RULE_DEFAULTS",
    "RULE_LABELS",
    "build_policy_rules",
    "build_routing_policy_candidate",
    "client_route_insert_index",
    "ensure_vless_inbound_tags",
    "is_api_route",
    "is_local_fallback_rule",
    "load_routing_policy",
    "mark_policy_applied",
    "restore_routing_policy",
    "set_desired_rule",
]
