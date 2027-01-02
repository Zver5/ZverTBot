import json
from unittest.mock import Mock

import services.stats as st


def reset_cache():
    st._STATUS_CACHE = None
    st._STATUS_CACHE_TIME = 0


def test_status_cache_public(monkeypatch, tmp_path):
    reset_cache()

    f = tmp_path / "stats.json"
    f.write_text('{"cpu":1,"mem":2,"disk":{"percent":3},"services":{}}')
    monkeypatch.setattr(
        st,
        "load_prepared_vps_payload",
        lambda: json.loads(f.read_text()),
    )

    text = st.get_status_text()

    assert "VPS ОТЧЕТ" in text


def test_awg_without_ip(monkeypatch):
    monkeypatch.setattr(st, "load_awg_registry", lambda: {"user": {}})

    text = st.get_client_stats_text("user", "awg")

    assert "Нет IP" in text


def test_awg_show_exception(monkeypatch):
    monkeypatch.setattr(st, "load_awg_registry", lambda: {"user": {"ip": "10.0.0.5"}})
    monkeypatch.setattr(
        st, "get_client_traffic", lambda x: {"uplink": 0, "downlink": 0, "total": 0}
    )
    service = Mock()
    service.get_client_status.side_effect = Exception("awg fail")
    monkeypatch.setattr(st, "get_vpn_client_status_service", lambda _proto: service)

    text = st.get_client_stats_text("user", "awg")

    assert "недоступен" in text

