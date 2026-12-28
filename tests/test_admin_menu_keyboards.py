from handlers.admin import menu_keyboards


def test_build_main_menu_keyboard_collects_data_before_rendering(monkeypatch):
    clients = {
        "vless": ["alice", "bob"],
        "awg": ["carol"],
        "hysteria": [],
        "naiveproxy": ["dave"],
    }
    calls = []

    def get_users(protocol):
        calls.append(("users", protocol))
        return clients[protocol]

    monkeypatch.setattr(menu_keyboards, "get_users_list", get_users)
    monkeypatch.setattr(
        menu_keyboards,
        "get_configurable_protocols",
        lambda: ["xray", "awg"],
    )
    monkeypatch.setattr(
        menu_keyboards,
        "get_installed_protocols",
        lambda: ["xray", "awg"],
    )
    monkeypatch.setattr(
        menu_keyboards,
        "get_update_info",
        lambda: {"available_version": "2.0.7"},
    )
    monkeypatch.setattr(
        menu_keyboards,
        "main_menu_kb",
        lambda **state: state,
    )

    result = menu_keyboards.build_main_menu_keyboard()

    assert result == {
        "total_clients": 4,
        "configurable_protocols": ["xray", "awg"],
        "installed_protocols": ["xray", "awg"],
        "available_version": "2.0.7",
    }
    assert calls == [
        ("users", "vless"),
        ("users", "awg"),
        ("users", "hysteria"),
        ("users", "naiveproxy"),
    ]


def test_build_clients_menu_keyboard_collects_count_outside_ui(monkeypatch):
    monkeypatch.setattr(
        menu_keyboards,
        "get_users_list",
        lambda protocol: ["alice"] if protocol == "vless" else [],
    )
    monkeypatch.setattr(
        menu_keyboards,
        "clients_menu_kb",
        lambda **state: state,
    )

    assert menu_keyboards.build_clients_menu_keyboard() == {"total_clients": 1}
