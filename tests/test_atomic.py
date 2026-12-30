import os
import stat

import pytest

from utils.atomic import atomic_write


def test_atomic_write_preserves_permissions(tmp_path):

    f = tmp_path / "test.conf"

    f.write_text("old")

    os.chmod(f, 0o600)

    atomic_write(f, "new content")

    assert f.read_text() == "new content"

    mode = stat.S_IMODE(f.stat().st_mode)

    assert mode == 0o600


def test_atomic_write_new_file(tmp_path):

    f = tmp_path / "new.conf"

    atomic_write(f, "hello")

    assert f.exists()
    assert f.read_text() == "hello"

    mode = stat.S_IMODE(f.stat().st_mode)

    assert mode == 0o600


def test_atomic_write_preserves_existing_non_private_mode_by_default(tmp_path):
    f = tmp_path / "shared.conf"
    f.write_text("old", encoding="utf-8")
    os.chmod(f, 0o644)

    atomic_write(f, "new")

    assert stat.S_IMODE(f.stat().st_mode) == 0o644


def test_atomic_write_explicit_mode_overrides_existing_permissions(tmp_path):
    f = tmp_path / "private.json"
    f.write_text("old", encoding="utf-8")
    os.chmod(f, 0o644)

    atomic_write(f, '{"private": true}', mode=0o600)

    assert stat.S_IMODE(f.stat().st_mode) == 0o600
    assert f.read_text(encoding="utf-8") == '{"private": true}'


def test_atomic_write_rejects_invalid_explicit_mode(tmp_path):
    f = tmp_path / "invalid.json"

    with pytest.raises(ValueError, match="permission bitmask"):
        atomic_write(f, "content", mode=0o10000)

    assert not f.exists()


def test_atomic_write_replace_failure_preserves_original(tmp_path, monkeypatch):
    f = tmp_path / "test.conf"
    f.write_text("old content", encoding="utf-8")

    def fail_replace(src, dst):
        raise OSError("replace failed")

    monkeypatch.setattr(os, "replace", fail_replace)

    import pytest

    with pytest.raises(OSError, match="replace failed"):
        atomic_write(f, "new content")

    assert f.read_text(encoding="utf-8") == "old content"
    assert list(tmp_path.glob(".test.conf.*")) == []


def test_atomic_write_syncs_file_and_parent_directory(tmp_path, monkeypatch):
    f = tmp_path / "durable.json"
    synced_modes = []
    real_fsync = os.fsync

    def tracking_fsync(fd):
        synced_modes.append(os.fstat(fd).st_mode)
        real_fsync(fd)

    monkeypatch.setattr(os, "fsync", tracking_fsync)

    atomic_write(f, '{"ok": true}')

    assert f.read_text(encoding="utf-8") == '{"ok": true}'
    assert len(synced_modes) == 3
    assert stat.S_ISREG(synced_modes[0])
    assert stat.S_ISREG(synced_modes[1])
    assert stat.S_ISDIR(synced_modes[2])
