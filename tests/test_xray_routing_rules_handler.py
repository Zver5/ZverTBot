import pytest

from handlers.admin import xray_routing_rules as handler
from utils.ttl_dict import TTLDict


@pytest.fixture(autouse=True)
def allow_legacy_admin_actor_checks(monkeypatch):
    monkeypatch.setattr(
        handler,
        "is_admin_actor",
        lambda chat_id, user_id, bot: handler.is_admin(chat_id),
    )


def test_rule_tokens_expire_and_are_scoped_per_chat(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(handler, "_TOKENS", TTLDict(ttl=900, clock=lambda: now[0]))

    token = handler._token(100, "rule-one")

    assert handler._TOKENS[100][token] == "rule-one"
    assert handler._TOKENS.get(200) is None

    now[0] = 901.0
    assert handler._TOKENS.get(100) is None


def test_rule_tokens_retry_on_collision(monkeypatch):
    values = iter(["same-token", "same-token", "next-token"])
    monkeypatch.setattr(handler, "_TOKENS", TTLDict(ttl=900))
    monkeypatch.setattr(handler.secrets, "token_hex", lambda _size: next(values))

    first = handler._token(100, "rule-one")
    second = handler._token(100, "rule-two")

    assert first == "same-token"
    assert second == "next-token"
    assert handler._TOKENS[100] == {
        "same-token": "rule-one",
        "next-token": "rule-two",
    }


def test_rule_json_parser_rejects_duplicate_keys_and_nonstandard_constants():
    import pytest

    with pytest.raises(ValueError, match="Повторяющийся ключ"):
        handler._parse_rule_json(
            '{"type":"field","type":"field","outboundTag":"direct"}'
        )

    with pytest.raises(ValueError, match="Недопустимая JSON-константа"):
        handler._parse_rule_json('{"type":"field","outboundTag":NaN}')


def test_rule_json_parser_accepts_regular_rule():
    assert handler._parse_rule_json(
        '{"type":"field","outboundTag":"direct"}'
    ) == {"type": "field", "outboundTag": "direct"}



def test_routing_rules_list_rejects_malformed_config(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(handler, "is_admin", lambda _cid: True)
    monkeypatch.setattr(handler, "is_admin_actor", lambda *args: True)
    monkeypatch.setattr(
        handler.config_manager, "load_xray_config",
        lambda: {"routing": None},
    )

    response = handler.show_routing_rules(
        SimpleNamespace(), 100, SimpleNamespace()
    )

    assert response.show_alert is True
    assert "routing" in response.text.lower()


def test_routing_rule_delete_rejects_malformed_config_before_draft(monkeypatch):
    from types import SimpleNamespace

    cid = 456789
    monkeypatch.setattr(handler, "is_admin", lambda _cid: True)
    monkeypatch.setattr(
        handler, "_owned_entry",
        lambda *_args: {"id": "rule-id", "owner": "telegram-admin:7"},
    )
    monkeypatch.setattr(
        handler.config_manager, "load_xray_config",
        lambda: {"routing": {"rules": None}},
    )
    handler._DRAFTS.pop(cid, None)
    call = SimpleNamespace(from_user=SimpleNamespace(id=7))

    response = handler.request_delete_rule(
        SimpleNamespace(), cid, call, "xray:routing:rule:delete:token"
    )

    assert response.show_alert is True
    assert "routing.rules" in response.text
    assert cid not in handler._DRAFTS


def test_routing_rule_move_rejects_out_of_range_and_malformed_config(monkeypatch):
    from types import SimpleNamespace

    cid = 456790
    monkeypatch.setattr(handler, "is_admin", lambda _cid: True)
    monkeypatch.setattr(
        handler, "_owned_entry",
        lambda *_args: {"id": "rule-id", "owner": "telegram-admin:7"},
    )
    monkeypatch.setattr(
        handler.config_manager, "load_xray_config",
        lambda: {"routing": {"rules": None}},
    )
    handler._DRAFTS.pop(cid, None)
    call = SimpleNamespace(from_user=SimpleNamespace(id=7))

    response = handler.request_move_rule(
        SimpleNamespace(), cid, call, "xray:routing:rule:move:token:0"
    )

    assert response.show_alert is True
    assert "routing.rules" in response.text
    assert cid not in handler._DRAFTS


def test_owned_entry_fails_closed_when_registry_is_unreadable(monkeypatch):
    monkeypatch.setattr(
        handler, "load_rule_registry",
        lambda: (_ for _ in ()).throw(ValueError("corrupted registry")),
    )
    handler._TOKENS[765432] = {"valid-token": "rule-id"}

    assert handler._owned_entry(765432, "valid-token", 7) is None


def test_rule_edit_reports_unreadable_registry_without_leaving_draft(monkeypatch):
    from types import SimpleNamespace

    cid = 765433
    monkeypatch.setattr(handler, "is_admin", lambda _cid: True)
    monkeypatch.setattr(
        handler.config_manager, "load_xray_config",
        lambda: {"routing": {"rules": []}},
    )
    monkeypatch.setattr(
        handler, "load_rule_registry",
        lambda: (_ for _ in ()).throw(ValueError("corrupted registry")),
    )
    handler._DRAFTS.pop(cid, None)
    call = SimpleNamespace(
        from_user=SimpleNamespace(id=7),
        message=SimpleNamespace(message_id=1),
    )

    response = handler._start_input(
        SimpleNamespace(), cid, call, "edit", "rule-id"
    )

    assert response.show_alert is True
    assert "реестр" in response.text.lower()
    assert cid not in handler._DRAFTS


def test_rule_description_explains_conditions_and_destination():
    config = {
        "inbounds": [
            {"tag": "vless-in", "protocol": "vless", "port": 443}
        ],
        "outbounds": [
            {"tag": "direct", "protocol": "freedom"},
            {"tag": "block", "protocol": "blackhole"},
        ],
    }
    rule = {
        "type": "field",
        "inboundTag": ["vless-in"],
        "domain": ["geosite:category-ads-all"],
        "outboundTag": "block",
    }

    description = handler._describe_rule(0, rule, config)

    assert "VLESS :443" in description
    assert "geosite:category-ads-all" in description
    assert "BLOCK" in description


def test_rule_description_uses_cascade_name(monkeypatch):
    monkeypatch.setattr(
        handler, "load_cascade_registry",
        lambda: {
            "chains": {
                "chain123": {
                    "name": "Legacy route",
                    "node_ids": ["entry", "exit"],
                }
            },
            "nodes": {
                "entry": {"name": "F3DE", "location": "DE"},
                "exit": {"name": "TR", "location": "TR"},
            },
        },
    )
    description = handler._describe_rule(
        0,
        {"type": "field", "outboundTag": "zvertbot-cascade-chain123"},
        {"inbounds": [], "outbounds": []},
    )

    assert "🔀 🇩🇪 F3DE → 🇹🇷 TR" in description


def test_rule_list_uses_short_human_readable_descriptions(monkeypatch):
    from types import SimpleNamespace

    class FakeBot:
        def __init__(self):
            self.edits = []

        def edit_message_text(self, *args, **kwargs):
            self.edits.append((args, kwargs))

    config = {
        "inbounds": [
            {"tag": "api", "protocol": "dokodemo-door", "port": 10085},
            {"tag": "vless-in", "protocol": "vless", "port": 2097},
        ],
        "outbounds": [
            {"tag": "api", "protocol": "freedom"},
            {"tag": "block", "protocol": "blackhole"},
            {"tag": "direct", "protocol": "freedom"},
        ],
        "routing": {
            "rules": [
                {"type": "field", "inboundTag": ["api"], "outboundTag": "api"},
                {
                    "type": "field",
                    "domain": ["geosite:category-ads-all"],
                    "outboundTag": "block",
                },
                {
                    "type": "field",
                    "protocol": ["bittorrent"],
                    "outboundTag": "block",
                },
                {
                    "type": "field",
                    "ip": ["geoip:ru"],
                    "outboundTag": "direct",
                },
                {
                    "type": "field",
                    "inboundTag": ["vless-in"],
                    "outboundTag": "direct",
                },
            ]
        },
    }
    monkeypatch.setattr(handler, "is_admin", lambda _cid: True)
    monkeypatch.setattr(handler.config_manager, "load_xray_config", lambda: config)
    monkeypatch.setattr(
        handler,
        "is_api_route",
        lambda rule: rule.get("outboundTag") == "api",
    )
    monkeypatch.setattr(
        handler,
        "reconcile_rule_registry",
        lambda _rules: {"matched": [], "ambiguous": [], "missing": []},
    )
    bot = FakeBot()
    call = SimpleNamespace(
        message=SimpleNamespace(message_id=42),
        from_user=SimpleNamespace(id=7),
    )

    handler.show_routing_rules(bot, 100, call)

    rendered = bot.edits[-1][0][0]
    keyboard = bot.edits[-1][1]["reply_markup"].keyboard
    assert [len(row) for row in keyboard] == [2]
    assert keyboard[-1][0].text == "➕ Создать правило"
    assert keyboard[-1][1].text == "⬅️ Назад"
    assert keyboard[-1][1].callback_data == "xray:resources"
    assert "📋 <b>Правила трафика</b>" in rendered
    assert "🔒 #1 · Служебный API" in rendered
    assert "🔐 #2 · домены: geosite:category-ads-all → BLOCK" in rendered
    assert "🔐 #3 · протоколы: bittorrent → BLOCK" in rendered
    assert "🔐 #4 · IP-адреса: geoip:ru → DIRECT" in rendered
    assert "🔐 #5 · вход: VLESS :2097 → DIRECT" in rendered
    assert "global_policy" not in rendered
    assert "владелец:" not in rendered
    assert "только просмотр" not in rendered



def test_rule_wizard_builds_preview_from_guided_answers(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(handler, "is_admin", lambda _cid: True)
    monkeypatch.setattr(handler, "_DRAFTS", TTLDict(ttl=900))
    config = {
        "inbounds": [{"tag": "vless-in", "protocol": "vless", "port": 443}],
        "outbounds": [
            {"tag": "direct", "protocol": "freedom"},
            {"tag": "block", "protocol": "blackhole"},
        ],
        "routing": {"rules": [], "balancers": []},
    }
    monkeypatch.setattr(handler.config_manager, "load_xray_config", lambda: config)

    class FakeBot:
        def __init__(self):
            self.sent = []
            self.next_steps = []

        def send_message(self, *args, **kwargs):
            self.sent.append((args, kwargs))

        def register_next_step_handler_by_chat_id(self, cid, callback):
            self.next_steps.append((cid, callback))

    bot = FakeBot()
    call = SimpleNamespace(from_user=SimpleNamespace(id=7))
    response = handler.start_add_rule(bot, 100, call, handler.ADD)

    assert response.show_alert is False
    assert "Мастер правила трафика" in bot.sent[-1][0][1]
    assert "domain" not in bot.sent[-1][0][1]

    def answer(value):
        message = SimpleNamespace(
            chat=SimpleNamespace(id=100),
            from_user=SimpleNamespace(id=7),
            text=value,
        )
        handler._receive_rule_wizard(bot, message)

    answer("1")
    answer("domain")
    answer("example.com, geosite:category-ads-all")
    answer("готово")

    draft = handler._DRAFTS[100]
    assert draft["wizard_state"] == "preview"
    assert draft["replacement"] == {
        "type": "field",
        "outboundTag": "direct",
        "domain": ["example.com", "geosite:category-ads-all"],
    }
    assert "Проверьте правило" in bot.sent[-1][0][1]
    assert "<pre>" in bot.sent[-1][0][1]


def test_rule_wizard_rejects_unknown_destination_number(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(handler, "is_admin", lambda _cid: True)
    monkeypatch.setattr(handler, "_DRAFTS", TTLDict(ttl=900))
    handler._DRAFTS[100] = {
        "owner_id": 7,
        "operation": "add",
        "wizard_state": "target",
        "wizard_targets": [("outboundTag", "direct", "Выход · direct")],
    }

    class FakeBot:
        def __init__(self):
            self.sent = []
        def send_message(self, *args, **kwargs):
            self.sent.append((args, kwargs))
        def register_next_step_handler_by_chat_id(self, *_args):
            pass

    bot = FakeBot()
    message = SimpleNamespace(
        chat=SimpleNamespace(id=100),
        from_user=SimpleNamespace(id=7),
        text="9",
    )

    handler._receive_rule_wizard(bot, message)

    assert "Такого номера нет" in bot.sent[-1][0][1]
    assert handler._DRAFTS[100]["wizard_state"] == "target"


def test_rule_wizard_uses_xray_scalar_format_for_port_and_network(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(handler, "is_admin", lambda _cid: True)
    monkeypatch.setattr(handler, "_DRAFTS", TTLDict(ttl=900))

    class FakeBot:
        def send_message(self, *args, **kwargs):
            pass

        def register_next_step_handler_by_chat_id(self, *_args):
            pass

    bot = FakeBot()
    for key, answer, expected in (
        ("port", "80, 443", "80,443"),
        ("sourcePort", "1000-2000", "1000-2000"),
        ("network", "tcp,udp", "tcp,udp"),
    ):
        handler._DRAFTS[100] = {
            "owner_id": 7,
            "operation": "add",
            "wizard_state": "value",
            "wizard_condition": key,
            "wizard_rule": {"type": "field", "outboundTag": "direct"},
        }
        message = SimpleNamespace(
            chat=SimpleNamespace(id=100),
            from_user=SimpleNamespace(id=7),
            text=answer,
        )
        handler._receive_rule_wizard(bot, message)
        assert handler._DRAFTS[100]["wizard_rule"][key] == expected
        assert isinstance(handler._DRAFTS[100]["wizard_rule"][key], str)
