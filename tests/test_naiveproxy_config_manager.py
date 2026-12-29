import json

import pytest

from services.naiveproxy import config_manager as cm
from services.naiveproxy.link_generator import naiveproxy_get_link


def make_config(**overrides):
    values = {
        "host": "203.0.113.10",
        "port": 8443,
        "certificate": "/etc/hysteria/certs/current/fullchain.pem",
        "private_key": "/etc/hysteria/certs/current/privkey.pem",
        "web_root": "/var/www/naiveproxy",
        "users": {"alice": "a" * 32},
    }
    values.update(overrides)
    return cm.build_naive_config(**values)


def test_build_config_validates_server_and_credentials():
    config = make_config()
    assert cm.validate_naive_config(config) == (True, [])
    assert config["users"] == {"alice": "a" * 32}


@pytest.mark.parametrize(
    "override, message",
    [
        ({"host": ""}, "адрес"),
        ({"port": 0}, "TCP-порт"),
        ({"certificate": ""}, "TLS-сертификат"),
        ({"private_key": ""}, "ключ"),
        ({"users": {}}, "хотя бы один"),
        ({"users": {"bad name": "a" * 32}}, "пользователя"),
        ({"users": {"alice": "short"}}, "пользователя"),
        ({"web_root": "relative"}, "абсолютным"),
    ],
)
def test_build_config_rejects_invalid_values(override, message):
    with pytest.raises(ValueError, match=message):
        make_config(**override)


def test_save_and_load_config_round_trip(tmp_path):
    path = tmp_path / "naive.json"
    config = make_config()
    cm.save_naive_config(config, path)
    assert json.loads(path.read_text(encoding="utf-8")) == config
    assert cm.load_naive_config(path) == config


def test_caddyfile_contains_naive_forward_proxy_and_bounded_access_logging():
    caddyfile = cm.build_caddyfile(make_config())
    assert "route {" in caddyfile
    assert "http.log.error" not in caddyfile
    assert "forward_proxy" in caddyfile
    assert "basic_auth alice " + "a" * 32 in caddyfile
    assert "hide_ip" in caddyfile
    assert "hide_via" in caddyfile
    assert "probe_resistance" in caddyfile
    assert "log {" in caddyfile
    assert "output file /var/log/naiveproxy/access.log" in caddyfile
    assert "format json" in caddyfile
    assert "roll_size 10MiB" in caddyfile
    assert "roll_keep 5" in caddyfile
    assert "file_server" in caddyfile
    # Bind only the configured listener port and disable Caddy's implicit
    # HTTP redirect listener, which requires privileged port 80.
    assert "admin 127.0.0.1:2019" in caddyfile
    assert "admin off" not in caddyfile
    assert "auto_https disable_redirects" in caddyfile
    assert ":8443 {" in caddyfile
    assert ", 203.0.113.10" not in caddyfile
    assert ":80" not in caddyfile
    assert ":443" not in caddyfile


def test_caddyfile_accepts_uri_safe_password_with_slash():
    config = make_config(users={"alice": "pass/word" + "x" * 24})
    assert "basic_auth alice pass/word" in cm.build_caddyfile(config)


def test_password_rejects_whitespace_and_caddyfile_injection():
    with pytest.raises(ValueError, match="пользователя"):
        make_config(users={"alice": "bad password" + "x" * 20})
    with pytest.raises(ValueError, match="пользователя"):
        make_config(users={"alice": "bad\n}" + "x" * 20})


def test_link_generator_quotes_password_and_returns_empty_for_missing_user(
    monkeypatch,
):
    config = make_config(users={"alice": "pass/word" + "x" * 24})
    monkeypatch.setattr(
        "services.naiveproxy.link_generator.load_naive_config",
        lambda: config,
    )
    assert naiveproxy_get_link("alice") == (
        "naive+https://alice:pass%2Fword"
        + "x" * 24
        + "@203.0.113.10:8443?padding=true#NaiveProxy"
    )
    assert naiveproxy_get_link("missing") == ""



def test_naiveproxy_paths_are_shared_with_central_configuration():
    from config import paths

    assert cm.NAIVEPROXY_CONF is paths.NAIVEPROXY_CONF
    assert cm.HYSTERIA_CERT is paths.HYSTERIA_CERT
    assert cm.HYSTERIA_KEY is paths.HYSTERIA_KEY
