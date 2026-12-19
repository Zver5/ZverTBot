"""Atomic application of a complete VPN cascade wizard setup."""

from pathlib import Path

from services.cascade.applier import (
    _create_backup,
    build_cascade_candidate,
    build_cascade_replacement_candidate,
)
from services.cascade.routing import build_client_route_candidate
from services.xray import config_manager
from utils.atomic import atomic_write
from utils.client_operation_lock import client_operation_lock
from utils.service_control import get_service_state, restart_service


def _restore_backup(backup: Path, target: Path) -> None:
    atomic_write(target, backup.read_text(encoding="utf-8"))


@client_operation_lock
def apply_cascade_setup(
    chain_id: str, connection: dict, client_names: list[str]
) -> dict:
    """Add one managed outbound and route selected clients in one Xray transaction."""
    if not isinstance(client_names, list) or not client_names:
        raise ValueError("Выберите хотя бы одного VLESS-клиента")
    if any(not isinstance(name, str) or not name for name in client_names):
        raise ValueError("Некорректный список VLESS-клиентов")
    if len(set(client_names)) != len(client_names):
        raise ValueError("Список VLESS-клиентов содержит повторы")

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
            raise ValueError("Найдено несколько outbound этой цепочки")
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

    backup = _create_backup(path)
    restart_attempted = False
    try:
        config_manager.save_xray_config(candidate)
        restart_attempted = True
        restart_service("xray")
        if get_service_state("xray") != "active":
            raise RuntimeError("Xray не перешёл в active после применения каскада")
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
                    raise RuntimeError("Xray не перешёл в active после отката")
            except Exception as rollback_error:
                rollback_errors.append(f"возврат Xray: {rollback_error}")
        if rollback_errors:
            raise RuntimeError(
                f"Каскад не применён: {original_error}. ОШИБКИ ОТКАТА: "
                f"{' ; '.join(rollback_errors)}. Резервная копия: {backup}"
            ) from original_error
        raise RuntimeError(
            f"Каскад не применён, исходная конфигурация восстановлена: "
            f"{original_error}. Резервная копия: {backup}"
        ) from original_error

    return {
        "outbound_tag": outbound_tag,
        "clients": list(client_names),
        "backup": str(backup),
        "message": "Каскад и маршруты выбранных клиентов применены.",
    }
