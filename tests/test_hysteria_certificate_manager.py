import grp
import subprocess
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from services.hysteria import certificate_manager as cm


def test_validate_ip_certificate_checks_ip_san_and_expiry(tmp_path, monkeypatch):
    cert = tmp_path / "fullchain.pem"
    cert.write_text("certificate", encoding="utf-8")
    calls = []
    future_expiry = (datetime.now(timezone.utc) + timedelta(days=30)).strftime(
        "notAfter=%b %d %H:%M:%S %Y GMT"
    )

    def fake_run(args, timeout=300):
        calls.append(args)
        if "-checkip" in args:
            return subprocess.CompletedProcess(args, 0, "IP ok", "")
        return subprocess.CompletedProcess(args, 0, future_expiry, "")

    monkeypatch.setattr(cm, "_run", fake_run)

    valid, message = cm.validate_ip_certificate(cert, "198.51.100.10")

    assert valid
    assert "действителен" in message
    assert calls[0][-1] == "198.51.100.10"


def test_validate_ip_certificate_rejects_missing_ip_san(tmp_path, monkeypatch):
    cert = tmp_path / "fullchain.pem"
    cert.write_text("certificate", encoding="utf-8")
    monkeypatch.setattr(
        cm,
        "_run",
        lambda args, timeout=300: subprocess.CompletedProcess(
            args, 1, "", "IP mismatch"
        ),
    )

    valid, message = cm.validate_ip_certificate(cert, "198.51.100.10")

    assert not valid
    assert message == "IP mismatch"


def test_issue_ip_certificate_uses_lets_encrypt_shortlived_ip_profile(monkeypatch):
    calls = []
    monkeypatch.setattr(
        cm,
        "_run",
        lambda args, timeout=300: (
            calls.append(args) or subprocess.CompletedProcess(args, 0, "issued", "")
        ),
    )
    monkeypatch.setattr(cm, "install_issued_certificate", lambda **kwargs: None)

    assert (
        cm.issue_ip_certificate("198.51.100.10", certbot="/opt/certbot")
        == "198.51.100.10"
    )
    args = calls[0]
    assert "--standalone" in args
    assert "--preferred-profile" in args
    assert args[args.index("--preferred-profile") + 1] == "shortlived"
    assert args[args.index("--ip-address") + 1] == "198.51.100.10"


def test_issue_ip_certificate_rejects_ipv6_in_first_release():
    with pytest.raises(ValueError, match="IPv4"):
        cm.issue_ip_certificate("2001:db8::1", certbot="/opt/certbot")


def test_install_issued_certificate_switches_current_symlink_atomically(
    tmp_path, monkeypatch
):
    lineage = tmp_path / "lineage"
    lineage.mkdir()
    (lineage / "fullchain.pem").write_text("certificate", encoding="utf-8")
    (lineage / "privkey.pem").write_text("private-key", encoding="utf-8")
    cert_root = tmp_path / "certs"
    cert_path = cert_root / "current" / "fullchain.pem"
    key_path = cert_root / "current" / "privkey.pem"

    monkeypatch.setattr(cm, "validate_ip_certificate", lambda *_args: (True, "ok"))
    monkeypatch.setattr(grp, "getgrnam", lambda _name: SimpleNamespace(gr_gid=123))
    monkeypatch.setattr(cm.os, "chown", lambda *_args: None)
    monkeypatch.setattr(
        cm,
        "_run",
        lambda args, timeout=300: subprocess.CompletedProcess(
            args,
            0,
            "same-public-key" if "-pubkey" in args or "-pubout" in args else "",
            "",
        ),
    )

    cm.install_issued_certificate(
        ip="198.51.100.10",
        lineage=lineage,
        certificate=cert_path,
        private_key=key_path,
    )

    assert (cert_root / "current").is_symlink()
    assert cert_path.read_text(encoding="utf-8") == "certificate"
    assert key_path.read_text(encoding="utf-8") == "private-key"



def test_http_challenge_port_binds_only_the_challenge_address(monkeypatch):
    calls = []

    class FakeSocket:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def bind(self, address):
            calls.append(address)

    monkeypatch.setattr(cm.socket, "socket", lambda family, kind: FakeSocket())

    cm.check_http_challenge_port("198.51.100.10")

    assert calls == [("198.51.100.10", 80)]


def test_http_challenge_port_reports_address_bind_failure(monkeypatch):
    class FakeSocket:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def bind(self, _address):
            raise OSError("address already in use")

    monkeypatch.setattr(cm.socket, "socket", lambda *_args: FakeSocket())

    with pytest.raises(RuntimeError, match="TCP/80 занят"):
        cm.check_http_challenge_port("198.51.100.10")
