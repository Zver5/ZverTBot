"""Transactional application of owner-checked Xray routing rule changes."""

from copy import deepcopy

from services.xray import config_manager
from services.xray.config_transaction import apply_xray_config
from services.xray.routing_rule_registry import (
    plan_rule_removal,
    plan_rule_update,
    unregister_rule,
    update_rule_metadata,
)
from utils.client_operation_lock import client_operation_lock


def _build_candidate(original, planned_rules):
    """Replace only routing.rules, preserving every other config section."""
    routing = original.get("routing", {})
    if not isinstance(routing, dict):
        raise ValueError("Секция routing должна быть объектом")
    candidate = deepcopy(original)
    candidate.setdefault("routing", {})["rules"] = planned_rules
    return candidate


def _apply_owned_plan(original, candidate, *, commit_metadata):
    if not config_manager.validate_xray_config(candidate):
        raise ValueError("Изменение не прошло проверку конфигурации Xray")
    return apply_xray_config(
        candidate,
        expected_config=original,
        require_active=True,
        on_commit=commit_metadata,
    )


@client_operation_lock
def update_owned_routing_rule(rule_id, replacement, *, requester):
    """Update exactly one active rule owned by requester, then commit metadata."""
    original = config_manager.load_xray_config()
    routing = original.get("routing", {})
    if not isinstance(routing, dict):
        raise ValueError("Секция routing должна быть объектом")
    rules = routing.get("rules", [])
    if not isinstance(rules, list):
        raise ValueError("routing.rules должен быть списком")

    plan = plan_rule_update(
        rules,
        rule_id,
        replacement,
        requester=requester,
    )
    candidate = _build_candidate(original, plan["rules"])
    result = _apply_owned_plan(
        original,
        candidate,
        commit_metadata=lambda: update_rule_metadata(rule_id, replacement),
    )
    return {
        "operation": "update",
        "rule_id": rule_id,
        "owner": plan["owner"],
        "index": plan["index"],
        "changed": result["changed"],
        "backup": result["backup"],
    }


@client_operation_lock
def remove_owned_routing_rule(rule_id, *, requester):
    """Remove exactly one active rule owned by requester, then unregister it."""
    original = config_manager.load_xray_config()
    routing = original.get("routing", {})
    if not isinstance(routing, dict):
        raise ValueError("Секция routing должна быть объектом")
    rules = routing.get("rules", [])
    if not isinstance(rules, list):
        raise ValueError("routing.rules должен быть списком")

    plan = plan_rule_removal(
        rules,
        rule_id,
        requester=requester,
    )
    candidate = _build_candidate(original, plan["rules"])
    result = _apply_owned_plan(
        original,
        candidate,
        commit_metadata=lambda: unregister_rule(rule_id),
    )
    return {
        "operation": "remove",
        "rule_id": rule_id,
        "owner": plan["owner"],
        "index": plan["index"],
        "changed": result["changed"],
        "backup": result["backup"],
    }
