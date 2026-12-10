import importlib.util
import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
COLLECTOR_PATH = PROJECT_ROOT / "hass/traffic/xray-traffic-collect.py"


def load_collector():
    spec = importlib.util.spec_from_file_location(
        "hysteria_traffic_collector_test", COLLECTOR_PATH
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_sync_and_archive_registers_hysteria_users(monkeypatch, tmp_path):
    collector = load_collector()
    hysteria_conf = tmp_path / "hysteria.json"
    hysteria_conf.write_text(
        json.dumps({"auth": {"type": "userpass", "userpass": {"alice": "secret"}}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(collector, "HYSTERIA_CONF", hysteria_conf)
    monkeypatch.setattr(collector, "AWG_USERS_JSON", tmp_path / "awg_users.json")
    monkeypatch.setattr(collector, "ARCHIVE_JSON", tmp_path / "archive.json")
    monkeypatch.setattr(collector, "load_xray_config", lambda: {"inbounds": []})
    monkeypatch.setattr(collector, "get_vless_client_names", lambda _config: [])

    data = {"clients": {}}
    collector.sync_and_archive(data)

    assert data["clients"]["alice"]["proto"] == "hysteria"
    assert data["clients"]["alice"]["total"] == 0


def test_hysteria_raw_stats_keeps_api_counters(monkeypatch, tmp_path):
    collector = load_collector()
    hysteria_conf = tmp_path / "hysteria.json"
    hysteria_conf.write_text(
        json.dumps({"auth": {"type": "userpass", "userpass": {"alice": "secret"}}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(collector, "HYSTERIA_CONF", hysteria_conf)
    monkeypatch.setattr(
        "services.hysteria.stats.get_hysteria_traffic",
        lambda: {"alice": {"tx": 300, "rx": 100}},
    )

    assert collector.get_hysteria_raw_stats() == {"alice": {"tx": 300, "rx": 100}}


def test_hysteria_api_failure_returns_none_without_zeroing(monkeypatch, tmp_path):
    collector = load_collector()
    hysteria_conf = tmp_path / "hysteria.json"
    hysteria_conf.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(collector, "HYSTERIA_CONF", hysteria_conf)
    monkeypatch.setattr(
        "services.hysteria.stats.get_hysteria_traffic",
        lambda: None,
    )

    assert collector.get_hysteria_raw_stats() is None


def test_sync_and_archive_does_not_archive_clients_when_hysteria_config_is_invalid(
    monkeypatch, tmp_path
):
    collector = load_collector()
    hysteria_conf = tmp_path / "hysteria.json"
    hysteria_conf.write_text("{broken", encoding="utf-8")
    monkeypatch.setattr(collector, "HYSTERIA_CONF", hysteria_conf)
    monkeypatch.setattr(collector, "AWG_USERS_JSON", tmp_path / "awg_users.json")
    monkeypatch.setattr(collector, "ARCHIVE_JSON", tmp_path / "archive.json")
    monkeypatch.setattr(collector, "XRAY_CONF", tmp_path / "missing-xray.json")

    data = {"clients": {"alice": {"total": 123}}}
    collector.sync_and_archive(data)

    assert "alice" in data["clients"]
    assert not (tmp_path / "archive.json").exists()
