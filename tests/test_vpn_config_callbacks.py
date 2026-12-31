from types import SimpleNamespace

import pytest

import handlers.admin.vpn_config as handler


def _fake_awg_creation(status, message="created", config="AWG-CONFIG", ip="10.66.66.2"):
    return SimpleNamespace(
        operation=SimpleNamespace(
            status=status,
            message=message,
            reconciliation_id="f" * 32,
        ),
        client_config=SimpleNamespace(
            content=SimpleNamespace(reveal=lambda: config)
        ),
        assigned_address=ip,
    )


def _fake_awg_provisioner(result, created=None):
    class Provisioner:
        def create_client(self, username):
            if created is not None:
                created.append(username)
            return result

    return Provisioner()


class FakeBot:
    def __init__(self):
        self.edits = []
        self.answers = []
        self.step_handler = None
        self.cleared = []

    def edit_message_text(self, *args, **kwargs):
        self.edits.append((args, kwargs))

    def answer_callback_query(self, *args, **kwargs):
        self.answers.append((args, kwargs))

    def clear_step_handler_by_chat_id(self, chat_id):
        self.cleared.append(chat_id)
        self.step_handler = None

    def register_next_step_handler_by_chat_id(self, chat_id, callback):
        self.step_handler = (chat_id, callback)

    def send_message(self, *args, **kwargs):
        if not hasattr(self, "messages"):
            self.messages = []
        self.messages.append((args, kwargs))


class FakeNavigation:
    def __init__(self):
        self.calls = []

    def go(self, cid, screen):
        self.calls.append(("go", cid, screen))

    def render(self, screen, bot, cid, message_id):
        self.calls.append(("render", screen, cid, message_id))

    def start(self, cid, screen):
        self.calls.append(("start", cid, screen))

    def replace(self, cid, screen):
        self.calls.append(("replace", cid, screen))

    def back(self, cid):
        self.calls.append(("back", cid))
        return handler.ADMIN_VPN_CONFIG


@pytest.fixture(autouse=True)
def allow_legacy_admin_actor_checks(monkeypatch):
    monkeypatch.setattr(
        handler,
        "is_admin_actor",
        lambda chat_id, user_id, bot: handler.is_admin(chat_id),
    )


@pytest.fixture(autouse=True)
def clean_state():
    for store in (
        handler._DRAFTS,
        handler._ACTIVE_USERS,
        handler._SCREEN_ERRORS,
        handler._SCREEN_MESSAGES,
        handler._RESULTS,
    ):
        store.clear()


def make_call(chat_id=501, user_id=77):
    return SimpleNamespace(
        id="callback-id",
        from_user=SimpleNamespace(id=user_id),
        message=SimpleNamespace(
            chat=SimpleNamespace(id=chat_id),
            message_id=123,
        ),
    )


def setup_admin(monkeypatch, *, exists=False, protocols=None):
    monkeypatch.setattr(handler, "is_admin", lambda _cid: True)
    monkeypatch.setattr(
        handler,
        "get_configurable_protocols",
        lambda: protocols or ["xray", "awg"],
    )
    monkeypatch.setattr(handler, "protocol_config_exists", lambda _protocol: exists)

    nav = FakeNavigation()
    monkeypatch.setattr(handler, "navigation", nav)
    return nav


def select_protocol(bot, protocol="xray"):
    handler.handle_vpn_config_callback(
        bot, 501, make_call(), f"vpn_config:protocol:{protocol}"
    )


def test_protocol_selection_creates_default_draft(monkeypatch):
    nav = setup_admin(monkeypatch)
    bot = FakeBot()

    calls = []
    monkeypatch.setattr(
        handler, "setup_xray_server", lambda **params: calls.append(params)
    )

    select_protocol(bot)

    draft = handler._DRAFTS.get(("501", "77"))
    assert draft is not None
    assert draft["protocol"] == "xray"
    assert draft["params"]["port"] == handler.XRAY_DEFAULT_PORT
    assert draft["params"]["sni"] == handler.XRAY_DEFAULT_SNI
    assert draft["params"]["dest"] == handler.XRAY_DEFAULT_DEST
    assert draft["config_exists"] is False
    assert handler._ACTIVE_USERS.get("501") == 77
    assert calls == []
    assert ("go", 501, handler.ADMIN_VPN_CONFIG_PARAMS) in nav.calls


