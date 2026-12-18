import os
import subprocess
from pathlib import Path

import pytest

import data.storage as storage
from handlers.navigation_registry import register_navigation_screens

# В тестах используем ту же единую startup-регистрацию screens, что и main.py.
register_navigation_screens()


@pytest.fixture(scope="session")
def deploy_archive(tmp_path_factory):
    """Build a fresh deployment archive in a temporary directory."""
    root = Path(__file__).resolve().parent.parent
    output_dir = tmp_path_factory.mktemp("deploy-output")
    build_dir = tmp_path_factory.mktemp("deploy-build")

    env = os.environ.copy()
    env["OUTPUT_DIR"] = str(output_dir)
    env["BUILD_DIR"] = str(build_dir)

    subprocess.run(
        ["bash", str(root / "deploy/build.sh")],
        cwd=root,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    archives = sorted(output_dir.glob("ZverTBot-deploy-*.tar.gz"))
    assert len(archives) == 1, (
        f"Expected exactly one deploy archive, found {len(archives)}"
    )

    return archives[0]


@pytest.fixture(autouse=True)
def isolate_bot_history(tmp_path, monkeypatch):
    original_history_path = Path(storage.BOT_HISTORY)
    test_history_path = tmp_path / "bot_history.json"

    original_load_json = storage._load_json
    original_save_json = storage._save_json

    def isolated_load_json(path, default):
        if Path(path) == original_history_path:
            path = str(test_history_path)
        return original_load_json(path, default)

    def isolated_save_json(path, data):
        if Path(path) == original_history_path:
            path = str(test_history_path)
        return original_save_json(path, data)

    monkeypatch.setattr(storage, "_load_json", isolated_load_json)
    monkeypatch.setattr(storage, "_save_json", isolated_save_json)


@pytest.fixture(autouse=True)
def isolate_client_delete_state(monkeypatch):
    """Изолирует состояние параллельного удаления клиентов между тестами."""
    from handlers.admin import clients

    monkeypatch.setattr(clients, "_DELETE_IN_PROGRESS", set())


@pytest.fixture(autouse=True)
def isolate_management_bot(monkeypatch):
    """Изолирует глобальный bot management от реального Telegram."""
    from unittest.mock import Mock

    from handlers.admin import management

    monkeypatch.setattr(management, "bot", Mock())
