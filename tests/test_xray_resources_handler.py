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
        xray_resources,
        "load_inbound_registry",
        lambda: {"schema_version": 1, "names": {}},
    )
    monkeypatch.setattr(
        xray_resources.config_manager,
        "load_xray_config",
        lambda: config,
    )
    return bot, config


def _token(cid, resource_type, tag):
    for token, value in xray_resources._RESOURCE_TOKENS[cid].items():
        if value == (resource_type, tag):
            return token
    return xray_resources._register_resource_token(cid, resource_type, tag)


def test_routing_overview_is_navigation_only_and_has_one_entry_per_section(monkeypatch):
    bot, _config_data = _setup(monkeypatch)

    result = xray_resources.show_xray_resources(
        bot, 100, _call(), "xray:resources"
    )

    text, kwargs = bot.edits[-1]
    assert result.text is None
    assert "🧭 <b>Маршрутизация</b>" in text[0]
    assert "Входящие подключения (" not in text[0]
    assert "Исходящие подключения (" not in text[0]
    assert "Каскады (" not in text[0]
    callbacks = [
        button.callback_data
        for row in kwargs["reply_markup"].keyboard
        for button in row
    ]
    for section in (
        "xray:inbounds",
        "xray:outbounds",
        "xray:routes:clients",
        "xray:routing",
        "xray:routing:rules",
        "xray:balancers",
    ):
        assert callbacks.count(section) == 1
    assert callbacks.count("nav:home") == 1
    assert all(len(callback.encode()) <= 64 for callback in callbacks)


def test_primary_vpn_inbound_is_visible_and_not_editable(monkeypatch):
    bot, config = _setup(monkeypatch)
    config["inbounds"][0].update(
        {"tag": "zvertbot-vless-in-2097", "port": 2097}
    )

    xray_resources.show_xray_resources(bot, 100, _call(), "xray:resources")
    token = _token(100, "inbound", "zvertbot-vless-in-2097")
    result = xray_resources.show_xray_resource(
        bot, 100, _call(), f"xray:resource:view:inbound:{token}"
    )

    rendered, kwargs = bot.edits[-1][0][0], bot.edits[-1][1]
    labels = [
        button.text
        for row in kwargs["reply_markup"].keyboard
        for button in row
    ]
    assert result.text is None
    assert "Основной вход VPN-клиентов ZverTBot" in rendered
    assert "Редактирование основного VPN-входа отключено" in rendered
    assert labels == ["⬅️ Назад"]


def test_primary_vpn_inbound_can_be_selected_for_deletion(monkeypatch):
    bot, config = _setup(monkeypatch)
    config["inbounds"][0].update(
        {"tag": "zvertbot-vless-in-2097", "port": 2097}
    )

    result = xray_resources.show_xray_inbound_delete_list(
        bot, 100, _call(), "xray:inbounds:delete"
    )

    callbacks = [
        button.callback_data
        for row in bot.edits[-1][1]["reply_markup"].keyboard
        for button in row
    ]
    assert result.text is None
    assert len([callback for callback in callbacks if "inbound:" in callback]) == 2


def test_outbound_inventory_formats_system_exits_without_detail_buttons(monkeypatch):
    bot, config = _setup(monkeypatch)
    config["outbounds"] = [
        {"tag": "direct", "protocol": "freedom"},
        {"tag": "block", "protocol": "blackhole"},
    ]

    result = xray_resources.show_xray_outbounds(
        bot, 100, _call(), "xray:outbounds"
    )

    rendered, kwargs = bot.edits[-1][0][0], bot.edits[-1][1]
    labels = [
        button.text
        for row in kwargs["reply_markup"].keyboard
        for button in row
    ]
    assert result.text is None
    assert "⬆️ <b>Исходящие подключения (2)</b>" in rendered
    assert "1. 🔒 ⬆️ direct · freedom 🌐 Прямое подключение" in rendered
    assert "2. 🔒 ⬆️ block · blackhole 🚫 Блокировка трафика" in rendered
    assert labels == ["⬅️ Назад"]
    callbacks = [
        button.callback_data
        for row in kwargs["reply_markup"].keyboard
        for button in row
    ]
    assert not any("xray:resource:view:outbound:" in value for value in callbacks)


