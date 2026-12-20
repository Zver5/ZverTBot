import hashlib
from unittest.mock import Mock

import pytest

import handlers.admin.cascade as cascade_module
from services.cascade import connection_status, credentials, repository
from services.cascade.config_builder import build_cascade_outbound

CASCADE_TEST_CONNECTION = {
    "address": "192.0.2.10",
    "port": 2097,
    "uuid": "11111111-1111-4111-8111-111111111111",
    "flow": "xtls-rprx-vision",
    "server_name": "speed.cloudflare.com",
    "public_key": "Xm3kOItCRU6rvXVyMJnNW62NULnT1XFpJtYw7b8pzhc",
    "short_id": "e7d2a3e7a69d4cf0",
}


@pytest.fixture
def setup_cascade(tmp_path, monkeypatch):
    monkeypatch.setattr(repository, "CASCADE_REGISTRY", tmp_path / "registry.json")
    monkeypatch.setattr(
        credentials, "CASCADE_CREDENTIALS", tmp_path / "credentials.json"
    )
    monkeypatch.setattr(
        connection_status,
        "CASCADE_CONNECTION_STATUS",
        tmp_path / "connection_status.json",
    )
    monkeypatch.setattr(cascade_module, "is_admin", lambda cid: True)
    monkeypatch.setattr(
        cascade_module.config_manager,
        "load_xray_config",
        lambda: {"outbounds": []},
    )
    monkeypatch.setattr(cascade_module, "telegram_bot", Mock())
    cascade_module.CASCADE_NODE_DRAFTS.clear()
    cascade_module.CASCADE_CHAIN_DRAFTS.clear()
    cascade_module.CASCADE_CONNECTION_DRAFTS.clear()
    yield
    cascade_module.CASCADE_NODE_DRAFTS.clear()
    cascade_module.CASCADE_CHAIN_DRAFTS.clear()
    cascade_module.CASCADE_CONNECTION_DRAFTS.clear()


@pytest.mark.parametrize(
    ("role", "expected_roles"),
    [
        ("entry", ["entry"]),
        ("exit", ["exit"]),
        ("both", ["entry", "exit"]),
    ],
)
def test_role_callback_saves_node(setup_cascade, role, expected_roles):
    cid = 123
    cascade_module.CASCADE_NODE_DRAFTS[cid] = {
        "name": "Test node",
        "host": "node.example.net",
        "location": "Test location",
    }
    bot = Mock()
    call = Mock()
    call.message.message_id = 456

    cascade_module.handle_cascade_role_callback(bot, cid, call, f"cascade:role:{role}")

    registry = repository.load_registry()
    nodes = registry["nodes"]
    assert len(nodes) == 1

    node = next(iter(nodes.values()))
    assert node["roles"] == expected_roles
    assert node["name"] == "Test node"
    assert node["ssh_port"] == 22
    assert node["ssh_user"] == "root"
    assert cid not in cascade_module.CASCADE_NODE_DRAFTS

    bot.edit_message_text.assert_called_once()
    screen = bot.edit_message_text.call_args.args[0]
    assert "✅ <b>Узел создан</b>" in screen
    assert "Test node" in screen
    assert "node.example.net" in screen
    expected_label = {
        "entry": "Входящий",
        "exit": "Исходящий",
        "both": "Входящий · Исходящий",
    }[role]
    assert f"Узел: {expected_label}" in screen


def test_role_callback_rejects_duplicate_host(setup_cascade):
    repository.save_node(
        {
            "id": "existing",
            "name": "Existing",
            "host": "node.example.net",
            "roles": ["entry"],
        }
    )
    cid = 123
    cascade_module.CASCADE_NODE_DRAFTS[cid] = {
        "name": "Duplicate",
        "host": "NODE.EXAMPLE.NET",
        "location": "",
    }

    result = cascade_module.handle_cascade_role_callback(
        Mock(), cid, Mock(), "cascade:role:entry"
    )

    assert len(repository.load_registry()["nodes"]) == 1
    assert "Введите другой адрес" in result.text
    sent = cascade_module.telegram_bot.send_message.call_args.args[1]
    assert "уже зарегистрирован" in sent
    register_step = cascade_module.telegram_bot.register_next_step_handler_by_chat_id
    register_step.assert_called_once_with(
        cid,
        cascade_module.process_cascade_node_host,
    )


def test_start_add_cascade_node_shows_four_steps_and_cancel(setup_cascade):
    bot = Mock()
    call = Mock()
    call.message.message_id = 320

    cascade_module.start_add_cascade_node(bot, 123, call, "cascade:add")

    screen = bot.edit_message_text.call_args.args[0]
    keyboard = bot.edit_message_text.call_args.kwargs["reply_markup"]
    buttons = [button for row in keyboard.keyboard for button in row]
    assert "Шаг 1 из 4" in screen
    assert any(button.callback_data == "cascade:add:cancel" for button in buttons)


def test_process_cascade_node_host_rejects_invalid_address_and_stays_on_step(
    setup_cascade,
):
    cascade_module.CASCADE_NODE_DRAFTS[123] = {"name": "Node"}
    message = Mock()
    message.chat.id = 123
    message.message_id = 321
    message.text = "https://not a host"

    cascade_module.process_cascade_node_host(message)

    assert cascade_module.CASCADE_NODE_DRAFTS[123] == {"name": "Node"}
    sent = cascade_module.telegram_bot.send_message.call_args
    assert "корректный IP-адрес" in sent.args[1]
    register_step = cascade_module.telegram_bot.register_next_step_handler_by_chat_id
    register_step.assert_called_once_with(
        123,
        cascade_module.process_cascade_node_host,
    )
    buttons = [button for row in sent.kwargs["reply_markup"].keyboard for button in row]
    assert any(button.callback_data == "cascade:add:cancel" for button in buttons)


def test_format_cascade_location_shows_country_flag():
    assert cascade_module.format_cascade_location("RU-Россия") == "🇷🇺 Россия"


def test_format_cascade_location_shows_turkey_for_bare_code():
    assert cascade_module.format_cascade_location("TR") == "🇹🇷 Турция"


def test_cancel_node_wizard_clears_draft_and_returns_to_nodes(setup_cascade):
    cascade_module.CASCADE_NODE_DRAFTS[123] = {"name": "Draft"}
    cascade_module.INPUT_REQUEST_MSGS[123] = 777
    repository.save_node(
        {
            "id": "existing",
            "name": "Existing",
            "host": "existing.example.net",
            "roles": ["entry"],
        }
    )
    bot = Mock()
    call = Mock()
    call.message.message_id = 322

    cascade_module.cancel_cascade_node_add(bot, 123, call, "cascade:add:cancel")

    assert 123 not in cascade_module.CASCADE_NODE_DRAFTS
    assert 123 not in cascade_module.INPUT_REQUEST_MSGS
    bot.clear_step_handler_by_chat_id.assert_called_once_with(123)
    assert "Добавление узла отменено" in bot.edit_message_text.call_args.args[0]


def test_start_add_cascade_chain_requests_name(setup_cascade):
    bot = Mock()
    call = Mock()
    call.message.message_id = 321

    result = cascade_module.start_add_cascade_chain(bot, 123, call, "cascade:chain:add")

    assert result is not None
    bot.edit_message_text.assert_called_once()
    assert "Шаг 1 из 3" in bot.edit_message_text.call_args.args[0]
    bot.register_next_step_handler.assert_called_once_with(
        call.message, cascade_module.process_cascade_chain_name
    )
    assert cascade_module.INPUT_REQUEST_MSGS[123] == 321


