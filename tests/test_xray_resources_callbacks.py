from core import callback_router
from ui import keyboards


def test_xray_resource_callbacks_are_registered():
    exact = callback_router.resolve("xray:resources")
    inbounds = callback_router.resolve("xray:inbounds")
    outbounds = callback_router.resolve("xray:outbounds")
    inbounds_delete = callback_router.resolve("xray:inbounds:delete")
    view = callback_router.resolve("xray:resource:view:inbound:vless-main")
    outbound_view = callback_router.resolve("xray:resource:view:outbound:proxy-main")
    delete = callback_router.resolve("xray:resource:delete:outbound:proxy-main")
    edit = callback_router.resolve("xray:resource:edit:inbound:vless-main")
    edit_field = callback_router.resolve("xray:resource:edit_field:abcdef")
    edit_confirm = callback_router.resolve("xray:resource:edit_confirm")
    edit_cancel = callback_router.resolve("xray:resource:edit_cancel")
    add_inbound = callback_router.resolve("xray:resource:add_inbound")
    add_inbound_template = callback_router.resolve(
        "xray:resource:add_inbound:template:0"
    )
    add_inbound_confirm = callback_router.resolve("xray:resource:add_inbound:confirm")
    add = callback_router.resolve("xray:resource:add_outbound")
    add_type = callback_router.resolve("xray:resource:add_outbound:type:freedom")
    add_confirm = callback_router.resolve("xray:resource:add_outbound:confirm")
    confirm = callback_router.resolve(
        "xray:resource:delete_confirm:outbound:proxy-main"
    )

    assert exact.handler.__name__ == "show_xray_resources"
    assert inbounds.handler.__name__ == "show_xray_inbounds"
    assert outbounds.handler.__name__ == "show_xray_outbounds"
    assert inbounds_delete.handler.__name__ == "show_xray_inbound_delete_list"
    assert view.handler.__name__ == "show_xray_resource"
    assert outbound_view.handler.__name__ == "show_xray_resource"
    assert delete.handler.__name__ == "request_xray_resource_delete"
    assert confirm.handler.__name__ == "confirm_xray_resource_delete"
    assert edit.handler.__name__ == "start_edit_resource"
    assert edit_field.handler.__name__ == "handle_edit_resource_field"
    assert edit_confirm.handler.__name__ == "confirm_edit_resource"
    assert edit_cancel.handler.__name__ == "cancel_edit_resource"
    assert add_inbound.handler.__name__ == "start_add_inbound"
    assert add_inbound_template.handler.__name__ == "handle_add_inbound_template"
    assert add_inbound_confirm.handler.__name__ == "confirm_add_inbound"
    assert add.handler.__name__ == "start_add_outbound"
    assert add_type.handler.__name__ == "handle_add_outbound_type"
    assert add_confirm.handler.__name__ == "confirm_add_outbound"
    assert all(
        route.access is callback_router.CallbackAccess.ADMIN
        for route in (
            exact, inbounds, outbounds, inbounds_delete, view, outbound_view,
            delete, confirm, edit,
            edit_field, edit_confirm,
            edit_cancel, add_inbound, add_inbound_template,
            add_inbound_confirm, add, add_type, add_confirm,
        )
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

    menu = keyboards.main_menu_kb(\n        total_clients=0,\n        configurable_protocols=['vless'],\n        installed_protocols=['xray'],\n        available_version=None,\n    )
    buttons = [button for row in menu.keyboard for button in row]
    callbacks = {button.callback_data for button in buttons}

    assert "xray:routing" not in callbacks
    assert "xray:resources" in callbacks
    assert all(len(row) <= 2 for row in menu.keyboard)
