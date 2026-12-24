"""Application of client-specific cascade routing through Xray transaction core."""

from services.cascade.connection_status import get_connection_check
from services.cascade.routing import build_client_route_candidate
from services.xray import config_manager
from services.xray.config_transaction import apply_xray_config
from utils.client_operation_lock import client_operation_lock


@client_operation_lock
def apply_client_cascade_route(
    chain_id: str,
    client_name: str,
    *,
    enabled: bool,
) -> dict:
    """Apply or remove a client-specific cascade route transactionally."""
    if enabled:
        check = get_connection_check(chain_id)
        if not check or check.get("success") is not True:
            raise RuntimeError(
                "Нельзя включить каскад: последняя проверка соединения "
                "не пройдена или ещё не выполнялась. "
                "Сначала выполните успешную проверку связи."
            )

    original_config = config_manager.load_xray_config()
    candidate, outbound_tag, changed = build_client_route_candidate(
        original_config,
        chain_id,
        client_name,
        enabled=enabled,
    )

    if not changed:
        return {
            "changed": False,
            "enabled": enabled,
            "client": client_name,
            "outbound_tag": outbound_tag,
            "backup": None,
            "message": ("Маршрут уже включён." if enabled else "Маршрут уже отключён."),
        }

    if not config_manager.validate_xray_config(candidate):
        raise ValueError("Изменённая конфигурация маршрута не прошла проверку Xray")

    result = apply_xray_config(
        candidate,
        expected_config=original_config,
        require_active=True,
    )

    return {
        "changed": result["changed"],
        "enabled": enabled,
        "client": client_name,
        "outbound_tag": outbound_tag,
        "backup": result["backup"],
        "message": (
            "Маршрут клиента через каскад включён."
            if enabled
            else "Маршрут клиента через каскад отключён."
        ),
    }
