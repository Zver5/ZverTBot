"""Atomic application of a complete VPN cascade wizard setup."""

from services.cascade.applier import (
    build_cascade_candidate,
    build_cascade_replacement_candidate,
)
from services.cascade.connection_status import (
    delete_connection_check,
    get_connection_check,
    save_connection_check,
)
from services.cascade.credentials import (
    delete_cascade_credentials,
    get_cascade_credentials,
    save_cascade_credentials,
)
from services.cascade.repository import load_registry, save_chain, update_chain_status
from services.cascade.routing import build_client_route_candidate
from services.xray import config_manager, config_transaction
from utils.client_operation_lock import client_operation_lock


def _apply_xray_and_credentials(
    candidate,
    expected_config,
    chain_id,
    connection,
    status_update=None,
    recovery_operation_id=None,
):
    """Apply Xray and commit cascade metadata with compensating rollback."""
    previous = get_cascade_credentials(chain_id)
    previous_check = get_connection_check(chain_id)
    previous_chain = (
        load_registry()["chains"].get(chain_id) if status_update is not None else None
    )
    credentials_write_attempted = False
    check_delete_attempted = False
    status_update_attempted = False

    def commit_metadata():
        nonlocal credentials_write_attempted
        nonlocal check_delete_attempted
        nonlocal status_update_attempted
        credentials_write_attempted = True
        save_cascade_credentials(chain_id, connection)
        check_delete_attempted = True
        delete_connection_check(chain_id)
        if status_update is not None:
            status_update_attempted = True
            status_update()

    try:
        result = config_transaction.apply_xray_config(
            candidate,
            expected_config=expected_config,
            require_active=True,
            after_restart=commit_metadata,
            **(
                {"cascade_operation_id": recovery_operation_id}
                if recovery_operation_id is not None
                else {}
            ),
        )
        # An identical Xray candidate skips the restart callback, but metadata
        # still needs to be reconciled with the selected connection.
        if not result["changed"]:
            commit_metadata()
    except Exception as original_error:
        rollback_errors = []
        if status_update_attempted and previous_chain is not None:
            try:
                save_chain(previous_chain)
            except Exception as rollback_error:
                rollback_errors.append(
                    "реестр каскадов: "
                    f"{type(rollback_error).__name__}: {rollback_error}"
                )
        if check_delete_attempted:
            try:
                if previous_check is not None:
                    save_connection_check(chain_id, previous_check)
            except Exception as rollback_error:
                rollback_errors.append(
                    "результат проверки: "
                    f"{type(rollback_error).__name__}: {rollback_error}"
                )
        if credentials_write_attempted:
            try:
                if previous is None:
                    delete_cascade_credentials(chain_id)
                else:
                    save_cascade_credentials(chain_id, previous)
            except Exception as rollback_error:
                rollback_errors.append(
                    f"credentials: {type(rollback_error).__name__}: {rollback_error}"
                )
        if rollback_errors:
            raise RuntimeError(
                f"Каскад не применён: {original_error}. "
                f"ОШИБКИ ВОССТАНОВЛЕНИЯ: {'; '.join(rollback_errors)}"
            ) from original_error
        raise

    return result["backup"]


@client_operation_lock
def apply_cascade_setup(
    chain_id: str,
    connection: dict,
    client_names: list[str],
    expected_node_ids: list[str] | None = None,
    recovery_operation_id: str | None = None,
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
        recovery_operation_id=recovery_operation_id,
    )

    return {
        "outbound_tag": outbound_tag,
        "clients": list(client_names),
        "backup": backup,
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
