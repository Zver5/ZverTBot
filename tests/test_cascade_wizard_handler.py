from unittest.mock import Mock

import handlers.admin.cascade_wizard as wizard


def test_start_wizard_explains_flow_and_lists_entry_nodes(monkeypatch):
    monkeypatch.setattr(wizard, "is_admin", lambda cid: True)
    monkeypatch.setattr(wizard, "telegram_bot", Mock())
    monkeypatch.setattr(
        wizard,
        "load_registry",
        lambda: {
            "nodes": {
                "entry-1": {"id": "entry-1", "name": "Germany", "roles": ["entry"]},
                "exit-1": {"id": "exit-1", "name": "Finland", "roles": ["exit"]},
            },
            "chains": {},
        },
    )
    bot = Mock()
    call = Mock()
    call.message.message_id = 123

    wizard.start_cascade_wizard(bot, 456, call, "cascade:wizard:start")

    text = bot.edit_message_text.call_args.args[0]
    keyboard = bot.edit_message_text.call_args.kwargs["reply_markup"]
    buttons = [button for row in keyboard.keyboard for button in row]
    assert "Шаг 1 из 5" in text
    assert any(
        button.callback_data == "cascade:wizard:entry:entry-1" for button in buttons
    )
    assert any(button.callback_data == "cascade:wizard:cancel" for button in buttons)


def test_wizard_entry_offers_existing_exit_and_add_new(monkeypatch):
    monkeypatch.setattr(wizard, "is_admin", lambda cid: True)
    monkeypatch.setattr(wizard, "telegram_bot", Mock())
    monkeypatch.setattr(
        wizard,
        "load_registry",
        lambda: {
            "nodes": {
                "entry-1": {"id": "entry-1", "name": "Germany", "roles": ["entry"]},
                "exit-1": {"id": "exit-1", "name": "Finland", "roles": ["exit"]},
            },
            "chains": {},
        },
    )
    bot = Mock()
    call = Mock()
    call.message.message_id = 124

    wizard.handle_wizard_entry(bot, 457, call, "cascade:wizard:entry:entry-1")

    buttons = [
        button
        for row in bot.edit_message_text.call_args.kwargs["reply_markup"].keyboard
        for button in row
    ]
    assert any(
        button.callback_data == "cascade:wizard:exit:exit-1" for button in buttons
    )
    assert any(button.callback_data == "cascade:wizard:add_exit" for button in buttons)
    assert wizard.CASCADE_WIZARD_DRAFTS[457]["entry_node"]["name"] == "Germany"
    wizard.CASCADE_WIZARD_DRAFTS.clear()


def test_specific_client_selection_toggles_and_previews(monkeypatch):
    monkeypatch.setattr(wizard, "is_admin", lambda cid: True)
    bot = Mock()
    monkeypatch.setattr(wizard, "telegram_bot", bot)
    wizard.CASCADE_WIZARD_DRAFTS[458] = {
        "entry_node": {"name": "Germany"},
        "exit_node": {"name": "Finland", "host": "exit.example.net"},
        "chain_id": "a" * 32,
        "clients": [{"name": "alice"}, {"name": "bob"}],
        "selected_clients": set(),
        "client_tokens": {},
    }
    call = Mock()
    call.message.message_id = 125

    wizard._show_client_choice(458, call, specific=True)
    bot.edit_message_text.assert_called_once()
    token = next(
        key
        for key, value in wizard.CASCADE_WIZARD_DRAFTS[458]["client_tokens"].items()
        if value == "alice"
    )
    wizard.handle_wizard_toggle_client(bot, 458, call, f"cascade:wizard:client:{token}")
    assert wizard.CASCADE_WIZARD_DRAFTS[458]["selected_clients"] == {"alice"}
    wizard.CASCADE_WIZARD_DRAFTS.clear()
    bot.reset_mock()


def test_new_wizard_callbacks_are_registered():
    from core.callback_router import resolve

    callbacks = [
        "cascade:wizard:start",
        "cascade:wizard:entry:entry-1",
        "cascade:wizard:exit:exit-1",
        "cascade:wizard:add_exit",
        "cascade:wizard:client:0123456789ab",
        "cascade:wizard:clients:all",
        "cascade:wizard:clients:specific",
        "cascade:wizard:clients:done",
        "cascade:wizard:confirm",
        "cascade:wizard:cancel",
        "cascade:status",
        "cascade:advanced",
    ]
    assert all(resolve(callback) is not None for callback in callbacks)


def test_validated_vless_link_creates_chain_and_moves_to_client_selection(monkeypatch):
    from core.state import INPUT_REQUEST_MSGS

    bot = Mock()
    monkeypatch.setattr(wizard, "telegram_bot", bot)
    monkeypatch.setattr(wizard, "is_admin", lambda cid: True)
    monkeypatch.setattr(wizard, "safe_delete", lambda *args: None)
    monkeypatch.setattr(
        wizard,
        "parse_vless_reality_link",
        lambda link: {
            "address": "exit.example.net",
            "port": 443,
            "uuid": "33333333-3333-4333-8333-333333333333",
            "flow": "xtls-rprx-vision",
            "server_name": "www.example.net",
            "public_key": "public-key",
            "short_id": "abcd1234",
        },
    )
    monkeypatch.setattr(
        wizard,
        "check_cascade_connection",
        lambda connection, chain_id: {
            "success": True,
            "message": "HTTPS-трафик проверен",
        },
    )
    monkeypatch.setattr(
        wizard.config_manager,
        "load_xray_config",
        lambda: {"inbounds": [], "outbounds": []},
    )
    monkeypatch.setattr(
        wizard, "discover_cascade_clients", lambda config: [{"name": "alice"}]
    )
    saved = {"nodes": [], "chains": [], "credentials": [], "checks": []}
    monkeypatch.setattr(wizard, "save_node", lambda node: saved["nodes"].append(node))
    monkeypatch.setattr(
        wizard, "save_chain", lambda chain: saved["chains"].append(chain)
    )
    monkeypatch.setattr(
        wizard,
        "save_cascade_credentials",
        lambda chain_id, connection: saved["credentials"].append(chain_id),
    )
    monkeypatch.setattr(
        wizard,
        "save_connection_check",
        lambda chain_id, result: saved["checks"].append(chain_id),
    )

    cid = 459
    wizard.CASCADE_WIZARD_DRAFTS[cid] = {
        "entry_node": {"id": "entry-1", "name": "Germany"},
        "exit_node": {"id": "exit-1", "name": "Finland", "host": "exit.example.net"},
        "new_exit": None,
    }
    INPUT_REQUEST_MSGS[cid] = 777
    message = Mock()
    message.chat.id = cid
    message.message_id = 778
    message.text = "vless://example"

    wizard.process_wizard_vless_link(message)

    draft = wizard.CASCADE_WIZARD_DRAFTS[cid]
    assert draft["chain_id"] == saved["chains"][0]["id"]
    assert draft["clients"] == [{"name": "alice"}]
    assert saved["chains"][0]["node_ids"] == ["entry-1", "exit-1"]
    assert saved["credentials"] == [draft["chain_id"]]
    assert saved["checks"] == [draft["chain_id"]]
    assert bot.edit_message_text.call_args.args[0].startswith("👥 <b>Шаг 4 из 5")
    wizard.CASCADE_WIZARD_DRAFTS.clear()
    INPUT_REQUEST_MSGS.pop(cid, None)
