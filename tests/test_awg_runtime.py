import subprocess

import pytest

import services.awg.runtime as awg_runtime
from services.awg.runtime import (
    AwgPeerRuntime,
    _parse_show_output,
    extract_endpoint_ip,
    get_latest_handshakes_snapshot,
    get_runtime_peers_snapshot,
)


def test_extract_endpoint_ip():
    assert extract_endpoint_ip("192.0.2.10:51820") == "192.0.2.10"
    assert extract_endpoint_ip("[2001:db8::10]:51820") == "2001:db8::10"
    assert extract_endpoint_ip("192.0.2.10") == "192.0.2.10"
    assert extract_endpoint_ip("(none)") is None
    assert extract_endpoint_ip("") is None


def test_parse_show_output():
    output = """
interface: awg0
  public key: SERVERKEY
  listening port: 51820
peer: KEY1
  endpoint: 192.0.2.10:51820
  allowed ips: 10.66.66.20/32
  latest handshake: 1 minute, 2 seconds ago
  transfer: 1.5 MiB received, 2 KiB sent
peer: KEY2
  endpoint: (none)
  allowed ips: 10.66.66.30/32
  latest handshake: never
  transfer: 500 B received, 3 GiB sent
"""

    result = _parse_show_output(output)

    assert result == {
        "KEY1": AwgPeerRuntime(
            public_key="KEY1",
            endpoint="192.0.2.10:51820",
            allowed_ip="10.66.66.20",
            rx_bytes=1572864,
            tx_bytes=2048,
            latest_handshake="1 minute, 2 seconds ago",
            allowed_ips=("10.66.66.20/32",),
        ),
        "KEY2": AwgPeerRuntime(
            public_key="KEY2",
            endpoint="",
            allowed_ip="10.66.66.30",
            rx_bytes=500,
            tx_bytes=3221225472,
            latest_handshake="never",
            allowed_ips=("10.66.66.30/32",),
        ),
    }



def test_parse_show_output_accepts_native_optional_fields_and_omitted_zero_transfer():
    output = (
        "interface: awg0\n"
        "  public key: SERVERKEY\n"
        "  private key: (hidden)\n"
        "  listening port: 51820\n"
        "  fwmark: off\n"
        "  jc: 4\n"
        "  jmin: 40\n"
        "  jmax: 70\n"
        "  s1: 1\n"
        "  s2: 2\n"
        "  s3: 3\n"
        "  s4: 4\n"
        "  h1: 1\n"
        "  h2: 2\n"
        "  h3: 3\n"
        "  h4: 4\n"
        "  i1: <b 0x1234>\n"
        "  header protection key: (hidden)\n"
        "  content padding addition: 1-2\n"
        "  rekey after time: 10-20\n"
        "  rekey timeout: 5-10\n"
        "  reject after time: 30-40\n"
        "  keepalive timeout: 10-20\n"
        "  max handshake attempts: 5-10\n"
        "  random trailers: on\n"
        "  disable cookies: off\n"
        "peer: KEY1\n"
        "  allowed ips: 10.66.66.20/32\n"
    )

    result = _parse_show_output(output)

    assert result["KEY1"].rx_bytes == 0
    assert result["KEY1"].tx_bytes == 0
    assert result["KEY1"].latest_handshake == "never"


def test_parse_show_output_rejects_malformed_peer_data():
    output = """
interface: awg0
  public key: SERVERKEY
  listening port: 51820
peer: KEY1
  allowed ips: 10.66.66.20/32
  transfer: invalid
"""

    with pytest.raises(ValueError, match="transfer"):
        _parse_show_output(output)


def test_parse_show_output_preserves_all_allowed_ips():
    output = """
interface: awg0
  public key: SERVERKEY
  listening port: 51820
peer: KEY1
  allowed ips: 10.66.66.20/32, 10.66.66.0/24
  transfer: 0 B received, 0 B sent
"""

    peer = _parse_show_output(output)["KEY1"]
    assert peer.allowed_ip == "10.66.66.20"
    assert peer.allowed_ips == ("10.66.66.20/32", "10.66.66.0/24")


def test_parse_show_output_rejects_empty_or_unrecognized_interface():
    with pytest.raises(ValueError, match="empty"):
        _parse_show_output("")

    with pytest.raises(ValueError, match="interface header"):
        _parse_show_output("peer: KEY1\n  allowed ips: 10.66.66.20/32")


def test_get_runtime_peers_snapshot(monkeypatch):
    completed = subprocess.CompletedProcess(
        args=["awg", "show", "awg0"],
        returncode=0,
        stdout=(
            "interface: awg0\n"
            "  public key: SERVERKEY\n"
            "  listening port: 51820\n"
            "peer: KEY1\n"
            "  allowed ips: 10.66.66.20/32\n"
            "  transfer: 0 B received, 0 B sent\n"
        ),
        stderr="",
    )

    monkeypatch.setattr(
        "services.awg.runtime.subprocess.run",
        lambda *args, **kwargs: completed,
    )

    result = get_runtime_peers_snapshot()

    assert result["KEY1"].allowed_ip == "10.66.66.20"


