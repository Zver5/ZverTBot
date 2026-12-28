from unittest.mock import Mock, patch

import handlers.admin.cascade as cascade_module
import services.xray.config_manager as config_manager


def test_cascade_chain_list_has_no_delete_buttons():
    keyboard = cascade_module.cascade_chains_kb(
        [{"id": "chain-1", "name": "Test chain"}]
    )

    callbacks = [button.callback_data for row in keyboard.keyboard for button in row]

    assert "cascade:chain:view:chain-1" in callbacks
    assert "cascade:chain:delete:chain-1" not in callbacks


def test_entry_selection_explains_that_exit_must_be_another_node(monkeypatch):
    monkeypatch.setattr(cascade_module, "is_admin", lambda _cid: True)
    monkeypatch.setattr(
        cascade_module,
        "load_registry",
        lambda: {
            "nodes": {
                "dual": {
                    "id": "dual",
                    "name": "Dual role",
                    "roles": ["entry", "exit"],
                }
            }
        },
    )
    cascade_module.CASCADE_CHAIN_DRAFTS[123] = {
        "owner_id": 123,
        "stage": "entry",
        "name": "Test chain",
    }

    try:
        result = cascade_module.handle_cascade_chain_entry_callback(
            Mock(), 123, Mock(), "cascade:chain:entry:dual"
        )
    finally:
        cascade_module.CASCADE_CHAIN_DRAFTS.pop(123, None)

    assert result.show_alert is True
    assert "нет другого сервера" in result.text
    assert "должны различаться" in result.text


def test_xray_candidate_validation_logs_stdout_and_stderr(tmp_path, monkeypatch):
    monkeypatch.setattr(config_manager, "XRAY_CONF", tmp_path / "config.json")
    result = type(
        "Result",
        (),
        {
            "returncode": 1,
            "stdout": "stdout diagnostic",
            "stderr": "stderr diagnostic",
        },
    )()

    with (
        patch(
            "services.xray.config_manager.subprocess.run",
            return_value=result,
        ),
        patch("services.xray.config_manager.logger.error") as log_error,
    ):
        assert (
            config_manager.validate_xray_config(
                {"inbounds": [{"protocol": "vless", "settings": {"clients": []}}]}
            )
            is False
        )

    log_error.assert_called_once()
    assert "returncode=%s | stdout=%s | stderr=%s" in log_error.call_args.args[0]
    assert log_error.call_args.args[1:] == (
        1,
        "stdout diagnostic",
        "stderr diagnostic",
    )



def test_cascade_list_uses_uniform_entry_exit_and_status_card(monkeypatch):
    monkeypatch.setattr(cascade_module, "is_admin", lambda _cid: True)
    monkeypatch.setattr(
        cascade_module,
        "load_registry",
        lambda: {
            "chains": {
                "chain-1": {
                    "id": "chain-1",
                    "name": "F3DE → TR",
                    "node_ids": ["entry-1", "exit-1"],
                }
            },
            "nodes": {
                "entry-1": {"id": "entry-1", "name": "F3DE", "location": "DE"},
                "exit-1": {"id": "exit-1", "name": "TR", "location": "TR"},
            },
        },
    )
    monkeypatch.setattr(cascade_module, "_cascade_outbound_state", lambda _id: True)
    monkeypatch.setattr(
        cascade_module, "_cascade_assigned_clients", lambda _id: ["alice"]
    )
    bot = Mock()
    call = Mock()
    call.message.message_id = 321

    result = cascade_module.show_cascade_chains(
        bot, 123, call, "cascade:chains"
    )

    screen = bot.edit_message_text.call_args.args[0]
    assert result.text is None
    assert "🔀 <b>Список VPN-каскадов</b>" in screen
    assert "1. <b>🔀 🇩🇪 F3DE → 🇹🇷 TR</b>" in screen
    assert "👥 Используют: <code>alice</code>" in screen
    assert "Входной сервер:" not in screen
    assert "Выходной сервер:" not in screen
    assert "Частично включена" not in screen
    assert "1 из 2" not in screen
