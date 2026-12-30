"""
Tests for pure client-card message formatting.
"""

from importlib import import_module
from unittest.mock import Mock, patch

import pytest


client_queries = import_module("services.client_queries")
messages = import_module("ui.messages")
ClientCardData = client_queries.ClientCardData
build_client_card = messages.build_client_card


SERVER_IP = "203.0.113.10"


def _card_data(**kwargs):
    return ClientCardData(server_ip=SERVER_IP, **kwargs)


@pytest.mark.parametrize("protocol", ["vless", "awg", "hysteria", "naiveproxy"])
def test_returns_string(protocol):
    with patch("ui.messages.get_client_card_data", return_value=_card_data()):
        result = build_client_card("TestUser", protocol)

    assert isinstance(result, str)
    assert result


def test_card_renderer_uses_service_query_for_requested_identity():
    query = Mock(return_value=_card_data())
    with patch("ui.messages.get_client_card_data", query):
        build_client_card("alice", "vless")

    query.assert_called_once_with("alice", "vless")


def test_vless_contains_protocol_and_username():
    with patch("ui.messages.get_client_card_data", return_value=_card_data()):
        result = build_client_card("MyClient_01", "vless")

    assert "VLESS" in result
    assert "Reality" in result
    assert "MyClient_01" in result


def test_vless_contains_actual_ports_and_sni():
    data = _card_data(
        sni_by_port=(
            (443, "itunes.apple.com"),
            (2096, "speed.cloudflare.com"),
        )
    )
    with patch("ui.messages.get_client_card_data", return_value=data):
        result = build_client_card("TestUser", "vless")

    lines = result.splitlines()
    assert "🔹 SNI: `itunes.apple.com`" in lines
    assert "🔹 SNI: `speed.cloudflare.com`" in lines
    assert f"🌐 *Сервер 1:* `{SERVER_IP}:443`" in lines
    assert f"🌐 *Сервер 2:* `{SERVER_IP}:2096`" in lines


def test_vless_uses_actual_xray_port():
    data = _card_data(sni_by_port=((2053, "itunes.apple.com"),))
    with patch("ui.messages.get_client_card_data", return_value=data):
        result = build_client_card("TestUser", "vless")

    lines = result.splitlines()
    assert f"🌐 *Сервер 1:* `{SERVER_IP}:2053`" in lines
    assert "🔹 SNI: `itunes.apple.com`" in lines
    server_lines = [line for line in lines if line.startswith("🌐 *Сервер ")]
    assert all(":443`" not in line for line in server_lines)
    assert all(":2096`" not in line for line in server_lines)


def test_vless_shows_actual_flow():
    data = _card_data(flow="xtls-rprx-vision")
    with patch("ui.messages.get_client_card_data", return_value=data):
        result = build_client_card("TestUser", "vless")

    assert "🔹 *Flow:* `xtls-rprx-vision`" in result


def test_vless_shows_unset_flow():
    with patch("ui.messages.get_client_card_data", return_value=_card_data()):
        result = build_client_card("TestUser", "vless")

    assert "🔹 *Flow:* не задан" in result


def test_vless_warns_when_flow_cannot_be_determined():
    data = _card_data(flow_error=True)
    with patch("ui.messages.get_client_card_data", return_value=data):
        result = build_client_card("TestUser", "vless")

    assert "⚠️ *Flow:* не удалось определить" in result


def test_awg_contains_protocol_and_username():
    data = _card_data(port=51820, client_ip="10.0.0.2")
    with patch("ui.messages.get_client_card_data", return_value=data):
        result = build_client_card("MyAWGClient", "awg")

    assert "AmneziaWG" in result
    assert "MyAWGClient" in result
    assert f"`{SERVER_IP}:51820`" in result
    assert "`10.0.0.2`" in result


def test_awg_missing_client_shows_na():
    with patch("ui.messages.get_client_card_data", return_value=_card_data()):
        result = build_client_card("NonExistentClient_XYZ", "awg")

    assert "N/A" in result


def test_naiveproxy_card_uses_service_host_and_port():
    data = _card_data(host="proxy.example.com", port=8443)
    with patch("ui.messages.get_client_card_data", return_value=data):
        result = build_client_card("alice", "naiveproxy")

    assert "NaiveProxy" in result
    assert "`proxy.example.com:8443/TCP`" in result


def test_hysteria_card_uses_service_port():
    data = _card_data(port=443)
    with patch("ui.messages.get_client_card_data", return_value=data):
        result = build_client_card("alice", "hysteria")

    assert "Hysteria 2" in result
    assert f"`{SERVER_IP}:443/UDP`" in result
    assert f"`{SERVER_IP}`" in result


def test_awg_card_uses_na_when_port_is_unavailable():
    data = _card_data(client_ip="10.0.0.2")
    with patch("ui.messages.get_client_card_data", return_value=data):
        result = build_client_card("TestUser", "awg")

    assert "AmneziaWG" in result
    assert ":N/A" in result
    assert "10.0.0.2" in result


def test_vless_card_returns_fallback_when_flow_and_sni_are_unavailable():
    with patch("ui.messages.get_client_card_data", return_value=_card_data()):
        result = build_client_card("TestUser", "vless")

    assert result == (
        "✅ *Клиент успешно создан*\n"
        "⚡ *Протокол:* VLESS (Reality)\n"
        "👤 *Имя:* `TestUser`\n"
        "🔹 *Flow:* не задан\n"
    )
