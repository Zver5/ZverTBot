"""VPS monitoring checks.

Monitoring classification:
CRITICAL: zvertbot, stats-http
OPTIONAL: backup, xray, awg, hysteria, ssh, fail2ban
DATA COLLECTORS: xray-traffic-collect, geoip-collect
"""

import configparser
import json
import socket
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import urlopen

from config import HA_MONITOR_URL, QNAP_MONITOR_URL, SERVER_IP
from config.paths import (
    BACKUP_REMOTE,
    BACKUP_ROOT_DIR,
    DATA_DIR,
    HYSTERIA_CERT,
    HYSTERIA_CONF,
    NAIVEPROXY_CONF,
    RCLONE_STATUS_JSON,
)
from services.awg.runtime import (
    discover_awg_units,
    get_listening_port,
    is_awg_installed,
)
from services.hysteria.certificate_manager import validate_ip_certificate
from services.hysteria.config_manager import (
    get_hysteria_port,
    load_hysteria_config,
    validate_hysteria_config,
)
from services.hysteria.runtime import is_hysteria_installed
from services.naiveproxy.config_manager import load_naive_config
from services.naiveproxy.runtime import is_naiveproxy_installed
from services.xray.config_manager import load_xray_config
from utils.atomic import atomic_write
from utils.logger import logger
from utils.service_control import run_systemctl


class MonitorCategory(StrEnum):
    CRITICAL = "critical"
    OPTIONAL = "optional"
    DATA_COLLECTOR = "data_collector"


class MonitorState(StrEnum):
    UP = "up"
    DOWN = "down"


class MonitorFailure(StrEnum):
    SYSTEMD_INACTIVE = "systemd_inactive"
    SYSTEMD_FAILED = "systemd_failed"
    NOT_INSTALLED = "not_installed"
    HTTP_FAILED = "http_failed"
    TCP_FAILED = "tcp_failed"
    UDP_FAILED = "udp_failed"
    CLIENT_FAILED = "client_failed"
    BACKUP_FAILED = "backup_failed"
    BACKUP_STALE = "backup_stale"
    BACKUP_TIMESTAMP = "backup_timestamp"
    CONFIG_FAILED = "config_failed"
    CHECK_FAILED = "check_failed"


@dataclass(frozen=True)
class MonitorResult:
    name: str
    category: MonitorCategory
    healthy: bool
    details: str = ""
    failure: MonitorFailure | None = None
    skipped: bool = False


@dataclass(frozen=True)
class StateTransition:
    previous: MonitorState
    current: MonitorState
    notify: bool


CRITICAL_COMPONENTS = frozenset({"zvertbot", "stats-http"})

OPTIONAL_COMPONENTS = frozenset(
    {
        "backup",
        "backup_cloud",
        "xray",
        "awg",
        "hysteria",
        "naiveproxy",
        "ssh",
        "fail2ban",
    }
)

DATA_COLLECTORS = frozenset({"xray-traffic-collect", "geoip-collect"})


def transition_state(
    previous: MonitorState,
    healthy: bool,
) -> StateTransition:
    current = MonitorState.UP if healthy else MonitorState.DOWN
    return StateTransition(
        previous=previous,
        current=current,
        notify=current != previous,
    )


def component_category(name: str) -> MonitorCategory:
    if name in CRITICAL_COMPONENTS:
        return MonitorCategory.CRITICAL
    if name in OPTIONAL_COMPONENTS:
        return MonitorCategory.OPTIONAL
    if name in DATA_COLLECTORS:
        return MonitorCategory.DATA_COLLECTOR
    raise ValueError(f"Unknown monitoring component: {name}")


# Backward-compatible alias for existing tests/callers.
_systemctl = run_systemctl