def test_get_runtime_peers_snapshot_returns_none_on_command_failure(monkeypatch):
    def raise_error(*args, **kwargs):
        raise subprocess.CalledProcessError(1, args[0])

    monkeypatch.setattr(
        "services.awg.runtime.subprocess.run",
        raise_error,
    )

    assert get_runtime_peers_snapshot() is None


def test_get_runtime_peers_snapshot_returns_none_on_timeout(monkeypatch):
    def raise_error(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], 5)

    monkeypatch.setattr(
        "services.awg.runtime.subprocess.run",
        raise_error,
    )

    assert get_runtime_peers_snapshot() is None


def test_get_latest_handshakes_snapshot(monkeypatch):
    completed = subprocess.CompletedProcess(
        args=["awg", "show", "awg0", "latest-handshakes"],
        returncode=0,
        stdout="KEY1\t1757800000\nKEY2\t1757800010\n",
        stderr="",
    )

    monkeypatch.setattr(
        "services.awg.runtime.subprocess.run",
        lambda *args, **kwargs: completed,
    )

    assert get_latest_handshakes_snapshot() == {
        "KEY1": 1757800000,
        "KEY2": 1757800010,
    }


def test_get_latest_handshakes_snapshot_rejects_invalid_lines(monkeypatch):
    completed = subprocess.CompletedProcess(
        args=["awg", "show", "awg0", "latest-handshakes"],
        returncode=0,
        stdout="KEY1\t123\ninvalid\nKEY2\tnot-a-number\n",
        stderr="",
    )

    monkeypatch.setattr(
        "services.awg.runtime.subprocess.run",
        lambda *args, **kwargs: completed,
    )

    assert awg_runtime.get_latest_handshakes_snapshot() is None


def test_get_latest_handshakes_snapshot_returns_valid_empty_and_data(monkeypatch):
    completed = subprocess.CompletedProcess(
        args=["awg", "show", "awg0", "latest-handshakes"],
        returncode=0,
        stdout="KEY1\t123\nKEY2\t0\n",
        stderr="",
    )
    monkeypatch.setattr(
        "services.awg.runtime.subprocess.run",
        lambda *args, **kwargs: completed,
    )
    assert awg_runtime.get_latest_handshakes_snapshot() == {
        "KEY1": 123,
        "KEY2": 0,
    }

    completed.stdout = ""
    assert awg_runtime.get_latest_handshakes_snapshot() == {}


def test_get_latest_handshakes_snapshot_returns_none_on_failure(monkeypatch):
    monkeypatch.setattr(
        "services.awg.runtime.subprocess.run",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            subprocess.CalledProcessError(1, args[0])
        ),
    )

    assert get_latest_handshakes_snapshot() is None


def test_is_awg_installed(monkeypatch):
    monkeypatch.setattr(
        awg_runtime.shutil,
        "which",
        lambda command: "/usr/bin/awg" if command == "awg" else None,
    )

    class Result:
        stdout = "awg-quick@.service disabled enabled\n"
        returncode = 0

    monkeypatch.setattr(awg_runtime.subprocess, "run", lambda *args, **kwargs: Result())

    assert awg_runtime.is_awg_installed() is True


def test_is_awg_installed_without_systemd_template(monkeypatch):
    monkeypatch.setattr(
        awg_runtime.shutil,
        "which",
        lambda command: "/usr/bin/awg" if command == "awg" else None,
    )

    class Result:
        stdout = "awg-quick.target static -\n"
        returncode = 0

    monkeypatch.setattr(awg_runtime.subprocess, "run", lambda *args, **kwargs: Result())

    assert awg_runtime.is_awg_installed() is False

def test_get_runtime_peers_snapshot_distinguishes_empty_from_unavailable(monkeypatch):
    valid_empty = (
        "interface: awg0\n"
        "  public key: SERVERKEY\n"
        "  listening port: 51820\n"
    )
    monkeypatch.setattr(
        awg_runtime, "get_interface_output", lambda _interface: valid_empty
    )
    assert awg_runtime.get_runtime_peers_snapshot() == {}

    monkeypatch.setattr(awg_runtime, "get_interface_output", lambda _interface: "")
    with pytest.raises(ValueError, match="empty"):
        awg_runtime.get_runtime_peers_snapshot()

    monkeypatch.setattr(awg_runtime, "get_interface_output", lambda _interface: None)
    assert awg_runtime.get_runtime_peers_snapshot() is None


def test_parse_show_output_rejects_unrecognized_interface_and_peer_fields():
    with pytest.raises(ValueError, match="unknown field"):
        _parse_show_output(
            "interface: awg0\n"
            "public key: SERVERKEY\n"
            "listening port: 51820\n"
            "unexpected: value\n"
        )
    with pytest.raises(ValueError, match="unknown field"):
        _parse_show_output(
            "interface: awg0\n"
            "public key: SERVERKEY\n"
            "listening port: 51820\n"
            "peer: KEY1\n"
            "allowed ips: 10.66.66.20/32\n"
            "transfer: 0 B received, 0 B sent\n"
            "unexpected: value\n"
        )
