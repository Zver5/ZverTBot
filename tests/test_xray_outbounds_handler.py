from types import SimpleNamespace

from handlers.admin import xray_resources


class FakeBot:
    def __init__(self):
        self.edits = []

    def edit_message_text(self, *args, **kwargs):
        self.edits.append((args, kwargs))


def test_outbound_inventory_exposes_view_and_create_actions(monkeypatch):
    config = {
        "inbounds": [],
        "outbounds": [
            {"tag": "direct", "protocol": "freedom", "settings": {}},
            {"tag": "proxy-eu", "protocol": "socks", "settings": {}},
        ],
        "routing": {"rules": [], "balancers": []},
    }
    monkeypatch.setattr(xray_resources, "is_admin", lambda _cid: True)
    monkeypatch.setattr(
        xray_resources.config_manager, "load_xray_config", lambda: config
    )
    monkeypatch.setattr(
        xray_resources, "_cascade_display_names", lambda _items: {}
    )
    bot = FakeBot()
    call = SimpleNamespace(message=SimpleNamespace(message_id=42))

    result = xray_resources.show_xray_outbounds(
        bot, 7, call, "xray:outbounds"
    )

    assert result.text is None
    text = bot.edits[-1][0][0]
    assert "Исходящие подключения (2)" in text
    buttons = [
        button
        for row in bot.edits[-1][1]["reply_markup"].keyboard
        for button in row
    ]
    callbacks = {button.callback_data for button in buttons}
    assert "xray:resource:add_outbound" in callbacks
    assert any(value.startswith("xray:resource:view:outbound:") for value in callbacks)
    assert all(len(row) <= 2 for row in bot.edits[-1][1]["reply_markup"].keyboard)