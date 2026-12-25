"""NaiveProxy Caddy runtime detection."""

from __future__ import annotations

import shutil
import subprocess

BINARY = "/usr/local/bin/caddy-naive"
SERVICE_NAME = "naiveproxy.service"


def is_naiveproxy_installed() -> bool:
    return shutil.which("caddy-naive") is not None or shutil.which(BINARY) is not None


def is_naiveproxy_service_active() -> bool:
    if not is_naiveproxy_installed():
        return False
    result = subprocess.run(
        ["systemctl", "is-active", SERVICE_NAME],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    return result.returncode == 0 and result.stdout.strip() == "active"
