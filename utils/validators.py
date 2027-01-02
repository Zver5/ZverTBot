"""
Модуль валидации данных для ZverTBot.
Содержит функции проверки имён клиентов, IP-адресов, PID, chat_id
и проверки уникальности имён (case-insensitive).
"""

import ipaddress
import json
import os
import re

from config.paths import AWG_USERS_JSON, HYSTERIA_CONF, NAIVEPROXY_CONF, XRAY_CONF


def validate_username(username: str) -> bool:
    """Проверяет валидность имени клиента VPN."""
    if not isinstance(username, str) or not username:
        return False
    return re.fullmatch(r"[a-zA-Z0-9_-]+", username) is not None


def validate_ip(ip: str) -> bool:
    """Проверяет валидность IPv4-адреса (строгая проверка 0-255)."""
    if not ip:
        return False
    try:
        ipaddress.ip_address(ip)
        return True
    except ValueError:
        return False


def validate_pid(pid) -> bool:
    """Проверяет валидность PID процесса."""
    return str(pid).isdigit()


def validate_chat_id(chat_id) -> bool:
    """Проверяет валидность Telegram chat_id."""
    return str(chat_id).isdigit()


def is_username_unique_vless(username: str, config_path: str = XRAY_CONF) -> bool:
    """Проверяет уникальность имени клиента VLESS (case-insensitive)."""
    try:
        with open(config_path, encoding="utf-8") as f:
            config = json.load(f)
        for inbound in config.get("inbounds", []):
            if (
                inbound.get("protocol") == "vless"
                and "clients" in inbound.get("settings", {})
                and any(
                    c["email"].lower() == username.lower()
                    for c in inbound["settings"]["clients"]
                )
            ):
                return False
        return (
            is_username_unique_naiveproxy(username)
            and is_username_unique_hysteria(username)
        )
    except FileNotFoundError:
        return (
            is_username_unique_naiveproxy(username)
            and is_username_unique_hysteria(username)
        )  # Xray не установлен
    except Exception:
        return False


def is_username_unique_awg(username: str, registry_path: str = AWG_USERS_JSON) -> bool:
    """Проверяет уникальность имени клиента AWG (case-insensitive)."""
    try:
        if not os.path.exists(registry_path):
            return (
                is_username_unique_naiveproxy(username)
                and is_username_unique_hysteria(username)
            )
        with open(registry_path, encoding="utf-8") as f:
            registry = json.load(f)
        return (
            not any(k.lower() == username.lower() for k in registry)
            and is_username_unique_naiveproxy(username)
            and is_username_unique_hysteria(username)
        )
    except Exception:
        return False


def is_username_unique_hysteria(
    username: str, config_path: str | os.PathLike | None = None
) -> bool:
    """Проверяет уникальность имени клиента Hysteria 2 (case-insensitive)."""
    config_path = HYSTERIA_CONF if config_path is None else config_path
    try:
        if not os.path.exists(config_path):
            return is_username_unique_naiveproxy(username)
        with open(config_path, encoding="utf-8") as file:
            config = json.load(file)
        users = config.get("auth", {}).get("userpass", {})
        if not isinstance(users, dict):
            return False
        return (
            not any(
                isinstance(name, str) and name.casefold() == username.casefold()
                for name in users
            )
            and is_username_unique_naiveproxy(username)
        )
    except Exception:
        return False


def is_username_unique_naiveproxy(
    username: str, config_path: str | os.PathLike | None = None
) -> bool:
    """Проверяет уникальность имени клиента NaiveProxy (case-insensitive)."""
    config_path = NAIVEPROXY_CONF if config_path is None else config_path
    try:
        if not os.path.exists(config_path):
            return True
        with open(config_path, encoding="utf-8") as file:
            config = json.load(file)
        users = config.get("users", {})
        if not isinstance(users, dict):
            return False
        return not any(
            isinstance(name, str) and name.casefold() == username.casefold()
            for name in users
        )
    except Exception:
        return False
