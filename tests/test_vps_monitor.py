import json
import subprocess
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from services.vps_monitor import (
    CRITICAL_COMPONENTS,
    DATA_COLLECTORS,
    OPTIONAL_COMPONENTS,
    ExternalHttpMonitor,
    MonitorCategory,
    MonitorFailure,
    MonitorResult,
    MonitorState,
    StateTransition,
    _normalize_http_url,
    check_all,
    check_awg_service,
    check_backup,
    check_backup_cloud,
    check_external_monitor,
    check_external_monitors,
    check_fail2ban,
    check_long_running_service,
    check_ssh,
    check_stats_http,
    check_xray,
    component_category,
    transition_state,
)


def completed(stdout="", returncode=0):
    return type(
        "Completed",
        (),
        {"stdout": stdout, "returncode": returncode},
    )()


def test_monitoring_classification_is_fixed():
    assert CRITICAL_COMPONENTS == {"zvertbot", "stats-http"}
    assert OPTIONAL_COMPONENTS == {
        "backup",
        "backup_cloud",
        "xray",
        "awg",
        "hysteria",
        "naiveproxy",
        "ssh",
        "fail2ban",
    }
    assert DATA_COLLECTORS == {
        "xray-traffic-collect",
        "geoip-collect",
    }


@pytest.mark.parametrize(
    ("name", "category"),
    [
        ("zvertbot", MonitorCategory.CRITICAL),
        ("stats-http", MonitorCategory.CRITICAL),
        ("backup", MonitorCategory.OPTIONAL),
        ("backup_cloud", MonitorCategory.OPTIONAL),
        ("xray", MonitorCategory.OPTIONAL),
        ("awg", MonitorCategory.OPTIONAL),
        ("hysteria", MonitorCategory.OPTIONAL),
        ("ssh", MonitorCategory.OPTIONAL),
        ("fail2ban", MonitorCategory.OPTIONAL),
        ("xray-traffic-collect", MonitorCategory.DATA_COLLECTOR),
        ("geoip-collect", MonitorCategory.DATA_COLLECTOR),
    ],
)
def test_component_category(name, category):
    assert component_category(name) == category


def test_unknown_component_is_rejected():
    with pytest.raises(ValueError, match="Unknown monitoring component"):
        component_category("unknown")


@pytest.mark.parametrize(
    ("previous", "healthy", "current", "notify"),
    [
        (MonitorState.UP, True, MonitorState.UP, False),
        (MonitorState.UP, False, MonitorState.DOWN, True),
        (MonitorState.DOWN, False, MonitorState.DOWN, False),
        (MonitorState.DOWN, True, MonitorState.UP, True),
    ],
)
def test_state_transition(previous, healthy, current, notify):
    assert transition_state(previous, healthy) == StateTransition(
        previous,
        current,
        notify,
    )


def test_monitor_result_preserves_details():
    result = MonitorResult(
        name="backup",
        category=MonitorCategory.OPTIONAL,
        healthy=False,
        details="last run failed",
    )

    assert result.name == "backup"
    assert result.category == MonitorCategory.OPTIONAL
    assert result.healthy is False
    assert result.details == "last run failed"


@patch("services.vps_monitor._systemctl")
def test_long_running_active_service_is_healthy(mock_systemctl):
    mock_systemctl.side_effect = [
        completed("stats-http.service enabled\n"),
        completed("active\n"),
    ]

    result = check_long_running_service(
        "stats-http",
        MonitorCategory.CRITICAL,
    )

    assert result.healthy is True
    assert result.details == "active"


@patch("services.vps_monitor._systemctl")
def test_long_running_inactive_critical_service_is_down(mock_systemctl):
    mock_systemctl.side_effect = [
        completed("zvertbot.service enabled\n"),
        completed("inactive\n"),
    ]

    result = check_long_running_service(
        "zvertbot",
        MonitorCategory.CRITICAL,
    )

    assert result.healthy is False
    assert "inactive" in result.details


@patch("services.vps_monitor._systemctl")
def test_missing_optional_service_is_skipped(mock_systemctl):
    mock_systemctl.return_value = completed("")

    result = check_long_running_service(
        "xray",
        MonitorCategory.OPTIONAL,
    )

    assert result.skipped is True
    assert result.healthy is True
    assert result.failure is None
    assert result.details == "service not installed"


def test_missing_optional_service_can_be_explicitly_down():
    with patch(
        "services.vps_monitor._systemctl",
        return_value=completed(""),
    ):
        result = check_long_running_service(
            "custom-agent",
            MonitorCategory.OPTIONAL,
            missing_is_healthy=False,
        )

    assert result.healthy is False
    assert result.skipped is False
    assert result.failure == MonitorFailure.NOT_INSTALLED


@patch("services.vps_monitor._systemctl")
def test_missing_critical_service_is_down(mock_systemctl):
    mock_systemctl.return_value = completed("")

    result = check_long_running_service(
        "stats-http",
        MonitorCategory.CRITICAL,
    )

    assert result.healthy is False
    assert result.details == "service not installed"


@patch("services.vps_monitor._systemctl")
def test_stats_http_checks_http_endpoint(mock_systemctl):
    mock_systemctl.side_effect = [
        completed("stats-http.service enabled\n"),
        completed("active\n"),
    ]

    with patch(
        "services.vps_monitor._http_check",
        return_value=(True, "HTTP 200"),
    ) as mock_http:
        result = check_stats_http()

    assert result.healthy is True
    assert result.details == "HTTP 200"
    mock_http.assert_called_once_with("http://127.0.0.1:8080/vps-status.json")


