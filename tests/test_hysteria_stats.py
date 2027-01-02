import json

from services.hysteria import stats


def test_get_hysteria_traffic_uses_local_api_and_auth(monkeypatch, tmp_path):
    config_path = tmp_path / "hysteria.json"
    config_path.write_text(
        json.dumps(
            {
                "trafficStats": {
                    "listen": "127.0.0.1:9999",
                    "secret": "local-secret",
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(stats, "HYSTERIA_CONF", config_path)
    captured = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return b'{"alice":{"tx":200,"rx":100}}'

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["authorization"] = request.get_header("Authorization")
        captured["timeout"] = timeout
        return Response()

    monkeypatch.setattr(stats.urllib.request, "urlopen", fake_urlopen)

    assert stats.get_hysteria_traffic() == {"alice": {"tx": 200, "rx": 100}}
    assert captured == {
        "url": "http://127.0.0.1:9999/traffic",
        "authorization": "local-secret",
        "timeout": 3,
    }


def test_get_hysteria_online_returns_device_counts(monkeypatch):
    monkeypatch.setattr(
        stats,
        "_get_api",
        lambda path: {"alice": 2} if path == "/online" else None,
    )

    assert stats.get_hysteria_online() == {"alice": 2}



def test_api_settings_brackets_ipv6_listener_and_uses_loopback(monkeypatch, tmp_path):
    config_path = tmp_path / "hysteria.json"
    config_path.write_text(
        json.dumps(
            {
                "trafficStats": {
                    "listen": "[::]:9999",
                    "secret": "local-secret",
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(stats, "HYSTERIA_CONF", config_path)

    assert stats._api_settings() == ("http://[::1]:9999", "local-secret")


def test_api_settings_rejects_out_of_range_port(tmp_path, monkeypatch):
    config_path = tmp_path / "hysteria.json"
    config_path.write_text(
        json.dumps(
            {
                "trafficStats": {
                    "listen": "127.0.0.1:70000",
                    "secret": "local-secret",
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(stats, "HYSTERIA_CONF", config_path)

    assert stats._api_settings() is None


def test_api_settings_rejects_missing_secret(tmp_path, monkeypatch):
    config_path = tmp_path / "hysteria.json"
    config_path.write_text(
        json.dumps({"trafficStats": {"listen": "127.0.0.1:9999"}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(stats, "HYSTERIA_CONF", config_path)

    assert stats._api_settings() is None

def test_api_settings_rejects_non_object_config(tmp_path, monkeypatch):
    config_path = tmp_path / "hysteria.json"
    config_path.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(stats, "HYSTERIA_CONF", config_path)

    assert stats._api_settings() is None


def test_get_hysteria_traffic_rejects_incomplete_and_negative_counters(monkeypatch):
    monkeypatch.setattr(
        stats,
        "_get_api",
        lambda _path: {
            "missing_rx": {"tx": 100},
            "negative": {"tx": -1, "rx": 20},
            "valid": {"tx": "200", "rx": "300"},
        },
    )

    assert stats.get_hysteria_traffic() is None


def test_get_hysteria_online_rejects_negative_device_counts(monkeypatch):
    monkeypatch.setattr(
        stats,
        "_get_api",
        lambda _path: {"negative": -1, "valid": "2"},
    )

    assert stats.get_hysteria_online() is None

def test_get_hysteria_traffic_rejects_boolean_counters(monkeypatch):
    monkeypatch.setattr(
        stats,
        "_get_api",
        lambda _path: {"alice": {"tx": True, "rx": 100}},
    )

    assert stats.get_hysteria_traffic() is None


def test_get_hysteria_online_rejects_boolean_device_count(monkeypatch):
    monkeypatch.setattr(
        stats,
        "_get_api",
        lambda _path: {"alice": True},
    )

    assert stats.get_hysteria_online() is None

def test_api_settings_maps_localhost_to_loopback_and_rejects_remote_hosts(
    monkeypatch, tmp_path
):
    config_path = tmp_path / "hysteria.json"
    monkeypatch.setattr(stats, "HYSTERIA_CONF", config_path)

    for listen in ("localhost:9999", "example.com:9999", "192.0.2.10:9999"):
        config_path.write_text(
            json.dumps(
                {
                    "trafficStats": {
                        "listen": listen,
                        "secret": "local-secret",
                    }
                }
            ),
            encoding="utf-8",
        )
        result = stats._api_settings()
        if listen.startswith("localhost:"):
            assert result == ("http://127.0.0.1:9999", "local-secret")
        else:
            assert result is None
