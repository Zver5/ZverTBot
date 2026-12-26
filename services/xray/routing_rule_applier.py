"""Transactional application of owner-checked Xray routing rule changes."""

from copy import deepcopy

from services.xray import config_manager
from services.xray.config_transaction import apply_xray_config
from services.xray.routing_manager import (
    RULE_DEFAULTS,
    build_policy_rules,
    client_route_insert_index,
    is_api_route,
)
from services.xray.routing_rule_registry import (
    load_rule_registry,
    plan_rule_removal,
    plan_rule_update,
    restore_rule_registry,
    rule_fingerprint,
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


def _apply_with_registry_rollback(original, candidate, *, commit_metadata):
    """Keep sidecar ownership metadata consistent if its commit partially fails."""
    if not config_manager.validate_xray_config(candidate):
        raise ValueError("Изменение не прошло проверку конфигурации Xray")
    registry_snapshot = load_rule_registry()

    def commit():
        try:
            commit_metadata()
        except Exception as error:
            try:
                restore_rule_registry(registry_snapshot)
            except Exception as rollback_error:
                raise RuntimeError(
                    "Не удалось восстановить реестр routing rules после ошибки "
                    f"фиксации метаданных: {rollback_error}"
                ) from error
            raise

    return apply_xray_config(
        candidate,
        expected_config=original,
        require_active=True,
        on_commit=commit,
    )


def _apply_owned_plan(original, candidate, *, commit_metadata):
    return _apply_with_registry_rollback(
        original, candidate, commit_metadata=commit_metadata
    )


def _validate_rule_references(config, rule):
    """Reject routing rules that point at missing inbounds or egress targets."""
    if not isinstance(rule, dict) or not rule:
        raise ValueError("Правило маршрутизации должно быть непустым объектом")

    routing = config.get("routing", {})
    if not isinstance(routing, dict):
        raise ValueError("Секция routing должна быть объектом")

    has_outbound = "outboundTag" in rule
    has_balancer = "balancerTag" in rule
    if has_outbound == has_balancer:
        raise ValueError(
            "Правило должно содержать ровно один из outboundTag или balancerTag"
        )

    if has_outbound:
        target = rule["outboundTag"]
        if not isinstance(target, str) or not target.strip():
            raise ValueError("outboundTag должен быть непустой строкой")
        if target != target.strip():
            raise ValueError("outboundTag не должен содержать пробелы по краям")
        outbounds = config.get("outbounds", [])
        if not isinstance(outbounds, list):
            raise ValueError("Секция outbounds должна быть списком")
        outbound_tags = {
            item.get("tag")
            for item in outbounds
            if isinstance(item, dict) and isinstance(item.get("tag"), str)
        }
        api = config.get("api")
        api_tag = api.get("tag") if isinstance(api, dict) else None
        if target not in outbound_tags and target != api_tag:
            raise ValueError(f"Правило ссылается на отсутствующий outbound {target!r}")
    else:
        target = rule["balancerTag"]
        if not isinstance(target, str) or not target.strip():
            raise ValueError("balancerTag должен быть непустой строкой")
        if target != target.strip():
            raise ValueError("balancerTag не должен содержать пробелы по краям")
        balancers = routing.get("balancers", [])
        if not isinstance(balancers, list):
            raise ValueError("routing.balancers должен быть списком")
        balancer_tags = {
            item.get("tag")
            for item in balancers
            if isinstance(item, dict) and isinstance(item.get("tag"), str)
        }
        if target not in balancer_tags:
            raise ValueError(
                f"Правило ссылается на отсутствующий balancer {target!r}"
            )

    if "inboundTag" in rule:
        inbound_tags = rule["inboundTag"]
        if isinstance(inbound_tags, str):
            inbound_tags = [inbound_tags]
        if (
            not isinstance(inbound_tags, list)
            or not inbound_tags
            or any(
                not isinstance(tag, str) or not tag.strip()
                for tag in inbound_tags
            )
        ):
            raise ValueError(
                "inboundTag должен быть строкой или непустым списком тегов"
            )
        if any(tag != tag.strip() for tag in inbound_tags):
            raise ValueError(
                "Теги inboundTag не должны содержать пробелы по краям"
            )
        if len(inbound_tags) != len(set(inbound_tags)):
            raise ValueError("inboundTag не должен содержать повторяющиеся теги")
        inbounds = config.get("inbounds", [])
        if not isinstance(inbounds, list):
            raise ValueError("Секция inbounds должна быть списком")
        configured_tags = {
            item.get("tag")
            for item in inbounds
            if isinstance(item, dict) and isinstance(item.get("tag"), str)
        }
        missing = sorted(set(inbound_tags) - configured_tags)
        if missing:
            raise ValueError(
                "Правило ссылается на отсутствующие inbound: "
                + ", ".join(missing)
            )


@client_operation_lock
def add_owned_routing_rule(
    rule, *, requester, priority=100, index=None, expected_config=None
):
    """Insert a new rule and register its owner only after Xray is healthy."""
    from services.xray.routing_rule_registry import register_rule, rule_fingerprint

    fingerprint = rule_fingerprint(rule)
    if not isinstance(requester, str) or not requester.strip():
        raise ValueError("Инициатор операции должен быть указан")
    if requester != requester.strip():
        raise ValueError("Инициатор операции не должен содержать пробелы по краям")
    if type(priority) is not int:
        raise ValueError("Приоритет правила должен быть целым числом")

    original = config_manager.load_xray_config()
    if expected_config is not None and original != expected_config:
        raise ValueError("Конфигурация Xray изменилась после предпросмотра")
    routing = original.get("routing", {})
    if not isinstance(routing, dict):
        raise ValueError("Секция routing должна быть объектом")
    rules = routing.get("rules", [])
    if not isinstance(rules, list) or any(
        not isinstance(item, dict) for item in rules
    ):
        raise ValueError("routing.rules должен быть списком объектов")
    _validate_rule_references(original, rule)
    if any(rule_fingerprint(item) == fingerprint for item in rules):
        raise ValueError("Такое правило уже присутствует в маршрутизации")

    insert_at = len(rules) if index is None else index
    if type(insert_at) is not int or not 0 <= insert_at <= len(rules):
        raise ValueError("Позиция правила должна быть целым индексом списка")

    planned_rules = deepcopy(rules)
    planned_rules.insert(insert_at, deepcopy(rule))
    candidate = _build_candidate(original, planned_rules)
    if not config_manager.validate_xray_config(candidate):
        raise ValueError("Правило не прошло проверку конфигурации Xray")

    registered = {}

    def commit_metadata():
        registered.update(register_rule(rule, requester, priority=priority))

    result = _apply_with_registry_rollback(
        original,
        candidate,
        commit_metadata=commit_metadata,
    )
    return {
        "operation": "add",
        "rule_id": registered["id"],
        "owner": requester,
        "priority": priority,
        "index": insert_at,
        "changed": result["changed"],
        "backup": result["backup"],
    }


@client_operation_lock
def update_owned_routing_rule(
    rule_id, replacement, *, requester, expected_config=None
):
    """Update exactly one active rule owned by requester, then commit metadata."""
    original = config_manager.load_xray_config()
    if expected_config is not None and original != expected_config:
        raise ValueError("Конфигурация Xray изменилась после предпросмотра")
    routing = original.get("routing", {})
    if not isinstance(routing, dict):
        raise ValueError("Секция routing должна быть объектом")
    rules = routing.get("rules", [])
    if not isinstance(rules, list):
        raise ValueError("routing.rules должен быть списком")

    _validate_rule_references(original, replacement)
    plan = plan_rule_update(
        rules,
        rule_id,
        replacement,
        requester=requester,
    )
    replacement_fingerprint = rule_fingerprint(replacement)
    if any(
        index != plan["index"] and rule_fingerprint(item) == replacement_fingerprint
        for index, item in enumerate(rules)
    ):
        raise ValueError("Такое правило уже присутствует в маршрутизации")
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
def remove_owned_routing_rule(rule_id, *, requester, expected_config=None):
    """Remove exactly one active rule owned by requester, then unregister it."""
    original = config_manager.load_xray_config()
    if expected_config is not None and original != expected_config:
        raise ValueError("Конфигурация Xray изменилась после предпросмотра")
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

    
@client_operation_lock
def move_owned_routing_rule(rule_id, new_index, *, requester, expected_config=None):
    """Move one owned rule to an absolute final index without changing metadata."""
    original = config_manager.load_xray_config()
    if expected_config is not None and original != expected_config:
        raise ValueError("Конфигурация Xray изменилась после предпросмотра")
    routing = original.get("routing", {})
    if not isinstance(routing, dict):
        raise ValueError("Секция routing должна быть объектом")
    rules = routing.get("rules", [])
    if not isinstance(rules, list) or any(
        not isinstance(item, dict) for item in rules
    ):
        raise ValueError("routing.rules должен быть списком объектов")
    if type(new_index) is not int or not 0 <= new_index < len(rules):
        raise ValueError("Новая позиция должна быть индексом существующего правила")

    registry_entry = next(
        (
            entry
            for entry in load_rule_registry()["rules"]
            if entry["id"] == rule_id
        ),
        None,
    )
    if (
        registry_entry is not None
        and registry_entry["owner"] == requester == "global_policy"
    ):
        raise ValueError("Правила глобальной политики нельзя перемещать")

    plan = plan_rule_removal(rules, rule_id, requester=requester)
    moved_rule = deepcopy(rules[plan["index"]])
    policy_rules = [
        rule
        for _key, rule in build_policy_rules(
            {key: True for key in RULE_DEFAULTS}
        )
    ]
    if is_api_route(moved_rule) or moved_rule in policy_rules:
        raise ValueError(
            "Служебные правила API и глобальной политики нельзя перемещать"
        )

    planned_rules = deepcopy(plan["rules"])
    planned_rules.insert(new_index, moved_rule)
    minimum_index = client_route_insert_index(planned_rules)
    if new_index < minimum_index:
        raise ValueError(
            "Нельзя переместить правило выше служебного API "
            "или глобальных правил политики"
        )
    if planned_rules == rules:
        return {
            "operation": "move",
            "rule_id": rule_id,
            "owner": plan["owner"],
            "index": new_index,
            "changed": False,
            "backup": None,
        }

    candidate = _build_candidate(original, planned_rules)
    result = _apply_owned_plan(
        original, candidate, commit_metadata=lambda: None
    )
    return {
        "operation": "move",
        "rule_id": rule_id,
        "owner": plan["owner"],
        "index": new_index,
        "changed": result["changed"],
        "backup": result["backup"],
    }
