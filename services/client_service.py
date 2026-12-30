"""
Сервис работы с VPN-клиентами.
Бизнес-логика: списки, переименование, отправка конфигов, история.
"""


import os
import subprocess
import tempfile
from copy import deepcopy
from io import BytesIO
from pathlib import Path  # noqa: F401
from urllib.parse import urlsplit

from telebot import types

from config import SERVER_IP
from core.callback_prefixes import (
    QR_SELECT_PREFIX,
)
from core.navigation import NAV_BACK_CALLBACK
from data.storage import (
    load_awg_registry,
    load_client_bindings,
    load_history,
    save_awg_registry,
    save_client_bindings,
)
from data.traffic import (
    load_usage_strict,
    rename_client_in_usage,
    save_usage_strict,
)
from services.awg.client_manager import awg_del_user
from services.awg.config_generator import awg_get_config
from services.awg.config_manager import (
    get_awg_listen_port,
    rename_peer_in_config,
)
from services.client_delete_journal import (
    clear_pending_delete,
    prepare_delete,
    recover_pending_client_delete,
    set_delete_phase,
)
from services.client_rename_journal import (
    clear_pending_rename,
    commit_rename,
    prepare_rename,
)
from services.hysteria.client_manager import (
    hysteria_delete_user,
    hysteria_rename_user,
)
from services.hysteria.config_manager import get_hysteria_users, load_hysteria_config
from services.hysteria.link_generator import hysteria_get_link
from services.naiveproxy.client_manager import (
    naiveproxy_delete_user,
    naiveproxy_rename_user,
)
from services.naiveproxy.config_manager import load_naive_config
from services.naiveproxy.link_generator import naiveproxy_get_link
from services.naiveproxy.traffic import (
    load_naiveproxy_traffic_state,
    save_naiveproxy_traffic_state,
)
from services.xray.config_manager import (
    get_all_vless_clients,
    get_vless_inbounds,
    load_xray_config,
    remove_client_from_all_inbounds,
    rename_client_in_config,
)
from services.xray.config_transaction import apply_xray_config
from services.xray.link_generator import xray_get_link
from utils.client_operation_lock import client_operation_lock
from utils.helpers import escape_md
from utils.logger import logger
from utils.perf import profile


@profile()
def get_users_list(proto):
    """Получить список имён клиентов для протокола"""
    users = []
    if proto == "vless":
        try:
            users = get_all_vless_clients(load_xray_config())
        except FileNotFoundError as exc:
            logger.debug(
                "client.users_list.xray_unavailable | error=%s",
                exc,
            )
            users = []
    elif proto == "awg":
        users = list(load_awg_registry().keys())
    elif proto == "hysteria":
        try:
            users = list(get_hysteria_users(load_hysteria_config()).keys())
        except FileNotFoundError:
            users = []
    elif proto == "naiveproxy":
        try:
            users = list(load_naive_config()["users"].keys())
        except FileNotFoundError:
            users = []
    return list(set(users))


def get_client_protocol(username: str) -> str | None:
    """Определить протокол клиента по его имени."""
    vless_users = set(get_users_list("vless"))
    awg_users = set(get_users_list("awg"))
    hysteria_users = set(get_users_list("hysteria"))
    naiveproxy_users = set(get_users_list("naiveproxy"))

    target = username.casefold()
    protocols = [
        proto
        for proto, users in (
            ("vless", vless_users),
            ("awg", awg_users),
            ("hysteria", hysteria_users),
            ("naiveproxy", naiveproxy_users),
        )
        if any(user.casefold() == target for user in users)
    ]
    if len(protocols) > 1:
        raise ValueError(
            f"Клиент {username!r} одновременно присутствует в протоколах: "
            f"{', '.join(protocols)}"
        )
    if protocols:
        return protocols[0]

    return None


