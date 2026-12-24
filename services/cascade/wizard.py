"""Atomic application of a complete VPN cascade wizard setup."""

from pathlib import Path

from services.cascade.applier import (
    _create_backup,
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
from services.xray import config_manager
from utils.atomic import atomic_write
from utils.client_operation_lock import client_operation_lock
from utils.service_control import get_service_state, restart_service


def _restore_backup(backup: Path, target: Path) -> None:
    atomic_write(target, backup.read_text(encoding="utf-8"))


def _apply_xray_and_credentials(
    candidate, chain_id, connection, path, status_update=None
):
    previous = get_cascade_credentials(chain_id)
    delete_connection_check(chain_id)
    backup = _create_backup(path)
    wrote_config = wrote_credentials = restarted = False
    try:
        wrote_config = True
        config_manager.save_xray_config(candidate)
        restarted = True
        restart_service("xray")
        if get_service_state("xray") != "active":
            raise RuntimeError("Xray не активен после применения каскада")
        wrote_credentials = True
        save_cascade_credentials(chain_id, connection)
        if status_update is not None:
            status_update()
    except Exception as error:
        rollback = []
        if wrote_config:
            try:
                _restore_backup(backup, path)
            except Exception as exc:
                rollback.append(f"восстановление Xray config: {exc}")
        if restarted:
            try:
                restart_service("xray")
                if get_service_state("xray") != "active":
                    raise RuntimeError("Xray не активен после отката")
            except Exception as exc:
                rollback.append(f"возврат Xray: {exc}")
        if wrote_credentials:
            try:
                if previous is None:
                    delete_cascade_credentials(chain_id)
                else:
                    save_cascade_credentials(chain_id, previous)
            except Exception as exc:
                rollback.append(f"восстановление credentials: {exc}")
        if rollback:
            raise RuntimeError(
                f"Каскад не применён: {error}. ОШИБКИ ОТКАТА: "
                f"{'; '.join(rollback)}. Backup: {backup}"
            ) from error
        raise RuntimeError(
            "Каскад не применён, исходная конфигурация восстановлена: "
            f"{error}. Backup: {backup}"
        ) from error
    return str(backup)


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

    path = Path(config_manager.XRAY_CONF)
    if not path.is_file():
        raise FileNotFoundError(f"Конфигурация Xray не найдена: {path}")

    state = get_service_state("xray")
    if state != "active":
        raise RuntimeError(
            f"Xray сейчас не активен (state={state}). Каскад не применён."
        )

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

    if config_manager.load_xray_config() != original:
        raise RuntimeError(
            "Конфигурация Xray изменилась во время подготовки. Повторите настройку."
        )
    if not config_manager.validate_xray_config(candidate):
        raise ValueError("Итоговая конфигурация каскада не прошла проверку Xray")

    status_update = None
    if expected_node_ids is not None:

        def status_update():
            return update_chain_status(chain_id, list(expected_node_ids))
    backup = _apply_xray_and_credentials(
        candidate, chain_id, connection, path, status_update=status_update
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
    path = Path(config_manager.XRAY_CONF)
    if not path.is_file():
        raise FileNotFoundError(f"Конфигурация Xray не найдена: {path}")
    if get_service_state("xray") != "active":
        raise RuntimeError("Xray не активен. Подключение не изменено.")
    original = config_manager.load_xray_config()
    candidate, tag = build_cascade_replacement_candidate(
        original, connection, chain_id
    )
    if config_manager.load_xray_config() != original:
        raise RuntimeError("Конфигурация Xray изменилась. Повторите операцию.")
    if not config_manager.validate_xray_config(candidate):
        raise ValueError("Новое подключение не прошло проверку Xray")
    backup = _apply_xray_and_credentials(candidate, chain_id, connection, path)
    return {"outbound_tag": tag, "backup": backup, "message": "Подключение обновлено."}
