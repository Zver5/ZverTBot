"""Tests for the first, read-only VPN adapter migration slice."""

from __future__ import annotations

import pytest

import services.vpn_adapters as adapters
from services.vpn_contracts import VpnProtocol


def test_vless_adapter_returns_deterministic_client_identity_snapshot(monkeypatch):
    monkeypatch.setattr(adapters, "load_xray_config", lambda: {"inbounds": []})
    monkeypatch.setattr(
        adapters,
        "get_vless_inbounds",
        lambda _config: [
            {
                "protocol": "vless",
                "port": 443,
                "settings": {
                    "clients": [
                        {"email": "Zed", "id": "00000000-0000-0000-0000-000000000003"},
                        {
                            "email": "alice",
                            "id": "00000000-0000-0000-0000-000000000001",
                        },
                    ]
                },
            },
            {
                "protocol": "vless",
                "port": 2096,
                "settings": {
                    "clients": [
                        {"email": "Zed", "id": "00000000-0000-0000-0000-000000000003"},
                        {"email": "Bob", "id": "00000000-0000-0000-0000-000000000002"},
                    ]
                },
            },
        ],
    )

    clients = adapters.get_vpn_client_list_service(VpnProtocol.VLESS).list_clients()

    assert [(client.username, client.protocol) for client in clients] == [
        ("alice", VpnProtocol.VLESS),
        ("Bob", VpnProtocol.VLESS),
        ("Zed", VpnProtocol.VLESS),
    ]


def test_awg_adapter_reads_registry_and_rejects_casefold_duplicates(monkeypatch):
    monkeypatch.setattr(
        adapters,
        "load_awg_registry",
        lambda: {
            "Alice": {"pubkey": "public-key-1"},
            "alice": {"pubkey": "public-key-2"},
        },
    )

    with pytest.raises(ValueError, match="ambiguous client identities"):
        adapters.get_vpn_client_list_service(VpnProtocol.AWG).list_clients()


def test_awg_adapter_returns_stable_client_order(monkeypatch):
    monkeypatch.setattr(
        adapters,
        "load_awg_registry",
        lambda: {
            "zeta": {"pubkey": "public-key-z"},
            "Alpha": {"pubkey": "public-key-a"},
            "beta": {"pubkey": "public-key-b"},
        },
    )

    clients = adapters.get_vpn_client_list_service("awg").list_clients()

    assert [client.username for client in clients] == ["Alpha", "beta", "zeta"]


@pytest.mark.parametrize(
    ("protocol", "loader_name"),
    [
        (VpnProtocol.VLESS, "load_xray_config"),
        (VpnProtocol.HYSTERIA, "load_hysteria_config"),
        (VpnProtocol.NAIVEPROXY, "load_naive_config"),
    ],
)
def test_missing_optional_protocol_config_preserves_empty_list_behavior(
    monkeypatch,
    protocol,
    loader_name,
):
    def missing():
        raise FileNotFoundError("configuration is not installed")

    monkeypatch.setattr(adapters, loader_name, missing)

    assert adapters.get_vpn_client_list_service(protocol).list_clients() == ()


def test_naiveproxy_adapter_rejects_malformed_users_section(monkeypatch):
    monkeypatch.setattr(adapters, "load_naive_config", lambda: {"users": []})

    with pytest.raises(ValueError, match="invalid users section"):
        adapters.get_vpn_client_list_service(VpnProtocol.NAIVEPROXY).list_clients()


def test_unknown_protocol_has_explicit_resolution_error():
    with pytest.raises(ValueError, match="Unknown VPN client protocol"):
        adapters.get_vpn_client_list_service("unknown")


def test_adapter_descriptors_advertise_only_client_list_capability():
    for protocol in VpnProtocol:
        adapter = adapters.get_vpn_client_list_service(protocol)
        assert adapter.descriptor.protocol is protocol
        assert adapter.descriptor.supports(adapters.VpnCapability.CLIENT_LIST)
        assert not adapter.descriptor.supports(adapters.VpnCapability.CLIENT_CREATE)



@pytest.mark.parametrize(
    ("names", "message"),
    [
        (
            [
                {"email": "alice", "id": "00000000-0000-0000-0000-000000000001"},
                {"email": "alice", "id": "00000000-0000-0000-0000-000000000002"},
            ],
            "maps to multiple UUIDs",
        ),
        (
            [
                {"email": "alice", "id": "00000000-0000-0000-0000-000000000001"},
                {"email": "bob", "id": "00000000-0000-0000-0000-000000000001"},
            ],
            "conflicting usernames",
        ),
    ],
)
def test_vless_adapter_rejects_conflicting_native_identity(monkeypatch, names, message):
    monkeypatch.setattr(adapters, "load_xray_config", lambda: {"inbounds": []})
    monkeypatch.setattr(
        adapters,
        "get_vless_inbounds",
        lambda _config: [{"settings": {"clients": names}}],
    )

    with pytest.raises(ValueError, match=message):
        adapters.get_vpn_client_list_service(VpnProtocol.VLESS).list_clients()


def test_vless_adapter_rejects_invalid_native_uuid(monkeypatch):
    monkeypatch.setattr(adapters, "load_xray_config", lambda: {"inbounds": []})
    monkeypatch.setattr(
        adapters,
        "get_vless_inbounds",
        lambda _config: [
            {"settings": {"clients": [{"email": "alice", "id": "not-a-uuid"}]}}
        ],
    )

    with pytest.raises(ValueError, match="invalid UUID"):
        adapters.get_vpn_client_list_service(VpnProtocol.VLESS).list_clients()


def test_awg_adapter_rejects_duplicate_native_public_key(monkeypatch):
    monkeypatch.setattr(
        adapters,
        "load_awg_registry",
        lambda: {
            "alice": {"pubkey": "same-public-key"},
            "bob": {"pubkey": "same-public-key"},
        },
    )

    with pytest.raises(ValueError, match="PublicKey is assigned to multiple clients"):
        adapters.get_vpn_client_list_service(VpnProtocol.AWG).list_clients()



def test_hysteria_adapter_returns_protocol_clients(monkeypatch):
    monkeypatch.setattr(adapters, "load_hysteria_config", lambda: {"auth": {}})
    monkeypatch.setattr(
        adapters,
        "get_hysteria_users",
        lambda _config: {"zeta": "password-z", "Alice": "password-a"},
    )

    clients = adapters.get_vpn_client_list_service(VpnProtocol.HYSTERIA).list_clients()

    assert [client.username for client in clients] == ["Alice", "zeta"]


def test_naiveproxy_adapter_returns_protocol_clients(monkeypatch):
    monkeypatch.setattr(
        adapters,
        "load_naive_config",
        lambda: {"users": {"zeta": "password-z", "Alice": "password-a"}},
    )

    clients = adapters.get_vpn_client_list_service(
        VpnProtocol.NAIVEPROXY
    ).list_clients()

    assert [client.username for client in clients] == ["Alice", "zeta"]



def test_vless_adapter_ignores_non_user_rows_without_email(monkeypatch):
    monkeypatch.setattr(adapters, "load_xray_config", lambda: {"inbounds": []})
    monkeypatch.setattr(
        adapters,
        "get_vless_inbounds",
        lambda _config: [
            {
                "settings": {
                    "clients": [
                        {"id": "00000000-0000-0000-0000-000000000001"},
                        None,
                        {
                            "email": "alice",
                            "id": "00000000-0000-0000-0000-000000000002",
                        },
                    ]
                }
            }
        ],
    )

    clients = adapters.get_vpn_client_list_service(VpnProtocol.VLESS).list_clients()

    assert [client.username for client in clients] == ["alice"]
