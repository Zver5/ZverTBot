"""
Сбор фактов о состоянии сервера для AI-анализа.
"""

import shutil
import subprocess

from services.awg.runtime import discover_awg_units
from services.vps_monitor import check_all
from utils.service_control import get_service_state


def _run(cmd: list[str], timeout: int = 5) -> str | None:
    """Run a diagnostic command.

    Return an empty string for a successful command with no output and None
    when the command failed. These states must not be presented as equivalent.
    """
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if result.returncode != 0:
            return None
        return result.stdout.strip()
    except Exception:
        return None


def collect_monitoring_facts() -> str:
    """Возвращает компактные результаты всех проверок VPS-мониторинга."""
    try:
        results = check_all()
    except Exception:
        return "MONITORING FACT | checks unavailable"

    if not results:
        return "MONITORING FACT | no checks returned"

    facts = []

    for result in results:
        status = "OK" if result.healthy else "FAIL"
        failure = (
            f" | failure={result.failure.value}" if result.failure is not None else ""
        )
        details = result.details or "no details"
        facts.append(
            "MONITORING FACT | "
            f"{result.name} | category={result.category.value} | "
            f"status={status} | {details}{failure}"
        )

    return "\n".join(facts)


def collect_server_health() -> str:
    parts = []

    parts.append("=== SYSTEM ===")

    uptime = _run(["uptime", "-p"])
    if uptime is None:
        parts.append("Uptime: unavailable (command failed)")
    elif uptime:
        parts.append(f"Uptime: {uptime}")

    load = _run(["cat", "/proc/loadavg"])
    if load is None:
        parts.append("Load: unavailable (command failed)")
    elif load:
        parts.append(f"Load: {' '.join(load.split()[:3])}")

    memory = _run(["free", "-h"])
    if memory is None:
        parts.append("RAM: unavailable (command failed)")
    elif memory:
        parts.append(f"RAM:\n{memory}")

    disk = _run(["df", "-h", "/"])
    if disk is None:
        parts.append("Disk: unavailable (command failed)")
    elif disk:
        parts.append(f"Disk:\n{disk}")

    parts.append("\n=== SERVICES ===")

    for service in [
        "xray",
        "zvertbot",
        "fail2ban",
        "stats-http",
    ]:
        status = get_service_state(service)
        parts.append(f"{service}: {status or 'unknown'}")

    awg_units = discover_awg_units()
    if awg_units:
        for service in awg_units:
            status = get_service_state(service)
            parts.append(f"{service}: {status or 'unknown'}")
    else:
        parts.append("awg: no units detected")

    parts.append("\n=== SECURITY EVENTS ===")

    security = _run(
        [
            "journalctl",
            "-u",
            "ssh",
            "-n",
            "30",
            "--no-pager",
        ]
    )

    if security is None:
        parts.append("SSH events unavailable (journalctl failed)")
    else:
        parts.append(security if security else "No SSH events")

    parts.append("\n=== SYSTEM ERRORS ===")

    errors = _run(
        [
            "journalctl",
            "-p",
            "err",
            "-n",
            "30",
            "--no-pager",
        ]
    )

    if errors is None:
        parts.append("System error events unavailable (journalctl failed)")
    else:
        parts.append(errors if errors else "No system errors")

    parts.append("\n=== FIREWALL ===")

    if shutil.which("iptables"):
        firewall = _run(
            [
                "iptables",
                "-L",
                "-n",
                "--line-numbers",
            ]
        )

        if firewall is None:
            parts.append("Firewall data unavailable (iptables failed)")
        else:
            parts.append(
                f"Rules lines: {len(firewall.splitlines())}"
                if firewall
                else "No data"
            )
    else:
        parts.append("iptables not installed")

    return "\n".join(parts)


SERVICE_MONITOR_NAMES = {
    "bot": "zvertbot",
    "xray": "xray",
    "awg": "awg",
    "hysteria": "hysteria",
}


def collect_monitoring_facts_for_service(service_name: str) -> str:
    """Return authoritative monitoring facts for one AI service."""
    service = service_name.lower().strip()

    monitor_name = SERVICE_MONITOR_NAMES.get(service)
    if monitor_name is None:
        return "=== MONITORING FACTS ===\nNo dedicated monitoring check."

    try:
        results = check_all()
    except Exception:
        return (
            "=== MONITORING FACTS ===\n"
            f"MONITORING FACT | {monitor_name} | checks unavailable"
        )

    matches = [result for result in results if result.name == monitor_name]

    if not matches:
        return (
            "=== MONITORING FACTS ===\n"
            f"MONITORING FACT | {monitor_name} | checks unavailable"
        )

    lines = ["=== MONITORING FACTS ==="]

    for result in matches:
        status = "OK" if result.healthy else "FAIL"
        line = (
            f"MONITORING FACT | {result.name} | "
            f"category={result.category} | status={status}"
        )

        if result.details:
            line += f" | {result.details}"

        if result.failure:
            line += f" | failure={result.failure}"

        lines.append(line)

    return "\n".join(lines)


def collect_server_health_for_ai() -> str:
    """Добавляет к отчёту сервера подтверждённые результаты мониторинга."""
    return "\n".join(
        [
            collect_server_health(),
            "\n=== MONITORING FACTS ===",
            collect_monitoring_facts(),
        ]
    )
