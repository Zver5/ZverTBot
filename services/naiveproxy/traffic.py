"""Incremental per-client byte accounting from Caddy's NaiveProxy access log."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from config.paths import DATA_DIR, NAIVEPROXY_ACCESS_LOG
from utils.atomic import atomic_write
from utils.client_operation_lock import client_operation_lock

NAIVEPROXY_TRAFFIC_STATE = DATA_DIR / "naiveproxy_traffic_state.json"


def load_naiveproxy_traffic_state(
    state_path: Path | str = NAIVEPROXY_TRAFFIC_STATE,
) -> dict:
    """Load NaiveProxy counters without masking corruption."""
    path = Path(state_path)
    if not path.exists():
        return {}
    state = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(state, dict):
        raise ValueError(f"Некорректное состояние NaiveProxy traffic: {path}")
    clients = state.get("clients", {})
    if not isinstance(clients, dict):
        raise ValueError(f"Некорректный clients в NaiveProxy traffic: {path}")
    return state


def save_naiveproxy_traffic_state(
    state: dict,
    state_path: Path | str = NAIVEPROXY_TRAFFIC_STATE,
) -> None:
    """Persist NaiveProxy counters atomically."""
    if not isinstance(state, dict):
        raise TypeError("NaiveProxy traffic state must be a dictionary")
    atomic_write(
        state_path,
        json.dumps(state, indent=2, ensure_ascii=False),
    )


@client_operation_lock
def rename_naiveproxy_traffic_user(old_name: str, new_name: str) -> bool:
    """Rename one user's cumulative access-log counters without losing offsets."""
    if not old_name or not new_name or old_name == new_name:
        raise ValueError("Некорректные имена клиента для переноса трафика")

    # Flush access-log records written before and during the Caddy reload. The
    # caller holds the shared client-operation lock, so the regular collector
    # cannot race this key migration.
    collect_access_log_traffic(NAIVEPROXY_ACCESS_LOG, NAIVEPROXY_TRAFFIC_STATE)

    state = load_naiveproxy_traffic_state()
    clients = state.get("clients", {})
    if not isinstance(clients, dict):
        raise ValueError("Некорректный clients в NaiveProxy traffic")
    if old_name not in clients:
        return False

    old_counters = clients[old_name]
    if not isinstance(old_counters, dict):
        raise ValueError("Некорректная запись исходного клиента NaiveProxy traffic")
    new_counters = clients.get(new_name)
    if new_counters is not None:
        if not isinstance(new_counters, dict):
            raise ValueError("Некорректная запись целевого клиента NaiveProxy traffic")
        merged_counters = {
            "uplink": _counter(new_counters.get("uplink"))
            + _counter(old_counters.get("uplink")),
            "downlink": _counter(new_counters.get("downlink"))
            + _counter(old_counters.get("downlink")),
        }
    else:
        merged_counters = old_counters

    del clients[old_name]
    clients[new_name] = merged_counters
    save_naiveproxy_traffic_state(state)
    return True


def _counter(value: Any) -> int:
    """Validate a persisted or observed byte counter without hiding corruption."""
    if type(value) is not int or value < 0:
        raise ValueError(
            f"Некорректное значение счётчика NaiveProxy traffic: {value!r}"
        )
    return value


