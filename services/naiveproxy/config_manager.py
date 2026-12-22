"""Validated, atomic configuration for the NaiveProxy Caddy server."""

from __future__ import annotations

import ipaddress
import json
import re
from copy import deepcopy
from pathlib import Path

HYSTERIA_CERT = Path("/etc/hysteria/certs/current/fullchain.pem")
HYSTERIA_KEY = Path("/etc/hysteria/certs/current/privkey.pem")
NAIVEPROXY_CONF = Path("/etc/naiveproxy/config.json")
from utils.atomic import atomic_write

_USERNAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_PASSWORD_RE = re.compile(r"^[A-Za-z0-9_./~-]{16,128}$")


def _valid_port(value: object) -> bool:
    return type(value) is int and 1 <= value <= 65535


def _safe_absolute_path(value: object) -> bool:
    if not isinstance(value, str) or not re.fullmatch(r"/[A-Za-z0-9_./-]+", value):
        return False
    return ".." not in Path(value).parts


def validate_naive_config(config: dict) -> tuple[bool, list[str]]:
    problems: list[str] = []
    if not isinstance(config, dict):
        return False, ["Корень конфигурации должен быть объектом"]

    host = config.get("host")
    if not isinstance(host, str) or not host:
        problems.append("Не задан корректный адрес сервера")
    else:
        try:
            ipaddress.ip_address(host)
        except ValueError:
            labels = host.rstrip(".").split(".")
            if len(host) > 253 or any(
                not re.fullmatch(
                    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?",
                    label,
                )
                for label in labels
            ):
                problems.append("Адрес сервера должен быть IP или DNS-именем")
    if not _valid_port(config.get("port")):
        problems.append("TCP-порт должен быть в диапазоне 1–65535")

    cert = config.get("certificate")
    key = config.get("private_key")
    if cert != str(HYSTERIA_CERT):
        problems.append(
            "TLS-сертификат должен использовать управляемый IP certificate path"
        )
    if key != str(HYSTERIA_KEY):
        problems.append("Некорректный абсолютный путь: приватный ключ TLS")

    users = config.get("users")
    if not isinstance(users, dict) or not users:
        problems.append("Должен быть создан хотя бы один пользователь")
    elif any(
        not isinstance(name, str)
        or not _USERNAME_RE.fullmatch(name)
        or not isinstance(password, str)
        or not _PASSWORD_RE.fullmatch(password)
        for name, password in users.items()
    ):
        problems.append("Некорректная запись пользователя или слишком короткий пароль")

    web_root = config.get("web_root")
    if web_root != "/var/www/naiveproxy":
        problems.append(
            "web_root должен быть безопасным абсолютным путём /var/www/naiveproxy"
        )

    return not problems, problems


def build_naive_config(
    *,
    host: str,
    port: int,
    certificate: str,
    private_key: str,
    web_root: str,
    users: dict[str, str] | None = None,
) -> dict:
    config = {
        "host": host,
        "port": port,
        "certificate": certificate,
        "private_key": private_key,
        "web_root": web_root,
        "users": deepcopy(users or {}),
    }
    valid, problems = validate_naive_config(config)
    if not valid:
        raise ValueError("; ".join(problems))
    return config


def load_naive_config(path: Path | str | None = None) -> dict:
    target = Path(path or NAIVEPROXY_CONF)
    if not target.is_file():
        raise FileNotFoundError(f"NaiveProxy config not found: {target}")
    try:
        config = json.loads(target.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid NaiveProxy JSON config: {exc}") from exc
    if not isinstance(config, dict):
        raise ValueError("NaiveProxy config root must be an object")
    valid, problems = validate_naive_config(config)
    if not valid:
        raise ValueError("; ".join(problems))
    return config


def save_naive_config(config: dict, path: Path | str | None = None) -> None:
    valid, problems = validate_naive_config(config)
    if not valid:
        raise ValueError("; ".join(problems))
    target = Path(path or NAIVEPROXY_CONF)
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(target, json.dumps(config, indent=2, ensure_ascii=False) + "\n")


def build_caddyfile(config: dict) -> str:
    """Render Caddyfile with bounded JSON access logging for client activity."""
    valid, problems = validate_naive_config(config)
    if not valid:
        raise ValueError("; ".join(problems))

    auth = "\n".join(
        f"            basic_auth {name} {password}"
        for name, password in sorted(config["users"].items())
    )
    return (
        "{\n"
        "    order forward_proxy before file_server\n"
        "    admin 127.0.0.1:2019\n"
        "    auto_https disable_redirects\n"
        "}\n\n"
        f":{config['port']} {{\n"
        f"    tls {config['certificate']} {config['private_key']}\n"
        "    log {\n"
        "        output file /var/log/naiveproxy/access.log {\n"
        "            roll_size 10MiB\n"
        "            roll_keep 5\n"
        "            roll_keep_for 168h\n"
        "        }\n"
        "        format json\n"
        "    }\n"
        "    encode zstd gzip\n"
        "    route {\n"
        "        forward_proxy {\n"
        f"{auth}\n"
        "            hide_ip\n"
        "            hide_via\n"
        "            probe_resistance\n"
        "        }\n"
        "        file_server {\n"
        f"            root {config['web_root']}\n"
        "        }\n"
        "    }\n"
        "}\n"
    )
