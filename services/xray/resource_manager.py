"""Server-wide transactional lifecycle operations for Xray inbounds/outbounds.

These operations are intentionally independent from cascade ownership and UI.
They plan changes against the full server config, then delegate persistence and
service recovery to the shared Xray transaction.
"""

from copy import deepcopy

from services.xray import config_manager
from services.xray.config_transaction import apply_xray_config
from services.xray.dependencies import (
    build_inbound_removal_candidate,
    build_outbound_removal_candidate,
    inspect_inbound_dependencies,
    inspect_outbound_dependencies,
)
from utils.client_operation_lock import client_operation_lock


def _validate_resource(config, section, resource):
    if not isinstance(config, dict):
        raise ValueError("Конфигурация Xray должна быть объектом")
    if section not in {"inbounds", "outbounds"}:
        raise ValueError("Неизвестный тип ресурса Xray")
    if not isinstance(resource, dict):
        raise ValueError("Ресурс Xray должен быть объектом")

    tag = resource.get("tag")
    if not isinstance(tag, str) or not tag.strip():
        raise ValueError("Для управления ресурс должен иметь непустой tag")
    if tag != tag.strip():
        raise ValueError("Тег ресурса не должен содержать пробелы по краям")

    entries = config.get(section, [])
    if not isinstance(entries, list):
        raise ValueError(f"Секция {section} должна быть списком")
    return tag, entries


def _ensure_reverse_tag_available(config, section, tag):
    if section == "inbounds":
        report = inspect_inbound_dependencies(config, tag)
        if report["reverse_bridges"]:
            raise ValueError(
                "Тег inbound уже используется reverse bridge"
            )
    else:
        report = inspect_outbound_dependencies(config, tag)
        if report["reverse_portals"]:
            raise ValueError(
                "Тег outbound уже используется reverse portal"
            )
        if report["api_outbound"]:
            raise ValueError(
                "Тег outbound зарезервирован секцией api"
            )


def _ensure_no_dormant_dependencies(config, section, tag):
    """Do not activate previously dangling references as a side effect of add."""
    if section == "inbounds":
        report = inspect_inbound_dependencies(config, tag)
        if report["routing_rules"]:
            raise ValueError(
                "Добавление inbound активирует существующие routing rules "
                "с этим inboundTag; сначала проверьте и согласуйте маршруты"
            )
        return

    report = inspect_outbound_dependencies(config, tag)
    dependency_keys = (
        "direct_rules",
        "balancers",
        "balancer_rules",
        "balancer_fallbacks",
        "proxy_settings",
        "observatories",
    )
    if any(report[key] for key in dependency_keys):
        raise ValueError(
            "Добавление outbound активирует существующие routing/selector/"
            "observatory зависимости; сначала проверьте и согласуйте маршруты"
        )


def _build_add_candidate(config, section, resource):
    tag, entries = _validate_resource(config, section, resource)
    _ensure_reverse_tag_available(config, section, tag)
    if any(isinstance(item, dict) and item.get("tag") == tag for item in entries):
        raise ValueError(f"Ресурс {section} с тегом {tag!r} уже существует")
    _ensure_no_dormant_dependencies(config, section, tag)

    candidate = deepcopy(config)
    candidate.setdefault(section, []).append(deepcopy(resource))
    return candidate, tag


def _build_update_candidate(config, section, tag, replacement):
    if not isinstance(tag, str) or not tag.strip():
        raise ValueError("Тег ресурса должен быть непустой строкой")
    if tag != tag.strip():
        raise ValueError("Тег ресурса не должен содержать пробелы по краям")
    replacement_tag, entries = _validate_resource(config, section, replacement)
    # Updates must not silently operate on an already ambiguous server inventory.
    seen_tags = set()
    for item in entries:
        if not isinstance(item, dict):
            continue
        existing_tag = item.get("tag")
        if existing_tag is None:
            continue
        if not isinstance(existing_tag, str) or not existing_tag.strip():
            raise ValueError(f"Некорректный tag в секции {section}")
        if existing_tag != existing_tag.strip():
            raise ValueError("Тег ресурса не должен содержать пробелы по краям")
        if existing_tag in seen_tags:
            raise ValueError(f"Дублирующийся тег ресурса {section}: {existing_tag!r}")
        seen_tags.add(existing_tag)

    if section == "outbounds":
        dependencies = inspect_outbound_dependencies(config, tag)
        if dependencies["api_outbound"]:
            raise ValueError("Тег outbound зарезервирован секцией api")

    if replacement_tag != tag:
        raise ValueError(
            "Изменение tag через update запрещено: сначала перенесите зависимости"
        )

    matches = [
        index
        for index, item in enumerate(entries)
        if isinstance(item, dict) and item.get("tag") == tag
    ]
    if len(matches) != 1:
        raise ValueError("Ресурс не найден или тег используется неоднозначно")

    candidate = deepcopy(config)
    candidate[section][matches[0]] = deepcopy(replacement)
    return candidate, tag


