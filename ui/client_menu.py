from core.callback_prefixes import (
    CLIENT_ACCOUNT_PREFIX,
    CLIENT_STATS_PREFIX,
)
from services.bindings import get_client_bindings
from services.client_queries import get_client_menu_snapshot
from services.client_service import get_client_protocol
from ui.keyboards import client_account_kb, client_accounts_kb
from utils.helpers import escape_md

__all__ = [
    "CLIENT_ACCOUNT_PREFIX",
    "CLIENT_STATS_PREFIX",
    "get_client_account_screen",
    "get_client_list",
    "get_client_menu",
]



def get_client_list(chat_id):
    return get_client_bindings(str(chat_id))


def get_client_menu(chat_id):
    """Render the client home screen from one service-layer data snapshot."""
    snapshot = get_client_menu_snapshot(chat_id)
    client_list = list(snapshot.client_names)

    if len(client_list) == 1 and snapshot.single_client_protocol is not None:
        username = client_list[0]
        proto = snapshot.single_client_protocol
        return (
            client_account_kb(username, proto),
            f"👋 Привет, *{escape_md(username)}*!\nВыберите действие:",
            True,
        )

    return (
        client_accounts_kb(
            client_list,
            list(snapshot.vless_users),
            list(snapshot.awg_users),
            list(snapshot.hysteria_users),
            list(snapshot.naiveproxy_users),
        ),
        "👋 Привет! Выберите аккаунт:",
        False,
    )


def get_client_account_screen(username):
    proto = get_client_protocol(username)

    if proto is None:
        return None

    return (
        client_account_kb(username, proto),
        f"👤 Аккаунт: *{escape_md(username)}*\n\nВыберите действие:",
        True,
    )
