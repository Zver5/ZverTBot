import importlib.util
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "update_from_release",
    Path(__file__).parents[1] / "scripts" / "update_from_release.py",
)
UPDATER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(UPDATER)


def test_verify_archive_checksum_accepts_matching_hash(tmp_path):
    import hashlib

    archive = tmp_path / "ZverTBot-deploy-1.6.2.tar.gz"
    archive.write_bytes(b"release archive")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    checksum_file = tmp_path / "SHA256SUMS"
    checksum_file.write_text(
        f"{digest}  deploy/output/{archive.name}\\n",
        encoding="utf-8",
    )

    UPDATER.verify_archive_checksum(archive, checksum_file)


def test_verify_archive_checksum_rejects_tampered_archive(tmp_path):
    archive = tmp_path / "ZverTBot-deploy-1.6.2.tar.gz"
    archive.write_bytes(b"tampered archive")
    checksum_file = tmp_path / "SHA256SUMS"
    checksum_file.write_text(f"{'0' * 64}  {archive.name}\\n", encoding="utf-8")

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
    checksum_file.write_text(f"{'0' * 64}  another.tar.gz\\n", encoding="utf-8")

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

    json_bytes = __import__("json").dumps(release).encode()
    monkeypatch.setattr(UPDATER.urllib.request, "urlopen", lambda *a, **k: Response())

    release["assets"].append(
        {"name": "SHA256SUMS", "browser_download_url": "https://example/checksums"}
    )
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
    config = b'BOT_VERSION = "1.6.1"\\n'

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
    config = b'BOT_VERSION = "1.6.2"\\n'

    with tarfile.open(archive, "w:gz") as package:
        info = tarfile.TarInfo("ZverTBot/config/config.py")
        info.size = len(config)
        package.addfile(info, io.BytesIO(config))

        requirements = b"pytest==9.1.1 --hash=sha256:" + b"0" * 64 + b"\\n"
        info = tarfile.TarInfo("ZverTBot/requirements.lock")
        info.size = len(requirements)
        package.addfile(info, io.BytesIO(requirements))

    live_root = tmp_path / "live"
    (live_root / ".venv/bin").mkdir(parents=True)
    (live_root / ".venv/bin/pip").write_text("#!/bin/sh\\n")
    (live_root / "requirements.lock").write_text(
        "pytest==9.1.1 --hash=sha256:" + "0" * 64 + "\\n"
    )
    monkeypatch.setattr(UPDATER, "ROOT", live_root)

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

    assert len(commands) == 9
    assert commands[0][0] == "rsync"
    assert commands[1] == [
        str(live_root / ".venv/bin/python"),
        "-m",
        "pip",
        "install",
        "--require-hashes",
        "-r",
        str(live_root / "requirements.lock"),
    ]
    assert commands[2] == ["systemctl", "daemon-reload"]

    services = (
        "zvertbot.service",
        "stats-http.service",
        "zvertbot-vps-monitor.service",
    )
    for index, service in enumerate(services):
        assert commands[3 + index * 2] == ["systemctl", "restart", service]
        assert commands[4 + index * 2] == ["systemctl", "is-active", "--quiet", service]
