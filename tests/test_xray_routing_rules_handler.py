from handlers.admin import xray_routing_rules as handler
from utils.ttl_dict import TTLDict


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
        handler._parse_rule_json('{"type":"field","type":"field","outboundTag":"direct"}')

    with pytest.raises(ValueError, match="Недопустимая JSON-константа"):
        handler._parse_rule_json('{"type":"field","outboundTag":NaN}')


def test_rule_json_parser_accepts_regular_rule():
    assert handler._parse_rule_json(
        '{"type":"field","outboundTag":"direct"}'
    ) == {"type": "field", "outboundTag": "direct"}
