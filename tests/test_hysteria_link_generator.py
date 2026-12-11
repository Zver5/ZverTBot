from urllib.parse import parse_qs, unquote, urlsplit

from services.hysteria import link_generator as lg


def test_hysteria_get_link_includes_ip_sni_auth_and_salamander(monkeypatch):
    config = {
        "listen": "0.0.0.0:26882",
        "auth": {"type": "userpass", "userpass": {"alice": "secret:with/symbols"}},
        "obfs": {"type": "salamander", "salamander": {"password": "obfs secret"}},
    }
    monkeypatch.setattr(lg, "SERVER_IP", "203.0.113.10")
    monkeypatch.setattr(lg, "load_hysteria_config", lambda: config)

    link = lg.hysteria_get_link("alice")
    parsed = urlsplit(link)
    query = parse_qs(parsed.query)

    assert parsed.scheme == "hysteria2"
    assert parsed.hostname == "203.0.113.10"
    assert parsed.port == 26882
    assert unquote(parsed.username) == "alice:secret:with/symbols"
    assert parsed.password is None
    assert query == {
        "obfs": ["salamander"],
        "obfs-password": ["obfs secret"],
        "sni": ["203.0.113.10"],
        "insecure": ["0"],
    }
    assert parsed.fragment == "alice"


def test_hysteria_get_link_returns_empty_for_unknown_user(monkeypatch):
    monkeypatch.setattr(
        lg,
        "load_hysteria_config",
        lambda: {
            "listen": "0.0.0.0:26882",
            "auth": {"type": "userpass", "userpass": {}},
            "obfs": {"type": "salamander", "salamander": {"password": "x"}},
        },
    )
    assert lg.hysteria_get_link("missing") == ""
