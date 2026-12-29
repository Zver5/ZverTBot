from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import handlers.admin.cascade_wizard as wizard
from utils.ttl_dict import TTLDict


@pytest.fixture(autouse=True)
def allow_legacy_admin_actor_checks(monkeypatch, request):
    if (
        request.node.name
        == "test_group_chat_members_without_admin_role_cannot_start_wizard"
    ):
        return
    monkeypatch.setattr(
        wizard,
        "is_admin_actor",
        lambda chat_id, user_id, bot: wizard.is_admin(chat_id),
    )


@pytest.fixture(autouse=True)
def allow_cascade_wizard_prerequisites(monkeypatch):
    """Keep wizard flow tests independent from host-installed VPN services."""
    monkeypatch.setattr(
        wizard,
        "begin_cascade_operation",
        lambda chain_id, details: {
            "operation_id": "a" * 32,
            "chain_id": chain_id,
            "status": "in_progress",
        },
    )
    monkeypatch.setattr(wizard, "complete_cascade_operation", Mock())
    monkeypatch.setattr(
        wizard,
        "get_xray_status",
        lambda: SimpleNamespace(installed=True, working=True),
    )
    monkeypatch.setattr(
        wizard,
        "discover_cascade_clients",
        lambda config: [{"name": "ci-test-client"}],
    )
    monkeypatch.setattr(
        wizard.config_manager,
        "load_xray_config",
        lambda: {"inbounds": [], "outbounds": []},
    )


def test_stale_cancel_after_success_does_not_rewrite_success_state(monkeypatch):
    cancel_state = Mock()
    monkeypatch.setattr(wizard, "is_admin", lambda chat_id: True)
    monkeypatch.setattr(wizard, "CASCADE_WIZARD_DRAFTS", {})
    monkeypatch.setattr(wizard, "cancel_cascade_wizard_state", cancel_state)

    response = wizard.cancel_cascade_wizard(
        Mock(), 461, Mock(), "cascade:wizard:cancel"
    )

    assert response.show_alert is True
    assert "уже завершён" in response.text
    cancel_state.assert_not_called()


def test_cancel_wizard_does_not_interrupt_an_active_apply(monkeypatch):
    cid = 460
    draft = {"applying": True, "chain_id": "chain-123"}
    cancel_state = Mock()
    monkeypatch.setattr(wizard, "is_admin", lambda chat_id: True)
    monkeypatch.setattr(wizard, "CASCADE_WIZARD_DRAFTS", {cid: draft})
    monkeypatch.setattr(wizard, "cancel_cascade_wizard_state", cancel_state)

    response = wizard.cancel_cascade_wizard(
        Mock(), cid, Mock(), "cascade:wizard:cancel"
    )

    assert response.show_alert is True
    assert "Дождитесь завершения" in response.text
    assert wizard.CASCADE_WIZARD_DRAFTS[cid] is draft
    cancel_state.assert_not_called()


def test_start_wizard_blocks_when_recovery_journal_exists(monkeypatch):
    record = {
        "chain_id": "chain-123",
        "failure_type": "rollback_failed",
        "created_at": "2026-12-28T12:00:00+00:00",
        "details": "rollback failed",
    }
    monkeypatch.setattr(wizard, "is_admin", lambda cid: True)
    monkeypatch.setattr(wizard, "load_pending_cascade_recovery", lambda: record)
    bot = Mock()
    call = Mock()
    call.message.message_id = 120

    result = wizard.start_cascade_wizard(
        bot, 456, call, "cascade:wizard:start"
    )

    assert result is not None
    message = bot.edit_message_text.call_args.args[0]
    assert "ручная проверка VPN-каскада" in message
    assert "chain-123" in message
    assert "resolve_cascade_recovery.py" in message
    bot.send_message.assert_not_called()


def test_start_wizard_fails_closed_when_recovery_journal_is_unreadable(
    monkeypatch,
):
    monkeypatch.setattr(wizard, "is_admin", lambda cid: True)
    monkeypatch.setattr(
        wizard,
        "load_pending_cascade_recovery",
        Mock(side_effect=RuntimeError("invalid journal")),
    )
    bot = Mock()
    call = Mock()
    call.message.message_id = 121

    result = wizard.start_cascade_wizard(
        bot, 457, call, "cascade:wizard:start"
    )

    assert result.show_alert is True
    assert "не удалось проверить" in result.text
    assert "Журнал восстановления" in bot.edit_message_text.call_args.args[0]


def test_confirm_blocks_when_recovery_journal_exists(monkeypatch):
    record = {
        "chain_id": "chain-123",
        "failure_type": "rollback_failed",
    }
    monkeypatch.setattr(wizard, "is_admin", lambda cid: True)
    monkeypatch.setattr(wizard, "load_pending_cascade_recovery", lambda: record)
    apply_mock = Mock()
    monkeypatch.setattr(wizard, "apply_cascade_setup", apply_mock)

    response = wizard.handle_wizard_confirm(
        Mock(), 458, Mock(), "cascade:wizard:confirm"
    )

    assert response.show_alert is True
    assert "chain-123" in response.text
    apply_mock.assert_not_called()


def test_confirm_fails_closed_when_recovery_journal_is_unreadable(monkeypatch):
    monkeypatch.setattr(wizard, "is_admin", lambda cid: True)
    monkeypatch.setattr(
        wizard,
        "load_pending_cascade_recovery",
        Mock(side_effect=RuntimeError("invalid journal")),
    )
    apply_mock = Mock()
    monkeypatch.setattr(wizard, "apply_cascade_setup", apply_mock)

    response = wizard.handle_wizard_confirm(
        Mock(), 459, Mock(), "cascade:wizard:confirm"
    )

    assert response.show_alert is True
    assert "не удалось проверить" in response.text
    apply_mock.assert_not_called()


