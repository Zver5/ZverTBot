from unittest.mock import Mock, patch

import handlers.client_delivery as delivery
from handlers.admin.clients import handle_qr_config_callback


def test_single_vless_inbound_sends_config_immediately():
    bot = Mock()
    with (
        patch.object(
            delivery,
            "xray_get_link",
            return_value="vless://alice@host:443",
        ),
        patch.object(
            delivery,
            "vless_inbound_label",
            return_value="VLESS · 443 · main",
        ),
    ):
        delivery.send_qr_or_conf(bot, 100, "alice", "vless", config_only=True)

    bot.send_message.assert_called_once()
    assert "vless://alice@host:443" in bot.send_message.call_args.args[1]
    assert bot.send_message.call_args.kwargs.get("reply_markup") is None


def test_multiple_vless_inbounds_show_two_column_selection():
    bot = Mock()
    links = "vless://alice@host:443\nvless://alice@host:2096"
    with (
        patch.object(delivery, "xray_get_link", return_value=links),
        patch.object(
            delivery,
            "vless_inbound_label",
            side_effect=["VLESS · 443 · MTS", "VLESS · 2096 · Beeline"],
        ),
    ):
        delivery.send_qr_or_conf(bot, 100, "alice", "vless", config_only=True)

    bot.send_message.assert_called_once()
    keyboard = bot.send_message.call_args.kwargs["reply_markup"]
    assert keyboard.row_width == 2
    callback_data = [
        button.callback_data
        for row in keyboard.keyboard
        for button in row
    ]
    assert "conf:vless:alice*443" in callback_data
    assert "conf:vless:alice*2096" in callback_data
    assert "conf:vless:alice*all" in callback_data


def test_selected_vless_inbound_sends_only_selected_link():
    bot = Mock()
    call = Mock()
    with (
        patch(
            "handlers.admin.clients.xray_get_link_for_port",
            return_value="vless://alice@host:2096",
        ),
        patch(
            "handlers.admin.clients.vless_inbound_label",
            return_value="VLESS · 2096 · Beeline",
        ),
    ):
        result = handle_qr_config_callback(
            bot,
            100,
            call,
            "conf:vless:alice*2096",
        )

    assert result.text == "📄 Отправлена конфигурация 2096"
    bot.send_message.assert_called_once()
    assert "vless://alice@host:2096" in bot.send_message.call_args.args[1]
