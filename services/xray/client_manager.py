"""Модуль управления клиентами Xray (VLESS+Reality).
Содержит функции создания клиентов и перезапуска службы Xray.
"""

import shutil
import subprocess
from copy import deepcopy

from config.paths import XRAY_CONF
from services.native_mutation import (
    NativeJournalPublicationError,
    NativeMutationData,
    NativeMutationResult,
    NativeMutationState,
    NativeRollbackError,
    native_not_committed,
)
from services.xray.config_manager import (
    add_client_to_all_inbounds,
    get_xray_readiness,
    load_xray_config,
)
from services.xray.config_transaction import apply_xray_config
from services.xray_mutation_journal import (
    clear_pending_xray_mutation,
    prepare_xray_mutation,
    set_xray_mutation_phase,
)
from utils.client_operation_lock import client_operation_lock
from utils.logger import logger
from utils.validators import (
    is_username_unique_awg,
    is_username_unique_vless,
    validate_username,
)


def _apply_journaled_create(config: dict, previous: dict, username: str) -> None:
    record = None

    def prepare(current: dict | None, service_state: str) -> None:
        nonlocal record
        if current is None:
            raise RuntimeError(
                "Нельзя журналировать создание без исходной конфигурации Xray"
            )
        if service_state not in {"active", "inactive", "failed", "dead"}:
            raise RuntimeError(
                "Нельзя безопасно журналировать неизвестное состояние службы Xray"
            )
        record = prepare_xray_mutation(
            username,
            current,
            service_was_active=service_state == "active",
        )

    try:
        apply_xray_config(
            config,
            expected_config=previous,
            before_apply=prepare,
        )
    except NativeRollbackError as exc:
        if record is not None and exc.operation_id is None:
            raise NativeRollbackError(
                str(exc),
                exc.rollback_errors,
                operation_id=record["operation_id"],
            ) from exc
        raise
    except Exception as original_error:
        if record is not None:
            try:
                set_xray_mutation_phase(record["operation_id"], "rolled_back")
                try:
                    clear_pending_xray_mutation(record["operation_id"])
                except Exception:
                    # The terminal phase is durable; cleanup can be retried.
                    pass
            except Exception as journal_error:
                raise NativeRollbackError(
                    "Xray mutation rolled back but its journal could not be closed: "
                    f"{journal_error}",
                    (str(journal_error),),
                    operation_id=record["operation_id"],
                ) from original_error
        raise

    if record is not None:
        try:
            set_xray_mutation_phase(record["operation_id"], "committed")
        except Exception as journal_error:
            raise NativeRollbackError(
                "Xray config was applied but durable commit could not be recorded: "
                f"{journal_error}",
                (str(journal_error),),
                operation_id=record["operation_id"],
            ) from journal_error
        try:
            clear_pending_xray_mutation(record["operation_id"])
        except Exception:
            # The durable committed phase is authoritative; cleanup can be retried.
            pass


@client_operation_lock
def xray_add_user(username: str) -> NativeMutationResult:
    """
    Создаёт нового клиента Xray (VLESS+Reality).

    Args:
        username: Имя клиента (латиница, цифры, _ -)

    Returns:
        NativeMutationResult with committed, not-committed or uncertain state.
    """
    try:
        if shutil.which("xray") is None:
            return native_not_committed("❌ Xray не установлен")

        if not XRAY_CONF.is_file():
            return native_not_committed(f"❌ Путь Xray не найден: {XRAY_CONF}")

        if not validate_username(username):
            return native_not_committed("❌ Только латиница, цифры, _ -")

        config = load_xray_config()
        original_config = deepcopy(config)

        ready, problems = get_xray_readiness(config)
        if not ready:
            details = "\n".join(f"• {problem}" for problem in problems)
            return native_not_committed(
                "❌ Конфигурация Xray не готова к созданию клиента.\n\n"
                f"Причина:\n{details}\n\n"
                "⚙️ Настройте config.json и повторите создание клиента."
            )

        # Проверка на существование во всех VLESS inbound'ах
        if not is_username_unique_vless(username):
            return native_not_committed("❌ Уже существует (без учёта регистра)")

        if not is_username_unique_awg(username):
            return native_not_committed("❌ Уже существует (без учёта регистра)")

        # Генерация UUID через xray uuid
        uuid = subprocess.run(
            ["xray", "uuid"], capture_output=True, text=True, check=True
        ).stdout.strip()

        # Добавление во ВСЕ VLESS inbound'ы (дублирование для универсальности)
        added_count = add_client_to_all_inbounds(config, username, uuid)

        if added_count == 0:
            return native_not_committed("🚫 VLESS inbound не найден")

        # Общая транзакция проверяет candidate, сохраняет конфиг и
        # откатывает его, если Xray не поднимается после перезапуска.
        _apply_journaled_create(config, original_config, username)

        return NativeMutationResult(
            True,
            "Xray client created",
            NativeMutationState.COMMITTED,
            data=NativeMutationData(credential=uuid),
        )

    except NativeJournalPublicationError as e:
        logger.error(
            "xray.client.add_journal_publication_uncertain | operation_id=%s",
            e.operation_id,
        )
        return NativeMutationResult(
            False,
            str(e),
            NativeMutationState.UNCERTAIN,
            e.operation_id,
        )
    except NativeRollbackError as e:
        logger.error(
            "xray.client.add_rollback_uncertain | username=%s | error=%s",
            username,
            e,
        )
        return NativeMutationResult(
            False,
            f"❌ Ошибка Xray: {e}",
            NativeMutationState.UNCERTAIN,
            e.operation_id,
        )
    except Exception as e:
        logger.error(
            "xray.client.add_failed | username=%s | error=%s",
            username,
            e,
        )
        return native_not_committed(f"❌ Ошибка Xray: {e}")