def test_process_cascade_chain_name_saves_draft(setup_cascade):
    repository.save_node(
        {
            "id": "entry-1",
            "name": "Germany",
            "host": "germany.example.net",
            "roles": ["entry"],
        }
    )
    message = Mock()
    message.chat.id = 123
    message.message_id = 456
    message.text = "Germany to USA"

    cascade_module.process_cascade_chain_name(message)

    assert cascade_module.CASCADE_CHAIN_DRAFTS[123] == {"name": "Germany to USA"}
    cascade_module.telegram_bot.send_message.assert_called_once()
    args, kwargs = cascade_module.telegram_bot.send_message.call_args
    assert "Germany to USA" in args[1]
    assert kwargs["parse_mode"] == "HTML"


@pytest.mark.parametrize("name", ["", "x" * 65])
def test_process_cascade_chain_name_rejects_invalid_name(setup_cascade, name):
    message = Mock()
    message.chat.id = 123
    message.message_id = 457
    message.text = name

    cascade_module.process_cascade_chain_name(message)

    assert 123 not in cascade_module.CASCADE_CHAIN_DRAFTS
    cascade_module.telegram_bot.register_next_step_handler_by_chat_id.assert_called_once_with(
        123, cascade_module.process_cascade_chain_name
    )


def test_show_cascade_chains_empty(setup_cascade):
    bot = Mock()
    call = Mock()
    call.message.message_id = 456

    result = cascade_module.show_cascade_chains(bot, 123, call, "cascade:chains")

    assert result is not None
    bot.edit_message_text.assert_called_once()
    args, kwargs = bot.edit_message_text.call_args
    assert "Цепочек пока нет" in args[0]
    assert kwargs["parse_mode"] == "HTML"
    assert kwargs["reply_markup"] is not None


def test_show_cascade_chains_displays_entry_and_exit(setup_cascade):
    repository.save_node(
        {
            "id": "entry-1",
            "name": "Entry Germany",
            "host": "entry.example.net",
            "roles": ["entry"],
        }
    )
    repository.save_node(
        {
            "id": "exit-1",
            "name": "Exit USA",
            "host": "exit.example.net",
            "roles": ["exit"],
        }
    )
    repository.save_chain(
        {
            "id": "chain-1",
            "name": "Germany to USA",
            "node_ids": ["entry-1", "exit-1"],
        }
    )
    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    cascade_module.show_cascade_chains(bot, 123, call, "cascade:chains")

    bot.edit_message_text.assert_called_once()
    args, kwargs = bot.edit_message_text.call_args
    assert "Germany to USA" in args[0]
    assert "Entry Germany" in args[0]
    assert "Exit USA" in args[0]
    assert "chain-1" not in args[0]
    assert kwargs["parse_mode"] == "HTML"
    buttons = [button for row in kwargs["reply_markup"].keyboard for button in row]
    assert not any(
        button.callback_data == "cascade:chain:delete:chain-1" for button in buttons
    )


def test_show_cascade_nodes_displays_newest_first_and_russian_roles(setup_cascade):
    repository.save_node(
        {
            "id": "node-old",
            "name": "Old node",
            "host": "old.example.net",
            "roles": ["entry"],
        }
    )
    repository.save_node(
        {
            "id": "node-new",
            "name": "New node",
            "host": "new.example.net",
            "roles": ["entry", "exit"],
        }
    )
    bot = Mock()
    call = Mock()
    call.message.message_id = 456

    cascade_module.show_cascade_nodes(bot, 123, call, "cascade:nodes")

    screen = bot.edit_message_text.call_args.args[0]
    assert screen.index("New node") < screen.index("Old node")
    assert "Узел: Входящий · Исходящий" in screen
    assert "Узел: Входящий" in screen
    assert "Роли:" not in screen


def test_show_cascade_chains_displays_newest_first_and_orders_buttons(
    setup_cascade,
):
    repository.save_node(
        {
            "id": "entry-1",
            "name": "Entry",
            "host": "entry.example.net",
            "roles": ["entry"],
        }
    )
    repository.save_node(
        {
            "id": "exit-1",
            "name": "Exit",
            "host": "exit.example.net",
            "roles": ["exit"],
        }
    )
    repository.save_chain(
        {
            "id": "chain-old",
            "name": "Old chain",
            "node_ids": ["entry-1", "exit-1"],
        }
    )
    repository.save_chain(
        {
            "id": "chain-new",
            "name": "New chain",
            "node_ids": ["entry-1", "exit-1"],
        }
    )
    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    cascade_module.show_cascade_chains(bot, 123, call, "cascade:chains")

    args, kwargs = bot.edit_message_text.call_args
    screen = args[0]
    assert screen.index("New chain") < screen.index("Old chain")

    keyboard = kwargs["reply_markup"]
    chain_buttons = [
        button
        for row in keyboard.keyboard
        for button in row
        if button.callback_data.startswith("cascade:chain:view:")
    ]
    assert [button.text for button in chain_buttons] == ["New chain", "Old chain"]


def test_cascade_chain_entry_callback_saves_entry_node(setup_cascade):
    repository.save_node(
        {
            "id": "entry-1",
            "name": "Germany",
            "host": "germany.example.net",
            "roles": ["entry"],
        }
    )
    repository.save_node(
        {
            "id": "exit-1",
            "name": "USA",
            "host": "usa.example.net",
            "roles": ["exit"],
        }
    )
    cascade_module.CASCADE_CHAIN_DRAFTS[123] = {"name": "Germany to USA"}
    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    result = cascade_module.handle_cascade_chain_entry_callback(
        bot, 123, call, "cascade:chain:entry:entry-1"
    )

    assert result is not None
    assert cascade_module.CASCADE_CHAIN_DRAFTS[123]["entry_node_id"] == "entry-1"
    bot.edit_message_text.assert_called_once()
    assert "Germany" in bot.edit_message_text.call_args.args[0]


def test_cascade_chain_entry_callback_rejects_missing_draft(setup_cascade):
    result = cascade_module.handle_cascade_chain_entry_callback(
        Mock(), 123, Mock(), "cascade:chain:entry:entry-1"
    )

    assert result is not None
    assert "Черновик цепочки не найден" in result.text


def test_cascade_chain_entry_callback_rejects_node_without_entry_role(
    setup_cascade,
):
    repository.save_node(
        {
            "id": "exit-1",
            "name": "USA",
            "host": "usa.example.net",
            "roles": ["exit"],
        }
    )
    cascade_module.CASCADE_CHAIN_DRAFTS[123] = {"name": "Germany to USA"}

    result = cascade_module.handle_cascade_chain_entry_callback(
        Mock(), 123, Mock(), "cascade:chain:entry:exit-1"
    )

    assert result is not None
    assert "не имеет роли входного узла" in result.text
    assert "entry_node_id" not in cascade_module.CASCADE_CHAIN_DRAFTS[123]


def test_cascade_chain_exit_callback_creates_chain(setup_cascade):
    repository.save_node(
        {
            "id": "entry-1",
            "name": "Germany",
            "host": "germany.example.net",
            "roles": ["entry"],
        }
    )
    repository.save_node(
        {
            "id": "exit-1",
            "name": "USA",
            "host": "usa.example.net",
            "roles": ["exit"],
        }
    )
    cascade_module.CASCADE_CHAIN_DRAFTS[123] = {
        "name": "Germany to USA",
        "entry_node_id": "entry-1",
    }
    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    result = cascade_module.handle_cascade_chain_exit_callback(
        bot, 123, call, "cascade:chain:exit:exit-1"
    )

    registry = repository.load_registry()
    assert result is not None
    assert result.text == "Цепочка создана"
    assert len(registry["chains"]) == 1
    chain = next(iter(registry["chains"].values()))
    assert chain["name"] == "Germany to USA"
    assert chain["node_ids"] == ["entry-1", "exit-1"]
    assert 123 not in cascade_module.CASCADE_CHAIN_DRAFTS
    bot.edit_message_text.assert_called_once()
    screen = bot.edit_message_text.call_args.args[0]
    assert "✅ <b>Цепочка создана</b>" in screen
    assert "Germany to USA" in screen
    assert "Germany" in screen
    assert "USA" in screen


