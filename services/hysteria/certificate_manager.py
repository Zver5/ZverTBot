"""Let's Encrypt short-lived IP certificate lifecycle for Hysteria 2."""

from __future__ import annotations

import ipaddress
import os
import shutil
import socket
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

from config.paths import HYSTERIA_CERT, HYSTERIA_KEY

CERT_NAME = "hysteria-ip"
LE_LIVE_DIR = Path(f"/etc/letsencrypt/live/{CERT_NAME}")
CERTBOT_VENV = Path("/opt/zvertbot-certbot/bin/certbot")


def check_http_challenge_port(ip: str) -> None:
    """Check TCP/80 on the public address used by the HTTP-01 challenge."""
    address = ipaddress.ip_address(ip)
    family = socket.AF_INET if address.version == 4 else socket.AF_INET6
    try:
        with socket.socket(family, socket.SOCK_STREAM) as probe:
            probe.bind((str(address), 80))
    except OSError as exc:
        raise RuntimeError(
            "TCP/80 занят или недоступен. Для выпуска и продления IP-сертификата "
            "Let's Encrypt используется HTTP-01 standalone; освободите TCP/80 "
            "и повторите настройку."
        ) from exc
    finally:
        for sock in sockets:
            sock.close()


def certbot_binary() -> str:
    if CERTBOT_VENV.is_file():
        return str(CERTBOT_VENV)
    found = shutil.which("certbot")
    if found:
        return found
    raise FileNotFoundError("Certbot 5.4+ не установлен")


def _run(args: list[str], *, timeout: int = 300) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )


