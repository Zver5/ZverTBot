"""
Тесты для handlers/admin/navigation.py
Проверяет навигационные callback'и: hide, manage_menu, back_*
"""

from unittest.mock import Mock, patch

import pytest

from core.callback_response import CallbackResponse
from core.navigation import navigation
from handlers.admin.navigation import (
    _safe_edit,
    handle_navigation_callback,
    refresh_admin_main_menu_keyboards,
    render_navigation_screen,
)


@pytest.fixture
def mock_bot():
    """Фикстура: мок бота"""
    bot = Mock()
    bot.edit_message_text = Mock()
    bot.send_message = Mock()
    bot.answer_callback_query = Mock()
    bot.clear_step_handler_by_chat_id = Mock()
    return bot


@pytest.fixture
def mock_call():
    """Фикстура: мок callback query"""
    call = Mock()
    call.id = "12345"
    call.message = Mock()
    call.message.message_id = 67890
    call.message.chat.id = 111222
    return call


class TestHandleNavigationCallback:
    """Тесты для handle_navigation_callback"""

    def setup_method(self):
        navigation.clear(111222)

    def test_manage_menu_returns_true(self, mock_bot, mock_call):
        """Тест: data='manage_menu' возвращает True"""
        result = handle_navigation_callback(mock_bot, 111222, mock_call, "nav:manage")
        assert result is True

    def test_manage_menu_calls_edit_message(self, mock_bot, mock_call):
        """Тест: data='manage_menu' вызывает edit_message_text"""
        handle_navigation_callback(mock_bot, 111222, mock_call, "nav:manage")
        mock_bot.edit_message_text.assert_called_once()

    def test_manage_menu_does_not_answer_callback_directly(self, mock_bot, mock_call):
        """Тест: навигация не отвечает callback напрямую"""
        handle_navigation_callback(mock_bot, 111222, mock_call, "nav:manage")
        mock_bot.answer_callback_query.assert_not_called()

    def test_nav_back_returns_true(self, mock_bot, mock_call):
        """Тест: data='nav:back' возвращает предыдущий экран"""
        navigation.start(111222, "main")
        navigation.go(111222, "manage_menu")

        result = handle_navigation_callback(
            mock_bot,
            111222,
            mock_call,
            "nav:back",
        )

        assert result is True
        assert navigation.current(111222) == "main"

    def test_nav_back_handles_input_context(self, mock_bot, mock_call):
        """Тест: data='nav:back' очищает context и возвращает назад"""
        navigation.start(111222, "main")
        navigation.go(111222, "network_menu")

        result = handle_navigation_callback(
            mock_bot,
            111222,
            mock_call,
            "nav:back",
        )

        assert result is True
        assert navigation.current(111222) == "main"
        mock_bot.clear_step_handler_by_chat_id.assert_called_with(111222)

    @pytest.mark.parametrize(
        "callback_data,screen_id",
        [
            ("nav:create", "create_menu"),
            ("nav:manage", "manage_menu"),
            ("nav:system", "system_menu"),
            ("system_services", "system_services"),
            ("system_service:bot", "system_service_bot"),
            ("system_service:awg", "system_service_awg"),
            ("system_service:xray", "system_service_xray"),
            ("system_service:hysteria", "system_service_hysteria"),
            ("system_service:stats_http", "system_service_stats_http"),
            ("system_service:vps_monitor", "system_service_vps_monitor"),
            ("nav:system", "system_menu"),
            ("nav:network", "network_menu"),
            ("nav:analytics", "analytics_menu"),
            ("nav:backups", "backups_menu"),
            ("nav:ai_logs", "ai_logs_menu"),
        ],
    )
    def test_static_navigation_callback_returns_true(
        self,
        mock_bot,
        mock_call,
        callback_data,
        screen_id,
    ):
        """Тест: nav:* navigation callback обрабатывается единым handler."""
        navigation.start(111222, "main")

        with patch(
            "handlers.admin.navigation.get_llm_configuration_error",
            return_value=None,
        ):
            result = handle_navigation_callback(
                mock_bot,
                111222,
                mock_call,
                callback_data,
            )

        assert result is True
        assert navigation.current(111222) == screen_id

    @patch(
        "handlers.admin.navigation.get_installed_protocols",
        return_value=["awg"],
    )
    def test_uninstalled_protocol_callback_is_rejected(
        self,
        mock_installed,
        mock_bot,
        mock_call,
    ):
        navigation.start(111222, "clients_manage_menu")

        response = handle_navigation_callback(
            mock_bot,
            111222,
            mock_call,
            "nav:clients_vless",
        )

        assert isinstance(response, CallbackResponse)
        assert response.text == "❌ Xray не установлен."
        assert response.show_alert is True
        assert navigation.current(111222) == "clients_manage_menu"
        mock_bot.edit_message_text.assert_not_called()

    def test_ai_diagnostics_rejects_missing_provider_configuration(
        self, mock_bot, mock_call, monkeypatch
    ):
        from handlers.admin import navigation as navigation_handler

        monkeypatch.setattr(
            navigation_handler,
            "get_llm_configuration_error",
            lambda: (
                "⚠️ AI-провайдер не настроен. Не указано: провайдер, API-токен. "
                "Провайдер: не указан. Модель: не указана. "
                "Настройте LLM_PROVIDER и LLM_API_KEY в .env."
            ),
        )

        navigation.start(111222, "manage_menu")
        response = handle_navigation_callback(
            mock_bot,
            111222,
            mock_call,
            "nav:ai_logs",
        )

        assert isinstance(response, CallbackResponse)
        assert response.show_alert is True
        assert "LLM_API_KEY" in response.text
        assert navigation.current(111222) == "manage_menu"
        mock_bot.edit_message_text.assert_not_called()

    def test_ai_diagnostics_opens_when_provider_is_configured(
        self, mock_bot, mock_call, monkeypatch
    ):
        from handlers.admin import navigation as navigation_handler

        monkeypatch.setattr(
            navigation_handler,
            "get_llm_configuration_error",
            lambda: None,
        )
        monkeypatch.setattr(
            navigation_handler,
            "render_navigation_screen",
            lambda *args: True,
        )

        result = handle_navigation_callback(
            mock_bot,
            111222,
            mock_call,
            "nav:ai_logs",
        )

        assert result is True
        assert navigation.current(111222) == "ai_logs_menu"

    def test_unknown_data_returns_false(self, mock_bot, mock_call):
        """Тест: неизвестный data возвращает False"""
        result = handle_navigation_callback(
            mock_bot, 111222, mock_call, "unknown_action"
        )
        assert result is False


