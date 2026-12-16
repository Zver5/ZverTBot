from unittest.mock import Mock, patch

import handlers.admin.cascade as cascade_module
import services.xray.config_manager as config_manager


def test_cascade_chain_list_has_no_delete_buttons():
    keyboard = cascade_module.cascade_chains_kb(
        [{"id": "chain-1", "name": "Test chain"}]
    )

    callbacks = [
        button.callback_data
        for row in keyboard.keyboard
        for button in row
    ]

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
    cascade_module.CASCADE_CHAIN_DRAFTS[123] = {"name": "Test chain"}

    try:
        result = cascade_module.handle_cascade_chain_entry_callback(
            Mock(), 123, Mock(), "cascade:chain:entry:dual"
        )
    finally:
        cascade_module.CASCADE_CHAIN_DRAFTS.pop(123, None)

    assert result.show_alert is True
    assert "нет другого узла" in result.text
    assert "должны быть разными" in result.text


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
