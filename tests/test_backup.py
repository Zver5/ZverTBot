import json
import os
from unittest.mock import Mock, patch

from services.backup import get_backup_history_text


def _prepare_backup_history(monkeypatch, tmp_path):
    from services import backup

    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    status_file = tmp_path / "rclone-status.json"
    monkeypatch.setattr(backup, "CONFIG_BACKUPS_DIR", backup_dir)
    monkeypatch.setattr(backup, "RCLONE_STATUS_JSON", status_file)
    monkeypatch.setattr(backup, "get_backup_remote_size", lambda: "N/A")
    return backup, backup_dir, status_file



def _configure_backup_remote(monkeypatch):
    from services import backup

    monkeypatch.setattr(backup, "BACKUP_REMOTE", "test-remote")
    monkeypatch.setattr(backup, "BACKUP_ROOT_DIR", "test-root")
    return backup.get_backup_remote_size


def _create_sparse_backup(path, size_bytes, modified_at):
    path.touch()
    with path.open("wb") as file:
        file.truncate(size_bytes)
    os.utime(path, (modified_at, modified_at))


def test_backup_history_empty(monkeypatch, tmp_path):
    _, _, _ = _prepare_backup_history(monkeypatch, tmp_path)

    text = get_backup_history_text()

    assert "История бэкапов" in text
    assert "Локальные (0 шт.)" in text
    assert "Статус недоступен" in text


def test_backup_history_success(monkeypatch, tmp_path):
    _, backup_dir, status_file = _prepare_backup_history(monkeypatch, tmp_path)
    _create_sparse_backup(backup_dir / "vps-backup-1.tar.gz", 120 * 1024**2, 1)
    _create_sparse_backup(backup_dir / "vps-backup-2.tar.gz", 130 * 1024**2, 2)
    status_file.write_text(
        json.dumps(
            {
                "last_backup": "2026-07-04T03:00:00+00:00",
                "size_mb": 130,
                "status": "OK",
            }
        ),
        encoding="utf-8",
    )

    text = get_backup_history_text()

    assert "vps-backup-1.tar.gz" in text
    assert "vps-backup-2.tar.gz" in text
    assert "(120M)" in text
    assert "(130M)" in text
    assert "04.07.2026 06:00 MSK" in text
    assert "130 MB" in text
    assert "OK" in text


def test_backup_history_filename_with_spaces(monkeypatch, tmp_path):
    _, backup_dir, _ = _prepare_backup_history(monkeypatch, tmp_path)
    _create_sparse_backup(
        backup_dir / "vps-backup-before upgrade.tar.gz",
        120 * 1024**2,
        1,
    )

    text = get_backup_history_text()

    assert "vps-backup-before upgrade.tar.gz" in text
    assert "(120M)" in text


def test_backup_history_status_unavailable(monkeypatch, tmp_path):
    _, backup_dir, _ = _prepare_backup_history(monkeypatch, tmp_path)
    _create_sparse_backup(backup_dir / "vps-backup.tar.gz", 1024, 1)

    text = get_backup_history_text()

    assert "Статус недоступен" in text


def test_backup_history_directory_error_is_reported(monkeypatch, tmp_path):
    from services import backup

    invalid_dir = tmp_path / "not-a-directory"
    invalid_dir.write_text("not a directory", encoding="utf-8")
    monkeypatch.setattr(backup, "CONFIG_BACKUPS_DIR", invalid_dir)
    monkeypatch.setattr(backup, "get_backup_remote_size", lambda: "N/A")

    text = get_backup_history_text()

    assert "Ошибка" in text


def test_backup_history_ignores_unrelated_files_and_directories(monkeypatch, tmp_path):
    _, backup_dir, _ = _prepare_backup_history(monkeypatch, tmp_path)
    (backup_dir / "notes.txt").write_text("ignore", encoding="utf-8")
    (backup_dir / "vps-backup-directory").mkdir()
    _create_sparse_backup(backup_dir / "vps-backup-good.tar.gz", 1024, 1)

    text = get_backup_history_text()

    assert "vps-backup-good.tar.gz" in text
    assert "notes.txt" not in text
    assert "vps-backup-directory" not in text