def test_cascade_chain_exit_callback_rejects_missing_draft(setup_cascade):
    result = cascade_module.handle_cascade_chain_exit_callback(
        Mock(), 123, Mock(), "cascade:chain:exit:exit-1"
    )

    assert result is not None
    assert "Черновик цепочки не найден" in result.text


def test_cascade_chain_exit_callback_rejects_node_without_exit_role(
    setup_cascade,
):
    repository.save_node(
        {
            "id": "entry-1",
            "name": "Germany",
            "host": "germany.example.net",
            "roles": ["entry"],
        }
    )
    cascade_module.CASCADE_CHAIN_DRAFTS[123] = {
        "name": "Germany to USA",
        "entry_node_id": "entry-1",
    }

    result = cascade_module.handle_cascade_chain_exit_callback(
        Mock(), 123, Mock(), "cascade:chain:exit:entry-1"
    )

    assert result is not None
    assert "не имеет роли выходного узла" in result.text


def test_cascade_chain_exit_callback_rejects_same_node(setup_cascade):
    repository.save_node(
        {
            "id": "both-1",
            "name": "Dual role",
            "host": "dual.example.net",
            "roles": ["entry", "exit"],
        }
    )
    cascade_module.CASCADE_CHAIN_DRAFTS[123] = {
        "name": "Invalid chain",
        "entry_node_id": "both-1",
    }

    result = cascade_module.handle_cascade_chain_exit_callback(
        Mock(), 123, Mock(), "cascade:chain:exit:both-1"
    )

    assert result is not None
    assert "должны различаться" in result.text
    assert repository.load_registry()["chains"] == {}


def test_cascade_chain_and_node_choice_buttons_are_two_per_row():
    chains = [{"id": f"chain-{index}", "name": f"Chain {index}"} for index in range(5)]
    chain_rows = cascade_module.cascade_chains_kb(chains).keyboard
    chain_button_rows = [
        row
        for row in chain_rows
        if any(button.callback_data.startswith("cascade:chain:view:") for button in row)
    ]
    assert [len(row) for row in chain_button_rows] == [2, 2, 1]

    nodes = [{"id": f"node-{index}", "name": f"Node {index}"} for index in range(5)]
    for keyboard in (
        cascade_module.cascade_chain_entry_kb(nodes),
        cascade_module.cascade_chain_exit_kb(nodes),
    ):
        node_rows = [
            row
            for row in keyboard.keyboard
            if any(
                button.callback_data.startswith(
                    ("cascade:chain:entry:", "cascade:chain:exit:")
                )
                for button in row
            )
        ]
        assert [len(row) for row in node_rows] == [2, 2, 1]


def test_show_cascade_outbounds_lists_orphan_and_offers_delete(
    setup_cascade, monkeypatch
):
    chain_id = "0123456789abcdef0123456789abcdef"
    tag = f"zvertbot-cascade-{chain_id}"
    config = {
        "outbounds": [
            build_cascade_outbound(
                tag=tag,
                **CASCADE_TEST_CONNECTION,
            )
        ],
        "routing": {"rules": []},
    }
    monkeypatch.setattr(
        cascade_module.config_manager, "load_xray_config", lambda: config
    )
    bot, call = Mock(), Mock()
    call.message.message_id = 789

    cascade_module.show_cascade_outbounds(bot, 123, call, "cascade:outbounds")

    screen = bot.edit_message_text.call_args.args[0]
    keyboard = bot.edit_message_text.call_args.kwargs["reply_markup"]
    callbacks = [button.callback_data for row in keyboard.keyboard for button in row]
    assert "не привязан к существующей цепочке" in screen
    assert "192.0.2.10:2097" in screen
    assert f"cascade:outbound:delete:{chain_id}" in callbacks


def test_show_cascade_outbounds_formats_used_node_for_admin(setup_cascade, monkeypatch):
    chain_id = "0123456789abcdef0123456789abcdef"
    tag = f"zvertbot-cascade-{chain_id}"

    repository.save_node(
        {
            "id": "entry-1",
            "name": "Fornex",
            "host": "entry.example.net",
            "location": "RU",
            "roles": ["entry"],
        }
    )
    repository.save_node(
        {
            "id": "exit-1",
            "name": "F3",
            "host": "192.0.2.10",
            "location": "DE",
            "roles": ["exit"],
        }
    )
    repository.save_chain(
        {
            "id": chain_id,
            "name": "Fornex → F3",
            "node_ids": ["entry-1", "exit-1"],
        }
    )

    config = {
        "outbounds": [
            build_cascade_outbound(
                tag=tag,
                **CASCADE_TEST_CONNECTION,
            )
        ],
        "routing": {
            "rules": [
                {
                    "type": "field",
                    "user": ["ZverXF3"],
                    "outboundTag": tag,
                }
            ]
        },
    }
    monkeypatch.setattr(
        cascade_module.config_manager,
        "load_xray_config",
        lambda: config,
    )

    bot, call = Mock(), Mock()
    call.message.message_id = 789

    cascade_module.show_cascade_outbounds(bot, 123, call, "cascade:outbounds")

    screen = bot.edit_message_text.call_args.args[0]
    keyboard = bot.edit_message_text.call_args.kwargs["reply_markup"]
    callbacks = [button.callback_data for row in keyboard.keyboard for button in row]

    assert "F3" in screen
    assert "🇩🇪 Германия" in screen
    assert "192.0.2.10:2097" in screen
    assert "Fornex → F3" in screen
    assert "ZverXF3" in screen
    assert "Удаление недоступно" in screen
    assert "Изменить маршрут" in screen
    assert tag not in screen
    assert f"cascade:outbound:delete:{chain_id}" not in callbacks


def test_request_and_confirm_delete_orphan_outbound(setup_cascade, monkeypatch):
    chain_id = "0123456789abcdef0123456789abcdef"
    tag = f"zvertbot-cascade-{chain_id}"
    config = {
        "outbounds": [
            build_cascade_outbound(
                tag=tag,
                **CASCADE_TEST_CONNECTION,
            )
        ],
        "routing": {"rules": []},
    }
    monkeypatch.setattr(
        cascade_module.config_manager, "load_xray_config", lambda: config
    )
    bot, call = Mock(), Mock()
    call.message.message_id = 789

    cascade_module.request_cascade_outbound_delete(
        bot, 123, call, f"cascade:outbound:delete:{chain_id}"
    )
    confirmation = bot.edit_message_text.call_args.args[0]
    markup = bot.edit_message_text.call_args.kwargs["reply_markup"]
    callbacks = [button.callback_data for row in markup.keyboard for button in row]
    assert "Удаление выходного узла" in confirmation
    assert f"cascade:outbound:delete_confirm:{chain_id}" in callbacks
    assert "cascade:outbounds" in callbacks

    remove = Mock(return_value="/backup/xray.json")
    monkeypatch.setattr(cascade_module, "remove_cascade_outbound", remove)
    show = Mock()
    monkeypatch.setattr(cascade_module, "show_cascade_outbounds", show)
    result = cascade_module.confirm_cascade_outbound_delete(
        bot, 123, call, f"cascade:outbound:delete_confirm:{chain_id}"
    )
    remove.assert_called_once_with(chain_id)
    show.assert_called_once_with(
        bot, 123, call, cascade_module.CASCADE_OUTBOUNDS_CALLBACK
    )
    assert "удалён из Xray" in result.text


def test_show_cascade_chain_displays_details(setup_cascade):
    repository.save_node(
        {
            "id": "entry-1",
            "name": "WAWA",
            "host": "203.0.113.10",
            "location": "USA",
            "roles": ["entry"],
        }
    )
    repository.save_node(
        {
            "id": "exit-1",
            "name": "F3",
            "host": "192.0.2.10",
            "location": "DE",
            "roles": ["exit"],
        }
    )
    repository.save_chain(
        {
            "id": "chain-1",
            "name": "WAWA-DE",
            "node_ids": ["entry-1", "exit-1"],
        }
    )
    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    result = cascade_module.show_cascade_chain(
        bot, 123, call, "cascade:chain:view:chain-1"
    )

    assert result is not None
    text = bot.edit_message_text.call_args.args[0]
    assert "WAWA-DE" in text
    assert "203.0.113.10" in text
    assert "192.0.2.10" in text
    assert "🚦 Состояние каскада" not in text
    assert "⚪ <b>Каскад не задействован</b>" in text
    assert "Черновик" not in text
    assert "chain-1" not in text


