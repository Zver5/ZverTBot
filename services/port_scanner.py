"""
Локальный аудит слушающих TCP/UDP-портов VPS.

Сканирование использует ss и сопоставляет найденные сокеты с текущей
конфигурацией Xray/AWG. Оно не проверяет доступность портов извне и не
заменяет аудит firewall.
"""

from __future__ import annotations

import ipaddress
import re
import subprocess

from services.awg.runtime import discover_awg_units, get_listening_port
from services.xray.config_manager import load_xray_config
from utils.logger import logger

_PROCESS_LABELS = {
    "sshd": "SSH",
    "xray": "Xray",
    "awg": "AmneziaWG",
    "hysteria": "Hysteria",
    "naive": "NaiveProxy",
    "naiveproxy": "NaiveProxy",
    "nginx": "Nginx",
    "caddy": "Caddy",
    "docker-proxy": "Docker",
    "mosquitto": "Mosquitto",
    "systemd-resolve": "Локальный DNS-resolver",
    "caddy-naive": "Caddy / NaiveProxy",
}


def _valid_port(value: object) -> str | None:
    """Return a normalized TCP/UDP port or None for invalid values."""
    try:
        port = int(value)
    except (TypeError, ValueError):
        return None
    return str(port) if 1 <= port <= 65535 else None


def _get_expected_ports() -> tuple[dict[tuple[str, str], dict[str, str]], list[str]]:
    """Discover expected VPN listeners from the live Xray and AWG configuration."""
    expected: dict[tuple[str, str], dict[str, str]] = {}
    warnings: list[str] = []

    try:
        config = load_xray_config()
        inbounds = config.get("inbounds", []) if isinstance(config, dict) else []
        if not isinstance(inbounds, list):
            raise ValueError("Некорректный список Xray inbounds")

        for index, inbound in enumerate(inbounds, start=1):
            if not isinstance(inbound, dict):
                continue
            port = _valid_port(inbound.get("port"))
            if port is None:
                continue

            protocol = str(inbound.get("protocol") or "unknown").upper()
            tag = str(inbound.get("tag") or f"inbound #{index}")
            expected[("TCP", port)] = {
                "service": "Xray",
                "desc": f"{protocol} · {tag}",
            }
    except Exception as exc:
        warnings.append("Не удалось прочитать конфигурацию Xray")
        logger.warning("port_scanner.xray_discovery.failed | error=%s", exc)

    try:
        for unit in discover_awg_units():
            interface = unit.split("@", 1)[1] if "@" in unit else unit
            try:
                port = _valid_port(get_listening_port(interface))
            except Exception as exc:
                logger.warning(
                    "port_scanner.awg_discovery.failed | unit=%s error=%s",
                    unit,
                    exc,
                )
                warnings.append(f"Не удалось проверить AWG-интерфейс {interface}")
                continue

            if port is not None:
                expected[("UDP", port)] = {
                    "service": "AmneziaWG",
                    "desc": interface,
                }
    except Exception as exc:
        warnings.append("Не удалось обнаружить интерфейсы AmneziaWG")
        logger.warning("port_scanner.awg_discovery.failed | error=%s", exc)

    return expected, warnings


def _parse_local_endpoint(value: str) -> tuple[str, str] | None:
    """Parse ss Local Address:Port into (address, port), including IPv6."""
    host, separator, port_value = value.rpartition(":")
    if not separator:
        return None

    port = _valid_port(port_value)
    if port is None:
        return None

    host = host.strip()
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    if not host:
        return None

    # ss may append an interface zone to loopback addresses (e.g. 127.0.0.53%lo).
    # It is redundant for loopback, but must be preserved for link-local IPv6.
    if "%" in host:
        base_host = host.split("%", 1)[0]
        try:
            if ipaddress.ip_address(base_host).is_loopback:
                host = base_host
        except ValueError:
            pass

    return host, port


def _bind_description(address: str) -> str:
    """Describe whether a socket is bound to all, loopback, or one interface."""
    if address in {"*", "0.0.0.0", "::"}:
        return "все интерфейсы"

    normalized = address.split("%", 1)[0]
    try:
        if ipaddress.ip_address(normalized).is_loopback:
            return "только localhost"
    except ValueError:
        pass

    return address


def _parse_process(line: str) -> str:
    """Extract the process name from ss users metadata."""
    match = re.search(r'users:\(\("([^"]+)"', line)
    return match.group(1) if match else "не определён"


