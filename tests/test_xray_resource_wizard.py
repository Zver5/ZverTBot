from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from handlers.admin import xray_resource_wizard as wizard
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
                "settings": {"clients": []},
            }
        ],
        "outbounds": [
            {"tag": "direct", "protocol": "freedom"},
            {
                "tag": "proxy-template",
                "protocol": "socks",
                "settings": {"servers": [{"address": "192.0.2.20", "port": 1080}]},
            },
        ],
        "routing": {"rules": []},
    }


@pytest.fixture(autouse=True)
def allow_legacy_admin_actor_checks(monkeypatch):
    monkeypatch.setattr(
        wizard,
        "is_admin_actor",
        lambda chat_id, user_id, bot: wizard.is_admin(chat_id),
    )


def test_wizard_text_input_rejects_non_admin_group_actor(monkeypatch):
    from core.access import clear_admin_actor_cache, is_admin_actor

    bot = Mock()
    bot.get_chat_member.return_value.status = "member"
    message = SimpleNamespace(
        chat=SimpleNamespace(id=123),
        from_user=SimpleNamespace(id=456),
        text="unauthorized-outbound",
    )

    clear_admin_actor_cache()
    monkeypatch.setattr(wizard, "is_admin_actor", is_admin_actor)

    wizard._receive_tag(bot, message)

    bot.register_next_step_handler_by_chat_id.assert_called_once()
    bot.send_message.assert_not_called()
    bot.edit_message_text.assert_not_called()


def test_add_outbound_wizard_previews_and_uses_transaction(monkeypatch):
    bot = FakeBot()
    config = _config()
    applied = []
    monkeypatch.setattr(wizard, "is_admin", lambda _cid: True)
    monkeypatch.setattr(xray_resources, "is_admin", lambda _cid: True)
    monkeypatch.setattr(wizard.config_manager, "load_xray_config", lambda: config)

    def add_resource(resource, expected_config=None):
        applied.append((resource, expected_config))
        return {"backup": "/backup/xray.json"}

    monkeypatch.setattr(wizard, "add_outbound", add_resource)

    assert wizard.start_add_outbound(
        bot, 7, _call(), "xray:resource:add_outbound"
    ).text is None
    visible_labels = [
        button.text
        for row in bot.edits[-1][1]["reply_markup"].keyboard
        for button in row
    ]
    assert visible_labels == [
        "📋 Создать копию внешнего подключения",
        "❌ Отмена",
    ]
    assert wizard.handle_add_outbound_type(
        bot, 7, _call(), "xray:resource:add_outbound:type:freedom"
    ).text is None
    bot.steps[-1][1](
        SimpleNamespace(
            chat=SimpleNamespace(id=7), text="direct-eu", message_id=55
        )
    )
    assert "direct-eu" in bot.sent[-1][0][1]

    result = wizard.confirm_add_outbound(
        bot, 7, _call(), "xray:resource:add_outbound:confirm"
    )
    assert result.text is None
    expected = {"tag": "direct-eu", "protocol": "freedom", "settings": {}}
    assert applied == [(expected, config)]


def test_add_outbound_rejects_invalid_tag_without_creating(monkeypatch):
    bot = FakeBot()
    monkeypatch.setattr(wizard, "is_admin", lambda _cid: True)
    monkeypatch.setattr(
        wizard.config_manager, "load_xray_config", lambda: _config()
    )
    wizard.start_add_outbound(bot, 8, _call(), "xray:resource:add_outbound")
    wizard.handle_add_outbound_type(
        bot, 8, _call(), "xray:resource:add_outbound:type:freedom"
    )
    bot.steps[-1][1](
        SimpleNamespace(
            chat=SimpleNamespace(id=8), text="bad tag", message_id=56
        )
    )
    assert "Некорректный tag" in bot.sent[-1][0][1]
    assert wizard._DRAFTS[8].get("resource") is None



def test_add_outbound_wizard_rejects_system_only_templates(monkeypatch):
    bot = FakeBot()
    config = _config()
    config["outbounds"] = [
        {"tag": "direct", "protocol": "freedom"},
        {"tag": "block", "protocol": "blackhole"},
        {"tag": "zvertbot-cascade-chain123", "protocol": "vless"},
    ]
    monkeypatch.setattr(wizard, "is_admin", lambda _cid: True)
    monkeypatch.setattr(wizard.config_manager, "load_xray_config", lambda: config)

    result = wizard.start_add_outbound(
        bot, 12, _call(), "xray:resource:add_outbound"
    )

    assert result.show_alert is True
    assert "Нет внешних исходящих подключений" in result.text
    assert 12 not in wizard._DRAFTS


def test_add_outbound_can_clone_existing_protocol_template(monkeypatch):
    bot = FakeBot()
    config = _config()
    template = {
        "tag": "socks-upstream",
        "protocol": "socks",
        "settings": {
            "servers": [{"address": "192.0.2.10", "port": 1080}]
        },
    }
    config["outbounds"].extend([
        template,
        {"tag": "block", "protocol": "blackhole"},
        {"tag": "zvertbot-cascade-chain123", "protocol": "vless"},
        {"tag": "api", "protocol": "freedom"},
    ])
    config["api"] = {"tag": "api"}
    applied = []
    monkeypatch.setattr(wizard, "is_admin", lambda _cid: True)
    monkeypatch.setattr(xray_resources, "is_admin", lambda _cid: True)
    monkeypatch.setattr(wizard.config_manager, "load_xray_config", lambda: config)
    monkeypatch.setattr(
        wizard,
        "add_outbound",
        lambda resource, expected_config=None: applied.append(
            (resource, expected_config)
        )
        or {"backup": "/backup/xray.json"},
    )

    wizard.start_add_outbound(bot, 9, _call(), "xray:resource:add_outbound")
    clone_button = next(
        button
        for row in bot.edits[-1][1]["reply_markup"].keyboard
        for button in row
        if button.callback_data.endswith(":clone")
    )
    wizard.handle_add_outbound_type(bot, 9, _call(), clone_button.callback_data)
    template_labels = [
        button.text
        for row in bot.edits[-1][1]["reply_markup"].keyboard
        for button in row
    ]
    assert any("socks-upstream" in label for label in template_labels)
    assert not any(
        any(protected in label for protected in ("direct", "block", "cascade", "api"))
        for label in template_labels
    )
    template_button = next(
        button
        for row in bot.edits[-1][1]["reply_markup"].keyboard
        for button in row
        if "socks-upstream" in button.text
    )
    wizard.handle_add_outbound_type(
        bot, 9, _call(), template_button.callback_data
    )
    bot.steps[-1][1](
        SimpleNamespace(chat=SimpleNamespace(id=9), text="socks-copy")
    )

    result = wizard.confirm_add_outbound(
        bot, 9, _call(), "xray:resource:add_outbound:confirm"
    )

    assert result.text is None
    resource, expected = applied[0]
    assert resource["tag"] == "socks-copy"
    assert resource["protocol"] == "socks"
    assert resource["settings"] == template["settings"]
    assert expected == config
