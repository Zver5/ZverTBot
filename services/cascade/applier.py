"""Transactional application of a cascade VLESS outbound."""

import re
from copy import deepcopy
from pathlib import Path

from services.cascade.config_builder import build_cascade_outbound
from services.cascade.connection_status import (
    delete_connection_check,
    get_connection_check,
    save_connection_check,
)
from services.xray import config_manager
from services.xray.client_routing import discover_vless_clients
from services.xray.config_backup import create_config_backup
from services.xray.config_transaction import apply_xray_config
from services.xray.dependencies import (
    build_outbound_removal_candidate,
    inspect_outbound_dependencies,
    outbound_has_dependencies,
)
from utils.client_operation_lock import client_operation_lock


def _validate_chain_id(chain_id):
    if not isinstance(chain_id, str) or not re.fullmatch(
        r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}", chain_id
    ):
        raise ValueError("Некорректный ID каскада")


def build_cascade_candidate(
    config: dict,
    connection: dict,
    chain_id: str,
) -> tuple[dict, str]:
    if not isinstance(config, dict):
        raise ValueError("Некорректная конфигурация Xray")

    _validate_chain_id(chain_id)

    tag = f"zvertbot-cascade-{chain_id}"

    outbounds = config.get("outbounds", [])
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
    candidate["outbounds"] = deepcopy(outbounds)
    candidate["outbounds"].append(outbound)

    return candidate, tag


def _create_backup(path: Path) -> Path:
    return create_config_backup(path)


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
    if not isinstance(settings, dict):
        return False

    # Accept legacy bot-managed outbounds so users can update an existing
    # cascade in place; every newly built outbound uses the flat Xray schema.
    if set(settings) in (
        {"address", "port", "id", "encryption"},
        {"address", "port", "id", "encryption", "flow"},
    ):
        address = settings.get("address")
        port = settings.get("port")
        user_id = settings.get("id")
        encryption = settings.get("encryption")
        flow = settings.get("flow", "")
    elif set(settings) == {"vnext"}:
        servers = settings.get("vnext")
        if not isinstance(servers, list) or len(servers) != 1:
            return False
        server = servers[0]
        if not isinstance(server, dict) or set(server) != {
            "address",
            "port",
            "users",
        }:
            return False
        users = server.get("users")
        if not isinstance(users, list) or len(users) != 1:
            return False
        user = users[0]
        if not isinstance(user, dict) or set(user) not in (
            {"id", "encryption"},
            {"id", "encryption", "flow"},
        ):
            return False
        address = server.get("address")
        port = server.get("port")
        user_id = user.get("id")
        encryption = user.get("encryption")
        flow = user.get("flow", "")
    else:
        return False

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

    uuid_pattern = (
        r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-"
        r"[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
    )
    if not isinstance(user_id, str) or not re.fullmatch(uuid_pattern, user_id):
        return False
    if encryption != "none":
        return False
    if flow not in {"", "xtls-rprx-vision"}:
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
        {"serverName", "fingerprint", "password", "shortId"},
        {"serverName", "fingerprint", "password", "shortId", "spiderX"},
        {"serverName", "fingerprint", "publicKey", "shortId"},
        {"serverName", "fingerprint", "publicKey", "shortId", "spiderX"},
    ):
        return False

    server_name = reality.get("serverName")
    public_key = reality.get("password", reality.get("publicKey"))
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
    """Create a missing cascade outbound or replace its single managed instance."""
    if not isinstance(config, dict):
        raise ValueError("Некорректная конфигурация Xray")
    _validate_chain_id(chain_id)
    tag = f"zvertbot-cascade-{chain_id}"
    outbounds = config.get("outbounds")
    if not isinstance(outbounds, list):
        raise ValueError("Секция outbounds должна быть списком")
    matches = [
        index
        for index, item in enumerate(outbounds)
        if isinstance(item, dict) and item.get("tag") == tag
    ]
    if len(matches) > 1:
        raise ValueError("Найдено несколько выходных подключений этого каскада")
    if not matches:
        # Disconnecting a cascade removes its outbound but intentionally keeps
        # the chain and VLESS credentials. Re-enabling it must recreate the
        # managed outbound with the same stable tag.
        return build_cascade_candidate(config, connection, chain_id)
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


def inspect_cascade_outbound_removal(config: dict, chain_id: str) -> list[str]:
    """Return clients whose exact managed routes will be removed with a cascade.

    A cascade outbound may only be removed together with routes generated by
    the per-client routing manager. Any custom or ambiguous direct rule remains
    a hard dependency and blocks deletion.
    """
    if not isinstance(config, dict):
        raise ValueError("Некорректная конфигурация Xray")
    _validate_chain_id(chain_id)
    tag = f"zvertbot-cascade-{chain_id}"
    dependencies = inspect_outbound_dependencies(config, tag)
    if not dependencies["direct_rules"]:
        return []

    clients = discover_vless_clients(config)
    expected_rules = {
        (
            tuple(client["inbound_tags"]),
            client["name"],
        ): client["name"]
        for client in clients
    }
    affected = set()
    for dependency in dependencies["direct_rules"]:
        rule = dependency["rule"]
        if (
            not isinstance(rule, dict)
            or set(rule) != {"type", "inboundTag", "user", "outboundTag"}
            or rule.get("type") != "field"
            or rule.get("outboundTag") != tag
            or not isinstance(rule.get("inboundTag"), list)
            or not rule["inboundTag"]
            or any(
                not isinstance(item, str) or not item
                for item in rule["inboundTag"]
            )
            or not isinstance(rule.get("user"), list)
            or len(rule["user"]) != 1
            or not isinstance(rule["user"][0], str)
            or not rule["user"][0]
        ):
            raise ValueError(
                "Нельзя удалить outbound: найдены сторонние или нестандартные "
                "правила маршрутизации. Сначала удалите или переназначьте их."
            )
        client_name = expected_rules.get(
            (tuple(rule["inboundTag"]), rule["user"][0])
        )
        if client_name is None:
            raise ValueError(
                "Нельзя удалить outbound: найдены сторонние или неоднозначные "
                "правила маршрутизации. Сначала удалите или переназначьте их."
            )
        affected.add(client_name)

    return sorted(affected, key=str.casefold)


