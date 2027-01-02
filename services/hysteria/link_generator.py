"""Hysteria 2 URI generation."""

from __future__ import annotations

from urllib.parse import quote, urlencode

from config import SERVER_IP
from services.hysteria.config_manager import (
    get_hysteria_port,
    get_hysteria_users,
    load_hysteria_config,
)


def hysteria_get_link(username: str, *, password: str | None = None) -> str:
    """Build a link, optionally using the exact credential returned by a mutation."""
    config = load_hysteria_config()
    users = get_hysteria_users(config)
    actual = next(
        (name for name in users if name.casefold() == username.casefold()),
        None,
    )
    if actual is None:
        return ""
    if password is None:
        password = users[actual]
    if not isinstance(password, str) or not password:
        raise ValueError("Не задан пароль клиента Hysteria 2")
    port = get_hysteria_port(config)
    if port is None:
        raise ValueError("Не удалось определить UDP-порт Hysteria 2")
    obfs = config.get("obfs", {}).get("salamander", {}).get("password")
    if not isinstance(obfs, str) or not obfs:
        raise ValueError("Не найден пароль Salamander")
    if not SERVER_IP:
        raise ValueError("SERVER_IP не задан в .env")
    auth = quote(f"{actual}:{password}", safe="")
    query = urlencode(
        {
            "obfs": "salamander",
            "obfs-password": obfs,
            "sni": SERVER_IP,
            "insecure": "0",
        }
    )
    return f"hysteria2://{auth}@{SERVER_IP}:{port}/?{query}#{quote(actual, safe='')}"
