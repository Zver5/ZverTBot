"""Transactional application of a cascade VLESS outbound."""

import re
from copy import deepcopy
from pathlib import Path

from services.cascade.config_builder import build_cascade_outbound
from services.cascade.connection_status import delete_connection_check
from services.xray import config_manager
from services.xray.config_backup import create_config_backup
from utils.atomic import atomic_write
from utils.client_operation_lock import client_operation_lock
from utils.service_control import get_service_state, restart_service


def build_cascade_candidate(
    config: dict,
    connection: dict,
    chain_id: str,
) -> tuple[dict, str]:
    if not isinstance(config, dict):
        raise ValueError("Некорректная конфигурация Xray")

    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}", str(chain_id)):
        raise ValueError("Некорректный ID каскада")

    tag = f"zvertbot-cascade-{chain_id}"

    outbounds = config.get("outbounds")
    if outbounds is None:
        outbounds = []
    if not isinstance(outbounds, list):
        raise ValueError("Секция outbounds должна быть списком")

    if any(isinstance(item, dict) and item.get("tag") == tag for item in outbounds):
        raise ValueError("Исходящее подключение этого каскада уже существует")

    outbound = build_cascade_outbound(
        tag=tag,
        address=connection["address"],
        port=connection["port"],
        uuid=connection["uuid"],
        flow=connection["flow"],
        server_name=connection["server_name"],
        public_key=connection["public_key"],
        short_id=connection["short_id"],
        spider_x=connection.get("spider_x", ""),
    )

    candidate = deepcopy(config)
    candidate.setdefault("outbounds", []).append(outbound)

    return candidate, tag


def _validate_candidate_delta(candidate: dict, expected_config: dict) -> None:
    if not isinstance(candidate, dict) or not isinstance(expected_config, dict):
        raise ValueError("Некорректная конфигурация candidate")

    expected = deepcopy(expected_config)
    expected_outbounds = expected.get("outbounds")
    if expected_outbounds is None:
        expected_outbounds = []
        expected["outbounds"] = expected_outbounds

    candidate_outbounds = candidate.get("outbounds")
    if not isinstance(expected_outbounds, list):
        raise ValueError("Исходная секция outbounds должна быть списком")
    if not isinstance(candidate_outbounds, list):
        raise ValueError("Candidate outbounds должен быть списком")
    if len(candidate_outbounds) != len(expected_outbounds) + 1:
        raise ValueError("Candidate должен добавлять ровно один outbound")

    added = candidate_outbounds[-1]
    if (
        not isinstance(added, dict)
        or not isinstance(added.get("tag"), str)
        or not added["tag"].startswith("zvertbot-cascade-")
    ):
        raise ValueError("Добавляемый outbound не является каскадным")

    expected_outbounds.append(added)
    if candidate != expected:
        raise ValueError(
            "Candidate содержит изменения за пределами нового каскадного outbound"
        )


def _create_backup(path: Path) -> Path:
    return create_config_backup(path)


@client_operation_lock
def apply_cascade_candidate(candidate: dict, expected_config: dict) -> str:
    path = config_manager.XRAY_CONF

    if not path.is_file():
        raise FileNotFoundError(f"Конфигурация Xray не найдена: {path}")

    current_config = config_manager.load_xray_config()
    if current_config != expected_config:
        raise RuntimeError(
            "Конфигурация Xray изменилась после подготовки каскада. "
            "Повторите операцию с актуальной конфигурацией."
        )

    _validate_candidate_delta(candidate, expected_config)

    if not config_manager.validate_xray_config(candidate):
        raise ValueError("Candidate каскада не прошёл проверку Xray")

    backup = _create_backup(path)

    try:
        config_manager.save_xray_config(candidate)
    except Exception as original_error:
        try:
            original_content = backup.read_text(encoding="utf-8")
            atomic_write(path, original_content)
        except Exception as rollback_error:
            raise RuntimeError(
                f"Ошибка применения каскада: {original_error}; "
                f"ошибка восстановления: {rollback_error}; "
                f"резервная копия: {backup}"
            ) from original_error
        raise

    return str(backup)