def test_show_cascade_chain_rejects_missing_chain(setup_cascade):
    result = cascade_module.show_cascade_chain(
        Mock(), 123, Mock(), "cascade:chain:view:missing"
    )

    assert result is not None
    assert "не найдена" in result.text.lower()


CASCADE_TEST_VLESS_LINK = (
    "vless://22166bf3-bcc1-4b2f-bb47-d1b131921334@exit.example.net:2097"
    "?encryption=none&security=reality&type=tcp&flow=xtls-rprx-vision"
    "&sni=speed.cloudflare.com&fp=chrome&pbk=" + "A" * 43 + "&sid=e7d2a3e7#Test"
)


def _create_test_cascade():
    repository.save_node(
        {
            "id": "entry-1",
            "name": "WAWA",
            "host": "entry.example.net",
            "roles": ["entry"],
        }
    )
    repository.save_node(
        {
            "id": "exit-1",
            "name": "F3",
            "host": "exit.example.net",
            "roles": ["exit"],
        }
    )
    repository.save_chain(
        {
            "id": "chain-1",
            "name": "WAWA-DE",
            "node_ids": ["entry-1", "exit-1"],
        }
    )


def test_show_cascade_chain_has_configure_connection_button(setup_cascade):
    _create_test_cascade()
    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    cascade_module.show_cascade_chain(bot, 123, call, "cascade:chain:view:chain-1")

    text = bot.edit_message_text.call_args.args[0]
    keyboard = bot.edit_message_text.call_args.kwargs["reply_markup"]
    buttons = [button for row in keyboard.keyboard for button in row]

    assert "Исходящее подключение не настроено" in text
    assert "Состояние каскада" not in text
    assert any(button.text == "🔌 Изменить выходной узел" for button in buttons)
    assert any(
        button.callback_data == "cascade:chain:configure:chain-1" for button in buttons
    )


def test_cascade_list_keyboards_do_not_have_refresh_buttons():
    nodes_keyboard = cascade_module.cascade_nodes_kb([])
    chains_keyboard = cascade_module.cascade_chains_kb([])
    buttons = [
        button
        for keyboard in (nodes_keyboard, chains_keyboard)
        for row in keyboard.keyboard
        for button in row
    ]
    assert not any("Обновить" in button.text for button in buttons)


def test_start_configure_cascade_connection_requests_link(setup_cascade):
    _create_test_cascade()
    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    result = cascade_module.start_configure_cascade_connection(
        bot, 123, call, "cascade:chain:configure:chain-1"
    )

    assert result is not None
    assert cascade_module.CASCADE_CONNECTION_DRAFTS[123] == "chain-1"
    prompt = bot.edit_message_text.call_args.args[0]
    assert "Замена исходящего подключения" in prompt
    assert "VLESS Reality TCP" in prompt
    assert "нового выходного узла этой цепочки" in prompt
    assert "автоматически удалено после получения" in prompt
    bot.register_next_step_handler.assert_called_once_with(
        call.message, cascade_module.process_cascade_vless_link
    )


def test_process_cascade_vless_link_saves_credentials_without_leaking_link(
    setup_cascade,
):
    _create_test_cascade()
    cascade_module.CASCADE_CONNECTION_DRAFTS[123] = "chain-1"
    message = Mock()
    message.chat.id = 123
    message.message_id = 456
    message.text = CASCADE_TEST_VLESS_LINK

    cascade_module.process_cascade_vless_link(message)

    saved = credentials.get_cascade_credentials("chain-1")
    assert saved is not None
    assert saved["address"] == "exit.example.net"
    assert saved["port"] == 2097
    assert 123 not in cascade_module.CASCADE_CONNECTION_DRAFTS
    cascade_module.telegram_bot.delete_message.assert_called_once_with(123, 456)

    sent_text = cascade_module.telegram_bot.send_message.call_args.args[1]
    assert "Исходящее подключение сохранено" in sent_text
    assert CASCADE_TEST_VLESS_LINK not in sent_text
    assert "Проверка реальной связи ещё не выполнялась" in sent_text


def test_process_cascade_vless_link_rejects_wrong_exit_host(setup_cascade):
    _create_test_cascade()
    cascade_module.CASCADE_CONNECTION_DRAFTS[123] = "chain-1"
    message = Mock()
    message.chat.id = 123
    message.message_id = 456
    message.text = CASCADE_TEST_VLESS_LINK.replace(
        "exit.example.net", "other.example.net"
    )

    cascade_module.process_cascade_vless_link(message)

    assert credentials.get_cascade_credentials("chain-1") is None
    assert cascade_module.CASCADE_CONNECTION_DRAFTS[123] == "chain-1"
    cascade_module.telegram_bot.register_next_step_handler_by_chat_id.assert_called_once_with(
        123, cascade_module.process_cascade_vless_link
    )
    sent_text = cascade_module.telegram_bot.send_message.call_args.args[1]
    assert "не совпадает" in sent_text


def test_process_cascade_vless_link_rejects_invalid_link(setup_cascade):
    _create_test_cascade()
    cascade_module.CASCADE_CONNECTION_DRAFTS[123] = "chain-1"
    message = Mock()
    message.chat.id = 123
    message.message_id = 456
    message.text = "not-a-vless-link"

    cascade_module.process_cascade_vless_link(message)

    assert credentials.get_cascade_credentials("chain-1") is None
    assert cascade_module.CASCADE_CONNECTION_DRAFTS[123] == "chain-1"
    cascade_module.telegram_bot.register_next_step_handler_by_chat_id.assert_called_once_with(
        123, cascade_module.process_cascade_vless_link
    )


def test_process_cascade_vless_link_cancel_clears_draft_and_returns_to_chain(
    setup_cascade, monkeypatch
):
    _create_test_cascade()
    cascade_module.CASCADE_CONNECTION_DRAFTS[123] = "chain-1"
    cascade_module.INPUT_REQUEST_MSGS[123] = 789
    viewer = Mock()
    monkeypatch.setattr(cascade_module, "show_cascade_chain", viewer)

    message = Mock()
    message.chat.id = 123
    message.message_id = 456
    message.text = "/cancel"

    cascade_module.process_cascade_vless_link(message)

    assert 123 not in cascade_module.CASCADE_CONNECTION_DRAFTS
    assert 123 not in cascade_module.INPUT_REQUEST_MSGS
    assert credentials.get_cascade_credentials("chain-1") is None
    cascade_module.telegram_bot.delete_message.assert_called_once_with(123, 456)
    cascade_module.telegram_bot.clear_step_handler_by_chat_id.assert_called_once_with(
        123
    )
    viewer.assert_called_once()
    assert viewer.call_args.args[1] == 123
    assert viewer.call_args.args[3] == "cascade:chain:view:chain-1"
    cascade_module.telegram_bot.send_message.assert_not_called()


def test_show_cascade_chain_displays_check_button_only_with_credentials(
    setup_cascade,
):
    _create_test_cascade()
    credentials.save_cascade_credentials(
        "chain-1",
        {
            "address": "exit.example.net",
            "port": 2097,
            "uuid": "22166bf3-bcc1-4b2f-bb47-d1b131921334",
            "flow": "xtls-rprx-vision",
            "server_name": "speed.cloudflare.com",
            "public_key": "A" * 43,
            "short_id": "e7d2a3e7",
        },
    )
    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    cascade_module.show_cascade_chain(bot, 123, call, "cascade:chain:view:chain-1")

    keyboard = bot.edit_message_text.call_args.kwargs["reply_markup"]
    buttons = [button for row in keyboard.keyboard for button in row]
    assert any(
        button.callback_data == "cascade:chain:check:chain-1" for button in buttons
    )


