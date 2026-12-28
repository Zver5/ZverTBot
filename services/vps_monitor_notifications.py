"""Persistent Telegram notification queue for VPS monitoring."""

import json
import os
import tempfile
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from services.vps_monitor import MonitorState

DEFAULT_NOTIFICATION_STATE_FILE = Path("data/vps_monitor_notifications.json")


class NotificationQueueError(RuntimeError):
    """Base error for notification queue storage failures."""


class NotificationQueueCorruptionError(NotificationQueueError):
    """Raised after a corrupt queue file has been preserved for recovery."""


def _quarantine_corrupt_file(path: Path, reason: str) -> None:
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    backup = path.with_name(
        f"{path.name}.corrupt-{timestamp}-{uuid.uuid4().hex[:8]}"
    )
    try:
        os.replace(path, backup)
    except OSError as error:
        raise NotificationQueueCorruptionError(
            f"Notification queue is corrupt ({reason}) and could not be "
            f"quarantined: {error}"
        ) from error

    raise NotificationQueueCorruptionError(
        f"Notification queue is corrupt ({reason}); preserved at {backup}"
    )


@dataclass(frozen=True)
class PendingNotification:
    chat_id: str
    service: str
    state: MonitorState | None
    message: str
    kind: str = "transition"


def load_pending_notifications(
    path: Path | None = None,
) -> list[PendingNotification]:
    """Load pending Telegram notifications without discarding corrupt data."""
    path = path or DEFAULT_NOTIFICATION_STATE_FILE
    if not path.exists() and not path.is_symlink():
        return []
    if path.is_symlink():
        _quarantine_corrupt_file(path, "symbolic link")

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        _quarantine_corrupt_file(path, f"invalid JSON at line {error.lineno}")
    except OSError as error:
        raise NotificationQueueError(
            f"Cannot read notification queue {path}: {error}"
        ) from error

    if not isinstance(data, list):
        _quarantine_corrupt_file(path, "root value must be a list")

    result = []
    for index, item in enumerate(data):
        if not isinstance(item, dict):
            _quarantine_corrupt_file(
                path,
                f"entry {index} must be an object",
            )

        chat_id = item.get("chat_id")
        service = item.get("service")
        state = item.get("state")
        message = item.get("message")
        kind = item.get("kind", "transition")
        valid = (
            isinstance(chat_id, str)
            and bool(chat_id)
            and isinstance(service, str)
            and bool(service)
            and isinstance(message, str)
            and bool(message)
            and (
                (kind == "transition" and state in ("up", "down"))
                or (kind in ("reminder", "event") and state is None)
            )
        )
        if not valid:
            _quarantine_corrupt_file(
                path,
                f"entry {index} does not match the notification schema",
            )

        result.append(
            PendingNotification(
                chat_id=chat_id,
                service=service,
                state=MonitorState(state) if state else None,
                message=message,
                kind=kind,
            )
        )
    return result

def save_pending_notifications(
    pending: list[PendingNotification],
    path: Path | None = None,
) -> None:
    """Atomically persist Telegram notifications with private permissions."""
    path = path or DEFAULT_NOTIFICATION_STATE_FILE
    if path.is_symlink():
        raise NotificationQueueError(
            f"Refusing to replace notification queue symlink: {path}"
        )
    if not pending:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        return

    path.parent.mkdir(parents=True, exist_ok=True)
    payload = [asdict(item) for item in pending]
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temp_path = Path(handle.name)
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
            os.fchmod(handle.fileno(), 0o600)

        os.replace(temp_path, path)
        directory_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if temp_path is not None and temp_path.exists():
            temp_path.unlink()


def enqueue_pending_notifications(
    notifications: list[PendingNotification],
    path: Path | None = None,
) -> None:
    """Coalesce pending events to avoid stale DOWN/UP notification pairs."""
    if not notifications:
        return

    pending = load_pending_notifications(path)
    changed = False

    for item in notifications:
        matching = [
            queued
            for queued in pending
            if queued.chat_id == item.chat_id and queued.service == item.service
        ]

        if item.kind == "reminder":
            if not any(q.kind == "reminder" for q in matching):
                pending.append(item)
                changed = True
            continue

        if item.kind == "event":
            # Events are independent and deduplicated by their message.
            if not any(
                q.kind == "event" and q.message == item.message for q in matching
            ):
                pending.append(item)
                changed = True
            continue

        if item.state == MonitorState.UP and any(
            queued.state == MonitorState.DOWN for queued in matching
        ):
            # DOWN was never delivered; suppress both stale DOWN and recovery.
            pending = [
                queued
                for queued in pending
                if not (
                    queued.chat_id == item.chat_id and queued.service == item.service
                )
            ]
            changed = True
            continue

        pending = [
            queued
            for queued in pending
            if not (
                queued.chat_id == item.chat_id
                and queued.service == item.service
                and (item.state == MonitorState.UP or queued.kind == "transition")
            )
        ]
        pending.append(item)
        changed = True

    if changed:
        save_pending_notifications(pending, path)


def discard_pending_notifications(
    services: set[str],
    path: Path | None = None,
) -> None:
    """Discard queued notifications for services that are not installed."""
    if not services:
        return

    pending = load_pending_notifications(path)
    remaining = [item for item in pending if item.service not in services]

    if len(remaining) != len(pending):
        save_pending_notifications(remaining, path)