def test_safe_edit_returns_true_when_message_not_modified(mock_bot):
    mock_bot.edit_message_text.side_effect = RuntimeError("message is not modified")

    assert (
        _safe_edit(
            mock_bot,
            111222,
            67890,
            "text",
            "KB",
        )
        is True
    )

    mock_bot.send_message.assert_not_called()


def test_safe_edit_fallback_updates_stored_message_id(mock_bot, monkeypatch):
    from core.state import LAST_MAIN_MENU_MSGS

    monkeypatch.setitem(LAST_MAIN_MENU_MSGS, 111222, 67890)
    monkeypatch.setitem(LAST_MAIN_MENU_MSGS, 222333, 67890)
    mock_bot.edit_message_text.side_effect = RuntimeError("message to edit not found")
    mock_bot.send_message.return_value = Mock(message_id=555666)

    assert _safe_edit(mock_bot, 111222, 67890, "text", "KB") is True

    mock_bot.send_message.assert_called_once_with(
        chat_id=111222,
        text="text",
        parse_mode="Markdown",
        reply_markup="KB",
    )
    assert LAST_MAIN_MENU_MSGS[111222] == 555666
    assert LAST_MAIN_MENU_MSGS[222333] == 67890


def test_safe_edit_returns_false_when_fallback_has_no_message_id(mock_bot):
    mock_bot.edit_message_text.side_effect = RuntimeError("message to edit not found")
    mock_bot.send_message.return_value = None

    assert _safe_edit(mock_bot, 111222, 67890, "text", "KB") is False


def test_safe_edit_returns_false_when_fallback_send_fails(mock_bot):
    mock_bot.edit_message_text.side_effect = RuntimeError("message to edit not found")
    mock_bot.send_message.side_effect = RuntimeError("send failed")

    assert (
        _safe_edit(
            mock_bot,
            111222,
            67890,
            "text",
            "KB",
        )
        is False
    )


def test_safe_edit_returns_false_on_other_edit_error(mock_bot):
    mock_bot.edit_message_text.side_effect = RuntimeError("edit failed")

    assert (
        _safe_edit(
            mock_bot,
            111222,
            67890,
            "text",
            "KB",
        )
        is False
    )

    mock_bot.send_message.assert_not_called()


def test_render_navigation_screen_returns_true_on_success(mock_bot):
    with patch("handlers.admin.navigation.navigation.render") as render:
        assert (
            render_navigation_screen(
                mock_bot,
                111222,
                67890,
                "manage_menu",
            )
            is True
        )

    render.assert_called_once_with(
        "manage_menu",
        mock_bot,
        111222,
        67890,
    )