@patch("services.vps_monitor._systemctl")
def test_stats_http_http_failure_is_down(mock_systemctl):
    mock_systemctl.side_effect = [
        completed("stats-http.service enabled\n"),
        completed("active\n"),
    ]

    with patch(
        "services.vps_monitor._http_check",
        return_value=(False, "connection refused"),
    ):
        result = check_stats_http()

    assert result.healthy is False
    assert "refused" in result.details


def test_normalize_http_url_adds_http_scheme():
    assert _normalize_http_url("203.0.113.20:8123") == ("http://203.0.113.20:8123")


def test_normalize_http_url_preserves_existing_scheme():
    assert _normalize_http_url("http://203.0.113.20:8123") == (
        "http://203.0.113.20:8123"
    )
    assert _normalize_http_url("https://example.com:8443") == (
        "https://example.com:8443"
    )


def test_normalize_http_url_strips_whitespace():
    assert _normalize_http_url("  203.0.113.20:8123  ") == ("http://203.0.113.20:8123")


def test_normalize_http_url_empty():
    assert _normalize_http_url("") == ""


def test_external_monitor_without_scheme_uses_http(monkeypatch, tmp_path):
    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, _exc_type, exc, _tb):
            return False

    monitor = ExternalHttpMonitor(
        key="home_assistant",
        name="Home Assistant",
        icon="🏠",
        url="203.0.113.20:8123",
    )

    monkeypatch.setattr(
        "services.vps_monitor.EXTERNAL_MONITOR_CACHE_FILE",
        tmp_path / "vps_external_monitor.json",
    )

    calls = []

    def fake_urlopen(url, timeout):
        calls.append((url, timeout))
        return Response()

    monkeypatch.setattr("services.vps_monitor.urlopen", fake_urlopen)

    result = check_external_monitor(monitor)

    assert result.healthy is True
    assert calls == [("http://203.0.113.20:8123", 5.0)]


def test_external_monitor_cache_delegates_to_shared_atomic_writer(
    monkeypatch, tmp_path
):
    from services import vps_monitor

    target = tmp_path / "vps_external_monitor.json"
    monitor = ExternalHttpMonitor(
        key="home_assistant",
        name="Home Assistant",
        icon="🏠",
        url="http://127.0.0.1:8123",
    )
    calls = []
    monkeypatch.setattr(vps_monitor, "EXTERNAL_MONITOR_CACHE_FILE", target)
    monkeypatch.setattr(
        vps_monitor,
        "atomic_write",
        lambda path, content: calls.append((path, content)),
    )

    vps_monitor._write_external_monitor_cache(monitor, True, "HTTP 200", 42)

    payload = {
        "home_assistant": {
            "name": "Home Assistant",
            "icon": "🏠",
            "url": "http://127.0.0.1:8123",
            "healthy": True,
            "details": "HTTP 200",
            "latency_ms": 42,
            "checked_at": json.loads(calls[0][1])["home_assistant"]["checked_at"],
        }
    }
    assert calls[0][0] == target
    assert json.loads(calls[0][1]) == payload


def test_external_monitor_http_200_is_healthy(monkeypatch, tmp_path):
    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, _exc_type, exc, _tb):
            return False

    monitor = ExternalHttpMonitor(
        key="home_assistant",
        name="Home Assistant",
        icon="🏠",
        url="http://127.0.0.1:8123",
    )

    cache_file = tmp_path / "vps_external_monitor.json"
    monkeypatch.setattr(
        "services.vps_monitor.EXTERNAL_MONITOR_CACHE_FILE",
        cache_file,
    )
    monkeypatch.setattr(
        "services.vps_monitor.urlopen",
        lambda url, timeout: Response(),
    )
    monotonic_values = iter((10.0, 10.042))
    monkeypatch.setattr(
        "services.vps_monitor.time.monotonic",
        lambda: next(monotonic_values),
    )

    result = check_external_monitor(monitor)

    assert result.name == "home_assistant"
    assert result.category == MonitorCategory.OPTIONAL
    assert result.healthy is True
    assert result.details == "HTTP 200 · 42 ms"
    assert result.failure is None

    cache = json.loads(cache_file.read_text(encoding="utf-8"))
    assert cache["home_assistant"]["healthy"] is True
    assert cache["home_assistant"]["details"] == "HTTP 200"
    assert cache["home_assistant"]["latency_ms"] == 42
    assert cache["home_assistant"]["url"] == "http://127.0.0.1:8123"


def test_external_monitor_http_500_is_down(monkeypatch, tmp_path):
    class Response:
        status = 500

        def __enter__(self):
            return self

        def __exit__(self, _exc_type, exc, _tb):
            return False

    monitor = ExternalHttpMonitor(
        key="qnap",
        name="QNAP",
        icon="🗄️",
        url="http://127.0.0.1:8888",
    )

    monkeypatch.setattr(
        "services.vps_monitor.EXTERNAL_MONITOR_CACHE_FILE",
        tmp_path / "vps_external_monitor.json",
    )
    monkeypatch.setattr(
        "services.vps_monitor.urlopen",
        lambda url, timeout: Response(),
    )
    monotonic_values = iter((20.0, 20.018))
    monkeypatch.setattr(
        "services.vps_monitor.time.monotonic",
        lambda: next(monotonic_values),
    )

    result = check_external_monitor(monitor)

    assert result.healthy is False
    assert result.details == "HTTP 500 · 18 ms"
    assert result.failure == MonitorFailure.HTTP_FAILED


