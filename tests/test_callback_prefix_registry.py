"""Regression tests for canonical dynamic callback prefixes."""

from core.callback_prefixes import (
    ADMIN_CLOSE_TICKET_PREFIX,
    ADMIN_CLOSED_PAGE_PREFIX,
    ADMIN_CLOSED_TICKET_PREFIX,
    ADMIN_REPLY_TICKET_PREFIX,
    APPROVE_BIND_PREFIX,
    ASK_DELETE_PREFIX,
    BIND_EXISTING_PREFIX,
    CLIENT_ACCOUNT_PREFIX,
    CLIENT_STATS_PREFIX,
    CONF_PREFIX,
    CONFIRM_DELETE_PREFIX,
    CONFIRM_ROTATE_HYSTERIA_PREFIX,
    DO_BIND_PREFIX,
    GET_PASSPORT_FILE_PREFIX,
    MTR_TARGET_PREFIX,
    QR_PREFIX,
    QR_SELECT_PREFIX,
    REJECT_BIND_PREFIX,
    ROTATE_HYSTERIA_PREFIX,
    SSH_DELETE_CONFIRM_PREFIX,
    SSH_DELETE_FINAL_PREFIX,
    STATS_PREFIX,
    TICKET_REPLY_CANCEL_PREFIX,
    TICKET_REPLY_PREFIX,
    UNBIND_CONFIRM_PREFIX,
    UNBIND_SELECT_PREFIX,
    XRAY_BALANCER_VIEW_PREFIX,
)
from core.callback_router import resolve


def test_canonical_dynamic_prefixes_keep_their_registered_routes():
    cases = (
        (QR_PREFIX, "qr:vless:alice"),
        (QR_SELECT_PREFIX, "qr_select_alice_both"),
        (CONF_PREFIX, "conf:vless:alice"),
        (ASK_DELETE_PREFIX, "ask_del:vless:alice"),
        (CONFIRM_DELETE_PREFIX, "confirm_del:vless:alice"),
        (ROTATE_HYSTERIA_PREFIX, "rotate_hysteria:alice"),
        (CONFIRM_ROTATE_HYSTERIA_PREFIX, "confirm_rotate_hysteria:alice"),
        (CLIENT_ACCOUNT_PREFIX, "client:account:alice"),
        (CLIENT_STATS_PREFIX, "client:stats:alice"),
        (XRAY_BALANCER_VIEW_PREFIX, "xray:balancer:view:abc"),
        (GET_PASSPORT_FILE_PREFIX, "get_passport_file:report.txt"),
        (ADMIN_REPLY_TICKET_PREFIX, "admin_reply_ticket:123"),
        (ADMIN_CLOSE_TICKET_PREFIX, "admin_close_ticket:123"),
        (TICKET_REPLY_PREFIX, "ticket_reply:123"),
        (ADMIN_CLOSED_PAGE_PREFIX, "admin_closed_page:1"),
        (ADMIN_CLOSED_TICKET_PREFIX, "admin_closed_ticket:123"),
        (TICKET_REPLY_CANCEL_PREFIX, "ticket_reply_cancel:123"),
        (APPROVE_BIND_PREFIX, "approve_bind_123"),
        (REJECT_BIND_PREFIX, "reject_bind_123"),
        (DO_BIND_PREFIX, "do_bind_123"),
        (BIND_EXISTING_PREFIX, "bind_existing_123"),
        (UNBIND_SELECT_PREFIX, "unbind_select_123"),
        (UNBIND_CONFIRM_PREFIX, "unbind_confirm_123"),
        (STATS_PREFIX, "stats_vless_alice"),
        (MTR_TARGET_PREFIX, "mtr_target_1.1.1.1"),
        (SSH_DELETE_CONFIRM_PREFIX, "ssh_delete_confirm_key"),
        (SSH_DELETE_FINAL_PREFIX, "ssh_delete_final_key"),
    )
    for prefix, callback_data in cases:
        route = resolve(callback_data)
        assert route is not None, callback_data
        assert route.pattern == prefix
