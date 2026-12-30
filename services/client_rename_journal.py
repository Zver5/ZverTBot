"""Durable journal and roll-forward recovery for client renames."""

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

JOURNAL_PATH = DATA_DIR / "client_rename_journal.json"
_SCHEMA_VERSION = 1
_PROTOCOLS = {"vless", "awg", "hysteria", "naiveproxy"}
_PHASES = {"prepared", "committed"}
_MAX_JOURNAL_SIZE = 4096


def _validate_record(record: object) -> dict:
    if not isinstance(record, dict):
        raise RuntimeError("Журнал переименования имеет некорректный формат")
    if (
        type(record.get("schema_version")) is not int
        or record["schema_version"] != _SCHEMA_VERSION
    ):
        raise RuntimeError("Неизвестная версия журнала переименования")
    if record.get("action") != "rename_client":
        raise RuntimeError("Неизвестная операция в журнале переименования")

    operation_id = record.get("operation_id")
    if not isinstance(operation_id, str) or len(operation_id) != 32:
        raise RuntimeError("В журнале отсутствует корректный идентификатор операции")
    try:
        if uuid.UUID(hex=operation_id).hex != operation_id:
            raise ValueError("Неканонический UUID")
    except (ValueError, AttributeError) as exc:
        raise RuntimeError("Некорректный идентификатор операции") from exc

    for field in ("old_name", "new_name"):
        value = record.get(field)
        if (
            not isinstance(value, str)
            or not value
            or len(value) > 256
            or any(ord(char) < 32 for char in value)
        ):
            raise RuntimeError(f"В журнале указано некорректное поле {field}")

    if record["old_name"] == record["new_name"]:
        raise RuntimeError("Старое и новое имя клиента совпадают")

    protocols = record.get("protocols")
    if not isinstance(protocols, list) or any(
        not isinstance(item, str) or item not in _PROTOCOLS for item in protocols
    ):
        raise RuntimeError("В журнале указан некорректный список протоколов")
    if len(protocols) != len(set(protocols)):
        raise RuntimeError("В журнале повторяется протокол")

    if "awg" in protocols:
        public_key = record.get("awg_public_key")
        if (
            not isinstance(public_key, str)
            or not public_key
            or len(public_key) > 256
            or any(ord(char) < 33 or char.isspace() for char in public_key)
        ):
            raise RuntimeError("В журнале AWG отсутствует корректный PublicKey")
    elif "awg_public_key" in record:
        raise RuntimeError("Поле AWG недопустимо без протокола AWG")

    if not isinstance(record.get("phase"), str) or record["phase"] not in _PHASES:
        raise RuntimeError("В журнале указана неизвестная фаза операции")
    for field in (
        "usage_present",
        "bindings_present",
        "bindings_target_present",
    ):
        if type(record.get(field)) is not bool:
            raise RuntimeError(f"В журнале отсутствует корректный флаг {field}")

    created_at = record.get("created_at")
    if not isinstance(created_at, str):
        raise RuntimeError("В журнале отсутствует время создания операции")
    try:
        timestamp = datetime.fromisoformat(created_at)
    except ValueError as exc:
        raise RuntimeError(
            "В журнале указано некорректное время создания операции"
        ) from exc
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise RuntimeError(
            "Время создания операции должно содержать часовой пояс"
        )

    allowed = {
        "schema_version",
        "operation_id",
        "action",
        "old_name",
        "new_name",
        "protocols",
        "awg_public_key",
        "phase",
        "created_at",
        "usage_present",
        "bindings_present",
        "bindings_target_present",
    }
    if set(record) - allowed:
        raise RuntimeError(
            "В журнале переименования присутствуют неизвестные поля"
        )
    return record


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


def load_pending_rename() -> dict | None:
    path = Path(JOURNAL_PATH)
    if path.is_symlink():
        raise RuntimeError(
            f"Журнал переименования не может быть символьной ссылкой: {path}"
        )
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise RuntimeError(
            f"Не удалось безопасно открыть журнал переименования: {path}"
        ) from exc

    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise RuntimeError(
                f"Журнал переименования должен быть обычным файлом: {path}"
            )
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise RuntimeError(
                f"Небезопасный владелец или права журнала переименования: {path}"
            )
        if info.st_size > _MAX_JOURNAL_SIZE:
            raise RuntimeError(f"Журнал переименования слишком велик: {path}")
        with os.fdopen(fd, "r", encoding="utf-8") as file:
            fd = -1
            record = json.load(file)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(
            f"Не удалось прочитать журнал переименования: {path}"
        ) from exc
    finally:
        if fd >= 0:
            os.close(fd)
    return _validate_record(record)


def has_pending_rename() -> bool:
    return load_pending_rename() is not None


def prepare_rename(
    old_name: str,
    new_name: str,
    protocols: list[str],
    *,
    awg_public_key: str | None = None,
    usage_present: bool = False,
    bindings_present: bool = False,
    bindings_target_present: bool = False,
) -> dict:
    record = {
        "schema_version": _SCHEMA_VERSION,
        "operation_id": uuid.uuid4().hex,
        "action": "rename_client",
        "old_name": old_name,
        "new_name": new_name,
        "protocols": list(protocols),
        "phase": "prepared",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "usage_present": usage_present,
        "bindings_present": bindings_present,
        "bindings_target_present": bindings_target_present,
    }
    if awg_public_key is not None:
        record["awg_public_key"] = awg_public_key
    _validate_record(record)
    pending = load_pending_rename()
    if pending is not None:
        raise RuntimeError(
            "Есть незавершённое переименование клиента "
            f"{pending['old_name']!r} → {pending['new_name']!r}. "
            "Сначала выполните восстановление."
        )
    _write_record(record)
    return record


def commit_rename(operation_id: str) -> None:
    record = load_pending_rename()
    if record is None or record["operation_id"] != operation_id:
        raise RuntimeError("Журнал переименования изменился во время операции")
    record["phase"] = "committed"
    _write_record(record)


def clear_pending_rename(operation_id: str) -> None:
    record = load_pending_rename()
    if record is None:
        return
    if record["operation_id"] != operation_id:
        raise RuntimeError("Отказ от удаления чужой записи журнала переименования")
    if record["phase"] != "committed":
        raise RuntimeError("Нельзя очистить журнал до фиксации переименования")

    path = Path(JOURNAL_PATH)
    directory_fd = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        path.unlink()
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


@client_operation_lock(allow_pending_delete=True)
def recover_pending_client_rename() -> bool:
    """Finish an administrator-confirmed rename before handlers and collectors start."""
    record = load_pending_rename()
    if record is None:
        return False

    operation_id = record["operation_id"]
    if record["phase"] != "committed":
        from services.client_service import _recover_client_rename

        _recover_client_rename(record)
        commit_rename(operation_id)

    clear_pending_rename(operation_id)
    from utils.logger import logger

    logger.warning(
        "client.rename.recovery.completed | old_name=%s | new_name=%s",
        record["old_name"],
        record["new_name"],
    )
    return True