@profile()
@client_operation_lock
def rename_client(old_name, new_name):
    """Переименовать клиента во всех хранилищах с durable recovery."""
    if old_name == new_name:
        return []

    logger.info(
        "client.rename.started | old_name=%s | new_name=%s",
        old_name,
        new_name,
    )

    errors = []
    success = False

    # Проверка нового имени
    if old_name.lower() != new_name.lower():
        try:
            from utils.validators import (
                is_username_unique_awg,
                is_username_unique_hysteria,
                is_username_unique_vless,
            )

            if not is_username_unique_vless(new_name):
                return [f"❌ Имя {new_name} уже занято в Xray (без учёта регистра)"]

            if not is_username_unique_awg(new_name):
                return [f"❌ Имя {new_name} уже занято в AWG (без учёта регистра)"]

            if not is_username_unique_hysteria(new_name):
                return [
                    f"❌ Имя {new_name} уже занято в Hysteria 2 (без учёта регистра)"
                ]

        except Exception as e:
            return [f"❌ Ошибка проверки имени: {e}"]

    # Сначала читаем все состояния, чтобы зафиксировать состав операции до записи.
    import copy

    usage_changed = False
    xray_changed = False
    awg_changed = False
    awg_config_changed = False
    hysteria_changed = False
    naiveproxy_changed = False
    hysteria_users = set()
    naiveproxy_users = set()
    original_usage = None
    usage_present = False
    bindings_present = False
    bindings_target_present = False
    try:
        hysteria_users = set(get_users_list("hysteria"))
    except Exception as e:
        errors.append(f"Hysteria 2: {e}")

    try:
        naiveproxy_users = set(get_users_list("naiveproxy"))
    except Exception as e:
        errors.append(f"NaiveProxy: {e}")

    original_xray = None
    original_awg = None
    original_bindings = None

    try:
        original_awg = copy.deepcopy(load_awg_registry())
    except Exception as e:
        errors.append(f"AWG: {e}")

    try:
        original_xray = copy.deepcopy(load_xray_config())
    except FileNotFoundError as e:
        if original_awg is None or (
            old_name not in original_awg
            and old_name not in hysteria_users
            and old_name not in naiveproxy_users
        ):
            errors.append(f"Xray: {e}")
        else:
            logger.debug(
                "client.rename.xray_unavailable | client=%s",
                old_name,
            )
    except Exception as e:
        errors.append(f"Xray: {e}")

    try:
        original_bindings = copy.deepcopy(load_client_bindings())
        if not isinstance(original_bindings, dict):
            raise ValueError("Некорректный формат client_bindings.json")
        binding_values = [
            value if isinstance(value, list) else ([value] if value else [])
            for value in original_bindings.values()
        ]
        bindings_present = any(old_name in clients for clients in binding_values)
        bindings_target_present = any(
            new_name in clients for clients in binding_values
        )
    except Exception as e:
        errors.append(f"bindings: {e}")

    try:
        original_usage = load_usage_strict()
        usage_clients = original_usage.get("clients", {})
        if not isinstance(usage_clients, dict):
            raise ValueError("Некорректный раздел clients в usage.json")
        if old_name in usage_clients and new_name in usage_clients:
            raise ValueError(
                "В usage.json уже одновременно присутствуют старое и новое имя"
            )
        usage_present = old_name in usage_clients
    except Exception as e:
        errors.append(f"usage: {e}")

    # Record exactly which protocol stores contain the source identity.
    # The durable intent must exist before the first write.
    rename_protocols = []
    awg_public_key = None
    try:
        if (
            original_xray is not None
            and old_name in get_all_vless_clients(original_xray)
        ):
            rename_protocols.append("vless")
    except Exception as e:
        errors.append(f"Xray: {e}")
    if original_awg is not None and old_name in original_awg:
        peer = original_awg[old_name]
        if (
            not isinstance(peer, dict)
            or not isinstance(peer.get("pubkey"), str)
            or not peer["pubkey"]
        ):
            errors.append("AWG: невозможно безопасно определить PublicKey клиента")
        else:
            awg_public_key = peer["pubkey"]
            rename_protocols.append("awg")
    if old_name in hysteria_users:
        rename_protocols.append("hysteria")
    if old_name in naiveproxy_users:
        rename_protocols.append("naiveproxy")

    # Если не удалось получить состояние критических хранилищ,
    # ничего не меняем.
    if errors:
        logger.info(
            "client.rename.completed | old_name=%s | new_name=%s | "
            "success=%s | errors=%s",
            old_name,
            new_name,
            False,
            len(errors),
        )
        return errors

    try:
        rename_record = prepare_rename(
            old_name,
            new_name,
            rename_protocols,
            awg_public_key=awg_public_key,
            usage_present=usage_present,
            bindings_present=bindings_present,
            bindings_target_present=bindings_target_present,
        )
    except Exception as journal_error:
        return [f"❌ Не удалось подготовить журнал переименования: {journal_error}"]

    try:
        # usage.json
        try:
            if rename_client_in_usage(old_name, new_name):
                usage_changed = True
                success = True
        except Exception as e:
            errors.append(f"usage: {e}")
            raise

        # Xray
        if original_xray is not None:
            try:
                xray = copy.deepcopy(original_xray)
                if rename_client_in_config(xray, old_name, new_name):
                    apply_xray_config(xray, expected_config=original_xray)
                    xray_changed = True
                    success = True
            except Exception as e:
                errors.append(f"Xray: {e}")
                raise

        # AWG
        try:
            reg = copy.deepcopy(original_awg)
            if old_name in reg:
                reg[new_name] = reg.pop(old_name)
                save_awg_registry(reg)
                awg_changed = True

                if not rename_peer_in_config(old_name, new_name):
                    raise RuntimeError(
                        f"Не удалось переименовать клиента {old_name!r} в awg0.conf"
                    )

                awg_config_changed = True
                success = True
        except Exception as e:
            errors.append(f"AWG: {e}")
            raise

        # Hysteria 2
        if old_name in hysteria_users:
            try:
                renamed = hysteria_rename_user(old_name, new_name)
                if not renamed:
                    raise RuntimeError(
                        f"Не удалось переименовать клиента Hysteria 2 {old_name!r}"
                    )
                hysteria_changed = True
                success = True
            except Exception as e:
                errors.append(f"Hysteria 2: {e}")
                raise

        # NaiveProxy
        if old_name in naiveproxy_users:
            try:
                renamed, message = naiveproxy_rename_user(old_name, new_name)
                if not renamed:
                    raise RuntimeError(message or "Не удалось переименовать NaiveProxy")
                naiveproxy_changed = True
                success = True
            except Exception as e:
                errors.append(f"NaiveProxy: {e}")
                raise

        # bindings
        try:
            bindings = copy.deepcopy(original_bindings)
            updated = False

            for cid, clients in list(bindings.items()):
                if not isinstance(clients, list):
                    clients = [clients] if clients else []

                if old_name in clients:
                    bindings[cid] = [new_name if c == old_name else c for c in clients]
                    updated = True

            if updated:
                save_client_bindings(bindings)
                success = True
        except Exception as e:
            errors.append(f"bindings: {e}")
            raise

    except Exception as original_error:
        rollback_errors = []

        if awg_changed:
            try:
                save_awg_registry(copy.deepcopy(original_awg))
                if awg_config_changed and not rename_peer_in_config(
                    new_name,
                    old_name,
                ):
                    raise RuntimeError(
                        f"Не удалось откатить переименование клиента "
                        f"{new_name!r} → {old_name!r} в awg0.conf"
                    )
            except Exception as rollback_error:
                rollback_errors.append(f"rollback AWG: {rollback_error}")

        if hysteria_changed:
            try:
                if not hysteria_rename_user(new_name, old_name):
                    raise RuntimeError(
                        "Не удалось восстановить имя клиента Hysteria 2"
                    )
            except Exception as rollback_error:
                rollback_errors.append(f"rollback Hysteria 2: {rollback_error}")

        if naiveproxy_changed:
            try:
                renamed, message = naiveproxy_rename_user(new_name, old_name)
                if not renamed:
                    raise RuntimeError(
                        message or "Не удалось откатить NaiveProxy rename"
                    )
            except Exception as rollback_error:
                rollback_errors.append(f"rollback NaiveProxy: {rollback_error}")

        if xray_changed:
            try:
                apply_xray_config(original_xray, expected_config=xray)
            except Exception as rollback_error:
                rollback_errors.append(f"rollback Xray: {rollback_error}")

        if usage_changed:
            try:
                rename_client_in_usage(new_name, old_name)
            except Exception as rollback_error:
                rollback_errors.append(f"rollback usage: {rollback_error}")

        try:
            restored = _verify_client_rename_restored(rename_record)
        except Exception as verify_error:
            restored = False
            rollback_errors.append(f"rollback verification: {verify_error}")

        if restored:
            commit_rename(rename_record["operation_id"])
            clear_pending_rename(rename_record["operation_id"])
            if rollback_errors:
                errors.extend(
                    f"❌ {error}" for error in rollback_errors
                )
        elif rollback_errors:
            errors.extend(f"❌ {error}" for error in rollback_errors)
            errors.append(
                "Журнал переименования сохранён; восстановление требуется "
                "при следующем запуске."
            )
        else:
            try:
                _recover_client_rename(rename_record)
                commit_rename(rename_record["operation_id"])
                clear_pending_rename(rename_record["operation_id"])
                errors.clear()
                success = True
                logger.warning(
                    "client.rename.recovered_after_error | old_name=%s | "
                    "new_name=%s | error=%s",
                    old_name,
                    new_name,
                    original_error,
                )
            except Exception as recovery_error:
                errors.append(
                    "Переименование не завершено; журнал сохранён, "
                    "операции с клиентами заблокированы до восстановления. "
                    f"Исходная ошибка: {original_error}; "
                    f"ошибка восстановления: {recovery_error}"
                )

        success = False if errors else success

    else:
        if not success and not errors:
            errors.append("Клиент не найден ни в одном хранилище")
        try:
            commit_rename(rename_record["operation_id"])
            clear_pending_rename(rename_record["operation_id"])
        except Exception as journal_error:
            errors.append(f"Не удалось зафиксировать переименование: {journal_error}")
            success = False


    logger.info(
        "client.rename.completed | old_name=%s | new_name=%s | success=%s | errors=%s",
        old_name,
        new_name,
        success,
        len(errors),
    )

    return errors


