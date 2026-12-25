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

        def send_message(self, *args, **kwargs):
            self.sent.append((args, kwargs))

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

    replacement = xray_balancers._DRAFTS[cid]["replacement"]
    assert replacement["strategy"] == config["routing"]["balancers"][0]["strategy"]
    assert replacement["customExtension"] == {"enabled": True}
    assert replacement["selector"] == ["proxy-main"]
    assert "fallbackTag" not in replacement
