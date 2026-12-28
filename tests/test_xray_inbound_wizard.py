from types import SimpleNamespace

import pytest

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


def _start_wizard(bot, config, monkeypatch, *, chat_id=7):
    monkeypatch.setattr(wizard, "is_admin", lambda _cid: True)
    monkeypatch.setattr(xray_resources, "is_admin", lambda _cid: True)
    monkeypatch.setattr(
        xray_resources,
        "load_inbound_registry",
        lambda: {"schema_version": 1, "names": {}},
    )
    monkeypatch.setattr(wizard.config_manager, "load_xray_config", lambda: config)
    wizard.start_add_inbound(bot, chat_id, _call(), "xray:resource:add_inbound")
    template_button = bot.edits[-1][1]["reply_markup"].keyboard[0][0]
    wizard.handle_add_inbound_template(
        bot, chat_id, _call(), template_button.callback_data
    )


@pytest.fixture(autouse=True)
def allow_legacy_admin_actor_checks(monkeypatch):
    monkeypatch.setattr(
        wizard,
        "is_admin_actor",
        lambda chat_id, user_id, bot: wizard.is_admin(chat_id),
    )


def test_add_inbound_clones_template_and_automatically_assigns_free_port(monkeypatch):
    bot = FakeBot()
    config = _config()
    applied = []
    _start_wizard(bot, config, monkeypatch)
    monkeypatch.setattr(wizard, "_find_available_inbound_port", lambda *_args: 18443)
    monkeypatch.setattr(wizard.secrets, "randbelow", lambda _limit: 48419)
    saved_names = []
    monkeypatch.setattr(
        wizard,
        "save_inbound_name",
        lambda tag, name: saved_names.append((tag, name)),
    )
    monkeypatch.setattr(
        wizard,
        "add_inbound",
        lambda resource, expected_config=None: applied.append(
            (resource, expected_config)
        ) or {"backup": "/backup/xray.json"},
    )

    bot.steps[-1][1](_message("Основной VPN"))
    preview = bot.sent[-1][0][1]
    assert "Основной VPN" in preview
    assert "in-58419-tcp" in preview
    assert "18443" in preview
    assert "подобран автоматически" in preview

    result = wizard.confirm_add_inbound(
        bot, 7, _call(), "xray:resource:add_inbound:confirm"
    )

    assert result.text is None
    resource, expected = applied[0]
    assert resource["tag"] == "in-58419-tcp"
    assert saved_names == [("in-58419-tcp", "Основной VPN")]
    assert resource["port"] == 18443
    assert resource["settings"]["clients"] == []
    assert resource["streamSettings"] == config["inbounds"][0]["streamSettings"]
    assert expected == config


def test_add_inbound_rejects_empty_or_too_long_name(monkeypatch):
    bot = FakeBot()
    config = _config()
    _start_wizard(bot, config, monkeypatch)
    bot.steps[-1][1](_message("x" * 49))
    assert "от 1 до 48 символов" in bot.sent[-1][0][1]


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
    _start_wizard(bot, config, monkeypatch, chat_id=10)
    monkeypatch.setattr(wizard, "_find_available_inbound_port", lambda *_args: 1081)
    monkeypatch.setattr(wizard.secrets, "randbelow", lambda _limit: 123)
    monkeypatch.setattr(wizard, "save_inbound_name", lambda *_args: None)
    monkeypatch.setattr(
        wizard,
        "add_inbound",
        lambda resource, expected_config=None: applied.append(
            (resource, expected_config)
        ) or {"backup": "/backup/xray.json"},
    )

    bot.steps[-1][1](SimpleNamespace(chat=SimpleNamespace(id=10), text="SOCKS резерв"))
    result = wizard.confirm_add_inbound(
        bot, 10, _call(), "xray:resource:add_inbound:confirm"
    )

    assert result.text is None
    resource, expected = applied[0]
    assert resource["tag"] == "in-10123-tcp"
    assert resource["protocol"] == "socks"
    assert resource["port"] == 1081
    assert resource["settings"]["accounts"] == []
    assert resource["settings"]["auth"] == "password"
    assert expected == config


