"""Incremental per-client byte accounting from Caddy's NaiveProxy access log."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from utils.atomic import atomic_write


def _counter(value: Any) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return 0


def collect_access_log_traffic(
    log_path: Path | str,
    state_path: Path | str,
) -> dict[str, dict[str, int]]:
    """Consume new Caddy events and persist cumulative upload/download bytes.

    Caddy records bytes_read (client -> proxy) and size (proxy -> client).
    The persisted inode/offset prevents recounting on each timer run; a new
    inode or truncated file starts a fresh read while retaining client totals.
    """
    log_file = Path(log_path)
    state_file = Path(state_path)
    try:
        state = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError):
        state = {}
    if not isinstance(state, dict):
        state = {}

    clients = state.get("clients", {})
    if not isinstance(clients, dict):
        clients = {}
    clients = {
        name: {
            "uplink": _counter(value.get("uplink", 0)),
            "downlink": _counter(value.get("downlink", 0)),
        }
        for name, value in clients.items()
        if isinstance(name, str) and isinstance(value, dict)
    }

    try:
        stat = log_file.stat()
        inode = int(stat.st_ino)
        offset = _counter(state.get("offset", 0))
        if state.get("inode") != inode or stat.st_size < offset:
            offset = 0
        with log_file.open("rb") as stream:
            stream.seek(offset)
            for raw_line in stream:
                try:
                    event = json.loads(raw_line)
                except (json.JSONDecodeError, UnicodeDecodeError, TypeError):
                    continue
                if not isinstance(event, dict):
                    continue
                username = event.get("user_id")
                if not isinstance(username, str) or not username:
                    request = event.get("request")
                    username = (
                        request.get("user_id") if isinstance(request, dict) else None
                    )
                if not isinstance(username, str) or not username:
                    continue
                current = clients.setdefault(
                    username, {"uplink": 0, "downlink": 0}
                )
                current["uplink"] += _counter(event.get("bytes_read"))
                current["downlink"] += _counter(event.get("size"))
            offset = stream.tell()
    except OSError:
        return clients

    atomic_write(
        state_file,
        json.dumps({"inode": inode, "offset": offset, "clients": clients}, indent=2),
    )
    return clients