def _tcp_check(host: str, port: int, timeout: float = 3.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _normalize_http_url(url: str) -> str:
    """Normalize and validate a monitor URL; only HTTP(S) endpoints are allowed."""
    if not isinstance(url, str):
        raise ValueError("monitor URL must be a string")
    url = url.strip()
    if not url:
        return ""
    if any(ord(char) < 33 or ord(char) == 127 for char in url):
        raise ValueError("monitor URL contains whitespace or control characters")

    candidate = url if "://" in url else f"http://{url}"
    try:
        parsed = urlsplit(candidate)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise ValueError(f"invalid monitor URL: {exc}") from exc

    if parsed.scheme.lower() not in {"http", "https"}:
        raise ValueError("monitor URL scheme must be http or https")
    if (
        not parsed.netloc
        or not hostname
        or any(char.isspace() for char in hostname)
    ):
        raise ValueError("monitor URL must include a valid hostname")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("monitor URL must not contain embedded credentials")
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("monitor URL port is out of range")
    return candidate


def _http_check(
    url: str,
    timeout: float = 3.0,
) -> tuple[bool, str]:
    try:
        with urlopen(_normalize_http_url(url), timeout=timeout) as response:
            status = response.status
            if 200 <= status < 400:
                return True, f"HTTP {status}"
            return False, f"HTTP {status}"
    except (OSError, URLError, ValueError) as exc:
        return False, str(exc)


EXTERNAL_MONITOR_TIMEOUT = 5.0
EXTERNAL_MONITOR_CACHE_FILE = DATA_DIR / "vps_external_monitor.json"


@dataclass(frozen=True)
class ExternalHttpMonitor:
    key: str
    name: str
    icon: str
    url: str


EXTERNAL_HTTP_MONITORS = tuple(
    monitor
    for monitor in (
        ExternalHttpMonitor(
            key="home_assistant",
            name="Home Assistant",
            icon="🏠",
            url=HA_MONITOR_URL,
        ),
        ExternalHttpMonitor(
            key="qnap",
            name="QNAP",
            icon="🗄️",
            url=QNAP_MONITOR_URL,
        ),
    )
    if monitor.url
)


def _external_http_check(
    monitor: ExternalHttpMonitor,
) -> tuple[bool, str, float | None]:
    started = time.monotonic()

    try:
        with urlopen(
            _normalize_http_url(monitor.url),
            timeout=EXTERNAL_MONITOR_TIMEOUT,
        ) as response:
            status = response.status
            latency_ms = round((time.monotonic() - started) * 1000)

            if 200 <= status < 400:
                return True, f"HTTP {status}", latency_ms

            return False, f"HTTP {status}", latency_ms

    except (OSError, URLError, ValueError) as exc:
        return False, str(exc), None


def _write_external_monitor_cache(
    monitor: ExternalHttpMonitor,
    healthy: bool,
    details: str,
    latency_ms: float | None,
) -> None:
    try:
        EXTERNAL_MONITOR_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        try:
            cache = json.loads(EXTERNAL_MONITOR_CACHE_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            cache = {}

        if not isinstance(cache, dict):
            cache = {}

        cache[monitor.key] = {
            "name": monitor.name,
            "icon": monitor.icon,
            "url": monitor.url,
            "healthy": healthy,
            "details": details,
            "latency_ms": latency_ms,
            "checked_at": datetime.now(timezone.utc).isoformat(),
        }

        atomic_write(
            EXTERNAL_MONITOR_CACHE_FILE,
            json.dumps(cache, ensure_ascii=False, indent=2) + "\n",
        )
    except OSError:
        logger.warning(
            "monitor.external.cache_write_failed | monitor=%s",
            monitor.key,
            exc_info=True,
        )


def check_external_monitor(
    monitor: ExternalHttpMonitor,
) -> MonitorResult:
    healthy, details, latency_ms = _external_http_check(monitor)

    display_details = details
    if latency_ms is not None:
        display_details = f"{details} · {latency_ms} ms"

    _write_external_monitor_cache(
        monitor,
        healthy,
        details,
        latency_ms,
    )

    return MonitorResult(
        name=monitor.key,
        category=MonitorCategory.OPTIONAL,
        healthy=healthy,
        details=display_details,
        failure=None if healthy else MonitorFailure.HTTP_FAILED,
    )


def check_external_monitors() -> list[MonitorResult]:
    results = []
    for monitor in EXTERNAL_HTTP_MONITORS:
        try:
            results.append(check_external_monitor(monitor))
        except Exception as exc:
            logger.exception(
                "monitor.external.unexpected_failure | monitor=%s",
                monitor.key,
            )
            results.append(
                MonitorResult(
                    name=monitor.key,
                    category=MonitorCategory.OPTIONAL,
                    healthy=False,
                    details=f"monitor check failed: {exc}",
                    failure=MonitorFailure.HTTP_FAILED,
                )
            )
    return results


def check_long_running_service(
    name: str,
    category: MonitorCategory,
    *,
    missing_is_healthy: bool | None = None,
) -> MonitorResult:
    """Check a normal long-running systemd service."""
    unit = f"{name}.service"

    exists = _systemctl("list-unit-files", unit)
    if unit not in exists.stdout:
        if missing_is_healthy is None:
            missing_is_healthy = category == MonitorCategory.OPTIONAL

        if missing_is_healthy:
            return MonitorResult(
                name=name,
                category=category,
                healthy=True,
                details="service not installed",
                skipped=True,
            )

        return MonitorResult(
            name=name,
            category=category,
            healthy=False,
            details="service not installed",
            failure=MonitorFailure.NOT_INSTALLED,
        )

    active = _systemctl("is-active", name)
    state = active.stdout.strip()

    if state == "active":
        return MonitorResult(
            name=name,
            category=category,
            healthy=True,
            details="active",
        )

    failure = (
        MonitorFailure.SYSTEMD_FAILED
        if state == "failed"
        else MonitorFailure.SYSTEMD_INACTIVE
    )

    return MonitorResult(
        name=name,
        category=category,
        healthy=False,
        details=f"systemd state: {state or 'unknown'}",
        failure=failure,
    )


def check_stats_http() -> MonitorResult:
    """Check stats-http service and its local HTTP endpoint."""
    service = check_long_running_service(
        "stats-http",
        MonitorCategory.CRITICAL,
    )

    if not service.healthy or service.skipped:
        return service

    healthy, details = _http_check("http://127.0.0.1:8080/vps-status.json")

    return MonitorResult(
        name="stats-http",
        category=MonitorCategory.CRITICAL,
        healthy=healthy,
        details=details,
        failure=None if healthy else MonitorFailure.HTTP_FAILED,
    )


def _xray_listen_port() -> int | None:
    """Return the first VLESS inbound port configured for Xray."""
    try:
        config = load_xray_config()
    except Exception:
        return None

    for inbound in config.get("inbounds", []):
        if not isinstance(inbound, dict) or inbound.get("protocol") != "vless":
            continue
        try:
            return int(inbound["port"])
        except (KeyError, TypeError, ValueError):
            continue
    return None


def check_xray() -> MonitorResult:
    """Check Xray service and its configured VLESS TCP endpoint."""
    service = check_long_running_service(
        "xray",
        MonitorCategory.OPTIONAL,
    )

    if not service.healthy or service.skipped:
        return service

    port = _xray_listen_port()
    if port is None:
        return MonitorResult(
            name="xray",
            category=MonitorCategory.OPTIONAL,
            healthy=False,
            details="active; VLESS listen port unavailable",
            failure=MonitorFailure.CONFIG_FAILED,
        )

    if _tcp_check("127.0.0.1", port):
        return MonitorResult(
            name="xray",
            category=MonitorCategory.OPTIONAL,
            healthy=True,
            details=f"active; TCP {port} reachable",
        )

    return MonitorResult(
        name="xray",
        category=MonitorCategory.OPTIONAL,
        healthy=False,
        details=f"active; TCP {port} unreachable",
        failure=MonitorFailure.TCP_FAILED,
    )


def check_naiveproxy() -> MonitorResult:
    """Check NaiveProxy systemd service and its configured TCP listener."""
    if not is_naiveproxy_installed() or not NAIVEPROXY_CONF.is_file():
        return MonitorResult(
            name="naiveproxy",
            category=MonitorCategory.OPTIONAL,
            healthy=True,
            details="NaiveProxy not installed or not configured",
            skipped=True,
        )

    service = check_long_running_service("naiveproxy", MonitorCategory.OPTIONAL)
    if not service.healthy or service.skipped:
        return MonitorResult(
            name="naiveproxy",
            category=MonitorCategory.OPTIONAL,
            healthy=service.healthy,
            details=service.details,
            failure=service.failure,
            skipped=service.skipped,
        )

    try:
        config = load_naive_config(NAIVEPROXY_CONF)
        port = int(config["port"])
        users = len(config["users"])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return MonitorResult(
            name="naiveproxy",
            category=MonitorCategory.OPTIONAL,
            healthy=False,
            details=f"active; configuration invalid: {exc}",
            failure=MonitorFailure.CONFIG_FAILED,
        )

    if not _tcp_check("127.0.0.1", port):
        return MonitorResult(
            name="naiveproxy",
            category=MonitorCategory.OPTIONAL,
            healthy=False,
            details=f"active; TCP {port} unreachable",
            failure=MonitorFailure.TCP_FAILED,
        )

    return MonitorResult(
        name="naiveproxy",
        category=MonitorCategory.OPTIONAL,
        healthy=True,
        details=f"active; TCP {port} reachable; {users} users",
    )


def check_hysteria() -> MonitorResult:
    """Check Hysteria 2 service, configured UDP endpoint and IP certificate."""
    if not is_hysteria_installed():
        return MonitorResult(
            name="hysteria",
            category=MonitorCategory.OPTIONAL,
            healthy=True,
            details="Hysteria 2 not installed",
            skipped=True,
        )
    if not HYSTERIA_CONF.is_file():
        return MonitorResult(
            name="hysteria",
            category=MonitorCategory.OPTIONAL,
            healthy=True,
            details="Hysteria 2 installed but not configured",
            skipped=True,
        )

    service = check_long_running_service("hysteria-server", MonitorCategory.OPTIONAL)
    if not service.healthy or service.skipped:
        return MonitorResult(
            name="hysteria",
            category=MonitorCategory.OPTIONAL,
            healthy=service.healthy,
            details=service.details,
            failure=service.failure,
            skipped=service.skipped,
        )

    renew_timer = _systemctl("is-active", "zvertbot-hysteria-cert-renew.timer")
    renew_enabled = _systemctl("is-enabled", "zvertbot-hysteria-cert-renew.timer")
    if (
        renew_timer.returncode != 0
        or renew_timer.stdout.strip() != "active"
        or renew_enabled.returncode != 0
        or renew_enabled.stdout.strip() != "enabled"
    ):
        return MonitorResult(
            name="hysteria",
            category=MonitorCategory.OPTIONAL,
            healthy=False,
            details="Hysteria service active; certificate renewal timer is not active",
            failure=MonitorFailure.CONFIG_FAILED,
        )

    try:
        config = load_hysteria_config(HYSTERIA_CONF)
        ready, problems = validate_hysteria_config(config)
        if not ready:
            return MonitorResult(
                name="hysteria",
                category=MonitorCategory.OPTIONAL,
                healthy=False,
                details="; ".join(problems),
                failure=MonitorFailure.CONFIG_FAILED,
            )
        port = get_hysteria_port(config)
        cert_ok, cert_message = validate_ip_certificate(HYSTERIA_CERT, SERVER_IP or "")
        if not cert_ok:
            return MonitorResult(
                name="hysteria",
                category=MonitorCategory.OPTIONAL,
                healthy=False,
                details=f"active; UDP/{port}; TLS certificate: {cert_message}",
                failure=MonitorFailure.CONFIG_FAILED,
            )
        if "действителен ещё " in cert_message:
            remaining = cert_message.split("действителен ещё ", 1)[1].split(" ч.", 1)[0]
            if remaining.isdigit() and int(remaining) <= 24:
                return MonitorResult(
                    name="hysteria",
                    category=MonitorCategory.OPTIONAL,
                    healthy=False,
                    details=(
                        f"active; UDP/{port}; TLS certificate expires in {remaining}h"
                    ),
                    failure=MonitorFailure.CONFIG_FAILED,
                )
        return MonitorResult(
            name="hysteria",
            category=MonitorCategory.OPTIONAL,
            healthy=True,
            details=f"active; UDP/{port}; {cert_message}",
        )
    except Exception as exc:
        return MonitorResult(
            name="hysteria",
            category=MonitorCategory.OPTIONAL,
            healthy=False,
            details=f"Hysteria check failed: {exc}",
            failure=MonitorFailure.CONFIG_FAILED,
        )


def check_awg_service(
    unit_name: str | None = None,
) -> MonitorResult:
    """Check all AWG systemd units, interfaces and listening ports."""
    if unit_name:
        units = [unit_name]
    else:
        if not is_awg_installed():
            return MonitorResult(
                name="awg",
                category=MonitorCategory.OPTIONAL,
                healthy=True,
                details="AWG service not installed",
                skipped=True,
            )

        units = discover_awg_units()

        if not units:
            return MonitorResult(
                name="awg",
                category=MonitorCategory.OPTIONAL,
                healthy=False,
                details="AWG installed but no service instances found",
                failure=MonitorFailure.SYSTEMD_INACTIVE,
            )

    results = []

    for unit in units:
        active = _systemctl("is-active", unit)
        state = active.stdout.strip() or "unknown"

        if state != "active":
            failure = (
                MonitorFailure.SYSTEMD_FAILED
                if state == "failed"
                else MonitorFailure.SYSTEMD_INACTIVE
            )
            results.append(
                MonitorResult(
                    name="awg",
                    category=MonitorCategory.OPTIONAL,
                    healthy=False,
                    details=f"{unit}: {state}",
                    failure=failure,
                )
            )
            continue

        interface = unit.split("@", 1)[1]
        port = get_listening_port(interface)

        if port is None:
            results.append(
                MonitorResult(
                    name="awg",
                    category=MonitorCategory.OPTIONAL,
                    healthy=False,
                    details=f"{unit} interface unavailable",
                    failure=MonitorFailure.UDP_FAILED,
                )
            )
            continue

        results.append(
            MonitorResult(
                name="awg",
                category=MonitorCategory.OPTIONAL,
                healthy=True,
                details=f"{unit} active; UDP {port}",
            )
        )

    failures = [result for result in results if not result.healthy]
    if failures:
        return MonitorResult(
            name="awg",
            category=MonitorCategory.OPTIONAL,
            healthy=False,
            details="; ".join(result.details for result in results),
            failure=failures[0].failure,
        )

    return MonitorResult(
        name="awg",
        category=MonitorCategory.OPTIONAL,
        healthy=True,
        details="; ".join(result.details for result in results),
    )


def _parse_timestamp(value: str) -> datetime | None:
    value = value.strip()
    if not value:
        return None

    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def check_backup(
    max_age_seconds: int = 9 * 60 * 60,
) -> MonitorResult:
    """Check backup only when its systemd timer is installed."""
    try:
        timer = _systemctl("list-unit-files", "zvertbot-backup.timer")
    except (OSError, subprocess.SubprocessError) as exc:
        return MonitorResult(
            name="backup",
            category=MonitorCategory.OPTIONAL,
            healthy=False,
            details=f"unable to detect backup timer: {exc}",
            failure=MonitorFailure.SYSTEMD_FAILED,
        )

    if timer.returncode != 0:
        error = getattr(timer, "stderr", "") or "systemctl failed"
        return MonitorResult(
            name="backup",
            category=MonitorCategory.OPTIONAL,
            healthy=False,
            details=f"unable to detect backup timer: {error}",
            failure=MonitorFailure.SYSTEMD_FAILED,
        )

    if "zvertbot-backup.timer" not in timer.stdout:
        return MonitorResult(
            name="backup",
            category=MonitorCategory.OPTIONAL,
            healthy=False,
            details="backup timer not installed",
            skipped=True,
        )

    try:
        with open(RCLONE_STATUS_JSON, encoding="utf-8") as file:
            status = json.load(file)
    except FileNotFoundError:
        return MonitorResult(
            name="backup",
            category=MonitorCategory.OPTIONAL,
            healthy=True,
            details="waiting for first backup",
            skipped=True,
        )
    except (OSError, json.JSONDecodeError) as exc:
        return MonitorResult(
            name="backup",
            category=MonitorCategory.OPTIONAL,
            healthy=False,
            details=f"backup status unavailable: {exc}",
            failure=MonitorFailure.BACKUP_FAILED,
        )

    backup_status = status.get("status", "unknown")
    local_status = status.get("local_status")

    # Новый формат разделяет локальный архив и облачную загрузку.
    # Старый local_only также означает, что локальный архив создан успешно.
    if local_status is not None:
        local_ok = local_status == "success"
    else:
        local_ok = backup_status in {"success", "local_only"}

    if not local_ok:
        if not status.get("last_successful_backup"):
            return MonitorResult(
                name="backup",
                category=MonitorCategory.OPTIONAL,
                healthy=True,
                details="waiting for first successful backup",
                skipped=True,
            )
        return MonitorResult(
            name="backup",
            category=MonitorCategory.OPTIONAL,
            healthy=False,
            details=f"local backup status: {local_status or backup_status}",
            failure=MonitorFailure.BACKUP_FAILED,
        )

    completed_at = _parse_timestamp(
        str(status.get("last_successful_backup") or status.get("last_backup", ""))
    )
    if completed_at is None:
        return MonitorResult(
            name="backup",
            category=MonitorCategory.OPTIONAL,
            healthy=False,
            details="last backup timestamp unavailable",
            failure=MonitorFailure.BACKUP_TIMESTAMP,
        )

    age = (
        datetime.now(timezone.utc) - completed_at.astimezone(timezone.utc)
    ).total_seconds()

    if age < 0:
        return MonitorResult(
            name="backup",
            category=MonitorCategory.OPTIONAL,
            healthy=False,
            details="last backup timestamp is in the future",
            failure=MonitorFailure.BACKUP_TIMESTAMP,
        )

    if age > max_age_seconds:
        return MonitorResult(
            name="backup",
            category=MonitorCategory.OPTIONAL,
            healthy=False,
            details=f"last backup is {int(age)} seconds old",
            failure=MonitorFailure.BACKUP_STALE,
        )

    return MonitorResult(
        name="backup",
        category=MonitorCategory.OPTIONAL,
        healthy=True,
        details=f"last backup {int(age)} seconds ago",
    )


def check_ssh() -> MonitorResult:
    """Check SSH service and local TCP port 22."""
    service = check_long_running_service(
        "ssh",
        MonitorCategory.OPTIONAL,
    )

    if not service.healthy or service.skipped:
        return service

    if _tcp_check("127.0.0.1", 22):
        return MonitorResult(
            name="ssh",
            category=MonitorCategory.OPTIONAL,
            healthy=True,
            details="active; TCP 22 reachable",
        )

    return MonitorResult(
        name="ssh",
        category=MonitorCategory.OPTIONAL,
        healthy=False,
        details="active; TCP 22 unreachable",
        failure=MonitorFailure.TCP_FAILED,
    )


def check_fail2ban() -> MonitorResult:
    """Check fail2ban service and fail2ban-client availability."""
    service = check_long_running_service(
        "fail2ban",
        MonitorCategory.OPTIONAL,
    )

    if not service.healthy or service.skipped:
        return service

    try:
        result = subprocess.run(
            ["fail2ban-client", "status"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return MonitorResult(
            name="fail2ban",
            category=MonitorCategory.OPTIONAL,
            healthy=False,
            details=f"active; fail2ban-client unavailable: {exc}",
            failure=MonitorFailure.CLIENT_FAILED,
        )

    if result.returncode == 0:
        return MonitorResult(
            name="fail2ban",
            category=MonitorCategory.OPTIONAL,
            healthy=True,
            details="active; fail2ban-client OK",
        )

    return MonitorResult(
        name="fail2ban",
        category=MonitorCategory.OPTIONAL,
        healthy=False,
        details="active; fail2ban-client failed",
        failure=MonitorFailure.CLIENT_FAILED,
    )


def check_backup_cloud(
    max_age_seconds: int = 9 * 60 * 60,
) -> MonitorResult:
    """Check cloud backup only when rclone remote and OAuth token exist."""
    name = "backup_cloud"
    category = MonitorCategory.OPTIONAL

    def failed(reason: str) -> MonitorResult:
        return MonitorResult(
            name=name,
            category=category,
            healthy=False,
            details=reason,
            failure=MonitorFailure.BACKUP_FAILED,
        )

    def skipped(reason: str) -> MonitorResult:
        return MonitorResult(
            name=name,
            category=category,
            healthy=True,
            details=reason,
            skipped=True,
        )

    remote = BACKUP_REMOTE.strip()
    root_dir = BACKUP_ROOT_DIR.strip()
    if not remote or not root_dir:
        return skipped("cloud backup is not configured")

    try:
        remotes = subprocess.run(
            ["rclone", "listremotes"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if remotes.returncode != 0:
            return failed("unable to inspect rclone remotes")

        configured_remotes = {
            item.strip().rstrip(":")
            for item in remotes.stdout.splitlines()
            if item.strip()
        }
        if remote.rstrip(":") not in configured_remotes:
            return skipped("configured rclone remote is missing")

        config_result = subprocess.run(
            ["rclone", "config", "show", remote],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if config_result.returncode != 0:
            return failed("unable to inspect rclone OAuth configuration")

        config = configparser.ConfigParser(interpolation=None)
        config.read_string(config_result.stdout)
        token = config.get(remote.rstrip(":"), "token", fallback="").strip()
        if not token:
            return skipped("rclone OAuth token is not configured")

    except (
        OSError,
        subprocess.SubprocessError,
        configparser.Error,
        ValueError,
    ) as exc:
        return failed(f"rclone configuration error: {exc}")

    try:
        with open(RCLONE_STATUS_JSON, encoding="utf-8") as file:
            status = json.load(file)
    except FileNotFoundError:
        return skipped("waiting for first cloud backup")
    except (OSError, json.JSONDecodeError) as exc:
        return MonitorResult(
            name=name,
            category=category,
            healthy=False,
            details=f"cloud backup status unavailable: {exc}",
            failure=MonitorFailure.BACKUP_FAILED,
        )

    cloud_status = status.get("cloud_status")
    if cloud_status is None:
        legacy_status = status.get("status", "unknown")
        if legacy_status == "success":
            cloud_status = "success"
        elif legacy_status == "local_only":
            return skipped("cloud backup is not configured")
        else:
            cloud_status = "failed"

    if cloud_status == "not_configured":
        return skipped("cloud backup is not configured")

    if cloud_status != "success":
        if not status.get("last_successful_cloud_backup"):
            return skipped("waiting for first successful cloud backup")
        return MonitorResult(
            name=name,
            category=category,
            healthy=False,
            details=f"cloud backup status: {cloud_status}",
            failure=MonitorFailure.BACKUP_FAILED,
        )

    if "cloud_status" in status:
        completed_at = _parse_timestamp(
            str(
                status.get("last_successful_cloud_backup")
                or status.get("last_cloud_backup")
                or ""
            )
        )
    else:
        # Совместимость со старым форматом status JSON.
        completed_at = _parse_timestamp(str(status.get("last_backup", "")))
    if completed_at is None:
        return MonitorResult(
            name=name,
            category=category,
            healthy=False,
            details="last cloud backup timestamp unavailable",
            failure=MonitorFailure.BACKUP_TIMESTAMP,
        )

    age = (
        datetime.now(timezone.utc) - completed_at.astimezone(timezone.utc)
    ).total_seconds()

    if age < 0:
        return MonitorResult(
            name=name,
            category=category,
            healthy=False,
            details="last cloud backup timestamp is in the future",
            failure=MonitorFailure.BACKUP_TIMESTAMP,
        )

    if age > max_age_seconds:
        return MonitorResult(
            name=name,
            category=category,
            healthy=False,
            details=f"last backup is {int(age)} seconds old",
            failure=MonitorFailure.BACKUP_STALE,
        )

    return MonitorResult(
        name=name,
        category=category,
        healthy=True,
        details=f"last cloud backup {int(age)} seconds ago",
    )


def _safe_monitor_check(
    name: str,
    category: MonitorCategory,
    checker,
) -> MonitorResult:
    """Keep one unexpected component error from aborting the whole monitor run."""
    try:
        return checker()
    except Exception as exc:
        logger.exception("monitor.check.unhandled | component=%s", name)
        return MonitorResult(
            name=name,
            category=category,
            healthy=False,
            details=f"check failed: {exc}",
            failure=MonitorFailure.CHECK_FAILED,
        )


def check_all() -> list[MonitorResult]:
    """Run each monitor independently, even if an optional check fails."""
    checks = (
        (
            "zvertbot",
            MonitorCategory.CRITICAL,
            lambda: check_long_running_service("zvertbot", MonitorCategory.CRITICAL),
        ),
        (
            "zvertbot-vps-monitor",
            MonitorCategory.OPTIONAL,
            lambda: check_long_running_service(
                "zvertbot-vps-monitor", MonitorCategory.OPTIONAL
            ),
        ),
        ("stats-http", MonitorCategory.CRITICAL, check_stats_http),
        ("backup", MonitorCategory.OPTIONAL, check_backup),
        ("backup_cloud", MonitorCategory.OPTIONAL, check_backup_cloud),
        ("xray", MonitorCategory.OPTIONAL, check_xray),
        ("awg", MonitorCategory.OPTIONAL, check_awg_service),
        ("hysteria", MonitorCategory.OPTIONAL, check_hysteria),
        ("naiveproxy", MonitorCategory.OPTIONAL, check_naiveproxy),
        ("ssh", MonitorCategory.OPTIONAL, check_ssh),
        ("fail2ban", MonitorCategory.OPTIONAL, check_fail2ban),
    )

    results = [
        _safe_monitor_check(name, category, checker)
        for name, category, checker in checks
    ]

    try:
        results.extend(check_external_monitors())
    except Exception as exc:
        logger.exception("monitor.check.unhandled | component=external_monitors")
        results.append(
            MonitorResult(
                name="external_monitors",
                category=MonitorCategory.OPTIONAL,
                healthy=False,
                details=f"check failed: {exc}",
                failure=MonitorFailure.CHECK_FAILED,
            )
        )

    return results
