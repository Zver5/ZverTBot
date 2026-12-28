from unittest.mock import patch

from ui import keyboards


def get_buttons(kb):
    """
    Возвращает список кнопок из InlineKeyboardMarkup
    """
    result = []

    for row in kb.keyboard:
        for button in row:
            result.append(button)

    return result


def test_manage_menu_has_no_duplicates():
    kb = keyboards.manage_menu_kb()

    buttons = get_buttons(kb)

    texts = [b.text for b in buttons]
    callbacks = [getattr(b, "callback_data", None) for b in buttons]

    assert len(texts) == len(set(texts)), f"Duplicate button text found: {texts}"

    assert len(callbacks) == len(set(callbacks)), (
        f"Duplicate callback_data found: {callbacks}"
    )


def test_system_menu_has_no_duplicates():
    kb = keyboards.system_menu_kb()

    buttons = get_buttons(kb)

    texts = [b.text for b in buttons]
    callbacks = [getattr(b, "callback_data", None) for b in buttons]

    assert len(texts) == len(set(texts)), f"Duplicate button text found: {texts}"

    assert len(callbacks) == len(set(callbacks)), (
        f"Duplicate callback_data found: {callbacks}"
    )


def test_manage_menu_required_buttons():
    kb = keyboards.manage_menu_kb()

    buttons = get_buttons(kb)

    callbacks = {b.callback_data for b in buttons}

    required = {
        "ssh_menu",
        "fail2ban_menu",
        "nav:network",
        "nav:home",
    }

    missing = required - callbacks

    assert not missing, f"Missing manage menu callbacks: {missing}"


def test_system_menu_required_buttons():
    from ui import keyboards

    menu = keyboards.system_menu_kb()
    callbacks = {button.callback_data for row in menu.keyboard for button in row}

    assert "system_services" in callbacks
    assert "processes_menu" in callbacks
    assert "nav:ai_logs" in callbacks
    assert "confirm_cleanup" in callbacks
    assert "nav:home" in callbacks


def test_system_menu_hides_uninstalled_protocols(monkeypatch):
    from ui import keyboards

    monkeypatch.setattr(keyboards, "get_installed_protocols", lambda: ["awg"])
    menu = keyboards.system_services_menu_kb()
    callbacks = {button.callback_data for row in menu.keyboard for button in row}

    assert "system_service:awg" in callbacks
    assert "system_service:xray" not in callbacks
    assert "system_service:hysteria" not in callbacks
    assert all(len(row) == 2 for row in menu.keyboard)


def test_system_menu_without_vpn_protocols(monkeypatch):
    from ui import keyboards

    monkeypatch.setattr(keyboards, "get_installed_protocols", lambda: [])
    menu = keyboards.system_services_menu_kb()
    callbacks = {button.callback_data for row in menu.keyboard for button in row}

    assert "system_service:bot" in callbacks
    assert "system_service:stats_http" in callbacks
    assert "system_service:vps_monitor" in callbacks
    assert "system_service:awg" not in callbacks
    assert "system_service:xray" not in callbacks
    assert "system_service:hysteria" not in callbacks
    assert all(len(row) == 2 for row in menu.keyboard)


def test_clients_manage_menu_kb():
    from core.navigation import NAV_BACK_CALLBACK
    from ui.keyboards import clients_manage_menu_kb

    with (
        patch(
            "ui.keyboards.get_installed_protocols",
            return_value=["xray", "awg", "hysteria"],
        ),
        patch(
            "ui.keyboards.get_users_list",
            side_effect={
                "vless": ["alice", "bob"],
                "awg": ["carol"],
                "hysteria": ["dave", "eve", "frank"],
            }.get,
        ),
    ):
        kb = clients_manage_menu_kb()

    buttons = [button for row in kb.keyboard for button in row]

    assert [(b.text, b.callback_data) for b in buttons] == [
        ("⚡ VLESS (2)", "nav:clients_vless"),
        ("🛡 AWG (1)", "nav:clients_awg"),
        ("🌊 Hysteria 2 (3)", "nav:clients_hysteria"),
        ("↩️ Назад", NAV_BACK_CALLBACK),
    ]


