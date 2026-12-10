"""Validated, atomic management of the Hysteria 2 server configuration."""

from __future__ import annotations

import ipaddress
import json
import re
from copy import deepcopy
from pathlib import Path

from config.paths import HYSTERIA_CONF
from utils.atomic import atomic_write


def load_hysteria_config(path: Path | str | None = None) -> dict:
    target = Path(path or HYSTERIA_CONF)
    if not target.is_file():
        raise FileNotFoundError(f"Hysteria config not found: {target}")
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid Hysteria JSON config: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("Hysteria config root must be an object")
    return data


def _valid_port(value: object) -> bool:
    return type(value) is int and 1 <= value <= 65535


def get_hysteria_port(config: dict | None = None) -> int | None:
    if config is None:
        try:
            config = load_hysteria_config()
        except (OSError, ValueError):
            return None
    listen = config.get("listen")
    if not isinstance(listen, str) or not listen:
        return None
    match = re.search(r":(\d+)$", listen)
    if not match:
        return None
    port = int(match.group(1))
    return port if _valid_port(port) else None


def get_hysteria_users(config: dict | None = None) -> dict[str, str]:
    if config is None:
        config = load_hysteria_config()
    auth = config.get("auth")
    users = auth.get("userpass") if isinstance(auth, dict) else None
    if not isinstance(users, dict):
        return {}
    return {
        name: password
        for name, password in users.items()
        if isinstance(name, str) and isinstance(password, str)
    }


def validate_hysteria_config(
    config: dict,
    *,
    require_tls_files: bool = True,
) -> tuple[bool, list[str]]:
    problems: list[str] = []
    if not isinstance(config, dict):
        return False, ["Корень конфигурации должен быть объектом"]

    listen = config.get("listen")
    if get_hysteria_port(config) is None:
        problems.append("Некорректный listen/UDP-порт")
    elif isinstance(listen, str) and listen.rsplit(":", 1)[0] not in {"0.0.0.0", ""}:
        problems.append("Hysteria 2 должна принимать подключения на 0.0.0.0")

    tls = config.get("tls")
    if not isinstance(tls, dict):
        problems.append("Отсутствует TLS-конфигурация")
    else:
        cert = tls.get("cert")
        key = tls.get("key")
        if not isinstance(cert, str) or not cert:
            problems.append("Не указан TLS-сертификат")
        elif require_tls_files and not Path(cert).is_file():
            problems.append(f"TLS-сертификат не найден: {cert}")
        if not isinstance(key, str) or not key:
            problems.append("Не указан приватный ключ TLS")
        elif require_tls_files and not Path(key).is_file():
            problems.append(f"Приватный ключ TLS не найден: {key}")
        if tls.get("sniGuard") not in {"strict", "dns-san", "disable"}:
            problems.append("Некорректное значение TLS sniGuard")

    auth = config.get("auth")
    if not isinstance(auth, dict) or auth.get("type") != "userpass":
        problems.append("Поддерживается только авторизация userpass")
    else:
        users = auth.get("userpass")
        if not isinstance(users, dict):
            problems.append("Список пользователей userpass должен быть объектом")
        elif any(
            not isinstance(name, str)
            or not name.strip()
            or not isinstance(password, str)
            or not password
            for name, password in users.items()
        ):
            problems.append("В списке пользователей есть некорректная запись")

    obfs = config.get("obfs")
    if not isinstance(obfs, dict) or obfs.get("type") != "salamander":
        problems.append("Salamander должна быть включена")
    else:
        salamander = obfs.get("salamander")
        if (
            not isinstance(salamander, dict)
            or not isinstance(salamander.get("password"), str)
            or not salamander.get("password")
        ):
            problems.append("Не задан пароль Salamander")

    stats = config.get("trafficStats")
    if (
        not isinstance(stats, dict)
        or not isinstance(stats.get("secret"), str)
        or not stats.get("secret")
    ):
        problems.append("Не настроен секрет Traffic Stats API")
    elif isinstance(stats.get("listen"), str):
        host, separator, api_port = stats["listen"].rpartition(":")
        host = host.strip("[]")
        if host not in {"127.0.0.1", "::1", "localhost"}:
            problems.append("Traffic Stats API должен слушать только localhost")
        if not separator or not api_port.isdigit() or not 1 <= int(api_port) <= 65535:
            problems.append("Некорректный порт Traffic Stats API")
    else:
        problems.append("Не указан адрес Traffic Stats API")

    return not problems, problems


def build_hysteria_config(
    *,
    ip: str,
    port: int,
    certificate: str,
    private_key: str,
    obfs_password: str,
    stats_secret: str,
    users: dict[str, str] | None = None,
) -> dict:
    try:
        address = ipaddress.ip_address(ip)
    except ValueError as exc:
        raise ValueError("Для Hysteria 2 требуется корректный IP-адрес") from exc
    if address.version != 4:
        raise ValueError("В первой версии Hysteria 2 поддерживается только IPv4")
    if not _valid_port(port):
        raise ValueError("UDP-порт должен быть в диапазоне 1–65535")
    if not obfs_password or not stats_secret:
        raise ValueError("Секреты Salamander и Traffic Stats обязательны")
    config = {
        "listen": f"0.0.0.0:{port}",
        "tls": {
            "cert": str(certificate),
            "key": str(private_key),
            # IP literals are not sent as TLS SNI by Go; dns-san keeps
            # the guard disabled for IP-only certificates while clients
            # still verify the IP SAN normally.
            "sniGuard": "dns-san",
        },
        "auth": {"type": "userpass", "userpass": deepcopy(users or {})},
        "obfs": {
            "type": "salamander",
            "salamander": {"password": obfs_password},
        },
        "udpIdleTimeout": "60s",
        "trafficStats": {"listen": "127.0.0.1:9999", "secret": stats_secret},
    }
    valid, problems = validate_hysteria_config(config, require_tls_files=False)
    if not valid:
        raise ValueError("; ".join(problems))
    return config


def save_hysteria_config(config: dict, path: Path | str | None = None) -> None:
    if not isinstance(config, dict):
        raise ValueError("Hysteria config must be an object")
    valid, problems = validate_hysteria_config(config, require_tls_files=False)
    if not valid:
        raise ValueError("; ".join(problems))
    target = Path(path or HYSTERIA_CONF)
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(target, json.dumps(config, indent=2, ensure_ascii=False) + "\n")
