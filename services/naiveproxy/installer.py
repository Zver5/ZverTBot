"""Transactional setup for the NaiveProxy Caddy server."""

from __future__ import annotations

import grp
import ipaddress
import os
import secrets
import shutil
import socket
import subprocess
from dataclasses import dataclass
from pathlib import Path

from config import SERVER_IP
from config.paths import HYSTERIA_CERT, HYSTERIA_KEY, NAIVEPROXY_CONF, PROJECT_ROOT
from services.hysteria.certificate_manager import (
    check_http_challenge_port,
    ensure_ip_certificate,
    validate_ip_certificate,
)
from services.naiveproxy.config_manager import (
    build_caddyfile,
    build_naive_config,
    load_naive_config,
    save_naive_config,
)
from services.naiveproxy.firewall import prepare_naiveproxy_port
from services.naiveproxy.runtime import BINARY, SERVICE_NAME
from utils.atomic import atomic_write
from utils.validators import (
    is_username_unique_awg,
    is_username_unique_hysteria,
    is_username_unique_vless,
)

CADDYFILE = Path("/etc/naiveproxy/Caddyfile")
WEB_ROOT = Path("/var/www/naiveproxy")
SERVICE_FILE = Path("/etc/systemd/system/naiveproxy.service")


@dataclass(frozen=True)
class NaiveProxySetupResult:
    created: bool
    port: int
    username: str | None
    password: str | None
    message: str


def _run(*args: str, timeout: int = 30) -> str:
    result = subprocess.run(
        list(args),
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )
    if result.returncode:
        raise RuntimeError(
            result.stderr.strip() or result.stdout.strip() or f"{args[0]} failed"
        )
    return result.stdout.strip()


def choose_tcp_port(start: int = 20000, end: int = 60000) -> int:
    if not 1 <= start <= end <= 65535:
        raise ValueError("Invalid TCP port range")
    address = ipaddress.ip_address(SERVER_IP)
    family = socket.AF_INET if address.version == 4 else socket.AF_INET6
    preferred = 8443
    candidates = [preferred, *range(start, end + 1)]
    for port in candidates:
        if not start <= port <= end and port != preferred:
            continue
        with socket.socket(family, socket.SOCK_STREAM) as sock:
            try:
                sock.bind((str(address), port))
            except OSError:
                continue
        return port
    raise RuntimeError("Не удалось подобрать свободный TCP-порт NaiveProxy")


def _initial_username() -> str:
    index = 0
    while True:
        candidate = "naiveproxy" if index == 0 else f"naiveproxy_{index}"
        if (
            is_username_unique_vless(candidate)
            and is_username_unique_awg(candidate)
            and is_username_unique_hysteria(candidate)
        ):
            return candidate
        index += 1


def _preflight_http01_if_needed(ip: str) -> None:
    certificate_valid, _ = validate_ip_certificate(HYSTERIA_CERT, ip)
    if not certificate_valid:
        check_http_challenge_port(ip)


def _ensure_service_accounts() -> None:
    if not shutil.which("groupadd") or not shutil.which("useradd"):
        raise RuntimeError(
            "Для создания системного пользователя нужны groupadd/useradd"
        )
    if not _group_exists("hysteria"):
        _run("groupadd", "--system", "hysteria")
    if not _group_exists("caddy"):
        _run("groupadd", "--system", "caddy")
    if not _user_exists("caddy"):
        _run(
            "useradd",
            "--system",
            "--gid",
            "caddy",
            "--home-dir",
            "/var/lib/caddy",
            "--create-home",
            "--shell",
            "/usr/sbin/nologin",
            "caddy",
        )
    groups = _run("id", "-nG", "caddy").split()
    if "hysteria" not in groups:
        _run("usermod", "-a", "-G", "hysteria", "caddy")


def _group_exists(name: str) -> bool:
    try:
        grp.getgrnam(name)
        return True
    except KeyError:
        return False


def _user_exists(name: str) -> bool:
    return subprocess.run(
        ["id", name], capture_output=True, text=True, check=False, timeout=10
    ).returncode == 0


def _ensure_service_file() -> None:
    """Install the bundled unit and refresh it when the template changes."""
    source = (
        PROJECT_ROOT
        / "deploy/botinstaller/systemd/optional/naiveproxy.service"
    )
    if not source.is_file():
        raise FileNotFoundError(f"NaiveProxy systemd template not found: {source}")

    if SERVICE_FILE.is_file() and SERVICE_FILE.read_bytes() == source.read_bytes():
        return

    SERVICE_FILE.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, SERVICE_FILE)


