import hashlib
from html.parser import HTMLParser
from threading import Barrier, Event, Thread
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import handlers.admin.cascade as cascade_module
import handlers.admin.xray_routing as xray_routing_module
from services.cascade import connection_status, credentials, repository
from services.cascade.config_builder import build_cascade_outbound
from utils.admin_drafts import admin_draft_lock
from utils.ttl_dict import TTLDict

CASCADE_TEST_CONNECTION = {
    "address": "192.0.2.10",
    "port": 2097,
    "uuid": "11111111-1111-4111-8111-111111111111",
    "flow": "xtls-rprx-vision",
    "server_name": "speed.cloudflare.com",
    "public_key": "Xm3kOItCRU6rvXVyMJnNW62NULnT1XFpJtYw7b8pzhc",
    "short_id": "e7d2a3e7a69d4cf0",
}



class _CodeElementText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_code = False
        self.values = []

    def handle_starttag(self, tag, attrs):
        if tag == "code":
            self.in_code = True

    def handle_endtag(self, tag):
        if tag == "code":
            self.in_code = False

    def handle_data(self, data):
        if self.in_code:
            self.values.append(data)


@pytest.fixture
def setup_cascade(tmp_path, monkeypatch):
    monkeypatch.setattr(repository, "CASCADE_REGISTRY", tmp_path / "registry.json")
@pytest.fixture(autouse=True)
def allow_legacy_admin_actor_checks(monkeypatch):
    monkeypatch.setattr(
        cascade_module,
        "is_admin_actor",
        lambda chat_id, user_id, bot: cascade_module.is_admin(chat_id),
    )


    monkeypatch.setattr(
        credentials, "CASCADE_CREDENTIALS", tmp_path / "credentials.json"
    )
    monkeypatch.setattr(
        connection_status,
        "CASCADE_CONNECTION_STATUS",
        tmp_path / "connection_status.json",
    )
    monkeypatch.setattr(cascade_module, "is_admin", lambda cid: True)
    monkeypatch.setattr(xray_routing_module, "is_admin", lambda cid: True)
    monkeypatch.setattr(
        cascade_module.config_manager,
        "load_xray_config",
        lambda: {"outbounds": []},
    )
    monkeypatch.setattr(cascade_module, "telegram_bot", Mock())
    cascade_module.CASCADE_NODE_DRAFTS.clear()
    cascade_module.CASCADE_CHAIN_DRAFTS.clear()
    cascade_module.CASCADE_CONNECTION_DRAFTS.clear()
    cascade_module.INPUT_REQUEST_MSGS.pop(123, None)
    yield
    cascade_module.CASCADE_NODE_DRAFTS.clear()
    cascade_module.CASCADE_CHAIN_DRAFTS.clear()
    cascade_module.CASCADE_CONNECTION_DRAFTS.clear()
    cascade_module.INPUT_REQUEST_MSGS.pop(123, None)


def test_connection_input_draft_rejects_a_different_admin(setup_cascade, monkeypatch):
    cid = 123
    draft = {"owner_id": 111, "chain_id": "chain-1"}
    cascade_module.CASCADE_CONNECTION_DRAFTS[cid] = draft
    message = SimpleNamespace(
        chat=SimpleNamespace(id=cid),
        from_user=SimpleNamespace(id=222),
        message_id=456,
        text="vless://must-not-be-processed",
    )
    safe_delete = Mock()
    parse_link = Mock()
    monkeypatch.setattr(cascade_module, "safe_delete", safe_delete)
    monkeypatch.setattr(cascade_module, "parse_vless_reality_link", parse_link)

    cascade_module.process_cascade_vless_link(message)

    assert cascade_module.CASCADE_CONNECTION_DRAFTS[cid] is draft
    safe_delete.assert_called_once_with(
        cascade_module.telegram_bot, cid, message.message_id
    )
    parse_link.assert_not_called()
    cascade_module.telegram_bot.register_next_step_handler_by_chat_id.assert_called_once_with(
        cid, cascade_module.process_cascade_vless_link
    )
    assert "другой администратор" in (
        cascade_module.telegram_bot.send_message.call_args.args[1]
    )


def test_connection_setup_cannot_overwrite_another_admins_draft(setup_cascade):
    _create_test_cascade()
    cid = 123
    draft = {"owner_id": 111, "chain_id": "chain-1"}
    cascade_module.CASCADE_CONNECTION_DRAFTS[cid] = draft
    call = SimpleNamespace(
        from_user=SimpleNamespace(id=222),
        message=SimpleNamespace(message_id=789),
    )
    bot = Mock()

    result = cascade_module.start_configure_cascade_connection(
        bot, cid, call, "cascade:chain:configure:chain-1"
    )

    assert result.show_alert is True
    assert cascade_module.CASCADE_CONNECTION_DRAFTS[cid] is draft
    bot.edit_message_text.assert_not_called()
    bot.register_next_step_handler.assert_not_called()


def test_connection_cancel_cannot_clear_another_admins_draft(setup_cascade):
    cid = 123
    draft = {"owner_id": 111, "chain_id": "chain-1"}
    cascade_module.CASCADE_CONNECTION_DRAFTS[cid] = draft
    bot = Mock()
    call = SimpleNamespace(
        from_user=SimpleNamespace(id=222),
        message=SimpleNamespace(message_id=789),
    )

    result = cascade_module.cancel_cascade_connection(
        bot, cid, call, "cascade:connection:cancel"
    )

    assert result.show_alert is True
    assert cascade_module.CASCADE_CONNECTION_DRAFTS[cid] is draft
    bot.clear_step_handler_by_chat_id.assert_not_called()


def test_stale_connection_cancel_button_cannot_clear_a_new_input_handler(
    setup_cascade
):
    from core.state import INPUT_REQUEST_MSGS

    cid = 123
    cascade_module.CASCADE_CONNECTION_DRAFTS[cid] = {
        "owner_id": 111,
        "chain_id": "chain-1",
    }
    INPUT_REQUEST_MSGS[cid] = 999
    call = SimpleNamespace(
        from_user=SimpleNamespace(id=111),
        message=SimpleNamespace(message_id=789),
    )
    bot = Mock()

    result = cascade_module.cancel_cascade_connection(
        bot, cid, call, "cascade:connection:cancel"
    )

    assert result.show_alert is True
    assert "устарела" in result.text
    assert cascade_module.CASCADE_CONNECTION_DRAFTS[cid]["chain_id"] == "chain-1"
    assert INPUT_REQUEST_MSGS[cid] == 999
    bot.clear_step_handler_by_chat_id.assert_not_called()


def test_expired_connection_cancel_clears_stale_prompt(setup_cascade, monkeypatch):
    from core.state import INPUT_REQUEST_MSGS

    now = [0.0]
    drafts = TTLDict(ttl=10, clock=lambda: now[0])
    drafts[123] = {"owner_id": 111, "chain_id": "chain-1"}
    monkeypatch.setattr(cascade_module, "CASCADE_CONNECTION_DRAFTS", drafts)
    INPUT_REQUEST_MSGS[123] = 789
    call = SimpleNamespace(
        from_user=SimpleNamespace(id=111),
        message=SimpleNamespace(message_id=789),
    )
    bot = Mock()
    now[0] = 10.0

    try:
        result = cascade_module.cancel_cascade_connection(
            bot, 123, call, "cascade:connection:cancel"
        )

        assert result.show_alert is True
        assert "истекла" in result.text
        assert 123 not in drafts
        assert 123 not in INPUT_REQUEST_MSGS
        bot.clear_step_handler_by_chat_id.assert_called_once_with(123)
    finally:
        INPUT_REQUEST_MSGS.pop(123, None)


def test_expired_connection_draft_clears_stale_prompt_and_rejects_input(
    setup_cascade, monkeypatch
):
    from core.state import INPUT_REQUEST_MSGS

    now = [0.0]
    drafts = TTLDict(ttl=10, clock=lambda: now[0])
    drafts[123] = {"owner_id": 111, "chain_id": "chain-1"}
    monkeypatch.setattr(cascade_module, "CASCADE_CONNECTION_DRAFTS", drafts)
    INPUT_REQUEST_MSGS[123] = 789
    message = SimpleNamespace(
        chat=SimpleNamespace(id=123),
        from_user=SimpleNamespace(id=111),
        message_id=456,
        text="vless://expired",
    )
    safe_delete = Mock()
    apply_update = Mock()
    monkeypatch.setattr(cascade_module, "safe_delete", safe_delete)
    monkeypatch.setattr(cascade_module, "apply_cascade_connection_update", apply_update)
    now[0] = 10.0

    try:
        cascade_module.process_cascade_vless_link(message)

        assert 123 not in drafts
        assert 123 not in INPUT_REQUEST_MSGS
        safe_delete.assert_not_called()
        apply_update.assert_not_called()
        assert "истекла" in cascade_module.telegram_bot.send_message.call_args.args[1]
    finally:
        INPUT_REQUEST_MSGS.pop(123, None)


def test_foreign_admin_cannot_consume_node_name_input(setup_cascade, monkeypatch):
    cid = 123
    draft = {
        "owner_id": 111,
        "stage": "name",
        "prompt_message_id": 321,
    }
    cascade_module.CASCADE_NODE_DRAFTS[cid] = draft
    safe_delete = Mock()
    monkeypatch.setattr(cascade_module, "safe_delete", safe_delete)
    message = Mock()
    message.chat.id = cid
    message.from_user.id = 222
    message.message_id = 500
    message.text = "Hijacked node name"

    cascade_module.process_cascade_node_name(message)

    assert cascade_module.CASCADE_NODE_DRAFTS[cid] is draft
    assert "name" not in draft
    safe_delete.assert_called_once_with(
        cascade_module.telegram_bot, cid, message.message_id
    )
    assert "только администратору" in (
        cascade_module.telegram_bot.send_message.call_args.args[1]
    )
    cascade_module.telegram_bot.register_next_step_handler_by_chat_id.assert_called_once_with(
        cid, cascade_module.process_cascade_node_name
    )


