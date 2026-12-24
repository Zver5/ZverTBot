"""Shared safe backup helper for Xray configuration mutations."""

import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path


def create_config_backup(path: Path) -> Path:
    path = Path(path)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    backup = path.with_name(f"{path.name}.bak-{timestamp}-{uuid.uuid4().hex[:6]}")
    shutil.copy2(path, backup)
    backup.chmod(0o600)
    return backup
