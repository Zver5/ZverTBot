"""Durable fail-closed journal for incomplete VPN cascade recovery."""

from __future__ import annotations

import json
import os
import stat
import uuid
from datetime import datetime, timezone
from pathlib import Path

from config.paths import DATA_DIR
from utils.atomic import atomic_write
from utils.client_operation_lock import client_operation_lock
from utils.logger import logger

JOURNAL_PATH = DATA_DIR / "vpn_cascade_recovery.json"
_SCHEMA_VERSION = 2
_FAILURE_TYPES = {"rollback_failed", "cleanup_failed"}
_MAX_JOURNAL_SIZE = 16 * 1024


def _validate_record(record: object) -> dict:
    if not isinstance(record, dict):
        raise RuntimeError("Журнал восстановления каскада имеет неверный формат")

    schema_version = record.get("schema_version")
    legacy_fields = {
        "schema_version",
        "operation_id",
        "action",
        "chain_id",
        "failure_type",
        "created_at",
        "details",
    }
    current_fields = legacy_fields | {"status"}
    if type(schema_version) is not int or schema_version not in {1, 2}:
        raise RuntimeError("Неизвестная версия журнала восстановления каскада")
    expected_fields = legacy_fields if schema_version == 1 else current_fields
    if set(record) != expected_fields:
        raise RuntimeError("В журнале восстановления каскада неверный набор полей")
    if record.get("action") != "cascade_setup":
        raise RuntimeError("Неизвестная операция в журнале восстановления каскада")

    operation_id = record.get("operation_id")
    if not isinstance(operation_id, str) or len(operation_id) != 32:
        raise RuntimeError("В журнале отсутствует корректный ID операции")
    try:
        if uuid.UUID(hex=operation_id).hex != operation_id:
            raise ValueError("Неканонический UUID")
    except (ValueError, AttributeError) as exc:
        raise RuntimeError("Некорректный ID операции в журнале каскада") from exc

    chain_id = record.get("chain_id")
    if (
        not isinstance(chain_id, str)
        or not chain_id
        or len(chain_id) > 128
        or any(ord(char) < 32 for char in chain_id)
    ):
        raise RuntimeError("В журнале указан некорректный ID каскада")

    status = "recovery_required" if schema_version == 1 else record.get("status")
    if not isinstance(status, str) or status not in {
        "in_progress",
        "recovery_required",
    }:
        raise RuntimeError("В журнале указан неизвестный статус операции")

    failure_type = record.get("failure_type")
    if status == "in_progress":
        if failure_type is not None:
            raise RuntimeError("У незавершённой операции не должно быть типа сбоя")
    elif not isinstance(failure_type, str) or failure_type not in _FAILURE_TYPES:
        raise RuntimeError("В журнале указан неизвестный тип ошибки восстановления")

    created_at = record.get("created_at")
    if not isinstance(created_at, str) or len(created_at) > 64:
        raise RuntimeError("В журнале отсутствует время ошибки восстановления")
    try:
        timestamp = datetime.fromisoformat(created_at)
    except ValueError as exc:
        raise RuntimeError("Некорректное время в журнале восстановления") from exc
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise RuntimeError("Время журнала восстановления должно содержать часовой пояс")

    details = record.get("details")
    if (
        not isinstance(details, str)
        or not details
        or len(details) > 8192
        or any(ord(char) < 32 and char not in "\t\n\r" for char in details)
    ):
        raise RuntimeError("Некорректные диагностические данные журнала каскада")

    normalized = dict(record)
    normalized["status"] = status
    return normalized

def _write_record(record: dict) -> None:
    path = Path(JOURNAL_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, json.dumps(record, indent=2, ensure_ascii=False))
    fd = os.open(
        path,
        os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0),
    )
    try:
        os.fchmod(fd, 0o600)
        os.fsync(fd)
    finally:
        os.close(fd)


def load_pending_cascade_recovery() -> dict | None:
    """Load one strictly validated recovery incident; corruption fails closed."""
    path = Path(JOURNAL_PATH)
    if path.is_symlink():
        raise RuntimeError(
            f"Журнал восстановления каскада не может быть символьной ссылкой: {path}"
        )

    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise RuntimeError(
            f"Не удалось безопасно открыть журнал восстановления каскада: {path}"
        ) from exc

    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise RuntimeError(
                f"Журнал восстановления каскада должен быть обычным файлом: {path}"
            )
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise RuntimeError(
                f"Небезопасный владелец или права журнала восстановления: {path}"
            )
        if info.st_size > _MAX_JOURNAL_SIZE:
            raise RuntimeError("Журнал восстановления каскада слишком велик")
        with os.fdopen(fd, "r", encoding="utf-8") as file:
            fd = -1
            record = json.load(file)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(
            f"Не удалось прочитать журнал восстановления каскада: {path}"
        ) from exc
    finally:
        if fd >= 0:
            os.close(fd)

    return _validate_record(record)