def _read_listeners(protocol: str) -> list[dict[str, str]]:
    """Read listening sockets for one transport protocol."""
    flag = "-t" if protocol == "TCP" else "-u"
    result = subprocess.run(
        ["ss", "-H", "-l", "-n", flag, "-p"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    if result.returncode != 0:
        detail = result.stderr.strip() or f"ss завершилась с кодом {result.returncode}"
        raise RuntimeError(f"Не удалось получить {protocol}-сокеты: {detail}")

    listeners: dict[tuple[str, str, str], dict[str, str]] = {}
    for line in result.stdout.splitlines():
        parts = line.split(maxsplit=5)
        if len(parts) < 4:
            continue

        state = parts[0]
        if protocol == "TCP" and state != "LISTEN":
            continue

        endpoint = _parse_local_endpoint(parts[3])
        if endpoint is None:
            continue
        address, port = endpoint
        process = _parse_process(parts[5]) if len(parts) > 5 else "не определён"

        item = {
            "port": port,
            "proto": protocol,
            "address": address,
            "bind": _bind_description(address),
            "proc": process,
        }
        listeners[(protocol, port, address)] = item

    return list(listeners.values())


def scan_open_ports() -> str:
    """Build a local inventory of listening TCP/UDP sockets."""
    try:
        listeners = _read_listeners("TCP") + _read_listeners("UDP")
    except (FileNotFoundError, subprocess.TimeoutExpired, RuntimeError) as exc:
        logger.error("port_scanner.scan.failed | error=%s", exc)
        return f"❌ Не удалось выполнить аудит портов: {exc}"
    except Exception as exc:
        logger.exception("port_scanner.scan.unexpected | error=%s", exc)
        return "❌ Во время аудита портов произошла непредвиденная ошибка."

    expected, warnings = _get_expected_ports()
    configured: list[dict[str, str]] = []
    recognized: list[dict[str, str]] = []
    unknown: list[dict[str, str]] = []

    for listener in listeners:
        key = (listener["proto"], listener["port"])
        configured_service = expected.get(key)
        if configured_service:
            configured.append({**listener, **configured_service})
            continue

        process_label = _PROCESS_LABELS.get(listener["proc"])
        if process_label:
            recognized.append({**listener, "service": process_label})
        else:
            unknown.append(listener)

    def sort_key(item: dict[str, str]) -> tuple[int, str, str]:
        return int(item["port"]), item["proto"], item["address"]

    configured.sort(key=sort_key)
    recognized.sort(key=sort_key)
    unknown.sort(key=sort_key)

    lines = [
        "🔍 *Аудит сетевых портов*",
        "",
        (
            f"📥 *TCP:* "
            f"{sum(item['proto'] == 'TCP' for item in listeners)} слушающих сокетов"
        ),
        (
            f"📡 *UDP:* "
            f"{sum(item['proto'] == 'UDP' for item in listeners)} слушающих сокетов"
        ),
    ]

    if configured:
        lines.extend(["", "✅ *Службы по конфигурации VPN:*"])
        for item in configured:
            lines.append(
                f"• `{item['port']}/{item['proto'].lower()}` · "
                f"`{item['address']}` — {item['service']} ({item['desc']})"
            )

    if recognized:
        lines.extend(["", "ℹ️ *Распознанные службы:*"])
        for item in recognized:
            lines.append(
                f"• `{item['port']}/{item['proto'].lower()}` · "
                f"`{item['address']}` — {item['service']} "
                f"({item['bind']}; процесс: {item['proc']})"
            )

    if unknown:
        lines.extend(["", "⚠️ *Неизвестные службы — требуется проверка:*"])
        for item in unknown:
            lines.append(
                f"• `{item['port']}/{item['proto'].lower()}` · "
                f"`{item['address']}` — процесс: {item['proc']} "
                f"({item['bind']})"
            )

    if not listeners:
        lines.extend(["", "Слушающих TCP/UDP-портов не обнаружено."])

    if warnings:
        lines.extend(["", "⚠️ *Неполнота проверки конфигурации:*"])
        lines.extend(f"• {warning}" for warning in warnings)
        lines.append(
            "Неизвестные порты нельзя считать безопасными или подозрительными "
            "только по этой проверке."
        )

    lines.extend(
        [
            "",
            "━━━━━━━━━━━━━━━━━━━━━",
            f"📊 *Всего сокетов:* {len(listeners)}",
            f"• По конфигурации VPN: {len(configured)}",
            f"• Распознано по процессу: {len(recognized)}",
            f"• Неизвестных: {len(unknown)}",
            "",
            "ℹ️ Проверка локальная: она показывает слушающие сокеты, "
            "но не проверяет доступность извне и правила firewall.",
        ]
    )
    return "\n".join(lines) + "\n"