def test_xray_selection_does_not_inherit_installer_template_port(monkeypatch):
    import json
    from pathlib import Path

    setup_admin(monkeypatch, exists=True)
    template_path = (
        Path(__file__).resolve().parents[1]
        / "deploy/botinstaller/examples/xray.config.example.json"
    )
    config = json.loads(template_path.read_text(encoding="utf-8"))
    dynamic_port = 38471

    for inbound in config["inbounds"]:
        if inbound.get("protocol") == "vless" and inbound["port"] != 443:
            inbound["port"] = dynamic_port

    monkeypatch.setattr(handler, "load_xray_config", lambda: config)

    params = handler._initial_protocol_params("xray", True)

    assert params["port"] == handler.XRAY_DEFAULT_PORT
    assert params["port"] != dynamic_port
    assert params["sni"] == handler.XRAY_DEFAULT_SNI
    assert params["dest"] == handler.XRAY_DEFAULT_DEST
    assert params["flow"] == "xtls-rprx-vision"


def test_xray_selection_loads_existing_inbound_parameters(monkeypatch):
    setup_admin(monkeypatch, exists=True)

    config = {
        "inbounds": [
            {
                "protocol": "vless",
                "port": 8443,
                "settings": {
                    "clients": [
                        {"id": "one", "email": "one", "flow": "xtls-rprx-vision"},
                        {"id": "two", "email": "two", "flow": "xtls-rprx-vision"},
                    ],
                },
                "streamSettings": {
                    "network": "tcp",
                    "security": "reality",
                    "realitySettings": {
                        "dest": "example.org:443",
                        "serverNames": ["example.org"],
                    },
                },
            }
        ],
    }
    monkeypatch.setattr(handler, "load_xray_config", lambda: config)

    params = handler._initial_protocol_params("xray", True)

    assert params == {
        "port": 8443,
        "sni": "example.org",
        "dest": "example.org:443",
        "flow": "xtls-rprx-vision",
        "inbound_port": 8443,
    }


def test_xray_selection_loads_none_flow(monkeypatch):
    setup_admin(monkeypatch, exists=True)
    config = {
        "inbounds": [
            {
                "protocol": "vless",
                "port": 443,
                "settings": {"clients": [{"id": "one", "email": "one"}]},
                "streamSettings": {
                    "network": "tcp",
                    "security": "reality",
                    "realitySettings": {
                        "dest": "example.org:443",
                        "serverNames": ["example.org"],
                    },
                },
            }
        ],
    }
    monkeypatch.setattr(handler, "load_xray_config", lambda: config)

    params = handler._initial_protocol_params("xray", True)

    assert params["flow"] == ""


def test_xray_selection_exposes_multiple_vless_inbounds(monkeypatch):
    setup_admin(monkeypatch, exists=True)
    inbound = {
        "protocol": "vless",
        "port": 443,
        "settings": {"clients": [{"id": "one", "email": "one"}]},
        "streamSettings": {
            "network": "tcp",
            "security": "reality",
            "realitySettings": {
                "dest": "example.org:443",
                "serverNames": ["example.org"],
            },
        },
    }
    monkeypatch.setattr(
        handler,
        "load_xray_config",
        lambda: {
            "inbounds": [inbound, {**inbound, "port": 2096}],
        },
    )

    params = handler._initial_protocol_params("xray", True)
    assert params["inbound_port"] is None
    assert params["available_inbound_ports"] == [443, 2096]


def test_xray_selection_rejects_mixed_client_flows(monkeypatch):
    setup_admin(monkeypatch, exists=True)
    config = {
        "inbounds": [
            {
                "protocol": "vless",
                "port": 443,
                "settings": {
                    "clients": [
                        {"id": "one", "email": "one", "flow": "xtls-rprx-vision"},
                        {"id": "two", "email": "two", "flow": ""},
                    ],
                },
                "streamSettings": {
                    "network": "tcp",
                    "security": "reality",
                    "realitySettings": {
                        "dest": "example.org:443",
                        "serverNames": ["example.org"],
                    },
                },
            }
        ],
    }
    monkeypatch.setattr(handler, "load_xray_config", lambda: config)

    with pytest.raises(ValueError, match="разные Flow"):
        handler._initial_protocol_params("xray", True)


def test_awg_selection_loads_existing_interface_parameters(monkeypatch):
    setup_admin(monkeypatch, exists=True)
    bot = FakeBot()

    monkeypatch.setattr(
        handler,
        "get_awg_interface_params",
        lambda: {
            "listenport": "49152",
            "jc": "7",
            "jmin": "25",
            "jmax": "85",
            "s1": "111",
            "s2": "222",
            "s3": "333",
            "s4": "444",
            "h1": "11",
            "h2": "22",
            "h3": "33",
            "h4": "44",
        },
    )

    select_protocol(bot, "awg")

    draft = handler._DRAFTS.get(("501", "77"))
    assert draft["config_exists"] is True
    assert draft["params"] == {
        "port": 49152,
        "jc": 7,
        "jmin": 25,
        "jmax": 85,
        "s1": 111,
        "s2": 222,
        "s3": 333,
        "s4": 444,
        "h1": 11,
        "h2": 22,
        "h3": 33,
        "h4": 44,
    }


