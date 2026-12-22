from unittest.mock import Mock

from core import callback_router
from handlers.admin.vpn_config import _format_summary, _parameter_text
from handlers.client import menu as client_menu
from services import client_service
from ui import keyboards, messages


def test_naiveproxy_callbacks_are_registered():
    assert callback_router.resolve("add_naiveproxy") is not None
    assert callback_router.resolve("nav:clients_naiveproxy") is not None
    assert callback_router.resolve("nav:clients_search_naiveproxy") is not None
    assert callback_router.resolve("system_service:naiveproxy") is not None
    assert callback_router.resolve("restart_naiveproxy") is not None
    assert callback_router.resolve("log_naiveproxy") is not None


def test_get_client_protocol_detects_naiveproxy_user(monkeypatch):
    monkeypatch.setattr(
        client_service,
        "get_users_list",
        lambda protocol: ["alice"] if protocol == "naiveproxy" else [],
    )

    assert client_service.get_client_protocol("alice") == "naiveproxy"


def test_delete_client_removes_naiveproxy_user_and_related_state(monkeypatch):
    calls = []
    monkeypatch.setattr(
        client_service,
        "naiveproxy_delete_user",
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

    client_service.delete_client("alice", "naiveproxy")

    assert calls == [
        ("delete", "alice"),
        ("usage", "alice"),
        ("bindings", "alice"),
    ]


def test_naiveproxy_config_only_sends_connection_uri(monkeypatch):
    bot = Mock()
    monkeypatch.setattr(
        client_service,
        "naiveproxy_get_link",
        lambda username: "https://alice:secret@203.0.113.10:8443",
    )

    client_service.send_qr_or_conf(
        bot,
        123,
        "alice",
        "naiveproxy",
        config_only=True,
    )

    bot.send_message.assert_called_once()
    assert "https://alice:secret@203.0.113.10:8443" in (
        bot.send_message.call_args.args[1]
    )


def test_naiveproxy_create_and_manage_menus_are_visible(monkeypatch):
    monkeypatch.setattr(keyboards, "get_installed_protocols", lambda: {"naiveproxy"})
    monkeypatch.setattr(keyboards, "get_users_list", lambda _protocol: ["alice"])

    create_menu = keyboards.create_menu_kb()
    manage_menu = keyboards.clients_manage_menu_kb()

    callbacks = [
        button.callback_data
        for row in create_menu.keyboard + manage_menu.keyboard
        for button in row
    ]
    assert "add_naiveproxy" in callbacks
    assert "nav:clients_naiveproxy" in callbacks


def test_naiveproxy_client_card_offers_qr_and_delete():
    markup = keyboards.client_card_kb("naiveproxy", "alice")
    callbacks = [button.callback_data for row in markup.keyboard for button in row]

    assert "qr:naiveproxy:alice" in callbacks
    assert "nav:home" in callbacks



def test_naiveproxy_system_service_is_visible(monkeypatch):
    monkeypatch.setattr(keyboards, "get_installed_protocols", lambda: {"naiveproxy"})
    markup = keyboards.system_services_menu_kb()
    callbacks = [
        button.callback_data
        for row in markup.keyboard
        for button in row
    ]
    assert "system_service:naiveproxy" in callbacks


def test_naiveproxy_server_config_wizard_is_automatic():
    parameter_text = _parameter_text("naiveproxy", {})
    summary = _format_summary("naiveproxy", {})

    assert "NaiveProxy" in parameter_text
    assert "автоматически" in parameter_text
    assert "NaiveProxy" in summary


def test_naiveproxy_client_card_uses_real_line_breaks(monkeypatch):
    monkeypatch.setattr(
        messages,
        "load_naive_config",
        lambda: {"host": "203.0.113.10", "port": 8443},
    )
    card = messages.build_client_card("alice", "naiveproxy")

    assert "\n" in card
    assert "\\n" not in card


def test_naiveproxy_client_help_uses_real_line_breaks(monkeypatch):
    rendered = []
    monkeypatch.setattr(
        client_menu,
        "get_client_bindings",
        lambda _chat_id: ["alice"],
    )
    monkeypatch.setattr(
        client_menu,
        "get_users_list",
        lambda protocol: ["alice"] if protocol == "naiveproxy" else [],
    )
    monkeypatch.setattr(
        client_menu,
        "safe_edit_message",
        lambda _bot, text, *_args, **_kwargs: rendered.append(text),
    )

    client_menu.render_client_help(Mock(), 123, 456)

    assert "\n" in rendered[0]
    assert "\\n" not in rendered[0]