def test_clients_manage_menu_kb_filters_uninstalled_protocols():
    from core.navigation import NAV_BACK_CALLBACK
    from ui.keyboards import clients_manage_menu_kb

    cases = [
        (
            ["xray"],
            [
                ("⚡ VLESS (2)", "nav:clients_vless"),
                ("↩️ Назад", NAV_BACK_CALLBACK),
            ],
        ),
        (
            ["awg"],
            [
                ("🛡 AWG (1)", "nav:clients_awg"),
                ("↩️ Назад", NAV_BACK_CALLBACK),
            ],
        ),
        (
            [],
            [
                ("↩️ Назад", NAV_BACK_CALLBACK),
            ],
        ),
    ]

    for installed, expected in cases:
        with (
            patch(
                "ui.keyboards.get_installed_protocols",
                return_value=installed,
            ),
            patch(
                "ui.keyboards.get_users_list",
                side_effect={
                    "vless": ["alice", "bob"],
                    "awg": ["carol"],
                    "hysteria": [],
                }.get,
            ),
        ):
            kb = clients_manage_menu_kb()

        buttons = [button for row in kb.keyboard for button in row]
        assert [(b.text, b.callback_data) for b in buttons] == expected


def test_client_accounts_kb_with_accounts():
    from ui.keyboards import client_accounts_kb

    kb = client_accounts_kb(
        ["alice", "bob", "carol"],
        users_vless=["alice"],
        users_awg=["bob"],
    )

    buttons = [button for row in kb.keyboard for button in row]

    assert [(b.text, b.callback_data) for b in buttons] == [
        ("🚀 alice", "client:account:alice"),
        ("🛡️ bob", "client:account:bob"),
        ("🛡️ carol", "client:account:carol"),
        ("🆘 Создать тикет", "create_ticket"),
        ("📖 Инструкция", "nav:client_help"),
    ]


def test_client_accounts_kb_empty():
    from ui.keyboards import client_accounts_kb

    kb = client_accounts_kb([])

    buttons = [button for row in kb.keyboard for button in row]

    assert [(b.text, b.callback_data) for b in buttons] == [
        ("🆘 Создать тикет", "create_ticket"),
        ("📖 Инструкция", "nav:client_help"),
    ]


def test_client_account_kb_vless():
    from ui.keyboards import client_account_kb

    kb = client_account_kb("alice", "vless")

    buttons = [button for row in kb.keyboard for button in row]

    assert [(b.text, b.callback_data) for b in buttons] == [
        ("📊 Статистика", "client:stats:alice"),
        ("📱 QR-код", "client:conf:alice"),
        ("🆘 Создать тикет", "create_ticket"),
        ("📦 Конфигурация + RU", "client:conf_ru:alice"),
        ("📖 Инструкция", "nav:client_help"),
    ]


def test_client_account_kb_awg():
    from ui.keyboards import client_account_kb

    kb = client_account_kb("bob", "awg")

    buttons = [button for row in kb.keyboard for button in row]

    assert [(b.text, b.callback_data) for b in buttons] == [
        ("📊 Статистика", "client:stats:bob"),
        ("📱 QR-код", "client:conf:bob"),
        ("🆘 Создать тикет", "create_ticket"),
        ("📖 Инструкция", "nav:client_help"),
    ]


def test_main_menu_has_single_xray_management_entry(monkeypatch):
    monkeypatch.setattr(keyboards, "get_users_list", lambda proto: [])
    monkeypatch.setattr(
        keyboards, "get_update_info", lambda: {"available_version": None}
    )
    monkeypatch.setattr(
        keyboards, "get_configurable_protocols", lambda: ["xray", "awg"]
    )
    monkeypatch.setattr(keyboards, "get_installed_protocols", lambda: ["xray"])

    buttons = get_buttons(
        keyboards.main_menu_kb(
            total_clients=0,
            configurable_protocols=['xray', 'awg'],
            installed_protocols=['xray'],
        )
    )
    xray_buttons = [
        button for button in buttons
        if button.callback_data in {"xray:resources", "xray:routing"}
    ]

    assert [(button.text, button.callback_data) for button in xray_buttons] == [
        ("🚦 Маршрутизация", "xray:resources")
    ]