def test_awg_selection_uses_defaults_without_existing_config(monkeypatch):
    setup_admin(monkeypatch, exists=False)
    bot = FakeBot()

    def unexpected_read():
        raise AssertionError("Конфиг не должен читаться")

    monkeypatch.setattr(handler, "get_awg_interface_params", unexpected_read)

    select_protocol(bot, "awg")

    draft = handler._DRAFTS.get(("501", "77"))
    assert draft["params"]["port"] == handler.AWG_DEFAULT_PORT
    assert draft["params"]["jc"] == handler.AWG_DEFAULT_PARAMS["jc"]


def test_existing_config_shows_reconfiguration_warning(monkeypatch):
    setup_admin(monkeypatch, exists=True)
    monkeypatch.setattr(
        handler,
        "_initial_protocol_params",
        lambda protocol, config_exists: handler.parse_custom_parameters(protocol, ""),
    )
    bot = FakeBot()

    select_protocol(bot)
    handler._render_confirm_screen(bot, 501, 123)

    assert bot.edits
    args, kwargs = bot.edits[-1]
    text = args[0] if args else kwargs["text"]
    assert "конфигурация уже существует" in text.lower()
    assert "сохранением ключей" in text.lower()


def test_review_moves_to_confirmation_without_setup(monkeypatch):
    nav = setup_admin(monkeypatch)
    bot = FakeBot()
    calls = []

    monkeypatch.setattr(
        handler, "setup_xray_server", lambda **params: calls.append(params)
    )

    select_protocol(bot)
    handler.handle_vpn_config_callback(bot, 501, make_call(), "vpn_config:review:xray")

    assert calls == []
    assert ("go", 501, handler.ADMIN_VPN_CONFIG_CONFIRM) in nav.calls
    assert any(call[0] == "render" for call in nav.calls)


def test_custom_parameters_update_draft_without_setup(monkeypatch):
    setup_admin(monkeypatch)
    bot = FakeBot()

    monkeypatch.setattr(handler, "telegram_bot", bot)
    monkeypatch.setattr(handler, "safe_delete", lambda *_args: None)

    calls = []
    monkeypatch.setattr(
        handler, "setup_xray_server", lambda **params: calls.append(params)
    )

    select_protocol(bot)
    handler._render_params_screen(bot, 501, 123)

    assert bot.step_handler == (501, handler._handle_custom_input)

    callback = bot.step_handler[1]
    message = SimpleNamespace(
        chat=SimpleNamespace(id=501),
        from_user=SimpleNamespace(id=77),
        message_id=456,
        text="port=8443\nsni=example.org",
    )
    callback(message)

    draft = handler._DRAFTS.get(("501", "77"))
    assert draft["params"]["port"] == 8443
    assert draft["params"]["sni"] == "example.org"
    assert draft["params"]["dest"] == handler.XRAY_DEFAULT_DEST
    assert calls == []
    assert bot.step_handler == (501, handler._handle_custom_input)


def test_confirm_aborts_if_config_state_changed(monkeypatch):
    nav = setup_admin(monkeypatch)
    state = {"exists": False}

    monkeypatch.setattr(
        handler,
        "protocol_config_exists",
        lambda _protocol: state["exists"],
    )

    bot = FakeBot()
    calls = []
    monkeypatch.setattr(
        handler, "setup_xray_server", lambda **params: calls.append(params)
    )

    select_protocol(bot)
    state["exists"] = True

    handler.handle_vpn_config_callback(bot, 501, make_call(), "vpn_config:confirm:xray")

    assert calls == []
    assert handler._DRAFTS.get(("501", "77")) is None
    assert any(call[0] == "start" for call in nav.calls)
    assert any(
        "состояние конфигурации изменилось" in str(args).lower()
        for args, _kwargs in bot.answers
    )


