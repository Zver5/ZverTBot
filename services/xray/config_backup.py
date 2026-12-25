"""Shared durable backup helper for Xray configuration mutations."""

import os
import shutil
import stat
import uuid
from datetime import datetime, timezone
from pathlib import Path


def create_config_backup(path: Path) -> Path:
    """Create a private, durable backup before replacing an Xray config."""
    path = Path(path)
    if path.is_symlink():
        raise ValueError(f"Символьная ссылка на конфигурацию Xray запрещена: {path}")

    source_fd = os.open(
        path,
        os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0),
    )
    try:
        if not stat.S_ISREG(os.fstat(source_fd).st_mode):
            raise ValueError(f"Файл конфигурации Xray должен быть обычным: {path}")

        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        backup = path.with_name(
            f"{path.name}.bak-{timestamp}-{uuid.uuid4().hex[:6]}"
        )
        directory_fd = os.open(
            path.parent,
            os.O_RDONLY | getattr(os, "O_DIRECTORY", 0),
        )
        backup_fd = None
        created = False
        completed = False
        try:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
            flags |= getattr(os, "O_CLOEXEC", 0)
            flags |= getattr(os, "O_NOFOLLOW", 0)
            backup_fd = os.open(backup, flags, 0o600)
            created = True
            with os.fdopen(source_fd, "rb") as source:
                source_fd = -1
                with os.fdopen(backup_fd, "wb") as target:
                    backup_fd = None
                    shutil.copyfileobj(source, target)
                    target.flush()
                    os.fsync(target.fileno())
            os.fsync(directory_fd)
            completed = True
            return backup
        finally:
            if backup_fd is not None:
                os.close(backup_fd)
            os.close(directory_fd)
            if created and not completed:
                backup.unlink(missing_ok=True)
    finally:
        if source_fd >= 0:
            os.close(source_fd)
