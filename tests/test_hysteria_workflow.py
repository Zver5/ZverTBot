"""Mocked Hysteria workflow tests; no installed daemon or live service is required."""

from unittest.mock import Mock

import pytest

from core import callback_router
from handlers import client_delivery
from services import client_service
from services.native_mutation import NativeMutationResult, NativeMutationState
from tests import make_vpn_clients
from ui import keyboards


@pytest.fixture
def _isolated_client_rename(monkeypatch):
    monkeypatch.setattr(
        client_service, "load_usage_strict", lambda: {"clients": {}}
    )
    monkeypatch.setattr(
        client_service, "get_service_state", lambda _service: "active"
    )
    monkeypatch.setattr(
        client_service,
        "prepare_client_rename",
        lambda *_args, **_kwargs: {"operation_id": "test-operation"},
    )
    monkeypatch.setattr(
        client_service, "clear_pending_client_rename", lambda *_args: None
    )
    monkeypatch.setattr(
        client_service, "recover_pending_client_rename", lambda: False
    )


def test_hysteria_callbacks_are_registered():
    assert callback_router.resolve("add_hysteria") is not None
    assert callback_router.resolve("nav:clients_hysteria") is not None
    assert callback_router.resolve("nav:clients_search_hysteria") is not None


def test_get_client_protocol_detects_hysteria_user(monkeypatch):
    monkeypatch.setattr(
        client_service,
        "list_vpn_clients",
        lambda protocol: (
            make_vpn_clients(["alice"], protocol) if protocol == "hysteria" else ()
        ),
    )

    assert client_service.get_client_protocol("alice") == "hysteria"


def test_delete_client_removes_hysteria_user_and_commits_metadata(monkeypatch):
    from services.hysteria import config_manager

    calls = []
    config = {"auth": {"type": "userpass", "userpass": {"alice": "secret"}}}
    monkeypatch.setattr(config_manager, "load_hysteria_config", lambda: config)
    monkeypatch.setattr(
        config_manager,
        "get_hysteria_users",
        lambda current: current["auth"]["userpass"],
    )
    monkeypatch.setattr(
        client_service,
        "prepare_delete",
        lambda *args, **kwargs: {"operation_id": "hysteria-delete"},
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

    monkeypatch.setattr(client_service, "hysteria_delete_user", fake_delete)

    client_service.delete_client("alice", "hysteria")

    assert calls == [
        ("delete", "alice"),
        ("metadata", "alice", "hysteria"),
    ]


def test_hysteria_config_only_sends_connection_uri(monkeypatch):
    bot = Mock()
    monkeypatch.setattr(
        client_delivery,
        "hysteria_get_link",
        lambda username: (
            f"hysteria2://{username}:secret@203.0.113.10:26882/?sni=203.0.113.10"
        ),
    )

    client_delivery.send_qr_or_conf(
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


def test_hysteria_create_and_manage_menus_are_visible():
    create_menu = keyboards.create_menu_kb(["hysteria"])
    manage_menu = keyboards.clients_manage_menu_kb(
        installed_protocols=["hysteria"],
        client_counts={"hysteria": 1},
    )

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


def test_rename_hysteria_only_client_works_without_xray_config(
    monkeypatch, _isolated_client_rename
):
    calls = []
    monkeypatch.setattr(
        client_service,
        "list_vpn_clients",
        lambda protocol: (
            make_vpn_clients(["alice"], protocol) if protocol == "hysteria" else ()
        ),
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
        lambda old, new, **kwargs: (
            calls.append(("hysteria", old, new))
            or NativeMutationResult(
                True, "ok", NativeMutationState.COMMITTED, kwargs.get("operation_id")
            )
        ),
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


def test_failed_hysteria_rename_rolls_back_usage(monkeypatch, _isolated_client_rename):
    calls = []
    monkeypatch.setattr(
        client_service,
        "list_vpn_clients",
        lambda protocol: (
            make_vpn_clients(["alice"], protocol) if protocol == "hysteria" else ()
        ),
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
        lambda _old, _new, **kwargs: NativeMutationResult(
            False,
            "rename failed",
            NativeMutationState.NOT_COMMITTED,
            kwargs.get("operation_id"),
        ),
    )
    monkeypatch.setattr("utils.validators.is_username_unique_vless", lambda _name: True)
    monkeypatch.setattr("utils.validators.is_username_unique_awg", lambda _name: True)
    monkeypatch.setattr(
        "utils.validators.is_username_unique_hysteria",
        lambda _name: True,
    )

    errors = client_service.rename_client("alice", "bob")

    assert any("Hysteria" in error for error in errors)
    assert calls == [("alice", "bob"), ("bob", "alice")]