def test_xray_reconfigure_does_not_send_qr_or_link(monkeypatch):
    nav = setup_admin(monkeypatch, exists=True, protocols=["xray"])
    bot = FakeBot()
    setup_calls = []
    qr_calls = []

    config = {
        "inbounds": [
            {
                "protocol": "vless",
                "port": 8443,
                "settings": {
                    "clients": [
                        {"id": "one", "email": "one", "flow": "xtls-rprx-vision"}
                    ],
                },
                "streamSettings": {
                    "network": "tcp",
                    "security": "reality",
                    "realitySettings": {
                        "dest": "example.org:443",
                        "serverNames": ["example.org"],
                    },
                },
            }
        ],
    }
    monkeypatch.setattr(handler, "load_xray_config", lambda: config)
    monkeypatch.setattr(
        handler,
        "setup_xray_server",
        lambda **params: (
            setup_calls.append(params)
            or SimpleNamespace(created=True, message="Existing VLESS updated")
        ),
    )
    monkeypatch.setattr(
        handler,
        "send_qr_or_conf",
        lambda *args, **kwargs: qr_calls.append((args, kwargs)),
    )

    select_protocol(bot, "xray")
    handler.handle_vpn_config_callback(bot, 501, make_call(), "vpn_config:confirm:xray")

    assert len(setup_calls) == 1
    assert setup_calls[0]["port"] == 8443
    assert setup_calls[0]["inbound_port"] == 8443
    assert qr_calls == []
    assert handler._RESULTS["501"] == (
        "✅ <b>⚡ VLESS Reality</b>\n\nExisting VLESS updated"
    )
    assert ("replace", 501, handler.ADMIN_VPN_CONFIG_RESULT) in nav.calls


def test_confirm_runs_setup_with_edited_parameters(monkeypatch):
    nav = setup_admin(monkeypatch)
    bot = FakeBot()
    calls = []
    qr_calls = []

    monkeypatch.setattr(
        handler,
        "send_qr_or_conf",
        lambda *args, **kwargs: qr_calls.append((args, kwargs)),
    )
    monkeypatch.setattr(
        handler,
        "setup_xray_server",
        lambda **params: (
            calls.append(params) or SimpleNamespace(created=True, message="configured")
        ),
    )

    select_protocol(bot)
    draft = handler._DRAFTS[("501", "77")]
    draft["params"]["port"] = 8443
    draft["params"]["sni"] = "example.org"
    handler._DRAFTS[("501", "77")] = draft

    handler.handle_vpn_config_callback(bot, 501, make_call(), "vpn_config:confirm:xray")

    assert len(calls) == 1
    assert calls[0]["port"] == 8443
    assert calls[0]["sni"] == "example.org"
    assert qr_calls == [
        ((bot, 501, "xray", "vless"), {}),
        ((bot, 501, "xray", "vless"), {"config_only": True}),
    ]
    assert handler._DRAFTS.get(("501", "77")) is None
    assert ("replace", 501, handler.ADMIN_VPN_CONFIG_RESULT) in nav.calls


def test_unavailable_protocol_is_rejected(monkeypatch):
    setup_admin(monkeypatch, protocols=["awg"])
    bot = FakeBot()

    handler.handle_vpn_config_callback(
        bot, 501, make_call(), "vpn_config:protocol:xray"
    )

    assert handler._DRAFTS.get(("501", "77")) is None
    assert bot.answers
    assert bot.answers[-1][1].get("show_alert") is True


def test_non_admin_cannot_start_configuration(monkeypatch):
    monkeypatch.setattr(handler, "is_admin", lambda _cid: False)
    bot = FakeBot()

    handler.handle_vpn_config_callback(
        bot, 501, make_call(), "vpn_config:protocol:xray"
    )

    assert handler._DRAFTS.get(("501", "77")) is None
    assert bot.answers
    assert bot.answers[-1][1].get("show_alert") is True


def test_custom_input_selects_inbound_and_loads_its_own_defaults(monkeypatch):
    setup_admin(monkeypatch, exists=True)
    bot = FakeBot()
    second_inbound = {
        "protocol": "vless",
        "port": 2096,
        "settings": {"clients": [{"id": "two", "email": "bob"}]},
        "streamSettings": {
            "network": "tcp",
            "security": "reality",
            "realitySettings": {
                "dest": "second.example:8443",
                "serverNames": ["second.example"],
            },
        },
    }
    first_inbound = {
        **second_inbound,
        "port": 443,
        "streamSettings": {
            **second_inbound["streamSettings"],
            "realitySettings": {
                "dest": "first.example:443",
                "serverNames": ["first.example"],
            },
        },
    }
    config = {"inbounds": [first_inbound, second_inbound]}
    monkeypatch.setattr(handler, "load_xray_config", lambda: config)
    monkeypatch.setattr(handler, "telegram_bot", bot)
    monkeypatch.setattr(handler, "safe_delete", lambda *_args: None)

    select_protocol(bot)
    handler._render_params_screen(bot, 501, 123)
    callback = bot.step_handler[1]
    callback(
        SimpleNamespace(
            chat=SimpleNamespace(id=501),
            from_user=SimpleNamespace(id=77),
            message_id=456,
            text="inbound_port=2096",
        )
    )

    params = handler._DRAFTS[("501", "77")]["params"]
    assert params["inbound_port"] == 2096
    assert params["port"] == 2096
    assert params["sni"] == "second.example"
    assert params["dest"] == "second.example:8443"
    assert params["flow"] == ""


