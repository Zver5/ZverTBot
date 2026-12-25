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
