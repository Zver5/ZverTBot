"""Fail-closed AmneziaWG address allocation across every peer source."""

from __future__ import annotations

import ipaddress

from data.storage import load_awg_registry
from services.awg.config_manager import load_awg_config, parse_awg_peers
from services.awg.runtime import get_runtime_peers_snapshot

_POOL = tuple(ipaddress.ip_address(f"10.66.66.{value}") for value in range(8, 100))


def _networks(values: tuple[str, ...] | list[str], source: str):
    networks = []
    for value in values:
        if not isinstance(value, str) or not value.strip():
            raise RuntimeError(f"AWG {source} contains an empty AllowedIPs entry")
        try:
            networks.append(ipaddress.ip_network(value.strip(), strict=False))
        except ValueError as exc:
            raise RuntimeError(
                f"AWG {source} contains an invalid AllowedIPs entry"
            ) from exc
    return networks


def _peer_allowed_ips(peer) -> tuple[str, ...]:
    values = getattr(peer, "allowed_ips", ())
    if values:
        return tuple(values)
    legacy = getattr(peer, "allowed_ip", "")
    return (legacy,) if legacy else ()


def _load_reserved_networks() -> list:
    registry = load_awg_registry()
    if not isinstance(registry, dict):
        raise RuntimeError("AWG registry is unavailable or malformed")

    config = load_awg_config()
    if not isinstance(config, str) or not config.strip():
        raise RuntimeError("AWG persistent config is unavailable or empty")
    configured_peers = parse_awg_peers(config)
    peer_blocks = sum(
        line.strip().lower() == "[peer]" for line in config.splitlines()
    )
    if peer_blocks != len(configured_peers):
        raise RuntimeError("AWG persistent config contains malformed peer blocks")

    config_by_key = {}
    networks = []
    for peer in configured_peers:
        if peer.public_key in config_by_key:
            raise RuntimeError("AWG config contains duplicate PublicKey entries")
        config_by_key[peer.public_key] = peer
        allowed = _peer_allowed_ips(peer)
        if not allowed:
            raise RuntimeError("AWG config peer has no AllowedIPs")
        networks.extend(_networks(allowed, "persistent config"))

    registry_keys = set()
    for username, record in registry.items():
        if not isinstance(username, str) or not isinstance(record, dict):
            raise RuntimeError("AWG registry contains a malformed client entry")
        public_key = record.get("pubkey")
        if public_key is not None:
            if not isinstance(public_key, str) or not public_key.strip():
                raise RuntimeError("AWG registry client has an invalid PublicKey")
            if public_key in registry_keys:
                raise RuntimeError("AWG registry contains duplicate PublicKey entries")
            registry_keys.add(public_key)
        configured = config_by_key.get(public_key) if public_key else None

        ip_value = record.get("ip")
        if ip_value is not None:
            if not isinstance(ip_value, str) or not ip_value.strip():
                raise RuntimeError("AWG registry contains an invalid client IP")
            networks.extend(_networks((ip_value,), "registry"))
        elif configured is None:
            raise RuntimeError(
                "AWG registry client has no IP in registry or persistent config"
            )

    runtime_peers = get_runtime_peers_snapshot()
    if runtime_peers is None:
        raise RuntimeError(
            "AWG runtime peer enumeration is unavailable; refusing IP allocation"
        )
    if not isinstance(runtime_peers, dict):
        raise RuntimeError("AWG runtime peer snapshot is malformed")
    for public_key, peer in runtime_peers.items():
        if not isinstance(public_key, str) or not public_key or peer is None:
            raise RuntimeError("AWG runtime snapshot contains an invalid peer")
        allowed = _peer_allowed_ips(peer)
        if not allowed:
            raise RuntimeError("AWG runtime peer has no valid AllowedIPs")
        networks.extend(_networks(allowed, "runtime"))

    return networks


def get_used_awg_ips() -> set[str]:
    """Return pool addresses reserved by registry, persistent config or runtime."""
    networks = _load_reserved_networks()
    return {
        str(candidate)
        for candidate in _POOL
        if any(candidate in network for network in networks)
    }


def find_free_awg_ip() -> str | None:
    """Return the first free pool address, failing closed on unknown peer state."""
    used = get_used_awg_ips()
    for candidate in _POOL:
        value = str(candidate)
        if value not in used:
            return value
    return None
