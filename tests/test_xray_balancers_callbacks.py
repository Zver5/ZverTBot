from core import callback_router


def test_xray_balancer_callbacks_are_registered_and_admin_only():
    cases = {
        "xray:balancers": "show_balancers",
        "xray:balancer:add": "start_add",
        "xray:balancer:add:confirm": "confirm_change",
        "xray:balancer:edit_confirm": "confirm_change",
        "xray:balancer:cancel": "cancel",
        "xray:balancer:view:abc123": "show_balancer",
        "xray:balancer:edit:abc123": "start_edit",
        "xray:balancer:delete:abc123": "request_delete",
        "xray:balancer:delete_confirm:abc123": "confirm_delete",
    }
    for callback, expected in cases.items():
        route = callback_router.resolve(callback)
        assert route is not None
        assert route.handler.__name__ == expected
        assert route.access is callback_router.CallbackAccess.ADMIN



def test_balancer_edit_preserves_advanced_fields(monkeypatch):
    from types import SimpleNamespace

    from handlers.admin import xray_balancers

    class FakeBot:
        def __init__(self):
            self.sent = []
            self.edits = []

        def send_message(self, *args, **kwargs):
            self.sent.append((args, kwargs))

        def edit_message_text(self, *args, **kwargs):
            self.edits.append((args, kwargs))

        def register_next_step_handler_by_chat_id(self, *_args):
            pass

    cid = 90210
    actor_id = 777
    config = {
        "outbounds": [
            {"tag": "proxy-main", "protocol": "freedom"},
            {"tag": "direct", "protocol": "freedom"},
        ],
        "routing": {
            "rules": [],
            "balancers": [
                {
                    "tag": "pool",
                    "selector": ["proxy-"],
                    "fallbackTag": "direct",
                    "strategy": {
                        "type": "leastLoad",
                        "settings": {"maxRTT": "1s"},
                    },
                    "customExtension": {"enabled": True},
                }
            ],
        },
    }
    monkeypatch.setattr(xray_balancers, "is_admin", lambda _cid: True)
    monkeypatch.setattr(
        xray_balancers, "is_admin_actor", lambda chat_id, user_id, bot: True
    )
    monkeypatch.setattr(
        xray_balancers.config_manager, "load_xray_config", lambda: config
    )
    call = SimpleNamespace(
        from_user=SimpleNamespace(id=actor_id),
        message=SimpleNamespace(message_id=1),
    )
    message = SimpleNamespace(
        chat=SimpleNamespace(id=cid),
        from_user=SimpleNamespace(id=actor_id),
        text="pool; proxy-main; -",
    )
    bot = FakeBot()

    xray_balancers._begin(bot, cid, call, "edit", "pool")
    xray_balancers._receive(bot, message)

    assert bot.sent == []
    assert len(bot.edits) == 2
    assert all(edit[0][2] == 1 for edit in bot.edits)
    assert "Проверьте балансировщик перед сохранением" in bot.edits[-1][0][0]

    replacement = xray_balancers._DRAFTS[cid]["replacement"]
    assert replacement["strategy"] == config["routing"]["balancers"][0]["strategy"]
    assert replacement["customExtension"] == {"enabled": True}
    assert replacement["selector"] == ["proxy-main"]
    assert "fallbackTag" not in replacement


def test_balancer_callback_tokens_expire(monkeypatch):
    from types import SimpleNamespace

    from handlers.admin import xray_balancers
    from utils.ttl_dict import TTLDict

    now = [100.0]
    monkeypatch.setattr(
        xray_balancers, "_TOKENS", TTLDict(ttl=10, clock=lambda: now[0])
    )
    monkeypatch.setattr(xray_balancers, "is_admin", lambda _cid: True)
    token = xray_balancers._token(123, "pool")
    assert xray_balancers._TOKENS[123][token] == "pool"

    now[0] = 111.0
    response = xray_balancers.show_balancer(
        SimpleNamespace(), 123, SimpleNamespace(), f"xray:balancer:view:{token}"
    )
    assert response.show_alert is True
    assert "устарел" in response.text.lower()


def test_balancer_edit_rejects_removed_tag_without_creating_draft(monkeypatch):
    from types import SimpleNamespace

    from handlers.admin import xray_balancers

    monkeypatch.setattr(xray_balancers, "is_admin", lambda _cid: True)
    monkeypatch.setattr(
        xray_balancers.config_manager, "load_xray_config",
        lambda: {"outbounds": [], "routing": {"balancers": [], "rules": []}},
    )
    xray_balancers._DRAFTS.pop(654321, None)
    call = SimpleNamespace(from_user=SimpleNamespace(id=777))
    response = xray_balancers._begin(
        SimpleNamespace(), 654321, call, "edit", "deleted-pool"
    )
    assert response.show_alert is True
    assert 654321 not in xray_balancers._DRAFTS

def test_balancer_list_renders_malformed_selector_without_crashing(monkeypatch):
    from types import SimpleNamespace

    from handlers.admin import xray_balancers

    class Bot:
        def edit_message_text(self, text, *_args, **_kwargs):
            self.text = text

    bot = Bot()
    call = SimpleNamespace(message=SimpleNamespace(message_id=1))
    monkeypatch.setattr(xray_balancers, "is_admin", lambda _cid: True)
    monkeypatch.setattr(
        xray_balancers.config_manager, "load_xray_config",
        lambda: {"routing": {"balancers": [
            {"tag": "broken-pool", "selector": "proxy-"}
        ]}},
    )

    response = xray_balancers.show_balancers(bot, 123, call)

    assert response.show_alert is False
    assert "некорректный selector" in bot.text


