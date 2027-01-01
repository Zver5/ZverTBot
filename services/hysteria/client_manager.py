"""Hysteria 2 user management with rollback on failed service restart."""

from __future__ import annotations

import secrets
import subprocess
from collections.abc import Callable
from copy import deepcopy

from services.hysteria.config_manager import (
    get_hysteria_users,
    load_hysteria_config,
    save_hysteria_config,
)
from services.hysteria_mutation_journal import (
    clear_pending_hysteria_mutation,
    prepare_hysteria_mutation,
    set_hysteria_mutation_phase,
)
from services.native_mutation import (
    NativeJournalPublicationError,
    NativeMutationData,
    NativeMutationResult,
    NativeMutationState,
    NativeRollbackError,
    native_not_committed,
)
from utils.client_operation_lock import client_operation_lock
from utils.validators import (
    is_username_unique_awg,
    is_username_unique_hysteria,
    is_username_unique_vless,
)

SERVICE_NAME = "hysteria-server.service"


def _service_is_active() -> bool:
    result = subprocess.run(
        ["systemctl", "is-active", "--quiet", SERVICE_NAME],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    if result.returncode == 0:
        return True
    if result.returncode in {3, 4}:
        return False
    raise RuntimeError(
        result.stderr.strip() or "Не удалось определить состояние Hysteria 2"
    )


def _start_service() -> None:
    result = subprocess.run(
        ["systemctl", "start", SERVICE_NAME],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if result.returncode:
        raise RuntimeError(
            result.stderr.strip()
            or result.stdout.strip()
            or "Не удалось запустить Hysteria 2"
        )


def _stop_service() -> None:
    result = subprocess.run(
        ["systemctl", "stop", SERVICE_NAME],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if result.returncode and _service_is_active():
        raise RuntimeError(
            result.stderr.strip()
            or result.stdout.strip()
            or "Не удалось остановить Hysteria 2 после отката"
        )
    if _service_is_active():
        raise RuntimeError("Hysteria 2 осталась активна после отката")


def _restart_service() -> None:
    result = subprocess.run(
        ["systemctl", "restart", SERVICE_NAME],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if result.returncode:
        raise RuntimeError(
            result.stderr.strip()
            or result.stdout.strip()
            or "Не удалось перезапустить Hysteria 2"
        )


def _apply(
    config: dict,
    previous: dict,
    *,
    on_commit: Callable[[], None] | None = None,
    before_apply: Callable[[bool], None] | None = None,
    start_if_inactive: bool = True,
) -> None:
    was_active = _service_is_active()
    if before_apply is not None:
        before_apply(was_active)
    try:
        save_hysteria_config(config)
        if was_active:
            _restart_service()
        elif start_if_inactive:
            _start_service()
        if (was_active or start_if_inactive) and not _service_is_active():
            raise RuntimeError("Hysteria 2 не активна после применения конфигурации")
        if on_commit is not None:
            on_commit()
    except Exception as original_error:
        rollback_errors = []
        try:
            save_hysteria_config(previous)
        except Exception as rollback_error:
            rollback_errors.append(f"config restore: {rollback_error}")
        try:
            if was_active:
                _restart_service()
                if not _service_is_active():
                    raise RuntimeError("Hysteria 2 не активна после отката")
            elif _service_is_active():
                _stop_service()
        except Exception as rollback_error:
            rollback_errors.append(f"service restore: {rollback_error}")
        if rollback_errors:
            raise NativeRollbackError(
                f"Изменение не применено; ошибки отката: {'; '.join(rollback_errors)}",
                rollback_errors,
            ) from original_error
        raise


def _apply_journaled_credentials(
    config: dict,
    previous: dict,
    *,
    operation: str,
    username: str,
    start_if_inactive: bool = True,
) -> None:
    record = None

    def prepare(was_active: bool) -> None:
        nonlocal record
        record = prepare_hysteria_mutation(
            operation,
            username,
            previous,
            service_was_active=was_active,
        )

    try:
        _apply(
            config,
            previous,
            before_apply=prepare,
            start_if_inactive=start_if_inactive,
        )
    except NativeRollbackError as exc:
        # Keep the prepared journal. Startup recovery will restore and verify
        # the previous config and service state before allowing more mutations.
        if record is not None and exc.operation_id is None:
            raise NativeRollbackError(
                str(exc),
                exc.rollback_errors,
                operation_id=record["operation_id"],
            ) from exc
        raise
    except Exception as original_error:
        if record is not None:
            try:
                set_hysteria_mutation_phase(record["operation_id"], "rolled_back")
                try:
                    clear_pending_hysteria_mutation(record["operation_id"])
                except Exception:
                    # The terminal phase is durable; cleanup can be retried.
                    pass
            except Exception as journal_error:
                raise NativeRollbackError(
                    "Hysteria mutation rolled back but its journal could not be "
                    f"closed: {journal_error}",
                    (str(journal_error),),
                    operation_id=record["operation_id"],
                ) from original_error
        raise

    if record is not None:
        try:
            set_hysteria_mutation_phase(record["operation_id"], "committed")
        except Exception as journal_error:
            raise NativeRollbackError(
                "Hysteria config was applied but durable commit could not be "
                f"recorded: {journal_error}",
                (str(journal_error),),
                operation_id=record["operation_id"],
            ) from journal_error
        # A committed journal is safe to leave for startup/next-operation
        # cleanup if unlinking the snapshot or journal is temporarily blocked.
        try:
            clear_pending_hysteria_mutation(record["operation_id"])
        except Exception:
            # The durable committed phase is authoritative; cleanup can be retried.
            pass


def restore_hysteria_service_state(was_active: bool) -> None:
    """Restore the pre-rename systemd active/inactive state."""
    if type(was_active) is not bool:
        raise ValueError("Invalid Hysteria service state snapshot")
    active = _service_is_active()
    if was_active and not active:
        _start_service()
    elif not was_active and active:
        _stop_service()
    if _service_is_active() is not was_active:
        raise RuntimeError("Не удалось восстановить состояние службы Hysteria 2")


def _valid_username(username: str) -> bool:
    return bool(username) and all(
        ch.isascii() and (ch.isalnum() or ch in "_-") for ch in username
    )


@client_operation_lock
def hysteria_add_user(username: str) -> NativeMutationResult:
    if not _valid_username(username):
        return native_not_committed("Имя клиента: только латиница, цифры, _ и -")
    try:
        if not is_username_unique_vless(username):
            return native_not_committed(
                f"Имя {username} уже занято в VLESS (без учёта регистра)"
            )
        if not is_username_unique_awg(username):
            return native_not_committed(
                f"Имя {username} уже занято в AWG (без учёта регистра)"
            )
        if not is_username_unique_hysteria(username):
            return native_not_committed(
                f"Имя {username} уже занято в Hysteria 2 (без учёта регистра)"
            )
        config = load_hysteria_config()
        previous = deepcopy(config)
        users = get_hysteria_users(config)
        if any(name.casefold() == username.casefold() for name in users):
            return native_not_committed(f"Клиент {username} уже существует")
        password = secrets.token_urlsafe(24)
        config["auth"]["userpass"][username] = password
        _apply_journaled_credentials(
            config,
            previous,
            operation="create",
            username=username,
        )
        return NativeMutationResult(
            True,
            "Hysteria client created",
            NativeMutationState.COMMITTED,
            data=NativeMutationData(credential=password),
        )
    except NativeJournalPublicationError as exc:
        return NativeMutationResult(
            False,
            str(exc),
            NativeMutationState.UNCERTAIN,
            exc.operation_id,
        )
    except NativeJournalPublicationError as exc:
        return NativeMutationResult(
            False,
            str(exc),
            NativeMutationState.UNCERTAIN,
            exc.operation_id,
        )
    except NativeRollbackError as exc:
        return NativeMutationResult(
            False,
            str(exc),
            NativeMutationState.UNCERTAIN,
            exc.operation_id,
        )
    except Exception as exc:
        return native_not_committed(str(exc))


@client_operation_lock
def hysteria_rotate_credentials(username: str) -> NativeMutationResult:
    """Rotate only the selected user's password, preserving shared settings."""
    try:
        config = load_hysteria_config()
        previous = deepcopy(config)
        users = get_hysteria_users(config)
        actual = next(
            (name for name in users if name.casefold() == username.casefold()),
            None,
        )
        if actual is None:
            return native_not_committed(f"Клиент {username} не найден")

        auth = config.get("auth")
        userpass = auth.get("userpass") if isinstance(auth, dict) else None
        if not isinstance(userpass, dict):
            return native_not_committed(
                "Некорректная конфигурация авторизации Hysteria"
            )

        password = secrets.token_urlsafe(32)
        userpass[actual] = password
        _apply_journaled_credentials(
            config,
            previous,
            operation="rotate",
            username=actual,
            # Rotation must not start a service that was intentionally stopped.
            start_if_inactive=False,
        )
        return NativeMutationResult(
            True,
            "Hysteria credentials rotated",
            NativeMutationState.COMMITTED,
            data=NativeMutationData(credential=password),
        )
    except NativeRollbackError as exc:
        return NativeMutationResult(
            False,
            str(exc),
            NativeMutationState.UNCERTAIN,
            exc.operation_id,
        )
    except Exception as exc:
        return native_not_committed(str(exc))


@client_operation_lock
def hysteria_delete_user(
    username: str,
    *,
    on_commit=None,
    operation_id: str | None = None,
) -> NativeMutationResult:
    try:
        config = load_hysteria_config()
        previous = deepcopy(config)
        users = get_hysteria_users(config)
        matches = [
            name for name in users if name.casefold() == username.casefold()
        ]
        if len(matches) > 1:
            return native_not_committed(
                f"Несколько клиентов Hysteria 2 соответствуют имени {username}"
            )
        if not matches:
            return native_not_committed(f"Клиент {username} не найден")
        actual = matches[0]
        del config["auth"]["userpass"][actual]
        _apply(
            config,
            previous,
            on_commit=on_commit,
            start_if_inactive=False,
        )
        return NativeMutationResult(
            True,
            "Клиент удалён",
            NativeMutationState.COMMITTED,
        )
    except NativeRollbackError as exc:
        return NativeMutationResult(
            False,
            str(exc),
            NativeMutationState.UNCERTAIN,
            operation_id,
        )
    except Exception as exc:
        return native_not_committed(str(exc))


@client_operation_lock
def restore_hysteria_user_name(
    current_name: str,
    original_name: str,
    *,
    service_was_active: bool,
) -> bool:
    """Restore a journaled username and reapply config even if already renamed back."""
    if not _valid_username(current_name) or not _valid_username(original_name):
        raise ValueError("Некорректное имя клиента для восстановления")
    config = load_hysteria_config()
    previous = deepcopy(config)
    users = get_hysteria_users(config)

    if current_name.casefold() == original_name.casefold():
        if current_name in users and original_name not in users:
            actual = current_name
        elif original_name in users and current_name not in users:
            actual = None
        else:
            raise RuntimeError("Неоднозначное состояние пользователя Hysteria 2")
    else:
        current_matches = [
            name for name in users if name.casefold() == current_name.casefold()
        ]
        original_matches = [
            name for name in users if name.casefold() == original_name.casefold()
        ]
        if current_matches == [current_name] and not original_matches:
            actual = current_name
        elif original_matches == [original_name] and not current_matches:
            actual = None
        else:
            raise RuntimeError("Неоднозначное состояние пользователя Hysteria 2")

    if actual is not None:
        password = config["auth"]["userpass"].pop(actual)
        config["auth"]["userpass"][original_name] = password

    _apply(config, previous, start_if_inactive=service_was_active)
    return True


@client_operation_lock
def hysteria_rename_user(
    old_name: str,
    new_name: str,
    *,
    operation_id: str,
) -> NativeMutationResult:
    if not _valid_username(old_name) or not _valid_username(new_name):
        return native_not_committed(
            "Имя клиента: только латиница, цифры, _ и -"
        )
    if not isinstance(operation_id, str) or not operation_id:
        raise ValueError("Hysteria rename requires a durable operation ID")
    try:
        config = load_hysteria_config()
        previous = deepcopy(config)
        users = get_hysteria_users(config)
        actual = next(
            (name for name in users if name.casefold() == old_name.casefold()),
            None,
        )
        if actual is None:
            return native_not_committed(f"Клиент {old_name} не найден")
        if any(
            name.casefold() == new_name.casefold()
            for name in users
            if name != actual
        ):
            return native_not_committed(f"Клиент {new_name} уже существует")
        if actual == new_name:
            return NativeMutationResult(
                True,
                "Имя клиента не изменилось",
                NativeMutationState.COMMITTED,
            )
        password = config["auth"]["userpass"].pop(actual)
        config["auth"]["userpass"][new_name] = password
        _apply(config, previous, start_if_inactive=False)
        return NativeMutationResult(
            True,
            "Клиент переименован",
            NativeMutationState.COMMITTED,
        )
    except NativeRollbackError as exc:
        return NativeMutationResult(
            False,
            str(exc),
            NativeMutationState.UNCERTAIN,
            operation_id,
        )
    except Exception as exc:
        return native_not_committed(str(exc))
