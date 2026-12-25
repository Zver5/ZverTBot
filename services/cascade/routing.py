"""Compatibility adapter for VPN-cascade-specific Xray routing.

Generic per-client routing lives in services.xray.client_routing. This module
only translates a cascade ID into its outbound tag and keeps the existing
cascade-facing API stable for handlers and status views.
"""

import re

from services.xray.client_routing import (
    build_client_outbound_route_candidate,
    discover_vless_clients,
    inspect_client_outbound_route,
)


def discover_cascade_clients(config: dict) -> list[dict]:
    """Backward-compatible name for the shared VLESS client discovery."""
    return discover_vless_clients(config)


def _cascade_tag(chain_id: str) -> str:
    if not isinstance(chain_id, str) or not re.fullmatch(
        r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}", chain_id
    ):
        raise ValueError("Некорректный ID каскада")
    return f"zvertbot-cascade-{chain_id}"


def inspect_client_route(
    config: dict, chain_id: str, client_name: str, client: dict | None = None
) -> dict:
    """Inspect a client's route through a cascade outbound."""
    return inspect_client_outbound_route(
        config,
        _cascade_tag(chain_id),
        client_name,
        client,
    )


def build_client_route_candidate(
    config: dict,
    chain_id: str,
    client_name: str,
    *,
    enabled: bool,
) -> tuple[dict, str, bool]:
    """Build a cascade route using the shared Xray routing engine."""
    return build_client_outbound_route_candidate(
        config,
        _cascade_tag(chain_id),
        client_name,
        enabled=enabled,
        allow_cascade=True,
    )