def _verify_client_rename_restored(record: dict) -> bool:
    """Verify that every touched store is back at its pre-rename identity."""
    old_name = record["old_name"]
    new_name = record["new_name"]
    protocols = set(record["protocols"])

    if "vless" in protocols:
        clients = get_all_vless_clients(load_xray_config())
        if old_name not in clients or new_name in clients:
            return False

    if "awg" in protocols:
        registry = load_awg_registry()
        peer = registry.get(old_name)
        if (
            not isinstance(peer, dict)
            or peer.get("pubkey") != record["awg_public_key"]
            or new_name in registry
        ):
            return False
        from services.awg.config_manager import get_awg_peers

        configured = [
            item
            for item in get_awg_peers()
            if item.public_key == record["awg_public_key"]
        ]
        if len(configured) != 1 or configured[0].name != old_name:
            return False

    if "hysteria" in protocols:
        users = set(get_users_list("hysteria"))
        if old_name not in users or new_name in users:
            return False

    if "naiveproxy" in protocols:
        users = set(get_users_list("naiveproxy"))
        if old_name not in users or new_name in users:
            return False

    if record["usage_present"]:
        usage = load_usage_strict()
        clients = usage.get("clients", {})
        if not isinstance(clients, dict):
            return False
        if old_name not in clients or new_name in clients:
            return False

    if record["bindings_present"]:
        bindings = load_client_bindings()
        if not isinstance(bindings, dict):
            return False
        values = [
            value if isinstance(value, list) else ([value] if value else [])
            for value in bindings.values()
        ]
        if not any(old_name in clients for clients in values):
            return False
        target_present = any(new_name in clients for clients in values)
        if target_present != record["bindings_target_present"]:
            return False

    return True


