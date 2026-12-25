"""Определение состояния серверных VPN-конфигураций."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from config import SERVER_IP
from config.paths import (
    AWG_CONF,
    HYSTERIA_CERT,
    HYSTERIA_CONF,
    NAIVEPROXY_CONF,
    XRAY_CONF,
)
from services.awg.config_manager import get_awg_readiness
from services.awg.runtime import is_awg_installed
from services.hysteria.certificate_manager import validate_ip_certificate
from services.hysteria.config_manager import (
    load_hysteria_config,
    validate_hysteria_config,
)
from services.hysteria.runtime import is_hysteria_installed
from services.naiveproxy.config_manager import load_naive_config
from services.naiveproxy.runtime import (
    is_naiveproxy_installed,
    is_naiveproxy_service_active,
)
from services.xray.config_manager import get_xray_readiness, load_xray_config


@dataclass(frozen=True)
class VpnConfigStatus:
    """Состояние одного VPN-протокола."""

    protocol: str
    installed: bool
    working: bool
    problems: tuple[str, ...] = ()


def _xray_installed() -> bool:
    return shutil.which("xray") is not None


def get_installed_protocols() -> list[str]:
    """Возвращает установленные VPN-протоколы без проверки конфигураций."""
    installed = []

    if _xray_installed():
        installed.append("xray")

    if is_awg_installed():
        installed.append("awg")

    if is_hysteria_installed():
        installed.append("hysteria")

    if is_naiveproxy_installed():
        installed.append("naiveproxy")

    return installed


def _xray_test() -> tuple[bool, str | None]:
    try:
        result = subprocess.run(
            ["xray", "run", "-test", "-config", str(XRAY_CONF)],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)

    if result.returncode == 0:
        return True, None

    return False, result.stderr.strip() or result.stdout.strip() or "Xray test failed"


def get_xray_status() -> VpnConfigStatus:
    if not _xray_installed():
        return VpnConfigStatus("xray", False, False, ("Xray не установлен",))

    if not XRAY_CONF.is_file():
        return VpnConfigStatus("xray", True, False, ("Конфиг Xray не найден",))

    try:
        config = load_xray_config()
        ready, problems = get_xray_readiness(config)
        if not ready:
            return VpnConfigStatus("xray", True, False, tuple(problems))

        tested, error = _xray_test()
        if not tested:
            return VpnConfigStatus(
                "xray",
                True,
                False,
                (error or "Xray не прошёл проверку",),
            )

        return VpnConfigStatus("xray", True, True)
    except Exception as exc:
        return VpnConfigStatus("xray", True, False, (str(exc),))


def get_awg_status() -> VpnConfigStatus:
    if not is_awg_installed():
        return VpnConfigStatus(
            "awg",
            False,
            False,
            ("AmneziaWG не установлен",),
        )

    if not AWG_CONF.is_file():
        return VpnConfigStatus(
            "awg",
            True,
            False,
            ("Конфиг AWG не найден",),
        )

    try:
        content = AWG_CONF.read_text(encoding="utf-8")
        ready, problems = get_awg_readiness(content)

        return VpnConfigStatus(
            "awg",
            True,
            ready,
            tuple(problems),
        )
    except Exception as exc:
        return VpnConfigStatus("awg", True, False, (str(exc),))


def get_hysteria_status() -> VpnConfigStatus:
    if not is_hysteria_installed():
        return VpnConfigStatus("hysteria", False, False, ("Hysteria 2 не установлена",))
    if not HYSTERIA_CONF.is_file():
        return VpnConfigStatus(
            "hysteria", True, False, ("Конфиг Hysteria 2 не найден",)
        )
    try:
        config = load_hysteria_config()
        ready, problems = validate_hysteria_config(config)
        if ready:
            cert_ready, cert_problem = validate_ip_certificate(
                HYSTERIA_CERT, SERVER_IP or ""
            )
            if not cert_ready:
                ready = False
                problems.append(f"TLS-сертификат: {cert_problem}")
        return VpnConfigStatus("hysteria", True, ready, tuple(problems))
    except Exception as exc:
        return VpnConfigStatus("hysteria", True, False, (str(exc),))



def get_naiveproxy_status() -> VpnConfigStatus:
    if not is_naiveproxy_installed():
        return VpnConfigStatus(
            "naiveproxy", False, False, ("NaiveProxy не установлен",)
        )
    if not NAIVEPROXY_CONF.is_file():
        return VpnConfigStatus(
            "naiveproxy", True, False, ("Конфиг NaiveProxy не найден",)
        )
    try:
        config = load_naive_config()
        problems = []
        if config["host"] != SERVER_IP:
            problems.append("Адрес NaiveProxy не совпадает с SERVER_IP")
        cert_ready, cert_problem = validate_ip_certificate(
            config["certificate"], SERVER_IP or ""
        )
        if not cert_ready:
            problems.append(f"TLS-сертификат: {cert_problem}")
        if not Path(config["private_key"]).is_file():
            problems.append(f"Приватный ключ TLS не найден: {config['private_key']}")
        if problems:
            return VpnConfigStatus("naiveproxy", True, False, tuple(problems))
        if not is_naiveproxy_service_active():
            return VpnConfigStatus(
                "naiveproxy", True, False, ("Служба NaiveProxy не активна",)
            )
        return VpnConfigStatus("naiveproxy", True, True)
    except Exception as exc:
        return VpnConfigStatus("naiveproxy", True, False, (str(exc),))


def get_vpn_config_status() -> dict[str, VpnConfigStatus]:
    """Возвращает состояние Xray, AWG, Hysteria 2 и NaiveProxy."""
    return {
        "xray": get_xray_status(),
        "awg": get_awg_status(),
        "hysteria": get_hysteria_status(),
        "naiveproxy": get_naiveproxy_status(),
    }


def get_missing_config_protocols() -> list[str]:
    """Возвращает установленные протоколы без рабочего конфига."""
    return [
        protocol
        for protocol, status in get_vpn_config_status().items()
        if status.installed and not status.working
    ]


def get_initial_setup_protocols() -> list[str]:
    """Возвращает установленные протоколы, для которых конфиг ещё не создавался."""
    statuses = get_vpn_config_status()
    config_paths = {
        "xray": XRAY_CONF,
        "awg": AWG_CONF,
        "hysteria": HYSTERIA_CONF,
        "naiveproxy": NAIVEPROXY_CONF,
    }
    return [
        protocol
        for protocol, status in statuses.items()
        if (
            status.installed
            and not config_paths[protocol].exists()
            and not config_paths[protocol].is_symlink()
        )
    ]


def get_configurable_protocols() -> list[str]:
    """Возвращает все установленные протоколы независимо от наличия конфига."""
    return [
        protocol
        for protocol, status in get_vpn_config_status().items()
        if status.installed
    ]


def protocol_config_exists(protocol: str) -> bool:
    """Проверяет наличие конфига, включая битую символьную ссылку."""
    paths = {
        "xray": XRAY_CONF,
        "awg": AWG_CONF,
        "hysteria": HYSTERIA_CONF,
        "naiveproxy": NAIVEPROXY_CONF,
    }
    path = paths.get(protocol)
    return bool(path and (path.exists() or path.is_symlink()))


def has_missing_vpn_config() -> bool:
    """Нужно ли показывать кнопку настройки VPN."""
    return bool(get_missing_config_protocols())
