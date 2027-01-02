"""
Общий lock для операций изменения клиентов и сбора статистики.

Не позволяет одновременно выполнять:
- переименование/изменение клиента;
- сбор и синхронизацию usage.json.

Это важно, потому что collector использует имя клиента
как ключ в usage.json.
"""

import fcntl
import os
import stat
import threading
from functools import wraps
from pathlib import Path

# The production service runs as root: use /run/lock so tmpfiles cleanup
# cannot unlink an old, still-open /tmp lock inode. Non-root development and
# CI use the system temporary directory.
_LOCK_DIR = Path("/run/lock")
if os.geteuid() != 0 or not _LOCK_DIR.is_dir():
    _LOCK_DIR = Path("/tmp")
LOCK_FILE = _LOCK_DIR / "zvertbot-client-operations.lock"

_lock_state = threading.local()


def _open_lock_file() -> int:
    """Open a stable lock inode without following symlinks or truncating it."""
    flags = os.O_CREAT | os.O_RDWR
    flags |= getattr(os, "O_CLOEXEC", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)

    fd = os.open(LOCK_FILE, flags, 0o600)
    try:
        lock_stat = os.fstat(fd)
        if not stat.S_ISREG(lock_stat.st_mode):
            raise OSError("Файл блокировки должен быть обычным файлом")
        if lock_stat.st_uid != os.geteuid():
            raise PermissionError("Неверный владелец файла блокировки")

        # Existing lock files may have been created by the previous open("w")
        # implementation with broader umask-derived permissions.
        os.fchmod(fd, 0o600)
        return fd
    except Exception:
        os.close(fd)
        raise


def client_operation_lock(
    func=None,
    *,
    allow_pending_delete=False,
    allow_pending_rename=False,
    allow_pending_mutation=False,
):
    """Serialize client operations while recovery journals are pending.

    The lock is reentrant within one thread. Startup recovery entry points
    bypass the outer guards so the dispatcher can inspect each journal in
    turn; each recovery routine must reject conflicting journals before
    applying any restoration.
    """

    def decorate(target):
        @wraps(target)
        def wrapper(*args, **kwargs):
            depth = getattr(_lock_state, "depth", 0)

            if depth:
                _lock_state.depth = depth + 1
                try:
                    return target(*args, **kwargs)
                finally:
                    _lock_state.depth -= 1

            LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
            fd = _open_lock_file()
            with os.fdopen(fd, "r+") as lock:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
                _lock_state.depth = 1
                try:
                    if not allow_pending_delete:
                        from services.client_delete_journal import has_pending_delete

                        if has_pending_delete():
                            raise RuntimeError(
                                "Операции с клиентами временно заблокированы: "
                                "требуется восстановление незавершённого удаления"
                            )
                    if not allow_pending_rename:
                        from services.client_rename_journal import (
                            has_pending_client_rename,
                        )

                        if has_pending_client_rename():
                            raise RuntimeError(
                                "Операции с клиентами временно заблокированы: "
                                "требуется восстановление незавершённого переименования"
                            )
                    if not allow_pending_mutation:
                        from services.awg_mutation_journal import (
                            has_pending_awg_mutation,
                        )
                        from services.hysteria_mutation_journal import (
                            has_pending_hysteria_mutation,
                        )
                        from services.naiveproxy_mutation_journal import (
                            has_pending_naiveproxy_mutation,
                        )
                        from services.xray_mutation_journal import (
                            has_pending_xray_mutation,
                        )

                        if has_pending_hysteria_mutation():
                            raise RuntimeError(
                                "Операции с клиентами временно заблокированы: "
                                "требуется восстановление незавершённой "
                                "мутации Hysteria 2"
                            )
                        if has_pending_xray_mutation():
                            raise RuntimeError(
                                "Операции с клиентами временно заблокированы: "
                                "требуется восстановление незавершённой мутации Xray"
                            )
                        if has_pending_awg_mutation():
                            raise RuntimeError(
                                "Операции с клиентами временно заблокированы: "
                                "требуется восстановление незавершённой мутации AWG"
                            )
                        if has_pending_naiveproxy_mutation():
                            raise RuntimeError(
                                "Операции с клиентами временно заблокированы: "
                                "требуется восстановление незавершённой "
                                "мутации NaiveProxy"
                            )
                    return target(*args, **kwargs)
                finally:
                    _lock_state.depth = 0
                    fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

        return wrapper

    return decorate(func) if func is not None else decorate