def build_cascade_removal_candidate(config: dict, chain_id: str):
    """Remove a managed cascade outbound and safely clean its Xray references."""
    if not isinstance(config, dict):
        raise ValueError("Некорректная конфигурация Xray")
    _validate_chain_id(chain_id)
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

    outbound = outbounds[matches[0]]
    if not isinstance(outbound, dict) or outbound.get("protocol") != "vless":
        raise ValueError("Управляемый outbound не является VLESS-подключением")

    candidate, _ = build_outbound_removal_candidate(config, tag)
    return candidate, tag


def _validate_managed_outbound_delta(candidate, original, operation, chain_id):
    if not isinstance(candidate, dict) or not isinstance(original, dict):
        raise ValueError("Некорректная конфигурация candidate")
    _validate_chain_id(chain_id)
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
        expected, _ = build_outbound_removal_candidate(original, tag)
    else:
        raise ValueError("Неизвестная операция с outbound")
    if candidate != expected:
        raise ValueError(
            "Candidate содержит изменения за пределами каскадного outbound"
        )


def _delete_connection_check_with_rollback(chain_id, snapshot):
    try:
        delete_connection_check(chain_id)
    except Exception as original_error:
        if snapshot is not None:
            try:
                save_connection_check(chain_id, snapshot)
            except Exception as rollback_error:
                raise RuntimeError(
                    "Не удалось восстановить результат проверки каскада "
                    f"после ошибки удаления: {rollback_error}"
                ) from original_error
        raise


def _apply_managed_outbound_candidate(candidate, original, operation, chain_id):
    _validate_managed_outbound_delta(candidate, original, operation, chain_id)
    check_snapshot = (
        get_connection_check(chain_id) if operation == "remove" else None
    )
    result = apply_xray_config(
        candidate,
        expected_config=original,
        require_active=True,
        after_restart=(
            lambda: _delete_connection_check_with_rollback(
                chain_id, check_snapshot
            )
            if operation == "remove"
            else None
        ),
    )
    return result["backup"]


@client_operation_lock
def delete_cascade(chain_id):
    """Delete a cascade and its Xray resources with compensating rollback."""
    from services.cascade import credentials, repository

    _validate_chain_id(chain_id)
    registry = repository.load_registry()
    chain = registry["chains"].get(chain_id)
    if chain is None:
        raise ValueError("Каскад не найден в реестре")

    credential_snapshot = credentials.get_cascade_credentials(chain_id)
    check_snapshot = get_connection_check(chain_id)
    original = config_manager.load_xray_config()
    tag = f"zvertbot-cascade-{chain_id}"
    outbounds = original.get("outbounds") if isinstance(original, dict) else None
    if not isinstance(outbounds, list):
        raise ValueError("Секция outbounds должна быть списком")

    matches = [
        item for item in outbounds
        if isinstance(item, dict) and item.get("tag") == tag
    ]
    if len(matches) > 1:
        raise ValueError("Outbound каскада имеет неоднозначный tag")

    candidate = None
    if matches:
        inspect_cascade_outbound_removal(original, chain_id)
        candidate, _ = build_cascade_removal_candidate(original, chain_id)
        _validate_managed_outbound_delta(
            candidate, original, "remove", chain_id
        )
    else:
        dependencies = inspect_outbound_dependencies(original, tag)
        if outbound_has_dependencies(dependencies):
            raise ValueError(
                "В конфигурации Xray остались ссылки на подключение или его "
                "балансировщики. Удаление запрещено."
            )

    def remove_metadata():
        try:
            credentials.delete_cascade_credentials(chain_id)
            delete_connection_check(chain_id)
            repository.delete_chain(chain_id)
        except Exception as original_error:
            rollback_errors = []
            try:
                if credential_snapshot is not None:
                    credentials.save_cascade_credentials(
                        chain_id, credential_snapshot
                    )
            except Exception as rollback_error:
                rollback_errors.append(
                    f"параметры подключения: {type(rollback_error).__name__}"
                )
            try:
                if check_snapshot is not None:
                    save_connection_check(chain_id, check_snapshot)
            except Exception as rollback_error:
                rollback_errors.append(
                    f"результат проверки: {type(rollback_error).__name__}"
                )
            try:
                repository.save_chain(chain)
            except Exception as rollback_error:
                rollback_errors.append(
                    f"реестр каскадов: {type(rollback_error).__name__}"
                )
            if rollback_errors:
                raise RuntimeError(
                    "Не удалось удалить каскад; ошибки восстановления: "
                    + ", ".join(rollback_errors)
                ) from original_error
            raise

    if candidate is None:
        remove_metadata()
        return None

    result = apply_xray_config(
        candidate,
        expected_config=original,
        require_active=True,
        on_commit=remove_metadata,
    )
    return result["backup"]


@client_operation_lock
def remove_cascade_outbound(chain_id):
    """Remove a managed outbound and its owned client rules transactionally."""
    original = config_manager.load_xray_config()
    inspect_cascade_outbound_removal(original, chain_id)
    candidate, _ = build_cascade_removal_candidate(original, chain_id)
    return _apply_managed_outbound_candidate(candidate, original, "remove", chain_id)
