from unittest.mock import Mock, patch

from services.port_scanner import (
    _bind_description,
    _get_expected_ports,
    _parse_local_endpoint,
    _parse_process,
    scan_open_ports,
)


def _ss_result(output="", returncode=0, stderr=""):
    return Mock(stdout=output, returncode=returncode, stderr=stderr)


def _run_scan(tcp="", udp="", expected=None):
    expected = expected if expected is not None else ({}, [])
    with (
        patch(
            "services.port_scanner.subprocess.run",
            side_effect=[_ss_result(tcp), _ss_result(udp)],
        ),
        patch("services.port_scanner._get_expected_ports", return_value=expected),
    ):
        return scan_open_ports()


def test_scan_reports_configured_tcp_and_udp_listeners():
    tcp = (
        'LISTEN 0 128 0.0.0.0:443 0.0.0.0:* users:(("xray",pid=2,fd=3))\n'
    )
    udp = (
        'UNCONN 0 0 0.0.0.0:58352 0.0.0.0:* users:(("awg",pid=7,fd=4))\n'
    )
    expected = (
        {
            ("TCP", "443"): {"service": "Xray", "desc": "VLESS · public"},
            ("UDP", "58352"): {"service": "AmneziaWG", "desc": "awg0"},
        },
        [],
    )

    result = _run_scan(tcp, udp, expected)

    assert "`443/tcp`" in result
    assert "`58352/udp`" in result
    assert "Службы по конфигурации VPN" in result
    assert "*Всего сокетов:* 2" in result


def test_scan_distinguishes_loopback_from_public_bind():
    tcp = (
        'LISTEN 0 128 127.0.0.1:8080 0.0.0.0:* users:(("python",pid=2))\n'
        'LISTEN 0 128 0.0.0.0:9090 0.0.0.0:* users:(("python",pid=3))\n'
        'LISTEN 0 128 [::]:9443 [::]:* users:(("python",pid=4))\n'
    )

    result = _run_scan(tcp)

    assert "127.0.0.1" in result
    assert "только localhost" in result
    assert "0.0.0.0" in result
    assert "`::`" in result
    assert "все интерфейсы" in result


def test_scan_keeps_same_port_for_tcp_and_udp_separate():
    tcp = 'LISTEN 0 128 0.0.0.0:5353 0.0.0.0:* users:(("dns",pid=1))\n'
    udp = 'UNCONN 0 0 0.0.0.0:5353 0.0.0.0:* users:(("dns",pid=1))\n'

    result = _run_scan(tcp, udp)

    assert "`5353/tcp`" in result
    assert "`5353/udp`" in result
    assert "*Всего сокетов:* 2" in result


def test_scan_deduplicates_same_protocol_port_and_address():
    tcp = (
        'LISTEN 0 128 0.0.0.0:22 0.0.0.0:* users:(("sshd",pid=1))\n'
        'LISTEN 0 128 0.0.0.0:22 0.0.0.0:* users:(("sshd",pid=2))\n'
    )

    result = _run_scan(tcp)

    assert "*Всего сокетов:* 1" in result
    assert "Распознанные службы" in result
    assert "SSH" in result


def test_scan_does_not_call_unknown_listener_suspicious():
    tcp = 'LISTEN 0 128 0.0.0.0:9999 0.0.0.0:* users:(("custom",pid=5))\n'

    result = _run_scan(tcp)

    assert "Неизвестные службы" in result
    assert "custom" in result
    assert "Подозрительные порты" not in result


def test_scan_skips_established_tcp_connections():
    tcp = 'ESTAB 0 0 1.1.1.1:22 2.2.2.2:3333 users:(("sshd",pid=1))\n'

    result = _run_scan(tcp)

    assert "*Всего сокетов:* 0" in result


def test_scan_includes_wildcard_udp_listener():
    udp = 'UNCONN 0 0 *:5353 *:* users:(("dns",pid=8))\n'

    result = _run_scan(udp=udp)

    assert "`5353/udp`" in result
    assert "все интерфейсы" in result


def test_scan_includes_loopback_udp_listener():
    udp = 'UNCONN 0 0 127.0.0.1:5353 0.0.0.0:* users:(("dns",pid=10))\n'

    result = _run_scan(udp=udp)

    assert "`5353/udp`" in result
    assert "только localhost" in result


def test_scan_reports_incomplete_configuration_discovery():
    tcp = 'LISTEN 0 128 0.0.0.0:9999 0.0.0.0:* users:(("custom",pid=5))\n'

    result = _run_scan(tcp, expected=({}, ["Не удалось прочитать конфигурацию Xray"]))

    assert "Неполнота проверки конфигурации" in result
    assert "Не удалось прочитать конфигурацию Xray" in result


