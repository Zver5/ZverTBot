"""Runtime state reader for AmneziaWG."""

from __future__ import annotations

import ipaddress
import re
import shutil
import subprocess
from dataclasses import dataclass

from utils.service_control import list_service_units


@dataclass(frozen=True)
class AwgPeerRuntime:
    """Raw runtime state reported by awg."""

    public_key: str
    endpoint: str
    allowed_ip: str
    rx_bytes: int
    tx_bytes: int
    latest_handshake: str
    allowed_ips: tuple[str, ...] = ()


def extract_endpoint_ip(endpoint: str) -> str | None:
    """Extract a normalized IP address from an AWG endpoint."""
    value = endpoint.strip()

    if not value:
        return None

    if value.startswith("["):
        end = value.find("]")
        if end == -1:
            return None
        value = value[1:end]
    else:
        host, separator, port = value.rpartition(":")
        if separator and port.isdigit():
            value = host

    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        return None


def _parse_transfer(value: str) -> int:
    match = re.search(
        r"([0-9]+(?:\.[0-9]+)?)\s*(B|KiB|MiB|GiB)",
        value,
        re.IGNORECASE,
    )
    if not match:
        raise ValueError("Malformed AWG transfer counter")

    amount = float(match.group(1))
    unit = match.group(2).lower()
    return int(
        amount
        * {
            "b": 1,
            "kib": 1024,
            "mib": 1024**2,
            "gib": 1024**3,
        }[unit]
    )


def _normalize_endpoint(value: str) -> str:
    value = value.strip()
    if value.lower() in {"(none)", "(no endpoint)", "-"}:
        return ""
    return value


def _parse_show_output(output: str) -> dict[str, AwgPeerRuntime]:
    if not isinstance(output, str) or not output.strip():
        raise ValueError("AWG interface output is empty")

    lines = output.splitlines()
    interface_lines = [
        line.strip()
        for line in lines
        if line.strip().lower().startswith("interface:")
    ]
    public_key_lines = [
        line.strip()
        for line in lines
        if line.strip().lower().startswith("public key:")
    ]
    listening_port_lines = [
        line.strip()
        for line in lines
        if line.strip().lower().startswith("listening port:")
    ]
    if (
        len(interface_lines) != 1
        or interface_lines[0].split(":", 1)[1].strip() != "awg0"
        or len(public_key_lines) != 1
        or not public_key_lines[0].split(":", 1)[1].strip()
        or len(listening_port_lines) != 1
    ):
        raise ValueError("AWG output does not contain a valid awg0 interface header")
    try:
        listening_port = int(listening_port_lines[0].split(":", 1)[1].strip())
    except ValueError as exc:
        raise ValueError("AWG interface listening port is malformed") from exc
    if not 1 <= listening_port <= 65535:
        raise ValueError("AWG interface listening port is out of range")

    peers: dict[str, AwgPeerRuntime] = {}
    current: dict[str, object] | None = None

    def flush() -> None:
        nonlocal current
        if current is None:
            return
        public_key = str(current.get("public_key", ""))
        raw_allowed = str(current.get("allowed_ip", ""))
        allowed_ips = tuple(
            value.strip()
            for value in raw_allowed.split(",")
            if value.strip()
        )
        if (
            not public_key
            or not allowed_ips
            or any(value.casefold() in {"(none)", "-"} for value in allowed_ips)
        ):
            raise ValueError("AWG peer is missing PublicKey or AllowedIPs")
        if public_key in peers:
            raise ValueError("AWG runtime contains duplicate PublicKey entries")
        try:
            for allowed_ip in allowed_ips:
                ipaddress.ip_network(allowed_ip, strict=False)
        except ValueError as exc:
            raise ValueError("AWG peer contains malformed AllowedIPs") from exc
        rx_bytes = current.get("rx_bytes")
        tx_bytes = current.get("tx_bytes")
        if (
            type(rx_bytes) is not int
            or rx_bytes < 0
            or type(tx_bytes) is not int
            or tx_bytes < 0
        ):
            raise ValueError("AWG peer contains invalid transfer counters")
        peers[public_key] = AwgPeerRuntime(
            public_key=public_key,
            endpoint=str(current.get("endpoint", "")),
            allowed_ip=allowed_ips[0].split("/", 1)[0],
            rx_bytes=rx_bytes,
            tx_bytes=tx_bytes,
            latest_handshake=str(current.get("latest_handshake", "never")),
            allowed_ips=allowed_ips,
        )
        current = None

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue
        lower = line.lower()

        if lower.startswith("peer:"):
            flush()
            current = {
                "public_key": re.sub(r"\s+", "", line.split(":", 1)[1]),
                "endpoint": "",
                "allowed_ip": "",
                # awg show omits transfer when both counters are zero.
                "rx_bytes": 0,
                "tx_bytes": 0,
                "latest_handshake": "never",
            }
            continue

        if current is None:
            interface_fields = (
                "interface:",
                "private key:",
                "public key:",
                "listening port:",
                "fwmark:",
                "jc:",
                "jmin:",
                "jmax:",
                "s1:",
                "s2:",
                "s3:",
                "s4:",
                "h1:",
                "h2:",
                "h3:",
                "h4:",
                "i1:",
                "i2:",
                "i3:",
                "i4:",
                "i5:",
                "header protection key:",
                "content padding addition:",
                "rekey after time:",
                "rekey timeout:",
                "reject after time:",
                "keepalive timeout:",
                "max handshake attempts:",
                "random trailers:",
                "disable cookies:",
            )
            if not lower.startswith(interface_fields):
                raise ValueError("AWG interface output contains an unknown field")
            continue

        if lower.startswith("endpoint:"):
            current["endpoint"] = _normalize_endpoint(line.split(":", 1)[1])
        elif lower.startswith("allowed ips:"):
            current["allowed_ip"] = line.split(":", 1)[1].strip()
        elif lower.startswith("latest handshake:"):
            current["latest_handshake"] = line.split(":", 1)[1].strip()
        elif lower.startswith("transfer:"):
            transfer = line.split(":", 1)[1]

            received = re.search(
                r"([0-9]+(?:\.[0-9]+)?)\s*(B|KiB|MiB|GiB)\s*received",
                transfer,
                re.IGNORECASE,
            )
            sent = re.search(
                r"([0-9]+(?:\.[0-9]+)?)\s*(B|KiB|MiB|GiB)\s*sent",
                transfer,
                re.IGNORECASE,
            )

            if not received or not sent:
                raise ValueError("AWG transfer line is incomplete or malformed")
            current["rx_bytes"] = _parse_transfer(received.group(0))
            current["tx_bytes"] = _parse_transfer(sent.group(0))
        elif lower.startswith(("preshared key:", "persistent keepalive:")):
            continue
        else:
            raise ValueError("AWG peer output contains an unknown field")

    flush()
    return peers