def test_external_monitor_connection_error_is_down(monkeypatch, tmp_path):
    monitor = ExternalHttpMonitor(
        key="home_assistant",
        name="Home Assistant",
        icon="🏠",
        url="http://127.0.0.1:8123",
    )

    monkeypatch.setattr(
        "services.vps_monitor.EXTERNAL_MONITOR_CACHE_FILE",
        tmp_path / "vps_external_monitor.json",
    )

    def raise_connection_error(url, timeout):
        raise OSError("connection refused")

    monkeypatch.setattr(
        "services.vps_monitor.urlopen",
        raise_connection_error,
    )

    result = check_external_monitor(monitor)

    assert result.healthy is False
    assert result.details == "connection refused"
    assert result.failure == MonitorFailure.HTTP_FAILED


def test_check_external_monitors_checks_configured_monitors(monkeypatch):
    monitors = (
        ExternalHttpMonitor(
            key="home_assistant",
            name="Home Assistant",
            icon="🏠",
            url="http://127.0.0.1:8123",
        ),
        ExternalHttpMonitor(
            key="qnap",
            name="QNAP",
            icon="🗄️",
            url="http://127.0.0.1:8888",
        ),
    )

    monkeypatch.setattr(
        "services.vps_monitor.EXTERNAL_HTTP_MONITORS",
        monitors,
    )

    results = [
        MonitorResult(
            name=monitor.key,
            category=MonitorCategory.OPTIONAL,
            healthy=True,
        )
        for monitor in monitors
    ]

    with patch(
        "services.vps_monitor.check_external_monitor",
        side_effect=results,
    ) as mock_check:
        actual = check_external_monitors()

    assert [result.name for result in actual] == [
        "home_assistant",
        "qnap",
    ]
    assert mock_check.call_count == 2


@patch("services.vps_monitor._systemctl")
def test_xray_uses_configured_vless_port(mock_systemctl):
    mock_systemctl.side_effect = [
        completed("xray.service enabled\n"),
        completed("active\n"),
    ]

    with (
        patch(
            "services.vps_monitor.load_xray_config",
            return_value={"inbounds": [{"protocol": "vless", "port": 8443}]},
        ),
        patch(
            "services.vps_monitor._tcp_check",
            return_value=True,
        ) as mock_tcp,
    ):
        result = check_xray()

    assert result.healthy is True
    assert "8443" in result.details
    mock_tcp.assert_called_once_with("127.0.0.1", 8443)


@patch("services.vps_monitor._systemctl")
def test_xray_port_failure_is_down(mock_systemctl):
    mock_systemctl.side_effect = [
        completed("xray.service enabled\n"),
        completed("active\n"),
    ]

    with (
        patch(
            "services.vps_monitor.load_xray_config",
            return_value={"inbounds": [{"protocol": "vless", "port": 443}]},
        ),
        patch(
            "services.vps_monitor._tcp_check",
            return_value=False,
        ),
    ):
        result = check_xray()

    assert result.healthy is False
    assert "TCP 443 unreachable" in result.details


@patch("services.vps_monitor._systemctl")
def test_missing_xray_service_is_skipped(mock_systemctl):
    mock_systemctl.return_value = completed("")

    result = check_xray()

    assert result.skipped is True
    assert result.failure is None
    assert result.details == "service not installed"


def test_awg_without_installation_is_skipped():
    with patch(
        "services.vps_monitor.is_awg_installed",
        return_value=False,
    ):
        result = check_awg_service()

    assert result.skipped is True
    assert result.healthy is True
    assert result.failure is None
    assert result.details == "AWG service not installed"


def test_awg_installed_without_units_is_down():
    with (
        patch(
            "services.vps_monitor.is_awg_installed",
            return_value=True,
        ),
        patch(
            "services.vps_monitor.discover_awg_units",
            return_value=[],
        ),
    ):
        result = check_awg_service()

    assert result.healthy is False
    assert result.failure == MonitorFailure.SYSTEMD_INACTIVE
    assert result.details == "AWG installed but no service instances found"


@patch("services.vps_monitor._systemctl")
def test_xray_config_failure_is_down(mock_systemctl):
    mock_systemctl.side_effect = [
        completed("xray.service enabled\n"),
        completed("active\n"),
    ]

    with patch(
        "services.vps_monitor.load_xray_config",
        return_value={"inbounds": []},
    ):
        result = check_xray()

    assert result.healthy is False
    assert result.failure.value == "config_failed"


@patch("services.vps_monitor._systemctl")
@patch("services.vps_monitor.discover_awg_units")
@patch("services.vps_monitor.get_listening_port")
def test_awg_active_and_interface_is_healthy(mock_port, mock_discover, mock_systemctl):
    mock_discover.return_value = ["awg-quick@awg1"]
    mock_systemctl.return_value = completed("active\n")
    mock_port.return_value = 58352

    with patch("services.vps_monitor.is_awg_installed", return_value=True):
        result = check_awg_service()

    assert result.healthy is True
    assert "awg-quick@awg1" in result.details
    assert "58352" in result.details
    mock_port.assert_called_once_with("awg1")