def collect_access_log_traffic(
    log_path: Path | str,
    state_path: Path | str,
) -> dict[str, dict[str, int]]:
    """Consume new Caddy events and persist cumulative upload/download bytes.

    Caddy records bytes_read (client -> proxy) and size (proxy -> client).
    Offsets are tracked per inode so both the active log and Caddy's rotated
    files are consumed without counting the same event twice.
    """
    log_file = Path(log_path)
    state_file = Path(state_path)
    if state_file.exists():
        try:
            state = json.loads(state_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ValueError(
                f"Не удалось прочитать состояние NaiveProxy traffic: {state_file}"
            ) from exc
    else:
        state = {}

    if not isinstance(state, dict):
        raise ValueError(
            f"Некорректная структура состояния NaiveProxy traffic: {state_file}"
        )

    clients = state.get("clients", {})
    if not isinstance(clients, dict):
        raise ValueError(
            f"Некорректный раздел clients в NaiveProxy traffic: {state_file}"
        )
    generation_id = state.get("generation_id")
    if generation_id is not None and (
        not isinstance(generation_id, str)
        or len(generation_id) != 32
        or any(char not in "0123456789abcdef" for char in generation_id)
    ):
        raise ValueError(
            f"Некорректный generation_id в NaiveProxy traffic: {state_file}"
        )
    if generation_id is None:
        # A new sidecar generation distinguishes a reset/rebuild from a
        # monotonic increase that happens to overtake the previous baseline.
        generation_id = uuid.uuid4().hex
    normalized_clients = {}
    for name, value in clients.items():
        if not isinstance(name, str) or not name or not isinstance(value, dict):
            raise ValueError(
                f"Некорректная запись клиента в NaiveProxy traffic: {name!r}"
            )
        normalized_clients[name] = {
            "uplink": _counter(value.get("uplink")),
            "downlink": _counter(value.get("downlink")),
        }
    clients = normalized_clients

    file_offsets = state.get("files", {})
    if not isinstance(file_offsets, dict):
        raise ValueError(
            f"Некорректный раздел files в NaiveProxy traffic: {state_file}"
        )
    normalized_offsets = {}
    for inode, offset in file_offsets.items():
        if not isinstance(inode, str) or not inode:
            raise ValueError(
                f"Некорректный inode в NaiveProxy traffic: {inode!r}"
            )
        normalized_offsets[inode] = _counter(offset)
    file_offsets = normalized_offsets
    # Migrate state written by the original single-file collector.
    if state.get("inode") is not None:
        inode = state["inode"]
        if not isinstance(inode, (str, int)) or isinstance(inode, bool):
            raise ValueError("Некорректный inode в NaiveProxy traffic")
        file_offsets.setdefault(
            str(inode),
            _counter(state.get("offset", 0)),
        )

    rotated = sorted(log_file.parent.glob(f"{log_file.stem}-*{log_file.suffix}"))
    log_files = [*rotated, log_file]
    seen_inodes = set()
    unattributed_events = 0
    unattributed_successful_connects = 0

    for current_file in log_files:
        try:
            stat = current_file.stat()
            inode = str(stat.st_ino)
            seen_inodes.add(inode)
            offset = _counter(file_offsets.get(inode, 0))
            if stat.st_size < offset:
                offset = 0
            with current_file.open("rb") as stream:
                stream.seek(offset)
                for raw_line in stream:
                    try:
                        event = json.loads(raw_line)
                    except (json.JSONDecodeError, UnicodeDecodeError, TypeError) as exc:
                        raise ValueError(
                            f"Некорректная запись Caddy access log: {current_file}"
                        ) from exc
                    if not isinstance(event, dict):
                        raise ValueError(
                            f"Некорректный объект Caddy access log: {current_file}"
                        )
                    username = event.get("user_id")
                    if not isinstance(username, str) or not username:
                        request = event.get("request")
                        username = (
                            request.get("user_id")
                            if isinstance(request, dict)
                            else None
                        )
                    if not isinstance(username, str) or not username:
                        request = event.get("request")
                        method = (
                            request.get("method", "").upper()
                            if isinstance(request, dict)
                            and isinstance(request.get("method", ""), str)
                            else ""
                        )
                        if method == "CONNECT" and event.get("status") == 200:
                            unattributed_successful_connects += 1
                        # Probe-resistance pages and failed authentication
                        # requests are expected to have no authenticated user.
                        # Skip all unattributed events so probes cannot stop
                        # accounting for other clients; report successful
                        # CONNECT events separately as a log-schema warning.
                        unattributed_events += 1
                        continue
                    current = clients.setdefault(
                        username, {"uplink": 0, "downlink": 0}
                    )
                    current["uplink"] += _counter(event.get("bytes_read"))
                    current["downlink"] += _counter(event.get("size"))
                file_offsets[inode] = stream.tell()
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise ValueError(
                f"Не удалось прочитать Caddy access log: {current_file}"
            ) from exc

    if not seen_inodes:
        return clients
    if unattributed_events:
        print(
            "Skipped %s unauthenticated/unattributed Caddy access-log event(s)"
            % unattributed_events
        )
    if unattributed_successful_connects:
        print(
            "WARNING: %s successful CONNECT access-log event(s) had no user_id"
            % unattributed_successful_connects
        )

    # Discard offsets for rotated files Caddy has already removed.
    file_offsets = {
        inode: offset
        for inode, offset in file_offsets.items()
        if inode in seen_inodes
    }
    atomic_write(
        state_file,
        json.dumps(
            {
                "files": file_offsets,
                "clients": clients,
                "generation_id": generation_id,
                "observed_at": datetime.now(timezone.utc).isoformat(),
            },
            indent=2,
        ),
    )
    return clients
