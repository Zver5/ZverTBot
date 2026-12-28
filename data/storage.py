"""Модуль работы с JSON-файлами данных бота.

Централизует все операции load/save для:
- pending_bindings.json
- client_bindings.json
- bot_stats.json
- awg_users.json
- bot_history.json
"""

import copy
import fcntl
import json
import os
import shutil
import tempfile
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from config import BOT_TZ
from config.paths import (
    AWG_USERS_JSON,
    BOT_HISTORY,
    BOT_STATS_FILE,
    CLIENT_BINDINGS,
    PENDING_BINDINGS,
    TICKETS_JSON,
)
from utils.logger import logger
from utils.perf import profile


class StorageCorruptionError(RuntimeError):
    """Raised when a JSON store is unreadable or has an unexpected shape."""


def _lock_path(path: str | os.PathLike) -> Path:
    target = Path(path)
    return target.with_name(f".{target.name}.lock")


@contextmanager
def _file_lock(path: str | os.PathLike, *, exclusive: bool):
    """Lock a stable sidecar file, not the inode replaced by os.replace()."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    lock_path = _lock_path(target)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(fd, "r+") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _preserve_corrupt_file(path: Path) -> Path | None:
    """Preserve an unreadable or structurally invalid JSON file unchanged."""
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    preserved = path.with_name(
        f"{path.name}.corrupt-{timestamp}-{uuid.uuid4().hex[:8]}"
    )
    try:
        shutil.copy2(path, preserved)
    except OSError as error:
        logger.error(
            "storage.corrupt.preserve_failed | path=%s | error=%s",
            path,
            error,
        )
        return None
    return preserved


def _read_json_unlocked(path: Path, default):
    if not path.exists():
        return copy.deepcopy(default)

    try:
        with path.open(encoding="utf-8") as file:
            data = json.load(file)
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        preserved = _preserve_corrupt_file(path)
        preservation = (
            f"original preserved at {preserved}"
            if preserved is not None
            else "failed to preserve original file"
        )
        raise StorageCorruptionError(
            f"JSON store is corrupted: {path}; {preservation}"
        ) from error

    if not isinstance(data, type(default)):
        preserved = _preserve_corrupt_file(path)
        preservation = (
            f"original preserved at {preserved}"
            if preserved is not None
            else "failed to preserve original file"
        )
        raise StorageCorruptionError(
            f"Unexpected JSON root type in {path}: expected "
            f"{type(default).__name__}, got {type(data).__name__}; "
            f"{preservation}"
        )
    return data


def _write_json_unlocked(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(data, file, indent=2, ensure_ascii=False)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp_path, path)
        # Persist the directory entry update as well as the file contents.
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except Exception:
        try:
            if os.path.exists(temp_path):
                os.remove(temp_path)
        except OSError as cleanup_error:
            logger.error(
                "storage.save.cleanup_failed | path=%s | error=%s",
                path,
                cleanup_error,
            )
        raise


def _load_json(path: str, default):
    """Load JSON under a stable lock; corrupt stores fail closed."""
    target = Path(path)
    try:
        with _file_lock(target, exclusive=True):
            if not target.exists():
                _write_json_unlocked(target, copy.deepcopy(default))
                return copy.deepcopy(default)
            return _read_json_unlocked(target, default)
    except StorageCorruptionError as error:
        logger.error("storage.load.corrupt | path=%s | error=%s", path, error)
        raise
    except Exception as error:
        logger.error("storage.load.failed | path=%s | error=%s", path, error)
        raise


def _save_json(path: str, data):
    """Atomically save JSON while holding a stable exclusive sidecar lock."""
    target = Path(path)
    try:
        with _file_lock(target, exclusive=True):
            _write_json_unlocked(target, data)
    except Exception as error:
        logger.error("storage.save.failed | path=%s | error=%s", path, error)
        raise


def update_json(path: str | os.PathLike, default, updater):
    """Atomically perform a read-modify-write transaction on one JSON store.

    The updater receives the current value and must return the replacement.
    The lock is held across the complete transaction, including os.replace().
    """
    target = Path(path)
    try:
        with _file_lock(target, exclusive=True):
            current = _read_json_unlocked(target, default)
            updated = updater(current)
            _write_json_unlocked(target, updated)
            return updated
    except StorageCorruptionError as error:
        logger.error("storage.update.corrupt | path=%s | error=%s", path, error)
        raise
    except Exception as error:
        logger.error("storage.update.failed | path=%s | error=%s", path, error)
        raise


# =====================================================================
# Pending bindings
# =====================================================================


def load_pending_bindings():
    """Загрузка заявок на привязку."""
    return _load_json(PENDING_BINDINGS, {})


def save_pending_bindings(data):
    """Сохранение заявок на привязку."""
    _save_json(PENDING_BINDINGS, data)


# =====================================================================
# Client bindings
# =====================================================================


@profile()
def load_client_bindings():
    """Загрузка активных привязок."""
    return _load_json(CLIENT_BINDINGS, {})


@profile()
def save_client_bindings(data):
    """Сохранение активных привязок."""
    _save_json(CLIENT_BINDINGS, data)


# =====================================================================
# Tickets (support system)
# =====================================================================


@profile()
def load_tickets():
    """Загрузка тикетов поддержки."""
    return _load_json(TICKETS_JSON, {})


@profile()
def save_tickets(data):
    """Сохранение тикетов поддержки."""
    _save_json(TICKETS_JSON, data)


# =====================================================================
# AWG registry
# =====================================================================


@profile()
def load_awg_registry():
    """Загрузка реестра AWG."""
    return _load_json(AWG_USERS_JSON, {})


@profile()
def save_awg_registry(data):
    """Сохранение реестра AWG."""
    _save_json(AWG_USERS_JSON, data)


# =====================================================================
# Statistics
# =====================================================================


def load_stats():
    """Загрузка статистики использования бота."""
    default = {
        "commands": {},
        "start_date": datetime.now(BOT_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "total_commands": 0,
    }

    stats = _load_json(BOT_STATS_FILE, default)
    if not isinstance(stats, dict):
        raise StorageCorruptionError(
            f"Unexpected statistics structure in {BOT_STATS_FILE}"
        )

    stats.setdefault("commands", {})
    stats.setdefault("start_date", default["start_date"])
    stats.setdefault("total_commands", 0)

    return stats


def save_stats(stats):
    """Сохранение статистики использования бота."""
    _save_json(BOT_STATS_FILE, stats)


def record_stat_action(action: str):
    """Atomically increments a command or callback counter across processes."""
    if not isinstance(action, str) or not action.strip():
        return

    action = action.strip()
    default = {
        "commands": {},
        "start_date": datetime.now(BOT_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "total_commands": 0,
    }

    def increment(stats):
        commands = stats.get("commands")
        if not isinstance(commands, dict):
            commands = {}

        try:
            count = int(commands.get(action, 0))
        except (TypeError, ValueError):
            count = 0
        commands[action] = count + 1

        try:
            total = int(stats.get("total_commands", 0))
        except (TypeError, ValueError):
            total = 0

        stats["commands"] = commands
        stats["total_commands"] = total + 1
        stats.setdefault("start_date", default["start_date"])
        return stats

    update_json(BOT_STATS_FILE, default, increment)


# =====================================================================
# History
# =====================================================================


def load_history(history_path: str = BOT_HISTORY) -> list:
    """Загрузка истории действий бота."""
    return _load_json(history_path, [])


def save_history(history: list, history_path: str = BOT_HISTORY):
    """
    Сохранение истории действий бота.

    Хранятся только последние 100 записей.
    """
    _save_json(history_path, history[-100:])


# =====================================================================
# Callback history
# =====================================================================