def test_balancer_edit_rejects_malformed_selector_before_draft(monkeypatch):
    from types import SimpleNamespace

    from handlers.admin import xray_balancers

    monkeypatch.setattr(xray_balancers, "is_admin", lambda _cid: True)
    monkeypatch.setattr(
        xray_balancers.config_manager, "load_xray_config",
        lambda: {"routing": {"balancers": [
            {"tag": "broken-pool", "selector": "proxy-"}
        ]}},
    )
    xray_balancers._DRAFTS.pop(654322, None)
    call = SimpleNamespace(from_user=SimpleNamespace(id=777))
    response = xray_balancers._begin(
        SimpleNamespace(), 654322, call, "edit", "broken-pool"
    )

    assert response.show_alert is True
    assert "selector" in response.text
    assert 654322 not in xray_balancers._DRAFTS




def test_balancer_detail_rejects_malformed_rules_without_crashing(monkeypatch):
    from types import SimpleNamespace

    from handlers.admin import xray_balancers

    monkeypatch.setattr(xray_balancers, "is_admin", lambda _cid: True)
    monkeypatch.setattr(
        xray_balancers.config_manager,
        "load_xray_config",
        lambda: {
            "routing": {
                "balancers": [{"tag": "pool", "selector": ["proxy-"]}],
                "rules": None,
            }
        },
    )
    xray_balancers._TOKENS[98765] = {"valid-token": "pool"}

    response = xray_balancers.show_balancer(
        SimpleNamespace(),
        98765,
        SimpleNamespace(),
        "xray:balancer:view:valid-token",
    )

    assert response.show_alert is True
    assert "routing.rules" in response.text


def test_balancer_delete_rejects_malformed_config_before_draft(monkeypatch):
    from types import SimpleNamespace

    from handlers.admin import xray_balancers

    cid = 98766
    monkeypatch.setattr(xray_balancers, "is_admin", lambda _cid: True)
    monkeypatch.setattr(
        xray_balancers.config_manager,
        "load_xray_config",
        lambda: {
            "routing": {
                "balancers": [{"tag": "pool"}],
                "rules": None,
            }
        },
    )
    xray_balancers._TOKENS[cid] = {"valid-token": "pool"}
    xray_balancers._DRAFTS.pop(cid, None)

    response = xray_balancers.request_delete(
        SimpleNamespace(),
        cid,
        SimpleNamespace(),
        "xray:balancer:delete:valid-token",
    )

    assert response.show_alert is True
    assert "routing.rules" in response.text
    assert cid not in xray_balancers._DRAFTS


def test_balancer_list_has_clear_selector_and_fallback_layout(monkeypatch):
    from types import SimpleNamespace

    from handlers.admin import xray_balancers

    class Bot:
        def edit_message_text(self, text, *_args, **_kwargs):
            self.text = text

    bot = Bot()
    call = SimpleNamespace(message=SimpleNamespace(message_id=1))
    monkeypatch.setattr(xray_balancers, "is_admin", lambda _cid: True)
    monkeypatch.setattr(
        xray_balancers.config_manager,
        "load_xray_config",
        lambda: {
            "routing": {
                "rules": [],
                "balancers": [
                    {
                        "tag": "eu-pool",
                        "selector": ["eu-"],
                        "fallbackTag": "direct",
                    }
                ],
            }
        },
    )

    response = xray_balancers.show_balancers(bot, 123, call)

    assert response.show_alert is False
    assert "🎯 <b>Основные подключения</b>" in bot.text
    assert "🛟 <b>Резервное подключение</b>" in bot.text
    assert "eu-main" in bot.text
    assert "eu-backup" in bot.text
    assert "1. <b>⚖️ eu-pool</b>" in bot.text
    assert "   🎯 Selector: <code>eu-</code>" in bot.text
    assert "   🛟 Fallback: <code>direct</code>" in bot.text


def test_balancer_list_uses_simple_create_button_and_plain_language(monkeypatch):
    from types import SimpleNamespace

    from handlers.admin import xray_balancers

    class Bot:
        def edit_message_text(self, text, *_args, **kwargs):
            self.text = text
            self.keyboard = kwargs["reply_markup"].keyboard

    bot = Bot()
    monkeypatch.setattr(xray_balancers, "is_admin", lambda _cid: True)
    monkeypatch.setattr(
        xray_balancers.config_manager,
        "load_xray_config",
        lambda: {
            "routing": {
                "rules": [],
                "balancers": [],
            }
        },
    )

    response = xray_balancers.show_balancers(
        bot, 123, SimpleNamespace(message=SimpleNamespace(message_id=1))
    )

    labels = [button.text for row in bot.keyboard for button in row]
    assert response.show_alert is False
    assert "Группа объединяет несколько внешних подключений." in bot.text
    assert "Укажите имя подключения (tag)." in bot.text
    assert "Указывайте имя tag подключений." in bot.text
    assert "Это техническая настройка" not in bot.text
    assert "➕ Создать" in labels
    assert "Создать балансировщик" not in labels