def _recover_client_rename(record: dict) -> None:
    """Idempotently roll a journaled rename forward across all affected stores."""
    old_name = record["old_name"]
    new_name = record["new_name"]
    protocols = set(record["protocols"])

    if "vless" in protocols:
        original = load_xray_config()
        clients = get_all_vless_clients(original)
        old_exists = old_name in clients
        new_exists = new_name in clients
        if old_exists and new_exists:
            raise RuntimeError("В Xray одновременно присутствуют старое и новое имя")
        if old_exists:
            candidate = deepcopy(original)
            if not rename_client_in_config(candidate, old_name, new_name):
                raise RuntimeError("Не удалось применить переименование VLESS в Xray")
            apply_xray_config(candidate, expected_config=original)
        elif new_exists:
            from utils.service_control import get_service_state, restart_service

            state = get_service_state("xray")
            if state == "active":
                restart_service("xray")
                if get_service_state("xray") != "active":
                    raise RuntimeError(
                        "Xray не активен после восстановления переименования"
                    )
            elif state not in {"inactive", "failed", "dead"}:
                raise RuntimeError(
                    "Не удалось определить состояние Xray при восстановлении "
                    f"переименования (state={state})"
                )
        else:
            raise RuntimeError("В Xray не найдено ни старое, ни новое имя клиента")

    if "awg" in protocols:
        public_key = record["awg_public_key"]
        registry = load_awg_registry()
        old_peer = registry.get(old_name)
        new_peer = registry.get(new_name)
        if old_peer is not None and new_peer is not None:
            raise RuntimeError("В реестре AWG одновременно присутствуют оба имени")
        if old_peer is not None and (
            not isinstance(old_peer, dict) or old_peer.get("pubkey") != public_key
        ):
            raise RuntimeError("PublicKey старого клиента AWG изменился")
        if new_peer is not None and (
            not isinstance(new_peer, dict) or new_peer.get("pubkey") != public_key
        ):
            raise RuntimeError("Новое имя AWG принадлежит другому PublicKey")
        if old_peer is None and new_peer is None:
            raise RuntimeError("В реестре AWG не найдено ни старое, ни новое имя")

        from services.awg.config_manager import ensure_peer_name_in_config

        if not ensure_peer_name_in_config(public_key, old_name, new_name):
            raise RuntimeError("Не удалось согласовать имя AWG peer по PublicKey")

        if old_peer is not None:
            registry[new_name] = registry.pop(old_name)
            save_awg_registry(registry)

    if "hysteria" in protocols:
        from services.hysteria.client_manager import _apply
        from services.hysteria.config_manager import (
            get_hysteria_users,
            load_hysteria_config,
        )

        config = load_hysteria_config()
        users = get_hysteria_users(config)
        if old_name in users and new_name in users:
            raise RuntimeError("В Hysteria 2 одновременно присутствуют оба имени")
        if old_name in users:
            if not hysteria_rename_user(old_name, new_name):
                raise RuntimeError("Не удалось восстановить переименование Hysteria 2")
        elif new_name in users:
            _apply(config, deepcopy(config))
        else:
            raise RuntimeError("В Hysteria 2 не найдено ни старое, ни новое имя")

    if "naiveproxy" in protocols:
        from services.naiveproxy.client_manager import _apply, _valid_username
        from services.naiveproxy.config_manager import load_naive_config

        config = load_naive_config()
        users = config.get("users")
        if not isinstance(users, dict):
            raise RuntimeError("Некорректный список пользователей NaiveProxy")
        if not _valid_username(new_name):
            raise RuntimeError("Новое имя не соответствует правилам NaiveProxy")
        if old_name in users and new_name in users:
            raise RuntimeError("В NaiveProxy одновременно присутствуют оба имени")
        if old_name in users:
            previous = deepcopy(config)
            config["users"][new_name] = config["users"].pop(old_name)
            _apply(config, previous)
        elif new_name in users:
            _apply(config, deepcopy(config))
        else:
            raise RuntimeError("В NaiveProxy не найдено ни старое, ни новое имя")

    if record["usage_present"]:
        usage = load_usage_strict()
        usage_clients = usage.get("clients", {})
        if not isinstance(usage_clients, dict):
            raise RuntimeError("Некорректный раздел clients в usage.json")
        if old_name in usage_clients and new_name in usage_clients:
            raise RuntimeError("В usage.json одновременно присутствуют оба имени")
        if old_name in usage_clients:
            if not rename_client_in_usage(old_name, new_name):
                raise RuntimeError("Не удалось восстановить имя клиента в usage.json")
        elif new_name not in usage_clients:
            raise RuntimeError("В usage.json не найдено ни старое, ни новое имя")

    if record["bindings_present"]:
        bindings = load_client_bindings()
        if not isinstance(bindings, dict):
            raise RuntimeError("Некорректный формат client_bindings.json")
        updated = False
        target_found = False
        for chat_id, value in list(bindings.items()):
            clients = (
                value if isinstance(value, list) else ([value] if value else [])
            )
            if new_name in clients:
                target_found = True
            if old_name in clients:
                bindings[chat_id] = [
                    new_name if client == old_name else client for client in clients
                ]
                updated = True
        if updated:
            save_client_bindings(bindings)
        elif not target_found:
            raise RuntimeError(
                "В Telegram bindings не найдено ни старое, ни новое имя клиента"
            )


