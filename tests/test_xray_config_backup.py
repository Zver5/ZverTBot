import os
import stat

import pytest

from services.xray import config_backup


def test_create_config_backup_is_private_and_durable(tmp_path, monkeypatch):
    source = tmp_path / "config.json"
    source.write_text('{"inbounds": []}', encoding="utf-8")
    source.chmod(0o644)
    real_fsync = os.fsync
    synced = []

    def track_fsync(fd):
        synced.append(fd)
        real_fsync(fd)

    monkeypatch.setattr(config_backup.os, "fsync", track_fsync)

    backup = config_backup.create_config_backup(source)

    assert backup.read_text(encoding="utf-8") == source.read_text(encoding="utf-8")
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    assert len(synced) == 2


def test_create_config_backup_rejects_symlink(tmp_path):
    source = tmp_path / "config.json"
    target = tmp_path / "real.json"
    target.write_text("{}", encoding="utf-8")
    source.symlink_to(target)

    with pytest.raises(ValueError, match="(?i)символьная ссылка"):
        config_backup.create_config_backup(source)

    assert list(tmp_path.glob("config.json.bak-*")) == []


def test_create_config_backup_removes_partial_file_on_fsync_failure(
    tmp_path, monkeypatch
):
    source = tmp_path / "config.json"
    source.write_text("{}", encoding="utf-8")

    def fail_fsync(_fd):
        raise OSError("fsync failed")

    monkeypatch.setattr(config_backup.os, "fsync", fail_fsync)

    with pytest.raises(OSError, match="fsync failed"):
        config_backup.create_config_backup(source)

    assert list(tmp_path.glob("config.json.bak-*")) == []
