"""Тесты административного callback запуска обновления."""

import subprocess
from unittest.mock import Mock

import pytest

from handlers.admin import update


@pytest.fixture
def bot():
    return Mock()


@pytest.fixture
def call():
    obj = Mock()
    obj.id = "callback-123"
    obj.message.message_id = 456
    return obj


@pytest.fixture(autouse=True)
def isolate_handler(monkeypatch):
    monkeypatch.setattr(
        update,
        "get_update_info",
        lambda: {
            "installed_version": "1.6.1",
            "available_version": "1.6.2",
        },
    )
    monkeypatch.setattr(update, "_safe_edit", Mock(return_value=True))


def test_confirm_launches_systemd_update(bot, call, monkeypatch):
    calls = []

    def fake_run(command, **kwargs):
        calls.append(command)
        if command[0] == "systemctl":
            return subprocess.CompletedProcess(command, 3)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(update.subprocess, "run", fake_run)

    assert update.handle_update_confirm_callback(bot, 111, call, "update:confirm")

    assert len(calls) == 2
    assert calls[0][:3] == ["systemctl", "is-active", "--quiet"]
    assert calls[1][:3] == [
        "systemd-run",
        "--unit=zvertbot-update",
        "--no-block",
    ]
    assert calls[1][-6:] == [
        "--version",
        "1.6.2",
        "--chat-id",
        "111",
        "--message-id",
        "456",
    ]
    bot.answer_callback_query.assert_called_once_with(
        call.id,
        "Задача обновления запущена.",
    )


def test_confirm_rejects_when_no_update(bot, call, monkeypatch):
    monkeypatch.setattr(
        update,
        "get_update_info",
        lambda: {
            "installed_version": "1.6.1",
            "available_version": None,
        },
    )
    run = Mock()
    monkeypatch.setattr(update.subprocess, "run", run)

    update.handle_update_confirm_callback(bot, 111, call, "update:confirm")

    run.assert_not_called()
    assert bot.answer_callback_query.call_args.kwargs["show_alert"] is True


def test_confirm_rejects_when_update_already_active(bot, call, monkeypatch):
    run = Mock(return_value=subprocess.CompletedProcess(["systemctl"], 0))
    monkeypatch.setattr(update.subprocess, "run", run)

    update.handle_update_confirm_callback(bot, 111, call, "update:confirm")

    run.assert_called_once()
    assert run.call_args.args[0][0] == "systemctl"
    assert bot.answer_callback_query.call_args.args[1] == (
        "Обновление уже выполняется."
    )


@pytest.mark.parametrize(
    "error",
    [
        OSError("systemctl недоступен"),
        subprocess.TimeoutExpired("systemctl", 10),
    ],
)
def test_confirm_refuses_launch_when_status_check_fails(
    bot,
    call,
    monkeypatch,
    error,
):
    run = Mock(side_effect=error)
    monkeypatch.setattr(update.subprocess, "run", run)

    update.handle_update_confirm_callback(bot, 111, call, "update:confirm")

    run.assert_called_once()
    assert run.call_args.args[0][0] == "systemctl"
    assert bot.answer_callback_query.call_args.kwargs["show_alert"] is True
    assert "Не удалось проверить состояние" in (update._safe_edit.call_args.args[3])


def test_confirm_reports_systemd_run_failure(bot, call, monkeypatch):
    def fake_run(command, **kwargs):
        if command[0] == "systemctl":
            return subprocess.CompletedProcess(command, 3)
        raise subprocess.CalledProcessError(
            1,
            command,
            stderr="systemd-run failed",
        )

    monkeypatch.setattr(update.subprocess, "run", fake_run)

    update.handle_update_confirm_callback(bot, 111, call, "update:confirm")

    assert bot.answer_callback_query.call_args.kwargs["show_alert"] is True
    assert "systemd-run failed" in update._safe_edit.call_args.args[3]


def test_confirm_handles_release_checker_exception(bot, call, monkeypatch):
    def fail():
        raise RuntimeError("GitHub unavailable")

    monkeypatch.setattr(update, "get_update_info", fail)
    run = Mock()
    monkeypatch.setattr(update.subprocess, "run", run)

    update.handle_update_confirm_callback(bot, 111, call, "update:confirm")

    run.assert_not_called()
    bot.answer_callback_query.assert_called_once()
    assert bot.answer_callback_query.call_args.kwargs["show_alert"] is True
    assert "Не удалось получить информацию" in update._safe_edit.call_args.args[3]


def test_render_update_screen_shows_release_notes(bot, monkeypatch):
    monkeypatch.setattr(
        update,
        "get_update_info",
        lambda: {
            "installed_version": "1.6.4",
            "available_version": "1.6.5",
            "release_notes": (
                "## Исправления\n- Улучшена работа AWG\n- Исправлена_ошибка"
            ),
        },
    )

    update.render_update_screen(bot, 111, 456)

    text = update._safe_edit.call_args.args[3]
    assert "Что нового" in text
    assert "Улучшена работа AWG" in text
    assert r"Исправлена\_ошибка" in text
    assert "Нажмите кнопку ниже" in text


def test_render_update_screen_handles_empty_release_notes(bot, monkeypatch):
    monkeypatch.setattr(
        update,
        "get_update_info",
        lambda: {
            "installed_version": "1.6.4",
            "available_version": "1.6.5",
            "release_notes": None,
        },
    )

    update.render_update_screen(bot, 111, 456)

    text = update._safe_edit.call_args.args[3]
    assert "Описание релиза не указано." in text



def test_update_handler_paths_follow_configured_project_root():
    from config.paths import PROJECT_ROOT

    assert update.ROOT == PROJECT_ROOT
    assert update.UPDATER == str(PROJECT_ROOT / "scripts" / "update_from_release.py")
    assert update.PYTHON == str(PROJECT_ROOT / ".venv" / "bin" / "python")