def _apply_candidate(candidate, original, operation, section, tag, report=None):
    if not config_manager.validate_xray_config(candidate):
        raise ValueError("Изменение не прошло проверку конфигурации Xray")

    result = apply_xray_config(
        candidate,
        expected_config=original,
        require_active=True,
    )
    return {
        "operation": operation,
        "resource_type": section.removesuffix("s"),
        "tag": tag,
        "changed": result["changed"],
        "backup": result["backup"],
        "dependencies": report,
    }


@client_operation_lock
def add_inbound(inbound, expected_config=None):
    """Add one tagged inbound without changing existing server resources."""
    original = config_manager.load_xray_config()
    if expected_config is not None and original != expected_config:
        raise ValueError(
            "Конфигурация Xray изменилась после предпросмотра; повторите операцию"
        )
    candidate, tag = _build_add_candidate(original, "inbounds", inbound)
    return _apply_candidate(candidate, original, "add", "inbounds", tag)


@client_operation_lock
def update_inbound(tag, replacement, expected_config=None):
    """Replace one inbound while preserving its stable routing tag."""
    original = config_manager.load_xray_config()
    if expected_config is not None and original != expected_config:
        raise ValueError(
            "Конфигурация Xray изменилась после предпросмотра; повторите операцию"
        )
    candidate, tag = _build_update_candidate(
        original, "inbounds", tag, replacement
    )
    return _apply_candidate(candidate, original, "update", "inbounds", tag)


@client_operation_lock
def remove_inbound(tag, expected_config=None):
    """Remove one inbound and prune only its own inboundTag references."""
    original = config_manager.load_xray_config()
    if expected_config is not None and original != expected_config:
        raise ValueError(
            "Конфигурация Xray изменилась после предпросмотра; "
            "повторите проверку зависимостей"
        )
    candidate, report = build_inbound_removal_candidate(original, tag)
    return _apply_candidate(
        candidate, original, "remove", "inbounds", tag, report
    )


@client_operation_lock
def add_outbound(outbound, expected_config=None):
    """Add one tagged outbound without changing existing server resources."""
    original = config_manager.load_xray_config()
    if expected_config is not None and original != expected_config:
        raise ValueError(
            "Конфигурация Xray изменилась после предпросмотра; повторите операцию"
        )
    candidate, tag = _build_add_candidate(original, "outbounds", outbound)
    return _apply_candidate(candidate, original, "add", "outbounds", tag)


@client_operation_lock
def update_outbound(tag, replacement, expected_config=None):
    """Replace one outbound while preserving its stable routing tag."""
    original = config_manager.load_xray_config()
    if expected_config is not None and original != expected_config:
        raise ValueError(
            "Конфигурация Xray изменилась после предпросмотра; повторите операцию"
        )
    candidate, tag = _build_update_candidate(
        original, "outbounds", tag, replacement
    )
    return _apply_candidate(candidate, original, "update", "outbounds", tag)


@client_operation_lock
def remove_outbound(tag, expected_config=None):
    """Remove one outbound and safely clean its supported Xray dependencies."""
    original = config_manager.load_xray_config()
    if expected_config is not None and original != expected_config:
        raise ValueError(
            "Конфигурация Xray изменилась после предпросмотра; "
            "повторите проверку зависимостей"
        )
    candidate, report = build_outbound_removal_candidate(original, tag)
    return _apply_candidate(
        candidate, original, "remove", "outbounds", tag, report
    )