def test_expired_node_draft_rejects_text_without_rearming(setup_cascade, monkeypatch):
    now = [100.0]
    store = cascade_module.TTLDict(ttl=1, clock=lambda: now[0])
    store[123] = {"owner_id": 123, "stage": "host"}
    monkeypatch.setattr(cascade_module, "CASCADE_NODE_DRAFTS", store)
    monkeypatch.setattr(cascade_module, "safe_delete", Mock())
    now[0] = 102.0
    message = Mock()
    message.chat.id = 123
    message.from_user.id = 123
    message.message_id = 501
    message.text = "node.example.net"

    cascade_module.process_cascade_node_host(message)

    assert "истёк" in cascade_module.telegram_bot.send_message.call_args.args[1]
    cascade_module.telegram_bot.register_next_step_handler_by_chat_id.assert_not_called()


def test_connection_start_cannot_overwrite_another_admin_node_draft(
    setup_cascade, monkeypatch
):
    cascade_module.CASCADE_NODE_DRAFTS[123] = {
        "owner_id": 111,
        "stage": "name",
    }
    monkeypatch.setattr(
        cascade_module,
        "load_registry",
        lambda: {
            "nodes": {
                "entry-1": {"id": "entry-1", "name": "Entry", "roles": ["entry"]},
                "exit-1": {"id": "exit-1", "name": "Exit", "roles": ["exit"]},
            },
            "chains": {
                "chain-1": {
                    "id": "chain-1",
                    "node_ids": ["entry-1", "exit-1"],
                }
            },
        },
    )
    bot = Mock()
    call = Mock()
    call.from_user.id = 222

    response = cascade_module.start_configure_cascade_connection(
        bot,
        123,
        call,
        f"{cascade_module.CASCADE_CHAIN_CONFIGURE_CALLBACK_PREFIX}chain-1",
    )

    assert response.show_alert is True
    assert "добавление сервера" in response.text
    assert 123 not in cascade_module.CASCADE_CONNECTION_DRAFTS
    assert cascade_module.CASCADE_NODE_DRAFTS[123]["owner_id"] == 111


def test_start_node_does_not_overwrite_another_admin_chain_draft(setup_cascade):
    cascade_module.CASCADE_CHAIN_DRAFTS[123] = {
        "owner_id": 111,
        "stage": "name",
    }
    bot = Mock()
    call = Mock()
    call.from_user.id = 222
    call.message.message_id = 320

    response = cascade_module.start_add_cascade_node(
        bot, 123, call, "cascade:add"
    )

    assert response.show_alert is True
    assert "создание каскада" in response.text
    assert cascade_module.CASCADE_CHAIN_DRAFTS[123]["owner_id"] == 111
    bot.register_next_step_handler.assert_not_called()


def test_process_cascade_node_name_asks_role_before_host(setup_cascade, monkeypatch):
    monkeypatch.setattr(cascade_module, "safe_delete", lambda *args: None)
    message = Mock()
    message.chat.id = 123
    message.message_id = 321
    message.text = "New node"
    cascade_module.CASCADE_NODE_DRAFTS[123] = {
        "owner_id": 123,
        "stage": "name",
    }

    cascade_module.process_cascade_node_name(message)

    prompt = cascade_module.telegram_bot.send_message.call_args.args[1]
    markup = cascade_module.telegram_bot.send_message.call_args.kwargs["reply_markup"]
    buttons = [button for row in markup.keyboard for button in row]
    assert "Шаг 2 из 4" in prompt
    assert "выберите роль" in prompt
    assert any(button.callback_data == "cascade:role:entry" for button in buttons)
    cascade_module.telegram_bot.register_next_step_handler_by_chat_id.assert_not_called()


@pytest.mark.parametrize(
    ("role", "expected_roles"),
    [
        ("entry", ["entry"]),
        ("exit", ["exit"]),
        ("both", ["entry", "exit"]),
    ],
)
def test_role_callback_is_selected_before_address(setup_cascade, role, expected_roles):
    cid = 123
    cascade_module.CASCADE_NODE_DRAFTS[cid] = {
        "owner_id": cid,
        "stage": "role",
        "name": "Test node",
    }
    bot = Mock()
    call = Mock()
    call.message.message_id = 456

    cascade_module.handle_cascade_role_callback(bot, cid, call, f"cascade:role:{role}")

    assert repository.load_registry()["nodes"] == {}
    assert cascade_module.CASCADE_NODE_DRAFTS[cid]["roles"] == expected_roles
    prompt = cascade_module.telegram_bot.send_message.call_args.args[1]
    assert "Шаг 3 из 4" in prompt
    assert "Введите IPv4/IPv6-адрес" in prompt
    cascade_module.telegram_bot.register_next_step_handler_by_chat_id.assert_called_once_with(
        cid, cascade_module.process_cascade_node_host
    )



def test_foreign_admin_cannot_change_node_role(setup_cascade):
    cascade_module.CASCADE_NODE_DRAFTS[123] = {
        "owner_id": 111,
        "stage": "role",
        "name": "Protected node",
    }
    call = Mock()
    call.from_user.id = 222
    call.message.message_id = 456

    response = cascade_module.handle_cascade_role_callback(
        Mock(), 123, call, "cascade:role:entry"
    )

    assert response.show_alert is True
    assert "другому администратору" in response.text
    assert "roles" not in cascade_module.CASCADE_NODE_DRAFTS[123]


def test_foreign_admin_cannot_cancel_node_draft(setup_cascade):
    cascade_module.CASCADE_NODE_DRAFTS[123] = {
        "owner_id": 111,
        "stage": "name",
        "prompt_message_id": 777,
        "name": "Protected node",
    }
    call = Mock()
    call.from_user.id = 222
    call.message.message_id = 777

    response = cascade_module.cancel_cascade_node_add(
        Mock(), 123, call, "cascade:add:cancel"
    )

    assert response.show_alert is True
    assert cascade_module.CASCADE_NODE_DRAFTS[123]["name"] == "Protected node"


def test_show_node_list_clears_active_node_input_draft(setup_cascade):
    cascade_module.CASCADE_NODE_DRAFTS[123] = {
        "owner_id": 123,
        "stage": "host",
        "prompt_message_id": 778,
    }
    cascade_module.INPUT_REQUEST_MSGS[123] = 778
    bot = Mock()
    call = Mock()
    call.message.message_id = 778

    cascade_module.show_cascade_nodes(bot, 123, call, "cascade:nodes")

    assert 123 not in cascade_module.CASCADE_NODE_DRAFTS
    assert 123 not in cascade_module.INPUT_REQUEST_MSGS
    bot.clear_step_handler_by_chat_id.assert_called_once_with(123)


def test_show_cascade_nodes_lists_exits_before_entries_with_numbered_details(
    setup_cascade,
):
    repository.save_node(
        {
            "id": "entry-node",
            "name": "F3DE",
            "host": "48.102.249.129",
            "location": "DE",
            "roles": ["entry"],
        }
    )
    repository.save_node(
        {
            "id": "exit-node",
            "name": "TR",
            "host": "185.39.204.43",
            "location": "TR",
            "roles": ["exit"],
        }
    )
    bot = Mock()
    call = Mock()
    call.message.message_id = 456

    cascade_module.show_cascade_nodes(bot, 123, call, "cascade:nodes")

    screen = bot.edit_message_text.call_args.args[0]
    assert screen.index("1. 🖥") < screen.index("Имя: <b>TR</b>")
    assert screen.index("Имя: <b>TR</b>") < screen.index("2. 🖥")
    assert screen.index("2. 🖥") < screen.index("Имя: <b>F3DE</b>")
    assert "Адрес: <code>185.39.204.43</code>" in screen
    assert "Локация: 🇹🇷 Турция" in screen
    assert "Роль: Выходящий" in screen
    assert "Адрес: <code>48.102.249.129</code>" in screen
    assert "Локация: 🇩🇪 Германия" in screen
    assert "Роль: Входящий" in screen


def test_process_cascade_node_location_rejects_empty_nontext_input(
    setup_cascade, monkeypatch
):
    cid = 123
    cascade_module.CASCADE_NODE_DRAFTS[cid] = {
        "owner_id": cid,
        "stage": "location",
        "name": "Node",
        "host": "node.example.net",
        "roles": ["entry"],
    }
    save_node = Mock()
    monkeypatch.setattr(cascade_module, "save_node", save_node)
    message = Mock()
    message.chat.id = cid
    message.text = None

    cascade_module.process_cascade_node_location(message)

    save_node.assert_not_called()
    assert "Укажите локацию текстом" in (
        cascade_module.telegram_bot.send_message.call_args.args[1]
    )
    cascade_module.telegram_bot.register_next_step_handler_by_chat_id.assert_called_once_with(
        cid, cascade_module.process_cascade_node_location
    )


