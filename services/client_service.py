"""
Сервис работы с VPN-клиентами.
Бизнес-логика управления клиентами и их метаданными.
"""


from copy import deepcopy

from data.storage import (
    load_awg_registry,
    load_client_bindings,
    save_awg_registry,
    save_client_bindings,
)
from data.traffic import (
    load_usage_strict,
    rename_client_in_usage,
    save_usage_strict,
)
from services.awg.client_manager import awg_del_user
from services.awg.config_manager import (
    load_awg_config,
    parse_awg_peers,
    rename_peer_in_config,
)
from services.client_delete_journal import (
    clear_pending_delete,
    prepare_delete,
    recover_pending_client_delete,
    set_delete_phase,
)
from services.client_rename_journal import (
    clear_pending_client_rename,
    prepare_client_rename,
    recover_pending_client_rename,
)
from services.hysteria.client_manager import (
    hysteria_delete_user,
    hysteria_rename_user,
)
from services.naiveproxy.client_manager import (
    naiveproxy_delete_user,
    naiveproxy_rename_user,
)
from services.naiveproxy.traffic import (
    load_naiveproxy_traffic_state,
    rename_naiveproxy_traffic_user,
    save_naiveproxy_traffic_state,
)
from services.native_mutation import NativeMutationResult, NativeMutationState
from services.vpn_adapters import get_vpn_client_list_service
from services.vpn_contracts import VpnClient
from services.xray.config_manager import (
    get_all_vless_clients,
    load_xray_config,
    remove_client_from_all_inbounds,
    rename_client_in_config,
)
from services.xray.config_transaction import apply_xray_config
from utils.client_operation_lock import client_operation_lock
from utils.logger import logger
from utils.perf import profile
from utils.service_control import get_service_state


@profile()
@client_operation_lock
def list_vpn_clients(proto: str) -> tuple[VpnClient, ...]:
    """Return the validated, typed client snapshot for one protocol."""
    return get_vpn_client_list_service(proto).list_clients()


@profile()
@client_operation_lock
def get_client_protocol(username: str) -> str | None:
    """Определить протокол клиента по его имени."""
    vless_users = {client.username for client in list_vpn_clients("vless")}
    awg_users = {client.username for client in list_vpn_clients("awg")}
    hysteria_users = {client.username for client in list_vpn_clients("hysteria")}
    naiveproxy_users = {client.username for client in list_vpn_clients("naiveproxy")}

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


def _capture_service_active_state(service: str) -> bool:
    state = get_service_state(service)
    if state not in {"active", "inactive", "failed", "dead"}:
        raise RuntimeError(
            f"Не удалось определить состояние службы {service}: {state}"
        )
    return state == "active"


