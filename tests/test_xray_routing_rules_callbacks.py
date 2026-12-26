from core import callback_router


def test_xray_routing_rule_callbacks_are_registered_and_admin_only():
    cases = {
        "xray:routing:rules": "show_routing_rules",
        "xray:routing:rule:add": "start_add_rule",
        "xray:routing:rule:add_confirm": "confirm_rule_change",
        "xray:routing:rule:edit_confirm": "confirm_rule_change",
        "xray:routing:rule:delete_confirm": "confirm_delete_rule",
        "xray:routing:rule:move_confirm": "confirm_move_rule",
        "xray:routing:rule:cancel": "cancel_rule_operation",
        "xray:routing:rule:edit:abc123": "start_edit_rule",
        "xray:routing:rule:delete:abc123": "request_delete_rule",
        "xray:routing:rule:move:abc123:2": "request_move_rule",
    }
    for callback, expected in cases.items():
        route = callback_router.resolve(callback)
        assert route is not None
        assert route.handler.__name__ == expected
        assert route.access is callback_router.CallbackAccess.ADMIN
