"""Atomic application of a complete VPN cascade wizard setup."""

from services.cascade.applier import (
    build_cascade_candidate,
    build_cascade_replacement_candidate,
)
from services.cascade.connection_status import delete_connection_check
from services.cascade.credentials import (
    delete_cascade_credentials,
    get_cascade_credentials,
    save_cascade_credentials,
)
from services.cascade.repository import update_chain_status
from services.cascade.routing import build_client_route_candidate
from services.xray import config_manager, config_transaction
from utils.client_operation_lock import client_operation_lock


def _apply_xray_and_credentials(
    candidate,
    expected_config,
    chain_id,
    connection,
    status_update=None,
):
    """Apply Xray and commit cascade metadata with compensating rollback."""
    previous = get_cascade_credentials(chain_id)
    credentials_write_attempted = False

    def commit_metadata():
        nonlocal credentials_write_attempted
        credentials_write_attempted = True
        save_cascade_credentials(chain_id, connection)
        delete_connection_check(chain_id)
        if status_update is not None:
            status_update()

    try:
        result = config_transaction.apply_xray_config(
            candidate,
            expected_config=expected_config,
            require_active=True,
            after_restart=commit_metadata,
        )
        # An identical Xray candidate skips the restart callback, but metadata
        # still needs to be reconciled with the selected connection.
        if not result["changed"]:
            commit_metadata()
    except Exception as original_error:
        if credentials_write_attempted:
            try:
                if previous is None:
                    delete_cascade_credentials(chain_id)
                else:
                    save_cascade_credentials(chain_id, previous)
            except Exception as rollback_error:
                raise RuntimeError(
                    f"Каскад не применён: {original_error}. "
                    f"ОШИБКА ВОССТАНОВЛЕНИЯ CREDENTIALS: {rollback_error}"
                ) from original_error
        raise

    return result["backup"]

@client_operation_lock
def apply_cascade_setup(
    chain_id: str,
    connection: dict,
    client_names: list[str],
    expected_node_ids: list[str] | None = None,
) -> dict:
    """Add one managed outbound and route selected clients in one Xray transaction."""
    if not isinstance(client_names, list) or not client_names:
        raise ValueError("Выберите хотя бы одного VLESS-клиента")
    if any(not isinstance(name, str) or not name for name in client_names):
        raise ValueError("Некорректный список VLESS-клиентов")
    if len(set(client_names)) != len(client_names):
        raise ValueError("Список VLESS-клиентов содержит повторы")
    if expected_node_ids is not None and (
        not isinstance(expected_node_ids, (list, tuple))
        or len(expected_node_ids) != 2
        or expected_node_ids[0] == expected_node_ids[1]
        or not all(
            isinstance(node_id, str) and bool(node_id)
            for node_id in expected_node_ids
        )
    ):
        raise ValueError("Некорректный состав серверов каскада")

    original = config_manager.load_xray_config()
    outbound_tag = f"zvertbot-cascade-{chain_id}"
    outbounds = original.get("outbounds", [])
    existing = (
        [
            item
            for item in outbounds
            if isinstance(item, dict) and item.get("tag") == outbound_tag
        ]
        if isinstance(outbounds, list)
        else []
    )
    if existing:
        if len(existing) != 1:
            raise ValueError("Найдено несколько выходных подключений этого каскада")
        candidate, outbound_tag = build_cascade_replacement_candidate(
            original, connection, chain_id
        )
    else:
        candidate, outbound_tag = build_cascade_candidate(
            original, connection, chain_id
        )
    for client_name in client_names:
        candidate, _, _ = build_client_route_candidate(
            candidate, chain_id, client_name, enabled=True
        )

    if not config_manager.validate_xray_config(candidate):
        raise ValueError("Итоговая конфигурация каскада не прошла проверку Xray")

    status_update = None
    if expected_node_ids is not None:

        def status_update():
            return update_chain_status(chain_id, list(expected_node_ids))
    backup = _apply_xray_and_credentials(
        candidate,
        original,
        chain_id,
        connection,
        status_update=status_update,
    )

    return {
        "outbound_tag": outbound_tag,
        "clients": list(client_names),
        "backup": str(backup),
        "message": "Каскад и маршруты выбранных клиентов применены.",
    }


@client_operation_lock
def apply_cascade_connection_update(chain_id: str, connection: dict) -> dict:
    """Replace a managed outbound and commit its credentials with Xray."""
    original = config_manager.load_xray_config()
    candidate, tag = build_cascade_replacement_candidate(
        original, connection, chain_id
    )
    if not config_manager.validate_xray_config(candidate):
        raise ValueError("Новое подключение не прошло проверку Xray")
    backup = _apply_xray_and_credentials(
        candidate, original, chain_id, connection
    )
    return {"outbound_tag": tag, "backup": backup, "message": "Подключение обновлено."}
