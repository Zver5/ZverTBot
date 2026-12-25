"""Cascade-specific validation and adapter for shared Xray client routing."""

from services.cascade.connection_status import get_connection_check
from services.cascade.routing import _cascade_tag
from services.xray.client_routing_applier import apply_client_outbound_route


def _require_successful_connection(chain_id: str) -> None:
    check = get_connection_check(chain_id)
    if not check or check.get("success") is not True:
        raise RuntimeError(
            "Нельзя включить каскад: последняя проверка соединения "
            "не пройдена или ещё не выполнялась. "
            "Сначала выполните успешную проверку связи."
        )


def apply_client_cascade_route(
    chain_id: str,
    client_name: str,
    *,
    enabled: bool,
) -> dict:
    """Apply a client route to a cascade after validating cascade connectivity."""
    result = apply_client_outbound_route(
        _cascade_tag(chain_id),
        client_name,
        enabled=enabled,
        precondition=(
            lambda: _require_successful_connection(chain_id) if enabled else None
        ),
        allow_cascade=True,
    )
    return {
        **result,
        "message": (
            "Маршрут клиента через каскад включён."
            if enabled
            else "Маршрут клиента через каскад отключён."
        ),
    }
