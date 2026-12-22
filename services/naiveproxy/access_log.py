"""Read per-user activity from Caddy's NaiveProxy access log."""

from __future__ import annotations

import ipaddress
import json
from datetime import datetime
from pathlib import Path
from typing import Any


def _timestamp(value: Any) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return 0.0
    return 0.0


def _client_ip(value: Any) -> str:
    if not isinstance(value, str) or not value:
        return ""
    value = value.strip()
    if value.startswith("[") and "]" in value:
        value = value[1:value.index("]")]
    elif value.count(":") == 1 and "." in value:
        value = value.rsplit(":", 1)[0]
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return ""
    return str(getattr(address, "ipv4_mapped", None) or address)


def get_last_client_activity(
    path: Path | str = Path("/var/log/naiveproxy/access.log"),
    limit: int = 5000,
) -> dict[str, dict[str, Any]]:
    """Return each authenticated username's most recent request IP/time.

    Caddy's access log contains request metadata, not reliable tunnel byte
    accounting. This deliberately does not infer traffic totals from log size.
    """
    target = Path(path)
    try:
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {}

    result: dict[str, dict[str, Any]] = {}
    for line in lines[-max(1, limit):]:
        try:
            event = json.loads(line)
        except (json.JSONDecodeError, TypeError):
            continue
        if not isinstance(event, dict):
            continue

        request = event.get("request")
        if not isinstance(request, dict):
            request = {}
        username = event.get("user_id") or request.get("user_id")
        if not isinstance(username, str) or not username:
            continue

        remote = request.get("remote_ip") or event.get("remote_ip")
        ip = _client_ip(remote)
        if not ip:
            continue

        timestamp = _timestamp(event.get("ts") or event.get("timestamp"))
        previous = result.get(username)
        if previous and timestamp < previous["timestamp"]:
            continue
        result[username] = {
            "last_ip": ip,
            "timestamp": timestamp,
            "last_seen": (
                datetime.fromtimestamp(timestamp).strftime("%d.%m.%Y %H:%M:%S")
                if timestamp > 0
                else "never"
            ),
        }
    return result
