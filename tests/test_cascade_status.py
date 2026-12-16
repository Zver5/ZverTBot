from services.cascade import status


def test_status_reports_unconfigured_cascade(monkeypatch):
    monkeypatch.setattr(
        status,
        "load_xray_config",
        lambda: {
            "inbounds": [{"tag": "vless-main", "protocol": "vless", "port": 50837}],
            "outbounds": [{"tag": "direct", "protocol": "freedom"}],
            "routing": {"rules": []},
        },
    )

    text = status.get_cascade_status_text()

    assert "VPN-каскад" in text
    assert "VPN-каскад не активирован" in text
    assert "Входящие VLESS: `1`" in text
    assert "vless-main" in text
    assert "50837" in text
    assert "Исходящие VLESS: `0`" in text
    assert "Пока не настроены" in text


def test_status_previews_automatic_tag_for_legacy_inbound(monkeypatch):
    config = {
        "inbounds": [
            {
                "protocol": "vless",
                "port": 2097,
                "settings": {"clients": [{"id": "uuid-1", "email": "existing"}]},
            }
        ],
        "outbounds": [{"tag": "direct", "protocol": "freedom"}],
        "routing": {"rules": []},
    }
    monkeypatch.setattr(status, "load_xray_config", lambda: config)

    text = status.get_cascade_status_text()

    assert "без тега" in text
    assert "2097" in text
    assert "zvertbot-vless-in-2097" in text
    assert "при первом применении маршрутизации" in text
    assert "tag" not in config["inbounds"][0]


def test_status_counts_non_cascade_vless_outbound(monkeypatch):
    monkeypatch.setattr(
        status,
        "load_xray_config",
        lambda: {
            "inbounds": [],
            "outbounds": [
                {"tag": "direct", "protocol": "freedom"},
                {
                    "tag": "other-vless",
                    "protocol": "vless",
                    "settings": {"vnext": [{"address": "203.0.113.20", "port": 443}]},
                },
            ],
            "routing": {"rules": []},
        },
    )

    text = status.get_cascade_status_text()

    assert "Исходящие VLESS: `1`" in text
    assert "other-vless" in text
    assert "203.0.113.20:443" in text
    assert "VPN-каскад не активирован" in text


def test_status_reports_managed_outbound_and_route(monkeypatch):
    monkeypatch.setattr(
        status,
        "load_xray_config",
        lambda: {
            "inbounds": [{"tag": "vless-main", "protocol": "vless", "port": 50837}],
            "outbounds": [
                {
                    "tag": "zvertbot-cascade-de",
                    "protocol": "vless",
                    "settings": {"vnext": [{"address": "203.0.113.10", "port": 443}]},
                }
            ],
            "routing": {
                "rules": [
                    {
                        "type": "field",
                        "inboundTag": ["vless-main"],
                        "outboundTag": "zvertbot-cascade-de",
                    }
                ]
            },
        },
    )

    text = status.get_cascade_status_text()

    assert "Исходящие VLESS: `1`" in text
    assert "203.0.113.10:443" in text
    assert "Исходящее подключение каскада добавлено в Xray" in text
    assert "Правило маршрутизации: найдено" in text
    assert "фактический внешний IP" not in text