def validate_ip_certificate(
    certificate: Path | str,
    ip: str,
) -> tuple[bool, str]:
    try:
        normalized_ip = str(ipaddress.ip_address(ip))
    except ValueError:
        return False, "Некорректный IP-адрес"

    path = Path(certificate)
    if not path.is_file():
        return False, f"Сертификат не найден: {path}"

    check = _run(
        ["openssl", "x509", "-in", str(path), "-noout", "-checkip", normalized_ip],
        timeout=15,
    )
    if check.returncode:
        return False, check.stderr.strip() or "IP не найден в SAN сертификата"

    expiry = _run(
        ["openssl", "x509", "-in", str(path), "-noout", "-enddate"],
        timeout=15,
    )
    if expiry.returncode:
        return False, expiry.stderr.strip() or "Не удалось прочитать срок сертификата"

    value = expiry.stdout.strip().partition("=")[2]
    try:
        expires_at = datetime.strptime(value, "%b %d %H:%M:%S %Y %Z").replace(
            tzinfo=timezone.utc
        )
    except ValueError:
        return False, "Не удалось разобрать срок действия сертификата"

    remaining = expires_at - datetime.now(timezone.utc)
    if remaining <= timedelta(0):
        return False, "Сертификат уже истёк"
    hours = int(remaining.total_seconds() // 3600)
    return True, f"Сертификат действителен ещё {hours} ч."


def install_issued_certificate(
    *,
    ip: str,
    lineage: Path | str = LE_LIVE_DIR,
    certificate: Path | str = HYSTERIA_CERT,
    private_key: Path | str = HYSTERIA_KEY,
) -> None:
    source = Path(lineage)
    source_cert = source / "fullchain.pem"
    source_key = source / "privkey.pem"
    valid, message = validate_ip_certificate(source_cert, ip)
    if not valid:
        raise RuntimeError(f"Сертификат Let's Encrypt не прошёл проверку: {message}")
    if not source_key.is_file():
        raise FileNotFoundError(f"Приватный ключ Let's Encrypt не найден: {source_key}")

    cert_public_key = _run(
        ["openssl", "x509", "-in", str(source_cert), "-pubkey", "-noout"],
        timeout=15,
    )
    key_public_key = _run(
        ["openssl", "pkey", "-in", str(source_key), "-pubout"],
        timeout=15,
    )
    if (
        cert_public_key.returncode
        or key_public_key.returncode
        or cert_public_key.stdout.strip() != key_public_key.stdout.strip()
    ):
        raise RuntimeError("TLS-сертификат и приватный ключ не образуют пару")

    target_cert = Path(certificate)
    target_key = Path(private_key)
    if target_cert.parent.name != "current" or target_key.parent != target_cert.parent:
        raise ValueError(
            "Hysteria certificate paths must use the shared current/ directory"
        )

    cert_root = target_cert.parent.parent
    releases_dir = cert_root / "releases"
    releases_dir.mkdir(parents=True, exist_ok=True)
    release_name = f"release-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S%f')}"
    release_dir = releases_dir / release_name
    release_dir.mkdir(mode=0o750)
    release_cert = release_dir / "fullchain.pem"
    release_key = release_dir / "privkey.pem"
    temporary_link = cert_root / "current.new"
    try:
        shutil.copy2(source_cert, release_cert)
        shutil.copy2(source_key, release_key)
        os.chmod(release_cert, 0o640)
        os.chmod(release_key, 0o640)
        os.chmod(release_dir, 0o750)
        import grp

        gid = grp.getgrnam("hysteria").gr_gid
        os.chown(releases_dir, 0, gid)
        os.chown(release_dir, 0, gid)
        os.chown(release_cert, 0, gid)
        os.chown(release_key, 0, gid)
        temporary_link.unlink(missing_ok=True)
        os.symlink(Path("releases") / release_name, temporary_link)
        os.replace(temporary_link, cert_root / "current")
    finally:
        temporary_link.unlink(missing_ok=True)


def issue_ip_certificate(
    ip: str,
    *,
    certbot: str | None = None,
    force_renewal: bool = False,
) -> str:
    try:
        normalized_ip = str(ipaddress.ip_address(ip))
    except ValueError as exc:
        raise ValueError("Для сертификата Hysteria 2 нужен корректный IP") from exc
    if ipaddress.ip_address(normalized_ip).version != 4:
        raise ValueError("В первой версии поддерживается публичный IPv4 VPS")

    command = certbot or certbot_binary()
    arguments = [
        command,
        "certonly",
        "--standalone",
        "--non-interactive",
        "--agree-tos",
        "--register-unsafely-without-email",
        "--preferred-profile",
        "shortlived",
        "--ip-address",
        normalized_ip,
        "--cert-name",
        CERT_NAME,
    ]
    if force_renewal:
        arguments.append("--force-renewal")
    result = _run(arguments, timeout=600)
    if result.returncode:
        details = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(
            f"Не удалось получить IP-сертификат Let's Encrypt: {details}"
        )

    install_issued_certificate(ip=normalized_ip)
    return normalized_ip


def ensure_ip_certificate(ip: str, *, certbot: str | None = None) -> str:
    """Keep a valid IP certificate installed; renew/reissue when needed."""
    source_cert = LE_LIVE_DIR / "fullchain.pem"
    valid, _message = validate_ip_certificate(source_cert, ip)
    if valid:
        check = _run(
            [
                "openssl",
                "x509",
                "-in",
                str(source_cert),
                "-noout",
                "-checkend",
                "86400",
            ],
            timeout=15,
        )
        if check.returncode == 0:
            install_issued_certificate(ip=ip)
            return ip

        command = certbot or certbot_binary()
        result = _run(
            [
                command,
                "renew",
                "--cert-name",
                CERT_NAME,
                "--force-renewal",
                "--non-interactive",
            ],
            timeout=600,
        )
        if result.returncode:
            details = result.stderr.strip() or result.stdout.strip()
            raise RuntimeError(
                f"Не удалось обновить IP-сертификат Let's Encrypt: {details}"
            )
        install_issued_certificate(ip=ip)
        return ip

    # The VPS public IP changed, or the previous certificate is unusable.
    # Reissue the named lineage for the current IP instead of renewing
    # its old identifier.
    return issue_ip_certificate(
        ip,
        certbot=certbot,
        force_renewal=source_cert.is_file(),
    )