def test_confirm_requires_explicit_inbound_selection(monkeypatch):
    setup_admin(monkeypatch, exists=True)
    bot = FakeBot()
    inbound = {
        "protocol": "vless",
        "port": 443,
        "settings": {"clients": [{"id": "one", "email": "one"}]},
        "streamSettings": {
            "network": "tcp",
            "security": "reality",
            "realitySettings": {
                "dest": "example.org:443",
                "serverNames": ["example.org"],
            },
        },
    }
    monkeypatch.setattr(
        handler,
        "load_xray_config",
        lambda: {"inbounds": [inbound, {**inbound, "port": 2096}]},
    )
    calls = []
    monkeypatch.setattr(
        handler, "setup_xray_server", lambda **params: calls.append(params)
    )

    select_protocol(bot)
    handler.handle_vpn_config_callback(bot, 501, make_call(), "vpn_config:confirm:xray")

    assert calls == []
    assert handler._DRAFTS[("501", "77")]["params"]["inbound_port"] is None
    assert bot.answers[-1][1].get("show_alert") is True
    assert "выбери inbound" in bot.answers[-1][0][1].lower()


@pytest.mark.parametrize("created", [True, False])
def test_hysteria_confirm_sends_qr_only_on_first_setup(monkeypatch, created):
    nav = setup_admin(monkeypatch, exists=False, protocols=["hysteria"])
    bot = FakeBot()
    setup_calls = []
    qr_calls = []

    import services.hysteria.installer as installer

    monkeypatch.setattr(
        installer,
        "setup_hysteria_server",
        lambda: (
            setup_calls.append("called")
            or SimpleNamespace(
                created=created,
                message="Первый клиент создан: hysteria\n"
                "Ссылка подключения: hysteria2://example",
            )
        ),
    )
    monkeypatch.setattr(
        handler,
        "send_qr_or_conf",
        lambda *args, **kwargs: qr_calls.append((args, kwargs)),
    )

    select_protocol(bot, "hysteria")
    handled = handler.handle_vpn_config_callback(
        bot, 501, make_call(), "vpn_config:confirm:hysteria"
    )

    assert handled is True
    assert setup_calls == ["called"]
    if created:
        assert qr_calls == [((bot, 501, "hysteria", "hysteria"), {})]
    else:
        assert qr_calls == []

    result = handler._RESULTS["501"]
    assert "Ссылка подключения:" not in result
    assert "hysteria2://" not in result
    assert ("replace", 501, handler.ADMIN_VPN_CONFIG_RESULT) in nav.calls


def test_xray_confirm_sends_qr_then_link_only_on_first_setup(monkeypatch):
    nav = setup_admin(monkeypatch, exists=False, protocols=["xray"])
    bot = FakeBot()
    setup_calls = []
    qr_calls = []

    monkeypatch.setattr(
        handler,
        "setup_xray_server",
        lambda **params: (
            setup_calls.append(params)
            or SimpleNamespace(
                created=True,
                message="Xray config создан: /usr/local/etc/xray/config.json",
            )
        ),
    )
    monkeypatch.setattr(
        handler,
        "send_qr_or_conf",
        lambda *args, **kwargs: qr_calls.append((args, kwargs)),
    )

    select_protocol(bot, "xray")
    handler.handle_vpn_config_callback(bot, 501, make_call(), "vpn_config:confirm:xray")

    assert len(setup_calls) == 1
    assert qr_calls == [
        ((bot, 501, "xray", "vless"), {}),
        ((bot, 501, "xray", "vless"), {"config_only": True}),
    ]
    result = handler._RESULTS["501"]
    assert result == "✅ <b>⚡ VLESS Reality</b>\n\n"
    assert "/usr/local/etc/xray/config.json" not in result
    assert ("replace", 501, handler.ADMIN_VPN_CONFIG_RESULT) in nav.calls


