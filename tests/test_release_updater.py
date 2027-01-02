import importlib.util
import json
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "update_from_release",
    Path(__file__).parents[1] / "scripts" / "update_from_release.py",
)
UPDATER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(UPDATER)


def test_install_dir_is_discovered_from_updater_location(tmp_path):
    install_dir = tmp_path / "srv" / "zvertbot"
    updater_path = install_dir / "scripts" / "update_from_release.py"
    assert UPDATER.resolve_install_dir(updater_path) == install_dir.resolve()


def test_verify_archive_checksum_accepts_matching_hash(tmp_path):
    import hashlib

    archive = tmp_path / "ZverTBot-deploy-1.6.2.tar.gz"
    archive.write_bytes(b"release archive")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    checksum_file = tmp_path / "SHA256SUMS"
    checksum_file.write_text(
        f"{digest}  deploy/output/{archive.name}\n",
        encoding="utf-8",
    )

    UPDATER.verify_archive_checksum(archive, checksum_file)


def test_verify_archive_checksum_rejects_tampered_archive(tmp_path):
    archive = tmp_path / "ZverTBot-deploy-1.6.2.tar.gz"
    archive.write_bytes(b"tampered archive")
    checksum_file = tmp_path / "SHA256SUMS"
    checksum_file.write_text(f"{'0' * 64}  {archive.name}\n", encoding="utf-8")

    try:
        UPDATER.verify_archive_checksum(archive, checksum_file)
    except RuntimeError as error:
        assert "не совпадает" in str(error)
    else:
        raise AssertionError("Tampered archive was accepted")


def test_verify_archive_checksum_rejects_missing_archive_entry(tmp_path):
    archive = tmp_path / "ZverTBot-deploy-1.6.2.tar.gz"
    archive.write_bytes(b"release archive")
    checksum_file = tmp_path / "SHA256SUMS"
    checksum_file.write_text(f"{'0' * 64}  another.tar.gz\n", encoding="utf-8")

    try:
        UPDATER.verify_archive_checksum(archive, checksum_file)
    except RuntimeError as error:
        assert "не содержит" in str(error)
    else:
        raise AssertionError("Missing checksum entry was accepted")


def test_admin_chats_supports_single_and_multiple_ids():
    assert UPDATER.admin_chats({"ADMIN_CHAT": "123"}) == ["123"]
    assert UPDATER.admin_chats({"ADMIN_CHATS": "123, -456 789"}) == [
        "123",
        "-456",
        "789",
    ]


def test_admin_chats_supports_json_list():
    assert UPDATER.admin_chats({"ADMIN_CHATS": '["123", "-456"]'}) == ["123", "-456"]


def test_release_assets_are_selected_by_exact_names(monkeypatch):
    release = {
        "draft": False,
        "prerelease": False,
        "tag_name": "v1.6.2",
        "assets": [
            {"name": "install.sh", "browser_download_url": "https://example/install"},
            {
                "name": "ZverTBot-deploy-1.6.2.tar.gz",
                "browser_download_url": "https://example/archive",
            },
            {"name": "other.tar.gz", "browser_download_url": "https://example/other"},
        ],
    }

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def read(self):
            return json_bytes

    release["assets"].append(
        {"name": "SHA256SUMS", "browser_download_url": "https://example/checksums"}
    )
    json_bytes = __import__("json").dumps(release).encode()
    monkeypatch.setattr(UPDATER.urllib.request, "urlopen", lambda *a, **k: Response())
    assert UPDATER.get_release("1.6.2") == [
        ("ZverTBot-deploy-1.6.2.tar.gz", "https://example/archive"),
        ("SHA256SUMS", "https://example/checksums"),
    ]


def test_invalid_version_is_rejected_by_pattern():
    import re

    assert re.fullmatch(r"\d+\.\d+\.\d+(?:-beta\.\d+)?", "1.6.2")
    assert not re.fullmatch(r"\d+\.\d+\.\d+(?:-beta\.\d+)?", "../1.6.2")


def test_install_progress_renders_percentage_and_stage(monkeypatch):
    messages = []
    monkeypatch.setattr(
        UPDATER,
        "edit_message",
        lambda env, chat_id, message_id, message: messages.append(message),
    )

    progress = UPDATER.Progress({}, "123", 456, "1.6.2")
    progress.install(50, "Установка системных пакетов")

    assert len(messages) == 1
    assert "[██████████░░░░░░░░░░]" in messages[0]
    assert "50%" in messages[0]
    assert "Установка системных пакетов" in messages[0]


