from pathlib import Path

from services.hysteria import firewall as fw


def test_hysteria_rule_lines_are_protocol_specific():
    assert "-p udp" in fw._rule_line(26882, "udp")
    assert "--dport 26882" in fw._rule_line(26882, "udp")
    assert "ZverTBot-Hysteria" in fw._rule_line(26882, "udp")
    assert "-p tcp" in fw._rule_line(80, "tcp")


def test_prepare_hysteria_port_adds_udp_and_acme_rules(monkeypatch, tmp_path):
    path = tmp_path / "rules.v4"
    original = (
        "*filter\n:INPUT DROP [0:0]\n:FORWARD ACCEPT [0:0]\n"
        ":OUTPUT ACCEPT [0:0]\nCOMMIT\n"
    )
    path.write_text(original, encoding="utf-8")
    active = set()

    monkeypatch.setattr(fw, "_load_persistent_rules", lambda _path: path.read_text())
    monkeypatch.setattr(fw, "_ssh_ports", lambda: {22})
    monkeypatch.setattr(fw, "_validate_ssh_access", lambda *_args: None)
    monkeypatch.setattr(
        fw,
        "_active_rule_exists",
        lambda port, protocol="udp": (protocol, port) in active,
    )
    monkeypatch.setattr(
        fw,
        "_add_active_rule",
        lambda port, protocol="udp": active.add((protocol, port)),
    )
    monkeypatch.setattr(
        fw,
        "_delete_active_rule",
        lambda port, protocol="udp": active.discard((protocol, port)),
    )
    monkeypatch.setattr(
        fw,
        "_insert_after_ssh_rules",
        lambda lines, _ssh, rule: lines + [rule],
    )

    transaction = fw.prepare_hysteria_port(None, 26882, path)

    assert ("udp", 26882) in active
    assert ("tcp", 80) in active
    content = path.read_text(encoding="utf-8")
    assert fw._rule_line(26882, "udp") in content
    assert fw._rule_line(80, "tcp") in content

    transaction.rollback()

    assert active == set()
    assert path.read_text(encoding="utf-8") == original


def test_firewall_rejects_invalid_port():
    import pytest

    with pytest.raises(ValueError, match="Invalid UDP port"):
        fw.prepare_hysteria_port(None, 70000, Path("/not-used"))