def _is_managed_cascade_outbound(outbound: dict, expected_tag: str) -> bool:
    """Validate the exact VLESS Reality outbound schema managed by ZverTBot."""
    import re

    if not isinstance(outbound, dict):
        return False
    if set(outbound) != {"tag", "protocol", "settings", "streamSettings"}:
        return False
    if outbound.get("tag") != expected_tag:
        return False
    if outbound.get("protocol") != "vless":
        return False

    settings = outbound.get("settings")
    if not isinstance(settings, dict) or set(settings) != {"vnext"}:
        return False

    servers = settings.get("vnext")
    if not isinstance(servers, list) or len(servers) != 1:
        return False

    server = servers[0]
    if not isinstance(server, dict):
        return False
    if set(server) != {"address", "port", "users"}:
        return False

    address = server.get("address")
    port = server.get("port")
    if (
        not isinstance(address, str)
        or not address
        or any(char.isspace() for char in address)
    ):
        return False
    if isinstance(port, bool) or not isinstance(port, int):
        return False
    if not 1 <= port <= 65535:
        return False

    users = server.get("users")
    if not isinstance(users, list) or len(users) != 1:
        return False

    user = users[0]
    if not isinstance(user, dict):
        return False
    if set(user) not in (
        {"id", "encryption"},
        {"id", "encryption", "flow"},
    ):
        return False

    uuid_pattern = (
        r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-"
        r"[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
    )
    if not isinstance(user.get("id"), str):
        return False
    if not re.fullmatch(uuid_pattern, user["id"]):
        return False
    if user.get("encryption") != "none":
        return False
    if "flow" in user and user["flow"] != "xtls-rprx-vision":
        return False

    stream = outbound.get("streamSettings")
    if not isinstance(stream, dict):
        return False
    if set(stream) != {"network", "security", "realitySettings"}:
        return False
    if stream.get("network") != "tcp":
        return False
    if stream.get("security") != "reality":
        return False

    reality = stream.get("realitySettings")
    if not isinstance(reality, dict):
        return False
    if set(reality) not in (
        {"serverName", "fingerprint", "publicKey", "shortId"},
        {"serverName", "fingerprint", "publicKey", "shortId", "spiderX"},
    ):
        return False

    server_name = reality.get("serverName")
    public_key = reality.get("publicKey")
    short_id = reality.get("shortId")

    if (
        not isinstance(server_name, str)
        or not server_name
        or any(char.isspace() for char in server_name)
    ):
        return False
    if reality.get("fingerprint") != "chrome":
        return False
    if (
        not isinstance(public_key, str)
        or not public_key
        or any(char.isspace() for char in public_key)
    ):
        return False
    if (
        not isinstance(short_id, str)
        or len(short_id) > 16
        or not re.fullmatch(r"[0-9a-fA-F]+", short_id)
    ):
        return False
    if "spiderX" in reality and (
        not isinstance(reality["spiderX"], str)
        or not reality["spiderX"].startswith("/")
        or len(reality["spiderX"]) > 256
        or any(ord(char) < 32 or char.isspace() for char in reality["spiderX"])
    ):
        return False

    return True


def build_cascade_replacement_candidate(config: dict, connection: dict, chain_id: str):
    """Replace exactly one ZverTBot-managed outbound, preserving its routing tag."""
    if not isinstance(config, dict):
        raise ValueError("Некорректная конфигурация Xray")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}", str(chain_id)):
        raise ValueError("Некорректный ID каскада")
    tag = f"zvertbot-cascade-{chain_id}"
    outbounds = config.get("outbounds")
    if not isinstance(outbounds, list):
        raise ValueError("Секция outbounds должна быть списком")
    matches = [
        index
        for index, item in enumerate(outbounds)
        if isinstance(item, dict) and item.get("tag") == tag
    ]
    if len(matches) != 1:
        raise ValueError(
            "Для обновления должен существовать ровно один outbound этой цепочки"
        )
    if not _is_managed_cascade_outbound(config["outbounds"][matches[0]], tag):
        raise ValueError(
            "Исходящее подключение цепочки не соответствует управляемому VLESS Reality"
        )

    replacement = build_cascade_outbound(
        tag=tag,
        address=connection["address"],
        port=connection["port"],
        uuid=connection["uuid"],
        flow=connection["flow"],
        server_name=connection["server_name"],
        public_key=connection["public_key"],
        short_id=connection["short_id"],
        spider_x=connection.get("spider_x", ""),
    )
    candidate = deepcopy(config)
    candidate["outbounds"][matches[0]] = replacement
    return candidate, tag


