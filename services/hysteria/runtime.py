"""Hysteria 2 binary and systemd runtime detection."""

from __future__ import annotations

import shutil
import subprocess

SERVICE_NAME = "hysteria-server.service"


def is_hysteria_installed() -> bool:
    return shutil.which("hysteria") is not None


def is_hysteria_service_active() -> bool:
    if not is_hysteria_installed():
        return False
    result = subprocess.run(
        ["systemctl", "is-active", SERVICE_NAME],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    return result.returncode == 0 and result.stdout.strip() == "active"
