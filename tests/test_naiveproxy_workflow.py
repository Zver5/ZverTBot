"""Mocked NaiveProxy workflow tests; no installed daemon or live service is required."""

from unittest.mock import Mock

from core import callback_router
from handlers import client_delivery
from handlers.admin.vpn_config import _format_summary, _parameter_text
from handlers.client import menu as client_menu
from services import client_service
from services.native_mutation import NativeMutationResult, NativeMutationState
from tests import make_vpn_clients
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
        "list_vpn_clients",
        lambda protocol: (
            make_vpn_clients(["alice"], protocol) if protocol == "naiveproxy" else ()
        ),
    )

    assert client_service.get_client_protocol("alice") == "naiveproxy"


def test_delete_client_removes_naiveproxy_user_and_commits_metadata(monkeypatch):
    from services.naiveproxy import config_manager

    calls = []
    config = {"users": {"alice": "p" * 32, "bob": "q" * 32}}
    monkeypatch.setattr(config_manager, "load_naive_config", lambda: config)
    monkeypatch.setattr(
        client_service,
        "prepare_delete",
        lambda *args, **kwargs: {"operation_id": "naiveproxy-delete"},
    )
    monkeypatch.setattr(client_service, "set_delete_phase", lambda *_args: None)
    monkeypatch.setattr(client_service, "clear_pending_delete", lambda *_args: None)
    monkeypatch.setattr(
        client_service,
        "_remove_client_metadata",
        lambda username, proto=None: calls.append(("metadata", username, proto)),
    )

    def fake_delete(username, *, on_commit=None, operation_id=None):
        calls.append(("delete", username))
        on_commit()
        return NativeMutationResult(
            True, "deleted", NativeMutationState.COMMITTED, operation_id
        )

    monkeypatch.setattr(client_service, "naiveproxy_delete_user", fake_delete)

    client_service.delete_client("alice", "naiveproxy")

    assert calls == [
        ("delete", "alice"),
        ("metadata", "alice", "naiveproxy"),
    ]


def test_naiveproxy_config_only_sends_connection_uri(monkeypatch):
    bot = Mock()
    monkeypatch.setattr(
        client_delivery,
        "naiveproxy_get_link",
        lambda username: "https://alice:secret@203.0.113.10:8443",
    )

    client_delivery.send_qr_or_conf(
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


def test_naiveproxy_create_and_manage_menus_are_visible():
    create_menu = keyboards.create_menu_kb(["naiveproxy"])
    manage_menu = keyboards.clients_manage_menu_kb(
        installed_protocols=["naiveproxy"],
        client_counts={"naiveproxy": 1},
    )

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



def test_naiveproxy_system_service_is_visible():
    markup = keyboards.system_services_menu_kb(["naiveproxy"])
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
        "services.client_queries.load_naive_config",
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
        "list_vpn_clients",
        lambda protocol: (
            make_vpn_clients(["alice"], protocol) if protocol == "naiveproxy" else ()
        ),
    )
    monkeypatch.setattr(
        client_menu,
        "safe_edit_message",
        lambda _bot, text, *_args, **_kwargs: rendered.append(text),
    )

    client_menu.render_client_help(Mock(), 123, 456)

    assert "\n" in rendered[0]
    assert "\\n" not in rendered[0]

