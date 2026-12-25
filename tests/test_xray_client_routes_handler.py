from types import SimpleNamespace

from handlers.admin import xray_client_routes as handler


class FakeBot:
    def __init__(self):
        self.edits = []

    def edit_message_text(self, *args, **kwargs):
        self.edits.append((args, kwargs))


def _call():
    return SimpleNamespace(message=SimpleNamespace(message_id=42))


def _config():
    return {
        "inbounds": [{
            "tag": "vless-in",
            "protocol": "vless",
            "port": 443,
            "settings": {
                "clients": [
                    {"id": "alice-id", "email": "alice"},
                    {"id": "bob-id", "email": "bob"},
                ]
            },
        }],
        "outbounds": [
            {"tag": "direct", "protocol": "freedom"},
            {"tag": "proxy-eu", "protocol": "socks"},
            {"tag": "block", "protocol": "blackhole"},
        ],
        "routing": {"rules": [
            {"type": "field", "inboundTag": ["vless-in"],
             "user": ["alice"], "outboundTag": "proxy-eu"}
        ]},
    }


def test_route_list_explains_individual_and_default_routes(monkeypatch):
    bot = FakeBot()
    config = _config()
    monkeypatch.setattr(handler, "is_admin", lambda _cid: True)
    monkeypatch.setattr(handler.config_manager, "load_xray_config", lambda: config)

    result = handler.show_client_routes(bot, 100, _call())

    rendered = bot.edits[-1][0][0]
    assert result.text is None
    assert "alice" in rendered
    assert "SOCKS · proxy-eu" in rendered
    assert "bob" in rendered
    assert "выход по умолчанию" in rendered
    assert "Напрямую через этот сервер" in rendered


def test_client_route_screen_offers_only_real_external_destinations(monkeypatch):
    bot = FakeBot()
    config = _config()
    monkeypatch.setattr(handler, "is_admin", lambda _cid: True)
    monkeypatch.setattr(handler.config_manager, "load_xray_config", lambda: config)

    handler.show_client_routes(bot, 100, _call())
    token = next(
        token for token, value in handler._TOKENS[100].items()
        if value == ("view", "bob")
    )
    result = handler.show_client_route(
        bot, 100, _call(), handler.VIEW_PREFIX + token
    )

    labels = [
        button.text
        for row in bot.edits[-1][1]["reply_markup"].keyboard
        for button in row
    ]
    assert result.text is None
    assert any("Напрямую" in label for label in labels)
    assert any("proxy-eu" in label for label in labels)\n    assert any("Напрямую" in label for label in labels)
    assert not any("Блокировка" in label for label in labels)


def test_setting_client_route_uses_transactional_service(monkeypatch):
    bot = FakeBot()
    config = _config()
    calls = []
    monkeypatch.setattr(handler, "is_admin", lambda _cid: True)
    monkeypatch.setattr(handler.config_manager, "load_xray_config", lambda: config)
    monkeypatch.setattr(
        handler, "apply_client_outbound_route",
        lambda tag, name, enabled: calls.append((tag, name, enabled))
        or {"changed": True},
    )

    handler.show_client_routes(bot, 100, _call())
    view_token = next(
        token for token, value in handler._TOKENS[100].items()
        if value == ("view", "bob")
    )
    handler.show_client_route(
        bot, 100, _call(), handler.VIEW_PREFIX + view_token
    )
    set_token = next(
        token for token, value in handler._TOKENS[100].items()
        if value == ("set", "bob", "proxy-eu", True)
    )

    result = handler.set_client_route(
        bot, 100, _call(), handler.SET_PREFIX + set_token
    )

    assert result.text is None
    assert calls == [("proxy-eu", "bob", True)]
    assert "назначен маршрут" in bot.edits[-1][0][0]
