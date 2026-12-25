"""Transactional lifecycle operations for server-wide Xray balancers."""

from copy import deepcopy

from services.xray import config_manager
from services.xray.config_transaction import apply_xray_config
from utils.client_operation_lock import client_operation_lock


def _routing_parts(config):
    if not isinstance(config, dict):
        raise ValueError("Конфигурация Xray должна быть объектом")
    routing = config.get("routing", {})
    if not isinstance(routing, dict):
        raise ValueError("Секция routing должна быть объектом")
    balancers = routing.get("balancers", [])
    rules = routing.get("rules", [])
    outbounds = config.get("outbounds", [])
    if not isinstance(balancers, list) or any(
        not isinstance(item, dict) for item in balancers
    ):
        raise ValueError("routing.balancers должен быть списком объектов")
    if not isinstance(rules, list) or any(not isinstance(x, dict) for x in rules):
        raise ValueError("routing.rules должен быть списком объектов")
    if not isinstance(outbounds, list) or any(
        not isinstance(item, dict) for item in outbounds
    ):
        raise ValueError("outbounds должен быть списком объектов")
    return routing, balancers, rules, outbounds


def _validate_balancer(config, balancer, *, replacing_tag=None):
    if not isinstance(balancer, dict) or not balancer:
        raise ValueError("Балансировщик должен быть непустым объектом")
    tag = balancer.get("tag")
    if not isinstance(tag, str) or not tag.strip() or tag != tag.strip():
        raise ValueError("tag балансировщика должен быть непустой строкой")
    _routing, balancers, _rules, outbounds = _routing_parts(config)
    tags = [item.get("tag") for item in balancers if item.get("tag") != replacing_tag]
    if tag in tags:
        raise ValueError(f"Балансировщик {tag!r} уже существует")
    selector = balancer.get("selector")
    if not isinstance(selector, list) or not selector:
        raise ValueError("selector должен быть непустым списком")
    if any(
        not isinstance(item, str)
        or not item.strip()
        or item != item.strip()
        for item in selector
    ):
        raise ValueError(
            "Каждый selector должен быть непустой строкой без пробелов по краям"
        )
    outbound_tags = [item.get("tag") for item in outbounds]
    if any(not isinstance(item, str) or not item.strip() for item in outbound_tags):
        raise ValueError("В outbounds обнаружен ресурс без корректного tag")
    for prefix in selector:
        if not any(outbound_tag.startswith(prefix) for outbound_tag in outbound_tags):
            raise ValueError(f"selector {prefix!r} не соответствует ни одному outbound")
    fallback = balancer.get("fallbackTag")
    if fallback is not None:
        if not isinstance(fallback, str) or fallback not in outbound_tags:
            raise ValueError("fallbackTag должен ссылаться на существующий outbound")
    return tag


def _apply(original, candidate, operation, tag):
    if not config_manager.validate_xray_config(candidate):
        raise ValueError("Балансировщик не прошёл проверку конфигурации Xray")
    result = apply_xray_config(
        candidate, expected_config=original, require_active=True
    )
    return {
        "operation": operation,
        "tag": tag,
        "changed": result["changed"],
        "backup": result["backup"],
    }


@client_operation_lock
def add_balancer(balancer, *, expected_config=None):
    original = config_manager.load_xray_config()
    if expected_config is not None and original != expected_config:
        raise ValueError("Конфигурация Xray изменилась после предпросмотра")
    _routing, balancers, _rules, _outbounds = _routing_parts(original)
    tag = _validate_balancer(original, balancer)
    candidate = deepcopy(original)
    candidate.setdefault("routing", {}).setdefault("balancers", []).append(
        deepcopy(balancer)
    )
    return _apply(original, candidate, "add", tag)


@client_operation_lock
def update_balancer(tag, replacement, *, expected_config=None):
    original = config_manager.load_xray_config()
    if expected_config is not None and original != expected_config:
        raise ValueError("Конфигурация Xray изменилась после предпросмотра")
    _routing, balancers, rules, _outbounds = _routing_parts(original)
    matches = [i for i, item in enumerate(balancers) if item.get("tag") == tag]
    if len(matches) != 1:
        raise ValueError("Балансировщик не найден или его tag неоднозначен")
    if not isinstance(replacement, dict) or replacement.get("tag") != tag:
        raise ValueError("Изменение tag балансировщика запрещено")
    _validate_balancer(original, replacement, replacing_tag=tag)
    candidate = deepcopy(original)
    candidate["routing"]["balancers"][matches[0]] = deepcopy(replacement)
    # A replacement must preserve the target identity used by active rules.
    if (
        any(rule.get("balancerTag") == tag for rule in rules)
        and replacement.get("tag") != tag
    ):
        raise ValueError("Балансировщик используется routing rules")
    return _apply(original, candidate, "update", tag)


@client_operation_lock
def remove_balancer(tag, *, expected_config=None):
    original = config_manager.load_xray_config()
    if expected_config is not None and original != expected_config:
        raise ValueError("Конфигурация Xray изменилась после предпросмотра")
    routing, balancers, rules, _outbounds = _routing_parts(original)
    matches = [i for i, item in enumerate(balancers) if item.get("tag") == tag]
    if len(matches) != 1:
        raise ValueError("Балансировщик не найден или его tag неоднозначен")
    references = [
        index for index, rule in enumerate(rules) if rule.get("balancerTag") == tag
    ]
    if references:
        raise ValueError(
            "Удаление заблокировано: балансировщик используется routing rules "
            + ", ".join(str(index) for index in references)
        )
    candidate = deepcopy(original)
    del candidate["routing"]["balancers"][matches[0]]
    return _apply(original, candidate, "remove", tag)