def test_outbound_detail_shows_all_dependency_categories(monkeypatch):
    bot, config = _setup(monkeypatch)
    config["routing"]["balancers"] = [
        {
            "tag": "pool-main",
            "selector": ["proxy-main"],
            "fallbackTag": "proxy-backup",
        }
    ]
    config["routing"]["rules"].append(
        {"type": "field", "balancerTag": "pool-main"}
    )
    config["observatory"] = {"subjectSelector": ["proxy-main"]}
    config["burstObservatory"] = {"subjectSelector": ["proxy-main"]}

    xray_resources.show_xray_resources(bot, 100, _call(), "xray:resources")
    token = _token(100, "outbound", "proxy-main")
    result = xray_resources.show_xray_resource(
        bot, 100, _call(), f"xray:resource:view:outbound:{token}"
    )

    rendered = bot.edits[-1][0][0]
    assert result.text is None
    assert "Что будет затронуто" in rendered
    assert "Правила, направляющие трафик сюда" in rendered
    assert "Правила через балансировщик" in rendered
    assert "Совпадений в списках балансировщиков: 1" in rendered
    assert "Проверок доступности, использующих этот выход: 2" in rendered




def test_delete_preview_rejects_last_vless_inbound_with_clear_reason(monkeypatch):
    bot, config = _setup(monkeypatch)
    config["inbounds"] = [config["inbounds"][0]]
    xray_resources.show_xray_resources(bot, 100, _call(), "xray:resources")
    token = _token(100, "inbound", "vless-main")

    result = xray_resources.request_xray_resource_delete(
        bot, 100, _call(), f"xray:resource:delete:inbound:{token}"
    )

    assert result.show_alert is True
    assert "Нельзя удалить последнее входящее подключение VLESS" in result.text
    assert "Сначала создайте и проверьте другой VLESS inbound" in result.text
    assert "Подтверждение удаления" not in bot.edits[-1][0][0]


def test_outbound_delete_confirmation_shows_dependency_impact(monkeypatch):
    bot, _config_data = _setup(monkeypatch)

    xray_resources.show_xray_resources(bot, 100, _call(), "xray:resources")
    token = _token(100, "outbound", "proxy-main")
    result = xray_resources.request_xray_resource_delete(
        bot, 100, _call(), f"xray:resource:delete:outbound:{token}"
    )

    text, kwargs = bot.edits[-1]
    assert result.text is None
    assert "Правила, направляющие трафик сюда" in text[0]
    assert "изменит маршрут" in text[0]
    callbacks = [
        button.callback_data
        for row in kwargs["reply_markup"].keyboard
        for button in row
    ]
    assert (
        f"xray:resource:delete_confirm:outbound:{token}" in callbacks
    )


def test_api_inbound_is_not_shown_as_editable_resource(monkeypatch):
    bot, config = _setup(monkeypatch)
    config["inbounds"].append({
        "tag": "api", "protocol": "dokodemo-door", "listen": "127.0.0.1",
        "port": 10085, "settings": {"address": "127.0.0.1"},
    })
    config["api"] = {"tag": "api", "services": ["HandlerService"]}

    xray_resources.show_xray_resources(bot, 100, _call(), "xray:resources")

    rendered, kwargs = bot.edits[-1][0][0], bot.edits[-1][1]
    labels = [
        button.text
        for row in kwargs["reply_markup"].keyboard
        for button in row
    ]
    assert "Служебный API" not in rendered
    assert not any("api" in label.lower() for label in labels)



def test_api_outbound_is_read_only_in_resource_detail(monkeypatch):
    bot, config = _setup(monkeypatch)
    config["api"] = {"tag": "api"}
    config["outbounds"].append(
        {"tag": "api", "protocol": "freedom", "settings": {}}
    )
    token = xray_resources._register_resource_token(100, "outbound", "api")

    result = xray_resources.show_xray_resource(
        bot, 100, _call(), f"xray:resource:view:outbound:{token}"
    )

    rendered, kwargs = bot.edits[-1][0][0], bot.edits[-1][1]
    labels = [
        button.text
        for row in kwargs["reply_markup"].keyboard
        for button in row
    ]
    assert result.text is None
    assert "Системный ресурс" in rendered
    assert labels == ["⬅️ Назад"]