def test_scan_returns_error_when_ss_fails():
    with (
        patch(
            "services.port_scanner.subprocess.run",
            return_value=_ss_result(returncode=1, stderr="permission denied"),
        ),
        patch("services.port_scanner._get_expected_ports") as expected,
    ):
        result = scan_open_ports()

    expected.assert_not_called()
    assert "Не удалось выполнить аудит портов" in result
    assert "permission denied" in result


def test_scan_returns_error_when_ss_times_out():
    import subprocess

    with patch(
        "services.port_scanner.subprocess.run",
        side_effect=subprocess.TimeoutExpired("ss", 10),
    ):
        result = scan_open_ports()

    assert "Не удалось выполнить аудит портов" in result


def test_parse_local_endpoint_supports_ipv4_ipv6_and_wildcard():
    assert _parse_local_endpoint("0.0.0.0:443") == ("0.0.0.0", "443")
    assert _parse_local_endpoint("[::]:443") == ("::", "443")
    assert _parse_local_endpoint("*:5353") == ("*", "5353")
    assert _parse_local_endpoint("127.0.0.53%lo:53") == ("127.0.0.53", "53")
    assert _parse_local_endpoint("[fe80::1%eth0]:53") == ("fe80::1%eth0", "53")
    assert _parse_local_endpoint("127.0.0.1:0") is None
    assert _parse_local_endpoint("not-an-endpoint") is None


def test_scan_recognizes_local_dns_and_caddy_naive_processes():
    tcp = (
        'LISTEN 0 128 127.0.0.53%lo:53 0.0.0.0:* users:(("systemd-resolve",pid=1))\\n'
        'LISTEN 0 128 127.0.0.1:2019 0.0.0.0:* users:(("caddy-naive",pid=2))\\n'
    )
    udp = (
        'UNCONN 0 0 127.0.0.53%lo:53 0.0.0.0:* users:(("systemd-resolve",pid=1))\\n'
    )

    result = _run_scan(tcp, udp)

    assert "127.0.0.53%lo" not in result
    assert "Локальный DNS-resolver" in result
    assert "Caddy / NaiveProxy" in result
    assert "Неизвестных: 0" in result


def test_bind_description_classifies_loopback_and_wildcard():
    assert _bind_description("127.0.0.1") == "только localhost"
    assert _bind_description("::1") == "только localhost"
    assert _bind_description("0.0.0.0") == "все интерфейсы"
    assert _bind_description("::") == "все интерфейсы"
    assert _bind_description("192.0.2.10") == "192.0.2.10"


def test_parse_process_extracts_ss_process_name():
    assert _parse_process('LISTEN 0 1 *:22 *:* users:(("sshd",pid=42,fd=3))') == "sshd"
    assert _parse_process("LISTEN 0 1 *:22 *:*") == "не определён"



def test_expected_ports_come_from_current_xray_and_awg_configuration():
    with (
        patch(
            "services.port_scanner.load_xray_config",
            return_value={
                "inbounds": [
                    {"port": 2097, "protocol": "vless", "tag": "public-vless"},
                    {"port": "10085", "protocol": "dokodemo-door", "tag": "api"},
                    {"port": 0, "protocol": "vless", "tag": "invalid"},
                    {"port": "not-a-port", "protocol": "vless"},
                ]
            },
        ),
        patch(
            "services.port_scanner.discover_awg_units",
            return_value=["awg-quick@awg0"],
        ),
        patch("services.port_scanner.get_listening_port", return_value=58352),
    ):
        expected, warnings = _get_expected_ports()

    assert expected[("TCP", "2097")]["service"] == "Xray"
    assert expected[("TCP", "10085")]["desc"] == "DOKODEMO-DOOR · api"
    assert expected[("UDP", "58352")]["service"] == "AmneziaWG"
    assert len(expected) == 3
    assert warnings == []


def test_expected_ports_reports_xray_config_read_failure():
    with (
        patch(
            "services.port_scanner.load_xray_config",
            side_effect=OSError("config unavailable"),
        ),
        patch("services.port_scanner.discover_awg_units", return_value=[]),
    ):
        expected, warnings = _get_expected_ports()

    assert expected == {}
    assert warnings == ["Не удалось прочитать конфигурацию Xray"]


def test_expected_ports_reports_awg_interface_lookup_failure():
    with (
        patch(
            "services.port_scanner.load_xray_config",
            return_value={"inbounds": []},
        ),
        patch(
            "services.port_scanner.discover_awg_units",
            return_value=["awg-quick@awg0"],
        ),
        patch(
            "services.port_scanner.get_listening_port",
            side_effect=RuntimeError("awg unavailable"),
        ),
    ):
        expected, warnings = _get_expected_ports()

    assert expected == {}
    assert warnings == ["Не удалось проверить AWG-интерфейс awg0"]
