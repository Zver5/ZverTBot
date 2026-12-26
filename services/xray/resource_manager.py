"""Server-wide transactional lifecycle operations for Xray inbounds/outbounds.

These operations are intentionally independent from cascade ownership and UI.
They plan changes against the full server config, then delegate persistence and
service recovery to the shared Xray transaction.
"""

from copy import deepcopy

from services.xray import config_manager, firewall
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


def _assert_resource_is_user_managed(config, section, tag):
    """Keep system and cascade-owned resources out of the generic CRUD API."""
    if not isinstance(tag, str) or not tag.strip():
        raise ValueError("Тег ресурса должен быть непустой строкой")
    if section == "inbounds":
        api = config.get("api")
        if "api" in config and not isinstance(api, dict):
            raise ValueError("Секция api должна быть объектом")
        api_tag = api.get("tag") if isinstance(api, dict) else None
        inbounds = config.get("inbounds", [])
        if not isinstance(inbounds, list):
            raise ValueError("Секция inbounds должна быть списком")
        matches = [
            item for item in inbounds
            if isinstance(item, dict) and item.get("tag") == tag
        ]
        if tag == api_tag or any(
            item.get("tag") == "api" and item.get("protocol") == "dokodemo-door"
            for item in matches
        ):
            raise ValueError(
                "Служебный API нельзя изменять или удалять "
                "через общий менеджер ресурсов"
            )
        return

    if tag in {"direct", "block"}:
        raise ValueError(
            "Системный выход нельзя изменять или удалять через общий менеджер ресурсов"
        )
    if tag.startswith("zvertbot-cascade-"):
        raise ValueError(
            "Каскадным подключением нужно управлять в разделе каскадов"
        )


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


def _listen_addresses_overlap(left, right):
    """Return whether two Xray listen addresses may bind the same socket.

    Treat IPv4/IPv6 wildcards conservatively: an IPv6 wildcard may also accept
    IPv4-mapped traffic depending on the host's IPV6_V6ONLY setting.
    """
    import ipaddress

    def normalize(value):
        if value is None or value == "":
            return "0.0.0.0"
        if not isinstance(value, str):
            raise ValueError("listen inbound должен быть строкой")
        value = value.strip()
        if not value:
            return "0.0.0.0"
        if value.startswith("[") and value.endswith("]"):
            value = value[1:-1]
        try:
            return str(ipaddress.ip_address(value))
        except ValueError:
            return value.casefold()

    left = normalize(left)
    right = normalize(right)
    if left == right:
        return True
    if left == "::" or right == "::":
        return True
    if left == "0.0.0.0":
        try:
            return ipaddress.ip_address(right).version == 4
        except ValueError:
            return True
    if right == "0.0.0.0":
        try:
            return ipaddress.ip_address(left).version == 4
        except ValueError:
            return True
    try:
        left_ip = ipaddress.ip_address(left)
        right_ip = ipaddress.ip_address(right)
    except ValueError:
        return False
    return left_ip.version == right_ip.version and left_ip == right_ip


def find_inbound_port_conflict(config, inbound, *, exclude_tag=None):
    """Return the first inbound conflicting with the candidate TCP/UDP port."""
    port = inbound.get("port")
    if port is None:
        return None
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError("Порт inbound должен быть целым числом от 1 до 65535")
    listen = inbound.get("listen", "0.0.0.0")
    for existing in config.get("inbounds", []):
        if not isinstance(existing, dict) or existing.get("tag") == exclude_tag:
            continue
        existing_port = existing.get("port")
        if (
            isinstance(existing_port, bool)
            or not isinstance(existing_port, int)
            or existing_port != port
        ):
            continue
        if _listen_addresses_overlap(listen, existing.get("listen", "0.0.0.0")):
            return existing
    return None


def _build_add_candidate(config, section, resource):
    tag, entries = _validate_resource(config, section, resource)
    if section == "inbounds":
        api = config.get("api")
        api_tag = api.get("tag") if isinstance(api, dict) else None
        if tag == api_tag or (
            tag == "api" and resource.get("protocol") == "dokodemo-door"
        ):
            raise ValueError("Тег зарезервирован служебным API")
    elif tag in {"direct", "block"} or tag.startswith("zvertbot-cascade-"):
        raise ValueError("Этот tag зарезервирован системным ресурсом или каскадом")
    _ensure_reverse_tag_available(config, section, tag)
    if any(isinstance(item, dict) and item.get("tag") == tag for item in entries):
        raise ValueError(f"Ресурс {section} с тегом {tag!r} уже существует")
    if section == "inbounds":
        conflict = find_inbound_port_conflict(config, resource)
        if conflict is not None:
            raise ValueError(
                f"Порт {resource['port']} уже занят inbound "
                f"{conflict.get('tag', '<без tag>')} "
                f"(listen={conflict.get('listen', '0.0.0.0')})"
            )
    _ensure_no_dormant_dependencies(config, section, tag)

    candidate = deepcopy(config)
    candidate.setdefault(section, []).append(deepcopy(resource))
    return candidate, tag