def test_process_cascade_node_host_rejects_duplicate_host(setup_cascade):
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
        "owner_id": cid,
        "stage": "host",
        "name": "Duplicate",
        "roles": ["entry"],
    }
    message = Mock()
    message.chat.id = cid
    message.message_id = 321
    message.text = "NODE.EXAMPLE.NET"

    cascade_module.process_cascade_node_host(message)

    assert len(repository.load_registry()["nodes"]) == 1
    sent = cascade_module.telegram_bot.send_message.call_args.args[1]
    assert "уже зарегистрирован" in sent
    cascade_module.telegram_bot.register_next_step_handler_by_chat_id.assert_called_once_with(
        cid, cascade_module.process_cascade_node_host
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


def test_process_cascade_node_location_persists_role_first_draft(setup_cascade):
    cid = 123
    cascade_module.CASCADE_NODE_DRAFTS[cid] = {
        "owner_id": cid,
        "stage": "location",
        "name": "Test node",
        "roles": ["entry"],
        "host": "node.example.net",
    }
    message = Mock()
    message.chat.id = cid
    message.message_id = 322
    message.text = "DE"

    cascade_module.process_cascade_node_location(message)

    nodes = repository.load_registry()["nodes"]
    assert len(nodes) == 1
    node = next(iter(nodes.values()))
    assert node["name"] == "Test node"
    assert node["host"] == "node.example.net"
    assert node["location"] == "DE"
    assert node["roles"] == ["entry"]
    assert cid not in cascade_module.CASCADE_NODE_DRAFTS
    sent = cascade_module.telegram_bot.send_message.call_args.args[1]
    assert "Сервер добавлен" in sent
    assert "Роль: Входящий" in sent


def test_process_cascade_node_host_rejects_invalid_address_and_stays_on_step(
    setup_cascade,
):
    cascade_module.CASCADE_NODE_DRAFTS[123] = {
        "owner_id": 123,
        "stage": "host",
        "name": "Node",
    }
    message = Mock()
    message.chat.id = 123
    message.message_id = 321
    message.text = "https://not a host"

    cascade_module.process_cascade_node_host(message)

    assert cascade_module.CASCADE_NODE_DRAFTS[123]["name"] == "Node"
    sent = cascade_module.telegram_bot.send_message.call_args
    assert "корректный IP-адрес" in sent.args[1]
    assert "Шаг 3 из 4" in sent.args[1]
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
    cascade_module.CASCADE_NODE_DRAFTS[123] = {
        "owner_id": 123,
        "stage": "name",
        "prompt_message_id": 777,
        "name": "Draft",
    }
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
    call.message.message_id = 777

    cascade_module.cancel_cascade_node_add(bot, 123, call, "cascade:add:cancel")

    assert 123 not in cascade_module.CASCADE_NODE_DRAFTS
    assert 123 not in cascade_module.INPUT_REQUEST_MSGS
    bot.clear_step_handler_by_chat_id.assert_called_once_with(123)
    assert "Добавление сервера отменено" in bot.edit_message_text.call_args.args[0]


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


def test_start_chain_does_not_overwrite_another_admin_node_draft(setup_cascade):
    cascade_module.CASCADE_NODE_DRAFTS[123] = {
        "owner_id": 111,
        "stage": "name",
    }
    bot = Mock()
    call = Mock()
    call.from_user.id = 222
    call.message.message_id = 321

    response = cascade_module.start_add_cascade_chain(
        bot, 123, call, "cascade:chain:add"
    )

    assert response.show_alert is True
    assert "добавление сервера" in response.text
    assert cascade_module.CASCADE_NODE_DRAFTS[123]["owner_id"] == 111
    bot.register_next_step_handler.assert_not_called()


def test_foreign_admin_cannot_select_chain_entry(setup_cascade):
    cascade_module.CASCADE_CHAIN_DRAFTS[123] = {
        "owner_id": 111,
        "stage": "entry",
        "name": "Protected chain",
    }
    call = Mock()
    call.from_user.id = 222
    call.message.message_id = 789

    response = cascade_module.handle_cascade_chain_entry_callback(
        Mock(), 123, call, "cascade:chain:entry:entry-1"
    )

    assert response.show_alert is True
    assert "другому администратору" in response.text
    assert cascade_module.CASCADE_CHAIN_DRAFTS[123]["name"] == "Protected chain"


def test_expired_chain_draft_rejects_exit_callback(setup_cascade, monkeypatch):
    now = [100.0]
    store = cascade_module.TTLDict(ttl=1, clock=lambda: now[0])
    store[123] = {
        "owner_id": 123,
        "stage": "exit",
        "name": "Expired chain",
        "entry_node_id": "entry-1",
    }
    monkeypatch.setattr(cascade_module, "CASCADE_CHAIN_DRAFTS", store)
    now[0] = 102.0
    call = Mock()
    call.from_user.id = 123
    call.message.message_id = 789

    response = cascade_module.handle_cascade_chain_exit_callback(
        Mock(), 123, call, "cascade:chain:exit:exit-1"
    )

    assert response.show_alert is True
    assert "истёк" in response.text
    assert 123 not in cascade_module.CASCADE_CHAIN_DRAFTS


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
    cascade_module.CASCADE_CHAIN_DRAFTS[123] = {
        "owner_id": 123,
        "stage": "name",
    }

    cascade_module.process_cascade_chain_name(message)

    assert cascade_module.CASCADE_CHAIN_DRAFTS[123]["name"] == "Germany to USA"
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
    cascade_module.CASCADE_CHAIN_DRAFTS[123] = {
        "owner_id": 123,
        "stage": "name",
    }

    cascade_module.process_cascade_chain_name(message)

    assert "name" not in cascade_module.CASCADE_CHAIN_DRAFTS[123]
    cascade_module.telegram_bot.register_next_step_handler_by_chat_id.assert_called_once_with(
        123, cascade_module.process_cascade_chain_name
    )


def test_show_chain_list_clears_active_chain_input_draft(setup_cascade):
    cascade_module.CASCADE_CHAIN_DRAFTS[123] = {
        "owner_id": 123,
        "stage": "name",
        "prompt_message_id": 777,
    }
    cascade_module.INPUT_REQUEST_MSGS[123] = 777
    bot = Mock()
    call = Mock()
    call.message.message_id = 777

    cascade_module.show_cascade_chains(bot, 123, call, "cascade:chains")

    assert 123 not in cascade_module.CASCADE_CHAIN_DRAFTS
    assert 123 not in cascade_module.INPUT_REQUEST_MSGS
    bot.clear_step_handler_by_chat_id.assert_called_once_with(123)


def test_other_admin_navigation_does_not_clear_active_cascade_draft(
    setup_cascade,
):
    cascade_module.CASCADE_CHAIN_DRAFTS[123] = {
        "owner_id": 111,
        "stage": "name",
        "prompt_message_id": 777,
    }
    cascade_module.INPUT_REQUEST_MSGS[123] = 777
    bot = Mock()
    call = Mock()
    call.from_user.id = 222
    call.message.message_id = 777

    cascade_module.show_cascade_chains(bot, 123, call, "cascade:chains")

    assert cascade_module.CASCADE_CHAIN_DRAFTS[123]["owner_id"] == 111
    assert cascade_module.INPUT_REQUEST_MSGS[123] == 777
    bot.clear_step_handler_by_chat_id.assert_not_called()


def test_show_cascade_chains_empty(setup_cascade):
    bot = Mock()
    call = Mock()
    call.message.message_id = 456

    result = cascade_module.show_cascade_chains(bot, 123, call, "cascade:chains")

    assert result is not None
    bot.edit_message_text.assert_called_once()
    args, kwargs = bot.edit_message_text.call_args
    assert "Создайте каскад с помощью мастера настроек." in args[0]
    assert (
        "Если нужных серверов нет, их можно добавить вручную "
        "в разделе «Серверы»."
    ) in args[0]
    assert "Каскадов пока нет" not in args[0]
    assert kwargs["parse_mode"] == "HTML"
    assert kwargs["reply_markup"] is not None


def test_show_cascade_chains_displays_names_flags_and_active_status(
    setup_cascade, monkeypatch
):
    repository.save_node(
        {
            "id": "entry-1",
            "name": "Entry Germany",
            "host": "entry.example.net",
            "location": "DE",
            "roles": ["entry"],
        }
    )
    repository.save_node(
        {
            "id": "exit-1",
            "name": "Exit Turkey",
            "host": "exit.example.net",
            "location": "TR",
            "roles": ["exit"],
        }
    )
    repository.save_chain(
        {
            "id": "chain-1",
            "name": "Germany to Turkey",
            "node_ids": ["entry-1", "exit-1"],
        }
    )
    monkeypatch.setattr(cascade_module, "_cascade_outbound_state", lambda _id: True)
    monkeypatch.setattr(
        cascade_module, "_cascade_assigned_clients", lambda _id: ["alice", "bob"]
    )
    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    cascade_module.show_cascade_chains(bot, 123, call, "cascade:chains")

    bot.edit_message_text.assert_called_once()
    args, kwargs = bot.edit_message_text.call_args
    assert "🔀 <b>Список VPN-каскадов</b>" in args[0]
    assert "1. <b>🔀 🇩🇪 Entry Germany → 🇹🇷 Exit Turkey</b>" in args[0]
    assert "Входной сервер:" not in args[0]
    assert "Выходной сервер:" not in args[0]
    assert "Маршрутизация:" not in args[0]
    assert "👥 Используют: <code>alice</code>, <code>bob</code>" in args[0]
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
    assert "Роль: Входящий · Выходящий" in screen
    assert "Роль: Входящий" in screen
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
    assert screen.index("1. <b>🔀 🖥 Entry → 🖥 Exit</b>") < screen.index(
        "2. <b>🔀 🖥 Entry → 🖥 Exit</b>"
    )

    keyboard = kwargs["reply_markup"]
    chain_buttons = [
        button
        for row in keyboard.keyboard
        for button in row
        if button.callback_data.startswith("cascade:chain:view:")
    ]
    assert [button.text for button in chain_buttons] == [
        "🔀 🖥 Entry → 🖥 Exit",
        "🔀 🖥 Entry → 🖥 Exit",
    ]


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
    cascade_module.CASCADE_CHAIN_DRAFTS[123] = {
        "owner_id": 123,
        "stage": "entry",
        "name": "Germany to USA",
    }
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
    assert "истёк" in result.text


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
    cascade_module.CASCADE_CHAIN_DRAFTS[123] = {
        "owner_id": 123,
        "stage": "entry",
        "name": "Germany to USA",
    }

    result = cascade_module.handle_cascade_chain_entry_callback(
        Mock(), 123, Mock(), "cascade:chain:entry:exit-1"
    )

    assert result is not None
    assert "не отмечен как входной" in result.text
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
        "owner_id": 123,
        "stage": "exit",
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
    assert result.text == "Каскад создан"
    assert len(registry["chains"]) == 1
    chain = next(iter(registry["chains"].values()))
    assert chain["name"] == "Germany to USA"
    assert chain["node_ids"] == ["entry-1", "exit-1"]
    assert 123 not in cascade_module.CASCADE_CHAIN_DRAFTS
    bot.edit_message_text.assert_called_once()
    screen = bot.edit_message_text.call_args.args[0]
    assert "✅ <b>Каскад создан</b>" in screen
    assert "🖥 Germany → 🖥 USA" in screen
    assert "Клиенты:" not in screen


def test_cascade_chain_exit_callback_rejects_missing_draft(setup_cascade):
    result = cascade_module.handle_cascade_chain_exit_callback(
        Mock(), 123, Mock(), "cascade:chain:exit:exit-1"
    )

    assert result is not None
    assert "истёк" in result.text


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
        "owner_id": 123,
        "stage": "exit",
        "name": "Germany to USA",
        "entry_node_id": "entry-1",
    }

    result = cascade_module.handle_cascade_chain_exit_callback(
        Mock(), 123, Mock(), "cascade:chain:exit:entry-1"
    )

    assert result is not None
    assert "не отмечен как выходной" in result.text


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
        "owner_id": 123,
        "stage": "exit",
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
    assert [button.text for button in chain_rows[-1]] == [
        "➕ Создать каскад",
        "⬅️ Назад",
    ]

    single_chain_keyboard = cascade_module.cascade_chains_kb(chains[:1])
    single_rows = single_chain_keyboard.keyboard
    assert len(single_rows[0]) == 1
    assert single_rows[0][0].callback_data == "cascade:chain:view:chain-0"
    assert [button.text for button in single_rows[-1]] == [
        "➕ Создать каскад",
        "⬅️ Назад",
    ]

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
        assert [len(row) for row in node_rows] == [2, 2, 2]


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
    assert "не привязан к существующему каскаду" in screen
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
    assert "🇷🇺 Fornex → 🇩🇪 F3" in screen
    assert "ZverXF3" in screen
    assert "Удаление недоступно" in screen
    assert "перейдите в раздел «Клиенты»" in screen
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
    assert "Отключить каскад от Xray?" in confirmation
    assert "192.0.2.10:2097" in confirmation
    assert "сохранённые параметры VLESS — их не придётся вводить заново" in confirmation
    assert "⛔ Отключить от Xray" in [
        button.text for row in markup.keyboard for button in row
    ]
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
    assert "отключён от Xray" in result.text


