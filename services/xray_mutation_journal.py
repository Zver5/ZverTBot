"""Durable write-ahead recovery journal for Xray client creation."""

from __future__ import annotations

import json
import os
import stat
import uuid
from datetime import datetime, timezone
from pathlib import Path

from config.paths import DATA_DIR
from services.native_mutation import NativeJournalPublicationError
from utils.atomic import atomic_write
from utils.client_operation_lock import client_operation_lock

JOURNAL_PATH = DATA_DIR / "xray_mutation_journal.json"
SNAPSHOT_DIR = DATA_DIR / "xray_mutation_snapshots"
_SCHEMA_VERSION = 1
_PHASES = {"prepared", "committed", "rolled_back"}
_MAX_JOURNAL_SIZE = 16 * 1024
_MAX_SNAPSHOT_SIZE = 4 * 1024 * 1024


def _validate_record(record: object) -> dict:
    if not isinstance(record, dict):
        raise RuntimeError("Журнал Xray mutation имеет некорректный формат")
    if (
        type(record.get("schema_version")) is not int
        or record["schema_version"] != _SCHEMA_VERSION
    ):
        raise RuntimeError("Неизвестная версия журнала Xray mutation")
    operation_id = record.get("operation_id")
    try:
        if (
            not isinstance(operation_id, str)
            or uuid.UUID(hex=operation_id).hex != operation_id
        ):
            raise ValueError("invalid id")
    except (ValueError, AttributeError) as exc:
        raise RuntimeError("Некорректный operation_id в журнале Xray mutation") from exc
    if record.get("protocol") != "vless" or record.get("operation") != "create":
        raise RuntimeError("Неизвестная операция в журнале Xray mutation")
    username = record.get("username")
    if (
        not isinstance(username, str)
        or not username
        or len(username) > 256
        or any(ord(char) < 32 for char in username)
    ):
        raise RuntimeError("Некорректное имя клиента в журнале Xray mutation")
    if not isinstance(record.get("phase"), str) or record["phase"] not in _PHASES:
        raise RuntimeError("Некорректная фаза журнала Xray mutation")
    if type(record.get("service_was_active")) is not bool:
        raise RuntimeError("Некорректное состояние службы в журнале Xray mutation")
    if record.get("snapshot_file") != f"{operation_id}.json":
        raise RuntimeError("Некорректная ссылка на snapshot Xray mutation")
    created_at = record.get("created_at")
    if not isinstance(created_at, str):
        raise RuntimeError("В журнале Xray mutation отсутствует created_at")
    try:
        timestamp = datetime.fromisoformat(created_at)
    except ValueError as exc:
        raise RuntimeError("Некорректный created_at в журнале Xray mutation") from exc
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise RuntimeError("created_at должен содержать часовой пояс")
    allowed = {
        "schema_version",
        "operation_id",
        "protocol",
        "operation",
        "username",
        "phase",
        "service_was_active",
        "snapshot_file",
        "created_at",
    }
    if set(record) != allowed:
        raise RuntimeError("В журнале Xray mutation отсутствуют или лишние поля")
    return record


def _read_private_json(path: Path, *, max_size: int, description: str) -> dict:
    if path.is_symlink():
        raise RuntimeError(f"{description} не может быть символьной ссылкой: {path}")
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        raise
    except OSError as exc:
        raise RuntimeError(
            f"Не удалось безопасно открыть {description}: {path}"
        ) from exc
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) & 0o077
            or info.st_size > max_size
        ):
            raise RuntimeError(f"Небезопасный файл {description}: {path}")
        with os.fdopen(fd, "r", encoding="utf-8") as file:
            fd = -1
            value = json.load(file)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Не удалось прочитать {description}: {path}") from exc
    finally:
        if fd >= 0:
            os.close(fd)
    if not isinstance(value, dict):
        raise RuntimeError(f"{description} должен содержать JSON object")
    return value


def load_pending_xray_mutation() -> dict | None:
    try:
        record = _read_private_json(
            Path(JOURNAL_PATH),
            max_size=_MAX_JOURNAL_SIZE,
            description="журнал Xray mutation",
        )
    except FileNotFoundError:
        return None
    return _validate_record(record)