def _is_managed_cascade_route_rule(rule: dict, outbound_tag: str) -> bool:
    """Recognize only the exact client rule emitted by the cascade manager."""
    return (
        isinstance(rule, dict)
        and set(rule) == {"type", "inboundTag", "user", "outboundTag"}
        and rule.get("type") == "field"
        and rule.get("outboundTag") == outbound_tag
        and isinstance(rule.get("inboundTag"), list)
        and bool(rule["inboundTag"])
        and all(isinstance(item, str) and item for item in rule["inboundTag"])
        and isinstance(rule.get("user"), list)
        and len(rule["user"]) == 1
        and isinstance(rule["user"][0], str)
        and bool(rule["user"][0])
    )


def build_cascade_removal_candidate(config: dict, chain_id: str):
    """Remove a managed outbound and its exact cascade-owned client rules."""
    if not isinstance(config, dict):
        raise ValueError("Некорректная конфигурация Xray")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}", str(chain_id)):
        raise ValueError("Некорректный ID каскада")
    tag = f"zvertbot-cascade-{chain_id}"
    outbounds = config.get("outbounds")
    if not isinstance(outbounds, list):
        raise ValueError("Секция outbounds должна быть списком")
    matches = [
        index
        for index, item in enumerate(outbounds)
        if isinstance(item, dict) and item.get("tag") == tag
    ]
    if len(matches) != 1:
        raise ValueError("Исходящее подключение цепочки не найдено или неоднозначно")

    outbound = config["outbounds"][matches[0]]
    if not isinstance(outbound, dict) or outbound.get("protocol") != "vless":
        raise ValueError("Управляемый outbound не является VLESS-подключением")

    routing = config.get("routing", {})
    if not isinstance(routing, dict):
        raise ValueError("Секция routing должна быть объектом")
    rules = routing.get("rules", [])
    if not isinstance(rules, list):
        raise ValueError("routing.rules должен быть списком")
    balancers = routing.get("balancers", [])
    if not isinstance(balancers, list):
        raise ValueError("routing.balancers должен быть списком")

    matching_balancers = {
        item.get("tag")
        for item in balancers
        if isinstance(item, dict)
        and isinstance(item.get("selector"), list)
        and any(
            isinstance(selector, str)
            and (selector == tag or tag.startswith(selector))
            for selector in item["selector"]
        )
    }
    if any(
        isinstance(rule, dict) and rule.get("balancerTag") in matching_balancers
        for rule in rules
    ):
        raise ValueError(
            "Outbound используется балансировщиком. "
            "Нельзя безопасно удалить его автоматически."
        )

    references = [
        rule
        for rule in rules
        if isinstance(rule, dict) and rule.get("outboundTag") == tag
    ]
    unmanaged = [
        rule for rule in references if not _is_managed_cascade_route_rule(rule, tag)
    ]
    if unmanaged:
        raise ValueError(
            "Outbound используется сторонним или нестандартным правилом Xray. "
            "Автоматическое удаление такой зависимости небезопасно."
        )

    candidate = deepcopy(config)
    candidate["outbounds"].pop(matches[0])
    if references:
        candidate["routing"]["rules"] = [
            rule for rule in rules if rule not in references
        ]
    return candidate, tag