def test_check_cascade_chain_connection_saves_success(setup_cascade, monkeypatch):
    _create_test_cascade()
    credentials.save_cascade_credentials(
        "chain-1",
        {
            "address": "exit.example.net",
            "port": 2097,
            "uuid": "22166bf3-bcc1-4b2f-bb47-d1b131921334",
            "flow": "xtls-rprx-vision",
            "server_name": "speed.cloudflare.com",
            "public_key": "A" * 43,
            "short_id": "e7d2a3e7",
        },
    )
    checker = Mock(return_value={"success": True, "message": "Соединение успешно"})
    monkeypatch.setattr(cascade_module, "check_cascade_connection", checker)
    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    result = cascade_module.check_cascade_chain_connection(
        bot, 123, call, "cascade:chain:check:chain-1"
    )

    assert result is not None
    checker.assert_called_once()
    saved = connection_status.get_connection_check("chain-1")
    assert saved["success"] is True
    assert saved["message"] == "Соединение успешно"
    assert saved["checked_at"]
    final_screen = bot.edit_message_text.call_args.args[0]
    assert "🟢" in final_screen
    assert "🟢 <b>HTTPS-запрос выполнен</b>" in final_screen


def test_check_cascade_chain_connection_saves_failure(setup_cascade, monkeypatch):
    _create_test_cascade()
    credentials.save_cascade_credentials(
        "chain-1",
        {
            "address": "exit.example.net",
            "port": 2097,
            "uuid": "22166bf3-bcc1-4b2f-bb47-d1b131921334",
            "flow": "xtls-rprx-vision",
            "server_name": "speed.cloudflare.com",
            "public_key": "A" * 43,
            "short_id": "e7d2a3e7",
        },
    )
    monkeypatch.setattr(
        cascade_module,
        "check_cascade_connection",
        Mock(return_value={"success": False, "message": "Нет связи с выходным узлом"}),
    )
    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    cascade_module.check_cascade_chain_connection(
        bot, 123, call, "cascade:chain:check:chain-1"
    )

    saved = connection_status.get_connection_check("chain-1")
    assert saved["success"] is False
    assert saved["message"] == "Нет связи с выходным узлом"
    final_screen = bot.edit_message_text.call_args.args[0]
    assert "🔴" in final_screen
    assert "🔴 <b>HTTPS-запрос не выполнен</b>" in final_screen


def test_check_cascade_chain_connection_rejects_missing_credentials(
    setup_cascade, monkeypatch
):
    _create_test_cascade()
    checker = Mock()
    monkeypatch.setattr(cascade_module, "check_cascade_connection", checker)

    result = cascade_module.check_cascade_chain_connection(
        Mock(), 123, Mock(), "cascade:chain:check:chain-1"
    )

    assert result.show_alert is True
    assert "настройте" in result.text.lower()
    checker.assert_not_called()


def test_check_cascade_chain_connection_rejects_missing_chain(setup_cascade):
    result = cascade_module.check_cascade_chain_connection(
        Mock(), 123, Mock(), "cascade:chain:check:missing"
    )

    assert result.show_alert is True
    assert "не найдена" in result.text.lower()


def test_show_cascade_chain_hides_apply_button_when_outbound_exists(
    setup_cascade, monkeypatch
):
    _create_test_cascade()
    credentials.save_cascade_credentials(
        "chain-1",
        {
            "address": "exit.example.net",
            "port": 2097,
            "uuid": "22166bf3-bcc1-4b2f-bb47-d1b131921334",
            "flow": "xtls-rprx-vision",
            "server_name": "speed.cloudflare.com",
            "public_key": "A" * 43,
            "short_id": "e7d2a3e7",
        },
    )
    connection_status.save_connection_check(
        "chain-1",
        {
            "checked_at": "2026-12-14T00:00:00+00:00",
            "success": True,
            "message": "Соединение успешно",
        },
    )
    monkeypatch.setattr(
        cascade_module.config_manager,
        "load_xray_config",
        lambda: {
            "outbounds": [
                {
                    "tag": "zvertbot-cascade-chain-1",
                    "protocol": "vless",
                }
            ]
        },
    )
    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    cascade_module.show_cascade_chain(bot, 123, call, "cascade:chain:view:chain-1")

    text = bot.edit_message_text.call_args.args[0]
    keyboard = bot.edit_message_text.call_args.kwargs["reply_markup"]
    buttons = [button for row in keyboard.keyboard for button in row]

    assert "📦 Добавлено в конфигурацию Xray" in text
    assert any(
        button.callback_data == "cascade:chain:apply:chain-1" for button in buttons
    )
    assert any(button.text == "🔄 Обновить исходящее подключение" for button in buttons)


def test_show_cascade_chain_hides_apply_button_when_config_unreadable(
    setup_cascade, monkeypatch
):
    _create_test_cascade()
    credentials.save_cascade_credentials(
        "chain-1",
        {
            "address": "exit.example.net",
            "port": 2097,
            "uuid": "22166bf3-bcc1-4b2f-bb47-d1b131921334",
            "flow": "xtls-rprx-vision",
            "server_name": "speed.cloudflare.com",
            "public_key": "A" * 43,
            "short_id": "e7d2a3e7",
        },
    )
    connection_status.save_connection_check(
        "chain-1",
        {
            "checked_at": "2026-12-14T00:00:00+00:00",
            "success": True,
            "message": "Соединение успешно",
        },
    )

    def broken_load():
        raise OSError("config unavailable")

    monkeypatch.setattr(cascade_module.config_manager, "load_xray_config", broken_load)
    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    cascade_module.show_cascade_chain(bot, 123, call, "cascade:chain:view:chain-1")

    text = bot.edit_message_text.call_args.args[0]
    keyboard = bot.edit_message_text.call_args.kwargs["reply_markup"]
    buttons = [button for row in keyboard.keyboard for button in row]

    assert "Не удалось прочитать конфигурацию Xray" in text
    assert not any(
        button.callback_data == "cascade:chain:apply:chain-1" for button in buttons
    )


def test_show_cascade_chain_shows_apply_button_when_outbound_missing(
    setup_cascade,
):
    _create_test_cascade()
    credentials.save_cascade_credentials(
        "chain-1",
        {
            "address": "exit.example.net",
            "port": 2097,
            "uuid": "22166bf3-bcc1-4b2f-bb47-d1b131921334",
            "flow": "xtls-rprx-vision",
            "server_name": "speed.cloudflare.com",
            "public_key": "A" * 43,
            "short_id": "e7d2a3e7",
        },
    )
    connection_status.save_connection_check(
        "chain-1",
        {
            "checked_at": "2026-12-14T00:00:00+00:00",
            "success": True,
            "message": "Соединение успешно",
        },
    )
    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    cascade_module.show_cascade_chain(bot, 123, call, "cascade:chain:view:chain-1")

    keyboard = bot.edit_message_text.call_args.kwargs["reply_markup"]
    buttons = [button for row in keyboard.keyboard for button in row]

    assert any(
        button.callback_data == "cascade:chain:apply:chain-1" for button in buttons
    )


def _prepare_apply_cascade_test():
    _create_test_cascade()
    credentials.save_cascade_credentials(
        "chain-1",
        {
            "address": "exit.example.net",
            "port": 2097,
            "uuid": "22166bf3-bcc1-4b2f-bb47-d1b131921334",
            "flow": "xtls-rprx-vision",
            "server_name": "speed.cloudflare.com",
            "public_key": "A" * 43,
            "short_id": "e7d2a3e7",
        },
    )
    connection_status.save_connection_check(
        "chain-1",
        {
            "checked_at": "2026-12-14T00:00:00+00:00",
            "success": True,
            "message": "Соединение успешно",
        },
    )


