"""Transactional application of client-specific cascade routing."""

from pathlib import Path

from services.cascade.applier import _create_backup
from services.cascade.connection_status import get_connection_check
from services.cascade.routing import build_client_route_candidate
from services.xray import config_manager
from utils.atomic import atomic_write
from utils.client_operation_lock import client_operation_lock
from utils.service_control import get_service_state, restart_service


def _restore_backup(backup: Path, target: Path) -> None:
    content = backup.read_text(encoding="utf-8")
    atomic_write(target, content)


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

    path = Path(config_manager.XRAY_CONF)

    if not path.is_file():
        raise FileNotFoundError(f"Конфигурация Xray не найдена: {path}")

    state = get_service_state("xray")
    if state != "active":
        raise RuntimeError(
            f"Xray сейчас не активен (state={state}). Маршрут не изменён."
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

    if config_manager.load_xray_config() != original_config:
        raise RuntimeError(
            "Конфигурация Xray изменилась во время подготовки. Повторите операцию."
        )

    if not config_manager.validate_xray_config(candidate):
        raise ValueError("Новая конфигурация не прошла проверку Xray")

    backup = _create_backup(path)
    restart_attempted = False

    try:
        config_manager.save_xray_config(candidate)

        restart_attempted = True
        restart_service("xray")

        if get_service_state("xray") != "active":
            raise RuntimeError("Xray не активен после перезапуска")

    except Exception as original_error:
        rollback_errors = []

        try:
            _restore_backup(backup, path)
        except Exception as rollback_error:
            rollback_errors.append(f"восстановление файла: {rollback_error}")

        if restart_attempted:
            try:
                restart_service("xray")
                if get_service_state("xray") != "active":
                    raise RuntimeError("Xray не перешёл в active")
            except Exception as rollback_error:
                rollback_errors.append(f"возврат Xray: {rollback_error}")

        if rollback_errors:
            raise RuntimeError(
                f"Операция не выполнена: {original_error}. "
                f"ОШИБКИ ОТКАТА: {'; '.join(rollback_errors)}. "
                f"Резервная копия: {backup}"
            ) from original_error

        raise RuntimeError(
            f"Операция не выполнена, исходная конфигурация восстановлена: "
            f"{original_error}. Резервная копия: {backup}"
        ) from original_error

    return {
        "changed": True,
        "enabled": enabled,
        "client": client_name,
        "outbound_tag": outbound_tag,
        "backup": str(backup),
        "message": (
            "Маршрут клиента через каскад включён."
            if enabled
            else "Маршрут клиента через каскад отключён."
        ),
    }
