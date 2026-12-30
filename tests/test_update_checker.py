import json

import pytest

from services import update_checker


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("1.5.9", (1, 5, 9)),
        ("v1.5.10", (1, 5, 10)),
        ("1.5.9.1", (1, 5, 9, 1)),
    ],
)
def test_parse_version(value, expected):
    assert update_checker.parse_version(value) == expected


def test_update_check_interval_is_eight_hours():
    assert update_checker.CHECK_INTERVAL == 8 * 60 * 60


@pytest.mark.parametrize("value", ["", "latest", "v1.5", "1.5.9-beta", "1.5.x"])
def test_parse_version_rejects_invalid_values(value):
    with pytest.raises(ValueError):
        update_checker.parse_version(value)


def prepare_checker(monkeypatch, tmp_path):
    state_file = tmp_path / "data" / "update_state.json"
    monkeypatch.setattr(update_checker, "STATE_FILE", state_file)
    monkeypatch.setattr(update_checker, "BOT_VERSION", "1.5.9")
    return state_file


def mock_release(monkeypatch, release):
    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return release

    monkeypatch.setattr(update_checker.requests, "get", lambda *a, **kw: Response())


def test_check_for_updates_detects_new_release(monkeypatch, tmp_path):
    state_file = prepare_checker(monkeypatch, tmp_path)
    mock_release(
        monkeypatch,
        {
            "tag_name": "v1.5.10",
            "html_url": "https://github.com/Zver5/ZverTBot/releases/tag/v1.5.10",
            "published_at": "2026-11-28T12:00:00Z",
            "body": "## Исправления\\n- Улучшена работа AWG",
            "draft": False,
            "prerelease": False,
        },
    )

    state = update_checker.check_for_updates()

    assert state["installed_version"] == "1.5.9"
    assert state["available_version"] == "1.5.10"
    assert state["release_url"].endswith("/v1.5.10")
    assert state["release_notes"] == "## Исправления\\n- Улучшена работа AWG"
    assert state["last_checked"]
    assert json.loads(state_file.read_text()) == state


def test_check_for_updates_returns_no_update_for_same_version(monkeypatch, tmp_path):
    prepare_checker(monkeypatch, tmp_path)
    mock_release(
        monkeypatch,
        {
            "tag_name": "v1.5.9",
            "html_url": "https://example.com/release",
            "draft": False,
            "prerelease": False,
        },
    )

    state = update_checker.check_for_updates()

    assert state["available_version"] is None
    assert state["release_url"] is None


def test_check_for_updates_preserves_state_on_api_error(monkeypatch, tmp_path):
    state_file = prepare_checker(monkeypatch, tmp_path)
    previous = {
        "installed_version": "1.5.9",
        "available_version": "1.5.10",
        "release_url": "https://example.com/release",
        "published_at": "2026-11-28T12:00:00Z",
        "last_checked": "2026-11-28T12:00:00+03:00",
    }
    state_file.parent.mkdir(parents=True)
    state_file.write_text(json.dumps(previous))

    def fail_request(*args, **kwargs):
        raise update_checker.requests.RequestException("network unavailable")

    monkeypatch.setattr(update_checker.requests, "get", fail_request)

    assert update_checker.check_for_updates() == previous
    assert json.loads(state_file.read_text()) == previous


@pytest.mark.parametrize(
    "release",
    [
        {"tag_name": "v1.6.0", "draft": True, "prerelease": False},
        {"tag_name": "v1.6.0", "draft": False, "prerelease": True},
    ],
)
def test_check_for_updates_rejects_draft_and_prerelease(monkeypatch, tmp_path, release):
    state_file = prepare_checker(monkeypatch, tmp_path)
    mock_release(monkeypatch, release)

    state = update_checker.check_for_updates()

    assert state["available_version"] is None
    assert not state_file.exists()


def test_get_update_info_ignores_cache_from_previous_version(monkeypatch, tmp_path):
    state_file = tmp_path / "update_check_state.json"
    monkeypatch.setattr(update_checker, "STATE_FILE", state_file)
    monkeypatch.setattr(update_checker, "BOT_VERSION", "1.6.0")

    state_file.write_text(
        json.dumps(
            {
                "installed_version": "1.5.9",
                "available_version": "1.6.0",
                "release_url": "https://github.com/Zver5/ZverTBot/releases/tag/v1.6.0",
                "published_at": None,
                "last_checked": "2026-11-28T12:00:00+03:00",
            }
        ),
        encoding="utf-8",
    )

    info = update_checker.get_update_info()

    assert info["installed_version"] == "1.6.0"
    assert info["available_version"] is None
    assert info["release_url"] is None



