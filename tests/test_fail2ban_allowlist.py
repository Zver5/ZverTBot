from unittest.mock import Mock

import services.fail2ban as fail2ban


def _mock_live_allowlist(monkeypatch, entries):
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        if command == ["fail2ban-client", "status"]:
            return Mock(
                returncode=0,
                stdout="Status\n|- Number of jail: 1\n|- Jail list: sshd\n",
                stderr="",
            )
        if command == ["fail2ban-client", "get", "sshd", "ignoreip"]:
            return Mock(returncode=0, stdout=" ".join(entries), stderr="")
        if command == ["fail2ban-client", "reload"]:
            return Mock(returncode=0, stdout="OK", stderr="")
        raise AssertionError(command)

    monkeypatch.setattr(fail2ban.subprocess, "run", run)
    return calls


def test_get_allowlist_reads_active_ignoreip_when_no_override(tmp_path, monkeypatch):
    monkeypatch.setattr(
        fail2ban,
        "FAIL2BAN_ALLOWLIST_CONFIG",
        tmp_path / "99-zvertbot-allowlist.local",
    )
    _mock_live_allowlist(monkeypatch, ["127.0.0.0/8", "::1", "203.0.113.4"])

    assert fail2ban.get_fail2ban_allowlist() == [
        "127.0.0.0/8",
        "203.0.113.4",
        "::1",
    ]


def test_add_allowlist_entry_persists_and_reloads(tmp_path, monkeypatch):
    path = tmp_path / "jail.d" / "99-zvertbot-allowlist.local"
    monkeypatch.setattr(fail2ban, "FAIL2BAN_ALLOWLIST_CONFIG", path)
    calls = _mock_live_allowlist(monkeypatch, ["127.0.0.0/8", "::1"])

    ok, message = fail2ban.add_fail2ban_allowlist_entry("203.0.113.7")

    assert ok is True
    assert "сохранён" in message
    assert "203.0.113.7" in path.read_text(encoding="utf-8")
    assert "[DEFAULT]" in path.read_text(encoding="utf-8")
    assert calls[-1] == ["fail2ban-client", "reload"]


def test_remove_allowlist_entry_preserves_other_entries(tmp_path, monkeypatch):
    path = tmp_path / "99-zvertbot-allowlist.local"
    path.write_text(
        "# Managed by ZverTBot\n[DEFAULT]\nignoreip = 127.0.0.0/8 203.0.113.7\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(fail2ban, "FAIL2BAN_ALLOWLIST_CONFIG", path)
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        return Mock(returncode=0, stdout="OK", stderr="")

    monkeypatch.setattr(fail2ban.subprocess, "run", run)

    ok, _ = fail2ban.remove_fail2ban_allowlist_entry("203.0.113.7")

    assert ok is True
    content = path.read_text(encoding="utf-8")
    assert "127.0.0.0/8" in content
    assert "203.0.113.7" not in content
    assert calls == [["fail2ban-client", "reload"]]


def test_allowlist_rejects_invalid_input_without_subprocess(tmp_path, monkeypatch):
    monkeypatch.setattr(
        fail2ban,
        "FAIL2BAN_ALLOWLIST_CONFIG",
        tmp_path / "99-zvertbot-allowlist.local",
    )
    monkeypatch.setattr(
        fail2ban.subprocess,
        "run",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("unexpected call")
        ),
    )

    ok, message = fail2ban.add_fail2ban_allowlist_entry("not-an-ip")

    assert ok is False
    assert "CIDR" in message or "адрес" in message
    assert not (tmp_path / "99-zvertbot-allowlist.local").exists()


def test_reload_failure_restores_previous_override(tmp_path, monkeypatch):
    path = tmp_path / "99-zvertbot-allowlist.local"
    original = "[DEFAULT]\nignoreip = 127.0.0.0/8\n"
    path.write_text(original, encoding="utf-8")
    monkeypatch.setattr(fail2ban, "FAIL2BAN_ALLOWLIST_CONFIG", path)
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        if len(calls) == 1:
            return Mock(returncode=1, stdout="", stderr="bad config")
        return Mock(returncode=0, stdout="OK", stderr="")

    monkeypatch.setattr(fail2ban.subprocess, "run", run)

    ok, message = fail2ban.add_fail2ban_allowlist_entry("203.0.113.9")

    assert ok is False
    assert "восстановлен" in message
    assert path.read_text(encoding="utf-8") == original
    assert calls == [
        ["fail2ban-client", "reload"],
        ["fail2ban-client", "reload"],
    ]


def test_live_allowlist_read_failure_aborts_safe_update(tmp_path, monkeypatch):
    monkeypatch.setattr(
        fail2ban,
        "FAIL2BAN_ALLOWLIST_CONFIG",
        tmp_path / "99-zvertbot-allowlist.local",
    )

    def run(command, **kwargs):
        if command == ["fail2ban-client", "status"]:
            return Mock(
                returncode=0,
                stdout="Status\n|- Jail list: sshd\n",
                stderr="",
            )
        return Mock(returncode=1, stdout="", stderr="read failed")

    monkeypatch.setattr(fail2ban.subprocess, "run", run)

    ok, message = fail2ban.add_fail2ban_allowlist_entry("203.0.113.10")

    assert ok is False
    assert "ignoreip" in message
    assert not (tmp_path / "99-zvertbot-allowlist.local").exists()