def test_awg_multiple_units_are_all_checked():
    with (
        patch(
            "services.vps_monitor.discover_awg_units",
            return_value=["awg-quick@awg0", "awg-quick@awg1"],
        ),
        patch(
            "services.vps_monitor._systemctl",
            side_effect=[
                completed("active\n"),
                completed("active\n"),
            ],
        ) as mock_systemctl,
        patch(
            "services.vps_monitor.get_listening_port",
            side_effect=[58352, 58353],
        ) as mock_port,
    ):
        with patch("services.vps_monitor.is_awg_installed", return_value=True):
            result = check_awg_service()

    assert result.healthy is True
    assert "awg-quick@awg0" in result.details
    assert "awg-quick@awg1" in result.details
    assert "58352" in result.details
    assert "58353" in result.details
    assert mock_systemctl.call_count == 2
    assert mock_port.call_count == 2


def test_awg_one_failed_unit_makes_aggregate_down():
    with (
        patch(
            "services.vps_monitor.discover_awg_units",
            return_value=["awg-quick@awg0", "awg-quick@awg1"],
        ),
        patch(
            "services.vps_monitor._systemctl",
            side_effect=[
                completed("active\n"),
                completed("failed\n"),
            ],
        ),
        patch(
            "services.vps_monitor.get_listening_port",
            return_value=58352,
        ),
    ):
        with patch("services.vps_monitor.is_awg_installed", return_value=True):
            result = check_awg_service()

    assert result.healthy is False
    assert "awg-quick@awg0" in result.details
    assert "awg-quick@awg1: failed" in result.details
    assert result.failure == MonitorFailure.SYSTEMD_FAILED


@patch("services.vps_monitor._systemctl")
@patch("services.vps_monitor.discover_awg_units")
@patch("services.vps_monitor.get_listening_port")
def test_awg_interface_failure_is_down(mock_port, mock_discover, mock_systemctl):
    mock_discover.return_value = ["awg-quick@awg2"]
    mock_systemctl.return_value = completed("active\n")
    mock_port.return_value = None

    with patch("services.vps_monitor.is_awg_installed", return_value=True):
        result = check_awg_service()

    assert result.healthy is False
    assert "unavailable" in result.details


def test_backup_timer_detection_command_failure_is_down():
    with patch(
        "services.vps_monitor._systemctl",
        return_value=completed("", 1),
    ):
        result = check_backup()

    assert result.healthy is False
    assert result.skipped is False
    assert result.failure == MonitorFailure.SYSTEMD_FAILED


def test_backup_timer_detection_exception_is_down():
    with patch(
        "services.vps_monitor._systemctl",
        side_effect=OSError("systemctl unavailable"),
    ):
        result = check_backup()

    assert result.healthy is False
    assert result.skipped is False
    assert result.failure == MonitorFailure.SYSTEMD_FAILED


def test_backup_success_and_fresh_is_healthy(tmp_path):
    status_file = tmp_path / "backup.json"
    status_file.write_text(
        json.dumps(
            {
                "status": "success",
                "last_backup": datetime.now(timezone.utc).isoformat(),
            }
        ),
        encoding="utf-8",
    )

    with (
        patch(
            "services.vps_monitor._systemctl",
            return_value=completed("zvertbot-backup.timer enabled\n"),
        ),
        patch(
            "services.vps_monitor.RCLONE_STATUS_JSON",
            str(status_file),
        ),
    ):
        result = check_backup()

    assert result.healthy is True
    assert "last backup" in result.details


def test_backup_local_only_status_is_healthy(tmp_path):
    status_file = tmp_path / "backup.json"
    status_file.write_text(
        json.dumps(
            {
                "status": "local_only",
                "last_backup": datetime.now(timezone.utc).isoformat(),
            }
        ),
        encoding="utf-8",
    )

    with (
        patch(
            "services.vps_monitor._systemctl",
            return_value=completed("zvertbot-backup.timer enabled\n"),
        ),
        patch(
            "services.vps_monitor.RCLONE_STATUS_JSON",
            str(status_file),
        ),
    ):
        result = check_backup()

    assert result.healthy is True
    assert result.failure is None


def test_backup_stale_is_down(tmp_path):
    status_file = tmp_path / "backup.json"
    old = datetime.now(timezone.utc) - timedelta(seconds=10_000)
    status_file.write_text(
        json.dumps(
            {
                "status": "success",
                "last_backup": old.isoformat(),
            }
        ),
        encoding="utf-8",
    )

    with (
        patch(
            "services.vps_monitor._systemctl",
            return_value=completed("zvertbot-backup.timer enabled\n"),
        ),
        patch(
            "services.vps_monitor.RCLONE_STATUS_JSON",
            str(status_file),
        ),
    ):
        result = check_backup(max_age_seconds=9_000)

    assert result.healthy is False
    assert "old" in result.details


@patch("services.vps_monitor._systemctl")
def test_ssh_requires_tcp_22(mock_systemctl):
    mock_systemctl.side_effect = [
        completed("ssh.service enabled\n"),
        completed("active\n"),
    ]

    with patch(
        "services.vps_monitor._tcp_check",
        return_value=True,
    ):
        result = check_ssh()

    assert result.healthy is True
    assert "22" in result.details


@patch("services.vps_monitor._systemctl")
def test_missing_fail2ban_service_skips_client_probe(mock_systemctl):
    mock_systemctl.return_value = completed("")

    with patch(
        "services.vps_monitor.subprocess.run",
        side_effect=AssertionError("client probe must not run"),
    ):
        result = check_fail2ban()

    assert result.skipped is True
    assert result.healthy is True
    assert result.failure is None


def test_missing_ssh_service_skips_tcp_probe():
    with (
        patch("services.vps_monitor._systemctl", return_value=completed("")),
        patch(
            "services.vps_monitor._tcp_check",
            side_effect=AssertionError("TCP probe must not run"),
        ),
    ):
        result = check_ssh()

    assert result.skipped is True
    assert result.healthy is True
    assert result.failure is None


