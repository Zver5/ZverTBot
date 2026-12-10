import json

import pytest

from services.hysteria import config_manager as cm


def make_config(**overrides):
    values = {
        "ip": "203.0.113.10",
        "port": 26882,
        "certificate": "/etc/hysteria/certs/fullchain.pem",
        "private_key": "/etc/hysteria/certs/privkey.pem",
        "obfs_password": "obfs-secret",
        "stats_secret": "stats-secret",
        "users": {"alice": "client-secret"},
    }
    values.update(overrides)
    return cm.build_hysteria_config(**values)


def test_build_config_has_expected_hysteria2_fields():
    config = make_config()

    assert config["listen"] == "0.0.0.0:26882"
    assert config["tls"]["sniGuard"] == "dns-san"
    assert config["auth"] == {
        "type": "userpass",
        "userpass": {"alice": "client-secret"},
    }
    assert config["obfs"]["type"] == "salamander"
    assert config["obfs"]["salamander"]["password"] == "obfs-secret"
    assert config["udpIdleTimeout"] == "60s"
    assert config["trafficStats"]["listen"] == "127.0.0.1:9999"


def test_build_config_rejects_non_ipv4_and_invalid_port():
    with pytest.raises(ValueError, match="IP-адрес"):
        make_config(ip="not-an-ip")
    with pytest.raises(ValueError, match="только IPv4"):
        make_config(ip="2001:db8::1")
    with pytest.raises(ValueError, match="порт"):
        make_config(port=70000)


def test_validate_config_rejects_missing_salamander_secret():
    config = make_config()
    config["obfs"]["salamander"]["password"] = ""

    valid, problems = cm.validate_hysteria_config(config, require_tls_files=False)

    assert not valid
    assert "Не задан пароль Salamander" in problems


def test_save_and_load_config_round_trip(tmp_path, monkeypatch):
    path = tmp_path / "hysteria.json"
    config = make_config()
    monkeypatch.setattr(cm, "HYSTERIA_CONF", path)

    cm.save_hysteria_config(config)

    assert json.loads(path.read_text(encoding="utf-8")) == config
    assert cm.load_hysteria_config() == config
    assert cm.get_hysteria_port() == 26882
    assert cm.get_hysteria_users() == {"alice": "client-secret"}


def test_get_hysteria_port_rejects_bad_listen_values():
    assert cm.get_hysteria_port({"listen": "0.0.0.0:0"}) is None
    assert cm.get_hysteria_port({"listen": "not-a-listen-address"}) is None