def _remove_client_metadata(username: str, proto: str | None = None) -> None:
    """Remove usage and Telegram bindings as one compensating transaction.

    Protocol configuration is changed first. This callback is then executed
    inside that protocol's apply/rollback boundary. If any metadata store
    fails, every store already attempted is restored before propagating.
    """
    original_usage = load_usage_strict()
    original_bindings = load_client_bindings()
    original_naive_state = (
        load_naiveproxy_traffic_state() if proto == "naiveproxy" else None
    )
    updated_usage = deepcopy(original_usage)
    updated_bindings = deepcopy(original_bindings)
    updated_naive_state = deepcopy(original_naive_state)

    usage_clients = updated_usage.get("clients", {})
    usage_names = [
        name
        for name in usage_clients
        if isinstance(name, str) and name.casefold() == username.casefold()
    ]
    usage_changed = bool(usage_names)
    for name in usage_names:
        del usage_clients[name]

    naive_state_changed = False
    if updated_naive_state is not None:
        naive_clients = updated_naive_state.get("clients", {})
        naive_names = [
            name
            for name in naive_clients
            if isinstance(name, str) and name.casefold() == username.casefold()
        ]
        for name in naive_names:
            del naive_clients[name]
        naive_state_changed = bool(naive_names)

    bindings_changed = False
    for chat_id, value in list(updated_bindings.items()):
        clients = (
            value if isinstance(value, list) else ([value] if value else [])
        )
        filtered = [
            client
            for client in clients
            if not (
                isinstance(client, str)
                and client.casefold() == username.casefold()
            )
        ]
        if len(filtered) != len(clients):
            bindings_changed = True
            if filtered:
                updated_bindings[chat_id] = filtered
            else:
                del updated_bindings[chat_id]

    usage_write_attempted = False
    bindings_write_attempted = False
    naive_state_write_attempted = False
    try:
        if usage_changed:
            usage_write_attempted = True
            save_usage_strict(updated_usage)
        if bindings_changed:
            bindings_write_attempted = True
            save_client_bindings(updated_bindings)
        if naive_state_changed:
            naive_state_write_attempted = True
            save_naiveproxy_traffic_state(updated_naive_state)
    except Exception as original_error:
        rollback_errors = []
        if bindings_write_attempted:
            try:
                save_client_bindings(original_bindings)
            except Exception as rollback_error:
                rollback_errors.append(f"client_bindings.json: {rollback_error}")
        if usage_write_attempted:
            try:
                save_usage_strict(original_usage)
            except Exception as rollback_error:
                rollback_errors.append(f"usage.json: {rollback_error}")
        if naive_state_write_attempted:
            try:
                save_naiveproxy_traffic_state(original_naive_state)
            except Exception as rollback_error:
                rollback_errors.append(
                    f"naiveproxy_traffic_state.json: {rollback_error}"
                )
        if rollback_errors:
            raise RuntimeError(
                f"Не удалось удалить связанные данные клиента: {original_error}; "
                f"ошибка восстановления: {'; '.join(rollback_errors)}"
            ) from original_error
        raise