def test_cascade_outbound_is_summarized_without_technical_tag(monkeypatch):
    bot, config = _setup(monkeypatch)
    tag = "zvertbot-cascade-chain123"
    config["outbounds"].append({"tag": tag, "protocol": "vless"})
    monkeypatch.setattr(
        xray_resources,
        "load_cascade_registry",
        lambda: {"chains": {"chain123": {"name": "Finland → WAWA"}}},
    )

    xray_resources.show_xray_outbounds(bot, 100, _call(), "xray:outbounds")

    rendered, kwargs = bot.edits[-1][0][0], bot.edits[-1][1]
    labels = [
        button.text
        for row in kwargs["reply_markup"].keyboard
        for button in row
    ]
    assert "Finland → WAWA" in rendered
    assert not any("zvertbot-cascade" in label for label in labels)
    callbacks = [
        button.callback_data
        for row in kwargs["reply_markup"].keyboard
        for button in row
    ]
    labels = [
        button.text
        for row in kwargs["reply_markup"].keyboard
        for button in row
    ]
    assert "cascade:chains" not in callbacks
    assert not any("Управление каскадами" in label for label in labels)




def test_cascade_outbound_detail_links_to_cascade_management(monkeypatch):
    bot, config = _setup(monkeypatch)
    tag = "zvertbot-cascade-chain123"
    config["outbounds"].append({"tag": tag, "protocol": "vless"})
    monkeypatch.setattr(
        xray_resources,
        "load_cascade_registry",
        lambda: {"chains": {"chain123": {"name": "Finland → WAWA"}}},
    )

    xray_resources.show_xray_outbounds(bot, 100, _call(), "xray:outbounds")
    token = _token(100, "outbound", tag)
    result = xray_resources.show_xray_resource(
        bot, 100, _call(), f"xray:resource:view:outbound:{token}"
    )

    labels = [
        button.text
        for row in bot.edits[-1][1]["reply_markup"].keyboard
        for button in row
    ]
    assert result.text is None
    assert labels == ["🔀 Finland → WAWA", "⬅️ Назад"]
    assert not any("Управлять каскадом" in label for label in labels)


def test_system_outbounds_are_not_shown_as_editable_resources(monkeypatch):
    bot, _config_data = _setup(monkeypatch)

    xray_resources.show_xray_resources(bot, 100, _call(), "xray:resources")

    rendered, kwargs = bot.edits[-1][0][0], bot.edits[-1][1]
    labels = [
        button.text
        for row in kwargs["reply_markup"].keyboard
        for button in row
    ]
    assert "Встроенные функции Xray" not in rendered
    assert not any("Прямое подключение" in label for label in labels)
    assert not any("Блокировка трафика" in label for label in labels)


def test_confirm_removal_calls_server_wide_manager(monkeypatch):
    bot, _config_data = _setup(monkeypatch)
    calls = []
    monkeypatch.setattr(
        xray_resources,
        "remove_outbound",
        lambda tag, expected_config=None: calls.append((tag, expected_config))
        or {"backup": "/backup/config.json"},
    )

    xray_resources.show_xray_resources(bot, 100, _call(), "xray:resources")
    token = _token(100, "outbound", "proxy-main")
    xray_resources.request_xray_resource_delete(
        bot, 100, _call(), f"xray:resource:delete:outbound:{token}"
    )
    result = xray_resources.confirm_xray_resource_delete(
        bot,
        100,
        _call(),
        f"xray:resource:delete_confirm:outbound:{token}",
    )

    assert calls == [("proxy-main", _config())]
    assert result.text is None
    assert "удалён" in bot.edits[-1][0][0]


