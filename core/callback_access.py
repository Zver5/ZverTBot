"""Authorization policies for resolved Telegram callback routes."""

from core.callback_prefixes import (
    CLIENT_ACCOUNT_PREFIX,
    CLIENT_STATS_PREFIX,
    QR_SELECT_PREFIX,
)
from core.callback_types import CallbackAccess, CallbackRoute
from core.navigation import CLIENT_CONF_CALLBACK_PREFIX, CLIENT_CONF_RU_CALLBACK_PREFIX


def authorize(
    chat_id: int,
    route: CallbackRoute,
    data: str = "",
    actor_id: int | None = None,
    bot=None,
) -> bool:
    """Проверить доступ к уже найденному callback-маршруту."""
    if route.access is CallbackAccess.PUBLIC:
        return True

    from core.access import is_admin, is_admin_actor, is_client

    if route.access is CallbackAccess.ADMIN:
        return is_admin_actor(chat_id, actor_id, bot)

    if route.access is CallbackAccess.CLIENT_OR_ADMIN:
        if is_admin(chat_id):
            return is_admin_actor(chat_id, actor_id, bot)
        # Telegram group/supergroup chat IDs are not the actor's user ID.
        # Client bindings are accepted only in the actor's private chat.
        if actor_id is None or str(chat_id) != str(actor_id):
            return False
        if not is_client(chat_id):
            return False

        if route.prefix and route.pattern == QR_SELECT_PREFIX:
            payload = data.removeprefix(QR_SELECT_PREFIX)
            if payload.endswith("_both"):
                username = payload[:-5]
            elif "*" in payload:
                username, _ = payload.rsplit("*", 1)
            else:
                username = payload

            if not username:
                return False

            from services.bindings import get_client_bindings

            return username in get_client_bindings(str(chat_id))

        return True

    if route.access is CallbackAccess.CLIENT:
        # Never authorize a client by a group chat ID: every group member
        # can see callbacks and would otherwise inherit the group's binding.
        if actor_id is None or str(chat_id) != str(actor_id):
            return False
        if not is_client(chat_id):
            return False

        if route.prefix and route.pattern in {
            CLIENT_ACCOUNT_PREFIX,
            CLIENT_STATS_PREFIX,
            CLIENT_CONF_CALLBACK_PREFIX,
            CLIENT_CONF_RU_CALLBACK_PREFIX,
        }:
            username = data.removeprefix(route.pattern)
            if not username:
                return False

            from services.bindings import get_client_bindings

            return username in get_client_bindings(str(chat_id))

        return True

    return False