@profile()
@client_operation_lock
def delete_client(username: str, proto: str) -> None:
    """Delete a client with a durable journal and protocol-specific recovery."""
    if not username or not isinstance(username, str):
        raise ValueError("Некорректное имя клиента")
    if not isinstance(proto, str) or proto not in {
        "vless",
        "awg",
        "hysteria",
        "naiveproxy",
    }:
        raise ValueError(f"Unknown protocol: {proto}")

    awg_identity = {}
    if proto == "vless":
        original_config = load_xray_config()
        config = deepcopy(original_config)
        if not remove_client_from_all_inbounds(config, username):
            raise ValueError(f"VLESS-клиент {username!r} не найден")
    elif proto == "awg":
        registry = load_awg_registry()
        matches = [
            name for name in registry
            if isinstance(name, str) and name.casefold() == username.casefold()
        ]
        if len(matches) > 1:
            raise ValueError("В реестре AWG найдено несколько одноимённых клиентов")
        if not matches:
            raise ValueError(f"AWG-клиент {username!r} не найден")
        peer = registry[matches[0]]
        if not isinstance(peer, dict) or not isinstance(peer.get("pubkey"), str):
            raise ValueError("В реестре AWG отсутствует корректный PublicKey")
        public_key = peer["pubkey"]
        from services.awg.config_manager import load_awg_config, parse_awg_peers

        configured = [
            item for item in parse_awg_peers(load_awg_config())
            if item.public_key == public_key
        ]
        if len(configured) > 1:
            raise ValueError("В awg0.conf найдено несколько peer с этим PublicKey")
        ip = (
            configured[0].allowed_ip
            if configured and configured[0].allowed_ip
            else peer.get("ip")
        )
        if not isinstance(ip, str) or not ip:
            raise ValueError("Для AWG-клиента не найден IP")
        ip = ip.split("/", 1)[0]
        awg_identity = {"public_key": public_key, "ip": ip}
    elif proto == "hysteria":
        from services.hysteria.config_manager import (
            get_hysteria_users,
            load_hysteria_config,
        )

        users = get_hysteria_users(load_hysteria_config())
        matches = [
            name for name in users if name.casefold() == username.casefold()
        ]
        if len(matches) > 1:
            raise ValueError("В Hysteria 2 найдено несколько одноимённых клиентов")
        if not matches:
            raise ValueError(f"Hysteria 2-клиент {username!r} не найден")
    else:
        from services.naiveproxy.config_manager import load_naive_config

        users = load_naive_config().get("users")
        if not isinstance(users, dict):
            raise ValueError("Некорректный список пользователей NaiveProxy")
        matches = [
            name for name in users
            if isinstance(name, str) and name.casefold() == username.casefold()
        ]
        if len(matches) > 1:
            raise ValueError("В NaiveProxy найдено несколько одноимённых клиентов")
        if not matches:
            raise ValueError(f"NaiveProxy-клиент {username!r} не найден")
        if len(users) <= 1:
            raise ValueError("Нельзя удалить последнего пользователя NaiveProxy")

    record = prepare_delete(proto, username, **awg_identity)

    def cleanup_metadata() -> None:
        _remove_client_metadata(username, proto=proto)
        set_delete_phase(record["operation_id"], "metadata_applied")

    try:
        if proto == "vless":
            apply_xray_config(
                config,
                expected_config=original_config,
                service_policy="preserve",
                on_commit=cleanup_metadata,
            )
        elif proto == "awg":
            ok, message = awg_del_user(username, on_commit=cleanup_metadata)
            if not ok:
                raise RuntimeError(message)
        elif proto == "hysteria":
            ok, message = hysteria_delete_user(
                matches[0],
                on_commit=cleanup_metadata,
            )
            if not ok:
                raise RuntimeError(message)
        else:
            ok, message = naiveproxy_delete_user(
                matches[0],
                on_commit=cleanup_metadata,
            )
            if not ok:
                raise RuntimeError(message)

        set_delete_phase(record["operation_id"], "committed")
        clear_pending_delete(record["operation_id"])
    except Exception as original_error:
        try:
            recovered = recover_pending_client_delete()
            if not recovered:
                raise RuntimeError("Журнал незавершённого удаления не найден")
        except Exception as recovery_error:
            raise RuntimeError(
                f"Удаление клиента {username!r} не завершено. "
                "Операции с клиентами заблокированы до успешного восстановления. "
                f"Исходная ошибка: {original_error}. "
                f"Ошибка восстановления: {recovery_error}"
            ) from original_error

        logger.warning(
            "client.delete.recovered_after_error | protocol=%s | username=%s",
            proto,
            username,
        )

