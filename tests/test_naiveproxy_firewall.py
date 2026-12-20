from pathlib import Path

import pytest

from services.naiveproxy import firewall as fw


def patch_firewall(monkeypatch, path):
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
        fw, "_active_rule_exists", lambda port: port in active
    )
    monkeypatch.setattr(fw, "_add_active_rule", lambda port: active.add(port))
    monkeypatch.setattr(fw, "_delete_active_rule", lambda port: active.discard(port))
    monkeypatch.setattr(
        fw,
        "_insert_after_ssh_rules",
        lambda lines, _ssh, rule: lines + [rule],
    )
    return original, active


def test_prepare_naiveproxy_port_adds_owned_tcp_rule_and_rolls_back(
    monkeypatch, tmp_path
):
    path = tmp_path / "rules.v4"
    original, active = patch_firewall(monkeypatch, path)

    transaction = fw.prepare_naiveproxy_port(None, 8443, path)

    assert 8443 in active
    assert fw._rule_line(8443) in path.read_text(encoding="utf-8")
    assert fw.MANAGED_RULE_COMMENT in fw._rule_line(8443)

    transaction.rollback()

    assert active == set()
    assert path.read_text(encoding="utf-8") == original


def test_commit_port_change_removes_only_old_naiveproxy_rule(monkeypatch, tmp_path):
    path = tmp_path / "rules.v4"
    original, active = patch_firewall(monkeypatch, path)
    old_rule = fw._rule_line(8443)
    old_content = original.replace("COMMIT", f"{old_rule}\nCOMMIT")
    path.write_text(old_content, encoding="utf-8")
    active.add(8443)

    transaction = fw.prepare_naiveproxy_port(8443, 9443, path)
    transaction.commit()

    content = path.read_text(encoding="utf-8")
    assert 8443 not in active
    assert 9443 in active
    assert old_rule not in content
    assert fw._rule_line(9443) in content


def test_prepare_naiveproxy_port_rejects_ssh_conflict(monkeypatch, tmp_path):
    path = tmp_path / "rules.v4"
    patch_firewall(monkeypatch, path)
    monkeypatch.setattr(fw, "_ssh_ports", lambda: {22, 8443})

    with pytest.raises(ValueError, match="SSH"):
        fw.prepare_naiveproxy_port(None, 8443, path)


def test_invalid_naiveproxy_port_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="Invalid TCP port"):
        fw.prepare_naiveproxy_port(None, 70000, tmp_path / "rules.v4")