def test_outbound_delete_confirmation_reads_legacy_vnext_destination(
    setup_cascade, monkeypatch
):
    chain_id = "0123456789abcdef0123456789abcdef"
    tag = f"zvertbot-cascade-{chain_id}"
    config = {
        "outbounds": [
            {
                "tag": tag,
                "protocol": "vless",
                "settings": {
                    "vnext": [{
                        "address": "legacy-exit.example.net",
                        "port": 443,
                        "users": [{
                            "id": "11111111-1111-4111-8111-111111111111",
                            "encryption": "none",
                        }],
                    }],
                },
            }
        ],
        "routing": {"rules": []},
    }
    monkeypatch.setattr(
        cascade_module.config_manager, "load_xray_config", lambda: config
    )
    bot, call = Mock(), Mock()
    call.message.message_id = 789

    result = cascade_module.request_cascade_outbound_delete(
        bot, 123, call, f"cascade:outbound:delete:{chain_id}"
    )

    assert result.show_alert is False
    confirmation = bot.edit_message_text.call_args.args[0]
    destination_line = next(
        line for line in confirmation.splitlines()
        if "Сервер назначения:" in line
    )
    assert destination_line == (
        "🌐 <b>Сервер назначения:</b> "
        "<code>legacy-exit.example.net:443</code>"
    )