def is_awg_installed() -> bool:
    """Return whether AmneziaWG tools and its systemd template are installed."""
    if shutil.which("awg") is None:
        return False

    try:
        result = subprocess.run(
            [
                "systemctl",
                "list-unit-files",
                "awg-quick@.service",
                "--no-legend",
                "--no-pager",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False

    return "awg-quick@.service" in result.stdout


def discover_awg_units() -> list[str]:
    """Return installed AWG systemd units."""
    return [
        unit
        for unit in list_service_units("awg-quick@*.service")
        if unit.startswith("awg-quick@")
    ]


def get_interface_output(interface: str) -> str | None:
    """Return `awg show <interface>` output."""
    try:
        result = subprocess.run(
            ["awg", "show", interface],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (
        FileNotFoundError,
        subprocess.CalledProcessError,
        subprocess.TimeoutExpired,
    ):
        return None

    if result.returncode != 0:
        return None

    return result.stdout


def get_listening_port(interface: str) -> int | None:
    """Return AWG listening UDP port for an interface."""
    output = get_interface_output(interface)

    if output is None:
        return None

    for line in output.splitlines():
        if not line.strip().startswith("listening port:"):
            continue

        value = line.split(":", 1)[1].strip()

        try:
            return int(value)
        except ValueError:
            return None

    return None


def get_runtime_peers_snapshot() -> dict[str, AwgPeerRuntime] | None:
    """Return AWG peers, or None when the runtime state cannot be read."""
    output = get_interface_output("awg0")
    if output is None:
        return None
    return _parse_show_output(output)


def get_runtime_peers() -> dict[str, AwgPeerRuntime]:
    """Return normalized runtime state for all AWG peers."""
    return get_runtime_peers_snapshot() or {}


def get_latest_handshakes_snapshot() -> dict[str, int] | None:
    """Return a complete handshake snapshot, or None when unavailable/malformed."""
    try:
        result = subprocess.run(
            ["awg", "show", "awg0", "latest-handshakes"],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
        return None

    handshakes: dict[str, int] = {}
    if not result.stdout.strip():
        return handshakes
    for raw_line in result.stdout.splitlines():
        parts = raw_line.split("\t")
        if len(parts) != 2 or not parts[0].strip():
            return None
        public_key, raw_timestamp = parts[0].strip(), parts[1].strip()
        if public_key in handshakes or not raw_timestamp.isdecimal():
            return None
        handshakes[public_key] = int(raw_timestamp)
    return handshakes


def get_latest_handshakes() -> dict[str, int]:
    """Legacy wrapper; use the snapshot API when absence and failure differ."""
    return get_latest_handshakes_snapshot() or {}