def test_start_wizard_explains_flow_and_lists_entry_nodes(monkeypatch):
    monkeypatch.setattr(wizard, "is_admin", lambda cid: True)
    monkeypatch.setattr(wizard, "telegram_bot", Mock())
    monkeypatch.setattr(
        wizard,
        "load_registry",
        lambda: {
            "nodes": {
                "entry-1": {
                    "id": "entry-1",
                    "name": "Germany",
                    "location": "DE-Германия",
                    "roles": ["entry"],
                },
                "entry-2": {"id": "entry-2", "name": "Russia", "roles": ["entry"]},
                "exit-1": {
                    "id": "exit-1",
                    "name": "Finland",
                    "location": "FI-Финляндия",
                    "roles": ["exit"],
                },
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
                "entry-1": {
                        "id": "entry-1",
                        "name": "Germany",
                        "location": "DE-Германия",
                        "roles": ["entry"],
                    },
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
    assert wizard.CASCADE_WIZARD_DRAFTS[457]["entry_step_skipped"] is False
    assert (
        "Входной сервер уже зарегистрирован"
        not in bot.edit_message_text.call_args.args[0]
    )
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


def test_validated_vless_link_keeps_resources_in_memory_until_confirm(monkeypatch):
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

    saved = []
    monkeypatch.setattr(wizard, "create_node", lambda node: saved.append("node"))
    monkeypatch.setattr(wizard, "create_chain", lambda chain: saved.append("chain"))
    monkeypatch.setattr(
        wizard,
        "save_connection_check",
        lambda *args: saved.append("check"),
    )

    cid = 459
    wizard.CASCADE_WIZARD_DRAFTS[cid] = {
        "entry_node": {"id": "entry-1", "name": "Germany"},
        "exit_node": {
            "id": "exit-1",
            "name": "Finland",
            "host": "exit.example.net",
        },
        "new_exit": None,
    }
    INPUT_REQUEST_MSGS[cid] = 777
    message = Mock()
    message.chat.id = cid
    message.message_id = 778
    message.text = "vless://example"

    try:
        wizard.process_wizard_vless_link(message)

        draft = wizard.CASCADE_WIZARD_DRAFTS[cid]
        assert draft["chain_id"]
        assert draft["connection_updated"] is True
        assert draft["clients"] == [{"name": "alice"}]
        assert draft["stage"] == "client_select"
        assert saved == []
        assert bot.edit_message_text.call_args.args[0].startswith("👥 <b>Шаг 4 из 5")
    finally:
        wizard.CASCADE_WIZARD_DRAFTS.pop(cid, None)
        INPUT_REQUEST_MSGS.pop(cid, None)


def test_empty_registry_starts_inline_entry_registration_without_advanced_menu(
    monkeypatch,
):
    monkeypatch.setattr(wizard, "is_admin", lambda cid: True)
    bot = Mock()
    monkeypatch.setattr(wizard, "telegram_bot", bot)
    monkeypatch.setattr(wizard, "load_registry", lambda: {"nodes": {}, "chains": {}})
    call = Mock()
    call.message.message_id = 901

    wizard.start_cascade_wizard(bot, 901, call, "cascade:wizard:start")

    text = bot.edit_message_text.call_args.args[0]
    assert "входной точкой каскада" in text
    assert "cascade:add" not in text
    assert (
        bot.register_next_step_handler.call_args.args[1]
        is wizard.process_wizard_entry_name
    )
    assert wizard.CASCADE_WIZARD_DRAFTS[901]["stage"] == "entry_name"
    wizard.CASCADE_WIZARD_DRAFTS.pop(901, None)


def test_single_existing_entry_resumes_at_exit_selection(monkeypatch):
    monkeypatch.setattr(wizard, "is_admin", lambda cid: True)
    monkeypatch.setattr(wizard, "telegram_bot", Mock())
    monkeypatch.setattr(
        wizard,
        "load_registry",
        lambda: {
            "nodes": {
                "entry-1": {
                    "id": "entry-1",
                    "name": "Germany",
                    "location": "DE-Германия",
                    "roles": ["entry"],
                },
                "exit-1": {
                    "id": "exit-1",
                    "name": "Finland",
                    "location": "FI-Финляндия",
                    "roles": ["exit"],
                },
            },
            "chains": {},
        },
    )
    bot = Mock()
    call = Mock()
    call.message.message_id = 902

    wizard.start_cascade_wizard(bot, 902, call, "cascade:wizard:start")

    text = bot.edit_message_text.call_args.args[0]
    buttons = [
        button
        for row in bot.edit_message_text.call_args.kwargs["reply_markup"].keyboard
        for button in row
    ]
    assert "🇩🇪 Входной сервер: <b>Germany</b>" in text
    assert (
        "Входной сервер уже зарегистрирован — поэтому первый этап пропущен."
        in text
    )
    assert (
        "Если вам нужен другой входной сервер, добавьте его "
        "в раздел «Серверы»."
        in text
    )
    assert "<b>Шаг 2 из 5 · Выходной сервер</b>" in text
    assert "Выберите сервер или добавьте новый." in text
    exit_button = next(
        button
        for button in buttons
        if button.callback_data == "cascade:wizard:exit:exit-1"
    )
    assert exit_button.text == "🇫🇮 Finland"
    add_button = next(
        button
        for button in buttons
        if button.callback_data == "cascade:wizard:add_exit"
    )
    assert add_button.text == "➕ Выходной сервер"
    assert wizard.CASCADE_WIZARD_DRAFTS[902]["entry_step_skipped"] is True
    assert any(
        button.callback_data == "cascade:wizard:exit:exit-1" for button in buttons
    )
    assert 902 in wizard.CASCADE_WIZARD_DRAFTS
    wizard.CASCADE_WIZARD_DRAFTS.pop(902, None)


def test_entry_registration_keeps_new_node_in_memory_until_confirm(monkeypatch):
    from core.state import INPUT_REQUEST_MSGS

    cid = 903
    bot = Mock()
    registry = {"nodes": {}, "chains": {}}
    save_calls = []

    monkeypatch.setattr(wizard, "is_admin", lambda chat_id: True)
    monkeypatch.setattr(wizard, "telegram_bot", bot)
    monkeypatch.setattr(wizard, "safe_delete", lambda *args: None)
    monkeypatch.setattr(wizard, "load_registry", lambda: registry)
    monkeypatch.setattr(
        wizard, "create_node", lambda node: save_calls.append(node["id"])
    )

    wizard.CASCADE_WIZARD_DRAFTS[cid] = {
        "stage": "entry_location",
        "entry_name": "Finland",
        "entry_host": "198.51.100.10",
        "new_entry": False,
    }

    message = Mock()
    message.chat.id = cid
    message.message_id = 1001
    message.text = "FI-Финляндия"

    try:
        wizard.process_wizard_entry_location(message)

        draft = wizard.CASCADE_WIZARD_DRAFTS[cid]
        assert draft["entry_node"]["name"] == "Finland"
        assert draft["entry_node"]["host"] == "198.51.100.10"
        assert draft["entry_node"]["location"] == "FI-Финляндия"
        assert draft["new_entry"] is True
        assert draft["stage"] == "exit_choice"
        assert registry["nodes"] == {}
        assert save_calls == []
    finally:
        wizard.CASCADE_WIZARD_DRAFTS.pop(cid, None)
        INPUT_REQUEST_MSGS.pop(cid, None)


def test_resume_wizard_blocks_draft_after_rollback_failure(monkeypatch):
    cid = 904
    bot = Mock()

    monkeypatch.setattr(
        wizard,
        "CASCADE_WIZARD_DRAFTS",
        {
            cid: {
                "stage": "preview",
                "rollback_failed": True,
                "chain_id": "chain-after-failed-rollback",
                "selected_clients": {"alice"},
            }
        },
    )

    resumed = wizard._resume_wizard(bot, cid, Mock())

    assert resumed is True
    bot.send_message.assert_called_once()
    message_text = bot.send_message.call_args.args[1]
    assert "ручная проверка" in message_text
    assert "заблокировано" in message_text
    bot.register_next_step_handler_by_chat_id.assert_not_called()


def test_confirm_journals_intent_before_writes_and_completes_after_commit(
    monkeypatch,
):
    cid = 9907
    order = []
    operation_id = "c" * 32
    draft = {
        "stage": "preview",
        "chain_id": "intent-chain",
        "entry_node": {
            "id": "intent-entry",
            "name": "Entry",
            "host": "entry.example.net",
        },
        "exit_node": {
            "id": "intent-exit",
            "name": "Exit",
            "host": "exit.example.net",
        },
        "new_entry": True,
        "new_exit": True,
        "connection": {"address": "exit.example.net"},
        "selected_clients": {"alice"},
    }
    begin = Mock(
        side_effect=lambda chain_id, details: (
            order.append("intent")
            or {
                "operation_id": operation_id,
                "chain_id": chain_id,
                "status": "in_progress",
            }
        )
    )
    complete = Mock(
        side_effect=lambda current_id, chain_id: order.append("complete")
    )
    apply = Mock(
        side_effect=lambda *args, **kwargs: (
            order.append("xray")
            or {"backup": "/tmp/cascade-backup.json"}
        )
    )
    monkeypatch.setattr(wizard, "is_admin", lambda chat_id: True)
    monkeypatch.setattr(
        wizard,
        "begin_cascade_operation",
        recovery_journal.begin_cascade_operation,
    )
    monkeypatch.setattr(wizard, "CASCADE_WIZARD_DRAFTS", {cid: draft})
    monkeypatch.setattr(
        wizard, "check_cascade_connection",
        lambda *args: {"success": True, "message": "OK"},
    )
    monkeypatch.setattr(
        wizard, "load_registry", lambda: {"nodes": {}, "chains": {}}
    )
    monkeypatch.setattr(
        wizard, "create_node", lambda node: order.append(f"node:{node['id']}")
    )
    monkeypatch.setattr(
        wizard, "create_chain", lambda chain: order.append("chain")
    )
    monkeypatch.setattr(wizard, "apply_cascade_setup", apply)
    monkeypatch.setattr(
        wizard, "save_connection_check", lambda *args: order.append("check")
    )
    monkeypatch.setattr(wizard, "begin_cascade_operation", begin)
    monkeypatch.setattr(wizard, "complete_cascade_operation", complete)

    response = wizard.handle_wizard_confirm(
        Mock(), cid, Mock(), "cascade:wizard:confirm"
    )

    assert response.text == "Каскад настроен и включён"
    assert order[0] == "intent"
    assert order.index("intent") < order.index("node:intent-entry")
    assert order.index("intent") < order.index("chain")
    assert order.index("chain") < order.index("xray")
    assert order.index("xray") < order.index("check")
    assert order[-1] == "complete"
    begin.assert_called_once()
    apply.assert_called_once()
    assert apply.call_args.kwargs["recovery_operation_id"] == operation_id
    complete.assert_called_once_with(operation_id, "intent-chain")


def test_confirm_wizard_blocks_apply_after_rollback_failure(monkeypatch):
    cid = 905
    bot = Mock()
    apply_mock = Mock()

    monkeypatch.setattr(wizard, "is_admin", lambda chat_id: True)
    monkeypatch.setattr(
        wizard,
        "CASCADE_WIZARD_DRAFTS",
        {
            cid: {
                "stage": "preview",
                "rollback_failed": True,
                "chain_id": "chain-after-failed-rollback",
                "connection": {"address": "exit.example.net"},
                "selected_clients": {"alice"},
            }
        },
    )
    monkeypatch.setattr(wizard, "apply_cascade_setup", apply_mock)

    response = wizard.handle_wizard_confirm(bot, cid, Mock(), "cascade:wizard:confirm")

    assert response is not None
    apply_mock.assert_not_called()
    bot.edit_message_text.assert_not_called()


def test_confirm_persists_wrapped_rollback_failure_before_unlocking(monkeypatch):
    cid = 905
    bot = Mock()
    call = Mock()
    call.message.message_id = 1233
    draft = {
        "stage": "preview",
        "chain_id": "metadata-rollback-chain",
        "entry_node": {
            "id": "metadata-entry",
            "name": "Entry",
            "host": "entry.example.net",
        },
        "exit_node": {
            "id": "metadata-exit",
            "name": "Exit",
            "host": "exit.example.net",
        },
        "new_entry": True,
        "new_exit": True,
        "connection": {"address": "exit.example.net"},
        "selected_clients": {"alice"},
    }
    metadata_error = RuntimeError(
        "ОШИБКИ ВОССТАНОВЛЕНИЯ: не удалось вернуть credentials"
    )
    transaction_error = RuntimeError(
        "Исходная конфигурация Xray восстановлена"
    )
    transaction_error.__cause__ = metadata_error
    apply_mock = Mock(side_effect=transaction_error)
    delete_chain_mock = Mock()
    delete_node_mock = Mock()
    record_mock = Mock()

    monkeypatch.setattr(wizard, "is_admin", lambda chat_id: True)
    monkeypatch.setattr(wizard, "CASCADE_WIZARD_DRAFTS", {cid: draft})
    monkeypatch.setattr(
        wizard,
        "load_registry",
        lambda: {"nodes": {}, "chains": {}},
    )
    monkeypatch.setattr(
        wizard,
        "check_cascade_connection",
        lambda *args: {"success": True, "message": "OK"},
    )
    monkeypatch.setattr(wizard, "create_node", lambda node: None)
    monkeypatch.setattr(wizard, "create_chain", lambda chain: None)
    monkeypatch.setattr(wizard, "apply_cascade_setup", apply_mock)
    monkeypatch.setattr(wizard, "delete_chain", delete_chain_mock)
    monkeypatch.setattr(wizard, "delete_node", delete_node_mock)
    monkeypatch.setattr(wizard, "record_cascade_recovery_required", record_mock)
    edit_mock = Mock()
    monkeypatch.setattr(wizard, "_edit", edit_mock)

    response = wizard.handle_wizard_confirm(
        bot, cid, call, "cascade:wizard:confirm"
    )

    assert response is not None
    assert draft["applying"] is False
    assert draft["rollback_failed"] is True
    buttons = [
        button
        for row in edit_mock.call_args.args[4].keyboard
        for button in row
    ]
    callback_data = {button.callback_data for button in buttons}
    assert wizard.CASCADE_WIZARD_CONFIRM_CALLBACK not in callback_data
    assert wizard.CASCADE_WIZARD_CANCEL_CALLBACK in callback_data
    delete_chain_mock.assert_not_called()
    delete_node_mock.assert_not_called()
    record_mock.assert_called_once()
    assert record_mock.call_args.args[:2] == (
        "metadata-rollback-chain",
        "rollback_failed",
    )
    assert "ОШИБКИ ВОССТАНОВЛЕНИЯ" in record_mock.call_args.args[2]
    assert record_mock.call_args.kwargs["operation_id"] == "a" * 32


def test_confirm_blocks_retry_when_cleanup_fails(monkeypatch):
    cid = 906
    bot = Mock()
    call = Mock()
    call.message.message_id = 1234

    draft = {
        "stage": "preview",
        "chain_id": "new-chain",
        "entry_node": {
            "id": "new-entry",
            "name": "Entry",
            "host": "entry.example.net",
        },
        "exit_node": {
            "id": "new-exit",
            "name": "Exit",
            "host": "exit.example.net",
        },
        "new_entry": True,
        "new_exit": True,
        "connection": {"address": "exit.example.net"},
        "selected_clients": {"alice"},
    }

    apply_mock = Mock(side_effect=RuntimeError("Ошибка применения Xray"))
    delete_chain_mock = Mock(side_effect=OSError("registry is read-only"))
    delete_node_mock = Mock()

    monkeypatch.setattr(wizard, "is_admin", lambda chat_id: True)
    monkeypatch.setattr(wizard, "CASCADE_WIZARD_DRAFTS", {cid: draft})
    monkeypatch.setattr(
        wizard,
        "load_registry",
        lambda: {"nodes": {}, "chains": {}},
    )
    monkeypatch.setattr(
        wizard,
        "check_cascade_connection",
        lambda *args: {"success": True, "message": "OK"},
    )
    monkeypatch.setattr(wizard, "create_node", lambda node: None)
    monkeypatch.setattr(wizard, "create_chain", lambda chain: None)
    monkeypatch.setattr(wizard, "apply_cascade_setup", apply_mock)
    monkeypatch.setattr(wizard, "delete_chain", delete_chain_mock)
    monkeypatch.setattr(wizard, "delete_node", delete_node_mock)
    record_mock = Mock()
    monkeypatch.setattr(wizard, "record_cascade_recovery_required", record_mock)
    monkeypatch.setattr(wizard, "_edit", lambda *args: None)

    response = wizard.handle_wizard_confirm(bot, cid, call, "cascade:wizard:confirm")

    assert response is not None
    assert draft["applying"] is False
    assert draft["cleanup_failed"] is True
    record_mock.assert_called_once()
    assert record_mock.call_args.args[:2] == ("new-chain", "cleanup_failed")
    assert record_mock.call_args.kwargs["operation_id"] == "a" * 32
    assert draft["cleanup_errors"]
    assert "new-chain" in draft["cleanup_errors"][0]

    delete_chain_mock.assert_called_once_with("new-chain")
    delete_node_mock.assert_not_called()

    apply_mock.reset_mock()
    retry = wizard.handle_wizard_confirm(bot, cid, call, "cascade:wizard:confirm")

    assert retry is not None
    apply_mock.assert_not_called()


def test_resume_wizard_blocks_draft_after_cleanup_failure(monkeypatch):
    cid = 907
    bot = Mock()
    draft = {
        "stage": "preview",
        "cleanup_failed": True,
        "cleanup_errors": ["chain new-chain: registry is read-only"],
    }

    monkeypatch.setattr(wizard, "CASCADE_WIZARD_DRAFTS", {cid: draft})

    resumed = wizard._resume_wizard(bot, cid, Mock())

    assert resumed is True
    bot.send_message.assert_called_once()
    message = bot.send_message.call_args.args[1]
    assert "Очистка новых записей" in message
    assert "Повторное применение заблокировано" in message
    assert "new-chain" in message
    bot.register_next_step_handler_by_chat_id.assert_not_called()


def test_cancel_state_returns_cleanup_failure(monkeypatch):
    cid = 908
    bot = Mock()

    monkeypatch.setattr(wizard, "telegram_bot", bot)
    monkeypatch.setattr(
        wizard,
        "CASCADE_WIZARD_DRAFTS",
        {
            cid: {
                "cleanup_failed": True,
                "cleanup_errors": ["registry is read-only"],
            }
        },
    )

    result = wizard.cancel_cascade_wizard_state(cid)

    assert result == "cleanup"
    bot.clear_step_handler_by_chat_id.assert_called_once_with(cid)
    assert cid not in wizard.CASCADE_WIZARD_DRAFTS


def test_cancel_callback_returns_to_cascade_main_menu(monkeypatch):
    cid = 9081
    bot = Mock()
    call = Mock()
    monkeypatch.setattr(wizard, "is_admin", lambda chat_id: True)
    monkeypatch.setattr(wizard, "telegram_bot", bot)
    monkeypatch.setattr(
        wizard, "CASCADE_WIZARD_DRAFTS", {cid: {"stage": "exit_choice"}}
    )
    edit_mock = Mock()
    monkeypatch.setattr(wizard, "_edit", edit_mock)

    result = wizard.cancel_cascade_wizard(bot, cid, call, "cascade:wizard:cancel")

    assert result is not None
    edit_mock.assert_called_once()
    assert "VPN-каскад" in edit_mock.call_args.args[3]
    assert "Создайте каскад" in edit_mock.call_args.args[3]
    keyboard = edit_mock.call_args.args[4]
    buttons = [button for row in keyboard.keyboard for button in row]
    callbacks = [button.callback_data for button in buttons]
    assert any(
        button.callback_data == "cascade:wizard:start"
        and button.text == "➕ Создать каскад"
        for button in buttons
    )
    assert "cascade:wizard:start" in callbacks
    assert "cascade:chains" in callbacks
    assert "cascade:nodes" in callbacks
    assert "cascade:policy" not in callbacks
    assert "xray:routing" not in callbacks
    assert "cascade:advanced" not in callbacks
    assert "nav:back" in callbacks
    bot.clear_step_handler_by_chat_id.assert_called_once_with(cid)


def test_cancel_callback_warns_after_cleanup_failure(monkeypatch):
    cid = 909
    bot = Mock()
    call = Mock()
    edit_mock = Mock()

    monkeypatch.setattr(wizard, "is_admin", lambda chat_id: True)
    monkeypatch.setattr(wizard, "telegram_bot", Mock())
    monkeypatch.setattr(
        wizard,
        "CASCADE_WIZARD_DRAFTS",
        {
            cid: {
                "cleanup_failed": True,
                "cleanup_errors": ["registry is read-only"],
            }
        },
    )
    monkeypatch.setattr(wizard, "_edit", edit_mock)

    response = wizard.cancel_cascade_wizard(bot, cid, call, "cascade:wizard:cancel")

    assert response is not None
    edit_mock.assert_called_once()
    message = edit_mock.call_args.args[3]
    assert "очистка новых записей завершилась не полностью" in message.lower()
    assert "список каскадов" in message.lower()
    assert "заблокировано" in message.lower()

def test_start_wizard_blocks_when_xray_is_not_installed_and_preserves_draft(
    monkeypatch,
):
    cid = 9901
    draft = {"stage": "preview", "chain_id": "existing-chain"}
    monkeypatch.setattr(wizard, "is_admin", lambda value: True)
    monkeypatch.setitem(wizard.CASCADE_WIZARD_DRAFTS, cid, draft)
    monkeypatch.setattr(
        wizard,
        "get_xray_status",
        lambda: SimpleNamespace(installed=False, working=False),
    )

    bot = Mock()
    call = Mock()
    call.message.message_id = cid

    wizard.start_cascade_wizard(bot, cid, call, "cascade:wizard:start")

    bot.edit_message_text.assert_called_once()
    message = bot.edit_message_text.call_args.args[0]
    assert "Xray не установлен" in message
    assert wizard.CASCADE_WIZARD_DRAFTS[cid] is draft
    bot.register_next_step_handler.assert_not_called()


def test_start_wizard_blocks_when_xray_config_is_not_ready(monkeypatch):
    cid = 9902
    monkeypatch.setattr(wizard, "is_admin", lambda value: True)
    monkeypatch.setattr(
        wizard,
        "get_xray_status",
        lambda: SimpleNamespace(installed=True, working=False),
    )

    bot = Mock()
    call = Mock()
    call.message.message_id = cid

    wizard.start_cascade_wizard(bot, cid, call, "cascade:wizard:start")

    bot.edit_message_text.assert_called_once()
    message = bot.edit_message_text.call_args.args[0]
    assert "Xray не установлен" in message
    bot.register_next_step_handler.assert_not_called()


def test_start_wizard_blocks_without_vless_clients_and_preserves_draft(
    monkeypatch,
):
    cid = 9903
    draft = {"stage": "preview", "chain_id": "existing-chain"}
    monkeypatch.setattr(wizard, "is_admin", lambda value: True)
    monkeypatch.setitem(wizard.CASCADE_WIZARD_DRAFTS, cid, draft)
    monkeypatch.setattr(
        wizard,
        "get_xray_status",
        lambda: SimpleNamespace(installed=True, working=True),
    )
    monkeypatch.setattr(
        wizard.config_manager,
        "load_xray_config",
        lambda: {"inbounds": [], "outbounds": []},
    )
    monkeypatch.setattr(wizard, "discover_cascade_clients", lambda config: [])

    bot = Mock()
    call = Mock()
    call.message.message_id = cid

    wizard.start_cascade_wizard(bot, cid, call, "cascade:wizard:start")

    bot.edit_message_text.assert_called_once()
    message = bot.edit_message_text.call_args.args[0]
    assert "Нет VPN-пользователей" in message
    assert wizard.CASCADE_WIZARD_DRAFTS[cid] is draft
    bot.register_next_step_handler.assert_not_called()


def test_start_wizard_blocks_when_client_discovery_fails(monkeypatch):
    cid = 9904
    monkeypatch.setattr(wizard, "is_admin", lambda value: True)
    monkeypatch.setattr(
        wizard,
        "get_xray_status",
        lambda: SimpleNamespace(installed=True, working=True),
    )
    monkeypatch.setattr(
        wizard.config_manager,
        "load_xray_config",
        lambda: {"inbounds": [], "outbounds": []},
    )

    def fail_discovery(config):
        raise ValueError("invalid config")

    monkeypatch.setattr(wizard, "discover_cascade_clients", fail_discovery)

    bot = Mock()
    call = Mock()
    call.message.message_id = cid

    wizard.start_cascade_wizard(bot, cid, call, "cascade:wizard:start")

    bot.edit_message_text.assert_called_once()
    message = bot.edit_message_text.call_args.args[0]
    assert "Нет VPN-пользователей" in message
    bot.register_next_step_handler.assert_not_called()


def test_new_exit_name_skips_manual_host_input(monkeypatch):
    cid = 460
    bot = Mock()
    monkeypatch.setattr(wizard, "is_admin", lambda chat_id: True)
    monkeypatch.setattr(wizard, "telegram_bot", bot)
    wizard.CASCADE_WIZARD_DRAFTS[cid] = {"stage": "exit_name"}
    message = Mock()
    message.chat.id = cid
    message.message_id = 779
    message.text = "Finland"

    try:
        wizard.process_wizard_exit_name(message)

        draft = wizard.CASCADE_WIZARD_DRAFTS[cid]
        assert draft["new_exit"] == {"name": "Finland"}
        assert draft["stage"] == "exit_location"
        prompt = bot.send_message.call_args.args[1]
        assert "Шаг 2 из 2" in prompt
        assert "локацию выходного сервера" in prompt
        assert "Введите IP-адрес" not in prompt
        bot.register_next_step_handler_by_chat_id.assert_called_once_with(
            cid, wizard.process_wizard_exit_location
        )
    finally:
        wizard.CASCADE_WIZARD_DRAFTS.pop(cid, None)
        wizard.INPUT_REQUEST_MSGS.pop(cid, None)


def test_new_exit_host_is_taken_from_vless_link(monkeypatch):
    cid = 461
    bot = Mock()
    monkeypatch.setattr(wizard, "is_admin", lambda chat_id: True)
    monkeypatch.setattr(wizard, "telegram_bot", bot)
    monkeypatch.setattr(wizard, "safe_delete", lambda *args: None)
    monkeypatch.setattr(wizard, "parse_vless_reality_link", lambda _: {
        "address": "198.51.100.20",
        "port": 443,
        "uuid": "00000000-0000-0000-0000-000000000000",
        "flow": "xtls-rprx-vision",
        "server_name": "example.com",
        "public_key": "public",
        "short_id": "abcd",
    })
    monkeypatch.setattr(wizard, "load_registry", lambda: {"nodes": {}, "chains": {}})
    monkeypatch.setattr(
        wizard,
        "check_cascade_connection",
        lambda *args: {"success": True, "message": "OK"},
    )
    wizard.CASCADE_WIZARD_DRAFTS[cid] = {
        "exit_node": {"id": "new-exit", "name": "Finland", "location": "FI-Finland"},
        "new_exit": {"name": "Finland", "location": "FI-Finland"},
    }
    message = Mock()
    message.chat.id = cid
    message.message_id = 780
    message.text = "vless://test-link"

    try:
        wizard.process_wizard_vless_link(message)
        draft = wizard.CASCADE_WIZARD_DRAFTS[cid]
        assert draft["exit_node"]["host"] == "198.51.100.20"
        assert draft["new_exit"]["host"] == "198.51.100.20"
        assert draft["stage"] == "client_select"
    finally:
        wizard.CASCADE_WIZARD_DRAFTS.pop(cid, None)
        wizard.INPUT_REQUEST_MSGS.pop(cid, None)


def test_group_chat_members_without_admin_role_cannot_start_wizard(monkeypatch):
    cid = -100125
    bot = Mock()
    bot.get_chat_member.return_value.status = "member"
    monkeypatch.setattr(wizard, "telegram_bot", bot)
    monkeypatch.setattr("core.access.is_admin", lambda chat_id: True)
    call = Mock()
    call.from_user.id = 222

    response = wizard.start_cascade_wizard(
        bot, cid, call, "cascade:wizard:start"
    )

    assert response.show_alert is True
    assert "Недостаточно прав" in response.text
    bot.get_chat_member.assert_called_once_with(cid, 222)
    bot.edit_message_text.assert_not_called()


def test_wizard_callback_rejects_another_admin_in_the_same_chat(monkeypatch):
    cid = -100123
    draft = {
        "owner_id": 111,
        "stage": "client_select",
        "clients": [{"name": "alice"}],
        "selected_clients": set(),
    }
    wizard.CASCADE_WIZARD_DRAFTS[cid] = draft
    monkeypatch.setattr(wizard, "is_admin", lambda chat_id: True)
    monkeypatch.setattr(
        wizard, "_wizard_actor_is_admin", lambda chat_id, source: True
    )
    call = Mock()
    call.from_user.id = 222

    response = wizard.handle_wizard_select_all(
        Mock(), cid, call, "cascade:wizard:clients:all"
    )

    assert response.show_alert is True
    assert "другим администратором" in response.text
    assert wizard.CASCADE_WIZARD_DRAFTS[cid] is draft
    assert draft["selected_clients"] == set()
    wizard.CASCADE_WIZARD_DRAFTS.pop(cid, None)


def test_wizard_text_input_rejects_foreign_admin_and_rearms_owner_handler(
    monkeypatch,
):
    cid = -100124
    draft = {
        "owner_id": 111,
        "stage": "exit_name",
        "entry_node": {"id": "entry", "name": "Entry"},
    }
    wizard.CASCADE_WIZARD_DRAFTS[cid] = draft
    bot = Mock()
    monkeypatch.setattr(wizard, "telegram_bot", bot)
    monkeypatch.setattr(wizard, "is_admin", lambda chat_id: True)
    monkeypatch.setattr(
        wizard, "_wizard_actor_is_admin", lambda chat_id, source: True
    )
    monkeypatch.setattr(wizard, "safe_delete", Mock())
    message = Mock()
    message.chat.id = cid
    message.from_user.id = 222
    message.message_id = 901
    message.text = "Hijacked exit"

    wizard.process_wizard_exit_name(message)

    assert wizard.CASCADE_WIZARD_DRAFTS[cid] is draft
    assert "new_exit" not in draft
    assert "другим администратором" in bot.send_message.call_args.args[1]
    bot.register_next_step_handler_by_chat_id.assert_called_once_with(
        cid, wizard.process_wizard_exit_name
    )
    wizard.CASCADE_WIZARD_DRAFTS.pop(cid, None)


def test_expired_wizard_callback_clears_only_its_own_input_prompt(monkeypatch):
    now = [100.0]
    cid = 9908
    drafts = TTLDict(ttl=5, clock=lambda: now[0])
    drafts[cid] = {
        "owner_id": cid,
        "stage": "client_select",
        "clients": [{"name": "alice"}],
        "selected_clients": set(),
    }
    monkeypatch.setattr(wizard, "CASCADE_WIZARD_DRAFTS", drafts)
    monkeypatch.setattr(wizard, "is_admin", lambda chat_id: True)
    bot = Mock()
    monkeypatch.setattr(wizard, "telegram_bot", bot)
    call = Mock()
    call.message.message_id = 5678
    wizard.INPUT_REQUEST_MSGS[cid] = 5678
    now[0] = 105.0

    try:
        response = wizard.handle_wizard_select_all(
            Mock(), cid, call, "cascade:wizard:clients:all"
        )

        assert response.show_alert is True
        assert cid not in drafts
        assert cid not in wizard.INPUT_REQUEST_MSGS
        bot.clear_step_handler_by_chat_id.assert_called_once_with(cid)
    finally:
        wizard.INPUT_REQUEST_MSGS.pop(cid, None)


def test_in_progress_recovery_notice_explains_interrupted_operation():
    record = {
        "chain_id": "interrupted-chain",
        "status": "in_progress",
        "failure_type": None,
        "created_at": "2026-12-28T12:00:00+00:00",
        "details": "Preparing Entry -> Exit",
    }

    notice = wizard._format_recovery_notice(record)

    assert "операция была прервана до завершения" in notice
    assert "interrupted-chain" in notice
    assert "ручной проверки" in notice


def test_expired_wizard_text_input_is_rejected_without_state_mutation(monkeypatch):
    now = [100.0]
    cid = 9905
    drafts = TTLDict(ttl=5, clock=lambda: now[0])
    draft = {"owner_id": cid, "stage": "exit_name"}
    drafts[cid] = draft
    monkeypatch.setattr(wizard, "CASCADE_WIZARD_DRAFTS", drafts)
    bot = Mock()
    monkeypatch.setattr(wizard, "telegram_bot", bot)
    monkeypatch.setattr(wizard, "is_admin", lambda chat_id: True)
    wizard.INPUT_REQUEST_MSGS[cid] = 1234
    message = Mock()
    message.chat.id = cid
    message.from_user.id = cid
    message.message_id = 1235
    message.text = "Late input"
    now[0] = 105.0

    try:
        wizard.process_wizard_exit_name(message)

        assert cid not in drafts
        assert cid not in wizard.INPUT_REQUEST_MSGS
        assert "истекла" in bot.send_message.call_args.args[1]
        bot.register_next_step_handler_by_chat_id.assert_not_called()
    finally:
        wizard.INPUT_REQUEST_MSGS.pop(cid, None)


def test_valid_wizard_input_refreshes_draft_ttl(monkeypatch):
    now = [100.0]
    cid = 9906
    drafts = TTLDict(ttl=5, clock=lambda: now[0])
    drafts[cid] = {"owner_id": cid, "stage": "exit_name"}
    bot = Mock()
    monkeypatch.setattr(wizard, "CASCADE_WIZARD_DRAFTS", drafts)
    monkeypatch.setattr(wizard, "telegram_bot", bot)
    monkeypatch.setattr(wizard, "is_admin", lambda chat_id: True)
    monkeypatch.setattr(wizard, "safe_delete", Mock())
    message = Mock()
    message.chat.id = cid
    message.from_user.id = cid
    message.message_id = 1236
    message.text = "Finland"

    try:
        now[0] = 104.0
        wizard.process_wizard_exit_name(message)
        now[0] = 108.0

        assert drafts[cid]["stage"] == "exit_location"
        assert cid in drafts
    finally:
        drafts.pop(cid, None)
        wizard.INPUT_REQUEST_MSGS.pop(cid, None)



def test_confirm_keeps_durable_intent_when_journal_completion_fails(
    tmp_path, monkeypatch
):
    from services.cascade import recovery_journal

    cid = 9908
    path = tmp_path / "vpn_cascade_recovery.json"
    monkeypatch.setattr(recovery_journal, "JOURNAL_PATH", path)
    draft = {
        "stage": "preview",
        "chain_id": "journal-complete-chain",
        "entry_node": {
            "id": "journal-entry",
            "name": "Entry",
            "host": "entry.example.net",
        },
        "exit_node": {
            "id": "journal-exit",
            "name": "Exit",
            "host": "exit.example.net",
        },
        "new_entry": True,
        "new_exit": True,
        "connection": {"address": "exit.example.net"},
        "selected_clients": {"alice"},
    }
    apply_mock = Mock(return_value={"backup": "/tmp/cascade-backup.json"})
    edit_mock = Mock()
    call = Mock()
    call.message.message_id = 1235

    def fail_complete(*args, **kwargs):
        raise OSError("journal unlink failed")

    monkeypatch.setattr(wizard, "is_admin", lambda chat_id: True)
    monkeypatch.setattr(
        wizard,
        "begin_cascade_operation",
        recovery_journal.begin_cascade_operation,
    )
    monkeypatch.setattr(wizard, "CASCADE_WIZARD_DRAFTS", {cid: draft})
    monkeypatch.setattr(
        wizard,
        "check_cascade_connection",
        lambda *args: {"success": True, "message": "OK"},
    )
    monkeypatch.setattr(wizard, "load_registry", lambda: {"nodes": {}, "chains": {}})
    monkeypatch.setattr(wizard, "create_node", lambda node: None)
    monkeypatch.setattr(wizard, "create_chain", lambda chain: None)
    monkeypatch.setattr(wizard, "apply_cascade_setup", apply_mock)
    monkeypatch.setattr(wizard, "save_connection_check", lambda *args: None)
    monkeypatch.setattr(wizard, "complete_cascade_operation", fail_complete)
    monkeypatch.setattr(wizard, "_edit", edit_mock)

    response = wizard.handle_wizard_confirm(
        Mock(), cid, call, "cascade:wizard:confirm"
    )

    assert response.text == "Каскад настроен и включён"
    apply_mock.assert_called_once()
    assert cid not in wizard.CASCADE_WIZARD_DRAFTS
    pending = wizard.load_pending_cascade_recovery()
    assert pending is not None
    assert pending["chain_id"] == "journal-complete-chain"
    assert pending["status"] == "in_progress"
    message = edit_mock.call_args.args[3]
    assert "журнал незавершённой операции не удалось закрыть" in message


def test_confirm_stays_locked_when_recovery_journal_promotion_fails(
    tmp_path, monkeypatch
):
    from services.cascade import recovery_journal

    cid = 9909
    path = tmp_path / "vpn_cascade_recovery.json"
    monkeypatch.setattr(recovery_journal, "JOURNAL_PATH", path)
    draft = {
        "stage": "preview",
        "chain_id": "journal-promotion-chain",
        "entry_node": {
            "id": "promotion-entry",
            "name": "Entry",
            "host": "entry.example.net",
        },
        "exit_node": {
            "id": "promotion-exit",
            "name": "Exit",
            "host": "exit.example.net",
        },
        "new_entry": True,
        "new_exit": True,
        "connection": {"address": "exit.example.net"},
        "selected_clients": {"alice"},
    }
    apply_mock = Mock(side_effect=RuntimeError("ОШИБКИ ОТКАТА: config restore failed"))
    record_mock = Mock(side_effect=OSError("journal disk full"))
    edit_mock = Mock()
    call = Mock()
    call.message.message_id = 1236

    monkeypatch.setattr(wizard, "is_admin", lambda chat_id: True)
    monkeypatch.setattr(
        wizard,
        "begin_cascade_operation",
        recovery_journal.begin_cascade_operation,
    )
    monkeypatch.setattr(wizard, "CASCADE_WIZARD_DRAFTS", {cid: draft})
    monkeypatch.setattr(
        wizard,
        "check_cascade_connection",
        lambda *args: {"success": True, "message": "OK"},
    )
    monkeypatch.setattr(wizard, "load_registry", lambda: {"nodes": {}, "chains": {}})
    monkeypatch.setattr(wizard, "create_node", lambda node: None)
    monkeypatch.setattr(wizard, "create_chain", lambda chain: None)
    monkeypatch.setattr(wizard, "apply_cascade_setup", apply_mock)
    monkeypatch.setattr(wizard, "record_cascade_recovery_required", record_mock)
    monkeypatch.setattr(wizard, "_edit", edit_mock)

    response = wizard.handle_wizard_confirm(
        Mock(), cid, call, "cascade:wizard:confirm"
    )

    assert response.show_alert is True
    assert draft["applying"] is False
    assert draft["rollback_failed"] is True
    assert draft["recovery_journal_failed"] is True
    pending = wizard.load_pending_cascade_recovery()
    assert pending is not None
    assert pending["status"] == "in_progress"
    message = edit_mock.call_args.args[3]
    assert "не удалось записать журнал блокировки" in message

    retry = wizard.handle_wizard_confirm(
        Mock(), cid, call, "cascade:wizard:confirm"
    )
    assert retry.show_alert is True
    apply_mock.assert_called_once()
