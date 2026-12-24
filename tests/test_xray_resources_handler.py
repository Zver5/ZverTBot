from types import SimpleNamespace

from handlers.admin import xray_resources


class FakeBot:
    def __init__(self):
        self.edits = []

    def edit_message_text(self, *args, **kwargs):
        self.edits.append((args, kwargs))


def _call():
    return SimpleNamespace(message=SimpleNamespace(message_id=42))


def _config():
    return {
        "inbounds": [
            {
                "tag": "vless-main",
                "protocol": "vless",
                "port": 443,
                "settings": {"clients": []},
            },
            {
                "tag": "vless-backup",
                "protocol": "vless",
                "port": 8443,
                "settings": {"clients": []},
            },
        ],
        "outbounds": [
            {"tag": "direct", "protocol": "freedom"},
            {"tag": "proxy-main", "protocol": "freedom"},
            {"tag": "proxy-backup", "protocol": "freedom"},
        ],
        "routing": {
            "rules": [
                {
                    "type": "field",
                    "inboundTag": ["vless-main", "vless-backup"],
                    "outboundTag": "direct",
                },
                {"type": "field", "outboundTag": "proxy-main"},
                {"type": "field", "outboundTag": "proxy-backup"},
            ]
        },
    }


def _setup(monkeypatch):
    config = _config()
    bot = FakeBot()
    monkeypatch.setattr(xray_resources, "is_admin", lambda cid: True)
    monkeypatch.setattr(
        xray_resources.config_manager,
        "load_xray_config",
        lambda: config,
    )
    return bot, config


def test_resource_inventory_lists_server_inbounds_and_outbounds(monkeypatch):
    bot, _config_data = _setup(monkeypatch)

    result = xray_resources.show_xray_resources(
        bot, 100, _call(), "xray:resources"
    )

    text, kwargs = bot.edits[0]
    assert result.text is None
    assert "Inbound (2)" in text[0]
    assert "Outbound (3)" in text[0]
    callbacks = [
        button.callback_data
        for row in kwargs["reply_markup"].keyboard
        for button in row
    ]
    assert "xray:resource:view:inbound:vless-main" in callbacks
    assert "xray:resource:view:outbound:proxy-main" in callbacks


def test_outbound_delete_confirmation_shows_dependency_impact(monkeypatch):
    bot, _config_data = _setup(monkeypatch)

    result = xray_resources.request_xray_resource_delete(
        bot, 100, _call(), "xray:resource:delete:outbound:proxy-main"
    )

    text, kwargs = bot.edits[0]
    assert result.text is None
    assert "1 прямых routing rules" in text[0]
    assert "изменит маршрут" in text[0]
    callbacks = [
        button.callback_data
        for row in kwargs["reply_markup"].keyboard
        for button in row
    ]
    assert (
        "xray:resource:delete_confirm:outbound:proxy-main" in callbacks
    )


def test_inbound_api_dependency_blocks_delete_button(monkeypatch):
    bot, config = _setup(monkeypatch)
    config["api"] = {"tag": "vless-main", "services": ["HandlerService"]}

    result = xray_resources.show_xray_resource(
        bot, 100, _call(), "xray:resource:view:inbound:vless-main"
    )

    text, kwargs = bot.edits[0]
    assert result.text is None
    assert "Удаление заблокировано" in text[0]
    callbacks = [
        button.callback_data
        for row in kwargs["reply_markup"].keyboard
        for button in row
    ]
    assert not any("resource:delete:" in callback for callback in callbacks)


def test_confirm_removal_calls_server_wide_manager(monkeypatch):
    bot, _config_data = _setup(monkeypatch)
    calls = []
    monkeypatch.setattr(
        xray_resources,
        "remove_outbound",
        lambda tag: calls.append(tag) or {"backup": "/backup/config.json"},
    )

    result = xray_resources.confirm_xray_resource_delete(
        bot,
        100,
        _call(),
        "xray:resource:delete_confirm:outbound:proxy-main",
    )

    assert calls == ["proxy-main"]
    assert result.text is None
    assert "удалён" in bot.edits[0][0][0]
