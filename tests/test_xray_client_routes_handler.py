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
            {"tag": "proxy-eu", "protocol": "socks"},
            {"tag": "direct", "protocol": "freedom"},
            {"tag": "block", "protocol": "blackhole"},
        ],
        "routing": {"rules": [
            {"type": "field", "inboundTag": ["vless-in"],
             "user": ["alice"], "outboundTag": "proxy-eu"},
            {"type": "field", "inboundTag": ["vless-in"],
             "outboundTag": "direct"},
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
    assert "Базовый выход:" in rendered
    assert "включённые фильтры трафика" in rendered
    assert "Напрямую через этот сервер" in rendered
    buttons = [
        button.text
        for row in bot.edits[-1][1]["reply_markup"].keyboard
        for button in row
    ]
    assert "👤 alice" in buttons
    assert "👤 bob" in buttons
    assert not any(label.startswith("⚙️") for label in buttons)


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
    assert any("индивидуально: напрямую" in label.lower() for label in labels)
    assert any("proxy-eu" in label for label in labels)
    assert any("Напрямую" in label for label in labels)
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


def test_cascade_assigned_client_cannot_be_changed_from_generic_route_menu(
    monkeypatch,
):
    bot = FakeBot()
    config = _config()
    cascade_tag = "zvertbot-cascade-chain123"
    config["outbounds"].append({"tag": cascade_tag, "protocol": "vless"})
    config["routing"]["rules"] = [{
        "type": "field",
        "inboundTag": ["vless-in"],
        "user": ["bob"],
        "outboundTag": cascade_tag,
    }]
    monkeypatch.setattr(handler, "is_admin", lambda _cid: True)
    monkeypatch.setattr(handler.config_manager, "load_xray_config", lambda: config)

    handler.show_client_routes(bot, 100, _call())
    view_token = next(
        token for token, value in handler._TOKENS[100].items()
        if value == ("view", "bob")
    )
    handler.show_client_route(
        bot, 100, _call(), handler.VIEW_PREFIX + view_token
    )

    labels = [
        button.text
        for row in bot.edits[-1][1]["reply_markup"].keyboard
        for button in row
    ]
    assert "Изменяйте его в разделе «VPN-каскады»" in bot.edits[-1][0][0]
    assert not any("SOCKS" in label or "Напрямую" in label for label in labels)


def test_cascade_route_uses_registered_human_name(monkeypatch):
    config = _config()
    cascade_tag = "zvertbot-cascade-chain123"
    config["outbounds"].append({"tag": cascade_tag, "protocol": "vless"})
    config["routing"]["rules"].append({
        "type": "field",
        "inboundTag": ["vless-in"],
        "user": ["alice"],
        "outboundTag": cascade_tag,
    })
    monkeypatch.setattr(
        handler, "load_cascade_registry",
        lambda: {
            "chains": {
                "chain123": {
                    "name": "Legacy route",
                    "node_ids": ["entry", "exit"],
                }
            },
            "nodes": {
                "entry": {"name": "F3DE", "location": "DE"},
                "exit": {"name": "TR", "location": "TR"},
            },
        },
    )

    item = next(item for item in config["outbounds"] if item["tag"] == cascade_tag)

    assert handler._outbound_label(item) == "🔀 🇩🇪 F3DE → 🇹🇷 TR"


def test_assigned_route_has_short_reset_button_label(monkeypatch):
    bot = FakeBot()
    config = _config()
    monkeypatch.setattr(handler, "is_admin", lambda _cid: True)
    monkeypatch.setattr(handler.config_manager, "load_xray_config", lambda: config)

    handler.show_client_routes(bot, 100, _call())
    token = next(
        token for token, value in handler._TOKENS[100].items()
        if value == ("view", "alice")
    )
    handler.show_client_route(
        bot, 100, _call(), handler.VIEW_PREFIX + token
    )

    labels = [
        button.text
        for row in bot.edits[-1][1]["reply_markup"].keyboard
        for button in row
    ]
    assert "↩️ Снять индивидуальный маршрут" in labels
    assert "↩️ Общий маршрут" not in labels