def test_main_menu_shows_total_clients_count(monkeypatch):
    clients = {
        "vless": ["alice", "bob"],
        "awg": ["carol"],
        "hysteria": ["dave", "eve"],
        "naiveproxy": [],
    }
    calls = []

    def fake_get_users_list(proto):
        calls.append(proto)
        return clients[proto]

    monkeypatch.setattr(keyboards, "get_users_list", fake_get_users_list)
    monkeypatch.setattr(
        keyboards,
        "get_update_info",
        lambda: {"available_version": None},
    )

    buttons = get_buttons(keyboards.main_menu_kb(total_clients=5))
    client_button = next(
        b for b in buttons if b.callback_data == keyboards.NAV_CLIENTS_CALLBACK
    )

    assert client_button.text == "👥 Клиенты (5)"
    assert calls == ["vless", "awg", "hysteria", "naiveproxy"]


def test_clients_menu_shows_total_clients_count(monkeypatch):
    clients = {
        "vless": ["alice", "bob"],
        "awg": ["carol"],
        "hysteria": ["dave"],
        "naiveproxy": [],
    }
    calls = []

    def fake_get_users_list(proto):
        calls.append(proto)
        return clients[proto]

    monkeypatch.setattr(keyboards, "get_users_list", fake_get_users_list)

    buttons = get_buttons(keyboards.clients_menu_kb(total_clients=4))
    client_button = next(
        b for b in buttons if b.callback_data == keyboards.NAV_CLIENTS_MANAGE_CALLBACK
    )

    assert client_button.text == "👥 Управление (4)"
    assert calls == ["vless", "awg", "hysteria", "naiveproxy"]


def test_main_menu_shows_zero_clients_count(monkeypatch):
    monkeypatch.setattr(keyboards, "get_users_list", lambda proto: [])
    monkeypatch.setattr(
        keyboards,
        "get_update_info",
        lambda: {"available_version": None},
    )

    buttons = get_buttons(keyboards.main_menu_kb(total_clients=0))
    client_button = next(
        b for b in buttons if b.callback_data == keyboards.NAV_CLIENTS_CALLBACK
    )

    assert client_button.text == "👥 Клиенты (0)"


def test_main_menu_hides_update_button_without_update(monkeypatch):
    monkeypatch.setattr(
        keyboards,
        "get_update_info",
        lambda: {"available_version": None},
    )

    buttons = get_buttons(keyboards.main_menu_kb(available_version=None))

    assert not any(b.callback_data == "nav:update" for b in buttons)


def test_main_menu_shows_update_button_when_update_available(monkeypatch):
    monkeypatch.setattr(
        keyboards,
        "get_update_info",
        lambda: {"available_version": "1.6.0"},
    )

    buttons = get_buttons(keyboards.main_menu_kb(available_version='1.6.0'))

    update_buttons = [b for b in buttons if b.callback_data == "nav:update"]
    assert len(update_buttons) == 1
    assert update_buttons[0].text == "🚀 Доступно обновление v1.6.0"


def test_create_menu_shows_both_installed_protocols():
    with patch(
        "ui.keyboards.get_installed_protocols",
        return_value=["xray", "awg"],
    ):
        buttons = get_buttons(keyboards.create_menu_kb())

    callbacks = {button.callback_data for button in buttons}
    assert "add_vless" in callbacks
    assert "add_awg" in callbacks
    assert any(button.text == "↩️ Назад" for button in buttons)


def test_create_menu_shows_only_installed_protocol():
    with patch(
        "ui.keyboards.get_installed_protocols",
        return_value=["xray"],
    ):
        buttons = get_buttons(keyboards.create_menu_kb())

    callbacks = {button.callback_data for button in buttons}
    assert "add_vless" in callbacks
    assert "add_awg" not in callbacks
    assert any(button.text == "↩️ Назад" for button in buttons)


def test_create_menu_without_protocols_shows_only_back():
    with patch(
        "ui.keyboards.get_installed_protocols",
        return_value=[],
    ):
        buttons = get_buttons(keyboards.create_menu_kb())

    callbacks = {button.callback_data for button in buttons}
    assert "add_vless" not in callbacks
    assert "add_awg" not in callbacks
    assert len(buttons) == 1
    assert buttons[0].text == "↩️ Назад"


def test_ai_diagnosis_menu_includes_hysteria():
    buttons = get_buttons(keyboards.ai_diagnosis_menu_kb())

    callbacks = {button.callback_data for button in buttons}
    texts = {button.text for button in buttons}

    assert "ai_log_hysteria" in callbacks
    assert "🌊 Hysteria 2" in texts
    assert "ai_log_xray" in callbacks
    assert "ai_server_health" in callbacks


