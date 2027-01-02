"""NaiveProxy account management with config and service rollback."""

from __future__ import annotations

import re
import secrets
import subprocess
from copy import deepcopy
from pathlib import Path

from services.naiveproxy.config_manager import (
    build_caddyfile,
    load_naive_config,
    save_naive_config,
)
from services.naiveproxy.runtime import BINARY
from services.naiveproxy_mutation_journal import (
    clear_pending_naiveproxy_mutation,
    prepare_naiveproxy_mutation,
    set_naiveproxy_mutation_phase,
)
from services.native_mutation import (
    NativeJournalPublicationError,
    NativeMutationData,
    NativeMutationResult,
    NativeMutationState,
    NativeRollbackError,
    native_not_committed,
)
from utils.atomic import atomic_write
from utils.client_operation_lock import client_operation_lock
from utils.validators import (
    is_username_unique_awg,
    is_username_unique_hysteria,
    is_username_unique_vless,
)

CADDYFILE = Path("/etc/naiveproxy/Caddyfile")
SERVICE_NAME = "naiveproxy.service"


def _service_is_active() -> bool:
    result = subprocess.run(
        ["systemctl", "is-active", SERVICE_NAME],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    if result.returncode == 0 and result.stdout.strip() == "active":
        return True
    if result.returncode in {3, 4}:
        return False
    raise RuntimeError(
        result.stderr.strip() or "Не удалось определить состояние NaiveProxy"
    )


def _reload_service() -> None:
    """Apply a new Caddyfile through Caddy's loopback admin API."""
    result = subprocess.run(
        [
            BINARY,
            "reload",
            "--config",
            str(CADDYFILE),
            "--adapter",
            "caddyfile",
            "--address",
            "127.0.0.1:2019",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    if result.returncode:
        raise RuntimeError(
            result.stderr.strip()
            or result.stdout.strip()
            or "Не удалось применить конфигурацию NaiveProxy через Caddy reload"
        )


def _restart_service() -> None:
    """Restart once when migrating a legacy Caddyfile with admin API disabled."""
    result = subprocess.run(
        ["systemctl", "restart", SERVICE_NAME],
        capture_output=True,
        text=True,
        check=False,
        timeout=150,
    )
    if result.returncode:
        raise RuntimeError(
            result.stderr.strip()
            or result.stdout.strip()
            or "Не удалось перезапустить NaiveProxy для включения Caddy Admin API"
        )


def _admin_api_disabled(caddyfile: str) -> bool:
    """Detect the legacy global admin-off setting."""
    return bool(re.search(r"(?m)^\s*admin\s+off\s*(?:#.*)?$", caddyfile))


def _stop_service() -> None:
    result = subprocess.run(
        ["systemctl", "stop", SERVICE_NAME],
        capture_output=True,
        text=True,
        check=False,
        timeout=45,
    )
    if result.returncode and _service_is_active():
        raise RuntimeError(
            result.stderr.strip()
            or result.stdout.strip()
            or "Не удалось остановить NaiveProxy после отката"
        )
    if _service_is_active():
        raise RuntimeError("NaiveProxy остался активен после отката")


def _start_service() -> None:
    result = subprocess.run(
        ["systemctl", "start", SERVICE_NAME],
        capture_output=True,
        text=True,
        check=False,
        timeout=45,
    )
    if result.returncode:
        raise RuntimeError(
            result.stderr.strip()
            or result.stdout.strip()
            or "Не удалось запустить NaiveProxy"
        )


def _apply(
    config: dict,
    previous: dict,
    *,
    on_commit=None,
    before_apply=None,
    start_if_inactive: bool = True,
) -> None:
    previous_caddyfile = CADDYFILE.read_text(encoding="utf-8")
    was_active = _service_is_active()
    # Caddy cannot enable its Admin API through that same API. Existing
    # installations created with admin-off need one controlled restart;
    # subsequent account changes can use the normal graceful reload path.
    needs_admin_api_migration = was_active and _admin_api_disabled(
        previous_caddyfile
    )
    migration_restart_succeeded = False
    if before_apply is not None:
        before_apply(previous_caddyfile, was_active)
    try:
        save_naive_config(config)
        atomic_write(CADDYFILE, build_caddyfile(config))
        if needs_admin_api_migration:
            _restart_service()
            migration_restart_succeeded = True
        elif was_active:
            _reload_service()
        elif start_if_inactive:
            _start_service()
        if (was_active or start_if_inactive) and not _service_is_active():
            raise RuntimeError("NaiveProxy не активен после применения конфигурации")
        if on_commit is not None:
            on_commit()
    except Exception as original_error:
        rollback_errors = []
        try:
            save_naive_config(previous)
            atomic_write(CADDYFILE, previous_caddyfile)
        except Exception as exc:
            rollback_errors.append(f"config restore: {exc}")

        # A failed migration restart may leave systemd/Caddy in an uncertain
        # transition. Do not issue a second restart or reload against an Admin
        # API that was disabled in the original process.
        if was_active and needs_admin_api_migration:
            if migration_restart_succeeded:
                try:
                    _restart_service()
                    if not _service_is_active():
                        raise RuntimeError("NaiveProxy не активен после отката")
                except Exception as exc:
                    rollback_errors.append(
                        f"service config restore after Admin API migration: {exc}"
                    )
            else:
                rollback_errors.append(
                    "service state requires inspection after "
                    "Admin API migration restart"
                )
        elif was_active:
            try:
                _reload_service()
                if not _service_is_active():
                    raise RuntimeError("NaiveProxy не активен после отката")
            except Exception as exc:
                rollback_errors.append(f"service config restore: {exc}")
        else:
            try:
                if _service_is_active():
                    _stop_service()
            except Exception as exc:
                rollback_errors.append(f"service state restore: {exc}")
            if isinstance(original_error, subprocess.TimeoutExpired):
                rollback_errors.append(
                    "service start timed out; service state requires inspection"
                )

        if rollback_errors:
            raise NativeRollbackError(
                f"{original_error}; ошибки отката: {'; '.join(rollback_errors)}",
                rollback_errors,
            ) from original_error
        raise



def _apply_journaled_create(config: dict, previous: dict, username: str) -> None:
    record = None

    def prepare(previous_caddyfile: str, was_active: bool) -> None:
        nonlocal record
        record = prepare_naiveproxy_mutation(
            username,
            previous,
            previous_caddyfile,
            service_was_active=was_active,
        )

    try:
        _apply(config, previous, before_apply=prepare)
    except NativeRollbackError as exc:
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
                set_naiveproxy_mutation_phase(record["operation_id"], "rolled_back")
                try:
                    clear_pending_naiveproxy_mutation(record["operation_id"])
                except Exception:
                    # The terminal phase is durable; cleanup can be retried.
                    pass
            except Exception as journal_error:
                raise NativeRollbackError(
                    "NaiveProxy mutation rolled back but its journal could not be "
                    f"closed: {journal_error}",
                    (str(journal_error),),
                    operation_id=record["operation_id"],
                ) from original_error
        raise

    if record is not None:
        try:
            set_naiveproxy_mutation_phase(record["operation_id"], "committed")
        except Exception as journal_error:
            raise NativeRollbackError(
                "NaiveProxy config was applied but durable commit could not be "
                f"recorded: {journal_error}",
                (str(journal_error),),
                operation_id=record["operation_id"],
            ) from journal_error
        try:
            clear_pending_naiveproxy_mutation(record["operation_id"])
        except Exception:
            # The durable committed phase is authoritative; cleanup can be retried.
            pass



def restore_naiveproxy_service_state(was_active: bool) -> None:
    """Restore the pre-rename systemd active/inactive state."""
    if type(was_active) is not bool:
        raise ValueError("Invalid NaiveProxy service state snapshot")
    active = _service_is_active()
    if was_active and not active:
        _start_service()
    elif not was_active and active:
        _stop_service()
    if _service_is_active() is not was_active:
        raise RuntimeError("Не удалось восстановить состояние службы NaiveProxy")



def _valid_username(username: str) -> bool:
    return (
        bool(username)
        and username.isascii()
        and all(ch.isalnum() or ch in "_-" for ch in username)
        and len(username) <= 64
    )


@client_operation_lock
def naiveproxy_add_user(username: str) -> NativeMutationResult:
    if not _valid_username(username):
        return native_not_committed(
            "Имя клиента: латиница, цифры, _ и -, максимум 64 символа"
        )
    try:
        config = load_naive_config()
        previous = deepcopy(config)
        if any(name.casefold() == username.casefold() for name in config["users"]):
            return native_not_committed(f"Клиент {username} уже существует")
        if not is_username_unique_vless(username):
            return native_not_committed(f"Имя {username} уже занято в другом протоколе")
        if not is_username_unique_awg(username):
            return native_not_committed(f"Имя {username} уже занято в другом протоколе")
        if not is_username_unique_hysteria(username):
            return native_not_committed(f"Имя {username} уже занято в другом протоколе")

        password = secrets.token_urlsafe(32)
        config["users"][username] = password
        _apply_journaled_create(config, previous, username)
        return NativeMutationResult(
            True,
            "NaiveProxy client created",
            state=NativeMutationState.COMMITTED,
            data=NativeMutationData(credential=password),
        )
    except NativeJournalPublicationError as exc:
        return NativeMutationResult(
            False,
            str(exc),
            state=NativeMutationState.UNCERTAIN,
            operation_id=exc.operation_id,
        )
    except NativeRollbackError as exc:
        return NativeMutationResult(
            False,
            str(exc),
            state=NativeMutationState.UNCERTAIN,
            operation_id=exc.operation_id,
        )
    except Exception as exc:
        return native_not_committed(str(exc))

@client_operation_lock
def naiveproxy_delete_user(
    username: str,
    *,
    on_commit=None,
    operation_id: str | None = None,
) -> NativeMutationResult:
    try:
        config = load_naive_config()
        previous = deepcopy(config)
        matches = [
            name
            for name in config["users"]
            if name.casefold() == username.casefold()
        ]
        if len(matches) > 1:
            return native_not_committed(
                f"Несколько клиентов NaiveProxy соответствуют имени {username}"
            )
        if not matches:
            return native_not_committed(f"Клиент {username} не найден")
        actual = matches[0]
        del config["users"][actual]
        if not config["users"]:
            return native_not_committed(
                "Нельзя удалить последнего пользователя NaiveProxy"
            )
        _apply(
            config,
            previous,
            on_commit=on_commit,
            start_if_inactive=False,
        )
        return NativeMutationResult(
            True,
            "Клиент удалён",
            state=NativeMutationState.COMMITTED,
        )
    except NativeRollbackError as exc:
        return NativeMutationResult(
            False,
            str(exc),
            state=NativeMutationState.UNCERTAIN,
            operation_id=operation_id,
        )
    except Exception as exc:
        return native_not_committed(str(exc))


@client_operation_lock
def restore_naiveproxy_user_name(
    current_name: str,
    original_name: str,
    *,
    service_was_active: bool,
) -> bool:
    """Restore a journaled username and reapply Caddy config.

    This recovery primitive intentionally skips cross-protocol uniqueness
    checks: a partial multi-protocol rename may still contain the old name.
    """
    if not _valid_username(current_name) or not _valid_username(original_name):
        raise ValueError("Некорректное имя клиента для восстановления")
    config = load_naive_config()
    previous = deepcopy(config)
    users = config.get("users")
    if not isinstance(users, dict):
        raise RuntimeError("Некорректный список пользователей NaiveProxy")

    if current_name.casefold() == original_name.casefold():
        if current_name in users and original_name not in users:
            actual_current = current_name
        elif original_name in users and current_name not in users:
            actual_current = None
        else:
            raise RuntimeError("Неоднозначное состояние пользователя NaiveProxy")
    else:
        current_matches = [
            name for name in users if name.casefold() == current_name.casefold()
        ]
        original_matches = [
            name for name in users if name.casefold() == original_name.casefold()
        ]
        if current_matches == [current_name] and not original_matches:
            actual_current = current_name
        elif original_matches == [original_name] and not current_matches:
            actual_current = None
        else:
            raise RuntimeError("Неоднозначное состояние пользователя NaiveProxy")

    if actual_current is not None:
        users[original_name] = users.pop(actual_current)

    _apply(
        config,
        previous,
        start_if_inactive=service_was_active,
    )
    return True


@client_operation_lock
def naiveproxy_rename_user(
    old_name: str,
    new_name: str,
    *,
    operation_id: str,
) -> NativeMutationResult:
    if not _valid_username(old_name) or not _valid_username(new_name):
        return native_not_committed("Некорректное имя клиента")
    if not isinstance(operation_id, str) or not operation_id:
        raise ValueError("NaiveProxy rename requires a durable operation ID")
    try:
        config = load_naive_config()
        previous = deepcopy(config)
        actual = next(
            (
                name
                for name in config["users"]
                if name.casefold() == old_name.casefold()
            ),
            None,
        )
        if actual is None:
            return native_not_committed(f"Клиент {old_name} не найден")
        if any(
            name.casefold() == new_name.casefold()
            for name in config["users"]
            if name != actual
        ):
            return native_not_committed(f"Клиент {new_name} уже существует")
        if actual.casefold() != new_name.casefold():
            if not is_username_unique_vless(new_name):
                return native_not_committed(
                    f"Имя {new_name} уже занято в другом протоколе"
                )
            if not is_username_unique_awg(new_name):
                return native_not_committed(
                    f"Имя {new_name} уже занято в другом протоколе"
                )
            if not is_username_unique_hysteria(new_name):
                return native_not_committed(
                    f"Имя {new_name} уже занято в другом протоколе"
                )
        if actual == new_name:
            return NativeMutationResult(
                True,
                "Имя клиента не изменилось",
                NativeMutationState.COMMITTED,
            )
        config["users"][new_name] = config["users"].pop(actual)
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
