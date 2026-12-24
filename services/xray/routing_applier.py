"""Transactional application of server-wide Xray routing policy."""

from pathlib import Path

from services.xray import config_manager
from services.xray.config_backup import create_config_backup
from services.xray.routing_manager import (
    build_routing_policy_candidate,
    load_routing_policy,
    mark_policy_applied,
)
from utils.atomic import atomic_write
from utils.client_operation_lock import client_operation_lock
from utils.service_control import get_service_state, restart_service


def _restore_backup(backup, target):
    atomic_write(target, backup.read_text(encoding="utf-8"))


@client_operation_lock
def apply_routing_policy():
    """Apply desired global rules and persist applied state only after success."""
    path = Path(config_manager.XRAY_CONF)
    if not path.is_file():
        raise FileNotFoundError(f"Конфигурация Xray не найдена: {path}")

    state = get_service_state("xray")
    if state != "active":
        raise RuntimeError(
            f"Xray сейчас не активен (state={state}). Политика не применена."
        )

    policy = load_routing_policy()
    desired = dict(policy["desired"])
    original = config_manager.load_xray_config()
    candidate = build_routing_policy_candidate(original, desired)

    if candidate == original:
        mark_policy_applied(desired)
        return {
            "changed": False,
            "backup": None,
            "message": "Политика уже применена.",
        }

    if config_manager.load_xray_config() != original:
        raise RuntimeError(
            "Конфигурация Xray изменилась во время подготовки. Повторите операцию."
        )

    if not config_manager.validate_xray_config(candidate):
        raise ValueError(
            "Новая политика не прошла проверку Xray. Конфигурация не изменена."
        )

    backup = create_config_backup(path)
    restart_attempted = False

    try:
        config_manager.save_xray_config(candidate)
        restart_attempted = True
        restart_service("xray")
        if get_service_state("xray") != "active":
            raise RuntimeError("Xray не активен после перезапуска")

        mark_policy_applied(desired)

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
                f"Применение политики не выполнено: {original_error}. "
                f"ОШИБКИ ОТКАТА: {'; '.join(rollback_errors)}. "
                f"Резервная копия: {backup}"
            ) from original_error

        raise RuntimeError(
            "Политика не применена, исходная конфигурация восстановлена: "
            f"{original_error}. Резервная копия: {backup}"
        ) from original_error

    return {
        "changed": True,
        "backup": str(backup),
        "message": "Политика маршрутизации применена. Xray перезапущен.",
    }
