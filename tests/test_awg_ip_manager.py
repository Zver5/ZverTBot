import pytest

from services.awg import ip_manager
from services.awg.config_manager import parse_awg_peers
from services.awg.runtime import AwgPeerRuntime


def _config(allowed_ips: str) -> str:
    return (
        "[Interface]\n"
        "PrivateKey = server-key\n"
        "Address = 10.66.66.1/24\n"
        "ListenPort = 51820\n"
        "\n"
        "# Name: config-only\n"
        "[Peer]\n"
        "PublicKey = config-key\n"
        f"AllowedIPs = {allowed_ips}\n"
    )


def _interface_only_config() -> str:
    return "[Interface]\\nPrivateKey = server-key\\nAddress = 10.66.66.1/24\\n"


def _runtime_peer(public_key: str, allowed_ips: tuple[str, ...]):
    return AwgPeerRuntime(
        public_key=public_key,
        endpoint="",
        allowed_ip=allowed_ips[0].split("/", 1)[0],
        rx_bytes=0,
        tx_bytes=0,
        latest_handshake="never",
        allowed_ips=allowed_ips,
    )


def test_allocator_unions_registry_persistent_config_and_runtime(monkeypatch):
    monkeypatch.setattr(
        ip_manager,
        "load_awg_registry",
        lambda: {"registry-only": {"pubkey": "registry-key", "ip": "10.66.66.8"}},
    )
    monkeypatch.setattr(
        ip_manager,
        "load_awg_config",
        lambda: _config("10.66.66.9/32, 10.66.66.10/32"),
    )
    monkeypatch.setattr(
        ip_manager,
        "get_runtime_peers_snapshot",
        lambda: {"runtime-key": _runtime_peer("runtime-key", ("10.66.66.11/32",))},
    )

    assert ip_manager.get_used_awg_ips() == {
        "10.66.66.8",
        "10.66.66.9",
        "10.66.66.10",
        "10.66.66.11",
    }
    assert ip_manager.find_free_awg_ip() == "10.66.66.12"


def test_allocator_reserves_config_only_peer_and_entire_allowedips_subnet(monkeypatch):
    monkeypatch.setattr(ip_manager, "load_awg_registry", lambda: {})
    monkeypatch.setattr(
        ip_manager,
        "load_awg_config",
        lambda: _config("10.66.66.0/24"),
    )
    monkeypatch.setattr(ip_manager, "get_runtime_peers_snapshot", lambda: {})

    assert len(ip_manager.get_used_awg_ips()) == 92
    assert ip_manager.find_free_awg_ip() is None


def test_allocator_fails_closed_when_runtime_enumeration_is_unavailable(monkeypatch):
    monkeypatch.setattr(ip_manager, "load_awg_registry", lambda: {})
    monkeypatch.setattr(
        ip_manager, "load_awg_config", _interface_only_config
    )
    monkeypatch.setattr(ip_manager, "get_runtime_peers_snapshot", lambda: None)

    with pytest.raises(RuntimeError, match="refusing IP allocation"):
        ip_manager.find_free_awg_ip()


def test_allocator_fails_closed_on_malformed_persistent_peer(monkeypatch):
    monkeypatch.setattr(ip_manager, "load_awg_registry", lambda: {})
    monkeypatch.setattr(
        ip_manager,
        "load_awg_config",
        lambda: _config(""),
    )
    monkeypatch.setattr(ip_manager, "get_runtime_peers_snapshot", lambda: {})

    with pytest.raises(RuntimeError, match="no AllowedIPs"):
        ip_manager.find_free_awg_ip()


def test_config_parser_preserves_all_allowedips_entries():
    peers = parse_awg_peers(_config("10.66.66.8/32, 10.66.66.0/24"))

    assert len(peers) == 1
    assert peers[0].allowed_ip == "10.66.66.8"
    assert peers[0].allowed_ips == ("10.66.66.8/32", "10.66.66.0/24")
