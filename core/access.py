"""
Проверка прав доступа.

Централизованные функции проверки ролей пользователей.
"""

from config.secrets import ADMIN_CHATS
from data.storage import load_client_bindings
from services.bindings import normalize_bindings_list
from utils.logger import logger


def get_client_accounts(chat_id):
    """
    Возвращает список всех аккаунтов пользователя.
    """
    bindings = load_client_bindings()
    return normalize_bindings_list(bindings.get(str(chat_id)))


def is_admin(chat_id):
    """
    Проверка администратора.
    """
    return str(chat_id) in [str(x) for x in ADMIN_CHATS]


def is_client(chat_id):
    """
    Есть ли хотя бы один привязанный аккаунт.
    """
    return bool(get_client_accounts(chat_id))


def is_admin_actor(chat_id, user_id, bot):
    """
    Проверяет не только allowlist чата, но и фактическую роль отправителя.

    Для личного чата Telegram chat_id совпадает с user_id. Для группового
    админского чата требуется подтверждение статуса administrator/creator
    через Telegram API. При ошибке проверки доступ закрывается.
    """
    if not is_admin(chat_id) or user_id is None:
        return False

    if str(chat_id) == str(user_id):
        return True

    try:
        member = bot.get_chat_member(chat_id, user_id)
    except Exception:
        logger.warning(
            "access.admin_actor_check_failed | chat_id=%s | user_id=%s",
            chat_id,
            user_id,
            exc_info=True,
        )
        return False

    return getattr(member, "status", None) in {"administrator", "creator"}