def test_vpn_cascade_is_inside_vpn_config_menu(monkeypatch):
    monkeypatch.setattr(keyboards, "get_users_list", lambda proto: [])
    monkeypatch.setattr(
        keyboards, "get_update_info", lambda: {"available_version": None}
    )
    monkeypatch.setattr(
        keyboards,
        "get_configurable_protocols",
        lambda: ["xray", "awg", "hysteria"],
    )

    main_buttons = get_buttons(keyboards.main_menu_kb())
    vpn_buttons = get_buttons(keyboards.vpn_config_menu_kb())

    assert not any(b.callback_data == "nav:cascade" for b in main_buttons)

    cascade_buttons = [b for b in vpn_buttons if b.callback_data == "nav:cascade"]
    assert len(cascade_buttons) == 1
    assert cascade_buttons[0].text == "🔀 VPN-каскад"


def test_cascade_menu_copy_matches_setup_button_and_uses_short_labels():
    from ui.keyboards import cascade_home_text, cascade_menu_kb

    copy = cascade_home_text()
    buttons = get_buttons(cascade_menu_kb())
    by_callback = {button.callback_data: button.text for button in buttons}

    assert "Создайте каскад" in copy
    assert "Настройте каскад" not in copy
    assert by_callback["cascade:wizard:start"] == "➕ Создать каскад"
    assert by_callback["cascade:chains"] == "📋 Список каскадов"
    assert by_callback["cascade:nodes"] == "🖥 Серверы"
    assert [
        [button.callback_data for button in row]
        for row in cascade_menu_kb().keyboard
    ] == [
        ["cascade:wizard:start", "cascade:chains"],
        ["cascade:nodes", keyboards.NAV_BACK_CALLBACK],
    ]
    assert "cascade:policy" not in by_callback
    assert "xray:routing" not in by_callback
    assert "cascade:advanced" not in by_callback
    assert all(len(button.text) <= 24 for button in buttons)


def test_clients_menu_bindings_button_uses_phone_icon(monkeypatch):
    import ui.keyboards as keyboards

    monkeypatch.setattr(keyboards, "get_users_list", lambda proto: [])

    kb = keyboards.clients_menu_kb()
    buttons = [button for row in kb.keyboard for button in row]

    bindings_button = next(
        button for button in buttons if button.callback_data == "bindings_menu"
    )

    assert bindings_button.text == "📱 Привязки"


def test_protocol_list_vless_keeps_three_button_rows(monkeypatch):
    monkeypatch.setattr(keyboards, "xray_get_ports", lambda username: [443, 2096])

    menu = keyboards.protocol_list_kb("vless", ["alice"])
    buttons = [button for row in menu.keyboard for button in row]

    assert [len(row) for row in menu.keyboard] == [3, 2]
    assert [button.text for button in buttons[:3]] == [
        "alice [443, 2096] 🗑",
        "📤 QR + ссылка",
        "📊 Статистика",
    ]
    assert [button.callback_data for button in buttons[:3]] == [
        "ask_del:vless:alice",
        "qr:vless:alice",
        "stats_vless_alice",
    ]

def test_ai_diagnosis_menu_exposes_only_log_analysis_actions():
    menu = keyboards.ai_diagnosis_menu_kb()
    buttons = get_buttons(menu)
    by_callback = {button.callback_data: button.text for button in buttons}

    assert by_callback["ai_log_naiveproxy"] == "🕶️ NaiveProxy"
    assert by_callback["ai_log_xray"] == "⚡ Xray"
    assert "ai_log_routing" not in by_callback
    assert keyboards.XRAY_RESOURCES_CALLBACK not in by_callback
    assert [len(row) for row in menu.keyboard] == [2, 2, 2, 1]


def test_vpn_config_menu_uses_canonical_icons_for_all_protocols():
    buttons = get_buttons(
        keyboards.vpn_config_menu_kb(
            ["xray", "awg", "hysteria", "naiveproxy"]
        )
    )

    protocol_buttons = {
        button.callback_data: button.text
        for button in buttons
        if button.callback_data.startswith("vpn_config:protocol:")
    }

    assert protocol_buttons == {
        "vpn_config:protocol:xray": "⚡ VLESS",
        "vpn_config:protocol:awg": "🛡️ AmneziaWG",
        "vpn_config:protocol:hysteria": "🌊 Hysteria 2",
        "vpn_config:protocol:naiveproxy": "🕶️ NaiveProxy",
    }