def test_stale_resource_callback_fails_after_inventory_refresh(monkeypatch):
    bot, config = _setup(monkeypatch)
    xray_resources.show_xray_resources(bot, 100, _call(), "xray:resources")
    stale_token = _token(100, "inbound", "vless-main")

    config["inbounds"].reverse()
    xray_resources.show_xray_resources(bot, 100, _call(), "xray:resources")

    result = xray_resources.show_xray_resource(
        bot,
        100,
        _call(),
        f"xray:resource:view:inbound:{stale_token}",
    )

    assert result.show_alert is True
    assert result.text == "Некорректный ресурс Xray"


def test_long_resource_tags_use_telegram_safe_callback_data(monkeypatch):
    bot, config = _setup(monkeypatch)
    long_tag = "inbound-" + "x" * 120
    config["inbounds"][0]["tag"] = long_tag

    xray_resources.show_xray_resources(bot, 100, _call(), "xray:resources")

    callbacks = [
        button.callback_data
        for row in bot.edits[0][1]["reply_markup"].keyboard
        for button in row
    ]
    assert all(len(callback.encode("utf-8")) <= 64 for callback in callbacks)
    assert not any("xray:resource:view:inbound:" in callback for callback in callbacks)
    token = _token(100, "inbound", long_tag)
    result = xray_resources.show_xray_resource(
        bot, 100, _call(), f"xray:resource:view:inbound:{token}"
    )
    assert result.text is None
    assert long_tag in bot.edits[-1][0][0]



def test_confirm_rejects_when_config_changed_after_preview(monkeypatch):
    bot, config = _setup(monkeypatch)
    xray_resources.show_xray_resources(bot, 100, _call(), "xray:resources")
    token = _token(100, "outbound", "proxy-main")
    xray_resources.request_xray_resource_delete(
        bot, 100, _call(), f"xray:resource:delete:outbound:{token}"
    )
    config["routing"]["rules"].append(
        {"type": "field", "outboundTag": "proxy-backup"}
    )

    result = xray_resources.confirm_xray_resource_delete(
        bot,
        100,
        _call(),
        f"xray:resource:delete_confirm:outbound:{token}",
    )

    assert "не удалён" in result.text


def test_delete_preview_rejects_api_inbound(monkeypatch):
    bot, config = _setup(monkeypatch)
    config["inbounds"].append({
        "tag": "api", "protocol": "dokodemo-door", "listen": "127.0.0.1",
        "port": 10085, "settings": {"address": "127.0.0.1"},
    })
    config["api"] = {"tag": "api", "services": ["HandlerService"]}
    xray_resources.show_xray_resources(bot, 100, _call(), "xray:resources")
    token = xray_resources._register_resource_token(100, "inbound", "api")

    result = xray_resources.request_xray_resource_delete(
        bot, 100, _call(), f"xray:resource:delete:inbound:{token}"
    )

    assert result.show_alert is True
    assert "Служебный API нельзя удалять" in result.text


def test_confirm_without_delete_preview_fails_closed(monkeypatch):
    bot, _config_data = _setup(monkeypatch)
    xray_resources.show_xray_resources(bot, 100, _call(), "xray:resources")
    token = _token(100, "outbound", "proxy-main")

    result = xray_resources.confirm_xray_resource_delete(
        bot,
        100,
        _call(),
        f"xray:resource:delete_confirm:outbound:{token}",
    )

    assert result.show_alert is True
    assert "Предпросмотр устарел" in result.text



def test_resource_inventory_shows_balancer_navigation_once(monkeypatch):
    bot, _config_data = _setup(monkeypatch)

    xray_resources.show_xray_resources(bot, 100, _call(), "xray:resources")

    callbacks = [
        button.callback_data
        for row in bot.edits[-1][1]["reply_markup"].keyboard
        for button in row
    ]
    assert callbacks.count("xray:balancers") == 1
    assert callbacks.count("xray:routing:rules") == 1
    routing_button = next(
        button
        for row in bot.edits[-1][1]["reply_markup"].keyboard
        for button in row
        if button.callback_data == "xray:routing:rules"
    )
    assert routing_button.text == "📋 Правила трафика"


