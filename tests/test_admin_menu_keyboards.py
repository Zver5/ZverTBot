from handlers.admin import menu_keyboards
from tests import make_vpn_clients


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
        return make_vpn_clients(clients[protocol], protocol)

    def get_configurable_protocols():
        calls.append(("configurable", None))
        return ["xray", "awg"]

    def get_installed_protocols():
        calls.append(("installed", None))
        return ["xray", "awg"]

    def get_update_info():
        calls.append(("update", None))
        return {"available_version": "2.0.7"}

    monkeypatch.setattr(menu_keyboards, "list_vpn_clients", get_users)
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
        "list_vpn_clients",
        lambda protocol: (
            make_vpn_clients(["alice"], protocol) if protocol == "vless" else ()
        ),
    )
    monkeypatch.setattr(
        menu_keyboards,
        "clients_menu_kb",
        lambda **state: state,
    )

    assert menu_keyboards.build_clients_menu_keyboard() == {"total_clients": 1}


def test_build_create_menu_keyboard_passes_installed_protocols(monkeypatch):
    captured = {}
    monkeypatch.setattr(
        menu_keyboards, "get_installed_protocols", lambda: ["xray", "awg"]
    )
    monkeypatch.setattr(
        menu_keyboards,
        "create_menu_kb",
        lambda **state: captured.update(state) or state,
    )

    result = menu_keyboards.build_create_menu_keyboard()

    assert result == {"installed_protocols": ["xray", "awg"]}
    assert captured == result


def test_build_clients_manage_menu_keyboard_loads_only_installed_client_counts(
    monkeypatch,
):
    captured = {}
    calls = []
    users = {
        "vless": ["alice", "bob"],
        "awg": ["carol"],
        "hysteria": ["dave"],
        "naiveproxy": ["eve"],
    }

    def get_users(protocol):
        calls.append(protocol)
        return make_vpn_clients(users[protocol], protocol)

    monkeypatch.setattr(
        menu_keyboards, "get_installed_protocols", lambda: ["xray", "awg"]
    )
    monkeypatch.setattr(menu_keyboards, "list_vpn_clients", get_users)
    monkeypatch.setattr(
        menu_keyboards,
        "clients_manage_menu_kb",
        lambda **state: captured.update(state) or state,
    )

    result = menu_keyboards.build_clients_manage_menu_keyboard()

    assert calls == ["vless", "awg"]
    assert result == {
        "installed_protocols": {"xray", "awg"},
        "client_counts": {"vless": 2, "awg": 1},
    }
    assert captured == result


def test_build_vpn_config_menu_keyboard_passes_configurable_protocols(monkeypatch):
    monkeypatch.setattr(
        menu_keyboards,
        "get_configurable_protocols",
        lambda: ["xray", "hysteria"],
    )
    monkeypatch.setattr(
        menu_keyboards,
        "vpn_config_menu_kb",
        lambda **state: state,
    )

    assert menu_keyboards.build_vpn_config_menu_keyboard() == {
        "protocols": ["xray", "hysteria"]
    }


def test_build_system_services_menu_keyboard_passes_installed_protocols(monkeypatch):
    monkeypatch.setattr(
        menu_keyboards, "get_installed_protocols", lambda: ["naiveproxy", "xray"]
    )
    monkeypatch.setattr(
        menu_keyboards,
        "system_services_menu_kb",
        lambda **state: state,
    )

    assert menu_keyboards.build_system_services_menu_keyboard() == {
        "installed_protocols": ["naiveproxy", "xray"]
    }


def test_build_protocol_list_keyboard_loads_ports_only_for_vless(monkeypatch):
    port_calls = []
    captured = {}
    monkeypatch.setattr(
        menu_keyboards,
        "xray_get_ports",
        lambda username: port_calls.append(username) or [443, 2096],
    )
    monkeypatch.setattr(
        menu_keyboards,
        "protocol_list_kb",
        lambda *args, **kwargs: captured.update(
            {"args": args, **kwargs}
        ) or captured,
    )

    result = menu_keyboards.build_protocol_list_keyboard(
        "vless", ["alice", "bob"]
    )

    assert port_calls == ["alice", "bob"]
    assert result["args"] == ("vless", ["alice", "bob"])
    assert result["ports_by_user"] == {
        "alice": [443, 2096],
        "bob": [443, 2096],
    }

    port_calls.clear()
    captured.clear()
    menu_keyboards.build_protocol_list_keyboard("awg", ["carol"])
    assert port_calls == []
    assert captured["ports_by_user"] == {}


def test_dynamic_keyboard_renderers_do_not_import_service_readers():
    from ui import keyboards

    assert not hasattr(keyboards, "get_installed_protocols")
    assert not hasattr(keyboards, "get_configurable_protocols")
    assert not hasattr(keyboards, "list_vpn_clients")
    assert not hasattr(keyboards, "xray_get_ports")
