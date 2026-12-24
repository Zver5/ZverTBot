"""Transactional application of server-wide Xray routing policy."""

from services.xray import config_manager
from services.xray.config_transaction import apply_xray_config
from services.xray.routing_manager import (
    build_routing_policy_candidate,
    load_routing_policy,
    mark_policy_applied,
)
from utils.client_operation_lock import client_operation_lock


@client_operation_lock
def apply_routing_policy():
    """Apply desired global rules and persist applied state after Xray is healthy."""
    policy = load_routing_policy()
    desired = dict(policy["desired"])
    original = config_manager.load_xray_config()
    candidate = build_routing_policy_candidate(original, desired)

    if candidate == original:
        mark_policy_applied(desired)
        return {
            "changed": False,
            "backup": None,
            "message": "Политика уже применена.",
        }

    if not config_manager.validate_xray_config(candidate):
        raise ValueError("Политика маршрутизации не прошла проверку Xray")

    result = apply_xray_config(
        candidate,
        expected_config=original,
        require_active=True,
        after_restart=lambda: mark_policy_applied(desired),
    )

    return {
        "changed": result["changed"],
        "backup": result["backup"],
        "message": "Политика маршрутизации применена. Xray перезапущен.",
    }
