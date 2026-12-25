"""Transactional application of generic per-client Xray outbound routes."""

from collections.abc import Callable

from services.xray import config_manager
from services.xray.client_routing import build_client_outbound_route_candidate
from services.xray.config_transaction import apply_xray_config
from utils.client_operation_lock import client_operation_lock


@client_operation_lock
def apply_client_outbound_route(
    outbound_tag: str,
    client_name: str,
    *,
    enabled: bool,
    precondition: Callable[[], None] | None = None,
    allow_cascade: bool = False,
) -> dict:
    """Assign or remove one VLESS client's route to any existing Xray outbound."""
    if precondition is not None:
        precondition()
    original = config_manager.load_xray_config()
    candidate, tag, changed = build_client_outbound_route_candidate(
        original,
        outbound_tag,
        client_name,
        enabled=enabled,
        allow_cascade=allow_cascade,
    )
    if not changed:
        return {
            "changed": False,
            "enabled": enabled,
            "client": client_name,
            "outbound_tag": tag,
            "backup": None,
        }

    if not config_manager.validate_xray_config(candidate):
        raise ValueError("Изменённая конфигурация маршрута не прошла проверку Xray")

    result = apply_xray_config(
        candidate,
        expected_config=original,
        require_active=True,
    )
    return {
        "changed": result["changed"],
        "enabled": enabled,
        "client": client_name,
        "outbound_tag": tag,
        "backup": result["backup"],
    }
