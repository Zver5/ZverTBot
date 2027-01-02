import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path


def get_archive_names(deploy_archive):
    with tarfile.open(deploy_archive) as tar:
        return tar.getnames()


def test_archive_has_no_secrets(deploy_archive):
    names = get_archive_names(deploy_archive)

    forbidden_names = [
        ".env",
        ".env.local",
        ".env.production",
        ".env.backup",
        "authorized_keys",
        "id_rsa",
        "id_ed25519",
    ]

    forbidden_suffixes = [
        ".pem",
        ".key",
        ".token",
    ]

    found = []

    for name in names:
        path = Path(name)
        filename = path.name

        if filename in forbidden_names:
            found.append(name)

        for suffix in forbidden_suffixes:
            if filename.endswith(suffix):
                found.append(name)

    assert not found, f"Possible secrets found in archive: {found}"


def test_archive_contains_required_deploy_parts(deploy_archive):
    names = get_archive_names(deploy_archive)

    required = [
        "deploy/botinstaller/install.sh",
        "deploy/botinstaller/packages.txt",
        "deploy/botinstaller/system_tuning.sh",
        "deploy/botinstaller/systemd/",
    ]

    missing = []

    for item in required:
        if not any(item in name for name in names):
            missing.append(item)

    assert not missing, f"Missing required deploy content: {missing}"


def test_release_archive_excludes_mutable_vpn_runtime_state(deploy_archive):
    names = get_archive_names(deploy_archive)
    runtime_paths = (
        "data/awg_users.json",
        "data/client_bindings.json",
        "data/tickets.json",
        "data/pending_bindings.json",
        "data/bot_history.json",
        "data/bot_stats.json",
        "data/awg_mutation_journal.json",
        "data/xray_mutation_journal.json",
        "data/hysteria_mutation_journal.json",
        "data/naiveproxy_mutation_journal.json",
        "data/client_delete_journal.json",
        "data/client_rename_journal.json",
        "data/awg_mutation_snapshots/",
        "data/xray_mutation_snapshots/",
        "data/hysteria_mutation_snapshots/",
        "data/naiveproxy_mutation_snapshots/",
        "hass/traffic/usage.json",
        "hass/traffic/archive.json",
        "hass/stats/stats.json",
        "hass/geo/geoip.json",
    )
    found = [
        name
        for name in names
        if any(runtime_path in name for runtime_path in runtime_paths)
    ]
    assert not found, f"Mutable runtime state must not be shipped in releases: {found}"

    required_code = (
        "data/storage.py",
        "data/traffic.py",
        "services/awg_mutation_journal.py",
        "services/xray_mutation_journal.py",
        "services/hysteria_mutation_journal.py",
        "services/naiveproxy_mutation_journal.py",
        "services/client_delete_journal.py",
        "services/client_rename_journal.py",
    )
    missing = [
        path
        for path in required_code
        if not any(name.endswith(path) for name in names)
    ]
    assert not missing, f"Release is missing runtime code: {missing}"


def test_archive_is_free_from_development_files(deploy_archive):
    names = get_archive_names(deploy_archive)

    forbidden = [
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        ".venv",
        ".git/",
        ".coverage",
    ]

    found = []

    for bad in forbidden:
        for name in names:
            if bad in name:
                found.append(name)

    assert not found, f"Development files found in archive: {found}"


def test_archive_contains_no_secret_values(deploy_archive):

    dangerous_patterns = [
        "-----BEGIN PRIVATE KEY-----",
        "-----BEGIN RSA PRIVATE KEY-----",
        "-----BEGIN OPENSSH PRIVATE KEY-----",
    ]

    import re

    telegram_token = re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{30,}\b")

    found = []

    with tarfile.open(deploy_archive) as tar:
        for member in tar.getmembers():
            if not member.isfile():
                continue

            # Сам тест содержит шаблоны приватных ключей.
            # Это не реальные секреты.
            if member.name == "ZverTBot/tests/test_deploy_security.py":
                continue

            # читаем только текстовые файлы
            try:
                data = tar.extractfile(member)
                if not data:
                    continue

                text = data.read().decode("utf-8", errors="ignore")

            except Exception:
                continue

            for pattern in dangerous_patterns:
                if pattern in text:
                    found.append(f"{member.name}: {pattern}")

            if telegram_token.search(text):
                found.append(f"{member.name}: Telegram token pattern")

    assert not found, f"Possible secret values found: {found}"



def test_builder_excludes_untracked_secret_files(tmp_path):
    source_root = Path(__file__).resolve().parents[1]
    copied_root = tmp_path / "source"

    def ignore(directory, names):
        ignored = {
            ".git",
            ".venv",
            ".ssh",
            "__pycache__",
            ".pytest_cache",
            ".ruff_cache",
            "htmlcov",
            "logs",
            "backup",
            "backups",
            "output",
        }
        relative_dir = Path(directory).relative_to(source_root)
        result = set()
        for name in names:
            if name in ignored or name.endswith(".pyc"):
                result.add(name)
                continue
            if name == ".env" or (
                name.startswith(".env.")
                and name != ".env.example"
            ):
                result.add(name)
                continue
            if name == "authorized_keys" or name.startswith(
                ("id_rsa", "id_ed25519")
            ):
                result.add(name)
                continue
            if name.endswith(
                (".pem", ".key", ".token", ".p12", ".pfx", ".keystore", ".log")
            ):
                result.add(name)
                continue
            if name.endswith(".json") and (
                relative_dir == Path("data")
                or relative_dir.parts[:1] == ("hass",)
            ):
                result.add(name)
        return result

    shutil.copytree(source_root, copied_root, ignore=ignore)

    venv_bin = copied_root / ".venv" / "bin"
    venv_bin.mkdir(parents=True)
    (venv_bin / "python").symlink_to(sys.executable)

    secret_files = {
        ".env.local": "BOT_TOKEN=not-a-real-token",
        "nested/.env.production": "API_KEY=not-a-real-key",
        ".ssh/authorized_keys": "ssh-ed25519 AAAA test",
        ".ssh/config": "Host internal\\n    IdentityFile ~/.ssh/id_ecdsa",
        ".ssh/id_ed25519": "not-a-real-private-key",
        ".ssh/id_ecdsa": "not-a-real-private-key",
        "config/private.pem": "not-a-real-private-key",
        "config/server.key": "not-a-real-private-key",
        "config/bot.token": "not-a-real-token",
        "config/client.p12": "not-a-real-keystore",
    }
    for relative, content in secret_files.items():
        path = copied_root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    output_dir = tmp_path / "output"
    build_dir = tmp_path / "build"
    env = os.environ.copy()
    env.update(
        {
            "OUTPUT_DIR": str(output_dir),
            "BUILD_DIR": str(build_dir),
        }
    )
    subprocess.run(
        ["bash", str(copied_root / "deploy/build.sh")],
        cwd=copied_root,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    archives = list(output_dir.glob("ZverTBot-deploy-*.tar.gz"))
    assert len(archives) == 1
    with tarfile.open(archives[0], "r:gz") as archive:
        names = archive.getnames()

    leaked = [
        name
        for name in names
        if ".ssh" in Path(name).parts
        or any(
            marker in Path(name).name
            for marker in (
                ".env.local",
                ".env.production",
                "authorized_keys",
                "id_ed25519",
                "id_ecdsa",
                "private.pem",
                "server.key",
                "bot.token",
                "client.p12",
            )
        )
    ]
    assert leaked == []
