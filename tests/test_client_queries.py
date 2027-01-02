import ast
from importlib import import_module
from pathlib import Path
from unittest.mock import Mock

import pytest

from tests import make_vpn_clients

client_queries = import_module("services.client_queries")


def test_ui_renderers_and_core_authorization_respect_layer_boundaries():
    from core import callback_access
    from ui import client_menu, messages

    for module in (client_menu, messages):
        tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
        imports = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.append(node.module)

        assert "data.storage" not in imports
        assert not any(
            name.startswith(
                (
                    "services.awg.config_manager",
                    "services.hysteria.config_manager",
                    "services.naiveproxy.config_manager",
                    "services.xray.config_manager",
                    "services.xray.link_generator",
                )
            )
            for name in imports
        )

    core_tree = ast.parse(
        Path(callback_access.__file__).read_text(encoding="utf-8")
    )
    core_imports = [
        node.module
        for node in ast.walk(core_tree)
        if isinstance(node, ast.ImportFrom) and node.module
    ]
    assert not any(name.startswith("ui.") for name in core_imports)


def test_client_menu_snapshot_reads_each_source_once(monkeypatch):
    calls = []
    users = {
        "vless": ["alice"],
        "awg": ["bob"],
        "hysteria": [],
        "naiveproxy": [],
    }
    monkeypatch.setattr(
        client_queries,
        "get_client_bindings",
        lambda chat_id: calls.append(("bindings", chat_id)) or ["alice"],
    )
    monkeypatch.setattr(
        client_queries,
        "list_vpn_clients",
        lambda protocol: (
            calls.append(("users", protocol))
            or make_vpn_clients(users[protocol], protocol)
        ),
    )

    snapshot = client_queries.get_client_menu_snapshot(123)

    assert snapshot.client_names == ("alice",)
    assert snapshot.single_client_protocol == "vless"
    assert snapshot.vless_users == ("alice",)
    assert snapshot.awg_users == ("bob",)
    assert calls == [
        ("bindings", "123"),
        ("users", "vless"),
        ("users", "awg"),
        ("users", "hysteria"),
        ("users", "naiveproxy"),
    ]



def test_client_menu_snapshot_rejects_account_in_multiple_protocols(monkeypatch):
    monkeypatch.setattr(client_queries, "get_client_bindings", lambda _chat: ["alice"])
    monkeypatch.setattr(
        client_queries,
        "list_vpn_clients",
        lambda protocol: make_vpn_clients(["alice"], protocol),
    )

    with pytest.raises(ValueError, match="одновременно присутствует"):
        client_queries.get_client_menu_snapshot("123")



def test_naiveproxy_card_data_comes_from_service_config(monkeypatch):
    monkeypatch.setattr(client_queries, "SERVER_IP", "203.0.113.10")
    monkeypatch.setattr(
        client_queries,
        "load_naive_config",
        lambda: {"host": "proxy.example.com", "port": 8443},
    )

    data = client_queries.get_client_card_data("alice", "naiveproxy")

    assert data.server_ip == "203.0.113.10"
    assert data.host == "proxy.example.com"
    assert data.port == 8443



def test_hysteria_card_data_falls_back_when_config_is_unavailable(monkeypatch):
    monkeypatch.setattr(client_queries, "SERVER_IP", "203.0.113.10")
    monkeypatch.setattr(
        client_queries,
        "load_hysteria_config",
        Mock(side_effect=RuntimeError("config unavailable")),
    )

    data = client_queries.get_client_card_data("alice", "hysteria")

    assert data.server_ip == "203.0.113.10"
    assert data.port == "N/A"



def test_vless_card_data_returns_flow_and_sorted_sni(monkeypatch):
    monkeypatch.setattr(client_queries, "SERVER_IP", "203.0.113.10")
    monkeypatch.setattr(
        client_queries,
        "xray_get_flow_by_username",
        lambda _username: "xtls-rprx-vision",
    )
    monkeypatch.setattr(
        client_queries,
        "xray_get_sni_by_port",
        lambda: {2096: "cloudflare.com", 443: "apple.com"},
    )

    data = client_queries.get_client_card_data("alice", "vless")

    assert data.flow == "xtls-rprx-vision"
    assert data.flow_error is False
    assert data.sni_by_port == ((443, "apple.com"), (2096, "cloudflare.com"))



def test_vless_card_data_distinguishes_flow_error_from_unset(monkeypatch):
    monkeypatch.setattr(
        client_queries,
        "xray_get_flow_by_username",
        Mock(side_effect=ValueError("inconsistent flow")),
    )
    monkeypatch.setattr(
        client_queries,
        "xray_get_sni_by_port",
        Mock(side_effect=RuntimeError("config unavailable")),
    )

    data = client_queries.get_client_card_data("alice", "vless")

    assert data.flow is None
    assert data.flow_error is True
    assert data.sni_by_port == ()



def test_awg_card_data_reads_registry_and_port(monkeypatch):
    monkeypatch.setattr(client_queries, "SERVER_IP", "203.0.113.10")
    monkeypatch.setattr(
        client_queries,
        "load_awg_registry",
        lambda: {"alice": {"ip": "10.66.66.10"}},
    )
    monkeypatch.setattr(client_queries, "get_awg_port", lambda: 51820)

    data = client_queries.get_client_card_data("alice", "awg")

    assert data.server_ip == "203.0.113.10"
    assert data.port == 51820
    assert data.client_ip == "10.66.66.10"



def test_awg_card_data_returns_na_when_port_lookup_fails(monkeypatch):
    monkeypatch.setattr(client_queries, "load_awg_registry", lambda: {})
    monkeypatch.setattr(
        client_queries,
        "get_awg_port",
        Mock(side_effect=OSError("config unavailable")),
    )

    data = client_queries.get_client_card_data("missing", "awg")

    assert data.port == "N/A"
    assert data.client_ip == "N/A"