def test_xray_installer_template_first_setup_uses_automatic_port_sentinel(monkeypatch):
    import json
    from pathlib import Path

    nav = setup_admin(monkeypatch, exists=True, protocols=["xray"])
    bot = FakeBot()
    setup_calls = []
    qr_calls = []

    template_path = (
        Path(__file__).resolve().parents[1]
        / "deploy/botinstaller/examples/xray.config.example.json"
    )
    template = json.loads(template_path.read_text(encoding="utf-8"))
    dynamic_port = 38471
    for inbound in template["inbounds"]:
        if inbound.get("protocol") == "vless" and inbound["port"] != 443:
            inbound["port"] = dynamic_port

    monkeypatch.setattr(handler, "load_xray_config", lambda: template)
    monkeypatch.setattr(
        handler,
        "setup_xray_server",
        lambda **params: (
            setup_calls.append(params)
            or SimpleNamespace(created=True, message="Xray config создан")
        ),
    )
    monkeypatch.setattr(
        handler,
        "send_qr_or_conf",
        lambda *args, **kwargs: qr_calls.append((args, kwargs)),
    )

    select_protocol(bot, "xray")
    handler.handle_vpn_config_callback(bot, 501, make_call(), "vpn_config:confirm:xray")

    assert len(setup_calls) == 1
    assert setup_calls[0]["port"] == handler.XRAY_DEFAULT_PORT
    assert setup_calls[0]["inbound_port"] is None
    assert qr_calls == [
        ((bot, 501, "xray", "vless"), {}),
        ((bot, 501, "xray", "vless"), {"config_only": True}),
    ]
    assert "Xray config создан" not in handler._RESULTS["501"]
    assert ("replace", 501, handler.ADMIN_VPN_CONFIG_RESULT) in nav.calls


def test_hysteria_existing_config_shows_current_status(monkeypatch):
    setup_admin(monkeypatch, exists=True, protocols=["hysteria"])
    bot = FakeBot()

    monkeypatch.setattr(
        handler,
        "_hysteria_current_summary",
        lambda: "Hysteria 2 — текущее состояние\\nUDP-порт: 53743",
    )

    select_protocol(bot, "hysteria")
    handler._render_params_screen(bot, 501, 123)

    assert bot.edits
    message = bot.edits[-1][1]["text"]
    keyboard = bot.edits[-1][1]["reply_markup"]

    assert "текущее состояние" in message
    assert "53743" in message
    assert keyboard.keyboard[0][0].text == "⚙️ Перенастроить Hysteria 2"


def test_hysteria_existing_config_review_does_not_run_setup(monkeypatch):
    nav = setup_admin(monkeypatch, exists=True, protocols=["hysteria"])
    bot = FakeBot()
    setup_calls = []

    monkeypatch.setattr(
        handler,
        "_hysteria_current_summary",
        lambda: "Hysteria 2 — текущее состояние",
    )

    import services.hysteria.installer as installer

    monkeypatch.setattr(
        installer,
        "setup_hysteria_server",
        lambda: setup_calls.append("called"),
    )

    select_protocol(bot, "hysteria")

    handled = handler.handle_vpn_config_callback(
        bot, 501, make_call(), "vpn_config:review:hysteria"
    )

    assert handled is True
    assert ("go", 501, handler.ADMIN_VPN_CONFIG_CONFIRM) in nav.calls
    assert any(call[0] == "render" for call in nav.calls)
    assert setup_calls == []

    handler._render_confirm_screen(bot, 501, 123)
    message = bot.edits[-1][1]["text"]

    assert "текущее состояние" in message
    assert "конфигурация уже существует" in message.lower()
    assert "сохранением ключей" in message.lower()
    assert setup_calls == []


# First AWG client creation after the initial server setup.
def _prepare_awg_first_setup(
    monkeypatch, tmp_path, *, registry=None, peers=None, private_key="", symlink=False
):
    config_path = tmp_path / "awg0.conf"
    if private_key:
        config_path.write_text(
            "[Interface]\nPrivateKey = placeholder\n", encoding="utf-8"
        )
    monkeypatch.setattr(handler, "AWG_CONF", config_path)
    monkeypatch.setattr(handler, "load_awg_registry", lambda: registry or {})
    monkeypatch.setattr(handler, "get_awg_peers", lambda: peers or [])
    monkeypatch.setattr(
        handler, "load_awg_config", lambda: "[Interface]\nPrivateKey = placeholder\n"
    )
    monkeypatch.setattr(
        handler, "parse_awg_interface", lambda _content: {"privatekey": private_key}
    )
    return config_path


def _confirm_awg(bot):
    return handler.handle_vpn_config_callback(
        bot, 501, make_call(), "vpn_config:confirm:awg"
    )