def test_outbound_button_uses_server_endpoint_instead_of_tag(monkeypatch):
    bot, config = _setup(monkeypatch)
    config["outbounds"].append({
        "tag": "proxy-secret-tag",
        "protocol": "socks",
        "settings": {"servers": [{"address": "edge.example.net", "port": 1080}]},
    })

    xray_resources.show_xray_resources(bot, 100, _call(), "xray:resources")

    labels = [
        button.text
        for row in bot.edits[-1][1]["reply_markup"].keyboard
        for button in row
    ]
    assert "🌍 SOCKS · edge.example.net:1080" not in labels
    assert not any("proxy-secret-tag" in label for label in labels)


def test_outbound_copy_action_is_hidden_without_external_templates(monkeypatch):
    bot, config = _setup(monkeypatch)
    config["outbounds"] = [
        {"tag": "direct", "protocol": "freedom"},
        {"tag": "block", "protocol": "blackhole"},
        {"tag": "zvertbot-cascade-chain123", "protocol": "vless"},
    ]

    xray_resources.show_xray_resources(bot, 100, _call(), "xray:resources")

    _rendered, kwargs = bot.edits[-1][0][0], bot.edits[-1][1]
    callbacks = [
        button.callback_data
        for row in kwargs["reply_markup"].keyboard
        for button in row
    ]
    assert "xray:resource:add_outbound" not in callbacks
    assert "📋 Копировать внешний сервер" not in " ".join(
        button.text for row in kwargs["reply_markup"].keyboard for button in row
    )
    assert "cascade:chains" not in callbacks


def test_cascade_outbound_inventory_links_to_flagged_cascade_card(monkeypatch):
    bot, config = _setup(monkeypatch)
    tag = "zvertbot-cascade-chain123"
    config["outbounds"].append({"tag": tag, "protocol": "vless"})
    monkeypatch.setattr(
        xray_resources,
        "load_cascade_registry",
        lambda: {
            "chains": {
                "chain123": {
                    "name": "Legacy",
                    "node_ids": ["entry", "exit"],
                }
            },
            "nodes": {
                "entry": {"name": "F3DE", "location": "DE"},
                "exit": {"name": "TR", "location": "TR"},
            },
        },
    )

    result = xray_resources.show_xray_outbounds(
        bot, 100, _call(), "xray:outbounds"
    )

    rendered, kwargs = bot.edits[-1][0][0], bot.edits[-1][1]
    buttons = [
        button
        for row in kwargs["reply_markup"].keyboard
        for button in row
    ]
    assert result.text is None
    assert "🇩🇪 F3DE → 🇹🇷 TR" in rendered
    assert any(
        button.text == "🔀 🇩🇪 F3DE → 🇹🇷 TR"
        and button.callback_data == "cascade:chain:view:chain123"
        for button in buttons
    )
    assert not any("Управлять каскадом" in button.text for button in buttons)


def test_outbound_inventory_hides_create_without_external_templates(monkeypatch):
    bot, config = _setup(monkeypatch)
    config["outbounds"] = [
        {"tag": "direct", "protocol": "freedom"},
        {"tag": "block", "protocol": "blackhole"},
        {"tag": "zvertbot-cascade-chain123", "protocol": "vless"},
    ]

    xray_resources.show_xray_outbounds(
        bot, 100, _call(), "xray:outbounds"
    )

    callbacks = [
        button.callback_data
        for row in bot.edits[-1][1]["reply_markup"].keyboard
        for button in row
    ]
    assert "xray:resource:add_outbound" not in callbacks


def test_cascade_management_is_not_exposed_in_xray_resources(monkeypatch):
    bot, config = _setup(monkeypatch)
    config["outbounds"] = [
        {"tag": "direct", "protocol": "freedom"},
        {"tag": "block", "protocol": "blackhole"},
    ]

    xray_resources.show_xray_resources(bot, 100, _call(), "xray:resources")

    rendered, kwargs = bot.edits[-1][0][0], bot.edits[-1][1]
    callbacks = [
        button.callback_data
        for row in kwargs["reply_markup"].keyboard
        for button in row
    ]
    assert "Пока каскадов нет" not in rendered
    assert "cascade:chains" not in callbacks
    assert "xray:balancers" in callbacks