def test_deploy_archive_rejects_wrong_version_before_copy(tmp_path, monkeypatch):
    import io
    import tarfile

    archive = tmp_path / "release.tar.gz"
    config = b'BOT_VERSION = "1.6.1"\n'

    with tarfile.open(archive, "w:gz") as package:
        info = tarfile.TarInfo("ZverTBot/config/config.py")
        info.size = len(config)
        package.addfile(info, io.BytesIO(config))

    def unexpected_copy(*args, **kwargs):
        raise AssertionError("Копирование не должно запускаться")

    monkeypatch.setattr(UPDATER.subprocess, "run", unexpected_copy)

    class FakeProgress:
        def install(self, *args):
            pass

    try:
        UPDATER.deploy_archive(archive, tmp_path, FakeProgress(), "1.6.2")
    except RuntimeError as exc:
        assert "ожидалась 1.6.2" in str(exc)
    else:
        raise AssertionError("Архив с неправильной версией не отклонён")


def test_deploy_archive_accepts_matching_version(tmp_path, monkeypatch):
    import io
    import tarfile

    archive = tmp_path / "release.tar.gz"
    config = b'BOT_VERSION = "1.6.2"\n'

    with tarfile.open(archive, "w:gz") as package:
        info = tarfile.TarInfo("ZverTBot/config/config.py")
        info.size = len(config)
        package.addfile(info, io.BytesIO(config))

        requirements = b"pytest==9.1.1 --hash=sha256:" + b"0" * 64 + b"\n"
        info = tarfile.TarInfo("ZverTBot/requirements.lock")
        info.size = len(requirements)
        package.addfile(info, io.BytesIO(requirements))

    live_root = tmp_path / "live"
    (live_root / ".venv/bin").mkdir(parents=True)
    (live_root / ".venv/bin/python").write_text("#!/bin/sh\n")
    (live_root / "requirements.lock").write_text(
        "pytest==9.1.1 --hash=sha256:" + "0" * 64 + "\n"
    )
    monkeypatch.setattr(UPDATER, "ROOT", live_root)
    monkeypatch.setattr(UPDATER, "get_active_systemd_units", lambda units: [])
    monkeypatch.setattr(UPDATER, "get_enabled_systemd_units", lambda units: [])

    commands = []
    monkeypatch.setattr(
        UPDATER.subprocess,
        "run",
        lambda command, **kwargs: commands.append(command),
    )

    class FakeProgress:
        def install(self, *args):
            pass

    UPDATER.deploy_archive(archive, tmp_path, FakeProgress(), "1.6.2")

    assert len(commands) == 12
    services = (
        "zvertbot.service",
        "stats-http.service",
        "zvertbot-vps-monitor.service",
    )
    for index, service in enumerate(services):
        assert commands[index] == ["systemctl", "stop", service]

    assert commands[3][0] == "rsync"
    assert commands[4] == [
        str(live_root / ".venv/bin/python"),
        "-m",
        "pip",
        "install",
        "--require-hashes",
        "-r",
        str(live_root / "requirements.lock"),
    ]
    assert commands[5] == ["systemctl", "daemon-reload"]

    for index, service in enumerate(services):
        assert commands[6 + index * 2] == ["systemctl", "restart", service]
        assert commands[7 + index * 2] == ["systemctl", "is-active", "--quiet", service]



