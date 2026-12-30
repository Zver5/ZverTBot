"""
Атомарная запись файлов с фиксацией данных и записи каталога на диск.

Используется для критичных конфигов и состояний, где после сбоя питания
недопустимо потерять подтверждённую замену файла.
"""

import os
import tempfile
from pathlib import Path


def atomic_write(
    path: str | Path,
    content: str,
    *,
    mode: int | None = None,
) -> None:
    """Atomically replace a text file, preserving metadata unless overridden.

    ``mode`` lets private JSON stores enforce restrictive permissions while
    reusing the same fsync/replace implementation as ordinary config files.
    """
    path = Path(path)
    if mode is not None and (
        not isinstance(mode, int) or isinstance(mode, bool) or mode < 0 or mode > 0o7777
    ):
        raise ValueError("mode must be a permission bitmask between 0 and 0o7777")

    old_uid = os.getuid()
    old_gid = os.getgid()
    old_mode = 0o600 if mode is None else mode

    if path.exists():
        st = path.stat()
        old_uid = st.st_uid
        old_gid = st.st_gid
        if mode is None:
            old_mode = st.st_mode & 0o7777

    fd, tmp_path = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    directory_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    directory_fd = None

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())

        os.chown(tmp_path, old_uid, old_gid)
        os.chmod(tmp_path, old_mode)

        metadata_fd = os.open(
            tmp_path,
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
        )
        try:
            os.fsync(metadata_fd)
        finally:
            os.close(metadata_fd)

        # Open the directory before replacement so its descriptor remains
        # valid while the directory entry is atomically swapped.
        directory_fd = os.open(path.parent, directory_flags)
        os.replace(tmp_path, path)

        # fsync(file) persists contents and metadata; fsync(directory) persists
        # the atomic rename.
        os.fsync(directory_fd)

    finally:
        if directory_fd is not None:
            os.close(directory_fd)
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
