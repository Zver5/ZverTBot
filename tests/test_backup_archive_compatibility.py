import subprocess
import tarfile
from pathlib import Path


def test_backup_archive_dereferences_symlinks_for_windows_compatibility(tmp_path: Path):
    script = Path(__file__).resolve().parents[1] / "scripts" / "backup-to-yandex.sh"
    script_content = script.read_text(encoding="utf-8")

    archive_start = script_content.index("if ! tar \\")
    archive_end = script_content.index('-C "${TEMP_DIR}" .; then', archive_start)
    archive_command = script_content[archive_start:archive_end]
    assert "--dereference" in archive_command

    source_dir = tmp_path / "source"
    source_dir.mkdir()
    target = tmp_path / "actual-config.json"
    target.write_text('{"restored": true}', encoding="utf-8")
    (source_dir / "config.json").symlink_to(target)

    archive = tmp_path / "backup.tar.gz"
    subprocess.run(
        [
            "tar",
            "--dereference",
            "-czf",
            str(archive),
            "-C",
            str(source_dir),
            ".",
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    with tarfile.open(archive, "r:gz") as backup:
        member = backup.getmember("./config.json")
        assert member.isfile()
        extracted = backup.extractfile(member)
        assert extracted is not None
        assert extracted.read().decode("utf-8") == '{"restored": true}'
