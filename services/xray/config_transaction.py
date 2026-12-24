"""Single transaction boundary for applying Xray configuration changes."""

from collections.abc import Callable
from pathlib import Path

from services.xray import config_manager
from services.xray.config_backup import create_config_backup
from utils.atomic import atomic_write
from utils.client_operation_lock import client_operation_lock
from utils.service_control import get_service_state, restart_service, run_systemctl


@client_operation_lock
def apply_xray_config(
    candidate: dict,
    *,
    expected_config: dict | None = None,
    require_active: bool = False,
    after_restart: Callable[[], None] | None = None,
) -> dict:
    """Validate, persist, restart and verify Xray config with rollback.

    Callers prepare the candidate without side effects. The shared operation
    lock then covers the stale-config check, backup, write, restart and rollback.
    """
    path = Path(config_manager.XRAY_CONF)
    if not path.is_file() or path.is_symlink():
        raise FileNotFoundError(f"Рабочая конфигурация Xray не найдена: {path}")

    current = config_manager.load_xray_config()
    if expected_config is not None and current != expected_config:
        raise RuntimeError(
            "Конфигурация Xray изменилась после подготовки. Повторите операцию."
        )
    old_state = get_service_state("xray")
    if require_active and old_state != "active":
        raise RuntimeError(
            f"Xray сейчас не активен (state={old_state}). Изменения не применены."
        )

    if candidate == current:
        return {"changed": False, "backup": None}

    backup = create_config_backup(path)
    write_attempted = False
    restart_attempted = False

    try:
        write_attempted = True
        config_manager.save_xray_config(candidate)

        restart_attempted = True
        restart_service("xray")
        new_state = get_service_state("xray")
        if new_state != "active":
            raise RuntimeError(
                f"Xray не перешёл в active после применения (state={new_state})"
            )
        if after_restart is not None:
            after_restart()

    except Exception as original_error:
        rollback_errors = []
        config_restored = not write_attempted
        if write_attempted:
            try:
                atomic_write(path, backup.read_text(encoding="utf-8"))
                config_restored = True
            except Exception as rollback_error:
                rollback_errors.append(f"восстановление config.json: {rollback_error}")

        if restart_attempted and config_restored:
            try:
                if old_state == "active":
                    restart_service("xray")
                    if get_service_state("xray") != "active":
                        raise RuntimeError("Xray не восстановился после отката")
                elif old_state in {"inactive", "failed", "dead"}:
                    if get_service_state("xray") == "active":
                        run_systemctl("stop", "xray", timeout=15, check=True)
                        if get_service_state("xray") == "active":
                            raise RuntimeError("Xray остался активен после отката")
                elif get_service_state("xray") == "active":
                    # If the previous state is unknown, keep the service up
                    # and restart it against the restored configuration.
                    restart_service("xray")
                    if get_service_state("xray") != "active":
                        raise RuntimeError("Xray не восстановился после отката")
            except Exception as rollback_error:
                rollback_errors.append(
                    f"восстановление состояния Xray: {rollback_error}"
                )

        if rollback_errors:
            raise RuntimeError(
                f"Применение Xray config не выполнено: {original_error}. "
                f"ОШИБКИ ОТКАТА: {'; '.join(rollback_errors)}. "
                f"Резервная копия: {backup}"
            ) from original_error

        raise RuntimeError(
            "Применение Xray config не выполнено, исходная конфигурация "
            f"восстановлена: {original_error}. Резервная копия: {backup}"
        ) from original_error

    return {"changed": True, "backup": str(backup)}
