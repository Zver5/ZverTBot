from types import SimpleNamespace

import pytest

import services.system as system


@pytest.mark.parametrize(
    ("service_name", "unit"),
    [
        ("stats_http", "stats-http.service"),
        ("vps_monitor", "zvertbot-vps-monitor.service"),
    ],
)
def test_get_service_logs_supports_monitoring_services(monkeypatch, service_name, unit):
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(stdout="service logs", stderr="", returncode=0)

    monkeypatch.setattr(system.subprocess, "run", fake_run)

    result = system.get_service_logs(service_name)

    assert "service logs" in result
    assert calls
    assert "journalctl" in calls[0][0]
    assert unit in calls[0][0]
