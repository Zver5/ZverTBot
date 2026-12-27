from types import SimpleNamespace

from handlers.admin import xray_routing as handler


def test_global_policy_buttons_are_short_and_stacked_above_back(monkeypatch):
    monkeypatch.setattr(handler, "is_admin", lambda _cid: True)
    state = {
        "ads_block": True,
        "bittorrent_block": True,
        "private_ip_block": False,
        "ru_ip_direct": True,
        "ru_domain_direct": True,
    }
    monkeypatch.setattr(
        handler,
        "load_routing_policy",
        lambda: {"desired": dict(state), "applied": dict(state)},
    )

    class FakeBot:
        def edit_message_text(self, *args, **kwargs):
            self.text = args[0]
            self.keyboard = kwargs["reply_markup"].keyboard

    bot = FakeBot()
    call = SimpleNamespace(message=SimpleNamespace(message_id=42))

    handler.show_routing_policy(bot, 100, call, "xray:routing")

    labels = [button.text for row in bot.keyboard for button in row]
    assert labels == [
        "Выкл: Реклама",
        "Выкл: BitTorrent",
        "Вкл: Частные IP",
        "Выкл: Российские IP",
        "Выкл: Российские домены",
        "⬅️ Назад",
    ]
    assert [len(row) for row in bot.keyboard] == [1, 1, 1, 1, 1, 1]
    assert bot.keyboard[-1][0].callback_data == "xray:resources"
    assert not any(
        "→" in label or "BLOCK" in label or "DIRECT" in label for label in labels
    )


def test_global_policy_apply_and_back_use_separate_rows(monkeypatch):
    monkeypatch.setattr(handler, "is_admin", lambda _cid: True)
    desired = {
        "ads_block": True,
        "bittorrent_block": True,
        "private_ip_block": False,
        "ru_ip_direct": True,
        "ru_domain_direct": True,
    }
    applied = dict(desired)
    applied["ads_block"] = False
    monkeypatch.setattr(
        handler,
        "load_routing_policy",
        lambda: {"desired": dict(desired), "applied": dict(applied)},
    )

    class FakeBot:
        def edit_message_text(self, *args, **kwargs):
            self.keyboard = kwargs["reply_markup"].keyboard

    bot = FakeBot()
    call = SimpleNamespace(message=SimpleNamespace(message_id=43))

    handler.show_routing_policy(bot, 100, call, "xray:routing")

    assert [len(row) for row in bot.keyboard] == [1, 1, 1, 1, 1, 1, 1]
    assert bot.keyboard[-2][0].text == "💾 Применить изменения и перезапустить Xray"
    assert bot.keyboard[-1][0].text == "⬅️ Назад"
    assert bot.keyboard[-1][0].callback_data == "xray:resources"