def test_render_navigation_screen_returns_false_on_renderer_error(mock_bot):
    with (
        patch(
            "handlers.admin.navigation.navigation.render",
            side_effect=RuntimeError("render failed"),
        ),
        patch("handlers.admin.navigation.logger.exception") as exception,
    ):
        assert (
            render_navigation_screen(
                mock_bot,
                111222,
                67890,
                "manage_menu",
            )
            is False
        )

    exception.assert_called_once()


def test_screen_transition_clears_pending_input_context(
    mock_bot, mock_call, monkeypatch
):
    from core.state import INPUT_REQUEST_MSGS

    monkeypatch.setitem(INPUT_REQUEST_MSGS, 111222, 55555)
    delete_message = Mock()
    monkeypatch.setattr(
        "handlers.admin.navigation.safe_delete",
        delete_message,
    )
    monkeypatch.setattr(
        "handlers.admin.navigation.render_navigation_screen",
        lambda *args: True,
    )
    navigation.start(111222, "main")

    result = handle_navigation_callback(
        mock_bot,
        111222,
        mock_call,
        "nav:manage",
    )

    assert result is True
    assert navigation.current(111222) == "manage_menu"
    mock_bot.clear_step_handler_by_chat_id.assert_called_once_with(111222)
    delete_message.assert_called_once_with(mock_bot, 111222, 55555)
    assert 111222 not in INPUT_REQUEST_MSGS


def test_nav_back_deletes_input_request_message(mock_bot, mock_call):
    from core.state import INPUT_REQUEST_MSGS

    INPUT_REQUEST_MSGS[111222] = 55555

    with (
        patch("handlers.admin.navigation.safe_delete") as mock_delete,
        patch(
            "handlers.admin.navigation.render_navigation_screen",
            return_value=True,
        ),
    ):
        navigation.start(111222, "main")
        navigation.go(111222, "manage_menu")

        result = handle_navigation_callback(
            mock_bot,
            111222,
            mock_call,
            "nav:back",
        )

    assert result is True
    mock_delete.assert_called_once_with(mock_bot, 111222, 55555)
    assert 111222 not in INPUT_REQUEST_MSGS


def test_nav_back_without_history_starts_admin_home(mock_bot, mock_call):
    with (
        patch("handlers.admin.navigation.navigation.back", return_value=None),
        patch(
            "handlers.admin.navigation.render_navigation_screen",
            return_value=True,
        ),
    ):
        result = handle_navigation_callback(
            mock_bot,
            111222,
            mock_call,
            "nav:back",
        )

    assert result is True
    from handlers.admin.navigation import ADMIN_HOME

    assert navigation.current(111222) == ADMIN_HOME


def test_nav_home_without_history_starts_admin_home(mock_bot, mock_call):
    with (
        patch("handlers.admin.navigation.navigation.home", return_value=None),
        patch(
            "handlers.admin.navigation.render_navigation_screen",
            return_value=True,
        ),
    ):
        result = handle_navigation_callback(
            mock_bot,
            111222,
            mock_call,
            "nav:home",
        )

    assert result is True
    from handlers.admin.navigation import ADMIN_HOME

    assert navigation.current(111222) == ADMIN_HOME


def test_refresh_admin_main_menu_keyboard(mock_bot, monkeypatch):
    from core.state import LAST_MAIN_MENU_MSGS
    from handlers.admin.navigation import ADMIN_HOME

    monkeypatch.setitem(LAST_MAIN_MENU_MSGS, 111222, 67890)
    navigation.start(111222, ADMIN_HOME)
    mock_bot.edit_message_reply_markup = Mock()

    result = refresh_admin_main_menu_keyboards(mock_bot)

    assert result == 1
    mock_bot.edit_message_reply_markup.assert_called_once()
    call_kwargs = mock_bot.edit_message_reply_markup.call_args.kwargs
    assert call_kwargs["chat_id"] == 111222
    assert call_kwargs["message_id"] == 67890


def test_refresh_admin_menu_skips_other_screens(mock_bot, monkeypatch):
    from core.state import LAST_MAIN_MENU_MSGS

    monkeypatch.setitem(LAST_MAIN_MENU_MSGS, 111222, 67890)
    navigation.start(111222, "manage_menu")
    mock_bot.edit_message_reply_markup = Mock()

    result = refresh_admin_main_menu_keyboards(mock_bot)

    assert result == 0
    mock_bot.edit_message_reply_markup.assert_not_called()