def _set_permissions() -> None:
    caddy_gid = grp.getgrnam("caddy").gr_gid
    os.chown(CADDYFILE, 0, caddy_gid)
    os.chmod(CADDYFILE, 0o640)
    os.chown(NAIVEPROXY_CONF, 0, 0)
    os.chmod(NAIVEPROXY_CONF, 0o600)
    WEB_ROOT.mkdir(parents=True, exist_ok=True)
    os.chown(WEB_ROOT, 0, caddy_gid)
    os.chmod(WEB_ROOT, 0o755)
    access_log_dir = Path("/var/log/naiveproxy")
    access_log_dir.mkdir(parents=True, exist_ok=True)
    # Caddy runs as caddy:caddy and must be able to create/append access.log.
    # root:caddy 0750 is not writable by the service account.
    import pwd

    caddy_uid = pwd.getpwnam("caddy").pw_uid
    os.chown(access_log_dir, caddy_uid, caddy_gid)
    os.chmod(access_log_dir, 0o750)
    access_log = access_log_dir / "access.log"
    if access_log.is_symlink() or (access_log.exists() and not access_log.is_file()):
        raise RuntimeError(f"NaiveProxy access log is not a regular file: {access_log}")
    # Pre-create the file as root, then hand it to Caddy before systemd starts
    # the service. This avoids a first-start race with restrictive directory
    # permissions or a stale root-owned log left by an earlier installation.
    access_log.touch(mode=0o640, exist_ok=True)
    os.chown(access_log, caddy_uid, caddy_gid)
    os.chmod(access_log, 0o640)
    index = WEB_ROOT / "index.html"
    if not index.exists():
        atomic_write(
            index,
            "<!doctype html><html lang=\"en\"><meta charset=\"utf-8\">"
            "<title>Welcome</title><body><h1>Welcome</h1></body></html>\n",
        )
    os.chown(index, 0, caddy_gid)
    os.chmod(index, 0o644)


def _validate_caddyfile() -> None:
    _run(
        BINARY,
        "validate",
        "--config",
        str(CADDYFILE),
        "--adapter",
        "caddyfile",
        timeout=60,
    )
    modules = _run(BINARY, "list-modules", timeout=30).splitlines()
    if "http.handlers.forward_proxy" not in modules:
        raise RuntimeError(
            "Caddy binary does not contain the Naive forward_proxy module"
        )


def _systemctl(*args: str) -> None:
    _run("systemctl", *args)


def setup_naiveproxy_server() -> NaiveProxySetupResult:
    """Create or update NaiveProxy without changing other VPN services."""
    if not Path(BINARY).is_file() or not os.access(BINARY, os.X_OK):
        raise RuntimeError(
            "NaiveProxy server binary is missing. Install the optional component "
            "with the ZverTBot installer flag -naiveproxy."
        )
    if not SERVER_IP:
        raise RuntimeError("SERVER_IP не задан в .env")
    try:
        address = ipaddress.ip_address(SERVER_IP)
    except ValueError as exc:
        raise ValueError("Для NaiveProxy сейчас требуется публичный IPv4 VPS") from exc
    if address.version != 4 or not address.is_global:
        raise ValueError("Для NaiveProxy требуется публичный IPv4 VPS")

    old_config = None
    old_port = None
    if NAIVEPROXY_CONF.is_file():
        old_config = load_naive_config()
        old_port = old_config["port"]

    port = old_port or choose_tcp_port()
    initial_username = None
    initial_password = None
    users = {}
    if old_config is not None:
        users = old_config["users"]
    else:
        initial_username = _initial_username()
        initial_password = secrets.token_urlsafe(32)
        users[initial_username] = initial_password

    config = build_naive_config(
        host=str(address),
        port=port,
        certificate=str(HYSTERIA_CERT),
        private_key=str(HYSTERIA_KEY),
        web_root=str(WEB_ROOT),
        users=users,
    )

    _preflight_http01_if_needed(str(address))
    _ensure_service_accounts()
    ensure_ip_certificate(str(address))
    _ensure_service_file()
    firewall = prepare_naiveproxy_port(old_port, port)
    try:
        NAIVEPROXY_CONF.parent.mkdir(parents=True, exist_ok=True)
        CADDYFILE.parent.mkdir(parents=True, exist_ok=True)
        WEB_ROOT.mkdir(parents=True, exist_ok=True)
        save_naive_config(config)
        atomic_write(CADDYFILE, build_caddyfile(config))
        _set_permissions()
        _validate_caddyfile()
        _systemctl("daemon-reload")
        _systemctl("enable", SERVICE_NAME)
        _systemctl("restart", SERVICE_NAME)
        active = subprocess.run(
            ["systemctl", "is-active", SERVICE_NAME],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        if active.returncode or active.stdout.strip() != "active":
            raise RuntimeError("Служба NaiveProxy не перешла в состояние active")
        firewall.commit()
    except Exception as original_error:
        rollback_errors = []
        if old_config is not None:
            try:
                save_naive_config(old_config)
                atomic_write(CADDYFILE, build_caddyfile(old_config))
                _set_permissions()
            except Exception as exc:
                rollback_errors.append(f"config restore: {exc}")
            try:
                _systemctl("restart", SERVICE_NAME)
            except Exception as exc:
                rollback_errors.append(f"service restore: {exc}")
        else:
            NAIVEPROXY_CONF.unlink(missing_ok=True)
            CADDYFILE.unlink(missing_ok=True)
            for unit in (SERVICE_NAME,):
                try:
                    _systemctl("disable", "--now", unit)
                except Exception as exc:
                    rollback_errors.append(f"disable {unit}: {exc}")
        try:
            firewall.rollback()
        except Exception as exc:
            rollback_errors.append(f"firewall restore: {exc}")
        if rollback_errors:
            raise RuntimeError(
                f"{original_error}; ошибки отката: {'; '.join(rollback_errors)}"
            ) from original_error
        raise

    message = (
        f"Сервер: {address}\n"
        f"Порт: {port}/TCP\n"
        "Транспорт: TLS + HTTP/2\n"
        "TLS-сертификат: Let's Encrypt (IP)\n"
        "Forward proxy: NaiveProxy padding enabled\n"
        "Probe resistance: включена\n"
        "Доступ: индивидуальные логин и пароль"
    )
    return NaiveProxySetupResult(
        created=old_config is None,
        port=port,
        username=initial_username,
        password=initial_password,
        message=message,
    )
