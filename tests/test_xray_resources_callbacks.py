from core import callback_router
from ui import keyboards


def test_xray_resource_callbacks_are_registered():
    exact = callback_router.resolve("xray:resources")
    view = callback_router.resolve("xray:resource:view:inbound:vless-main")
    delete = callback_router.resolve("xray:resource:delete:outbound:proxy-main")
    confirm = callback_router.resolve(
        "xray:resource:delete_confirm:outbound:proxy-main"
    )

    assert exact.handler.__name__ == "show_xray_resources"
    assert view.handler.__name__ == "show_xray_resource"
    assert delete.handler.__name__ == "request_xray_resource_delete"
    assert confirm.handler.__name__ == "confirm_xray_resource_delete"
    assert all(
        route.access is callback_router.CallbackAccess.ADMIN
        for route in (exact, view, delete, confirm)
    )


def test_main_menu_exposes_server_wide_xray_resources(monkeypatch):
    monkeypatch.setattr(keyboards, "get_users_list", lambda _protocol: [])
    monkeypatch.setattr(keyboards, "get_configurable_protocols", lambda: ["vless"])
    monkeypatch.setattr(keyboards, "get_installed_protocols", lambda: ["xray"])
    monkeypatch.setattr(
        keyboards,
        "get_update_info",
        lambda: {"available_version": None},
    )

    menu = keyboards.main_menu_kb()
    buttons = [button for row in menu.keyboard for button in row]
    callbacks = {button.callback_data for button in buttons}

    assert "xray:routing" in callbacks
    assert "xray:resources" in callbacks
    assert all(len(row) <= 2 for row in menu.keyboard)
