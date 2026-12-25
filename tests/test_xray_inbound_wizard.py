from types import SimpleNamespace

from handlers.admin import xray_inbound_wizard as wizard
from handlers.admin import xray_resources


class FakeBot:
    def __init__(self):
        self.edits = []
        self.sent = []
        self.steps = []

    def edit_message_text(self, *args, **kwargs):
        self.edits.append((args, kwargs))

    def send_message(self, *args, **kwargs):
        result = SimpleNamespace(message_id=len(self.sent) + 100)
        self.sent.append((args, kwargs))
        return result

    def register_next_step_handler_by_chat_id(self, cid, handler):
        self.steps.append((cid, handler))

    def clear_step_handler_by_chat_id(self, cid):
        return None


def _call():
    return SimpleNamespace(message=SimpleNamespace(message_id=42))


def _config():
    return {
        "inbounds": [
            {
                "tag": "vless-main",
                "listen": "0.0.0.0",
                "port": 443,
                "protocol": "vless",
                "settings": {
                    "clients": [{"id": "uuid", "email": "old", "level": 0}],
                    "decryption": "none",
                },
                "streamSettings": {
                    "network": "tcp",
                    "security": "reality",
                    "realitySettings": {
                        "dest": "example.com:443",
                        "serverNames": ["example.com"],
                        "privateKey": "private",
                        "shortIds": ["1234"],
                    },
                },
            }
        ],
        "outbounds": [{"tag": "direct", "protocol": "freedom"}],
        "routing": {"rules": []},
    }


def _message(text):
    return SimpleNamespace(chat=SimpleNamespace(id=7), text=text)


def test_add_inbound_clones_reality_template_and_clears_clients(monkeypatch):
    bot = FakeBot()
    config = _config()
    applied = []
    monkeypatch.setattr(wizard, "is_admin", lambda _cid: True)
    monkeypatch.setattr(xray_resources, "is_admin", lambda _cid: True)
    monkeypatch.setattr(wizard.config_manager, "load_xray_config", lambda: config)
    monkeypatch.setattr(
        wizard,
        "add_inbound",
        lambda resource, expected_config=None: applied.append(
            (resource, expected_config)
        )
        or {"backup": "/backup/xray.json"},
    )

    assert wizard.start_add_inbound(
        bot, 7, _call(), "xray:resource:add_inbound"
    ).text is None
    template_button = bot.edits[-1][1]["reply_markup"].keyboard[0][0]
    assert "VLESS" in template_button.text\n    assert "vless-main" not in template_button.text\n    callback = template_button.callback_data\n    assert wizard.handle_add_inbound_template(
        bot, 7, _call(), callback
    ).text is None

    bot.steps[-1][1](_message("vless-extra"))
    bot.steps[-1][1](_message("8443"))

    preview = bot.sent[-1][0][1]
    assert "vless-extra" in preview
    assert "8443" in preview

    result = wizard.confirm_add_inbound(
        bot, 7, _call(), "xray:resource:add_inbound:confirm"
    )

    assert result.text is None
    resource, expected = applied[0]
    assert resource["tag"] == "vless-extra"
    assert resource["port"] == 8443
    assert resource["settings"]["clients"] == []
    assert resource["streamSettings"] == config["inbounds"][0]["streamSettings"]
    assert expected == config


def test_add_inbound_rejects_invalid_tag_and_port(monkeypatch):
    bot = FakeBot()
    monkeypatch.setattr(wizard, "is_admin", lambda _cid: True)
    monkeypatch.setattr(wizard.config_manager, "load_xray_config", lambda: _config())

    wizard.start_add_inbound(bot, 7, _call(), "xray:resource:add_inbound")
    callback = bot.edits[-1][1]["reply_markup"].keyboard[0][0].callback_data
    wizard.handle_add_inbound_template(bot, 7, _call(), callback)

    bot.steps[-1][1](_message("bad tag"))
    assert "Некорректный tag" in bot.sent[-1][0][1]

    bot.steps[-1][1](_message("valid-tag"))
    bot.steps[-1][1](_message("70000"))
    assert "Порт должен быть числом" in bot.sent[-2][0][1]



def test_add_inbound_can_clone_socks_template_and_clear_accounts(monkeypatch):
    bot = FakeBot()
    config = _config()
    config["inbounds"] = [
        {
            "tag": "socks-main",
            "listen": "127.0.0.1",
            "port": 1080,
            "protocol": "socks",
            "settings": {
                "auth": "password",
                "accounts": [{"user": "old", "pass": "hidden"}],
            },
        }
    ]
    applied = []
    monkeypatch.setattr(wizard, "is_admin", lambda _cid: True)
    monkeypatch.setattr(xray_resources, "is_admin", lambda _cid: True)
    monkeypatch.setattr(wizard.config_manager, "load_xray_config", lambda: config)
    monkeypatch.setattr(
        wizard,
        "add_inbound",
        lambda resource, expected_config=None: applied.append(
            (resource, expected_config)
        )
        or {"backup": "/backup/xray.json"},
    )

    wizard.start_add_inbound(bot, 10, _call(), "xray:resource:add_inbound")
    template_button = bot.edits[-1][1]["reply_markup"].keyboard[0][0]
    assert "SOCKS" in template_button.text\n    assert "socks-main" not in template_button.text
    wizard.handle_add_inbound_template(
        bot, 10, _call(), template_button.callback_data
    )
    bot.steps[-1][1](
        SimpleNamespace(chat=SimpleNamespace(id=10), text="socks-new")
    )
    bot.steps[-1][1](
        SimpleNamespace(chat=SimpleNamespace(id=10), text="1081")
    )

    result = wizard.confirm_add_inbound(
        bot, 10, _call(), "xray:resource:add_inbound:confirm"
    )

    assert result.text is None
    resource, expected = applied[0]
    assert resource["tag"] == "socks-new"
    assert resource["protocol"] == "socks"
    assert resource["port"] == 1081
    assert resource["settings"]["accounts"] == []
    assert resource["settings"]["auth"] == "password"
    assert expected == config



def test_add_inbound_wizard_rejects_wildcard_port_overlap(monkeypatch):
    bot = FakeBot()
    config = _config()
    config["inbounds"][0]["port"] = 8443
    applied = []
    monkeypatch.setattr(wizard, "is_admin", lambda _cid: True)
    monkeypatch.setattr(wizard.config_manager, "load_xray_config", lambda: config)
    monkeypatch.setattr(
        wizard,
        "add_inbound",
        lambda *args, **kwargs: applied.append(args) or {"backup": None},
    )

    wizard.start_add_inbound(bot, 7, _call(), "xray:resource:add_inbound")
    callback = bot.edits[-1][1]["reply_markup"].keyboard[0][0].callback_data
    wizard.handle_add_inbound_template(bot, 7, _call(), callback)
    bot.steps[-1][1](_message("vless-overlap"))
    bot.steps[-1][1](_message("8443"))

    assert "конфликтует" in bot.sent[-2][0][1]
    assert wizard._DRAFTS[7].get("resource") is None
    assert applied == []
