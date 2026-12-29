import stat
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKUP_SCRIPT = ROOT / "scripts" / "backup-to-yandex.sh"
BACKUP_UNIT = (
    ROOT
    / "deploy"
    / "botinstaller"
    / "systemd"
    / "optional"
    / "zvertbot-backup.service"
)


def test_backup_script_is_executable_in_source_tree():
    mode = BACKUP_SCRIPT.stat().st_mode

    assert mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH), (
        "backup-to-yandex.sh must be executable in the Git checkout"
    )


def test_backup_systemd_unit_invokes_script_via_bash():
    unit = BACKUP_UNIT.read_text(encoding="utf-8")

    assert (
        "ExecStart=/bin/bash {{INSTALL_DIR}}/scripts/backup-to-yandex.sh"
        in unit
    )


def test_deploy_archive_preserves_backup_script_executable_mode(deploy_archive):
    expected_path = "ZverTBot/scripts/backup-to-yandex.sh"

    with tarfile.open(deploy_archive, "r:gz") as archive:
        member = archive.getmember(expected_path)

    assert member.mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH), (
        f"{expected_path} is not executable in the deployment archive"
    )



def test_backup_script_uses_configured_vpn_and_ssh_paths():
    script = BACKUP_SCRIPT.read_text(encoding="utf-8")
    assert 'XRAY_CONFIG="${XRAY_CONF:-/usr/local/etc/xray/config.json}"' in script
    assert 'AWG_CONFIG="${AWG_CONF:-/etc/amnezia/amneziawg/awg0.conf}"' in script
    assert (
        'NAIVEPROXY_CONFIG="${NAIVEPROXY_CONF:-/etc/naiveproxy/config.json}"'
        in script
    )
    assert 'SSH_HOME="${SSH_HOME:-/root}"' in script
    assert "cp -a --parents /etc/naiveproxy" in script
    assert 'SSH_DIR="${SSH_HOME%/}/.ssh"' in script
    assert 'cp --parents "${XRAY_CONFIG}"' in script
    assert 'cp --parents "${AWG_CONFIG}"' in script