def test_cascade_summary_shows_entry_and_exit_server_names(monkeypatch):
    bot, config = _setup(monkeypatch)
    tag = "zvertbot-cascade-chain123"
    config["outbounds"].append({"tag": tag, "protocol": "vless"})
    monkeypatch.setattr(
        xray_resources,
        "load_cascade_registry",
        lambda: {
            "chains": {
                "chain123": {
                    "name": "Old internal label",
                    "node_ids": ["entry", "exit"],
                }
            },
            "nodes": {
                "entry": {"name": "F3DE", "location": "DE"},
                "exit": {"name": "TR", "location": "TR"},
            },
        },
    )

    xray_resources.show_xray_outbounds(bot, 100, _call(), "xray:outbounds")

    rendered = bot.edits[-1][0][0]
    assert "4. 🔀 🇩🇪 F3DE → 🇹🇷 TR" in rendered
    assert "Old internal label" not in rendered


def test_inbound_menu_has_separate_add_and_delete_actions(monkeypatch):
    bot, _config_data = _setup(monkeypatch)
    result = xray_resources.show_xray_inbounds(
        bot, 100, _call(), "xray:inbounds"
    )
    rendered, kwargs = bot.edits[-1][0][0], bot.edits[-1][1]
    callbacks = [
        button.callback_data
        for row in kwargs["reply_markup"].keyboard
        for button in row
    ]
    labels = [
        button.text
        for row in kwargs["reply_markup"].keyboard
        for button in row
    ]
    assert result.text is None
    assert "Входящие подключения (2)" in rendered
    assert "vless-main" in rendered
    assert "Имя: <b>vless-main</b>" in rendered
    assert "Протокол: VLESS" in rendered
    assert "Порт: <code>443</code>" in rendered
    assert "Порт:" in rendered
    assert "Tag:" in rendered
    assert "\\n" not in rendered
    assert "➕ Добавить вход" in labels
    assert "🗑 Удалить вход" in labels
    assert "xray:resource:add_inbound" in callbacks
    assert "xray:inbounds:delete" in callbacks


def test_inbound_delete_menu_includes_primary_but_excludes_api(monkeypatch):
    bot, config = _setup(monkeypatch)
    config["inbounds"].append({
        "tag": "api", "protocol": "dokodemo-door", "listen": "127.0.0.1",
        "port": 10085, "settings": {"address": "127.0.0.1"},
    })
    config["api"] = {"tag": "api", "services": ["HandlerService"]}
    config["inbounds"][0].update({"tag": "zvertbot-vless-in-2097", "port": 2097})
    result = xray_resources.show_xray_inbound_delete_list(
        bot, 100, _call(), "xray:inbounds:delete"
    )
    rendered, kwargs = bot.edits[-1][0][0], bot.edits[-1][1]
    callbacks = [
        button.callback_data
        for row in kwargs["reply_markup"].keyboard
        for button in row
    ]
    assert result.text is None
    assert "Основной VPN-вход защищён" not in rendered
    assert not any("api" in callback for callback in callbacks)
    assert len([callback for callback in callbacks if "inbound:" in callback]) == 2


def test_inbound_delete_menu_uses_existing_safe_delete_preview(monkeypatch):
    bot, _config_data = _setup(monkeypatch)
    xray_resources.show_xray_inbound_delete_list(
        bot, 100, _call(), "xray:inbounds:delete"
    )
    callbacks = [
        button.callback_data
        for row in bot.edits[-1][1]["reply_markup"].keyboard
        for button in row
    ]
    delete_callback = next(
        value
        for value in callbacks
        if value.startswith("xray:resource:delete:inbound:")
    )
    result = xray_resources.request_xray_resource_delete(
        bot, 100, _call(), delete_callback
    )
    assert result.text is None
    assert "Подтверждение удаления ресурса Xray" in bot.edits[-1][0][0]
    assert "правил маршрутизации" in bot.edits[-1][0][0]