@patch("services.vps_monitor._systemctl")
def test_fail2ban_client_must_respond(mock_systemctl):
    mock_systemctl.side_effect = [
        completed("fail2ban.service enabled\n"),
        completed("active\n"),
    ]

    with patch(
        "services.vps_monitor.subprocess.run",
        return_value=completed("Status\n|- Number of jail: 2\n"),
    ):
        result = check_fail2ban()

    assert result.healthy is True
    assert "fail2ban-client OK" in result.details


@patch("services.vps_monitor._systemctl")
def test_fail2ban_client_failure_is_down(mock_systemctl):
    mock_systemctl.side_effect = [
        completed("fail2ban.service enabled\n"),
        completed("active\n"),
    ]

    with patch(
        "services.vps_monitor.subprocess.run",
        return_value=completed("", 1),
    ):
        result = check_fail2ban()

    assert result.healthy is False
    assert "failed" in result.details


@patch("services.vps_monitor._systemctl")
def test_fail2ban_missing_client_binary_is_reported(mock_systemctl):
    mock_systemctl.side_effect = [
        completed("fail2ban.service enabled\n"),
        completed("active\n"),
    ]

    with patch(
        "services.vps_monitor.subprocess.run",
        side_effect=FileNotFoundError("fail2ban-client not found"),
    ):
        result = check_fail2ban()

    assert result.healthy is False
    assert result.failure == MonitorFailure.CLIENT_FAILED
    assert "fail2ban-client unavailable" in result.details


@patch("services.vps_monitor.check_external_monitors")
@patch("services.vps_monitor.check_fail2ban")
@patch("services.vps_monitor.check_ssh")
@patch("services.vps_monitor.check_awg_service")
@patch("services.vps_monitor.check_naiveproxy")
@patch("services.vps_monitor.check_hysteria")
@patch("services.vps_monitor.check_xray")
@patch("services.vps_monitor.check_backup_cloud")
@patch("services.vps_monitor.check_backup")
@patch("services.vps_monitor.check_stats_http")
@patch("services.vps_monitor.check_long_running_service")
def test_check_all_contains_only_monitoring_targets(
    mock_service,
    mock_stats,
    mock_backup,
    mock_backup_cloud,
    mock_xray,
    mock_hysteria,
    mock_naiveproxy,
    mock_awg,
    mock_ssh,
    mock_fail2ban,
    mock_external,
):
    mock_service.side_effect = [
        MonitorResult(
            name="zvertbot",
            category=MonitorCategory.CRITICAL,
            healthy=True,
        ),
        MonitorResult(
            name="zvertbot-vps-monitor",
            category=MonitorCategory.OPTIONAL,
            healthy=True,
        ),
    ]
    mock_stats.return_value = MonitorResult(
        name="stats-http",
        category=MonitorCategory.CRITICAL,
        healthy=True,
    )
    mock_backup.return_value = MonitorResult(
        name="backup",
        category=MonitorCategory.OPTIONAL,
        healthy=True,
    )
    mock_backup_cloud.return_value = MonitorResult(
        name="backup_cloud",
        category=MonitorCategory.OPTIONAL,
        healthy=True,
        skipped=True,
    )
    mock_xray.return_value = MonitorResult(
        name="xray",
        category=MonitorCategory.OPTIONAL,
        healthy=True,
    )
    mock_awg.return_value = MonitorResult(
        name="awg",
        category=MonitorCategory.OPTIONAL,
        healthy=True,
    )
    mock_hysteria.return_value = MonitorResult(
        name="hysteria",
        category=MonitorCategory.OPTIONAL,
        healthy=True,
    )
    mock_naiveproxy.return_value = MonitorResult(
        name="naiveproxy",
        category=MonitorCategory.OPTIONAL,
        healthy=True,
    )
    mock_ssh.return_value = MonitorResult(
        name="ssh",
        category=MonitorCategory.OPTIONAL,
        healthy=True,
    )
    mock_fail2ban.return_value = MonitorResult(
        name="fail2ban",
        category=MonitorCategory.OPTIONAL,
        healthy=True,
    )
    mock_external.return_value = [
        MonitorResult(
            name="home_assistant",
            category=MonitorCategory.OPTIONAL,
            healthy=True,
        ),
        MonitorResult(
            name="qnap",
            category=MonitorCategory.OPTIONAL,
            healthy=True,
        ),
    ]

    results = check_all()

    assert [result.name for result in results] == [
        "zvertbot",
        "zvertbot-vps-monitor",
        "stats-http",
        "backup",
        "backup_cloud",
        "xray",
        "awg",
        "hysteria",
        "naiveproxy",
        "ssh",
        "fail2ban",
        "home_assistant",
        "qnap",
    ]
    assert [call.args for call in mock_service.call_args_list] == [
        ("zvertbot", MonitorCategory.CRITICAL),
        ("zvertbot-vps-monitor", MonitorCategory.OPTIONAL),
    ]
    mock_external.assert_called_once_with()


def test_backup_cloud_skipped_without_configuration(monkeypatch):
    monkeypatch.setattr("services.vps_monitor.BACKUP_REMOTE", "")
    monkeypatch.setattr("services.vps_monitor.BACKUP_ROOT_DIR", "/backup")

    result = check_backup_cloud()

    assert result.name == "backup_cloud"
    assert result.healthy is True
    assert result.skipped is True