def test_deploy_archive_restores_previous_files_after_partial_rsync_failure(
    tmp_path, monkeypatch
):
    import io
    import tarfile

    import pytest

    archive = tmp_path / "release.tar.gz"
    files = {
        "config/config.py": b'BOT_VERSION = "1.6.2"\n',
        "requirements.lock": b"pytest==9.1.2 --hash=sha256:" + b"1" * 64 + b"\n",
        "new_module.py": b"new release code\n",
    }
    with tarfile.open(archive, "w:gz") as package:
        for name, content in files.items():
            info = tarfile.TarInfo(f"ZverTBot/{name}")
            info.size = len(content)
            package.addfile(info, io.BytesIO(content))

    live_root = tmp_path / "live"
    (live_root / "config").mkdir(parents=True)
    (live_root / ".venv/bin").mkdir(parents=True)
    (live_root / ".venv/bin/python").write_text("#!/bin/sh\n")
    old_config = b'BOT_VERSION = "1.6.1"\n'
    old_lock = b"pytest==9.1.1 --hash=sha256:" + b"0" * 64 + b"\n"
    (live_root / "config/config.py").write_bytes(old_config)
    (live_root / "requirements.lock").write_bytes(old_lock)
    monkeypatch.setattr(UPDATER, "ROOT", live_root)
    monkeypatch.setattr(UPDATER, "get_active_systemd_units", lambda units: [])
    monkeypatch.setattr(UPDATER, "get_enabled_systemd_units", lambda units: [])

    commands = []

    def fake_run(command, **kwargs):
        commands.append(command)
        if command[0] == "rsync":
            (live_root / "config/config.py").write_bytes(files["config/config.py"])
            (live_root / "new_module.py").write_bytes(files["new_module.py"])
            (live_root / "requirements.lock").write_bytes(files["requirements.lock"])
            raise RuntimeError("simulated partial rsync failure")

    monkeypatch.setattr(UPDATER.subprocess, "run", fake_run)

    class FakeProgress:
        def install(self, *args):
            pass

    with pytest.raises(RuntimeError, match="предыдущая версия восстановлена"):
        UPDATER.deploy_archive(archive, tmp_path, FakeProgress(), "1.6.2")

    assert (live_root / "config/config.py").read_bytes() == old_config
    assert (live_root / "requirements.lock").read_bytes() == old_lock
    assert not (live_root / "new_module.py").exists()
    assert ["systemctl", "restart", "zvertbot.service"] in commands



def test_deploy_archive_defers_when_backup_is_running(tmp_path, monkeypatch):
    import io
    import tarfile

    import pytest

    archive = tmp_path / "release.tar.gz"
    files = {
        "config/config.py": b'BOT_VERSION = "1.6.2"\n',
        "requirements.lock": b"pytest==9.1.2 --hash=sha256:" + b"1" * 64 + b"\n",
    }
    with tarfile.open(archive, "w:gz") as package:
        for name, content in files.items():
            info = tarfile.TarInfo(f"ZverTBot/{name}")
            info.size = len(content)
            package.addfile(info, io.BytesIO(content))

    live_root = tmp_path / "live"
    (live_root / ".venv/bin").mkdir(parents=True)
    (live_root / ".venv/bin/python").write_text("#!/bin/sh\n")
    (live_root / "requirements.lock").write_text("old lock\n")
    monkeypatch.setattr(UPDATER, "ROOT", live_root)

    def active_units(units):
        if units == UPDATER.UPDATE_TIMER_UNITS:
            return ["zvertbot-backup.timer"]
        if units == UPDATER.UPDATE_AUXILIARY_SERVICES:
            return ["zvertbot-backup.service"]
        return []

    monkeypatch.setattr(UPDATER, "get_active_systemd_units", active_units)
    monkeypatch.setattr(UPDATER, "get_enabled_systemd_units", lambda units: [])
    commands = []
    monkeypatch.setattr(
        UPDATER.subprocess,
        "run",
        lambda command, **kwargs: commands.append(command),
    )

    class FakeProgress:
        def install(self, *args):
            pass

    with pytest.raises(RuntimeError, match="zvertbot-backup.service"):
        UPDATER.deploy_archive(archive, tmp_path, FakeProgress(), "1.6.2")

    assert ["systemctl", "stop", "zvertbot-backup.timer"] in commands
    assert ["systemctl", "start", "zvertbot-backup.timer"] in commands
    assert not any(command[0] == "rsync" for command in commands)
    assert (live_root / "requirements.lock").read_text() == "old lock\n"



def test_release_manifest_rejects_unsafe_and_duplicate_paths(tmp_path):
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps({"schema_version": 1, "files": ["safe.py", "../outside.py"]}),
        encoding="utf-8",
    )
    with pytest.raises(RuntimeError, match="Запрещённый путь"):
        UPDATER.load_release_manifest(manifest)

    manifest.write_text(
        json.dumps({"schema_version": 1, "files": ["safe.py", "safe.py"]}),
        encoding="utf-8",
    )
    with pytest.raises(RuntimeError, match="повторяющиеся"):
        UPDATER.load_release_manifest(manifest)


def test_release_manifest_protects_runtime_and_secret_paths(tmp_path):
    manifest = tmp_path / "manifest.json"
    for unsafe in (
        ".env",
        ".venv/bin/python",
        "hass/stats/runtime.json",
        "hass/traffic/usage.json",
        "data/awg_users.json",
        "data/client_delete_journal.json",
        "data/awg_mutation_snapshots/operation.json",
        "data/geoip/dbip-city-lite.mmdb",
    ):
        manifest.write_text(
            json.dumps({"schema_version": 1, "files": [unsafe]}),
            encoding="utf-8",
        )
        with pytest.raises(RuntimeError):
            UPDATER.load_release_manifest(manifest)