def has_pending_xray_mutation() -> bool:
    record = load_pending_xray_mutation()
    return record is not None and record["phase"] == "prepared"


def _snapshot_path(record: dict) -> Path:
    snapshot_dir = Path(SNAPSHOT_DIR)
    if snapshot_dir.is_symlink() or not snapshot_dir.is_dir():
        raise RuntimeError(
            f"Небезопасный каталог snapshot Xray mutation: {snapshot_dir}"
        )
    info = snapshot_dir.stat()
    if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise RuntimeError(
            f"Небезопасные права каталога snapshot Xray mutation: {snapshot_dir}"
        )
    return snapshot_dir / record["snapshot_file"]


def load_xray_snapshot(record: dict) -> dict:
    record = _validate_record(record)
    snapshot = _read_private_json(
        _snapshot_path(record),
        max_size=_MAX_SNAPSHOT_SIZE,
        description="snapshot Xray mutation",
    )
    from services.xray.config_manager import validate_xray_config_structure

    if not validate_xray_config_structure(snapshot):
        raise RuntimeError("Snapshot Xray mutation имеет некорректную структуру")
    return snapshot


def prepare_xray_mutation(
    username: str,
    previous_config: dict,
    *,
    service_was_active: bool,
) -> dict:
    if (
        not isinstance(username, str)
        or not username
        or len(username) > 256
        or any(ord(char) < 32 for char in username)
    ):
        raise ValueError("Некорректное имя клиента")
    if type(service_was_active) is not bool:
        raise ValueError("service_was_active должен быть bool")
    from services.xray.config_manager import validate_xray_config_structure

    if not validate_xray_config_structure(previous_config):
        raise ValueError("Нельзя журналировать некорректный snapshot Xray")
    pending = load_pending_xray_mutation()
    if pending is not None:
        if pending["phase"] in {"committed", "rolled_back"}:
            clear_pending_xray_mutation(pending["operation_id"])
        else:
            raise RuntimeError("Есть незавершённая мутация Xray")

    operation_id = uuid.uuid4().hex
    snapshot_dir = Path(SNAPSHOT_DIR)
    if snapshot_dir.is_symlink():
        raise RuntimeError(
            f"Каталог snapshot не может быть символьной ссылкой: {snapshot_dir}"
        )
    snapshot_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = snapshot_dir.stat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
        raise RuntimeError(
            f"Небезопасный каталог snapshot Xray mutation: {snapshot_dir}"
        )
    os.chmod(snapshot_dir, 0o700)
    snapshot_path = snapshot_dir / f"{operation_id}.json"
    atomic_write(
        snapshot_path,
        json.dumps(previous_config, indent=2, ensure_ascii=False) + "\n",
        mode=0o600,
    )
    record = {
        "schema_version": _SCHEMA_VERSION,
        "operation_id": operation_id,
        "protocol": "vless",
        "operation": "create",
        "username": username,
        "phase": "prepared",
        "service_was_active": service_was_active,
        "snapshot_file": snapshot_path.name,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    _validate_record(record)
    path = Path(JOURNAL_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        atomic_write(
            path,
            json.dumps(record, indent=2, ensure_ascii=False) + "\n",
            mode=0o600,
        )
    except Exception as exc:
        # atomic_write may fail after os.replace(), for example when the
        # directory fsync fails. Keep the snapshot whenever publication may
        # have happened; deleting it could strand a visible journal.
        try:
            published_record = load_pending_xray_mutation()
        except Exception:
            published_record = None
            publication_uncertain = True
        else:
            publication_uncertain = (
                published_record is not None
                and published_record["operation_id"] == operation_id
            )
        if publication_uncertain:
            raise NativeJournalPublicationError(operation_id) from exc
        snapshot_path.unlink(missing_ok=True)
        raise
    return record


def set_xray_mutation_phase(operation_id: str, phase: str) -> None:
    if phase not in _PHASES:
        raise ValueError(f"Неизвестная фаза Xray mutation: {phase}")
    record = load_pending_xray_mutation()
    if record is None or record["operation_id"] != operation_id:
        raise RuntimeError("Журнал Xray mutation изменился во время операции")
    if record["phase"] != "prepared" and record["phase"] != phase:
        raise RuntimeError("Недопустимый переход фазы Xray mutation")
    record["phase"] = phase
    atomic_write(
        Path(JOURNAL_PATH),
        json.dumps(record, indent=2, ensure_ascii=False) + "\n",
        mode=0o600,
    )


def clear_pending_xray_mutation(operation_id: str) -> None:
    record = load_pending_xray_mutation()
    if record is None:
        return
    if record["operation_id"] != operation_id:
        raise RuntimeError("Отказ от очистки чужого журнала mutation")
    if record["phase"] not in {"committed", "rolled_back"}:
        raise RuntimeError("Нельзя очистить незавершённый журнал mutation")

    # Remove the secret-bearing snapshot first. If the process stops here,
    # the terminal journal remains and the next startup can retry cleanup.
    snapshot_dir = Path(SNAPSHOT_DIR)
    if snapshot_dir.is_symlink():
        raise RuntimeError(
            f"Каталог snapshot не может быть символьной ссылкой: {snapshot_dir}"
        )
    if snapshot_dir.exists():
        snapshot_path = _snapshot_path(record)
        snapshot_path.unlink(missing_ok=True)
        snapshot_fd = os.open(
            snapshot_dir,
            os.O_RDONLY | getattr(os, "O_DIRECTORY", 0),
        )
        try:
            os.fsync(snapshot_fd)
        finally:
            os.close(snapshot_fd)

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

@client_operation_lock(
    allow_pending_delete=True,
    allow_pending_rename=True,
    allow_pending_mutation=True,
)
def recover_pending_xray_mutation() -> bool:
    """Restore the pre-create Xray config and service state after interruption."""
    record = load_pending_xray_mutation()
    if record is None:
        return False

    if record["phase"] in {"committed", "rolled_back"}:
        clear_pending_xray_mutation(record["operation_id"])
        return True

    from services.awg_mutation_journal import has_pending_awg_mutation
    from services.client_delete_journal import has_pending_delete
    from services.client_rename_journal import has_pending_client_rename
    from services.hysteria_mutation_journal import has_pending_hysteria_mutation
    from services.naiveproxy_mutation_journal import has_pending_naiveproxy_mutation

    if (
        has_pending_delete()
        or has_pending_client_rename()
        or has_pending_hysteria_mutation()
        or has_pending_awg_mutation()
        or has_pending_naiveproxy_mutation()
    ):
        raise RuntimeError(
            "Одновременно обнаружены журналы Xray mutation и другая операция; "
            "автоматическое восстановление остановлено"
        )

    snapshot = load_xray_snapshot(record)
    from services.xray.config_manager import load_xray_config
    from services.xray.config_transaction import apply_xray_config
    from utils.service_control import get_service_state, run_systemctl

    # Recovery writes use the same transaction boundary as normal Xray changes.
    # Force the apply even when the on-disk snapshot already matches: after a
    # crash the daemon may still be running a different in-memory config.
    apply_xray_config(
        snapshot,
        expected_config=load_xray_config(),
        service_policy="restart" if record["service_was_active"] else "preserve",
        force_apply=True,
    )
    state = get_service_state("xray")
    if not record["service_was_active"] and state == "active":
        run_systemctl("stop", "xray", timeout=15, check=True)

    if load_xray_config() != snapshot:
        raise RuntimeError("Snapshot Xray не совпадает после восстановления")
    final_state = get_service_state("xray")
    if record["service_was_active"] and final_state != "active":
        raise RuntimeError("Не удалось восстановить активное состояние Xray")
    if (
        not record["service_was_active"]
        and final_state not in {"inactive", "failed", "dead"}
    ):
        raise RuntimeError("Не удалось восстановить остановленное состояние Xray")

    set_xray_mutation_phase(record["operation_id"], "rolled_back")
    clear_pending_xray_mutation(record["operation_id"])
    return True