def _validate_managed_outbound_delta(candidate, original, operation, chain_id):
    if not isinstance(candidate, dict) or not isinstance(original, dict):
        raise ValueError("Некорректная конфигурация candidate")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}", str(chain_id)):
        raise ValueError("Некорректный ID каскада")
    tag = f"zvertbot-cascade-{chain_id}"
    expected = deepcopy(original)
    old, new = expected.get("outbounds"), candidate.get("outbounds")
    if not isinstance(old, list) or not isinstance(new, list):
        raise ValueError("Секция outbounds должна быть списком")
    indexes = [
        index
        for index, item in enumerate(old)
        if isinstance(item, dict) and item.get("tag") == tag
    ]
    if len(indexes) != 1:
        raise ValueError("Исходный outbound цепочки отсутствует или неоднозначен")
    index = indexes[0]
    if operation == "replace":
        if len(new) != len(old):
            raise ValueError("Обновление должно заменить ровно один outbound")
        replacement = new[index]
        if not isinstance(replacement, dict) or replacement.get("tag") != tag:
            raise ValueError("Новый outbound не совпадает с тегом цепочки")
        expected["outbounds"][index] = replacement
    elif operation == "remove":
        if len(new) != len(old) - 1:
            raise ValueError("Удаление должно убрать ровно один outbound")
        expected["outbounds"].pop(index)
        if "routing" in expected:
            expected_routing = expected["routing"]
            if not isinstance(expected_routing, dict):
                raise ValueError("Секция routing должна быть объектом")
            if "rules" in expected_routing:
                expected_rules = expected_routing["rules"]
                if not isinstance(expected_rules, list):
                    raise ValueError("routing.rules должен быть списком")
                expected_routing["rules"] = [
                    rule
                    for rule in expected_rules
                    if not _is_managed_cascade_route_rule(rule, tag)
                ]
    else:
        raise ValueError("Неизвестная операция с outbound")
    if candidate != expected:
        raise ValueError(
            "Candidate содержит изменения за пределами каскадного outbound"
        )
    if operation == "remove":
        routing = candidate.get("routing", {})
        rules = routing.get("rules", []) if isinstance(routing, dict) else []
        if any(
            isinstance(rule, dict) and rule.get("outboundTag") == tag for rule in rules
        ):
            raise ValueError("Нельзя удалить outbound, на который ссылается routing")
        balancers = routing.get("balancers", [])
        if isinstance(balancers, list):
            used_balancers = {
                item.get("tag")
                for item in balancers
                if isinstance(item, dict)
                and isinstance(item.get("selector"), list)
                and any(
                    isinstance(selector, str)
                    and (selector == tag or tag.startswith(selector))
                    for selector in item["selector"]
                )
            }
            if any(
                isinstance(rule, dict) and rule.get("balancerTag") in used_balancers
                for rule in rules
            ):
                raise ValueError(
                    "Нельзя удалить outbound, выбранный через routing balancer"
                )


def _apply_managed_outbound_candidate(candidate, original, operation, chain_id):
    path = config_manager.XRAY_CONF
    if not path.is_file():
        raise FileNotFoundError(f"Конфигурация Xray не найдена: {path}")
    if get_service_state("xray") != "active":
        raise RuntimeError("Xray не активен. Изменение outbound отменено.")
    if config_manager.load_xray_config() != original:
        raise RuntimeError("Конфигурация Xray изменилась. Повторите операцию.")
    _validate_managed_outbound_delta(candidate, original, operation, chain_id)
    if not config_manager.validate_xray_config(candidate):
        raise ValueError("Изменённая конфигурация не прошла проверку Xray")
    backup = _create_backup(path)
    wrote = restarted = False
    try:
        wrote = True
        config_manager.save_xray_config(candidate)
        restarted = True
        restart_service("xray")
        if get_service_state("xray") != "active":
            raise RuntimeError("Xray не активен после изменения outbound")
    except Exception as error:
        rollback = []
        if wrote:
            try:
                atomic_write(path, backup.read_text(encoding="utf-8"))
            except Exception as exc:
                rollback.append(f"восстановление конфигурации: {exc}")
        if restarted:
            try:
                restart_service("xray")
                if get_service_state("xray") != "active":
                    raise RuntimeError("Xray не активен после отката")
            except Exception as exc:
                rollback.append(f"возврат Xray: {exc}")
        if rollback:
            raise RuntimeError(
                f"Операция outbound не выполнена: {error}. ОШИБКИ ОТКАТА: "
                f"{'; '.join(rollback)}. Backup: {backup}"
            ) from error
        raise RuntimeError(
            "Операция outbound не выполнена, исходная конфигурация восстановлена: "
            f"{error}. Backup: {backup}"
        ) from error
    if operation == "remove":
        # A successful removal invalidates the previous connectivity check.
        # Do this only after Xray accepted the new configuration.
        delete_connection_check(chain_id)
    return str(backup)


@client_operation_lock
def apply_cascade_replacement_candidate(candidate, expected_config, chain_id):
    """Validate, back up and save an updated managed cascade outbound."""
    return _apply_managed_outbound_candidate(
        candidate, expected_config, "replace", chain_id
    )


@client_operation_lock
def remove_cascade_outbound(chain_id):
    """Remove a managed outbound and its owned client rules transactionally."""
    original = config_manager.load_xray_config()
    candidate, _ = build_cascade_removal_candidate(original, chain_id)
    return _apply_managed_outbound_candidate(candidate, original, "remove", chain_id)