def test_prune_obsolete_files_removes_only_manifested_regular_files(tmp_path):
    obsolete = tmp_path / "old_module.py"
    local = tmp_path / "local-state.json"
    obsolete.write_text("old release code", encoding="utf-8")
    local.write_text("runtime state", encoding="utf-8")

    UPDATER.prune_obsolete_files(tmp_path, {Path("old_module.py")})

    assert not obsolete.exists()
    assert local.read_text(encoding="utf-8") == "runtime state"


def test_snapshot_includes_obsolete_files_for_rollback(tmp_path):
    source = tmp_path / "release"
    root = tmp_path / "live"
    backup = tmp_path / "rollback"
    source.mkdir()
    root.mkdir()
    (source / "new.py").write_text("new", encoding="utf-8")
    (root / "old.py").write_text("old", encoding="utf-8")

    saved, created = UPDATER.snapshot_deployment_files(
        source,
        root,
        backup,
        {Path("old.py")},
    )

    assert Path("old.py") in saved
    assert created == [Path("new.py")]
    UPDATER.prune_obsolete_files(root, {Path("old.py")})
    errors = UPDATER.restore_deployment_files(root, saved, created)

    assert errors == []
    assert (root / "old.py").read_text(encoding="utf-8") == "old"
    assert not (root / "new.py").exists()



def test_systemd_templates_are_rendered_and_only_installed_optional_units_updated(
    tmp_path, monkeypatch
):
    source = tmp_path / "release"
    core = source / "deploy/botinstaller/systemd/core"
    optional = source / "deploy/botinstaller/systemd/optional"
    systemd = tmp_path / "etc/systemd/system"
    core.mkdir(parents=True)
    optional.mkdir(parents=True)
    systemd.mkdir(parents=True)
    monkeypatch.setattr(UPDATER, "ROOT", tmp_path / "srv" / "zvertbot")

    (core / "zvertbot.service").write_text(
        "WorkingDirectory={{INSTALL_DIR}}\n"
        "ExecStart={{INSTALL_DIR}}/.venv/bin/python main.py\n",
        encoding="utf-8",
    )
    (optional / "zvertbot-backup.service").write_text(
        "WorkingDirectory={{INSTALL_DIR}}\n"
        "ExecStart=/bin/bash {{INSTALL_DIR}}/scripts/backup-to-yandex.sh\n",
        encoding="utf-8",
    )
    (optional / "zvertbot-backup.timer").write_text(
        "[Timer]\nOnCalendar=*-*-* 00/8:00:00\n",
        encoding="utf-8",
    )
    (optional / "xray-traffic.service").write_text(
        "WorkingDirectory={{INSTALL_DIR}}\n",
        encoding="utf-8",
    )
    (optional / "masked.service").write_text(
        "WorkingDirectory={{INSTALL_DIR}}\n",
        encoding="utf-8",
    )

    (systemd / "masked.service").symlink_to("/dev/null")
    (systemd / "zvertbot-backup.service").write_text("old unit\n", encoding="utf-8")
    (systemd / "zvertbot-backup.timer").write_text("old timer\n", encoding="utf-8")

    backups = UPDATER.install_systemd_unit_templates(source, systemd)

    assert (systemd / "zvertbot.service").read_text(encoding="utf-8") == (
        f"WorkingDirectory={UPDATER.ROOT}\n"
        f"ExecStart={UPDATER.ROOT}/.venv/bin/python main.py\n"
    )
    assert (systemd / "zvertbot-backup.service").read_text(encoding="utf-8") == (
        f"WorkingDirectory={UPDATER.ROOT}\n"
        f"ExecStart=/bin/bash {UPDATER.ROOT}/scripts/backup-to-yandex.sh\n"
    )
    assert (systemd / "zvertbot-backup.timer").read_text(encoding="utf-8") == (
        "[Timer]\nOnCalendar=*-*-* 00/8:00:00\n"
    )
    assert not (systemd / "xray-traffic.service").exists()
    assert (systemd / "masked.service").is_symlink()
    assert backups[systemd / "zvertbot-backup.service"] == b"old unit\n"
    assert backups[systemd / "zvertbot-backup.timer"] == b"old timer\n"

    errors = UPDATER.restore_systemd_unit_templates(backups)
    assert errors == []
    assert (
        (systemd / "zvertbot-backup.service").read_text(encoding="utf-8")
        == "old unit\n"
    )
    assert (
        (systemd / "zvertbot-backup.timer").read_text(encoding="utf-8")
        == "old timer\n"
    )
    assert not (systemd / "zvertbot.service").exists()