def test_cancel_outbound_delete_returns_to_parent_cascade_card(
    setup_cascade, monkeypatch
):
    _create_test_cascade()
    config = {
        "outbounds": [
            build_cascade_outbound(
                tag="zvertbot-cascade-chain-1",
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
        bot, 123, call, "cascade:outbound:delete:chain-1"
    )

    keyboard = bot.edit_message_text.call_args.kwargs["reply_markup"]
    buttons = [button for row in keyboard.keyboard for button in row]
    cancel = next(button for button in buttons if button.text == "❌ Отмена")
    assert cancel.callback_data == "cascade:chain:view:chain-1"


def test_cascade_list_distinguishes_uninstalled_outbound_from_missing_credentials(
    setup_cascade, monkeypatch
):
    _create_test_cascade()
    credentials.save_cascade_credentials("chain-1", CASCADE_TEST_CONNECTION)
    monkeypatch.setattr(
        cascade_module.config_manager, "load_xray_config",
        lambda: {"outbounds": []},
    )
    bot, call = Mock(), Mock()
    call.message.message_id = 789

    cascade_module.show_cascade_chains(
        bot, 123, call, "cascade:chains"
    )

    screen = bot.edit_message_text.call_args.args[0]
    assert "Outbound не установлен в Xray" in screen
    assert "Параметры VLESS не сохранены" not in screen


def test_show_cascade_chain_separates_saved_credentials_from_xray_state(
    setup_cascade, monkeypatch
):
    _create_test_cascade()
    credentials.save_cascade_credentials("chain-1", CASCADE_TEST_CONNECTION)
    monkeypatch.setattr(
        cascade_module.config_manager, "load_xray_config",
        lambda: {"outbounds": []},
    )
    bot, call = Mock(), Mock()
    call.message.message_id = 789

    cascade_module.show_cascade_chain(
        bot, 123, call, "cascade:chain:view:chain-1"
    )

    screen = bot.edit_message_text.call_args.args[0]
    assert "Параметры VLESS сохранены" in screen
    assert "Не добавлено в конфигурацию Xray" in screen


@pytest.mark.parametrize(
    ("outbound_state", "has_credentials", "expected", "forbidden"),
    [
        (
            True,
            True,
            {
                "🧪 Проверить подключение",
                "👥 Назначить клиентам",
                "🔧 Изменить параметры VLESS",
                "⛔ Отключить от Xray",
                "🗑 Удалить каскад",
            },
            {"🔌 Восстановить подключение в Xray", "🔌 Добавить подключение"},
        ),
        (
            False,
            True,
            {
                "🔌 Восстановить подключение в Xray",
                "🔧 Изменить параметры VLESS",
                "🗑 Удалить каскад",
            },
            {
                "🧪 Проверить подключение",
                "👥 Назначить клиентам",
                "⛔ Отключить от Xray",
            },
        ),
        (
            False,
            False,
            {"🔌 Добавить подключение", "🗑 Удалить каскад"},
            {
                "🧪 Проверить подключение",
                "👥 Назначить клиентам",
                "🔧 Изменить параметры VLESS",
                "🔌 Восстановить подключение в Xray",
                "⛔ Отключить от Xray",
            },
        ),
    ],
)
def test_cascade_card_actions_follow_connection_state(
    setup_cascade,
    monkeypatch,
    outbound_state,
    has_credentials,
    expected,
    forbidden,
):
    _create_test_cascade()
    monkeypatch.setattr(
        cascade_module,
        "_cascade_outbound_state",
        lambda _chain_id: outbound_state,
    )
    monkeypatch.setattr(
        cascade_module,
        "_cascade_assigned_clients",
        lambda _chain_id: [],
    )
    monkeypatch.setattr(
        cascade_module,
        "_cascade_route_summary",
        lambda _chain_id: ("Не настроена", "Каскад не задействован"),
    )
    monkeypatch.setattr(
        cascade_module,
        "_cascade_chain_delete_block_reason",
        lambda _chain_id: None,
    )
    monkeypatch.setattr(
        cascade_module,
        "get_cascade_credentials",
        lambda _chain_id: CASCADE_TEST_CONNECTION if has_credentials else None,
    )
    bot, call = Mock(), Mock()
    call.message.message_id = 789

    cascade_module.show_cascade_chain(
        bot, 123, call, "cascade:chain:view:chain-1"
    )

    keyboard = bot.edit_message_text.call_args.kwargs["reply_markup"]
    labels = {
        button.text
        for row in keyboard.keyboard
        for button in row
    }
    assert expected <= labels
    assert not (forbidden & labels)


def test_restore_cascade_connection_reuses_saved_vless_credentials(
    setup_cascade, monkeypatch
):
    _create_test_cascade()
    monkeypatch.setattr(
        cascade_module, "_cascade_outbound_state", lambda _chain_id: False
    )
    monkeypatch.setattr(
        cascade_module, "get_cascade_credentials",
        lambda _chain_id: CASCADE_TEST_CONNECTION,
    )
    apply_update = Mock(return_value={"backup": "/backup/xray.json"})
    show_card = Mock()
    monkeypatch.setattr(
        cascade_module, "apply_cascade_connection_update", apply_update
    )
    monkeypatch.setattr(cascade_module, "show_cascade_chain", show_card)
    bot, call = Mock(), Mock()
    call.message.message_id = 789

    result = cascade_module.start_configure_cascade_connection(
        bot,
        123,
        call,
        "cascade:chain:configure:chain-1:restore",
    )

    apply_update.assert_called_once_with("chain-1", CASCADE_TEST_CONNECTION)
    show_card.assert_called_once_with(
        bot, 123, call, "cascade:chain:view:chain-1"
    )
    assert "восстановлено" in result.text.lower()


def test_restore_cascade_connection_rejects_missing_saved_credentials(
    setup_cascade, monkeypatch
):
    _create_test_cascade()
    monkeypatch.setattr(
        cascade_module, "_cascade_outbound_state", lambda _chain_id: False
    )
    monkeypatch.setattr(
        cascade_module, "get_cascade_credentials", lambda _chain_id: None
    )
    apply_update = Mock()
    monkeypatch.setattr(
        cascade_module, "apply_cascade_connection_update", apply_update
    )

    result = cascade_module.start_configure_cascade_connection(
        Mock(),
        123,
        Mock(),
        "cascade:chain:configure:chain-1:restore",
    )

    assert result.show_alert is True
    assert "не найдены" in result.text
    apply_update.assert_not_called()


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
    assert "🔗 <b>VPN-каскад · 🖥 WAWA → 🇩🇪 F3</b>" in text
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
    assert "не найден" in result.text.lower()


CASCADE_TEST_VLESS_LINK = (
    "vless://22166bf3-bcc1-4b2f-bb47-d1b131921334@exit.example.net:2097"
    "?encryption=none&security=reality&type=tcp&flow=xtls-rprx-vision"
    "&sni=speed.cloudflare.com&fp=chrome&pbk=" + "A" * 43 + "&sid=e7d2a3e7#Test"
)



def test_legacy_cascade_policy_callback_remains_compatible(
    setup_cascade, monkeypatch
):
    desired = dict(xray_routing_module.RULE_DEFAULTS)
    applied = {key: False for key in desired}
    monkeypatch.setattr(
        xray_routing_module,
        "load_routing_policy",
        lambda: {"desired": desired, "applied": applied},
    )
    bot = Mock()
    call = Mock()
    call.message.message_id = 456

    xray_routing_module.show_routing_policy(bot, 123, call, "cascade:policy")

    keyboard = bot.edit_message_text.call_args.kwargs["reply_markup"]
    callbacks = [button.callback_data for row in keyboard.keyboard for button in row]
    assert "cascade:policy:apply" in callbacks
    assert "cascade:advanced" in callbacks
    assert sum(item.startswith("cascade:policy:toggle:") for item in callbacks) == 5
    assert all(len(row) <= 2 for row in keyboard.keyboard)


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

    assert "Не добавлено в конфигурацию Xray" in text
    assert "Состояние каскада" not in text
    assert any(button.text == "🔌 Добавить подключение" for button in buttons)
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


def test_cascade_nodes_back_button_returns_to_cascade_home():
    keyboard = cascade_module.cascade_nodes_kb([])
    buttons = [button for row in keyboard.keyboard for button in row]
    back = next(button for button in buttons if button.text == "⬅️ Назад")

    assert back.callback_data == "nav:cascade"
    assert back.callback_data != "cascade:advanced"


def test_start_configure_cascade_connection_requests_link(setup_cascade):
    _create_test_cascade()
    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    result = cascade_module.start_configure_cascade_connection(
        bot, 123, call, "cascade:chain:configure:chain-1"
    )

    assert result is not None
    draft = cascade_module.CASCADE_CONNECTION_DRAFTS[123]
    assert draft["chain_id"] == "chain-1"
    assert draft["owner_id"] == 123
    prompt = bot.edit_message_text.call_args.args[0]
    assert "Добавление выходного подключения" in prompt
    assert "VLESS Reality TCP" in prompt
    assert "текущего выходного сервера" in prompt
    assert "удалит автоматически после получения" in prompt
    bot.register_next_step_handler.assert_called_once_with(
        call.message, cascade_module.process_cascade_vless_link
    )


def test_process_cascade_vless_link_applies_connection_without_leaking_link(
    setup_cascade, monkeypatch
):
    _create_test_cascade()
    applied = []
    def apply_update(chain_id, connection):
        applied.append((chain_id, connection))
        return {"backup": "/tmp/cascade-test-backup.json"}

    monkeypatch.setattr(
        cascade_module, "apply_cascade_connection_update", apply_update
    )
    cascade_module.CASCADE_CONNECTION_DRAFTS[123] = {
        "owner_id": 123,
        "chain_id": "chain-1",
    }
    message = Mock()
    message.chat.id = 123
    message.from_user = SimpleNamespace(id=123)
    message.message_id = 456
    message.text = CASCADE_TEST_VLESS_LINK

    cascade_module.process_cascade_vless_link(message)

    assert len(applied) == 1
    assert applied[0][0] == "chain-1"
    assert applied[0][1]["address"] == "exit.example.net"
    assert applied[0][1]["port"] == 2097
    assert 123 not in cascade_module.CASCADE_CONNECTION_DRAFTS
    cascade_module.telegram_bot.delete_message.assert_called_once_with(123, 456)

    sent_text = cascade_module.telegram_bot.send_message.call_args.args[1]
    assert "Выходное подключение сохранено" in sent_text
    assert CASCADE_TEST_VLESS_LINK not in sent_text
    assert "Xray обновлён и перезапущен" in sent_text
    assert "/tmp/cascade-test-backup.json" in sent_text


def test_process_cascade_vless_link_rejects_wrong_exit_host(setup_cascade):
    _create_test_cascade()
    cascade_module.CASCADE_CONNECTION_DRAFTS[123] = {
        "owner_id": 123,
        "chain_id": "chain-1",
    }
    message = Mock()
    message.chat.id = 123
    message.from_user = SimpleNamespace(id=123)
    message.message_id = 456
    message.text = CASCADE_TEST_VLESS_LINK.replace(
        "exit.example.net", "other.example.net"
    )

    cascade_module.process_cascade_vless_link(message)

    assert credentials.get_cascade_credentials("chain-1") is None
    assert cascade_module.CASCADE_CONNECTION_DRAFTS[123]["chain_id"] == "chain-1"
    cascade_module.telegram_bot.register_next_step_handler_by_chat_id.assert_called_once_with(
        123, cascade_module.process_cascade_vless_link
    )
    sent_text = cascade_module.telegram_bot.send_message.call_args.args[1]
    assert "не совпадает" in sent_text


def test_process_cascade_vless_link_rejects_invalid_link(setup_cascade):
    _create_test_cascade()
    cascade_module.CASCADE_CONNECTION_DRAFTS[123] = {
        "owner_id": 123,
        "chain_id": "chain-1",
    }
    message = Mock()
    message.chat.id = 123
    message.from_user = SimpleNamespace(id=123)
    message.message_id = 456
    message.text = "not-a-vless-link"

    cascade_module.process_cascade_vless_link(message)

    assert credentials.get_cascade_credentials("chain-1") is None
    assert cascade_module.CASCADE_CONNECTION_DRAFTS[123]["chain_id"] == "chain-1"
    cascade_module.telegram_bot.register_next_step_handler_by_chat_id.assert_called_once_with(
        123, cascade_module.process_cascade_vless_link
    )


def test_process_cascade_vless_link_cancel_clears_draft_and_returns_to_chain(
    setup_cascade, monkeypatch
):
    _create_test_cascade()
    cascade_module.CASCADE_CONNECTION_DRAFTS[123] = {
        "owner_id": 123,
        "chain_id": "chain-1",
    }
    cascade_module.INPUT_REQUEST_MSGS[123] = 789
    viewer = Mock()
    monkeypatch.setattr(cascade_module, "show_cascade_chain", viewer)

    message = Mock()
    message.chat.id = 123
    message.from_user = SimpleNamespace(id=123)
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
    setup_cascade, monkeypatch
):
    _create_test_cascade()
    monkeypatch.setattr(
        cascade_module, "_cascade_outbound_state", lambda _chain_id: True
    )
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
    assert "не найден" in result.text.lower()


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
    assert any(button.text == "⛔ Отключить от Xray" for button in buttons)
    assert not any("исходящее подключение" in button.text.lower() for button in buttons)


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
    assert not any("исходящее подключение" in button.text.lower() for button in buttons)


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
        "inspect_client_route",
        lambda config, chain_id, name, client=None: {
            "outbound_present": True,
            "route_present": True,
            "route_count": 1,
            "effective": True,
            "conflict": False,
        },
    )
    monkeypatch.setattr(
        cascade_module, "_cascade_chain_delete_block_reason", lambda chain_id: None
    )

    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    cascade_module.show_cascade_chain_clients(
        bot, 123, call, "cascade:chain:clients:chain-1"
    )

    keyboard = bot.edit_message_text.call_args.kwargs["reply_markup"]
    rows = keyboard.keyboard

    route_rows = rows[:-1]
    client_back_row = rows[-1]

    assert [len(row) for row in route_rows] == [2, 1]
    assert all(
        button.callback_data.startswith(("cascade:route:on:", "cascade:route:off:"))
        for row in route_rows
        for button in row
    )
    assert all(
        button.callback_data
        not in {
            "cascade:chain:check:chain-1",
            "cascade:outbound:delete:chain-1",
            "cascade:chain:delete:chain-1",
        }
        for row in route_rows
        for button in row
    )

    assert len(client_back_row) == 1
    assert client_back_row[0].text == "⬅️ Назад"
    assert client_back_row[0].callback_data == "cascade:chain:view:chain-1"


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

    cascade_module.show_cascade_chain_clients(
        bot, 123, call, f"cascade:chain:clients:{chain_id}"
    )

    screen = bot.edit_message_text.call_args.args[0]
    keyboard = bot.edit_message_text.call_args.kwargs["reply_markup"]
    buttons = [button for row in keyboard.keyboard for button in row]

    assert "xray" in screen
    assert "xray</code> → F3" in screen
    assert "Выходное подключение настроено" not in screen
    assert "Правило #" not in screen
    assert "Правило #" not in screen
    assert any(button.text.startswith("↩️ Вернуть клиента на") for button in buttons)
    assert any(
        button.callback_data.startswith("cascade:route:off:") for button in buttons
    )


