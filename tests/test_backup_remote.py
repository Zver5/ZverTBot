from pathlib import Path

SCRIPT = Path("scripts/backup-to-yandex.sh").read_text()


def test_plain_rclone_remote_is_not_rejected_for_missing_crypt():
    assert "rclone listremotes" in SCRIPT
    assert 'grep -Fxq "${BACKUP_REMOTE}:" "${RCLONE_REMOTES_FILE}"' in SCRIPT
    assert "validate_rclone_crypt_config" not in SCRIPT
    assert "backup.remote.crypt_required" not in SCRIPT
    assert "backup.remote.encryption_required" not in SCRIPT


def test_cloud_backup_still_uploads_and_verifies_archive():
    assert "if rclone copy \\" in SCRIPT
    assert "backup.remote.uploaded" in SCRIPT
    assert "rclone lsf" in SCRIPT
    assert "backup.remote.verified" in SCRIPT
    assert "rclone check \\" in SCRIPT
    assert "backup.remote.check_passed" in SCRIPT


def test_cloud_backup_still_uploads_passport_files():
    assert '"${PASSPORT_DIR}/"' in SCRIPT
    assert '"${BACKUP_REMOTE}:${BACKUP_ROOT_DIR}/passport/"' in SCRIPT


def test_local_archive_permissions_remain_restricted():
    assert 'umask 077' in SCRIPT
    assert 'chmod 700 "${BACKUP_DIR}"' in SCRIPT
    assert 'chmod 600 "${BACKUP_DIR}/${BACKUP_NAME}"' in SCRIPT