def test_hysteria_missing_binary_is_skipped():
    with patch("services.vps_monitor.is_hysteria_installed", return_value=False):
        result = __import__(
            "services.vps_monitor", fromlist=["check_hysteria"]
        ).check_hysteria()

    assert result.skipped is True
    assert result.healthy is True
    assert result.failure is None


def test_hysteria_missing_unit_preserves_skipped_state(monkeypatch, tmp_path):
    from services.vps_monitor import check_hysteria

    config = tmp_path / "hysteria.json"
    config.write_text("{}", encoding="utf-8")
    monkeypatch.setattr("services.vps_monitor.HYSTERIA_CONF", config)
    monkeypatch.setattr("services.vps_monitor.is_hysteria_installed", lambda: True)
    monkeypatch.setattr(
        "services.vps_monitor.check_long_running_service",
        lambda *_args, **_kwargs: MonitorResult(
            name="hysteria-server",
            category=MonitorCategory.OPTIONAL,
            healthy=True,
            details="service not installed",
            skipped=True,
        ),
    )

    result = check_hysteria()

    assert result.skipped is True
    assert result.healthy is True
    assert result.failure is None


def test_naiveproxy_missing_binary_is_skipped():
    from services.vps_monitor import check_naiveproxy

    with patch("services.vps_monitor.is_naiveproxy_installed", return_value=False):
        result = check_naiveproxy()

    assert result.skipped is True
    assert result.healthy is True
    assert result.failure is None


def test_naiveproxy_missing_unit_preserves_skipped_state(monkeypatch, tmp_path):
    from services.vps_monitor import check_naiveproxy

    config = tmp_path / "naiveproxy.json"
    config.write_text("{}", encoding="utf-8")
    monkeypatch.setattr("services.vps_monitor.NAIVEPROXY_CONF", config)
    monkeypatch.setattr("services.vps_monitor.is_naiveproxy_installed", lambda: True)
    monkeypatch.setattr(
        "services.vps_monitor.check_long_running_service",
        lambda *_args, **_kwargs: MonitorResult(
            name="naiveproxy",
            category=MonitorCategory.OPTIONAL,
            healthy=True,
            details="service not installed",
            skipped=True,
        ),
    )

    result = check_naiveproxy()

    assert result.skipped is True
    assert result.healthy is True
    assert result.failure is None


def test_check_all_continues_after_unexpected_optional_check_error(monkeypatch):
    from services.vps_monitor import check_all

    healthy = MonitorResult(
        name="naiveproxy",
        category=MonitorCategory.OPTIONAL,
        healthy=True,
    )
    monkeypatch.setattr(
        "services.vps_monitor.check_hysteria",
        lambda: (_ for _ in ()).throw(RuntimeError("broken hysteria probe")),
    )
    monkeypatch.setattr(
        "services.vps_monitor.check_naiveproxy",
        lambda: healthy,
    )
    monkeypatch.setattr("services.vps_monitor.check_external_monitors", lambda: [])

    results = check_all()
    by_name = {item.name: item for item in results}

    assert by_name["hysteria"].failure == MonitorFailure.CHECK_FAILED
    assert "broken hysteria probe" in by_name["hysteria"].details
    assert by_name["naiveproxy"] is healthy


def test_backup_cloud_skipped_when_remote_is_missing(monkeypatch):
    monkeypatch.setattr("services.vps_monitor.BACKUP_REMOTE", "yandex:")
    monkeypatch.setattr("services.vps_monitor.BACKUP_ROOT_DIR", "/backup")

    with patch(
        "services.vps_monitor.subprocess.run",
        return_value=completed("other:\n"),
    ) as run:
        result = check_backup_cloud()

    assert result.skipped is True
    assert "remote is missing" in result.details
    assert run.call_count == 1


def test_backup_cloud_skipped_without_oauth_token(monkeypatch):
    monkeypatch.setattr("services.vps_monitor.BACKUP_REMOTE", "yandex:")
    monkeypatch.setattr("services.vps_monitor.BACKUP_ROOT_DIR", "/backup")

    with patch(
        "services.vps_monitor.subprocess.run",
        side_effect=[
            completed("yandex:\n"),
            completed("[yandex]\ntype = yandex\n"),
        ],
    ):
        result = check_backup_cloud()

    assert result.skipped is True
    assert "token is not configured" in result.details


@pytest.mark.parametrize(
    ("responses", "expected_calls"),
    [
        ([completed("", returncode=1)], 1),
        (
            [
                completed("yandex:\n"),
                completed("[yandex]\ntype = yandex\n", returncode=1),
            ],
            2,
        ),
    ],
)
def test_backup_cloud_rclone_command_error_is_failure(
    monkeypatch, responses, expected_calls
):
    monkeypatch.setattr("services.vps_monitor.BACKUP_REMOTE", "yandex:")
    monkeypatch.setattr("services.vps_monitor.BACKUP_ROOT_DIR", "/backup")

    with patch(
        "services.vps_monitor.subprocess.run",
        side_effect=responses,
    ) as run:
        result = check_backup_cloud()

    assert result.healthy is False
    assert result.skipped is False
    assert result.failure == MonitorFailure.BACKUP_FAILED
    assert run.call_count == expected_calls


def test_backup_cloud_missing_rclone_is_failure(monkeypatch):
    monkeypatch.setattr("services.vps_monitor.BACKUP_REMOTE", "yandex:")
    monkeypatch.setattr("services.vps_monitor.BACKUP_ROOT_DIR", "/backup")

    with patch(
        "services.vps_monitor.subprocess.run",
        side_effect=FileNotFoundError("rclone not found"),
    ):
        result = check_backup_cloud()

    assert result.healthy is False
    assert result.skipped is False
    assert result.failure == MonitorFailure.BACKUP_FAILED
    assert "rclone not found" in result.details