def test_show_cascade_chain_does_not_blame_fin_for_another_users_cascade_rule(
    setup_cascade, monkeypatch
):
    chain_id, config = _prepare_route_ui_test(monkeypatch)
    config["inbounds"][0]["settings"]["clients"].extend(
        [
            {"id": "uuid-fin", "email": "FIN"},
            {"id": "uuid-zver", "email": "ZverXF3"},
        ]
    )
    config["routing"]["rules"] = [
        {
            "type": "field",
            "inboundTag": ["vless-reality-50837"],
            "user": ["ZverXF3"],
            "outboundTag": f"zvertbot-cascade-{chain_id}",
        }
    ]

    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    cascade_module.show_cascade_chain(bot, 123, call, f"cascade:chain:view:{chain_id}")

    screen = bot.edit_message_text.call_args.args[0]

    assert "ZverXF3</code>" in screen
    assert "FIN" not in screen
    assert "ZverXF3</code>" in screen
    assert "другое правило Xray" not in screen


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

    cascade_module.show_cascade_chain_clients(
        bot, 123, call, f"cascade:chain:clients:{chain_id}"
    )

    screen = bot.edit_message_text.call_args.args[0]
    keyboard = bot.edit_message_text.call_args.kwargs["reply_markup"]
    buttons = [button for row in keyboard.keyboard for button in row]

    assert "xray</code> · без каскада" in screen
    assert any(button.text.startswith("➕ Назначить:") for button in buttons)


def test_show_cascade_chain_offers_safe_replacement_for_individual_route(
    setup_cascade, monkeypatch
):
    route = {
        "type": "field",
        "inboundTag": ["vless-reality-50837"],
        "user": ["xray"],
        "outboundTag": "direct",
    }
    chain_id, _config = _prepare_route_ui_test(monkeypatch, route)
    monkeypatch.setattr(
        cascade_module, "get_connection_check", lambda _id: {"success": True}
    )

    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    cascade_module.show_cascade_chain_clients(
        bot, 123, call, f"cascade:chain:clients:{chain_id}"
    )

    screen = bot.edit_message_text.call_args.args[0]
    keyboard = bot.edit_message_text.call_args.kwargs["reply_markup"]
    buttons = [button for row in keyboard.keyboard for button in row]

    assert "назначен другой выход" in screen
    assert any(button.text.startswith("🔁 Заменить:") for button in buttons)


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
    monkeypatch.setattr(cascade_module, "show_cascade_chain_clients", viewer)

    digest = hashlib.sha256(b"xray").hexdigest()[:12]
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

    digest = hashlib.sha256(b"xray").hexdigest()[:12]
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
    monkeypatch.setattr(cascade_module, "show_cascade_chain_clients", Mock())

    digest = hashlib.sha256(b"xray").hexdigest()[:12]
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
    assert "каскад не найден" in result.text.lower()
    applier.assert_not_called()


def test_routing_policy_screen_shows_global_rules_and_apply_button(
    setup_cascade, monkeypatch
):
    desired = dict(xray_routing_module.RULE_DEFAULTS)
    applied = {key: False for key in desired}
    monkeypatch.setattr(
        xray_routing_module,
        "load_routing_policy",
        lambda: {"desired": desired, "applied": applied},
    )
    bot = Mock()
    call = Mock()
    call.message.message_id = 456

    xray_routing_module.show_routing_policy(bot, 123, call, "xray:routing")

    args, kwargs = bot.edit_message_text.call_args
    assert "🛡 <b>Фильтры трафика</b>" in args[0]
    assert (
        "Напрямую — отправить трафик через текущий VPN-сервер, без внешнего прокси."
        in args[0]
    )
    assert "Блокировать — запретить такое соединение." in args[0]
    assert (
        "Служебные правила API → блокировка и прямые маршруты → "
        "индивидуальные маршруты клиентов → остальные правила."
    ) in args[0]
    assert "🔒 Служебные правила API — всегда включены" in args[0]
    assert "⚠️ Изменения сохранены, но пока не действуют." in args[0]
    assert "Блокировка локальных и частных IP выключена" in args[0]
    keyboard = kwargs["reply_markup"]
    callbacks = [button.callback_data for row in keyboard.keyboard for button in row]
    assert "xray:routing:apply" in callbacks
    assert sum(item.startswith("xray:routing:toggle:") for item in callbacks) == 5


def test_routing_policy_screen_shows_applied_notice_and_private_ip_warning(
    setup_cascade, monkeypatch
):
    desired = dict(xray_routing_module.RULE_DEFAULTS)
    desired["private_ip_block"] = True
    applied = dict(desired)
    monkeypatch.setattr(
        xray_routing_module,
        "load_routing_policy",
        lambda: {"desired": desired, "applied": applied},
    )
    bot = Mock()
    call = Mock()
    call.message.message_id = 456

    xray_routing_module.show_routing_policy(bot, 123, call, "xray:routing")

    text = bot.edit_message_text.call_args.args[0]
    assert "✅ Все сохранённые настройки уже действуют в Xray." in text
    assert "Повторно применять настройки не нужно." in text
    assert "Блокировка локальных и частных IP включена" in text
    assert "чтобы сохранялся доступ к домашней и локальной сети." not in text


def test_routing_policy_toggle_changes_desired_value(setup_cascade, monkeypatch):
    desired = dict(xray_routing_module.RULE_DEFAULTS)
    monkeypatch.setattr(
        xray_routing_module,
        "load_routing_policy",
        lambda: {"desired": desired, "applied": dict(desired)},
    )
    saved = []
    monkeypatch.setattr(
        xray_routing_module,
        "set_desired_rule",
        lambda key, enabled: saved.append((key, enabled)),
    )
    monkeypatch.setattr(
        xray_routing_module,
        "show_routing_policy",
        lambda *args, **kwargs: "shown",
    )

    result = xray_routing_module.handle_routing_policy_toggle(
        Mock(), 123, Mock(), "xray:routing:toggle:private_ip_block"
    )

    assert saved == [("private_ip_block", True)]
    assert result == "shown"


def test_routing_policy_apply_calls_transactional_applier(setup_cascade, monkeypatch):
    monkeypatch.setattr(
        xray_routing_module,
        "apply_routing_policy",
        lambda: {"message": "Политика применена"},
    )
    shown = []
    monkeypatch.setattr(
        xray_routing_module,
        "show_routing_policy",
        lambda *args, **kwargs: shown.append(kwargs.get("notice")),
    )

    xray_routing_module.handle_routing_policy_apply(
        Mock(), 123, Mock(), "xray:routing:apply"
    )

    assert shown == ["Политика применена"]


def test_delete_node_rejects_node_used_by_chain(setup_cascade):
    _create_test_cascade()
    result = cascade_module.request_cascade_node_delete(
        Mock(), 123, Mock(), "cascade:node:delete:entry-1"
    )
    assert result.show_alert is True
    assert "используется в каскаде" in result.text
    assert "entry-1" in repository.load_registry()["nodes"]


def test_confirm_delete_unused_node(setup_cascade):
    repository.save_node({"id": "free", "name": "Free", "host": "free.example.net"})
    bot = Mock()
    call = Mock()
    call.message.message_id = 789
    result = cascade_module.confirm_cascade_node_delete(
        bot, 123, call, "cascade:node:delete_confirm:free"
    )
    assert result.text == "Сервер удалён"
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
    assert result.text == "Каскад удалён"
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
    assert "подключение" in result.text.lower()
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

    monkeypatch.setattr(repository, "delete_chain", fail_delete)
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
                "settings": {"address": "exit.example.net", "port": 2097},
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

def test_delete_chain_is_blocked_when_balancer_still_selects_its_outbound(
    setup_cascade, monkeypatch
):
    _create_test_cascade()
    monkeypatch.setattr(
        cascade_module.config_manager,
        "load_xray_config",
        lambda: {
            "outbounds": [],
            "routing": {
                "rules": [{"type": "field", "balancerTag": "cascade-balancer"}],
                "balancers": [{
                    "tag": "cascade-balancer",
                    "selector": ["zvertbot-cascade-chain-1"],
                }],
            },
        },
    )

    reason = cascade_module._cascade_chain_delete_block_reason("chain-1")

    assert reason is not None
    assert "балансировщик" in reason


def test_show_cascade_outbounds_does_not_blame_routes_for_other_errors(
    setup_cascade, monkeypatch
):
    tag = "zvertbot-cascade-bad id"
    config = {
        "outbounds": [{"tag": tag, "protocol": "vless"}],
        "routing": {"rules": []},
    }
    monkeypatch.setattr(
        cascade_module.config_manager, "load_xray_config", lambda: config
    )
    bot, call = Mock(), Mock()
    call.message.message_id = 789

    cascade_module.show_cascade_outbounds(bot, 123, call, "cascade:outbounds")

    screen = bot.edit_message_text.call_args.args[0]
    assert "Удаление недоступно" in screen
    assert "Некорректный ID каскада" in screen
    assert "Сначала измените или отключите маршруты" not in screen


def test_delete_chain_restores_registry_after_post_write_failure(
    setup_cascade, monkeypatch
):
    _create_test_cascade()
    original = cascade_module.parse_vless_reality_link(CASCADE_TEST_VLESS_LINK)
    credentials.save_cascade_credentials("chain-1", original)
    check = {"checked_at": "2026-12-14T20:00:00Z", "success": True, "message": "OK"}
    connection_status.save_connection_check("chain-1", check)
    real_delete_chain = repository.delete_chain

    def delete_then_fail(chain_id):
        real_delete_chain(chain_id)
        raise OSError("directory fsync failed after replace")

    monkeypatch.setattr(repository, "delete_chain", delete_then_fail)
    result = cascade_module.confirm_cascade_chain_delete(
        Mock(), 123, Mock(), "cascade:chain:delete_confirm:chain-1"
    )

    assert result.show_alert is True
    assert repository.load_registry()["chains"]["chain-1"]["name"] == "WAWA-DE"
    assert credentials.get_cascade_credentials("chain-1") == original
    assert connection_status.get_connection_check("chain-1") == check


