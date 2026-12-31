"""Read-only access to the local Hysteria 2 Traffic Stats API."""

from __future__ import annotations

import json
import urllib.error
import urllib.request

from config.paths import HYSTERIA_CONF


def _api_settings() -> tuple[str, str] | None:
    try:
        config = json.loads(HYSTERIA_CONF.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(config, dict):
        return None
    stats = config.get("trafficStats")
    if not isinstance(stats, dict):
        return None
    listen = stats.get("listen")
    secret = stats.get("secret")
    if (
        not isinstance(listen, str)
        or not listen
        or not isinstance(secret, str)
        or not secret
    ):
        return None
    host, separator, port = listen.rpartition(":")
    if not separator or not port.isdigit():
        return None
    host = host.strip("[]") or "127.0.0.1"
    return f"http://{host}:{int(port)}", secret


def _get_api(path: str) -> dict | None:
    settings = _api_settings()
    if settings is None:
        return None
    base_url, secret = settings
    request = urllib.request.Request(
        f"{base_url}{path}",
        headers={"Authorization": secret, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=3) as response:
            data = json.loads(response.read().decode("utf-8"))
    except (OSError, urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def get_hysteria_traffic() -> dict[str, dict[str, int]] | None:
    """Return raw server counters keyed by Hysteria username (tx/rx bytes)."""
    data = _get_api("/traffic")
    if data is None:
        return None
    result: dict[str, dict[str, int]] = {}
    for username, counters in data.items():
        if not isinstance(username, str) or not username or not isinstance(
            counters, dict
        ):
            return None
        try:
            tx_raw = counters["tx"]
            rx_raw = counters["rx"]
            if type(tx_raw) is int:
                tx = tx_raw
            elif isinstance(tx_raw, str) and tx_raw.isdecimal():
                tx = int(tx_raw)
            else:
                return None
            if type(rx_raw) is int:
                rx = rx_raw
            elif isinstance(rx_raw, str) and rx_raw.isdecimal():
                rx = int(rx_raw)
            else:
                return None
        except (KeyError, TypeError, ValueError):
            return None
        if tx < 0 or rx < 0:
            return None
        result[username] = {"tx": tx, "rx": rx}
    return result


def get_hysteria_online() -> dict[str, int] | None:
    """Return online Hysteria clients and their connected device counts."""
    data = _get_api("/online")
    if data is None:
        return None
    result: dict[str, int] = {}
    for username, count in data.items():
        if not isinstance(username, str) or not username:
            return None
        if type(count) is int:
            devices = count
        elif isinstance(count, str) and count.isdecimal():
            devices = int(count)
        else:
            return None
        if devices < 0:
            return None
        result[username] = devices
    return result
