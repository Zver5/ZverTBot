"""Backup archive inventory must cover every durable runtime sidecar."""

from pathlib import Path

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "backup-to-yandex.sh"
SCRIPT = SCRIPT_PATH.read_text(
    encoding="utf-8"
)

# These files are authoritative state, not disposable caches. Keep this list
# aligned with the persistence paths declared by their owning services.
REQUIRED_STATE_FILES = (
    "data/vpn_cascade_registry.json",
    "data/vpn_cascade_credentials.json",
    "data/vpn_cascade_connection_status.json",
    "data/xray_routing_rules.json",
    "data/vps_monitor_incidents.json",
    "data/naiveproxy_traffic_state.json",
    # Durable journals must survive restore: dropping one can make an
    # interrupted cross-service operation impossible to reconcile safely.
    "data/vpn_cascade_recovery.json",
    "data/client_delete_journal.json",
)


def test_backup_includes_all_durable_runtime_state_files():
    for relative_path in REQUIRED_STATE_FILES:
        assert relative_path in SCRIPT, (
            f"Durable runtime state is missing from backup inventory: {relative_path}"
        )


def test_backup_inventory_is_copied_with_project_relative_paths():
    assert 'for RELATIVE_FILE in "${ZVERTBOT_BACKUP_FILES[@]}"; do' in SCRIPT
    assert 'cp -p --parents "${SOURCE_FILE}" "${TEMP_DIR}/"' in SCRIPT


def test_backup_archive_dereferences_symlinks_for_windows_compatibility():
    archive_command = SCRIPT.split('if ! tar \\\\n', 1)[1].split('then', 1)[0]
    assert '--dereference' in archive_command