def test_stop_update_checker_sets_event_and_joins_worker(monkeypatch):
    from unittest.mock import Mock

    thread = Mock()
    thread.is_alive.return_value = False
    monkeypatch.setattr(update_checker, "_thread", thread)
    update_checker._stop_event.clear()

    assert update_checker.stop_update_checker(timeout=0.5) is True

    assert update_checker._stop_event.is_set()
    thread.join.assert_called_once_with(timeout=0.5)
    assert update_checker._thread is None


def test_stop_update_checker_returns_true_without_worker(monkeypatch):
    monkeypatch.setattr(update_checker, "_thread", None)
    update_checker._stop_event.clear()

    assert update_checker.stop_update_checker() is True
    assert update_checker._stop_event.is_set()


def test_stop_update_checker_reports_join_timeout(monkeypatch):
    from unittest.mock import Mock

    thread = Mock()
    thread.is_alive.return_value = True
    monkeypatch.setattr(update_checker, "_thread", thread)
    update_checker._stop_event.clear()

    assert update_checker.stop_update_checker(timeout=0) is False

    assert update_checker._stop_event.is_set()
    thread.join.assert_called_once_with(timeout=0.0)
    assert update_checker._thread is thread



def test_main_stops_update_checker_from_shutdown_finally():
    import ast
    from pathlib import Path

    tree = ast.parse(Path("main.py").read_text(encoding="utf-8"))
    polling_try = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Try)
        and any(
            isinstance(child, ast.Call)
            and isinstance(child.func, ast.Attribute)
            and child.func.attr == "infinity_polling"
            for child in ast.walk(node)
        )
    )

    assert any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "stop_update_checker"
        for node in ast.walk(ast.Module(body=polling_try.finalbody, type_ignores=[]))
    )

def test_check_for_updates_calls_injected_callback_after_persisting_state(
    monkeypatch, tmp_path
):
    state_file = prepare_checker(monkeypatch, tmp_path)
    mock_release(
        monkeypatch,
        {
            "tag_name": "v1.5.10",
            "html_url": "https://example.com/v1.5.10",
            "draft": False,
            "prerelease": False,
        },
    )
    observed = []

    def on_state_changed(state):
        observed.append((state, json.loads(state_file.read_text(encoding="utf-8"))))

    result = update_checker.check_for_updates(on_state_changed=on_state_changed)

    assert observed == [(result, result)]


def test_update_callback_failure_does_not_discard_saved_release_state(
    monkeypatch, tmp_path
):
    state_file = prepare_checker(monkeypatch, tmp_path)
    mock_release(
        monkeypatch,
        {
            "tag_name": "v1.5.10",
            "html_url": "https://example.com/v1.5.10",
            "draft": False,
            "prerelease": False,
        },
    )

    def broken_callback(_state):
        raise RuntimeError("UI is unavailable")

    result = update_checker.check_for_updates(on_state_changed=broken_callback)

    assert result["available_version"] == "1.5.10"
    assert json.loads(state_file.read_text(encoding="utf-8")) == result


def test_start_update_checker_injects_callback_into_worker(monkeypatch):
    def callback(_state):
        return None

    created = {}

    class FakeThread:
        def __init__(self, **kwargs):
            created.update(kwargs)

        def start(self):
            created["started"] = True

        def is_alive(self):
            return True

    monkeypatch.setattr(update_checker.threading, "Thread", FakeThread)
    monkeypatch.setattr(update_checker, "_thread", None)
    update_checker._stop_event.clear()

    update_checker.start_update_checker(on_state_changed=callback)

    assert created["target"] is update_checker._checker_loop
    assert created["args"] == (callback,)
    assert created["started"] is True
    update_checker._stop_event.set()


def test_update_checker_has_no_telegram_or_handler_dependency():
    import ast
    from pathlib import Path

    tree = ast.parse(
        Path("services/update_checker.py").read_text(encoding="utf-8")
    )
    imported_modules = {
        node.module
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
    }
    imported_modules.update(
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    )

    assert "core.bot" not in imported_modules
    assert "handlers.admin.navigation" not in imported_modules
    assert not any(
        module and module.startswith("handlers.") for module in imported_modules
    )


def test_main_wires_update_checker_callback_from_composition_root():
    import ast
    from pathlib import Path

    tree = ast.parse(Path("main.py").read_text(encoding="utf-8"))
    start_call = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "start_update_checker"
    )

    callback = next(
        keyword.value
        for keyword in start_call.keywords
        if keyword.arg == "on_state_changed"
    )
    assert isinstance(callback, ast.Name)
    assert callback.id == "_refresh_update_menu"