def test_awg_first_setup_creates_and_sends_first_client(monkeypatch, tmp_path):
    setup_admin(monkeypatch, exists=False, protocols=["awg"])
    bot = FakeBot()
    _prepare_awg_first_setup(monkeypatch, tmp_path)
    monkeypatch.setattr(
        handler,
        "setup_awg_server",
        lambda **_params: SimpleNamespace(created=True, message="AWG configured"),
    )
    created = []
    sent = []
    from services.vpn_contracts import VpnOperationStatus

    monkeypatch.setattr(
        handler,
        "get_vpn_client_provision_service",
        lambda _protocol: _fake_awg_provisioner(
            _fake_awg_creation(VpnOperationStatus.SUCCEEDED),
            created,
        ),
    )
    monkeypatch.setattr(
        handler, "send_qr_or_conf", lambda *args, **kwargs: sent.append((args, kwargs))
    )

    select_protocol(bot, "awg")
    assert _confirm_awg(bot) is True

    assert created == ["AWG"]
    assert sent == [((bot, 501, "AWG", "awg"), {"config_snapshot": "AWG-CONFIG", "assigned_address": "10.66.66.2"})]


def test_awg_placeholder_with_existing_peer_does_not_create_client(
    monkeypatch, tmp_path
):
    setup_admin(monkeypatch, exists=True, protocols=["awg"])
    bot = FakeBot()
    _prepare_awg_first_setup(
        monkeypatch,
        tmp_path,
        peers=[SimpleNamespace(name="Existing")],
        private_key="REPLACE_WITH_AWG_SERVER_PRIVATE_KEY",
    )
    monkeypatch.setattr(
        handler,
        "setup_awg_server",
        lambda **_params: SimpleNamespace(created=True, message="AWG repaired"),
    )
    create = []
    monkeypatch.setattr(handler, "send_qr_or_conf", lambda *_args, **_kwargs: None)

    select_protocol(bot, "awg")
    _confirm_awg(bot)

    assert create == []


def test_awg_nonempty_registry_does_not_create_duplicate_client(monkeypatch, tmp_path):
    setup_admin(monkeypatch, exists=False, protocols=["awg"])
    bot = FakeBot()
    _prepare_awg_first_setup(monkeypatch, tmp_path, registry={"Existing": {}})
    monkeypatch.setattr(
        handler,
        "setup_awg_server",
        lambda **_params: SimpleNamespace(created=True, message="AWG configured"),
    )
    create = []
    monkeypatch.setattr(handler, "send_qr_or_conf", lambda *_args, **_kwargs: None)

    select_protocol(bot, "awg")
    _confirm_awg(bot)

    assert create == []


def test_awg_first_client_failure_shows_manual_instruction(monkeypatch, tmp_path):
    setup_admin(monkeypatch, exists=False, protocols=["awg"])
    bot = FakeBot()
    _prepare_awg_first_setup(monkeypatch, tmp_path)
    monkeypatch.setattr(
        handler,
        "setup_awg_server",
        lambda **_params: SimpleNamespace(created=True, message="AWG configured"),
    )
    from services.vpn_contracts import VpnOperationStatus

    monkeypatch.setattr(
        handler,
        "get_vpn_client_provision_service",
        lambda _protocol: _fake_awg_provisioner(
            _fake_awg_creation(VpnOperationStatus.FAILED, "cannot allocate IP")
        ),
    )

    select_protocol(bot, "awg")
    _confirm_awg(bot)

    assert bot.messages
    assert "создайте первого клиента вручную" in bot.messages[-1][0][1].lower()
    assert "cannot allocate IP" in bot.messages[-1][0][1]


def test_awg_qr_send_failure_warns_that_client_exists(monkeypatch, tmp_path):
    setup_admin(monkeypatch, exists=False, protocols=["awg"])
    bot = FakeBot()
    _prepare_awg_first_setup(monkeypatch, tmp_path)
    monkeypatch.setattr(
        handler,
        "setup_awg_server",
        lambda **_params: SimpleNamespace(created=True, message="AWG configured"),
    )
    from services.vpn_contracts import VpnOperationStatus

    monkeypatch.setattr(
        handler,
        "get_vpn_client_provision_service",
        lambda _protocol: _fake_awg_provisioner(
            _fake_awg_creation(VpnOperationStatus.SUCCEEDED)
        ),
    )
    monkeypatch.setattr(
        handler,
        "send_qr_or_conf",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            RuntimeError("telegram send failed")
        ),
    )

    select_protocol(bot, "awg")
    _confirm_awg(bot)

    assert bot.messages
    assert "клиент awg создан" in bot.messages[-1][0][1].lower()
    assert "telegram send failed" in bot.messages[-1][0][1]


