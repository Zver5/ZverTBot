"""Модуль управления клиентами AmneziaWG.
Содержит функции создания и удаления клиентов.
Работает с реестром awg_users.json, running config и awg0.conf.
"""

import shutil
import subprocess

from config.paths import AWG_CONF
from data.storage import load_awg_registry, save_awg_registry
from services.awg.config_generator import awg_get_config
from services.awg.config_manager import (
    add_peer_to_config,
    get_awg_readiness,
    load_awg_config,
    parse_awg_peers,
    remove_peer_from_config,
    save_awg_config,
    validate_awg_client_config,
)
from services.awg.ip_manager import find_free_awg_ip
from services.awg_mutation_journal import (
    clear_pending_awg_mutation,
    prepare_awg_mutation,
    remove_awg_runtime_peer,
    set_awg_mutation_phase,
)
from services.native_mutation import (
    NativeJournalPublicationError,
    NativeMutationData,
    NativeMutationResult,
    NativeMutationState,
    native_not_committed,
)
from utils.client_operation_lock import client_operation_lock
from utils.logger import logger
from utils.validators import (
    is_username_unique_awg,
    is_username_unique_vless,
    validate_username,
)


@client_operation_lock
def awg_add_user(username: str) -> NativeMutationResult:
    """Create an AWG peer across runtime, persistent config and registry."""
    original_registry = None
    original_config = None
    registry_may_have_changed = False
    runtime_may_have_changed = False
    config_may_have_changed = False
    journal_record = None

    try:
        if not validate_username(username):
            return native_not_committed("❌ Некорректное имя клиента")
        if not is_username_unique_awg(username):
            return native_not_committed("❌ Уже существует (без учёта регистра)")
        if not is_username_unique_vless(username):
            return native_not_committed("❌ Уже существует (без учёта регистра)")
        if shutil.which("awg") is None:
            return native_not_committed("❌ AWG не установлен")
        if not AWG_CONF.is_file():
            return native_not_committed(f"❌ Путь AWG не найден: {AWG_CONF}")

        original_config = load_awg_config()
        ready, problems = get_awg_readiness(original_config)
        if not ready:
            details = "\n".join(f"• {problem}" for problem in problems)
            return native_not_committed(
                "❌ Конфигурация AWG не готова к созданию клиента.\n\n"
                f"Причина:\n{details}\n\n"
                "⚙️ Настройте awg0.conf и повторите создание клиента."
            )

        original_registry = load_awg_registry()
        if not isinstance(original_registry, dict):
            raise ValueError("Некорректный реестр клиентов AWG")
        if any(
            isinstance(name, str) and name.casefold() == username.casefold()
            for name in original_registry
        ):
            return native_not_committed("❌ Уже существует (без учёта регистра)")

        private_key = subprocess.run(
            ["awg", "genkey"], capture_output=True, text=True, check=True
        ).stdout.strip()
        public_key = subprocess.run(
            ["awg", "pubkey"],
            input=private_key,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        if not private_key or not public_key:
            raise RuntimeError("AWG не сгенерировал ключи клиента")

        ip = find_free_awg_ip()
        if not ip:
            return native_not_committed("❌ Нет свободных IP (8-99)")

        journal_record = prepare_awg_mutation(
            username,
            public_key,
            ip,
            original_config,
            original_registry,
        )

        # Mark each store as potentially changed before invoking it: a failed
        # command/write can still have partially applied its side effect.
        runtime_may_have_changed = True
        runtime_result = subprocess.run(
            ["awg", "set", "awg0", "peer", public_key, "allowed-ips", f"{ip}/32"],
            capture_output=True,
            text=True,
        )
        if getattr(runtime_result, "returncode", 0) != 0:
            raise RuntimeError(
                "Ошибка AWG runtime: "
                f"{getattr(runtime_result, 'stderr', '')}"
            )

        config_may_have_changed = True
        add_peer_to_config(username, public_key, ip)

        updated_registry = dict(original_registry)
        updated_registry[username] = {
            "privkey": private_key,
            "pubkey": public_key,
            "ip": ip,
        }
        registry_may_have_changed = True
        save_awg_registry(updated_registry)

        # Export the exact client config before the transaction is committed.
        # If export fails, compensate runtime/config/registry while the durable
        # prepared journal is still available for startup reconciliation.
        client_config = awg_get_config(username)
        if not isinstance(client_config, str) or not client_config.strip():
            raise RuntimeError("Не удалось сформировать конфигурацию клиента AWG")
        validate_awg_client_config(client_config, ip)

        try:
            set_awg_mutation_phase(journal_record["operation_id"], "committed")
        except Exception as journal_error:
            return NativeMutationResult(
                False,
                "❌ Клиент AWG создан, но фиксация журнала не удалась: "
                f"{journal_error}",
                NativeMutationState.UNCERTAIN,
                journal_record["operation_id"],
            )
        try:
            clear_pending_awg_mutation(journal_record["operation_id"])
        except Exception:
            # The durable committed phase is authoritative; cleanup can be retried.
            pass

        logger.info("awg.client.created | username=%s | ip=%s", username, ip)
        return NativeMutationResult(
            True,
            "AWG client created",
            NativeMutationState.COMMITTED,
            data=NativeMutationData(
                assigned_address=ip,
                client_config=client_config,
            ),
        )

    except NativeJournalPublicationError as error:
        logger.error(
            "awg.client.add_journal_publication_uncertain | operation_id=%s",
            error.operation_id,
        )
        return NativeMutationResult(
            False,
            "AWG create journal publication is uncertain; recovery required",
            NativeMutationState.UNCERTAIN,
            error.operation_id,
        )
    except Exception as error:
        rollback_errors: list[str] = []

        if registry_may_have_changed and original_registry is not None:
            try:
                save_awg_registry(original_registry)
            except Exception as rollback_error:
                rollback_errors.append(f"реестр: {rollback_error}")

        if config_may_have_changed and original_config is not None:
            try:
                save_awg_config(original_config)
            except Exception as rollback_error:
                rollback_errors.append(f"awg0.conf: {rollback_error}")

        if runtime_may_have_changed and "public_key" in locals():
            try:
                remove_awg_runtime_peer(public_key)
            except Exception as rollback_error:
                rollback_errors.append(f"runtime: {rollback_error}")

        if not rollback_errors and journal_record is not None:
            try:
                set_awg_mutation_phase(journal_record["operation_id"], "rolled_back")
                try:
                    clear_pending_awg_mutation(journal_record["operation_id"])
                except Exception:
                    # The terminal phase is durable; cleanup can be retried.
                    pass
            except Exception as journal_error:
                rollback_errors.append(f"journal: {journal_error}")

        logger.error(
            "awg.client.add_failed | username=%s | error=%s | rollback_errors=%s",
            username,
            error,
            rollback_errors,
        )
        if rollback_errors:
            return NativeMutationResult(
                False,
                f"❌ Ошибка AWG: {error!s}; ошибки отката: "
                + "; ".join(rollback_errors),
                NativeMutationState.UNCERTAIN,
                journal_record["operation_id"] if journal_record else None,
            )
        return native_not_committed(f"❌ Ошибка AWG: {error!s}")


@client_operation_lock
def awg_del_user(
    username: str,
    *,
    on_commit=None,
    operation_id: str | None = None,
) -> NativeMutationResult:
    """Delete an AWG peer and compensate every completed step on failure."""
    try:
        original_registry = load_awg_registry()
        matching_names = [
            name
            for name in original_registry
            if isinstance(name, str) and name.casefold() == username.casefold()
        ]
        if len(matching_names) > 1:
            return native_not_committed(
                "❌ В реестре AWG найдено несколько клиентов с таким именем"
            )
        if not matching_names:
            return native_not_committed("❌ Не найден")
        actual_username = matching_names[0]

        peer = original_registry[actual_username]
        pub = peer.get("pubkey")
        if not pub:
            return native_not_committed("❌ Нет PublicKey")

        original_config = load_awg_config()
        configured_peers = [
            item for item in parse_awg_peers(original_config) if item.public_key == pub
        ]
        if len(configured_peers) > 1:
            return native_not_committed(
                "❌ В awg0.conf найдено несколько peer с этим PublicKey"
            )

        # Prefer the persistent config as the source of truth. Older registry
        # entries may not contain an IP, but the peer block does.
        configured_peer = configured_peers[0] if configured_peers else None
        ip = (
            configured_peer.allowed_ip
            if configured_peer and configured_peer.allowed_ip
            else peer.get("ip")
        )
        if not ip:
            return native_not_committed("❌ Нет IP клиента для безопасного отката")
        ip = str(ip).split("/", 1)[0]

        updated_registry = dict(original_registry)
        del updated_registry[actual_username]

        runtime_removed = False
        config_may_have_changed = False
        registry_may_have_changed = False

        def rollback() -> list[str]:
            errors = []
            if registry_may_have_changed:
                try:
                    save_awg_registry(original_registry)
                except Exception as exc:
                    errors.append(f"реестр: {exc}")
            if config_may_have_changed:
                try:
                    save_awg_config(original_config)
                except Exception as exc:
                    errors.append(f"awg0.conf: {exc}")
            if runtime_removed:
                try:
                    result = subprocess.run(
                        [
                            "awg", "set", "awg0", "peer", pub,
                            "allowed-ips", f"{ip}/32",
                        ],
                        capture_output=True,
                        text=True,
                    )
                    if getattr(result, "returncode", 0) != 0:
                        error = (
                            getattr(result, "stderr", "")
                            or "команда завершилась с ошибкой"
                        )
                        logger.error(
                            "awg.runtime.rollback_failed | username=%s | error=%s",
                            actual_username,
                            error,
                        )
                        errors.append(f"runtime: {error}")
                except Exception as exc:
                    errors.append(f"runtime: {exc}")
            return errors

        result = subprocess.run(
            ["awg", "set", "awg0", "peer", pub, "remove"],
            capture_output=True,
            text=True,
        )
        if getattr(result, "returncode", 0) != 0:
            return native_not_committed(
                f"❌ Ошибка AWG runtime: {getattr(result, 'stderr', '')}"
            )
        runtime_removed = True

        config_may_have_changed = True
        if not remove_peer_from_config(pub):
            logger.error(
                "awg.config.delete_failed | username=%s | reason=%s",
                actual_username,
                "peer_not_removed",
            )
            rollback_errors = rollback()
            details = (
                f"; ошибки отката: {'; '.join(rollback_errors)}"
                if rollback_errors else ""
            )
            if rollback_errors:
                return NativeMutationResult(
                    False,
                    f"❌ Ошибка удаления из awg0.conf{details}",
                    NativeMutationState.UNCERTAIN,
                    operation_id,
                )
            return native_not_committed(
                f"❌ Ошибка удаления из awg0.conf{details}"
            )

        registry_may_have_changed = True
        save_awg_registry(updated_registry)

        if on_commit is not None:
            on_commit()

        logger.info("awg.client.deleted | username=%s", actual_username)
        return NativeMutationResult(
            True,
            "Удалён",
            NativeMutationState.COMMITTED,
        )

    except Exception as e:
        rollback_errors = rollback() if "rollback" in locals() else []
        logger.error(
            "awg.client.delete_failed | username=%s | error=%s",
            actual_username if "actual_username" in locals() else username,
            e,
        )
        details = (
            f"; ошибки отката: {'; '.join(rollback_errors)}"
            if rollback_errors else ""
        )
        if rollback_errors:
            return NativeMutationResult(
                False,
                f"❌ Ошибка AWG: {e!s}{details}",
                NativeMutationState.UNCERTAIN,
                operation_id,
            )
        return native_not_committed(f"❌ Ошибка AWG: {e!s}{details}")