def test_backup_history_displays_only_the_five_most_recent(monkeypatch, tmp_path):
    _, backup_dir, _ = _prepare_backup_history(monkeypatch, tmp_path)
    for index in range(7):
        _create_sparse_backup(
            backup_dir / f"vps-backup-{index}.tar.gz",
            1024,
            index + 1,
        )

    text = get_backup_history_text()

    assert "vps-backup-0.tar.gz" not in text
    assert "vps-backup-1.tar.gz" not in text
    for index in range(2, 7):
        assert f"vps-backup-{index}.tar.gz" in text


@patch("services.backup.subprocess.run")
def test_get_backup_remote_size_gigabytes(mock_run, monkeypatch):
    get_backup_remote_size = _configure_backup_remote(monkeypatch)

    mock_run.return_value = Mock(
        returncode=0,
        stdout='{"bytes": 2147483648, "count": 3}',
    )
    assert get_backup_remote_size() == "2.00 GB (3 шт.)"


@patch("services.backup.subprocess.run")
def test_get_backup_remote_size_megabytes(mock_run, monkeypatch):
    get_backup_remote_size = _configure_backup_remote(monkeypatch)

    mock_run.return_value = Mock(returncode=0, stdout='{"bytes": 5242880, "count": 4}')
    assert get_backup_remote_size() == "5.0 MB (4 шт.)"


@patch("services.backup.subprocess.run")
def test_get_backup_remote_size_kilobytes(mock_run, monkeypatch):
    get_backup_remote_size = _configure_backup_remote(monkeypatch)

    mock_run.return_value = Mock(returncode=0, stdout='{"bytes": 3072, "count": 2}')
    assert get_backup_remote_size() == "3.0 KB (2 шт.)"


@patch("services.backup.subprocess.run")
def test_get_backup_remote_size_bytes(mock_run, monkeypatch):
    get_backup_remote_size = _configure_backup_remote(monkeypatch)

    mock_run.return_value = Mock(returncode=0, stdout='{"bytes": 512, "count": 1}')
    assert get_backup_remote_size() == "512 B (1 шт.)"


@patch("services.backup.subprocess.run")
def test_get_backup_remote_size_returns_na_on_rclone_failure(mock_run, monkeypatch):
    get_backup_remote_size = _configure_backup_remote(monkeypatch)

    mock_run.return_value = Mock(returncode=1, stdout="")
    assert get_backup_remote_size() == "N/A"
    mock_run.assert_called_once()


@patch("services.backup.subprocess.run")
def test_get_backup_remote_size_returns_na_on_invalid_json(mock_run, monkeypatch):
    get_backup_remote_size = _configure_backup_remote(monkeypatch)

    mock_run.return_value = Mock(returncode=0, stdout="{invalid json")
    assert get_backup_remote_size() == "N/A"
    mock_run.assert_called_once()


@patch("services.backup.subprocess.run")
def test_get_backup_remote_size_returns_na_on_rclone_exception(mock_run, monkeypatch):
    get_backup_remote_size = _configure_backup_remote(monkeypatch)

    mock_run.side_effect = Exception("rclone failed")
    assert get_backup_remote_size() == "N/A"
    mock_run.assert_called_once()


@patch("services.backup.subprocess.run")
def test_get_backup_remote_size_returns_na_when_remote_not_configured(
    mock_run,
    monkeypatch,
):
    from services import backup

    monkeypatch.setattr(backup, "BACKUP_REMOTE", "")
    monkeypatch.setattr(backup, "BACKUP_ROOT_DIR", "/backups")

    assert backup.get_backup_remote_size() == "N/A"
    mock_run.assert_not_called()
