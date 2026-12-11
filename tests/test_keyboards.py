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
    with patch(
        "ui.keyboards.get_installed_protocols",
        return_value=["xray", "awg"],
    ):
        kb = keyboards.system_menu_kb()

    buttons = get_buttons(kb)
    callbacks = {b.callback_data for b in buttons}

    required = {
        "restart_bot",
        "restart_stats_http",
        "restart_vps_monitor",
        "restart_awg",
        "restart_xray",
        "log_bot",
        "log_awg",
        "log_xray",
        "processes_menu",
        "confirm_cleanup",
        "nav:home",
    }

    assert required <= callbacks


def test_system_menu_hides_uninstalled_protocols():
    with patch(
        "ui.keyboards.get_installed_protocols",
        return_value=["xray"],
    ):
        kb = keyboards.system_menu_kb()

    callbacks = {b.callback_data for b in get_buttons(kb)}

    assert "restart_xray" in callbacks
    assert "log_xray" in callbacks
    assert "restart_awg" not in callbacks
    assert "log_awg" not in callbacks


def test_system_menu_without_vpn_protocols():
    with patch(
        "ui.keyboards.get_installed_protocols",
        return_value=[],
    ):
        kb = keyboards.system_menu_kb()

    callbacks = {b.callback_data for b in get_buttons(kb)}

    assert "restart_bot" in callbacks
    assert "log_bot" in callbacks
    assert "restart_awg" not in callbacks
    assert "log_awg" not in callbacks
    assert "restart_xray" not in callbacks
    assert "log_xray" not in callbacks


def test_clients_manage_menu_kb():
    from core.navigation import NAV_BACK_CALLBACK
    from ui.keyboards import clients_manage_menu_kb

    with patch(
        "ui.keyboards.get_installed_protocols",
        return_value=["xray", "awg"],
    ):
        kb = clients_manage_menu_kb()

    buttons = [button for row in kb.keyboard for button in row]

    assert [(b.text, b.callback_data) for b in buttons] == [
        ("⚡ VLESS", "nav:clients_vless"),
        ("🛡 AWG", "nav:clients_awg"),
        ("↩️ Назад", NAV_BACK_CALLBACK),
    ]


def test_clients_manage_menu_kb_filters_uninstalled_protocols():
    from core.navigation import NAV_BACK_CALLBACK
    from ui.keyboards import clients_manage_menu_kb

    cases = [
        (
            ["xray"],
            [
                ("⚡ VLESS", "nav:clients_vless"),
                ("↩️ Назад", NAV_BACK_CALLBACK),
            ],
        ),
        (
            ["awg"],
            [
                ("🛡 AWG", "nav:clients_awg"),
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
        with patch(
            "ui.keyboards.get_installed_protocols",
            return_value=installed,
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


def test_main_menu_hides_update_button_without_update(monkeypatch):
    monkeypatch.setattr(
        keyboards,
        "get_update_info",
        lambda: {"available_version": None},
    )

    buttons = get_buttons(keyboards.main_menu_kb())

    assert not any(b.callback_data == "nav:update" for b in buttons)


def test_main_menu_shows_update_button_when_update_available(monkeypatch):
    monkeypatch.setattr(
        keyboards,
        "get_update_info",
        lambda: {"available_version": "1.6.0"},
    )

    buttons = get_buttons(keyboards.main_menu_kb())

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
