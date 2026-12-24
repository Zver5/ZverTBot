"""Transactional application of server-wide Xray routing policy."""

from services.xray import config_manager
from services.xray.config_transaction import apply_xray_config
from services.xray.routing_manager import (
    RULE_DEFAULTS,
    build_policy_rules,
    build_routing_policy_candidate,
    load_routing_policy,
    mark_policy_applied,
)
from services.xray.routing_rule_registry import (
    load_rule_registry,
    restore_rule_registry,
    sync_owner_rules,
)
from utils.client_operation_lock import client_operation_lock

_GLOBAL_POLICY_OWNER = "global_policy"
_GLOBAL_POLICY_PRIORITY = 20


def _commit_policy_metadata(desired, registry_snapshot):
    """Commit owner metadata and applied state, compensating partial failures."""
    active_policy_rules = [
        rule for _key, rule in build_policy_rules(desired)
    ]
    try:
        sync_owner_rules(
            active_policy_rules,
            _GLOBAL_POLICY_OWNER,
            priority_start=_GLOBAL_POLICY_PRIORITY,
        )
        mark_policy_applied(desired)
    except Exception as error:
        try:
            restore_rule_registry(registry_snapshot)
        except Exception as rollback_error:
            raise RuntimeError(
                "Не удалось согласовать метаданные глобальной политики; "
                f"ошибка фиксации: {error}; ошибка восстановления реестра: "
                f"{rollback_error}"
            ) from error
        raise


@client_operation_lock
def apply_routing_policy():
    """Apply desired global rules and commit owner metadata after Xray is healthy."""
    policy = load_routing_policy()
    desired = dict(policy["desired"])
    original = config_manager.load_xray_config()
    candidate = build_routing_policy_candidate(original, desired)
    registry_snapshot = load_rule_registry()

    if candidate == original:
        _commit_policy_metadata(desired, registry_snapshot)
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
        on_commit=lambda: _commit_policy_metadata(
            desired,
            registry_snapshot,
        ),
    )

    return {
        "changed": result["changed"],
        "backup": result["backup"],
        "message": "Политика маршрутизации применена. Xray перезапущен.",
    }