def _build_update_candidate(config, section, tag, replacement):
    if not isinstance(tag, str) or not tag.strip():
        raise ValueError("Тег ресурса должен быть непустой строкой")
    if tag != tag.strip():
        raise ValueError("Тег ресурса не должен содержать пробелы по краям")
    _assert_resource_is_user_managed(config, section, tag)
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

    if section == "inbounds":
        conflict = find_inbound_port_conflict(
            config, replacement, exclude_tag=tag
        )
        if conflict is not None:
            raise ValueError(
                f"Порт {replacement['port']} уже занят inbound "
                f"{conflict.get('tag', '<без tag>')} "
                f"(listen={conflict.get('listen', '0.0.0.0')})"
            )

    candidate = deepcopy(config)
    candidate[section][matches[0]] = deepcopy(replacement)
    return candidate, tag


def _vless_inbound_ports(config):
    """Return configured VLESS TCP ports managed by the Xray firewall adapter."""
    inbounds = config.get("inbounds", [])
    if not isinstance(inbounds, list):
        raise ValueError("Секция inbounds должна быть списком")

    ports = set()
    for inbound in inbounds:
        if not isinstance(inbound, dict) or inbound.get("protocol") != "vless":
            continue
        port = inbound.get("port")
        if port is None:
            continue
        if (
            isinstance(port, bool)
            or not isinstance(port, int)
            or not 1 <= port <= 65535
        ):
            raise ValueError(
                "Порт VLESS inbound должен быть целым числом от 1 до 65535"
            )
        # Несколько VLESS inbound могут законно слушать один TCP-порт
        # на разных адресах. Для firewall достаточно уникального набора портов.
        ports.add(port)
    return ports


def _apply_candidate(candidate, original, operation, section, tag, report=None):
    if not config_manager.validate_xray_config(candidate):
        raise ValueError("Изменение не прошло проверку конфигурации Xray")

    firewall_transaction = None
    if section == "inbounds":
        old_ports = _vless_inbound_ports(original)
        new_ports = _vless_inbound_ports(candidate)
        if old_ports != new_ports:
            firewall_transaction = firewall.prepare_xray_ports_change(
                old_ports, new_ports
            )

    def commit_firewall():
        if firewall_transaction is not None:
            firewall_transaction.commit()

    try:
        result = apply_xray_config(
            candidate,
            expected_config=original,
            require_active=True,
            on_commit=commit_firewall if firewall_transaction is not None else None,
        )
    except Exception:
        if firewall_transaction is not None and not firewall_transaction.finished:
            firewall_transaction.rollback()
        raise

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


def ensure_vless_inbound_removable(config, tag):
    """Prevent removal of the final VLESS entry point on the server."""
    inbounds = config.get("inbounds", [])
    matches = [
        item for item in inbounds
        if isinstance(item, dict) and item.get("tag") == tag
    ]
    if len(matches) != 1:
        raise ValueError("Ресурс не найден или tag неоднозначен")
    if matches[0].get("protocol") != "vless":
        return
    vless_count = sum(
        1 for item in inbounds
        if isinstance(item, dict) and item.get("protocol") == "vless"
    )
    if vless_count <= 1:
        raise ValueError(
            "Нельзя удалить последнее входящее подключение VLESS. "
            "Это единственный VLESS-вход сервера, через который создаются "
            "VPN-подключения. Сначала создайте и проверьте другой VLESS inbound, "
            "затем удалите этот."
        )


@client_operation_lock
def remove_inbound(tag, expected_config=None):
    """Remove one inbound and prune only its own inboundTag references."""
    original = config_manager.load_xray_config()
    if expected_config is not None and original != expected_config:
        raise ValueError(
            "Конфигурация Xray изменилась после предпросмотра; "
            "повторите проверку зависимостей"
        )
    _assert_resource_is_user_managed(original, "inbounds", tag)
    ensure_vless_inbound_removable(original, tag)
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
    _assert_resource_is_user_managed(original, "outbounds", tag)
    candidate, report = build_outbound_removal_candidate(original, tag)
    return _apply_candidate(
        candidate, original, "remove", "outbounds", tag, report
    )