def test_inbound_menu_prefers_saved_names_and_keeps_technical_tag(monkeypatch):
    bot, _config_data = _setup(monkeypatch)
    monkeypatch.setattr(
        xray_resources,
        "load_inbound_registry",
        lambda: {"schema_version": 1, "names": {"vless-main": "Основной VPN"}},
    )

    result = xray_resources.show_xray_inbounds(
        bot, 100, _call(), "xray:inbounds"
    )

    rendered = bot.edits[-1][0][0]
    assert result.text is None
    assert "Имя: <b>Основной VPN</b>" in rendered
    assert "Протокол: VLESS" in rendered
    assert "Порт: <code>443</code>" in rendered
    assert "Tag: <code>vless-main</code>" in rendered



def test_routing_overview_uses_requested_inbound_format_and_two_columns(monkeypatch):
    bot, config = _setup(monkeypatch)
    config["inbounds"][0].update({"tag": "zvertbot-vless-in-2097", "port": 2097})
    config["inbounds"][1].update({"tag": "in-24167-tcp", "port": 53243})
    monkeypatch.setattr(
        xray_resources,
        "load_inbound_registry",
        lambda: {
            "schema_version": 1,
            "names": {"in-24167-tcp": "ZverRU"},
        },
    )

    xray_resources.show_xray_resources(bot, 100, _call(), "xray:resources")

    rendered, kwargs = bot.edits[-1][0][0], bot.edits[-1][1]
    assert "🧭 <b>Маршрутизация</b>" in rendered
    assert "⬇️ <b>Входящие подключения (2)</b>" not in rendered
    assert "zvertbot-vless-in-2097" not in rendered
    assert "ZverRU" not in rendered
    assert "0.0.0.0:2097" not in rendered
    assert "0.0.0.0:53243" not in rendered
    inbound_button = next(
        button
        for row in kwargs["reply_markup"].keyboard
        for button in row
        if button.callback_data == "xray:inbounds"
    )
    assert inbound_button.text == "⬇️ Входящие подключения"
    outbound_button = next(
        button
        for row in kwargs["reply_markup"].keyboard
        for button in row
        if button.callback_data == "xray:outbounds"
    )
    assert outbound_button.text == "⬆️ Исходящие подключения"
    assert outbound_button.text != inbound_button.text
    assert "📥" not in rendered
    assert "⬇️" not in rendered
    rows = kwargs["reply_markup"].keyboard
    assert all(len(row) <= 2 for row in rows)
    assert [
        button.callback_data for button in rows[2]
    ] == ["xray:routing", "xray:routing:rules"]


def test_inbound_management_and_delete_lists_use_two_columns(monkeypatch):
    bot, _config_data = _setup(monkeypatch)

    xray_resources.show_xray_inbounds(bot, 100, _call(), "xray:inbounds")
    inbound_rows = bot.edits[-1][1]["reply_markup"].keyboard
    assert [len(row) for row in inbound_rows] == [2, 1]

    xray_resources.show_xray_inbound_delete_list(
        bot, 100, _call(), "xray:inbounds:delete"
    )
    delete_rows = bot.edits[-1][1]["reply_markup"].keyboard
    assert all(len(row) <= 2 for row in delete_rows)
    assert [len(row) for row in delete_rows] == [2, 1]



def test_inbound_delete_menu_uses_saved_display_names(monkeypatch):
    bot, _config_data = _setup(monkeypatch)
    monkeypatch.setattr(
        xray_resources,
        "load_inbound_registry",
        lambda: {
            "schema_version": 1,
            "names": {"vless-main": "Основной VPN"},
        },
    )

    xray_resources.show_xray_inbound_delete_list(
        bot, 100, _call(), "xray:inbounds:delete"
    )

    labels = [
        button.text
        for row in bot.edits[-1][1]["reply_markup"].keyboard
        for button in row
    ]
    assert "⬇️ Основной VPN · VLESS · 443" in labels


def test_inbound_inventory_uses_requested_short_description(monkeypatch):
    bot, _config_data = _setup(monkeypatch)

    result = xray_resources.show_xray_inbounds(
        bot, 100, _call(), "xray:inbounds"
    )

    rendered = bot.edits[-1][0][0]
    assert result.text is None
    assert "⬇️ <b>Входящие подключения (2)</b>" in rendered
    assert "Точки входа, к которым подключаются VPN-клиенты." in rendered
    assert "Здесь можно добавить или удалить доступный вход." in rendered