def test_systemd_template_with_unresolved_placeholder_is_rejected_and_rolled_back(
    tmp_path, monkeypatch
):
    source = tmp_path / "release"
    optional = source / "deploy/botinstaller/systemd/optional"
    optional.mkdir(parents=True)
    systemd = tmp_path / "etc/systemd/system"
    systemd.mkdir(parents=True)
    monkeypatch.setattr(UPDATER, "ROOT", tmp_path / "srv" / "zvertbot")

    (optional / "a-existing.service").write_text(
        "WorkingDirectory={{INSTALL_DIR}}\n", encoding="utf-8"
    )
    (optional / "zvertbot-backup.service").write_text(
        "WorkingDirectory={{UNKNOWN}}\n", encoding="utf-8"
    )
    existing = systemd / "a-existing.service"
    existing.write_text("previous valid unit\n", encoding="utf-8")
    destination = systemd / "zvertbot-backup.service"
    destination.write_text("previous backup unit\n", encoding="utf-8")

    with pytest.raises(RuntimeError, match="Неразрешённый шаблонный параметр"):
        UPDATER.install_systemd_unit_templates(source, systemd)

    assert existing.read_text(encoding="utf-8") == "previous valid unit\n"
    assert destination.read_text(encoding="utf-8") == "previous backup unit\n"


def test_ci_disables_shared_pip_cache_for_pull_request_dependencies():
    root = Path(__file__).parents[1]
    workflow = (root / ".github" / "workflows" / "ci.yml").read_text(
        encoding="utf-8"
    )
    assert "cache: pip" not in workflow
    assert 'PIP_NO_CACHE_DIR: "1"' in workflow
    assert "persist-credentials: false" in workflow
    assert "github.event_name != 'workflow_dispatch'" in workflow
    assert "github.ref == 'refs/heads/main'" in workflow
    assert "github.event.pull_request.head.sha || github.sha" in workflow


def test_privileged_dependency_lock_workflow_does_not_persist_checkout_token():
    root = Path(__file__).parents[1]
    workflow = (
        root / ".github" / "workflows" / "dependency-lock-commit.yml"
    ).read_text(encoding="utf-8")
    assert "persist-credentials: false" in workflow
    assert "persist-credentials: true" not in workflow
    assert workflow.index("pip-compile") < workflow.index("GH_TOKEN:")
    assert 'PIP_NO_CACHE_DIR: "1"' in workflow


def test_enabled_systemd_units_includes_failed_but_enabled_timer(monkeypatch):
    results = {
        "zvertbot-backup.timer": 0,
        "geoip-collect.timer": 1,
    }

    def fake_run(command, **kwargs):
        class Result:
            returncode = results[command[-1]]

        return Result()

    monkeypatch.setattr(UPDATER.subprocess, "run", fake_run)

    assert UPDATER.get_enabled_systemd_units(
        ("zvertbot-backup.timer", "geoip-collect.timer")
    ) == ["zvertbot-backup.timer"]


def test_updater_renders_backup_units_when_timer_exists_but_service_is_missing(
    tmp_path, monkeypatch
):
    source = tmp_path / "release"
    optional = source / "deploy/botinstaller/systemd/optional"
    optional.mkdir(parents=True)
    systemd = tmp_path / "etc/systemd/system"
    systemd.mkdir(parents=True)
    monkeypatch.setattr(UPDATER, "ROOT", tmp_path / "srv" / "zvertbot")

    (optional / "zvertbot-backup.service").write_text(
        "WorkingDirectory={{INSTALL_DIR}}\n"
        "ExecStart=/bin/bash {{INSTALL_DIR}}/scripts/backup-to-yandex.sh\n",
        encoding="utf-8",
    )
    (optional / "zvertbot-backup.timer").write_text(
        "[Timer]\nOnCalendar=*-*-* 00/8:00:00\n",
        encoding="utf-8",
    )
    (systemd / "zvertbot-backup.timer").write_text(
        "[Timer]\nOnCalendar=*-*-* 00/8:00:00\n",
        encoding="utf-8",
    )

    UPDATER.install_systemd_unit_templates(source, systemd)

    service = (systemd / "zvertbot-backup.service").read_text(encoding="utf-8")
    assert f"WorkingDirectory={UPDATER.ROOT}" in service
    assert "{{INSTALL_DIR}}" not in service
    assert "/bin/bash" in service