@pytest.mark.parametrize(
    "handler,callback_data",
    [
        (
            cascade_module.confirm_cascade_chain_delete,
            "cascade:chain:delete_confirm:chain-1",
        ),
        (
            cascade_module.request_cascade_outbound_delete,
            "cascade:outbound:delete:chain-1",
        ),
        (
            cascade_module.confirm_cascade_outbound_delete,
            "cascade:outbound:delete_confirm:chain-1",
        ),
    ],
)
def test_cascade_delete_callbacks_fail_closed_on_unreadable_registry(
    setup_cascade, monkeypatch, handler, callback_data
):
    monkeypatch.setattr(
        cascade_module,
        "load_registry",
        lambda: (_ for _ in ()).throw(ValueError("corrupt registry")),
    )

    result = handler(Mock(), 123, Mock(), callback_data)

    assert result.show_alert is True
    assert "Реестр каскадов недоступен" in result.text


def test_show_cascade_outbounds_rejects_non_object_config(setup_cascade, monkeypatch):
    monkeypatch.setattr(
        cascade_module.config_manager, "load_xray_config", lambda: None
    )

    result = cascade_module.show_cascade_outbounds(
        Mock(), 123, Mock(), "cascade:outbounds"
    )

    assert result.show_alert is True
    assert "некорректный формат" in result.text


def test_confirm_delete_node_fails_closed_on_unreadable_registry(
    setup_cascade, monkeypatch
):
    monkeypatch.setattr(
        cascade_module,
        "load_registry",
        lambda: (_ for _ in ()).throw(ValueError("corrupt registry")),
    )

    result = cascade_module.confirm_cascade_node_delete(
        Mock(), 123, Mock(), "cascade:node:delete_confirm:entry-1"
    )

    assert result.show_alert is True
    assert "Реестр каскадов недоступен" in result.text


@pytest.mark.parametrize(
    "delete_name",
    ["delete_cascade_credentials", "delete_connection_check"],
)
def test_delete_chain_restores_metadata_after_post_write_failure(
    setup_cascade, monkeypatch, delete_name
):
    _create_test_cascade()
    original = cascade_module.parse_vless_reality_link(CASCADE_TEST_VLESS_LINK)
    credentials.save_cascade_credentials("chain-1", original)
    check = {
        "checked_at": "2026-12-14T20:00:00Z",
        "success": True,
        "message": "OK",
    }
    connection_status.save_connection_check("chain-1", check)

    store = (
        credentials
        if delete_name == "delete_cascade_credentials"
        else connection_status
    )
    real_delete = getattr(store, delete_name)

    def delete_then_fail(chain_id):
        real_delete(chain_id)
        raise OSError("directory fsync failed after replace")

    if delete_name == "delete_connection_check":
        monkeypatch.setattr(
            "services.cascade.applier.delete_connection_check",
            delete_then_fail,
        )
    else:
        monkeypatch.setattr(store, delete_name, delete_then_fail)

    result = cascade_module.confirm_cascade_chain_delete(
        Mock(), 123, Mock(), "cascade:chain:delete_confirm:chain-1"
    )

    assert result.show_alert is True
    assert credentials.get_cascade_credentials("chain-1") == original
    assert connection_status.get_connection_check("chain-1") == check
    assert repository.load_registry()["chains"]["chain-1"]["name"] == "WAWA-DE"


@pytest.mark.parametrize(
    "handler,callback_data",
    [
        (
            cascade_module.request_cascade_node_delete,
            "cascade:node:delete:entry-1",
        ),
        (
            cascade_module.request_cascade_chain_delete,
            "cascade:chain:delete:chain-1",
        ),
        (
            cascade_module.show_cascade_outbounds,
            "cascade:outbounds",
        ),
    ],
)
def test_cascade_delete_views_fail_closed_on_unreadable_registry(
    setup_cascade, monkeypatch, handler, callback_data
):
    monkeypatch.setattr(
        cascade_module,
        "load_registry",
        lambda: (_ for _ in ()).throw(ValueError("corrupt registry")),
    )

    result = handler(Mock(), 123, Mock(), callback_data)

    assert result.show_alert is True
    assert "Реестр каскадов недоступен" in result.text


def test_outbound_delete_confirmation_explains_dependency_cleanup(
    setup_cascade, monkeypatch
):
    _create_test_cascade()
    tag = "zvertbot-cascade-chain-1"
    config = {
        "outbounds": [
            {"tag": "other", "protocol": "freedom"},
            {"tag": tag, "protocol": "vless"},
        ],
        "routing": {
            "rules": [],
            "balancers": [
                {
                    "tag": "shared",
                    "selector": ["other", tag],
                }
            ],
        },
    }
    monkeypatch.setattr(
        cascade_module.config_manager, "load_xray_config", lambda: config
    )
    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    result = cascade_module.request_cascade_outbound_delete(
        bot, 123, call, "cascade:outbound:delete:chain-1"
    )

    assert result.show_alert is False
    text = bot.edit_message_text.call_args.args[0]
    assert "ссылки на подключение в балансировщиках и наблюдателях" in text
    assert "пустые балансировщики" in text
    assert "fallbackTag, proxySettings, reverse, api" in text


def test_cascade_clients_screen_explains_assignment_and_offers_connection_check(
    setup_cascade, monkeypatch
):
    chain_id, _config = _prepare_route_ui_test(monkeypatch)
    monkeypatch.setattr(cascade_module, "get_connection_check", lambda _id: None)
    monkeypatch.setattr(
        cascade_module,
        "get_cascade_credentials",
        lambda _id: {"address": "exit.example.net", "port": 443},
    )

    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    cascade_module.show_cascade_chain_clients(
        bot, 123, call, f"cascade:chain:clients:{chain_id}"
    )

    screen = bot.edit_message_text.call_args.args[0]
    keyboard = bot.edit_message_text.call_args.kwargs["reply_markup"]
    buttons = [button for row in keyboard.keyboard for button in row]

    assert "Назначение клиентов" in screen
    assert "назначить этот каскад" in screen
    check_button = next(
        button for button in buttons if button.text == "🔎 Проверить подключение"
    )
    assert check_button.callback_data == f"cascade:chain:check:{chain_id}:clients"
    assert not any(button.text.startswith("➕ Назначить:") for button in buttons)


def test_client_assignment_screen_offers_restore_when_outbound_is_missing(
    setup_cascade, monkeypatch
):
    _create_test_cascade()
    monkeypatch.setattr(
        cascade_module, "_cascade_outbound_state", lambda _chain_id: False
    )
    monkeypatch.setattr(
        cascade_module, "get_cascade_credentials",
        lambda _chain_id: CASCADE_TEST_CONNECTION,
    )
    bot, call = Mock(), Mock()
    call.message.message_id = 789

    cascade_module.show_cascade_chain_clients(
        bot, 123, call, "cascade:chain:clients:chain-1"
    )

    screen = bot.edit_message_text.call_args.args[0]
    keyboard = bot.edit_message_text.call_args.kwargs["reply_markup"]
    buttons = [button for row in keyboard.keyboard for button in row]
    assert "outbound отсутствует в Xray" in screen
    restore_button = next(
        button
        for button in buttons
        if button.text == "🔌 Восстановить подключение в Xray"
    )
    assert restore_button.callback_data == "cascade:chain:configure:chain-1:restore"


def test_cascade_connection_check_returns_to_user_assignment_screen(
    setup_cascade, monkeypatch
):
    chain_id, _config = _prepare_route_ui_test(monkeypatch)
    connection = {"address": "exit.example.net", "port": 443}
    monkeypatch.setattr(
        cascade_module, "get_cascade_credentials", lambda _id: connection
    )
    monkeypatch.setattr(
        cascade_module,
        "check_cascade_connection",
        lambda _connection, _chain_id: {"success": True, "message": "OK"},
    )
    monkeypatch.setattr(
        cascade_module, "save_connection_check_if_current", lambda *_args: True
    )
    clients_view = Mock()
    monkeypatch.setattr(
        cascade_module, "show_cascade_chain_clients", clients_view
    )
    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    cascade_module.check_cascade_chain_connection(
        bot, 123, call, f"cascade:chain:check:{chain_id}:clients"
    )

    clients_view.assert_called_once_with(
        bot, 123, call, f"cascade:chain:clients:{chain_id}"
    )


def test_outbound_list_allows_removal_of_managed_client_routes(
    setup_cascade, monkeypatch
):
    _create_test_cascade()
    tag = "zvertbot-cascade-chain-1"
    config = {
        "inbounds": [
            {
                "tag": "vless-in",
                "protocol": "vless",
                "port": 2097,
                "settings": {
                    "clients": [
                        {
                            "email": "FIN",
                            "id": "11111111-1111-4111-8111-111111111111",
                        }
                    ]
                },
            }
        ],
        "outbounds": [
            {"tag": "direct", "protocol": "freedom"},
            build_cascade_outbound(tag=tag, **CASCADE_TEST_CONNECTION),
        ],
        "routing": {
            "rules": [
                {
                    "type": "field",
                    "inboundTag": ["vless-in"],
                    "user": ["FIN"],
                    "outboundTag": tag,
                }
            ]
        },
    }
    monkeypatch.setattr(
        cascade_module.config_manager, "load_xray_config", lambda: config
    )
    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    cascade_module.show_cascade_outbounds(bot, 123, call, "cascade:outbounds")

    screen = bot.edit_message_text.call_args.args[0]
    markup = bot.edit_message_text.call_args.kwargs["reply_markup"]
    callbacks = [
        button.callback_data for row in markup.keyboard for button in row
    ]
    assert "FIN" in screen
    assert "Будут сняты индивидуальные маршруты" in screen
    assert "cascade:outbound:delete:chain-1" in callbacks