def test_outbound_inventory_groups_system_connections_and_cascades(monkeypatch):
    bot, config = _setup(monkeypatch)
    config["outbounds"] = [
        {"tag": "direct", "protocol": "freedom"},
        {"tag": "block", "protocol": "blackhole"},
        {"tag": "proxy-main", "protocol": "socks"},
        {"tag": "zvertbot-cascade-chain123", "protocol": "vless"},
    ]
    monkeypatch.setattr(
        xray_resources,
        "load_cascade_registry",
        lambda: {
            "chains": {"chain123": {"name": "🇩🇪 F3DE → 🇹🇷 BoikoTR"}},
            "nodes": {},
        },
    )

    result = xray_resources.show_xray_outbounds(
        bot, 100, _call(), "xray:outbounds"
    )

    rendered = bot.edits[-1][0][0]
    assert result.text is None
    assert "⬆️ <b>Исходящие подключения (4)</b>" in rendered
    assert "<b>Системные:</b>" in rendered
    assert "<b>Подключения:</b>" in rendered
    assert "<b>Каскады:</b>" in rendered
    assert rendered.index("<b>Системные:</b>") < rendered.index("<b>Подключения:</b>")
    assert rendered.index("<b>Подключения:</b>") < rendered.index("<b>Каскады:</b>")
    assert "1. 🔒 ⬆️ direct · freedom 🌐 Прямое подключение" in rendered
    assert "2. 🔒 ⬆️ block · blackhole 🚫 Блокировка трафика" in rendered
    assert "3. ⬆️ SOCKS" in rendered
    assert "4. 🔀 🇩🇪 F3DE → 🇹🇷 BoikoTR" in rendered


def test_inbound_inventory_uses_four_fields_and_cleans_direction_suffix(monkeypatch):
    bot, _config_data = _setup(monkeypatch)
    monkeypatch.setattr(
        xray_resources,
        "load_inbound_registry",
        lambda: {
            "schema_version": 1,
            "names": {"vless-main": "F3DE⬇️"},
        },
    )

    result = xray_resources.show_xray_inbounds(
        bot, 100, _call(), "xray:inbounds"
    )

    rendered = bot.edits[-1][0][0]
    assert result.text is None
    assert "Имя: <b>F3DE</b>" in rendered
    assert "Протокол: VLESS" in rendered
    assert "Порт: <code>443</code>" in rendered
    assert "Tag: <code>vless-main</code>" in rendered
    assert "Протокол: VLESS · Порт:" not in rendered
    assert "F3DE⬇️" not in rendered

def test_resource_token_expires_with_chat_state(monkeypatch):
    from utils.ttl_dict import TTLDict

    now = [0.0]
    tokens = TTLDict(ttl=900, clock=lambda: now[0])
    tokens[100] = {"abc123": ("outbound", "proxy-main")}
    monkeypatch.setattr(xray_resources, "_RESOURCE_TOKENS", tokens)

    assert xray_resources._resolve_resource_token(
        100, "outbound:abc123"
    ) == ("outbound", "proxy-main")

    now[0] = 900.0
    assert xray_resources._resolve_resource_token(
        100, "outbound:abc123"
    ) == (None, None)


def test_delete_confirmation_rejects_expired_preview(monkeypatch):
    from utils.ttl_dict import TTLDict

    bot, _config_data = _setup(monkeypatch)
    xray_resources.show_xray_resources(bot, 100, _call(), "xray:resources")
    token = _token(100, "outbound", "proxy-main")

    now = [0.0]
    drafts = TTLDict(ttl=900, clock=lambda: now[0])
    monkeypatch.setattr(xray_resources, "_DELETE_DRAFTS", drafts)

    preview = xray_resources.request_xray_resource_delete(
        bot, 100, _call(), f"xray:resource:delete:outbound:{token}"
    )
    assert preview.text is None

    now[0] = 900.0
    result = xray_resources.confirm_xray_resource_delete(
        bot,
        100,
        _call(),
        f"xray:resource:delete_confirm:outbound:{token}",
    )

    assert result.show_alert is True
    assert "Предпросмотр устарел" in result.text