@profile()
@client_operation_lock
def rename_client(old_name, new_name):
    """Переименовать клиента во всех хранилищах атомарно."""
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
                is_username_unique_naiveproxy,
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

            if not is_username_unique_naiveproxy(new_name):
                return [
                    f"❌ Имя {new_name} уже занято в NaiveProxy (без учёта регистра)"
                ]

        except Exception as e:
            return [f"❌ Ошибка проверки имени: {e}"]

    # Сначала читаем все состояния, чтобы rollback мог вернуть
    # исходное состояние каждого хранилища.
    import copy

    usage_changed = False
    naiveproxy_traffic_changed = False
    xray_changed = False
    awg_changed = False
    awg_config_changed = False
    hysteria_changed = False
    naiveproxy_changed = False
    hysteria_users = set()
    naiveproxy_users = set()
    try:
        hysteria_users = {client.username for client in list_vpn_clients("hysteria")}
    except Exception as e:
        errors.append(f"Hysteria 2: {e}")

    try:
        naiveproxy_users = {
            client.username for client in list_vpn_clients("naiveproxy")
        }
    except Exception as e:
        errors.append(f"NaiveProxy: {e}")

    original_xray = None
    original_awg = None
    original_bindings = None
    original_usage = None
    original_naiveproxy_traffic = None

    if old_name in naiveproxy_users:
        try:
            from config.paths import NAIVEPROXY_ACCESS_LOG
            from services.naiveproxy.traffic import (
                NAIVEPROXY_TRAFFIC_STATE,
                collect_access_log_traffic,
            )

            # Consume already-written access-log events before changing the
            # identity key, so accumulated bytes are carried into the new name.
            collect_access_log_traffic(
                NAIVEPROXY_ACCESS_LOG,
                NAIVEPROXY_TRAFFIC_STATE,
            )
        except Exception as e:
            errors.append(f"NaiveProxy traffic: {e}")

    try:
        original_naiveproxy_traffic = copy.deepcopy(load_naiveproxy_traffic_state())
        traffic_clients = original_naiveproxy_traffic.get("clients", {})
        if not isinstance(traffic_clients, dict):
            raise ValueError("Некорректный раздел clients в NaiveProxy traffic")
        if old_name in traffic_clients and any(
            isinstance(name, str)
            and name != old_name
            and name.casefold() == new_name.casefold()
            for name in traffic_clients
        ):
            raise ValueError(
                "В NaiveProxy traffic уже есть запись с новым именем "
                "(без учёта регистра)"
            )
    except Exception as e:
        errors.append(f"NaiveProxy traffic: {e}")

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
    except Exception as e:
        errors.append(f"bindings: {e}")

    try:
        original_usage = copy.deepcopy(load_usage_strict())
    except Exception as e:
        errors.append(f"usage: {e}")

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

    usage_clients = original_usage.get("clients", {})
    if not isinstance(usage_clients, dict):
        return ["❌ Некорректная структура usage.json"]
    if not isinstance(original_awg, dict) or not isinstance(original_bindings, dict):
        return ["❌ Некорректная структура AWG registry или Telegram bindings"]

    bindings_before = {}
    for chat_id, clients in original_bindings.items():
        client_names = clients if isinstance(clients, list) else [clients]
        if old_name in client_names:
            bindings_before[str(chat_id)] = copy.deepcopy(clients)

    usage_target = old_name in usage_clients
    usage_new_exists = usage_target and new_name in usage_clients
    try:
        xray_target = (
            original_xray is not None
            and old_name in get_all_vless_clients(original_xray)
        )
    except Exception as xray_inspection_error:
        return [f"❌ Xray: {xray_inspection_error}"]

    targets = {
        "usage": usage_target,
        "usage_new_exists": usage_new_exists,
        "xray": xray_target,
        "awg": old_name in original_awg,
        "hysteria": old_name in hysteria_users,
        "naiveproxy": old_name in naiveproxy_users,
        "naiveproxy_traffic": (
            isinstance(original_naiveproxy_traffic, dict)
            and old_name in original_naiveproxy_traffic.get("clients", {})
        ),
        "bindings_before": bindings_before,
        "service_states": {},
    }
    try:
        if targets["xray"]:
            targets["service_states"]["xray"] = _capture_service_active_state("xray")
        if targets["hysteria"]:
            targets["service_states"]["hysteria"] = _capture_service_active_state(
                "hysteria-server.service"
            )
        if targets["naiveproxy"]:
            targets["service_states"]["naiveproxy"] = _capture_service_active_state(
                "naiveproxy.service"
            )
    except Exception as state_error:
        return [f"❌ Не удалось зафиксировать состояние служб: {state_error}"]

    if usage_new_exists:
        targets["usage_new_value"] = copy.deepcopy(usage_clients[new_name])
    if targets["naiveproxy_traffic"]:
        from services.naiveproxy.traffic import _counter

        traffic_clients = original_naiveproxy_traffic["clients"]
        old_counters = traffic_clients[old_name]
        if not isinstance(old_counters, dict):
            return ["❌ Некорректные счётчики исходного клиента NaiveProxy traffic"]
        new_exists = new_name in traffic_clients
        new_counters = traffic_clients.get(new_name)
        try:
            old_snapshot = {
                "uplink": _counter(old_counters.get("uplink")),
                "downlink": _counter(old_counters.get("downlink")),
            }
            new_snapshot = (
                {
                    "uplink": _counter(new_counters.get("uplink")),
                    "downlink": _counter(new_counters.get("downlink")),
                }
                if new_exists and isinstance(new_counters, dict)
                else None
            )
            if new_exists and new_snapshot is None:
                raise ValueError("Некорректная запись нового имени")
        except (AttributeError, ValueError) as snapshot_error:
            return [
                "❌ Некорректные счётчики NaiveProxy traffic: "
                f"{snapshot_error}"
            ]
        targets["naiveproxy_traffic_before"] = {
            "old": old_snapshot,
            "new_exists": new_exists,
            "new": new_snapshot,
        }
    if targets["awg"]:
        peer = original_awg[old_name]
        public_key = peer.get("pubkey") if isinstance(peer, dict) else None
        if not isinstance(public_key, str) or not public_key:
            return ["❌ В AWG registry отсутствует корректный PublicKey"]
        if new_name in original_awg and new_name != old_name:
            return [f"❌ Имя {new_name} уже присутствует в AWG registry"]
        try:
            configured_peers = parse_awg_peers(load_awg_config())
        except Exception as awg_config_error:
            return [f"❌ Не удалось проверить awg0.conf: {awg_config_error}"]
        key_matches = [
            configured for configured in configured_peers
            if configured.public_key == public_key
        ]
        name_matches = [
            configured for configured in configured_peers
            if configured.name == old_name
        ]
        new_name_matches = [
            configured for configured in configured_peers
            if configured.name == new_name
        ]
        if (
            len(key_matches) != 1
            or key_matches[0].name != old_name
            or len(name_matches) != 1
            or new_name_matches
        ):
            return ["❌ AWG registry и awg0.conf не согласованы для этого клиента"]
        targets["awg_public_key"] = public_key

    try:
        rename_record = prepare_client_rename(old_name, new_name, targets)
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
                    apply_xray_config(
                        xray,
                        expected_config=original_xray,
                        service_policy="preserve",
                    )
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
                renamed = hysteria_rename_user(
                    old_name,
                    new_name,
                    operation_id=rename_record["operation_id"],
                )
                _require_native_rename_commit(
                    renamed,
                    protocol="Hysteria 2",
                    operation_id=rename_record["operation_id"],
                )
                hysteria_changed = True
                success = True
            except Exception as e:
                errors.append(f"Hysteria 2: {e}")
                raise

        # NaiveProxy
        if old_name in naiveproxy_users:
            try:
                renamed = naiveproxy_rename_user(
                    old_name,
                    new_name,
                    operation_id=rename_record["operation_id"],
                )
                _require_native_rename_commit(
                    renamed,
                    protocol="NaiveProxy",
                    operation_id=rename_record["operation_id"],
                )
                naiveproxy_changed = True
                success = True
            except Exception as e:
                errors.append(f"NaiveProxy: {e}")
                raise

        # NaiveProxy access-log counters are a separate durable store from usage.
        if targets["naiveproxy_traffic"]:
            if not rename_naiveproxy_traffic_user(old_name, new_name):
                raise RuntimeError(
                    "Не удалось перенести накопленный трафик NaiveProxy"
                )
            naiveproxy_traffic_changed = True
            success = True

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
        if not errors:
            errors.append(f"rename: {original_error}")
        # First attempt the explicit compensating actions below, then reconcile
        # every store against the durable pre-operation snapshot.
        if awg_changed:
            try:
                save_awg_registry(copy.deepcopy(original_awg))

                if awg_config_changed:
                    if not rename_peer_in_config(new_name, old_name):
                        raise RuntimeError(
                            f"Не удалось откатить переименование клиента "
                            f"{new_name!r} → {old_name!r} в awg0.conf"
                        )
            except Exception as rollback_error:
                errors.append(f"rollback AWG: {rollback_error}")

        if hysteria_changed:
            try:
                renamed = hysteria_rename_user(
                    new_name,
                    old_name,
                    operation_id=rename_record["operation_id"],
                )
                _require_native_rename_commit(
                    renamed,
                    protocol="Hysteria 2 rollback",
                    operation_id=rename_record["operation_id"],
                )
            except Exception as rollback_error:
                errors.append(f"rollback Hysteria 2: {rollback_error}")

        if naiveproxy_changed:
            try:
                renamed = naiveproxy_rename_user(
                    new_name,
                    old_name,
                    operation_id=rename_record["operation_id"],
                )
                _require_native_rename_commit(
                    renamed,
                    protocol="NaiveProxy rollback",
                    operation_id=rename_record["operation_id"],
                )
            except Exception as rollback_error:
                errors.append(f"rollback NaiveProxy: {rollback_error}")

        if naiveproxy_traffic_changed:
            try:
                if not rename_naiveproxy_traffic_user(new_name, old_name):
                    raise RuntimeError("Не удалось вернуть трафик NaiveProxy")
            except Exception as rollback_error:
                errors.append(f"rollback NaiveProxy traffic: {rollback_error}")

        if xray_changed:
            try:
                apply_xray_config(
                    original_xray,
                    expected_config=xray,
                    service_policy="preserve",
                )
            except Exception as rollback_error:
                errors.append(f"rollback Xray: {rollback_error}")

        if usage_changed:
            try:
                rename_client_in_usage(new_name, old_name)
            except Exception as rollback_error:
                errors.append(f"rollback usage: {rollback_error}")

        try:
            if not recover_pending_client_rename():
                raise RuntimeError("Журнал переименования не найден при восстановлении")
        except Exception as recovery_error:
            errors.append(
                "durable rename recovery required: "
                f"{recovery_error}"
            )

        success = False

    if success:
        try:
            clear_pending_client_rename(rename_record["operation_id"])
        except Exception as journal_error:
            errors.append(f"commit rename journal: {journal_error}")
            try:
                if not recover_pending_client_rename():
                    raise RuntimeError(
                        "Журнал переименования не найден после ошибки фиксации"
                    )
            except Exception as recovery_error:
                errors.append(
                    "durable rename recovery required: "
                    f"{recovery_error}"
                )
            success = False
    elif not errors:
        try:
            clear_pending_client_rename(rename_record["operation_id"])
        except Exception as journal_error:
            errors.append(f"clear unused rename journal: {journal_error}")

    if not success and not errors:
        errors.append("Клиент не найден ни в одном хранилище")

    logger.info(
        "client.rename.completed | old_name=%s | new_name=%s | success=%s | errors=%s",
        old_name,
        new_name,
        success,
        len(errors),
    )

    return errors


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
        clients = value if isinstance(value, list) else ([value] if value else [])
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




