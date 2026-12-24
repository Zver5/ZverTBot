"""Install Hysteria 2 runtime and create its initial server configuration."""

from __future__ import annotations

import ipaddress
import os
import secrets
import shutil
import socket
import subprocess
from dataclasses import dataclass
from pathlib import Path

from config import SERVER_IP
from config.paths import HYSTERIA_CERT, HYSTERIA_CONF, HYSTERIA_KEY, PROJECT_ROOT
from services.hysteria.certificate_manager import (
    check_http_challenge_port,
    ensure_ip_certificate,
)
from services.hysteria.config_manager import (
    build_hysteria_config,
    get_hysteria_port,
    load_hysteria_config,
    save_hysteria_config,
)
from services.hysteria.firewall import prepare_hysteria_port
from services.hysteria.link_generator import hysteria_get_link
from services.hysteria.runtime import SERVICE_NAME

SERVICE_FILE = Path("/etc/systemd/system/hysteria-server.service")
RENEW_TIMER = "zvertbot-hysteria-cert-renew.timer"


@dataclass(frozen=True)
class HysteriaSetupResult:
    created: bool
    message: str
    port: int | None = None


def choose_udp_port(start: int = 20000, end: int = 60000) -> int:
    if not (1 <= start <= end <= 65535):
        raise ValueError("Invalid UDP port range")
    for _ in range(500):
        port = secrets.randbelow(end - start + 1) + start
        address = ipaddress.ip_address(SERVER_IP)
        if address.version != 4:
            raise ValueError("Для Hysteria 2 требуется IPv4")
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            try:
                sock.bind((str(address), port))
            except OSError:
                continue
        return port
    raise RuntimeError("Не удалось подобрать свободный UDP-порт")


def _systemctl(*args: str) -> None:
    result = subprocess.run(
        ["systemctl", *args],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if result.returncode:
        details = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(details or f"systemctl {' '.join(args)} failed")


def _ensure_service_file() -> None:
    if SERVICE_FILE.is_file():
        return
    source = (
        PROJECT_ROOT / "deploy/botinstaller/systemd/optional/hysteria-server.service"
    )
    if not source.is_file():
        raise FileNotFoundError(f"Hysteria systemd template not found: {source}")
    SERVICE_FILE.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, SERVICE_FILE)


def _set_config_permissions(path: Path) -> None:
    import grp

    gid = grp.getgrnam("hysteria").gr_gid
    os.chown(path, 0, gid)
    os.chmod(path, 0o640)


def setup_hysteria_server() -> HysteriaSetupResult:
    """Issue/renew the IP certificate and configure Hysteria.

    Other VPN configurations are left untouched.
    """
    if not shutil.which("hysteria"):
        raise RuntimeError(
            "Hysteria 2 не установлена. Запусти установщик с параметром -hysteria."
        )
    if not SERVER_IP:
        raise RuntimeError("SERVER_IP не задан в .env")
    try:
        address = ipaddress.ip_address(SERVER_IP)
    except ValueError as exc:
        raise ValueError(
            "SERVER_IP в .env должен содержать публичный IPv4 VPS"
        ) from exc
    if address.version != 4 or not address.is_global:
        raise ValueError("Для IP-сертификата требуется публичный IPv4 VPS")

    old_config = None
    old_port = None
    if HYSTERIA_CONF.is_file():
        old_config = load_hysteria_config()
        old_port = get_hysteria_port(old_config)

    port = old_port or choose_udp_port()
    previous_users = {}
    initial_user_password = None
    if old_config is None:
        initial_user_password = secrets.token_urlsafe(24)
        previous_users["hysteria"] = initial_user_password

    obfs_password = secrets.token_urlsafe(24)
    stats_secret = secrets.token_urlsafe(32)
    if old_config:
        auth = old_config.get("auth", {})
        if isinstance(auth, dict) and isinstance(auth.get("userpass"), dict):
            previous_users = auth["userpass"]
        obfs = old_config.get("obfs", {})
        if isinstance(obfs, dict):
            salamander = obfs.get("salamander", {})
            if isinstance(salamander, dict) and salamander.get("password"):
                obfs_password = salamander["password"]
        stats = old_config.get("trafficStats", {})
        if isinstance(stats, dict) and stats.get("secret"):
            stats_secret = stats["secret"]

    config = build_hysteria_config(
        ip=str(address),
        port=port,
        certificate=str(HYSTERIA_CERT),
        private_key=str(HYSTERIA_KEY),
        obfs_password=obfs_password,
        stats_secret=stats_secret,
        users=previous_users,
    )

    check_http_challenge_port(str(address))
    _ensure_service_file()
    firewall_transaction = prepare_hysteria_port(old_port, port)
    try:
        ensure_ip_certificate(str(address))
        save_hysteria_config(config)
        _set_config_permissions(HYSTERIA_CONF)
        _systemctl("daemon-reload")
        _systemctl("enable", "--now", SERVICE_NAME)
        _systemctl("enable", "--now", RENEW_TIMER)
        active = subprocess.run(
            ["systemctl", "is-active", SERVICE_NAME],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        if active.returncode or active.stdout.strip() != "active":
            raise RuntimeError("Служба Hysteria 2 не перешла в состояние active")
        firewall_transaction.commit()
    except Exception as original_error:
        rollback_errors = []
        if old_config is not None:
            try:
                save_hysteria_config(old_config)
                _set_config_permissions(HYSTERIA_CONF)
            except Exception as rollback_error:
                rollback_errors.append(f"config restore: {rollback_error}")
            try:
                _systemctl("restart", SERVICE_NAME)
            except Exception as rollback_error:
                rollback_errors.append(f"service restore: {rollback_error}")
        else:
            HYSTERIA_CONF.unlink(missing_ok=True)
            for unit in (SERVICE_NAME, RENEW_TIMER):
                try:
                    _systemctl("disable", "--now", unit)
                except Exception as rollback_error:
                    rollback_errors.append(f"disable {unit}: {rollback_error}")
        try:
            firewall_transaction.rollback()
        except Exception as rollback_error:
            rollback_errors.append(f"firewall restore: {rollback_error}")
        if rollback_errors:
            raise RuntimeError(
                f"{original_error}; ошибки отката: {'; '.join(rollback_errors)}"
            ) from original_error
        raise

    message = (
        f"IP-адрес: {address}\n"
        f"Порт: {port}\n"
        "Транспорт: UDP\n"
        "TLS-сертификат: Let's Encrypt установлен\n"
        "SNI: IP сервера\n"
        "Salamander: Включена\n"
        "Продление сертификата: Автоматическое"
    )
    if initial_user_password is not None:
        connection_link = hysteria_get_link("hysteria")
        message += (
            f"\n\nПервый клиент создан: hysteria\nСсылка подключения: {connection_link}"
        )

    return HysteriaSetupResult(
        created=old_config is None,
        port=port,
        message=message,
    )
