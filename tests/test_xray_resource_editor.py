from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from handlers.admin import xray_resource_editor as editor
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
                "protocol": "vless",
                "listen": "0.0.0.0",
                "port": 443,
                "settings": {
                    "clients": [{"id": "hidden-id", "email": "client"}],
                    "decryption": "none",
                },
                "streamSettings": {"network": "tcp", "security": "reality"},
            }
        ],
        "outbounds": [{"tag": "direct", "protocol": "freedom", "settings": {}}],
        "routing": {"rules": []},
    }


def _message(text):
    return SimpleNamespace(chat=SimpleNamespace(id=7), text=text)


@pytest.fixture(autouse=True)
def allow_legacy_admin_actor_checks(monkeypatch):
    monkeypatch.setattr(
        editor,
        "is_admin_actor",
        lambda chat_id, user_id, bot: editor.is_admin(chat_id),
    )


def test_editor_text_input_rejects_non_admin_group_actor(monkeypatch):
    from core.access import clear_admin_actor_cache, is_admin_actor

    bot = Mock()
    bot.get_chat_member.return_value.status = "member"
    message = _message("8443")
    message.chat.id = 123
    message.from_user = SimpleNamespace(id=456)

    clear_admin_actor_cache()
    monkeypatch.setattr(editor, "is_admin_actor", is_admin_actor)

    editor._receive_value(bot, message)

    bot.register_next_step_handler_by_chat_id.assert_called_once()
    bot.send_message.assert_not_called()
    bot.edit_message_text.assert_not_called()


def test_structured_editor_updates_inbound_scalar_transactionally(monkeypatch):
    bot = FakeBot()
    config = _config()
    applied = []
    monkeypatch.setattr(editor, "is_admin", lambda _cid: True)
    monkeypatch.setattr(xray_resources, "is_admin", lambda _cid: True)
    monkeypatch.setattr(editor.config_manager, "load_xray_config", lambda: config)

    def update(tag, replacement, expected_config=None):
        applied.append((tag, replacement, expected_config))
        return {"backup": "/backup/xray.json"}

    monkeypatch.setattr(editor, "update_inbound", update)
    token = xray_resources._register_resource_token(7, "inbound", "vless-main")
    callback = f"xray:resource:edit:inbound:{token}"

    assert editor.start_edit_resource(bot, 7, _call(), callback).text is None
    buttons = [
        button
        for row in bot.edits[-1][1]["reply_markup"].keyboard
        for button in row
    ]
    port_button = next(button for button in buttons if button.text.startswith("port"))
    assert editor.handle_edit_resource_field(
        bot, 7, _call(), port_button.callback_data
    ).text is None

    bot.steps[-1][1](_message("8443"))
    assert "8443" in bot.sent[-1][0][1]

    result = editor.confirm_edit_resource(
        bot, 7, _call(), "xray:resource:edit_confirm"
    )

    assert result.text is None
    tag, replacement, expected = applied[0]
    assert tag == "vless-main"
    assert replacement["port"] == 8443
    assert replacement["settings"]["clients"] == config["inbounds"][0][
        "settings"
    ]["clients"]
    assert expected == config


def test_structured_editor_rejects_non_integer_port(monkeypatch):
    bot = FakeBot()
    monkeypatch.setattr(editor, "is_admin", lambda _cid: True)
    monkeypatch.setattr(editor.config_manager, "load_xray_config", lambda: _config())
    token = xray_resources._register_resource_token(8, "inbound", "vless-main")
    editor.start_edit_resource(
        bot, 8, _call(), f"xray:resource:edit:inbound:{token}"
    )
    buttons = [
        button
        for row in bot.edits[-1][1]["reply_markup"].keyboard
        for button in row
    ]
    port_button = next(button for button in buttons if button.text.startswith("port"))
    editor.handle_edit_resource_field(bot, 8, _call(), port_button.callback_data)
    bot.steps[-1][1](
        SimpleNamespace(chat=SimpleNamespace(id=8), text="not-a-port")
    )
    assert "Ожидается целое число" in bot.sent[-1][0][1]



def test_editor_rejects_non_finite_float_values():
    with pytest.raises(ValueError, match="конечным"):
        editor._parse_value("nan", 1.5)
    with pytest.raises(ValueError, match="конечным"):
        editor._parse_value("inf", 1.5)


def test_editor_rejects_api_owned_outbound(monkeypatch):
    bot = FakeBot()
    config = _config()
    config["api"] = {"tag": "api"}
    config["outbounds"].append(
        {"tag": "api", "protocol": "freedom", "settings": {}}
    )
    monkeypatch.setattr(editor, "is_admin", lambda _cid: True)
    monkeypatch.setattr(editor.config_manager, "load_xray_config", lambda: config)
    token = xray_resources._register_resource_token(10, "outbound", "api")

    result = editor.start_edit_resource(
        bot, 10, _call(), f"xray:resource:edit:outbound:{token}"
    )

    assert result.show_alert is True
    assert "Служебный API outbound" in result.text


def test_editor_masks_secret_key_spellings_with_underscores():
    resource = {
        "tag": "vless-main",
        "settings": {
            "private_key": "must-not-appear",
            "public-key": "must-not-appear",
            "secret_key": "must-not-appear",
            "pre_shared_key": "must-not-appear",
            "auth": "must-not-appear",
            "Authorization": "must-not-appear",
            "obfs_password": "must-not-appear",
            "client_secret": "must-not-appear",
            "auth_token": "must-not-appear",
            "serverName": "example.com",
        },
    }

    fields = list(editor._walk_fields(resource))

    assert [path for path, _ in fields] == [("settings", "serverName")]
