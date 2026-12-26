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
    assert "Каскад не настроен" in text
    assert "⬇️ *ВХОДЯЩИЕ ПОДКЛЮЧЕНИЯ · 1*" in text
    assert "🏷️ Тег: `vless-main`" in text
    assert "50837" in text
    assert "⬆️ *ВЫХОДЯЩИЕ ПОДКЛЮЧЕНИЯ · 0*" in text
    assert "обычным правилам VPN" in text
    assert "⬇️" in text
    assert "ВХОДЯЩИЙ ПОТОК" not in text
    assert "📥" not in text


def test_status_previews_automatic_tag_without_mutating_config(monkeypatch):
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

    assert "🏷️ Тег: `zvertbot-vless-in-2097`" in text
    assert "2097" in text
    assert "tag" not in config["inbounds"][0]


def test_status_excludes_non_cascade_vless_outbound(monkeypatch):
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

    assert "⬆️ *ВЫХОДЯЩИЕ ПОДКЛЮЧЕНИЯ · 0*" in text
    assert "other-vless" not in text
    assert "Каскад не настроен" in text


def test_status_shows_used_outbound(monkeypatch):
    tag = "zvertbot-cascade-0123456789abcdef0123456789abcdef"
    monkeypatch.setattr(
        status,
        "load_xray_config",
        lambda: {
            "inbounds": [
                {
                    "tag": "vless-main",
                    "protocol": "vless",
                    "port": 50837,
                    "settings": {"clients": [{"id": "uuid", "email": "alice"}]},
                }
            ],
            "outbounds": [
                {
                    "tag": tag,
                    "protocol": "vless",
                    "settings": {"vnext": [{"address": "203.0.113.10", "port": 443}]},
                }
            ],
            "routing": {
                "rules": [
                    {
                        "type": "field",
                        "inboundTag": ["vless-main"],
                        "user": ["alice"],
                        "outboundTag": tag,
                    }
                ]
            },
        },
    )

    text = status.get_cascade_status_text()

    assert "⬆️ *ВЫХОДЯЩИЕ ПОДКЛЮЧЕНИЯ · 1*" in text
    assert tag in text
    assert "↗️ Сервер: `203.0.113.10:443`" in text
    assert "🚦 Маршрутизация настроена" in text
    assert "🏷️ Тег: `" + tag + "`" in text
    assert "Каскад задействован" in text
    assert "inboundTag" not in text
    assert "routing" not in text


def test_status_marks_unrouted_outbound(monkeypatch):
    tag = "zvertbot-cascade-0123456789abcdef0123456789abcdef"
    monkeypatch.setattr(
        status,
        "load_xray_config",
        lambda: {
            "inbounds": [],
            "outbounds": [
                {
                    "tag": tag,
                    "protocol": "vless",
                    "settings": {"vnext": [{"address": "203.0.113.10", "port": 443}]},
                }
            ],
            "routing": {"rules": []},
        },
    )

    text = status.get_cascade_status_text()

    assert "⚪ Маршрутизация не настроена" in text
    assert "Каскад пока не задействован" in text
    assert "🚦 Маршрутизация настроена" not in text
