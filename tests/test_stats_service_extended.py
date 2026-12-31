"""
Расширенные тесты services/stats.py
"""

import json
from unittest.mock import Mock

import services.stats as st

# ==========================================================
# _build_status_text
# ==========================================================


def test_build_status_text_ok(monkeypatch, tmp_path):
    stats = tmp_path / "stats.json"

    stats.write_text(
        json.dumps(
            {
                "cpu": 10.5,
                "mem": 20.2,
                "disk": {"percent": 30.3},
                "vpn_total_gb": 12.34,
                "services": {"xray": 1, "awg": 0, "fail2ban": 2},
            }
        )
    )

    monkeypatch.setattr(
        st,
        "load_prepared_vps_payload",
        lambda: json.loads(stats.read_text()),
    )
    text = st._build_status_text()

    assert "CPU" in text
    assert "10.5%" in text
    assert "xray" in text
    assert "работает" in text
    assert "остановлен" in text
    assert "не установлен" in text


def test_build_status_text_formats_large_traffic_as_tb(monkeypatch, tmp_path):
    stats = tmp_path / "stats.json"

    stats.write_text(
        json.dumps(
            {
                "cpu": 10.5,
                "mem": 20.2,
                "disk": {"percent": 30.3},
                "vpn_total_gb": 2048,
                "services": {"xray": 1},
            }
        )
    )

    monkeypatch.setattr(
        st,
        "load_prepared_vps_payload",
        lambda: json.loads(stats.read_text()),
    )

    text = st._build_status_text()

    assert "📈 *Трафик* · `2.00 TB`" in text
    assert "2048.00 GB" not in text


def test_build_status_text_includes_external_monitors(
    monkeypatch,
    tmp_path,
):
    stats = tmp_path / "stats.json"
    cache = tmp_path / "vps_external_monitor.json"

    stats.write_text(
        json.dumps(
            {
                "cpu": 10.5,
                "mem": 20.2,
                "disk": {"percent": 30.3},
                "vpn_total_gb": 12.34,
                "services": {"xray": 1},
            }
        )
    )

    cache.write_text(
        json.dumps(
            {
                "home_assistant": {
                    "name": "Home Assistant",
                    "icon": "🏠",
                    "healthy": True,
                    "details": "HTTP 200",
                    "latency_ms": 42,
                },
                "qnap": {
                    "name": "QNAP",
                    "icon": "🗄️",
                    "healthy": False,
                    "details": "connection refused",
                    "latency_ms": None,
                },
            }
        )
    )

    monkeypatch.setattr(
        st,
        "load_prepared_vps_payload",
        lambda: json.loads(stats.read_text()),
    )
    monkeypatch.setattr(st, "EXTERNAL_MONITOR_CACHE_FILE", cache)
    monkeypatch.setattr(st, "HA_MONITOR_URL", "http://127.0.0.1:8123")
    monkeypatch.setattr(st, "QNAP_MONITOR_URL", "http://127.0.0.1:8888")

    text = st._build_status_text()

    assert "🌐 *ВНЕШНИЕ СЕРВИСЫ*" in text
    assert "🌐 *ВНЕШНИЕ СЕРВИСЫ*\n🟢 🏠 Home Assistant" in text
    assert "🟢 🏠 Home Assistant · HTTP 200 · 42 мс" in text
    assert "🔴 🗄️ QNAP · connection refused" in text


def test_build_status_text_hides_disabled_external_monitor(
    monkeypatch,
    tmp_path,
):
    stats = tmp_path / "stats.json"
    cache = tmp_path / "vps_external_monitor.json"

    stats.write_text(
        json.dumps(
            {
                "cpu": 10.5,
                "mem": 20.2,
                "disk": {"percent": 30.3},
                "vpn_total_gb": 12.34,
                "services": {"xray": 1},
            }
        )
    )

    cache.write_text(
        json.dumps(
            {
                "home_assistant": {
                    "name": "Home Assistant",
                    "icon": "🏠",
                    "healthy": True,
                    "details": "HTTP 200",
                    "latency_ms": 42,
                },
                "qnap": {
                    "name": "QNAP",
                    "icon": "🗄️",
                    "healthy": True,
                    "details": "HTTP 200",
                    "latency_ms": 18,
                },
            }
        )
    )

    monkeypatch.setattr(
        st,
        "load_prepared_vps_payload",
        lambda: json.loads(stats.read_text()),
    )
    monkeypatch.setattr(st, "EXTERNAL_MONITOR_CACHE_FILE", cache)
    monkeypatch.setattr(st, "HA_MONITOR_URL", "")
    monkeypatch.setattr(st, "QNAP_MONITOR_URL", "http://127.0.0.1:8888")

    text = st._build_status_text()

    assert "QNAP" in text
    assert "Home Assistant" not in text
    assert "🌐 *ВНЕШНИЕ СЕРВИСЫ*" in text


