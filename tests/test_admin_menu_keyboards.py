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

    def get_configurable_protocols():
        calls.append(("configurable", None))
        return ["xray", "awg"]

    def get_installed_protocols():
        calls.append(("installed", None))
        return ["xray", "awg"]

    def get_update_info():
        calls.append(("update", None))
        return {"available_version": "2.0.7"}

    monkeypatch.setattr(menu_keyboards, "get_users_list", get_users)
    monkeypatch.setattr(
        menu_keyboards, "get_configurable_protocols", get_configurable_protocols
    )
    monkeypatch.setattr(
        menu_keyboards, "get_installed_protocols", get_installed_protocols
    )
    monkeypatch.setattr(menu_keyboards, "get_update_info", get_update_info)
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
        ("configurable", None),
        ("installed", None),
        ("update", None),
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
