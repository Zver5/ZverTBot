from unittest.mock import Mock

from core import callback_router
from services import client_service
from ui import keyboards


def test_hysteria_callbacks_are_registered():
    assert callback_router.resolve("add_hysteria") is not None
    assert callback_router.resolve("nav:clients_hysteria") is not None
    assert callback_router.resolve("nav:clients_search_hysteria") is not None


def test_get_client_protocol_detects_hysteria_user(monkeypatch):
    monkeypatch.setattr(
        client_service,
        "get_users_list",
        lambda protocol: ["alice"] if protocol == "hysteria" else [],
    )

    assert client_service.get_client_protocol("alice") == "hysteria"


def test_delete_client_removes_hysteria_user_and_related_state(monkeypatch):
    calls = []
    monkeypatch.setattr(
        client_service,
        "hysteria_delete_user",
        lambda username: (calls.append(("delete", username)) or True, "deleted"),
    )
    monkeypatch.setattr(
        client_service,
        "remove_client_from_usage",
        lambda username: calls.append(("usage", username)),
    )
    monkeypatch.setattr(
        client_service,
        "remove_client_from_all_bindings",
        lambda username: calls.append(("bindings", username)),
    )

    client_service.delete_client("alice", "hysteria")

    assert calls == [
        ("delete", "alice"),
        ("usage", "alice"),
        ("bindings", "alice"),
    ]


def test_hysteria_config_only_sends_connection_uri(monkeypatch):
    bot = Mock()
    monkeypatch.setattr(
        client_service,
        "hysteria_get_link",
        lambda username: (
            f"hysteria2://{username}:secret@203.0.113.10:26882/?sni=203.0.113.10"
        ),
    )

    client_service.send_qr_or_conf(
        bot,
        123,
        "alice",
        "hysteria",
        config_only=True,
    )

    bot.send_message.assert_called_once()
    assert (
        "hysteria2://alice:secret@203.0.113.10:26882"
        in bot.send_message.call_args.args[1]
    )


def test_hysteria_create_and_manage_menus_are_visible(monkeypatch):
    monkeypatch.setattr(keyboards, "get_installed_protocols", lambda: {"hysteria"})

    create_menu = keyboards.create_menu_kb()
    manage_menu = keyboards.clients_manage_menu_kb()

    callbacks = [
        button.callback_data
        for row in create_menu.keyboard + manage_menu.keyboard
        for button in row
    ]
    assert "add_hysteria" in callbacks
    assert "nav:clients_hysteria" in callbacks


def test_hysteria_client_card_offers_qr_and_delete():
    markup = keyboards.client_card_kb("hysteria", "alice")
    callbacks = [button.callback_data for row in markup.keyboard for button in row]

    assert "qr:hysteria:alice" in callbacks
    assert "nav:home" in callbacks


def test_rename_hysteria_only_client_works_without_xray_config(monkeypatch):
    calls = []
    monkeypatch.setattr(
        client_service,
        "get_users_list",
        lambda protocol: ["alice"] if protocol == "hysteria" else [],
    )
    monkeypatch.setattr(client_service, "load_awg_registry", lambda: {})

    def missing_xray_config():
        raise FileNotFoundError("Xray config not found")

    monkeypatch.setattr(client_service, "load_xray_config", missing_xray_config)
    monkeypatch.setattr(
        client_service,
        "load_client_bindings",
        lambda: {"123": ["alice"]},
    )
    monkeypatch.setattr(
        client_service,
        "rename_client_in_usage",
        lambda old, new: calls.append(("usage", old, new)) or True,
    )
    monkeypatch.setattr(
        client_service,
        "hysteria_rename_user",
        lambda old, new: calls.append(("hysteria", old, new)) or (True, "ok"),
    )
    monkeypatch.setattr(
        client_service,
        "save_client_bindings",
        lambda bindings: calls.append(("bindings", bindings)),
    )
    monkeypatch.setattr("utils.validators.is_username_unique_vless", lambda _name: True)
    monkeypatch.setattr("utils.validators.is_username_unique_awg", lambda _name: True)
    monkeypatch.setattr(
        "utils.validators.is_username_unique_hysteria",
        lambda _name: True,
    )

    assert client_service.rename_client("alice", "bob") == []
    assert ("hysteria", "alice", "bob") in calls
    assert ("usage", "alice", "bob") in calls
    assert ("bindings", {"123": ["bob"]}) in calls


def test_failed_hysteria_rename_rolls_back_usage(monkeypatch):
    calls = []
    monkeypatch.setattr(
        client_service,
        "get_users_list",
        lambda protocol: ["alice"] if protocol == "hysteria" else [],
    )
    monkeypatch.setattr(client_service, "load_awg_registry", lambda: {})
    monkeypatch.setattr(
        client_service,
        "load_xray_config",
        lambda: (_ for _ in ()).throw(FileNotFoundError("Xray config not found")),
    )
    monkeypatch.setattr(client_service, "load_client_bindings", lambda: {})
    monkeypatch.setattr(
        client_service,
        "rename_client_in_usage",
        lambda old, new: calls.append((old, new)) or True,
    )
    monkeypatch.setattr(
        client_service,
        "hysteria_rename_user",
        lambda _old, _new: (False, "Hysteria rename failed"),
    )
    monkeypatch.setattr("utils.validators.is_username_unique_vless", lambda _name: True)
    monkeypatch.setattr("utils.validators.is_username_unique_awg", lambda _name: True)
    monkeypatch.setattr(
        "utils.validators.is_username_unique_hysteria",
        lambda _name: True,
    )

    errors = client_service.rename_client("alice", "bob")

    assert any("Hysteria rename failed" in error for error in errors)
    assert calls == [("alice", "bob"), ("bob", "alice")]