def test_find_available_port_skips_ports_already_in_xray(monkeypatch):
    config = _config()
    candidates = iter([443, 18443])
    bind_addresses = []
    class FakeSocket:
        def __enter__(self):
            return self
        def __exit__(self, *_args):
            return None
        def bind(self, address):
            bind_addresses.append(address)
        def getsockname(self):
            return ("127.0.0.1", next(candidates))
    monkeypatch.setattr(wizard.socket, "socket", lambda *_args: FakeSocket())
    assert wizard._find_available_inbound_port(config, "0.0.0.0") == 18443
    assert bind_addresses == [("127.0.0.1", 0), ("127.0.0.1", 0)]


def test_find_available_port_fails_when_no_candidate_is_free(monkeypatch):
    config = _config()
    monkeypatch.setattr(
        wizard,
        "find_inbound_port_conflict",
        lambda *_args: {"tag": "occupied"},
    )
    class FakeSocket:
        def __enter__(self):
            return self
        def __exit__(self, *_args):
            return None
        def bind(self, _address):
            return None
        def getsockname(self):
            return ("0.0.0.0", 443)
    monkeypatch.setattr(wizard.socket, "socket", lambda *_args: FakeSocket())
    import pytest
    with pytest.raises(RuntimeError, match="свободный TCP-порт"):
        wizard._find_available_inbound_port(config, "0.0.0.0", attempts=2)


def test_server_inbound_inventory_is_informational_without_buttons(monkeypatch):
    bot = FakeBot()
    config = _config()
    monkeypatch.setattr(xray_resources, "is_admin", lambda _cid: True)
    monkeypatch.setattr(
        xray_resources.config_manager, "load_xray_config", lambda: config
    )
    xray_resources.show_xray_inbounds(bot, 7, _call(), "xray:inbounds")
    text = bot.edits[-1][0][0]
    keyboard = bot.edits[-1][1]["reply_markup"]
    callbacks = [
        button.callback_data
        for row in keyboard.keyboard
        for button in row
    ]
    assert "VLESS" in text
    assert "Порт: <code>443</code>" in text
    assert "Tag: <code>vless-main</code>" in text
    assert "0.0.0.0:443" not in text
    assert "vless-main" in text
    assert all("xray:resource:view:inbound:" not in value for value in callbacks)
    assert "xray:resources" in callbacks
    assert "xray:resource:add_inbound" in callbacks


def test_generated_inbound_tag_retries_when_identifier_is_already_used(monkeypatch):
    bot = FakeBot()
    config = _config()
    config["outbounds"].append({"tag": "in-11111-tcp", "protocol": "freedom"})
    _start_wizard(bot, config, monkeypatch, chat_id=12)
    monkeypatch.setattr(wizard, "_find_available_inbound_port", lambda *_args: 18444)
    identifiers = iter([1111, 2222])
    monkeypatch.setattr(wizard.secrets, "randbelow", lambda _limit: next(identifiers))

    bot.steps[-1][1](
        SimpleNamespace(chat=SimpleNamespace(id=12), text="Резервный вход")
    )

    preview = bot.sent[-1][0][1]
    assert "in-11111-tcp" not in preview
    assert "in-12222-tcp" in preview


def test_foreign_group_admin_cannot_consume_owned_inbound_input(monkeypatch):
    bot = FakeBot()
    cid = -100123
    draft = {
        "owner_id": 1234,
        "template": {"tag": "template"},
        "config": _config(),
    }
    monkeypatch.setattr(wizard, "_DRAFTS", {cid: draft})
    monkeypatch.setattr(wizard, "is_admin", lambda _cid: True)
    message = SimpleNamespace(
        chat=SimpleNamespace(id=cid),
        from_user=SimpleNamespace(id=5678),
        text="attempted takeover",
    )

    wizard._receive_name(bot, message)

    assert draft == {
        "owner_id": 1234,
        "template": {"tag": "template"},
        "config": _config(),
    }
    assert len(bot.steps) == 1
    assert bot.steps[0][0] == cid