def test_apply_cascade_chain_updates_existing_outbound(setup_cascade, monkeypatch):
    _prepare_apply_cascade_test()
    original_config = {
        "outbounds": [{"tag": "zvertbot-cascade-chain-1", "protocol": "vless"}]
    }
    candidate = {
        "outbounds": [{"tag": "zvertbot-cascade-chain-1", "protocol": "vless"}]
    }
    monkeypatch.setattr(
        cascade_module.config_manager, "load_xray_config", lambda: original_config
    )
    checker = Mock(return_value={"success": True, "message": "Соединение успешно"})
    builder = Mock(return_value=(candidate, "zvertbot-cascade-chain-1"))
    applier = Mock(return_value="/tmp/config.json.bak-test")
    monkeypatch.setattr(cascade_module, "check_cascade_connection", checker)
    monkeypatch.setattr(cascade_module, "build_cascade_replacement_candidate", builder)
    monkeypatch.setattr(cascade_module, "apply_cascade_replacement_candidate", applier)

    bot = Mock()
    call = Mock()
    call.message.message_id = 789
    result = cascade_module.apply_cascade_chain(
        bot, 123, call, "cascade:chain:apply:chain-1"
    )

    assert result.show_alert is False
    checker.assert_called_once()
    builder.assert_called_once_with(
        original_config, credentials.get_cascade_credentials("chain-1"), "chain-1"
    )
    applier.assert_called_once_with(candidate, original_config, "chain-1")
    assert "Исходящее подключение обновлено" in bot.send_message.call_args.args[1]


def test_apply_cascade_chain_stops_when_config_unreadable(setup_cascade, monkeypatch):
    _prepare_apply_cascade_test()

    def broken_load():
        raise OSError("config unavailable")

    monkeypatch.setattr(cascade_module.config_manager, "load_xray_config", broken_load)
    checker = Mock()
    monkeypatch.setattr(cascade_module, "check_cascade_connection", checker)

    result = cascade_module.apply_cascade_chain(
        Mock(), 123, Mock(), "cascade:chain:apply:chain-1"
    )

    assert result.show_alert is True
    assert "прочитать конфигурацию" in result.text.lower()
    checker.assert_not_called()


def test_apply_cascade_chain_rechecks_and_applies_candidate(setup_cascade, monkeypatch):
    _prepare_apply_cascade_test()
    original_config = {"outbounds": []}
    candidate = {"outbounds": [{"tag": "zvertbot-cascade-test"}]}
    checker = Mock(
        return_value={
            "success": True,
            "message": "VLESS Reality работает",
        }
    )
    builder = Mock(return_value=(candidate, "zvertbot-cascade-test"))
    applier = Mock(return_value="/tmp/config.json.bak-test")

    monkeypatch.setattr(
        cascade_module.config_manager,
        "load_xray_config",
        Mock(return_value=original_config),
    )
    monkeypatch.setattr(cascade_module, "check_cascade_connection", checker)
    monkeypatch.setattr(cascade_module, "build_cascade_candidate", builder)
    monkeypatch.setattr(cascade_module, "apply_cascade_candidate", applier)

    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    result = cascade_module.apply_cascade_chain(
        bot, 123, call, "cascade:chain:apply:chain-1"
    )

    assert result.show_alert is False
    checker.assert_called_once()
    builder.assert_called_once_with(
        original_config,
        credentials.get_cascade_credentials("chain-1"),
        "chain-1",
    )
    applier.assert_called_once_with(candidate, original_config)

    saved_check = connection_status.get_connection_check("chain-1")
    assert saved_check["success"] is True
    assert saved_check["message"] == "VLESS Reality работает"

    sent_text = bot.send_message.call_args.args[1]
    assert "Исходящее подключение добавлено" in sent_text
    assert "Статус цепочки: Черновик" in sent_text
    assert "Xray не перезапускался" in sent_text


def test_apply_cascade_chain_does_not_apply_when_recheck_fails(
    setup_cascade, monkeypatch
):
    _prepare_apply_cascade_test()
    checker = Mock(
        return_value={
            "success": False,
            "message": "Выходной узел недоступен",
        }
    )
    builder = Mock()
    applier = Mock()

    monkeypatch.setattr(cascade_module, "check_cascade_connection", checker)
    monkeypatch.setattr(cascade_module, "build_cascade_candidate", builder)
    monkeypatch.setattr(cascade_module, "apply_cascade_candidate", applier)

    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    result = cascade_module.apply_cascade_chain(
        bot, 123, call, "cascade:chain:apply:chain-1"
    )

    assert result.show_alert is True
    assert "повторная проверка не пройдена" in result.text.lower()
    builder.assert_not_called()
    applier.assert_not_called()

    saved_check = connection_status.get_connection_check("chain-1")
    assert saved_check["success"] is False
    assert saved_check["message"] == "Выходной узел недоступен"
    bot.send_message.assert_not_called()


def _prepare_route_ui_test(monkeypatch, route=None):
    chain_id = "a" * 32
    repository.save_node(
        {
            "id": "entry-1",
            "name": "WAWA",
            "host": "203.0.113.10",
            "roles": ["entry"],
        }
    )
    repository.save_node(
        {
            "id": "exit-1",
            "name": "F3",
            "host": "192.0.2.10",
            "roles": ["exit"],
        }
    )
    repository.save_chain(
        {
            "id": chain_id,
            "name": "WAWA-DE",
            "node_ids": ["entry-1", "exit-1"],
        }
    )

    config = {
        "inbounds": [
            {
                "tag": "vless-reality-50837",
                "port": 50837,
                "protocol": "vless",
                "settings": {"clients": [{"id": "uuid-xray", "email": "xray"}]},
            }
        ],
        "outbounds": [
            {"tag": "direct", "protocol": "freedom"},
            {"tag": f"zvertbot-cascade-{chain_id}", "protocol": "vless"},
        ],
        "routing": {"rules": [route] if route else []},
    }
    monkeypatch.setattr(
        cascade_module.config_manager, "load_xray_config", lambda: config
    )
    return chain_id, config


def test_show_cascade_chain_groups_buttons_two_per_row(setup_cascade, monkeypatch):
    _create_test_cascade()
    credentials.save_cascade_credentials(
        "chain-1",
        {
            "address": "exit.example.net",
            "port": 2097,
            "uuid": "22166bf3-bcc1-4b2f-bb47-d1b131921334",
            "flow": "xtls-rprx-vision",
            "server_name": "speed.cloudflare.com",
            "public_key": "A" * 43,
            "short_id": "e7d2a3e7",
        },
    )
    connection_status.save_connection_check(
        "chain-1",
        {
            "checked_at": "2026-12-14T00:00:00+00:00",
            "success": True,
            "message": "Соединение успешно",
        },
    )

    monkeypatch.setattr(
        cascade_module.config_manager,
        "load_xray_config",
        lambda: {
            "outbounds": [
                {
                    "tag": "zvertbot-cascade-chain-1",
                    "protocol": "vless",
                }
            ],
            "routing": {"rules": []},
        },
    )
    monkeypatch.setattr(
        cascade_module,
        "discover_cascade_clients",
        lambda config: [
            {"name": "client-one"},
            {"name": "client-two"},
            {"name": "client-three"},
        ],
    )
    monkeypatch.setattr(
        cascade_module,
        "build_client_route_candidate",
        lambda config, chain_id, name, enabled: (None, None, False),
    )
    monkeypatch.setattr(
        cascade_module, "_cascade_chain_delete_block_reason", lambda chain_id: None
    )

    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    cascade_module.show_cascade_chain(bot, 123, call, "cascade:chain:view:chain-1")

    keyboard = bot.edit_message_text.call_args.kwargs["reply_markup"]
    rows = keyboard.keyboard

    route_rows = rows[:2]
    action_rows = rows[2:4]
    configure_back_row = rows[4]

    assert [len(row) for row in route_rows] == [2, 1]
    assert all(
        button.callback_data.startswith(("cascade:route:on:", "cascade:route:off:"))
        for row in route_rows
        for button in row
    )

    assert [len(row) for row in action_rows] == [2, 2]
    assert [button.text for row in action_rows for button in row] == [
        "🗑 Удалить цепочку",
        "🔎 Проверить связь",
        "🔄 Обновить исходящее подключение",
        "🗑 Удалить исходящий узел",
    ]

    assert len(configure_back_row) == 2
    assert [button.callback_data for button in configure_back_row] == [
        "cascade:chain:configure:chain-1",
        cascade_module.CASCADE_CHAINS_CALLBACK,
    ]