def test_vpn_config_nested_keyboards_use_two_columns_without_changing_callbacks():
    params = keyboards.vpn_config_params_kb("xray")
    confirm = keyboards.vpn_config_confirm_kb("xray")
    replacing = keyboards.vpn_config_confirm_kb("awg", replacing=True)
    result = keyboards.vpn_config_result_kb()

    assert [[button.callback_data for button in row] for row in params.keyboard] == [
        ["vpn_config:review:xray", keyboards.NAV_BACK_CALLBACK]
    ]
    assert [[button.callback_data for button in row] for row in confirm.keyboard] == [
        ["vpn_config:confirm:xray", keyboards.NAV_BACK_CALLBACK]
    ]
    assert [[button.callback_data for button in row] for row in replacing.keyboard] == [
        ["vpn_config:confirm:awg", keyboards.NAV_BACK_CALLBACK]
    ]
    assert [[button.callback_data for button in row] for row in result.keyboard] == [
        [keyboards.NAV_BACK_CALLBACK]
    ]
    assert all(
        len(row) <= 2
        for menu in (params, confirm, replacing, result)
        for row in menu.keyboard
    )


def test_vpn_config_protocol_menu_keeps_all_actions_in_two_column_rows():
    menu = keyboards.vpn_config_menu_kb(
        ["xray", "awg", "hysteria", "naiveproxy"]
    )

    assert [
        [button.callback_data for button in row]
        for row in menu.keyboard
    ] == [
        ["vpn_config:protocol:xray", "vpn_config:protocol:awg"],
        ["vpn_config:protocol:hysteria", "vpn_config:protocol:naiveproxy"],
        ["nav:cascade", keyboards.NAV_BACK_CALLBACK],
    ]



def test_vpn_config_next_button_is_short_for_all_protocols():
    for protocol in ("xray", "awg", "hysteria", "naiveproxy"):
        menu = keyboards.vpn_config_params_kb(protocol)
        action = next(
            button
            for row in menu.keyboard
            for button in row
            if button.callback_data == f"vpn_config:review:{protocol}"
        )
        assert action.text == "➡️ Далее"


def test_hysteria_existing_configuration_keeps_reconfigure_label():
    menu = keyboards.vpn_config_params_kb("hysteria", existing=True)
    action = next(
        button
        for row in menu.keyboard
        for button in row
        if button.callback_data == "vpn_config:review:hysteria"
    )
    assert action.text == "⚙️ Перенастроить Hysteria 2"

def test_main_menu_keyboard_uses_only_supplied_state(monkeypatch):
    def unexpected_call(*_args, **_kwargs):
        raise AssertionError("UI keyboard must not query services")

    monkeypatch.setattr(keyboards, "get_users_list", unexpected_call)
    monkeypatch.setattr(keyboards, "get_configurable_protocols", unexpected_call)
    monkeypatch.setattr(keyboards, "get_installed_protocols", unexpected_call)
    monkeypatch.setattr(keyboards, "get_update_info", unexpected_call)

    markup = keyboards.main_menu_kb(
        total_clients=7,
        configurable_protocols=["xray"],
        installed_protocols=["xray"],
        available_version="2.0.7",
    )
    buttons = get_buttons(markup)
    labels = {button.callback_data: button.text for button in buttons}

    assert labels[keyboards.NAV_CLIENTS_CALLBACK] == "👥 Клиенты (7)"
    assert labels["xray:resources"] == "🚦 Маршрутизация"
    assert labels["nav:update"] == "🚀 Доступно обновление v2.0.7"


def test_clients_menu_keyboard_uses_only_supplied_count(monkeypatch):
    def unexpected_call(*_args, **_kwargs):
        raise AssertionError("UI keyboard must not query services")

    monkeypatch.setattr(keyboards, "get_users_list", unexpected_call)

    markup = keyboards.clients_menu_kb(total_clients=3)
    labels = {
        button.callback_data: button.text
        for button in get_buttons(markup)
    }

    assert labels[keyboards.NAV_CLIENTS_MANAGE_CALLBACK] == "👥 Управление (3)"