@profile()
def send_qr_or_conf(bot, chat_id, username, proto, config_only=False):
    """
    Отправляет QR или конфигурацию.

    VLESS:
        - config_only=False — QR;
        - config_only=True — VLESS-ссылки без QR.

    AWG:
        - QR + конфигурация.

    VLESS:
        - если есть несколько ссылок/портов — показывает выбор порта;
        - выбранный QR отправляется через handle_qr_config_callback.

    AWG:
        - сразу отправляет QR + конфигурацию.
    """
    qr_file = tempfile.NamedTemporaryFile(
        prefix=f"qr_{username}_",
        suffix=".png",
        delete=False,
    )
    qr_path = qr_file.name
    qr_file.close()
    post_qr_message = None

    try:
        if proto == "vless":
            link = xray_get_link(username)

            if not link:
                raise ValueError("Link not found")

            if config_only:
                links = [item.strip() for item in link.split("\n") if item.strip()]

                if not links:
                    raise ValueError("VLESS links not found")

                message_parts = [f"🔗 *Конфигурация для {escape_md(username)}*"]

                for item in links:
                    try:
                        port = urlsplit(item).port

                        if port == 443:
                            title = "📱 VLESS 443"
                        elif port == 2096:
                            title = "📱 VLESS 2096"
                        else:
                            title = f"📱 VLESS {port}"

                    except Exception:
                        title = "🔗 VLESS"

                    message_parts.append(f"\n*{title}:*\n```{item}```")

                message_parts.append(
                    "\n💡 Скопируйте нужную ссылку и добавьте её в Shadowrocket."
                )

                bot.send_message(
                    chat_id,
                    "\n".join(message_parts),
                    parse_mode="Markdown",
                )
                return

        if proto == "vless":
            # У VLESS может быть несколько inbound/link.
            # В этом случае сначала выбираем нужный QR.
            if "\n" in link:
                kb = types.InlineKeyboardMarkup(row_width=1)

                vless_inbounds = get_vless_inbounds(load_xray_config())
                vless_ports = [
                    inbound.get("port")
                    for inbound in vless_inbounds
                    if inbound.get("port")
                ]

                buttons = []

                for index, port in enumerate(vless_ports):
                    if index == 0:
                        title = f"📱 MTS/Мегафон/Tele2:{port}"
                    elif index == 1:
                        title = f"🐝 Билайн:{port}"
                    else:
                        title = f"📱 VLESS:{port}"

                    buttons.append(
                        types.InlineKeyboardButton(
                            title,
                            callback_data=f"{QR_SELECT_PREFIX}{username}*{port}",
                        )
                    )

                if len(buttons) > 1:
                    buttons.append(
                        types.InlineKeyboardButton(
                            "📤 Оба QR-кода",
                            callback_data=f"{QR_SELECT_PREFIX}{username}_both",
                        )
                    )

                kb.add(*buttons)

                bot.send_message(
                    chat_id,
                    f"📱 *Выберите QR-код для {escape_md(username)}:*",
                    parse_mode="Markdown",
                    reply_markup=kb,
                )
                return

            subprocess.run(
                [
                    "qrencode",
                    "-t",
                    "png",
                    "-o",
                    qr_path,
                    "-l",
                    "L",
                    "-s",
                    "3",
                    link,
                ],
                check=True,
            )

            caption = (
                f"📤 *VLESS QR:* `{username}`\n"
                f"🌐 Сервер: `{SERVER_IP}`\n"
                f"🔹 Поток: `xtls-rprx-vision`\n"
                "📱 Shadowrocket: Proxy + Настройки + Туннель + Все сети"
            )

        elif proto == "hysteria":
            link = hysteria_get_link(username)
            if not link:
                raise ValueError("Hysteria 2 link not found")
            if config_only:
                bot.send_message(
                    chat_id,
                    f"🔗 *Конфигурация Hysteria 2 — {escape_md(username)}*\n"
                    f"```{link}```",
                    parse_mode="Markdown",
                )
                return
            subprocess.run(
                ["qrencode", "-t", "png", "-o", qr_path, "-l", "L", "-s", "3", link],
                check=True,
            )
            port = urlsplit(link).port
            caption = (
                f"🌊 *Hysteria 2 QR:* `{escape_md(username)}`\n"
                f"🌐 Сервер: `{SERVER_IP}:{port}`\n"
                "🔌 Транспорт: `UDP`\n"
                f"🔹 SNI: `{SERVER_IP}`"
            )
            post_qr_message = (
                f"🔗 *Конфигурация для: {escape_md(username)}*\n"
                f"*📱 Hysteria 2 · порт: {port}*\n"
                f"```{link}```"
            )

        elif proto == "naiveproxy":
            link = naiveproxy_get_link(username)
            if not link:
                raise ValueError("NaiveProxy link not found")
            if config_only:
                bot.send_message(
                    chat_id,
                    f"🔗 *Конфигурация NaiveProxy — {escape_md(username)}*\n"
                    f"`{link}`",
                    parse_mode="Markdown",
                )
                return
            subprocess.run(
                ["qrencode", "-t", "png", "-o", qr_path, "-l", "L", "-s", "3", link],
                check=True,
            )
            caption = (
                f"🕶 *NaiveProxy QR:* `{escape_md(username)}`\n"
                f"🌐 Сервер: `{SERVER_IP}`\n"
                "🔌 Транспорт: `TCP + TLS + HTTP/2`"
            )
            post_qr_message = (
                f"🔗 *Конфигурация NaiveProxy — {escape_md(username)}*\n"
                f"```{link}```"
            )

        elif proto == "awg":
            conf = awg_get_config(username)

            if not conf:
                raise ValueError("Config not found")

            subprocess.run(
                [
                    "qrencode",
                    "-t",
                    "png",
                    "-o",
                    qr_path,
                    "-l",
                    "L",
                    "-s",
                    "3",
                    conf,
                ],
                check=True,
            )

            listen_port = get_awg_listen_port() or "N/A"

            client_ip = load_awg_registry().get(username, {}).get("ip", "N/A")

            caption = (
                f"📤 *AWG QR + Конфиг:* `{username}`\n"
                f"🔹 Сервер: `{SERVER_IP}:{listen_port}`\n"
                f"📍 Ваш IP: `{client_ip}`\n"
                "Amnezia VPN: Импорт QR"
            )

        else:
            raise ValueError(f"Unknown protocol: {proto}")

        with open(qr_path, "rb") as photo:
            bot.send_photo(
                chat_id,
                photo,
                caption=caption,
                parse_mode="Markdown",
            )

        if post_qr_message is not None:
            bot.send_message(
                chat_id,
                post_qr_message,
                parse_mode="Markdown",
            )

        # AWG дополнительно отдаёт сам .conf-файл.
        if proto == "awg":
            conf = awg_get_config(username)

            if not conf:
                raise ValueError("AWG config not found")

            document = BytesIO(conf.encode("utf-8"))
            document.name = f"{username}.awg.conf"
            document.seek(0)

            bot.send_document(
                chat_id,
                document,
                caption=f"📄 Конфигурация AWG: `{username}`",
                parse_mode="Markdown",
            )

    finally:
        if os.path.exists(qr_path):
            os.remove(qr_path)