def test_show_cascade_chain_displays_existing_client_route(setup_cascade, monkeypatch):
    chain_id = "a" * 32
    route = {
        "type": "field",
        "inboundTag": ["vless-reality-50837"],
        "user": ["xray"],
        "outboundTag": f"zvertbot-cascade-{chain_id}",
    }
    chain_id, _ = _prepare_route_ui_test(monkeypatch, route)

    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    cascade_module.show_cascade_chain(bot, 123, call, f"cascade:chain:view:{chain_id}")

    screen = bot.edit_message_text.call_args.args[0]
    keyboard = bot.edit_message_text.call_args.kwargs["reply_markup"]
    buttons = [button for row in keyboard.keyboard for button in row]

    assert "xray" in screen
    assert "xray</code> → F3" in screen
    assert "Правило #" not in screen
    assert "Правило #" not in screen
    assert any("WAWA" in button.text for button in buttons)
    assert any(
        button.callback_data.startswith("cascade:route:off:") for button in buttons
    )


def test_show_cascade_chain_offers_enable_for_client_without_route(
    setup_cascade, monkeypatch
):
    chain_id, _ = _prepare_route_ui_test(monkeypatch)
    monkeypatch.setattr(
        cascade_module,
        "get_connection_check",
        lambda chain_id: {"success": True},
    )

    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    cascade_module.show_cascade_chain(bot, 123, call, f"cascade:chain:view:{chain_id}")

    screen = bot.edit_message_text.call_args.args[0]
    keyboard = bot.edit_message_text.call_args.kwargs["reply_markup"]
    buttons = [button for row in keyboard.keyboard for button in row]

    assert "xray</code> → WAWA (без каскада)" in screen
    assert any("F3" in button.text for button in buttons)


def test_show_cascade_chain_does_not_offer_toggle_for_conflicting_route(
    setup_cascade, monkeypatch
):
    route = {
        "type": "field",
        "inboundTag": ["vless-reality-50837"],
        "user": ["xray"],
        "outboundTag": "direct",
    }
    chain_id, _ = _prepare_route_ui_test(monkeypatch, route)

    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    cascade_module.show_cascade_chain(bot, 123, call, f"cascade:chain:view:{chain_id}")

    screen = bot.edit_message_text.call_args.args[0]
    keyboard = bot.edit_message_text.call_args.kwargs["reply_markup"]
    buttons = [button for row in keyboard.keyboard for button in row]

    assert "другое или более широкое правило" in screen
    assert not any("xray" in button.text for button in buttons)


def test_cascade_route_callback_enables_de(setup_cascade, monkeypatch):
    chain_id, config = _prepare_route_ui_test(monkeypatch)
    monkeypatch.setattr(
        cascade_module,
        "get_connection_check",
        lambda chain_id: {"success": True},
    )
    config = {
        "inbounds": [
            {
                "tag": "vless-reality-50837",
                "protocol": "vless",
                "port": 50837,
                "settings": {"clients": [{"id": "uuid-xray", "email": "xray"}]},
            }
        ],
        "outbounds": [{"tag": f"zvertbot-cascade-{chain_id}", "protocol": "vless"}],
        "routing": {"rules": []},
    }
    monkeypatch.setattr(
        cascade_module.config_manager, "load_xray_config", lambda: config
    )
    applier = Mock(return_value={"message": "Маршрут переключён на F3"})
    monkeypatch.setattr(cascade_module, "apply_client_cascade_route", applier)
    viewer = Mock()
    monkeypatch.setattr(cascade_module, "show_cascade_chain", viewer)

    digest = hashlib.sha256("xray".encode("utf-8")).hexdigest()[:12]
    result = cascade_module.handle_cascade_route_callback(
        Mock(),
        123,
        Mock(),
        f"{cascade_module.CASCADE_ROUTE_ON_CALLBACK_PREFIX}{chain_id}:{digest}",
    )

    assert result.show_alert is False
    applier.assert_called_once_with(chain_id, "xray", enabled=True)
    viewer.assert_called_once()


@pytest.mark.parametrize("check_result", [None, {"success": False}])
def test_cascade_route_callback_rejects_enable_without_successful_check(
    setup_cascade,
    monkeypatch,
    check_result,
):
    chain_id, config = _prepare_route_ui_test(monkeypatch)
    config = {
        "inbounds": [
            {
                "tag": "vless-reality-50837",
                "protocol": "vless",
                "port": 50837,
                "settings": {"clients": [{"id": "uuid-xray", "email": "xray"}]},
            }
        ],
        "outbounds": [{"tag": f"zvertbot-cascade-{chain_id}", "protocol": "vless"}],
        "routing": {"rules": []},
    }
    monkeypatch.setattr(
        cascade_module.config_manager, "load_xray_config", lambda: config
    )
    monkeypatch.setattr(
        cascade_module,
        "get_connection_check",
        lambda chain_id: check_result,
    )
    applier = Mock()
    monkeypatch.setattr(cascade_module, "apply_client_cascade_route", applier)

    digest = hashlib.sha256("xray".encode("utf-8")).hexdigest()[:12]
    result = cascade_module.handle_cascade_route_callback(
        Mock(),
        123,
        Mock(),
        f"{cascade_module.CASCADE_ROUTE_ON_CALLBACK_PREFIX}{chain_id}:{digest}",
    )

    assert result.show_alert is True
    assert "успешную проверку связи" in result.text
    applier.assert_not_called()


def test_cascade_route_callback_disables_de(setup_cascade, monkeypatch):
    chain_id, config = _prepare_route_ui_test(monkeypatch)
    config = {
        "inbounds": [
            {
                "tag": "vless-reality-50837",
                "protocol": "vless",
                "port": 50837,
                "settings": {"clients": [{"id": "uuid-xray", "email": "xray"}]},
            }
        ],
        "outbounds": [{"tag": f"zvertbot-cascade-{chain_id}", "protocol": "vless"}],
        "routing": {"rules": []},
    }
    monkeypatch.setattr(
        cascade_module.config_manager, "load_xray_config", lambda: config
    )
    applier = Mock(return_value={"message": "Маршрут переключён на WAWA"})
    monkeypatch.setattr(cascade_module, "apply_client_cascade_route", applier)
    monkeypatch.setattr(cascade_module, "show_cascade_chain", Mock())

    digest = hashlib.sha256("xray".encode("utf-8")).hexdigest()[:12]
    result = cascade_module.handle_cascade_route_callback(
        Mock(),
        123,
        Mock(),
        f"{cascade_module.CASCADE_ROUTE_OFF_CALLBACK_PREFIX}{chain_id}:{digest}",
    )

    assert result.show_alert is False
    applier.assert_called_once_with(chain_id, "xray", enabled=False)


def test_cascade_route_callback_rejects_non_admin(setup_cascade, monkeypatch):
    monkeypatch.setattr(cascade_module, "is_admin", lambda cid: False)
    applier = Mock()
    monkeypatch.setattr(cascade_module, "apply_client_cascade_route", applier)

    result = cascade_module.handle_cascade_route_callback(
        Mock(),
        123,
        Mock(),
        f"{cascade_module.CASCADE_ROUTE_ON_CALLBACK_PREFIX}{'a' * 32}:123456789012",
    )

    assert result.show_alert is True
    assert "прав" in result.text.lower()
    applier.assert_not_called()