def test_build_status_text_has_no_external_section_when_disabled(
    monkeypatch,
    tmp_path,
):
    stats = tmp_path / "stats.json"
    cache = tmp_path / "vps_external_monitor.json"

    stats.write_text(
        json.dumps(
            {
                "cpu": 10.5,
                "mem": 20.2,
                "disk": {"percent": 30.3},
                "vpn_total_gb": 12.34,
                "services": {"xray": 1},
            }
        )
    )

    cache.write_text(
        json.dumps(
            {
                "home_assistant": {
                    "name": "Home Assistant",
                    "icon": "🏠",
                    "healthy": True,
                    "details": "HTTP 200",
                    "latency_ms": 42,
                },
                "qnap": {
                    "name": "QNAP",
                    "icon": "🗄️",
                    "healthy": True,
                    "details": "HTTP 200",
                    "latency_ms": 18,
                },
            }
        )
    )

    monkeypatch.setattr(
        st,
        "load_prepared_vps_payload",
        lambda: json.loads(stats.read_text()),
    )
    monkeypatch.setattr(st, "EXTERNAL_MONITOR_CACHE_FILE", cache)
    monkeypatch.setattr(st, "HA_MONITOR_URL", "")
    monkeypatch.setattr(st, "QNAP_MONITOR_URL", "")

    text = st._build_status_text()

    assert "🌐 *ВНЕШНИЕ СЕРВИСЫ*" not in text
    assert "Home Assistant" not in text
    assert "QNAP" not in text


def test_build_status_text_missing_file(monkeypatch):
    monkeypatch.setattr(
        st,
        "load_prepared_vps_payload",
        lambda: {},
    )

    text = st._build_status_text()

    assert "Ошибка" in text


# ==========================================================
# get_bot_stats_text
# ==========================================================


def test_get_bot_stats_text_empty(monkeypatch):
    monkeypatch.setattr(st, "load_stats", lambda: {"commands": {}})

    text = st.get_bot_stats_text()

    assert "Статистика пуста" in text


def test_get_bot_stats_text_ok(monkeypatch):
    monkeypatch.setattr(
        st,
        "load_stats",
        lambda: {
            "commands": {"status": 5, "restart_xray": 3},
            "total_commands": 8,
            "start_date": "2026-01-01",
        },
    )

    text = st.get_bot_stats_text()

    assert "Статистика использования" in text
    assert "Статус VPS" in text
    assert "Перезапуск Xray" in text


def test_get_bot_stats_text_exception(monkeypatch):
    monkeypatch.setattr(st, "load_stats", Mock(side_effect=Exception("fail")))

    text = st.get_bot_stats_text()

    assert "Ошибка чтения статистики" in text


# ==========================================================
# get_client_stats_text
# ==========================================================


def test_client_stats_unknown_proto():
    assert st.get_client_stats_text("user", "test") == "❌ Неизвестный протокол"


def test_client_stats_vless_empty(monkeypatch):
    monkeypatch.setattr(st, "load_usage", dict)

    text = st.get_client_stats_text("user", "vless")

    assert "Ожидание" in text


def test_client_stats_vless_found(monkeypatch):
    monkeypatch.setattr(
        st,
        "load_usage",
        lambda: {"clients": {"user": {"uplink": 100, "downlink": 200, "total": 300}}},
    )

    monkeypatch.setattr(st, "fmt_traffic", lambda x: str(x))

    text = st.get_client_stats_text("user", "vless")

    assert "user" in text
    assert "300" in text


def test_client_stats_awg_not_found(monkeypatch):
    monkeypatch.setattr(st, "load_awg_registry", dict)

    text = st.get_client_stats_text("user", "awg")

    assert "Клиент не найден" in text


def test_client_stats_awg_online(monkeypatch):
    monkeypatch.setattr(st, "load_awg_registry", lambda: {"user": {"ip": "10.0.0.2"}})

    monkeypatch.setattr(
        st, "get_client_traffic", lambda x: {"uplink": 1, "downlink": 2, "total": 3}
    )

    peer = Mock(
        public_key="PUBKEY",
        allowed_ip="10.0.0.2",
        latest_handshake="today",
    )
    monkeypatch.setattr(
        st,
        "get_runtime_peers_snapshot",
        lambda: {"PUBKEY": peer},
    )
    monkeypatch.setattr(st, "get_latest_handshakes", lambda: {"PUBKEY": 900})
    monkeypatch.setattr(st.time, "time", lambda: 1000)

    monkeypatch.setattr(st, "fmt_traffic", lambda x: str(x))

    text = st.get_client_stats_text("user", "awg")

    assert "Активен" in text
    assert "10.0.0.2" in text