def test_backup_cloud_failure_is_reported(monkeypatch, tmp_path):
    monkeypatch.setattr("services.vps_monitor.BACKUP_REMOTE", "yandex:")
    monkeypatch.setattr("services.vps_monitor.BACKUP_ROOT_DIR", "/backup")

    status_file = tmp_path / "backup.json"
    status_file.write_text(
        json.dumps(
            {
                "status": "failed",
                "local_status": "success",
                "cloud_status": "failed",
                "last_backup": datetime.now(timezone.utc).isoformat(),
                "last_successful_cloud_backup": (
                    datetime.now(timezone.utc) - timedelta(minutes=5)
                ).isoformat(),
            }
        ),
        encoding="utf-8",
    )

    with (
        patch(
            "services.vps_monitor.subprocess.run",
            side_effect=[
                completed("yandex:\n"),
                completed("[yandex]\ntype = yandex\ntoken = present\n"),
            ],
        ),
        patch("services.vps_monitor.RCLONE_STATUS_JSON", str(status_file)),
    ):
        result = check_backup_cloud()

    assert result.healthy is False
    assert result.skipped is False
    assert result.failure == MonitorFailure.BACKUP_FAILED


def test_backup_cloud_success_uses_cloud_timestamp(monkeypatch, tmp_path):
    monkeypatch.setattr("services.vps_monitor.BACKUP_REMOTE", "yandex:")
    monkeypatch.setattr("services.vps_monitor.BACKUP_ROOT_DIR", "/backup")

    now = datetime.now(timezone.utc)
    status_file = tmp_path / "backup.json"
    status_file.write_text(
        json.dumps(
            {
                "status": "success",
                "local_status": "success",
                "cloud_status": "success",
                "last_backup": (now - timedelta(days=2)).isoformat(),
                "last_cloud_backup": now.isoformat(),
            }
        ),
        encoding="utf-8",
    )

    with (
        patch(
            "services.vps_monitor.subprocess.run",
            side_effect=[
                completed("yandex:\n"),
                completed("[yandex]\ntype = yandex\ntoken = present\n"),
            ],
        ),
        patch("services.vps_monitor.RCLONE_STATUS_JSON", str(status_file)),
    ):
        result = check_backup_cloud()

    assert result.healthy is True
    assert result.skipped is False
    assert "last cloud backup" in result.details


def test_backup_cloud_stale_uses_cloud_timestamp(monkeypatch, tmp_path):
    monkeypatch.setattr("services.vps_monitor.BACKUP_REMOTE", "yandex:")
    monkeypatch.setattr("services.vps_monitor.BACKUP_ROOT_DIR", "/backup")

    old = datetime.now(timezone.utc) - timedelta(days=2)
    status_file = tmp_path / "backup.json"
    status_file.write_text(
        json.dumps(
            {
                "status": "success",
                "local_status": "success",
                "cloud_status": "success",
                "last_backup": datetime.now(timezone.utc).isoformat(),
                "last_cloud_backup": old.isoformat(),
            }
        ),
        encoding="utf-8",
    )

    with (
        patch(
            "services.vps_monitor.subprocess.run",
            side_effect=[
                completed("yandex:\n"),
                completed("[yandex]\ntype = yandex\ntoken = present\n"),
            ],
        ),
        patch("services.vps_monitor.RCLONE_STATUS_JSON", str(status_file)),
    ):
        result = check_backup_cloud()

    assert result.healthy is False
    assert result.failure == MonitorFailure.BACKUP_STALE


def test_backup_cloud_success_without_cloud_timestamp_is_stale(monkeypatch, tmp_path):
    monkeypatch.setattr("services.vps_monitor.BACKUP_REMOTE", "yandex:")
    monkeypatch.setattr("services.vps_monitor.BACKUP_ROOT_DIR", "/backup")

    status_file = tmp_path / "backup.json"
    status_file.write_text(
        json.dumps(
            {
                "status": "success",
                "local_status": "success",
                "cloud_status": "success",
                "last_backup": datetime.now(timezone.utc).isoformat(),
            }
        ),
        encoding="utf-8",
    )

    with (
        patch(
            "services.vps_monitor.subprocess.run",
            side_effect=[
                completed("yandex:\n"),
                completed("[yandex]\ntype = yandex\ntoken = present\n"),
            ],
        ),
        patch("services.vps_monitor.RCLONE_STATUS_JSON", str(status_file)),
    ):
        result = check_backup_cloud()

    assert result.healthy is False
    assert result.skipped is False
    assert result.failure == MonitorFailure.BACKUP_TIMESTAMP


def test_backup_missing_status_waits_for_first_backup(tmp_path):
    status_file = tmp_path / "backup.json"

    with (
        patch(
            "services.vps_monitor._systemctl",
            return_value=completed("zvertbot-backup.timer enabled\\n"),
        ),
        patch(
            "services.vps_monitor.RCLONE_STATUS_JSON",
            str(status_file),
        ),
    ):
        result = check_backup()

    assert result.healthy is True
    assert result.skipped is True
    assert result.failure is None
    assert result.details == "waiting for first backup"


