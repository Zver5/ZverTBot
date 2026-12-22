"""NaiveProxy client URI generation."""

from __future__ import annotations

from urllib.parse import quote

from services.naiveproxy.config_manager import load_naive_config


def naiveproxy_get_link(username: str) -> str:
    config = load_naive_config()
    actual = next(
        (name for name in config["users"] if name.casefold() == username.casefold()),
        None,
    )
    if actual is None:
        return ""
    password = config["users"][actual]
    auth = f"{quote(actual, safe='')}:{quote(password, safe='')}"
    host = config["host"]
    port = config["port"]
    return f"naive+https://{auth}@{host}:{port}?padding=true#NaiveProxy"