def test_build_status_service_dict_with_uptime(monkeypatch, tmp_path):
    stats = tmp_path / "stats.json"
    stats.write_text(
        json.dumps(
            {
                "cpu": 10,
                "mem": 20,
                "disk": {"percent": 30},
                "services": {
                    "xray": {"status": 1, "uptime": "2h 15m"},
                    "awg": {"status": 0, "uptime": None},
                },
            }
        )
    )

    monkeypatch.setattr(
        st,
        "load_prepared_vps_payload",
        lambda: json.loads(stats.read_text()),
    )

    result = st._build_status_text()

    assert "xray" in result
    assert "2h 15m" in result
    assert "awg" in result



def test_build_status_text_places_wan_after_uptime_before_cpu(monkeypatch):
    monkeypatch.setattr(st, "load_prepared_vps_payload", lambda: {
        "uptime_seconds": 90061,
        "cpu": 10.5,
        "mem": 20.2,
        "disk": {"percent": 30.3},
        "vpn_total_gb": 12.34,
        "services": {},
    })
    monkeypatch.setattr(
        st,
        "get_default_route_interface",
        lambda: "ens3",
    )

    text = st._build_status_text()

    uptime_pos = text.index("Uptime")
    wan_pos = text.index("🔗 WAN-интерфейс: ens3")
    cpu_pos = text.index("CPU")

    assert uptime_pos < wan_pos < cpu_pos
    assert text.count("WAN-интерфейс:") == 1
    assert "IP:" not in text


def test_build_status_text_handles_unknown_wan_interface(monkeypatch):
    monkeypatch.setattr(st, "load_prepared_vps_payload", lambda: {
        "uptime_seconds": 100,
        "cpu": 1,
        "mem": 2,
        "disk": {},
    })

    def fail_interface():
        raise OSError("route unavailable")

    monkeypatch.setattr(st, "get_default_route_interface", fail_interface)

    text = st._build_status_text()

    assert "🔗 WAN-интерфейс: не определён" in text

def test_build_status_text_places_naiveproxy_in_vpn_group(monkeypatch):
    monkeypatch.setattr(
        st,
        "load_prepared_vps_payload",
        lambda: {
            "services": {
                "naiveproxy.service": {
                    "status": 1,
                    "uptime": "4ч 20м",
                },
            },
        },
    )

    text = st._build_status_text()

    assert "🔐 *VPN*" in text
    assert "🟢 `naiveproxy.service` · 4ч 20м" in text
    assert "Другие службы" not in text

def test_client_stats_awg_stale_and_never_handshakes_are_offline(monkeypatch):
    monkeypatch.setattr(
        st,
        "load_awg_registry",
        lambda: {"user": {"ip": "10.0.0.2"}},
    )
    monkeypatch.setattr(
        st,
        "get_client_traffic",
        lambda _username: {"uplink": 1, "downlink": 2, "total": 3},
    )
    peer = Mock(
        public_key="PUBKEY",
        allowed_ip="10.0.0.2",
        latest_handshake="old",
    )
    monkeypatch.setattr(st, "get_runtime_peers_snapshot", lambda: {"PUBKEY": peer})
    monkeypatch.setattr(st.time, "time", lambda: 1000)
    monkeypatch.setattr(st, "fmt_traffic", lambda value: str(value))

    for timestamp in (0, 500):
        monkeypatch.setattr(
            st,
            "get_latest_handshakes",
            lambda timestamp=timestamp: {"PUBKEY": timestamp},
        )
        result = st.get_client_stats_text("user", "awg")
        assert "Оффлайн" in result
        assert "Активен" not in result


def test_client_stats_awg_missing_handshake_timestamp_is_unknown(monkeypatch):
    monkeypatch.setattr(
        st,
        "load_awg_registry",
        lambda: {"user": {"ip": "10.0.0.2"}},
    )
    monkeypatch.setattr(
        st,
        "get_client_traffic",
        lambda _username: {"uplink": 1, "downlink": 2, "total": 3},
    )
    peer = Mock(
        public_key="PUBKEY",
        allowed_ip="10.0.0.2",
        latest_handshake="recent",
    )
    monkeypatch.setattr(st, "get_runtime_peers_snapshot", lambda: {"PUBKEY": peer})
    monkeypatch.setattr(st, "get_latest_handshakes", lambda: {})
    monkeypatch.setattr(st, "fmt_traffic", lambda value: str(value))

    result = st.get_client_stats_text("user", "awg")

    assert "недоступен" in result
    assert "Оффлайн" not in result

def test_client_stats_hysteria_zero_devices_are_offline(monkeypatch):
    monkeypatch.setattr(
        st,
        "load_usage",
        lambda: {
            "clients": {
                "alice": {"uplink": 10, "downlink": 20, "total": 30}
            }
        },
    )
    monkeypatch.setattr(st, "get_hysteria_online", lambda: {"alice": 0})
    monkeypatch.setattr(st, "fmt_traffic", lambda value: str(value))

    result = st.get_client_stats_text("alice", "hysteria")

    assert "Оффлайн" in result
    assert "Активен" not in result