def test_backup_cloud_missing_status_waits_for_first_backup(monkeypatch, tmp_path):
    monkeypatch.setattr("services.vps_monitor.BACKUP_REMOTE", "yandex:")
    monkeypatch.setattr("services.vps_monitor.BACKUP_ROOT_DIR", "/backup")

    status_file = tmp_path / "backup.json"

    with (
        patch(
            "services.vps_monitor.subprocess.run",
            side_effect=[
                completed("yandex:\n"),
                completed("[yandex]\ntype = yandex\ntoken = present\n"),
            ],
        ),
        patch("services.vps_monitor.RCLONE_STATUS_JSON", str(status_file)),
    ):
        result = check_backup_cloud()

    assert result.healthy is True
    assert result.skipped is True
    assert result.failure is None
    assert result.details == "waiting for first cloud backup"


@patch(
    "services.vps_monitor.validate_ip_certificate",
    return_value=(True, "Сертификат действителен ещё 12 ч."),
)
@patch("services.vps_monitor.validate_hysteria_config", return_value=(True, []))
@patch(
    "services.vps_monitor.load_hysteria_config",
    return_value={"listen": "0.0.0.0:26882"},
)
@patch("services.vps_monitor._systemctl")
@patch("services.vps_monitor.check_long_running_service")
@patch("services.vps_monitor.is_hysteria_installed", return_value=True)
def test_hysteria_monitor_warns_before_certificate_expiry(
    _mock_installed,
    mock_service,
    mock_systemctl,
    _mock_config,
    _mock_validate,
    _mock_cert,
    monkeypatch,
    tmp_path,
):
    from services.vps_monitor import MonitorFailure, check_hysteria

    mock_service.return_value = MonitorResult(
        name="hysteria-server", category=MonitorCategory.OPTIONAL, healthy=True
    )

    def systemctl_result(*args):
        output = "enabled\n" if args[0] == "is-enabled" else "active\n"
        return subprocess.CompletedProcess(["systemctl", *args], 0, output, "")

    mock_systemctl.side_effect = systemctl_result
    hysteria_conf = tmp_path / "hysteria.json"
    hysteria_conf.write_text("{}", encoding="utf-8")
    monkeypatch.setattr("services.vps_monitor.HYSTERIA_CONF", hysteria_conf)
    monkeypatch.setattr("services.vps_monitor.get_hysteria_port", lambda _config: 26882)

    result = check_hysteria()

    assert not result.healthy
    assert result.failure == MonitorFailure.CONFIG_FAILED
    assert "expires in 12h" in result.details


def test_check_naiveproxy_checks_service_and_tcp_listener(monkeypatch, tmp_path):
    from services.vps_monitor import check_naiveproxy

    config = tmp_path / "naiveproxy.json"
    config.write_text("{}", encoding="utf-8")
    monkeypatch.setattr("services.vps_monitor.NAIVEPROXY_CONF", config)
    monkeypatch.setattr("services.vps_monitor.is_naiveproxy_installed", lambda: True)
    monkeypatch.setattr(
        "services.vps_monitor.check_long_running_service",
        lambda *_args, **_kwargs: MonitorResult(
            name="naiveproxy",
            category=MonitorCategory.OPTIONAL,
            healthy=True,
            details="active",
        ),
    )
    monkeypatch.setattr(
        "services.vps_monitor.load_naive_config",
        lambda _path: {"port": 8443, "users": {"first": "secret"}},
    )
    monkeypatch.setattr("services.vps_monitor._tcp_check", lambda *_args: True)

    result = check_naiveproxy()

    assert result.healthy is True
    assert "TCP 8443 reachable" in result.details
    assert "1 users" in result.details



@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.com/status",
        "http://user:password@example.com/status",
        "http://example.com:99999/status",
        "http:///missing-host",
    ],
)
def test_normalize_http_url_rejects_unsafe_or_invalid_urls(url):
    with pytest.raises(ValueError):
        _normalize_http_url(url)


def test_normalize_http_url_rejects_control_characters():
    with pytest.raises(ValueError):
        _normalize_http_url("http://example.com/\nheader: value")


def test_external_monitor_invalid_url_is_reported_without_request(
    monkeypatch,
    tmp_path,
):
    monitor = ExternalHttpMonitor(
        key="invalid",
        name="Invalid",
        icon="⚠️",
        url="file:///etc/passwd",
    )
    monkeypatch.setattr(
        "services.vps_monitor.EXTERNAL_MONITOR_CACHE_FILE",
        tmp_path / "monitor.json",
    )
    with patch("services.vps_monitor.urlopen") as mock_urlopen:
        result = check_external_monitor(monitor)
    assert result.healthy is False
    assert result.failure == MonitorFailure.HTTP_FAILED
    assert "scheme must be http or https" in result.details
    mock_urlopen.assert_not_called()


def test_external_monitor_batch_survives_unexpected_check_failure(monkeypatch):
    monitors = (
        ExternalHttpMonitor("broken", "Broken", "⚠️", "http://example.com"),
        ExternalHttpMonitor("healthy", "Healthy", "✅", "http://example.org"),
    )
    monkeypatch.setattr("services.vps_monitor.EXTERNAL_HTTP_MONITORS", monitors)
    with patch(
        "services.vps_monitor.check_external_monitor",
        side_effect=[RuntimeError("unexpected"), MonitorResult(
            name="healthy",
            category=MonitorCategory.OPTIONAL,
            healthy=True,
        )],
    ):
        results = check_external_monitors()
    assert len(results) == 2
    assert results[0].healthy is False
    assert "unexpected" in results[0].details
    assert results[1].healthy is True