def show_history_action(bot, cid, mid=None):
    """Показать последние действия бота."""
    import html

    try:
        history = load_history()

        if not history:
            text = "📜 История пуста. Совершите любое действие."
        else:
            text = "📜 <b>ИСТОРИЯ ДЕЙСТВИЙ БОТА</b> (Последние 5)\n"
            text += "━━━━━━━━━━━━━━━━━━━━\n"

            for entry in history[-5:]:
                icon = "✅" if entry["status"] == "SUCCESS" else "❌"
                act = entry["action"].upper()

                if act == "СОЗДАНИЕ":
                    act = "СОЗДАН КЛИЕНТ"
                elif act == "УДАЛЕНИЕ":
                    act = "УДАЛЁН КЛИЕНТ"
                elif act == "ПЕРЕИМЕНОВАНИЕ":
                    act = "ПЕРЕИМЕНОВАН КЛИЕНТ"
                elif act == "СОЗДАНИЕ БЭКАПА":
                    act = "СОЗДАН БЭКАП"
                elif act == "УДАЛЕНИЕ SSH-КЛЮЧА":
                    act = "УДАЛЁН SSH-КЛЮЧ"
                elif act == "ЗАВЕРШЕНИЕ ПРОЦЕССА":
                    act = "ЗАВЕРШЁН ПРОЦЕСС"
                elif act == "РАЗБАН IP":
                    act = "РАЗБАНЕН IP"
                elif act == "ПРИВЯЗКА":
                    act = "ПРИВЯЗАН КЛИЕНТ"
                elif act == "ОТВЯЗКА":
                    act = "ОТВЯЗАН КЛИЕНТ"

                text += f"\n🕐 {html.escape(str(entry.get('time', '')))}\n"
                target_value = str(entry.get("target", ""))
                target_names = {
                    "Stats HTTP": "Служба статистики HTTP",
                    "VPS Monitor": "Мониторинг VPS",
                }
                target = html.escape(target_names.get(target_value, target_value))
                text += f"🎯 Цель: <code>{target}</code>\n"
                text += f"{icon} <b>Действие:</b> {html.escape(str(act))}\n"

                if entry["details"]:
                    text += f"📝 {html.escape(str(entry.get('details', '')))}\n"

                text += "━━━━━━━━━━━━━━━━━━━━"

        kb = types.InlineKeyboardMarkup(row_width=2)
        kb.add(
            types.InlineKeyboardButton(
                "↩️ Назад",
                callback_data=NAV_BACK_CALLBACK,
            )
        )

        if mid is not None:
            from utils.helpers import safe_edit_message

            safe_edit_message(
                bot,
                text,
                cid,
                mid,
                parse_mode="HTML",
                reply_markup=kb,
            )
        else:
            bot.send_message(
                cid,
                text,
                parse_mode="HTML",
                reply_markup=kb,
            )

    except Exception as e:
        logger.exception("client.history.failed | error=%s", e)

        try:
            if mid is not None:
                from utils.helpers import safe_edit_message

                safe_edit_message(
                    bot,
                    f"❌ Ошибка: {e}",
                    cid,
                    mid,
                )
            else:
                bot.send_message(cid, f"❌ Ошибка: {e}")
        except Exception as send_error:
            logger.exception("client.history.send_failed | error=%s", send_error)