def test_cascade_route_callback_rejects_unknown_chain(setup_cascade, monkeypatch):
    applier = Mock()
    monkeypatch.setattr(cascade_module, "apply_client_cascade_route", applier)

    result = cascade_module.handle_cascade_route_callback(
        Mock(),
        123,
        Mock(),
        f"{cascade_module.CASCADE_ROUTE_ON_CALLBACK_PREFIX}{'a' * 32}:123456789012",
    )

    assert result.show_alert is True
    assert "цепочка не найдена" in result.text.lower()
    applier.assert_not_called()


def test_routing_policy_screen_shows_global_rules_and_apply_button(
    setup_cascade, monkeypatch
):
    desired = dict(cascade_module.RULE_DEFAULTS)
    applied = {key: False for key in desired}
    monkeypatch.setattr(
        cascade_module,
        "load_routing_policy",
        lambda: {"desired": desired, "applied": applied},
    )
    bot = Mock()
    call = Mock()
    call.message.message_id = 456

    cascade_module.show_routing_policy(bot, 123, call, "cascade:policy")

    args, kwargs = bot.edit_message_text.call_args
    assert "Общая политика маршрутизации" in args[0]
    assert "Частные IP" in args[0]
    keyboard = kwargs["reply_markup"]
    callbacks = [button.callback_data for row in keyboard.keyboard for button in row]
    assert "cascade:policy:apply" in callbacks
    assert sum(item.startswith("cascade:policy:toggle:") for item in callbacks) == 5


def test_routing_policy_toggle_changes_desired_value(setup_cascade, monkeypatch):
    desired = dict(cascade_module.RULE_DEFAULTS)
    monkeypatch.setattr(
        cascade_module,
        "load_routing_policy",
        lambda: {"desired": desired, "applied": dict(desired)},
    )
    saved = []
    monkeypatch.setattr(
        cascade_module,
        "set_desired_rule",
        lambda key, enabled: saved.append((key, enabled)),
    )
    monkeypatch.setattr(
        cascade_module,
        "show_routing_policy",
        lambda *args, **kwargs: "shown",
    )

    result = cascade_module.handle_routing_policy_toggle(
        Mock(), 123, Mock(), "cascade:policy:toggle:private_ip_block"
    )

    assert saved == [("private_ip_block", True)]
    assert result == "shown"


def test_routing_policy_apply_calls_transactional_applier(setup_cascade, monkeypatch):
    monkeypatch.setattr(
        cascade_module,
        "apply_routing_policy",
        lambda: {"message": "Политика применена"},
    )
    shown = []
    monkeypatch.setattr(
        cascade_module,
        "show_routing_policy",
        lambda *args, **kwargs: shown.append(kwargs.get("notice")),
    )

    cascade_module.handle_routing_policy_apply(
        Mock(), 123, Mock(), "cascade:policy:apply"
    )

    assert shown == ["Политика применена"]


def test_delete_node_rejects_node_used_by_chain(setup_cascade):
    _create_test_cascade()
    result = cascade_module.request_cascade_node_delete(
        Mock(), 123, Mock(), "cascade:node:delete:entry-1"
    )
    assert result.show_alert is True
    assert "используется цепочкой" in result.text
    assert "entry-1" in repository.load_registry()["nodes"]


def test_confirm_delete_unused_node(setup_cascade):
    repository.save_node({"id": "free", "name": "Free", "host": "free.example.net"})
    bot = Mock()
    call = Mock()
    call.message.message_id = 789
    result = cascade_module.confirm_cascade_node_delete(
        bot, 123, call, "cascade:node:delete_confirm:free"
    )
    assert result.text == "Узел удалён"
    assert "free" not in repository.load_registry()["nodes"]


def test_confirm_delete_chain_cleans_related_data(setup_cascade):
    _create_test_cascade()
    credentials.save_cascade_credentials(
        "chain-1", cascade_module.parse_vless_reality_link(CASCADE_TEST_VLESS_LINK)
    )
    connection_status.save_connection_check(
        "chain-1",
        {"checked_at": "2026-12-14T20:00:00Z", "success": True, "message": "OK"},
    )
    bot = Mock()
    call = Mock()
    call.message.message_id = 789
    result = cascade_module.confirm_cascade_chain_delete(
        bot, 123, call, "cascade:chain:delete_confirm:chain-1"
    )
    assert result.text == "Цепочка удалена"
    assert "chain-1" not in repository.load_registry()["chains"]
    assert credentials.get_cascade_credentials("chain-1") is None
    assert connection_status.get_connection_check("chain-1") is None


def test_delete_chain_is_blocked_when_xray_outbound_exists(setup_cascade, monkeypatch):
    _create_test_cascade()
    monkeypatch.setattr(
        cascade_module.config_manager,
        "load_xray_config",
        lambda: {"outbounds": [{"tag": "zvertbot-cascade-chain-1"}]},
    )
    result = cascade_module.request_cascade_chain_delete(
        Mock(), 123, Mock(), "cascade:chain:delete:chain-1"
    )
    assert result.show_alert is True
    assert "Outbound" in result.text
    assert "chain-1" in repository.load_registry()["chains"]


def test_delete_chain_restores_data_if_registry_delete_fails(
    setup_cascade, monkeypatch
):
    _create_test_cascade()
    original = cascade_module.parse_vless_reality_link(CASCADE_TEST_VLESS_LINK)
    credentials.save_cascade_credentials("chain-1", original)
    check = {"checked_at": "2026-12-14T20:00:00Z", "success": True, "message": "OK"}
    connection_status.save_connection_check("chain-1", check)

    def fail_delete(_chain_id):
        raise RuntimeError("simulated failure")

    monkeypatch.setattr(cascade_module, "delete_chain", fail_delete)
    result = cascade_module.confirm_cascade_chain_delete(
        Mock(), 123, Mock(), "cascade:chain:delete_confirm:chain-1"
    )
    assert result.show_alert is True
    assert repository.load_registry()["chains"]["chain-1"]["name"] == "WAWA-DE"
    assert credentials.get_cascade_credentials("chain-1") == original
    assert connection_status.get_connection_check("chain-1") == check


def test_chain_view_offers_delete_for_installed_unused_outbound(setup_cascade):
    chain_id = "0123456789abcdef0123456789abcdef"
    repository.save_node(
        {
            "id": "entry",
            "name": "Entry",
            "host": "entry.example.net",
            "roles": ["entry"],
        }
    )
    repository.save_node(
        {"id": "exit", "name": "Exit", "host": "exit.example.net", "roles": ["exit"]}
    )
    repository.save_chain(
        {"id": chain_id, "name": "Test chain", "node_ids": ["entry", "exit"]}
    )
    tag = f"zvertbot-cascade-{chain_id}"
    config = {
        "inbounds": [
            {
                "tag": "vless-in",
                "protocol": "vless",
                "port": 2097,
                "settings": {"clients": []},
            }
        ],
        "outbounds": [
            {
                "tag": tag,
                "protocol": "vless",
                "settings": {"vnext": [{"address": "exit.example.net", "port": 2097}]},
            }
        ],
        "routing": {"rules": []},
    }
    patcher = pytest.MonkeyPatch()
    patcher.setattr(cascade_module.config_manager, "load_xray_config", lambda: config)
    try:
        bot, call = Mock(), Mock()
        call.message.message_id = 456
        cascade_module.show_cascade_chain(
            bot, 123, call, f"cascade:chain:view:{chain_id}"
        )
        markup = bot.edit_message_text.call_args.kwargs["reply_markup"]
        callbacks = [button.callback_data for row in markup.keyboard for button in row]
        assert f"cascade:outbound:delete:{chain_id}" in callbacks
    finally:
        patcher.undo()