def _new_record(chain_id: str, status: str, failure_type: str | None, details: str):
    details = "".join(
        char if ord(char) >= 32 or char in "\t\n\r" else " "
        for char in details
    ).strip()[:8192]
    if not details:
        raise ValueError("Для журнала восстановления нужны диагностические данные")
    record = {
        "schema_version": 2,
        "operation_id": uuid.uuid4().hex,
        "action": "cascade_setup",
        "chain_id": chain_id,
        "status": status,
        "failure_type": failure_type,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "details": details,
    }
    _validate_record(record)
    return record


def _validate_operation_args(chain_id: str, details: str) -> None:
    if not isinstance(chain_id, str) or not chain_id or len(chain_id) > 128:
        raise ValueError("Некорректный ID каскада для журнала восстановления")
    if not isinstance(details, str) or not details.strip():
        raise ValueError("Для журнала восстановления нужны диагностические данные")


@client_operation_lock
def begin_cascade_operation(chain_id: str, details: str) -> dict:
    """Durably mark a cascade transaction before its first persistent write."""
    _validate_operation_args(chain_id, details)
    pending = load_pending_cascade_recovery()
    if pending is not None:
        raise RuntimeError(
            "Нельзя начать каскад: уже есть незавершённая операция "
            f"{pending['chain_id']} ({pending['status']})"
        )
    record = _new_record(chain_id, "in_progress", None, details)
    _write_record(record)
    logger.info(
        "cascade.operation.started | chain_id=%s | operation_id=%s | journal=%s",
        chain_id,
        record["operation_id"],
        JOURNAL_PATH,
    )
    return record


@client_operation_lock
def complete_cascade_operation(operation_id: str, chain_id: str) -> None:
    """Remove only the matching in-progress record after a successful commit."""
    record = load_pending_cascade_recovery()
    if record is None:
        raise RuntimeError("Журнал незавершённой операции каскада отсутствует")
    if record["operation_id"] != operation_id or record["chain_id"] != chain_id:
        raise RuntimeError("Отказ от завершения чужой операции каскада")
    if record["status"] != "in_progress":
        raise RuntimeError(
            "Нельзя завершить операцию с требованием ручного восстановления"
        )
    _remove_record(chain_id, operation_id, "cascade.operation.completed")


def _remove_record(chain_id: str, operation_id: str, event: str) -> None:
    path = Path(JOURNAL_PATH)
    directory_fd = os.open(
        path.parent,
        os.O_RDONLY | getattr(os, "O_DIRECTORY", 0),
    )
    try:
        path.unlink()
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)
    logger.warning("%s | chain_id=%s | operation_id=%s", event, chain_id, operation_id)


def has_pending_cascade_recovery() -> bool:
    """Return whether Xray mutations must remain blocked."""
    return load_pending_cascade_recovery() is not None


@client_operation_lock
def record_cascade_recovery_required(
    chain_id: str,
    failure_type: str,
    details: str,
    operation_id: str | None = None,
) -> dict:
    """Promote this operation's intent to a durable manual-recovery incident."""
    _validate_operation_args(chain_id, details)
    if not isinstance(failure_type, str) or failure_type not in _FAILURE_TYPES:
        raise ValueError("Неизвестный тип ошибки восстановления каскада")

    pending = load_pending_cascade_recovery()
    if pending is None:
        if operation_id is not None:
            raise RuntimeError(
                "Журнал операции исчез до фиксации ошибки восстановления"
            )
        record = _new_record(chain_id, "recovery_required", failure_type, details)
    else:
        if (
            pending["chain_id"] != chain_id
            or pending["operation_id"] != operation_id
            or pending["status"] != "in_progress"
        ):
            raise RuntimeError(
                "Нельзя перезаписать чужую или уже заблокированную операцию каскада"
            )
        record = dict(pending)
        record["status"] = "recovery_required"
        record["failure_type"] = failure_type
        record["details"] = "".join(
            char if ord(char) >= 32 or char in "\t\n\r" else " "
            for char in details
        ).strip()[:8192]
        _validate_record(record)

    _write_record(record)
    logger.critical(
        "cascade.recovery.required | chain_id=%s | failure_type=%s | journal=%s",
        chain_id,
        failure_type,
        JOURNAL_PATH,
    )
    return record

@client_operation_lock(allow_pending_delete=True)
def clear_pending_cascade_recovery(operation_id: str, chain_id: str) -> None:
    """Clear the journal only after an operator has manually verified recovery."""
    record = load_pending_cascade_recovery()
    if record is None:
        return
    if (
        record["operation_id"] != operation_id
        or record["chain_id"] != chain_id
    ):
        raise RuntimeError("Отказ от очистки чужой записи журнала восстановления")

    if record["status"] not in {"in_progress", "recovery_required"}:
        raise RuntimeError("Неизвестный статус журнала восстановления")
    _remove_record(chain_id, operation_id, "cascade.recovery.acknowledged")