def test_awg_existing_real_config_does_not_create_first_client(monkeypatch, tmp_path):
    setup_admin(monkeypatch, exists=True, protocols=["awg"])
    bot = FakeBot()
    _prepare_awg_first_setup(
        monkeypatch, tmp_path, private_key="REAL_SERVER_PRIVATE_KEY"
    )
    monkeypatch.setattr(
        handler,
        "setup_awg_server",
        lambda **_params: SimpleNamespace(created=False, message="AWG updated"),
    )
    create = []
    monkeypatch.setattr(
        handler, "awg_add_user", lambda name: create.append(name) or (True, "ip")
    )
    monkeypatch.setattr(handler, "send_qr_or_conf", lambda *_args, **_kwargs: None)

    select_protocol(bot, "awg")
    _confirm_awg(bot)

    assert create == []


def test_naiveproxy_first_setup_sends_qr_and_link_once(monkeypatch):
    nav = setup_admin(monkeypatch, exists=False, protocols=["naiveproxy"])
    bot = FakeBot()
    setup_calls = []
    delivery_calls = []

    import services.naiveproxy.installer as installer

    monkeypatch.setattr(
        installer,
        "setup_naiveproxy_server",
        lambda: (
            setup_calls.append("called")
            or SimpleNamespace(
                created=True,
                username="naiveproxy",
                password="test-password",
                message="NaiveProxy configured",
            )
        ),
    )
    monkeypatch.setattr(
        handler,
        "send_qr_or_conf",
        lambda *args, **kwargs: delivery_calls.append((args, kwargs)),
    )

    select_protocol(bot, "naiveproxy")
    handled = handler.handle_vpn_config_callback(
        bot, 501, make_call(), "vpn_config:confirm:naiveproxy"
    )

    assert handled is True
    assert setup_calls == ["called"]
    assert delivery_calls == [((bot, 501, "naiveproxy", "naiveproxy"), {})]
    assert ("replace", 501, handler.ADMIN_VPN_CONFIG_RESULT) in nav.calls

@pytest.mark.parametrize(
    ("protocol", "expected"),
    [
        ("xray", "⚡ VLESS Reality"),
        ("awg", "🛡️ AmneziaWG"),
        ("hysteria", "🌊 Hysteria 2"),
        ("naiveproxy", "🕶️ NaiveProxy"),
    ],
)
def test_protocol_name_uses_canonical_icon(protocol, expected):
    assert handler._protocol_name(protocol) == expected



def test_review_requires_explicit_inbound_selection_when_multiple_exist(monkeypatch):
    nav = setup_admin(monkeypatch, exists=True)
    bot = FakeBot()
    handler._DRAFTS[("501", "77")] = {
        "protocol": "xray",
        "config_exists": True,
        "params": {
            "port": 2097,
            "sni": "speed.cloudflare.com",
            "dest": "speed.cloudflare.com:443",
            "flow": "xtls-rprx-vision",
            "inbound_port": None,
            "available_inbound_ports": [2097, 55327],
        },
    }

    handler.handle_vpn_config_callback(
        bot, 501, make_call(), "vpn_config:review:xray"
    )

    assert bot.answers[-1][1]["show_alert"] is True
    assert "выбери существующий inbound" in bot.answers[-1][0][1].lower()
    assert not any(call[0] == "go" for call in nav.calls)


def test_review_allows_navigation_after_inbound_is_selected(monkeypatch):
    nav = setup_admin(monkeypatch, exists=True)
    bot = FakeBot()
    handler._DRAFTS[("501", "77")] = {
        "protocol": "xray",
        "config_exists": True,
        "params": {
            "port": 2097,
            "sni": "speed.cloudflare.com",
            "dest": "speed.cloudflare.com:443",
            "flow": "xtls-rprx-vision",
            "inbound_port": 55327,
            "available_inbound_ports": [2097, 55327],
        },
    }

    handler.handle_vpn_config_callback(
        bot, 501, make_call(), "vpn_config:review:xray"
    )

    assert ("go", 501, handler.ADMIN_VPN_CONFIG_CONFIRM) in nav.calls



def test_naiveproxy_reconfiguration_loads_and_displays_existing_port(monkeypatch):
    setup_admin(monkeypatch, exists=True)
    monkeypatch.setattr(
        "services.naiveproxy.config_manager.load_naive_config",
        lambda: {"port": 28443, "users": {"alice": "secret"}},
    )

    params = handler._initial_protocol_params("naiveproxy", True)

    assert params == {"port": 28443}
    parameter_text = handler._parameter_text("naiveproxy", params)
    summary = handler._format_summary("naiveproxy", params)

    assert "TCP-порт=28443 (сохраняется при перенастройке)" in parameter_text
    assert "текущий TCP-порт сохраняется" in parameter_text
    assert "TCP-порт: <code>28443 (сохраняется при перенастройке)</code>" in summary