def _require_native_rename_commit(
    result: NativeMutationResult,
    *,
    protocol: str,
    operation_id: str,
) -> None:
    """Accept only a committed native rename tied to the durable app journal."""
    if not isinstance(result, NativeMutationResult):
        raise TypeError(
            f"{protocol} rename must return NativeMutationResult, "
            f"got {type(result).__name__}"
        )
    if result.state is NativeMutationState.COMMITTED:
        return
    if result.state is NativeMutationState.UNCERTAIN and (
        result.operation_id != operation_id
    ):
        raise RuntimeError(
            f"{protocol} rename outcome is uncertain without the matching "
            "durable operation ID"
        )
    raise RuntimeError(result.message or f"{protocol} rename failed")


def _require_native_delete_commit(
    result: NativeMutationResult,
    *,
    protocol: str,
    operation_id: str,
) -> None:
    """Accept only an explicit committed native delete outcome."""
    if not isinstance(result, NativeMutationResult):
        raise TypeError(
            f"{protocol} delete must return NativeMutationResult, "
            f"got {type(result).__name__}"
        )
    if result.state is NativeMutationState.COMMITTED:
        return
    if result.state is NativeMutationState.UNCERTAIN and (
        result.operation_id != operation_id
    ):
        raise RuntimeError(
            f"{protocol} delete outcome is uncertain without the matching "
            "durable operation ID"
        )
    raise RuntimeError(result.message or f"{protocol} delete failed")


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
        set_delete_phase(record["operation_id"], "protocol_applied")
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
            result = awg_del_user(
                username,
                on_commit=cleanup_metadata,
                operation_id=record["operation_id"],
            )
            _require_native_delete_commit(
                result,
                protocol="AWG",
                operation_id=record["operation_id"],
            )
        elif proto == "hysteria":
            result = hysteria_delete_user(
                matches[0],
                on_commit=cleanup_metadata,
                operation_id=record["operation_id"],
            )
            _require_native_delete_commit(
                result,
                protocol="Hysteria 2",
                operation_id=record["operation_id"],
            )
        else:
            result = naiveproxy_delete_user(
                matches[0],
                on_commit=cleanup_metadata,
                operation_id=record["operation_id"],
            )
            _require_native_delete_commit(
                result,
                protocol="NaiveProxy",
                operation_id=record["operation_id"],
            )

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