def test_outbound_delete_confirmation_previews_client_route_cleanup(
    setup_cascade, monkeypatch
):
    _create_test_cascade()
    tag = "zvertbot-cascade-chain-1"
    config = {
        "inbounds": [
            {
                "tag": "vless-in",
                "protocol": "vless",
                "port": 2097,
                "settings": {
                    "clients": [
                        {
                            "email": "FIN",
                            "id": "11111111-1111-4111-8111-111111111111",
                        }
                    ]
                },
            }
        ],
        "outbounds": [
            {"tag": "direct", "protocol": "freedom"},
            build_cascade_outbound(tag=tag, **CASCADE_TEST_CONNECTION),
        ],
        "routing": {
            "rules": [
                {
                    "type": "field",
                    "inboundTag": ["vless-in"],
                    "user": ["FIN"],
                    "outboundTag": tag,
                }
            ]
        },
    }
    monkeypatch.setattr(
        cascade_module.config_manager, "load_xray_config", lambda: config
    )
    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    result = cascade_module.request_cascade_outbound_delete(
        bot, 123, call, "cascade:outbound:delete:chain-1"
    )

    assert result.show_alert is False
    preview = bot.edit_message_text.call_args.args[0]
    assert "FIN" in preview
    assert "Индивидуальные маршруты будут сняты у: FIN." in preview
    assert "по общим правилам и через выход по умолчанию" in preview


def test_cascade_assignment_screen_links_to_missing_outbound_setup(
    setup_cascade, monkeypatch
):
    chain_id, config = _prepare_route_ui_test(monkeypatch)
    config["outbounds"] = []

    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    cascade_module.show_cascade_chain_clients(
        bot, 123, call, f"cascade:chain:clients:{chain_id}"
    )

    keyboard = bot.edit_message_text.call_args.kwargs["reply_markup"]
    buttons = [button for row in keyboard.keyboard for button in row]
    setup_button = next(
        button for button in buttons if button.text == "🔌 Добавить подключение"
    )
    assert setup_button.callback_data == f"cascade:chain:configure:{chain_id}"


def test_cascade_assignment_keeps_unsafe_broad_rule_read_only(
    setup_cascade, monkeypatch
):
    route = {
        "type": "field",
        "inboundTag": ["vless-reality-50837"],
        "outboundTag": "direct",
    }
    chain_id, _config = _prepare_route_ui_test(monkeypatch, route)
    monkeypatch.setattr(
        cascade_module, "get_connection_check", lambda _id: {"success": True}
    )

    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    cascade_module.show_cascade_chain_clients(
        bot, 123, call, f"cascade:chain:clients:{chain_id}"
    )

    screen = bot.edit_message_text.call_args.args[0]
    keyboard = bot.edit_message_text.call_args.kwargs["reply_markup"]
    buttons = [button for row in keyboard.keyboard for button in row]

    assert "Автоматическая замена небезопасна" in screen
    assert not any(
        button.text.startswith(("🔁 Заменить:", "➕ Назначить:"))
        for button in buttons
    )


def test_cascade_assignment_offers_replace_for_legacy_partial_inbound_route(
    setup_cascade, monkeypatch
):
    route = {
        "type": "field",
        "inboundTag": ["vless-reality-50837"],
        "user": ["xray"],
        "outboundTag": "direct",
    }
    chain_id, config = _prepare_route_ui_test(monkeypatch, route)
    config["inbounds"].append(
        {
            "tag": "vless-reality-50838",
            "port": 50838,
            "protocol": "vless",
            "settings": {"clients": [{"id": "uuid-xray", "email": "xray"}]},
        }
    )
    monkeypatch.setattr(
        cascade_module, "get_connection_check", lambda _id: {"success": True}
    )

    bot = Mock()
    call = Mock()
    call.message.message_id = 789

    cascade_module.show_cascade_chain_clients(
        bot, 123, call, f"cascade:chain:clients:{chain_id}"
    )

    screen = bot.edit_message_text.call_args.args[0]
    keyboard = bot.edit_message_text.call_args.kwargs["reply_markup"]
    buttons = [button for row in keyboard.keyboard for button in row]

    assert "xray" in screen
    assert "назначен другой выход" in screen
    assert any(button.text.startswith("🔁 Заменить: xray") for button in buttons)


def test_confirm_delete_chain_removes_xray_outbound_and_metadata_in_one_operation(
    setup_cascade, monkeypatch
):
    _create_test_cascade()
    tag = "zvertbot-cascade-chain-1"
    original = {
        "inbounds": [
            {
                "tag": "vless-in",
                "protocol": "vless",
                "settings": {"clients": []},
            }
        ],
        "outbounds": [
            {"tag": "direct", "protocol": "freedom"},
            build_cascade_outbound(tag=tag, **CASCADE_TEST_CONNECTION),
        ],
        "routing": {"rules": []},
    }
    credentials.save_cascade_credentials(
        "chain-1", cascade_module.parse_vless_reality_link(CASCADE_TEST_VLESS_LINK)
    )
    connection_status.save_connection_check(
        "chain-1",
        {"checked_at": "2026-12-14T20:00:00Z", "success": True, "message": "OK"},
    )
    monkeypatch.setattr(
        cascade_module.config_manager, "load_xray_config", lambda: original
    )
    applied = {}

    def apply(candidate, **kwargs):
        applied["candidate"] = candidate
        kwargs["on_commit"]()
        return {"backup": "/backup/xray.json", "changed": True}

    monkeypatch.setattr("services.cascade.applier.apply_xray_config", apply)

    bot, call = Mock(), Mock()
    call.message.message_id = 789
    result = cascade_module.confirm_cascade_chain_delete(
        bot, 123, call, "cascade:chain:delete_confirm:chain-1"
    )

    assert result.text == "Каскад удалён. Резервная копия Xray: /backup/xray.json"
    assert all(item.get("tag") != tag for item in applied["candidate"]["outbounds"])
    assert "chain-1" not in repository.load_registry()["chains"]
    assert credentials.get_cascade_credentials("chain-1") is None
    assert connection_status.get_connection_check("chain-1") is None


def test_delete_cascade_keeps_metadata_when_xray_apply_fails(
    setup_cascade, monkeypatch
):
    _create_test_cascade()
    tag = "zvertbot-cascade-chain-1"
    config = {
        "inbounds": [],
        "outbounds": [
            build_cascade_outbound(tag=tag, **CASCADE_TEST_CONNECTION)
        ],
        "routing": {"rules": []},
    }
    saved_credentials = cascade_module.parse_vless_reality_link(
        CASCADE_TEST_VLESS_LINK
    )
    saved_check = {
        "checked_at": "2026-12-14T20:00:00Z",
        "success": True,
        "message": "OK",
    }
    credentials.save_cascade_credentials("chain-1", saved_credentials)
    connection_status.save_connection_check("chain-1", saved_check)
    monkeypatch.setattr(
        cascade_module.config_manager, "load_xray_config", lambda: config
    )

    def fail_apply(*_args, **_kwargs):
        raise RuntimeError("Xray restart failed")

    monkeypatch.setattr("services.cascade.applier.apply_xray_config", fail_apply)

    result = cascade_module.confirm_cascade_chain_delete(
        Mock(), 123, Mock(), "cascade:chain:delete_confirm:chain-1"
    )

    assert result.show_alert is True
    assert repository.load_registry()["chains"]["chain-1"]["name"] == "WAWA-DE"
    assert credentials.get_cascade_credentials("chain-1") == saved_credentials
    assert connection_status.get_connection_check("chain-1") == saved_check


def test_draft_owner_id_uses_integer_telegram_actor_id():
    source = Mock()
    source.from_user.id = 456

    assert cascade_module.draft_owner_id(source, 123) == 456


def test_draft_owner_id_falls_back_to_chat_for_non_integer_test_double():
    source = Mock()

    assert cascade_module.draft_owner_id(source, 123) == 123


def test_get_owned_draft_returns_only_matching_actor():
    store = {123: {"owner_id": 456, "value": "secret"}}
    owner = Mock()
    owner.from_user.id = 456
    other = Mock()
    other.from_user.id = 789

    assert cascade_module.get_owned_draft(store, 123, owner) is store[123]
    assert cascade_module.get_owned_draft(store, 123, other) is None


def test_admin_draft_lock_serializes_transitions_for_the_same_chat():
    first_entered = Event()
    release_first = Event()
    second_entered = Event()

    @admin_draft_lock(lambda chat_id, label: chat_id)
    def operation(chat_id, label):
        if label == "first":
            first_entered.set()
            release_first.wait(timeout=2)
        else:
            second_entered.set()

    first = Thread(target=operation, args=(123, "first"))
    second = Thread(target=operation, args=(123, "second"))
    first.start()
    assert first_entered.wait(timeout=1)
    second.start()

    assert not second_entered.wait(timeout=0.05)
    release_first.set()
    first.join(timeout=1)
    second.join(timeout=1)

    assert not first.is_alive()
    assert not second.is_alive()
    assert second_entered.is_set()


def test_admin_draft_lock_allows_different_chats_to_progress_concurrently():
    barrier = Barrier(2)
    errors = []

    @admin_draft_lock(lambda chat_id: chat_id)
    def operation(chat_id):
        try:
            barrier.wait(timeout=1)
        except Exception as error:
            errors.append(error)

    first = Thread(target=operation, args=(123,))
    second = Thread(target=operation, args=(456,))
    first.start()
    second.start()
    first.join(timeout=2)
    second.join(timeout=2)

    assert not first.is_alive()
    assert not second.is_alive()
    assert not errors


def test_admin_draft_lock_is_reentrant_for_nested_same_chat_calls():
    @admin_draft_lock(lambda chat_id: chat_id)
    def inner(chat_id):
        return "nested"

    @admin_draft_lock(lambda chat_id: chat_id)
    def outer(chat_id):
        return inner(chat_id)

    assert outer(123) == "nested"
