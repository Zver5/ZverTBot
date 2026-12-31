"""Single transaction boundary for applying Xray configuration changes."""

from collections.abc import Callable, Iterable
from pathlib import Path

from services.cascade.recovery_journal import load_pending_cascade_recovery
from services.native_mutation import NativeRollbackError
from services.xray import config_manager
from services.xray.config_backup import create_config_backup
from utils.atomic import atomic_write
from utils.client_operation_lock import client_operation_lock
from utils.service_control import get_service_state, restart_service, run_systemctl

_INACTIVE_STATES = {"inactive", "failed", "dead"}


def _verify_listeners(
    ports: Iterable[int],
    listener_check: Callable[[int], bool] | None,
) -> None:
    ports = tuple(ports)
    if not ports:
        return
    if listener_check is None:
        raise ValueError("Для проверки Xray listeners не задан listener_check")
    missing = [port for port in ports if not listener_check(port)]
    if not missing:
        return
    if len(missing) == 1:
        raise RuntimeError(
            f"Xray не открыл TCP/{missing[0]} после применения конфигурации"
        )
    ports_text = ", ".join(str(port) for port in missing)
    raise RuntimeError(
        f"Xray не открыл TCP-порты после применения конфигурации: {ports_text}"
    )


@client_operation_lock
def apply_xray_config(
    candidate: dict,
    *,
    expected_config: dict | None = None,
    require_active: bool = False,
    after_restart: Callable[[], None] | None = None,
    allow_create: bool = False,
    expect_missing: bool = False,
    service_policy: str = "restart",
    verify_ports: Iterable[int] = (),
    listener_check: Callable[[int], bool] | None = None,
    on_commit: Callable[[], None] | None = None,
    before_apply: Callable[[dict | None, str], None] | None = None,
    cascade_operation_id: str | None = None,
    force_apply: bool = False,
) -> dict:
    """Apply Xray config with stale checks, backup, service verification and rollback.

    service_policy:
    - restart: restart Xray regardless of its previous state;
    - start-if-inactive: start Xray if it was not active;
    - preserve: leave an inactive service stopped.

    The operation lock covers stale-config detection, backup, write, service
    transition, listener checks, commit callback and rollback.
    """
    if service_policy not in {"restart", "start-if-inactive", "preserve"}:
        raise ValueError(f"Unknown Xray service policy: {service_policy}")

    try:
        recovery = load_pending_cascade_recovery()
    except Exception as error:
        raise RuntimeError(
            "Изменения конфигурации Xray заблокированы: "
            "не удалось проверить журнал восстановления VPN-каскада."
        ) from error
    if recovery is not None:
        owns_in_progress_operation = (
            recovery.get("status") == "in_progress"
            and cascade_operation_id == recovery["operation_id"]
        )
        if not owns_in_progress_operation:
            status = recovery.get("status", "recovery_required")
            failure = recovery.get("failure_type") or status
            raise RuntimeError(
                "Изменения конфигурации Xray заблокированы до ручной проверки "
                f"каскада {recovery['chain_id']} (состояние: {failure}). "
                "После проверки выполните "
                "python scripts/resolve_cascade_recovery.py."
            )

    path = Path(config_manager.XRAY_CONF)
    if path.is_symlink():
        raise ValueError(f"Символьная ссылка на конфигурацию Xray запрещена: {path}")

    exists = path.is_file()
    if not exists and not allow_create:
        raise FileNotFoundError(f"Рабочая конфигурация Xray не найдена: {path}")
    if expect_missing and exists:
        raise RuntimeError(
            "Конфигурация Xray появилась после подготовки. Повторите операцию."
        )

    current = config_manager.load_xray_config() if exists else None
    if expected_config is not None and current != expected_config:
        raise RuntimeError(
            "Конфигурация Xray изменилась после подготовки. Повторите операцию."
        )
    if expected_config is not None and not exists:
        raise RuntimeError(
            "Конфигурация Xray исчезла после подготовки. Повторите операцию."
        )

    old_state = get_service_state("xray")
    if (
        service_policy == "preserve"
        and old_state != "active"
        and old_state not in _INACTIVE_STATES
    ):
        raise RuntimeError(
            "Не удалось достоверно определить состояние Xray "
            f"(state={old_state}); конфигурация не изменялась"
        )
    if require_active and old_state != "active":
        raise RuntimeError(
            f"Xray сейчас не активен (state={old_state}). Изменения не применены."
        )

    if current is not None and candidate == current and not force_apply:
        return {"changed": False, "backup": None}

    if before_apply is not None:
        before_apply(current, old_state)

    backup = None
    write_attempted = False
    service_action = None

    try:
        if exists:
            backup = create_config_backup(path)

        if old_state == "active" or service_policy == "restart":
            service_action = "restart"
        elif service_policy == "start-if-inactive":
            service_action = "start"

        write_attempted = True
        config_manager.save_xray_config(candidate)

        if service_action == "restart":
            restart_service("xray")
        elif service_action == "start":
            run_systemctl("start", "xray", timeout=15, check=True)

        if service_action:
            new_state = get_service_state("xray")
            if new_state != "active":
                raise RuntimeError(
                    f"Xray не перешёл в active после применения (state={new_state})"
                )
            _verify_listeners(verify_ports, listener_check)
            if after_restart is not None:
                after_restart()

        if on_commit is not None:
            on_commit()

    except Exception as original_error:
        rollback_errors = []
        config_restored = not write_attempted

        if write_attempted:
            try:
                if backup is not None:
                    atomic_write(path, backup.read_text(encoding="utf-8"))
                else:
                    path.unlink(missing_ok=True)
                config_restored = True
            except Exception as rollback_error:
                rollback_errors.append(f"восстановление config.json: {rollback_error}")

        if service_action and config_restored:
            try:
                current_state = get_service_state("xray")
                if old_state == "active":
                    restart_service("xray")
                    if get_service_state("xray") != "active":
                        raise RuntimeError("Xray не восстановился после отката")
                elif old_state in _INACTIVE_STATES:
                    if current_state == "active":
                        run_systemctl("stop", "xray", timeout=15, check=True)
                        if get_service_state("xray") == "active":
                            raise RuntimeError("Xray остался активен после отката")
                elif current_state == "active":
                    if backup is not None:
                        restart_service("xray")
                        if get_service_state("xray") != "active":
                            raise RuntimeError("Xray не восстановился после отката")
                    else:
                        run_systemctl("stop", "xray", timeout=15, check=True)
                        if get_service_state("xray") == "active":
                            raise RuntimeError("Xray остался активен после отката")
            except Exception as rollback_error:
                rollback_errors.append(
                    f"восстановление состояния Xray: {rollback_error}"
                )

        if rollback_errors:
            backup_text = f" Резервная копия: {backup}" if backup else ""
            raise NativeRollbackError(
                (
                    f"Применение Xray config не выполнено: {original_error}. "
                    f"ОШИБКИ ОТКАТА: {'; '.join(rollback_errors)}.{backup_text}"
                ),
                rollback_errors,
            ) from original_error

        backup_text = f" Резервная копия: {backup}" if backup else ""
        if not write_attempted:
            restored_text = "конфигурация не изменялась"
        elif backup is not None:
            restored_text = "исходная конфигурация восстановлена"
        else:
            restored_text = "новая конфигурация удалена"
        raise RuntimeError(
            "Применение Xray config не выполнено, "
            f"{restored_text}: {original_error}.{backup_text}"
        ) from original_error

    return {
        "changed": True,
        "backup": str(backup) if backup else None,
    }
