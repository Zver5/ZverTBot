from types import SimpleNamespace

from services.hysteria import access_log


def test_get_last_client_ips_parses_addresses_and_latest_ip(monkeypatch):
    output = "\n".join(
        [
            'INFO client connected {"addr":"192.0.2.10:1234","id":"alice"}',
            'INFO client connected {"addr":"[2001:db8::1]:4321","id":"bob"}',
            'INFO client disconnected {"addr":"192.0.2.20:5678","id":"alice"}',
            'INFO client connected {"addr":"invalid:1234","id":"charlie"}',
            'INFO client connected {"addr":"192.0.2.40:1234","id":"alice"}',
        ]
    )

    def fake_run(args, **kwargs):
        assert args[:3] == ["journalctl", "-u", "hysteria-server.service"]
        assert kwargs["timeout"] == 5
        return SimpleNamespace(returncode=0, stdout=output)

    monkeypatch.setattr(access_log.subprocess, "run", fake_run)

    assert access_log.get_last_client_ips(500) == {
        "alice": "192.0.2.40",
        "bob": "2001:db8::1",
    }


def test_get_last_client_ips_handles_journal_failure(monkeypatch):
    def fake_run(*args, **kwargs):
        raise OSError("journalctl unavailable")

    monkeypatch.setattr(access_log.subprocess, "run", fake_run)
    assert access_log.get_last_client_ips() == {}


def test_get_last_client_ips_handles_nonzero_exit(monkeypatch):
    monkeypatch.setattr(
        access_log.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=1, stdout=""),
    )
    assert access_log.get_last_client_ips() == {}
