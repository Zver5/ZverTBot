import pytest

from services.awg import ip_manager as im
from services.awg.config_manager import parse_awg_peers
from services.awg.runtime import AwgPeerRuntime


def _peer(ip: str) -> AwgPeerRuntime:
    return AwgPeerRuntime(
        public_key=f"key-{ip}",
        endpoint="",
        allowed_ip=ip,
        rx_bytes=0,
        tx_bytes=0,
        latest_handshake="never",
    )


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


def _interface_only_config() -> str:
    return "[Interface]\nPrivateKey = server-key\nAddress = 10.66.66.1/24\n"


def _config(allowed_ips: str) -> str:
    return (
        _interface_only_config()
        + "\n# Name: config-only\n[Peer]\n"
        + "PublicKey = config-key\n"
        + f"AllowedIPs = {allowed_ips}\n"
    )


def test_get_used_awg_ips_from_registry(monkeypatch):
    monkeypatch.setattr(
        im,
        "load_awg_registry",
        lambda: {
            "user1": {"pubkey": "key1", "ip": "10.66.66.8"},
            "user2": {"pubkey": "key2", "ip": "10.66.66.9"},
        },
    )
    monkeypatch.setattr(im, "load_awg_config", _interface_only_config)
    monkeypatch.setattr(im, "get_runtime_peers_snapshot", lambda: {})

    assert im.get_used_awg_ips() == {"10.66.66.8", "10.66.66.9"}


def test_get_used_awg_ips_from_running_config(monkeypatch):
    monkeypatch.setattr(im, "load_awg_registry", dict)
    monkeypatch.setattr(im, "load_awg_config", _interface_only_config)
    monkeypatch.setattr(
        im,
        "get_runtime_peers_snapshot",
        lambda: {
            "key-20": _peer("10.66.66.20"),
            "key-30": _peer("10.66.66.30"),
        },
    )

    assert im.get_used_awg_ips() == {"10.66.66.20", "10.66.66.30"}


def test_get_used_awg_ips_combines_registry_and_runtime(monkeypatch):
    monkeypatch.setattr(
        im,
        "load_awg_registry",
        lambda: {"user": {"pubkey": "registry-key", "ip": "10.66.66.8"}},
    )
    monkeypatch.setattr(im, "load_awg_config", _interface_only_config)
    monkeypatch.setattr(
        im,
        "get_runtime_peers_snapshot",
        lambda: {"key": _peer("10.66.66.9")},
    )

    assert im.get_used_awg_ips() == {"10.66.66.8", "10.66.66.9"}


def test_find_free_awg_ip(monkeypatch):
    monkeypatch.setattr(
        im,
        "get_used_awg_ips",
        lambda: {"10.66.66.8", "10.66.66.9"},
    )

    assert im.find_free_awg_ip() == "10.66.66.10"


def test_find_free_awg_ip_when_full(monkeypatch):
    used = {f"10.66.66.{i}" for i in range(8, 100)}
    monkeypatch.setattr(im, "get_used_awg_ips", lambda: used)

    assert im.find_free_awg_ip() is None


def test_get_used_awg_ips_runtime_failure_fails_closed(monkeypatch):
    monkeypatch.setattr(
        im,
        "load_awg_registry",
        lambda: {"user1": {"pubkey": "key1", "ip": "10.66.66.8"}},
    )
    monkeypatch.setattr(im, "load_awg_config", _interface_only_config)
    monkeypatch.setattr(im, "get_runtime_peers_snapshot", lambda: None)

    with pytest.raises(RuntimeError, match="refusing IP allocation"):
        im.get_used_awg_ips()


def test_allocator_unions_registry_persistent_config_and_runtime(monkeypatch):
    monkeypatch.setattr(
        im,
        "load_awg_registry",
        lambda: {"registry-only": {"pubkey": "registry-key", "ip": "10.66.66.8"}},
    )
    monkeypatch.setattr(
        im,
        "load_awg_config",
        lambda: _config("10.66.66.9/32, 10.66.66.10/32"),
    )
    monkeypatch.setattr(
        im,
        "get_runtime_peers_snapshot",
        lambda: {
            "runtime-key": _runtime_peer(
                "runtime-key",
                ("10.66.66.11/32",),
            )
        },
    )

    assert im.get_used_awg_ips() == {
        "10.66.66.8",
        "10.66.66.9",
        "10.66.66.10",
        "10.66.66.11",
    }
    assert im.find_free_awg_ip() == "10.66.66.12"


def test_allocator_reserves_config_only_peer_and_entire_allowedips_subnet(
    monkeypatch,
):
    monkeypatch.setattr(im, "load_awg_registry", lambda: {})
    monkeypatch.setattr(
        im,
        "load_awg_config",
        lambda: _config("10.66.66.0/24"),
    )
    monkeypatch.setattr(im, "get_runtime_peers_snapshot", lambda: {})

    assert len(im.get_used_awg_ips()) == 92
    assert im.find_free_awg_ip() is None


def test_allocator_fails_closed_when_runtime_enumeration_is_unavailable(
    monkeypatch,
):
    monkeypatch.setattr(im, "load_awg_registry", lambda: {})
    monkeypatch.setattr(im, "load_awg_config", _interface_only_config)
    monkeypatch.setattr(im, "get_runtime_peers_snapshot", lambda: None)

    with pytest.raises(RuntimeError, match="refusing IP allocation"):
        im.find_free_awg_ip()


def test_allocator_fails_closed_on_malformed_persistent_peer(monkeypatch):
    monkeypatch.setattr(im, "load_awg_registry", lambda: {})
    monkeypatch.setattr(im, "load_awg_config", lambda: _config(""))
    monkeypatch.setattr(im, "get_runtime_peers_snapshot", lambda: {})

    with pytest.raises(RuntimeError, match="no AllowedIPs"):
        im.find_free_awg_ip()


def test_config_parser_preserves_all_allowedips_entries():
    peers = parse_awg_peers(_config("10.66.66.8/32, 10.66.66.0/24"))

    assert len(peers) == 1
    assert peers[0].allowed_ip == "10.66.66.8"
    assert peers[0].allowed_ips == ("10.66.66.8/32", "10.66.66.0/24")


def test_allocator_reserves_legacy_registry_ip_without_public_key(monkeypatch):
    monkeypatch.setattr(
        im,
        "load_awg_registry",
        lambda: {"legacy-user": {"ip": "10.66.66.19"}},
    )
    monkeypatch.setattr(im, "load_awg_config", _interface_only_config)
    monkeypatch.setattr(im, "get_runtime_peers_snapshot", lambda: {})

    assert im.get_used_awg_ips() == {"10.66.66.19"}
