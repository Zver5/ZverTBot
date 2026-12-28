"""
Проверка прав доступа.

Централизованные функции проверки ролей пользователей.
"""

import threading
import time
from collections import OrderedDict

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


# Positive-only cache: an administrator demotion can remain effective for
# at most this short TTL. Telegram API failures and non-admin results are
# deliberately never cached.
_ADMIN_ACTOR_CACHE_TTL_SECONDS = 30
_ADMIN_ACTOR_CACHE_MAX_ENTRIES = 1024
_ADMIN_ACTOR_MAX_INFLIGHT = 128
_ADMIN_ACTOR_SINGLE_FLIGHT_WAIT_SECONDS = 5.0
_admin_actor_cache: OrderedDict[tuple[object, str, str], float] = OrderedDict()
_admin_actor_inflight: dict[tuple[object, str, str], threading.Event] = {}
_admin_actor_cache_lock = threading.Lock()


def clear_admin_actor_cache() -> None:
    """Clear cached group-admin decisions (useful after explicit role changes)."""
    with _admin_actor_cache_lock:
        _admin_actor_cache.clear()


def _is_cached_group_admin(chat_id, user_id, bot) -> bool:
    key = (bot, str(chat_id), str(user_id))
    now = time.monotonic()
    with _admin_actor_cache_lock:
        expires_at = _admin_actor_cache.get(key)
        if expires_at is None:
            return False
        if expires_at <= now:
            del _admin_actor_cache[key]
            return False
        _admin_actor_cache.move_to_end(key)
        return True


def _cache_group_admin(chat_id, user_id, bot) -> None:
    key = (bot, str(chat_id), str(user_id))
    expires_at = time.monotonic() + _ADMIN_ACTOR_CACHE_TTL_SECONDS
    with _admin_actor_cache_lock:
        _admin_actor_cache[key] = expires_at
        _admin_actor_cache.move_to_end(key)
        while len(_admin_actor_cache) > _ADMIN_ACTOR_CACHE_MAX_ENTRIES:
            _admin_actor_cache.popitem(last=False)


def is_admin_actor(chat_id, user_id, bot):
    """
    Проверяет allowlist чата и фактическую роль отправителя.

    В личном чате chat_id совпадает с user_id. В группах роль проверяется
    через Telegram API. Только положительный результат кэшируется на 30 секунд:
    отзыв прав не блокируется долгим TTL, а ошибки и обычные участники
    всегда перепроверяются. Ошибка Telegram API закрывает доступ.
    """
    if not is_admin(chat_id) or user_id is None:
        return False

    if str(chat_id) == str(user_id):
        return True

    key = (bot, str(chat_id), str(user_id))
    now = time.monotonic()

    with _admin_actor_cache_lock:
        expires_at = _admin_actor_cache.get(key)
        if expires_at is not None and expires_at > now:
            _admin_actor_cache.move_to_end(key)
            return True
        if expires_at is not None:
            del _admin_actor_cache[key]

        event = _admin_actor_inflight.get(key)
        if event is None:
            if len(_admin_actor_inflight) >= _ADMIN_ACTOR_MAX_INFLIGHT:
                return False
            event = threading.Event()
            _admin_actor_inflight[key] = event
            is_leader = True
        else:
            is_leader = False

    if not is_leader:
        if not event.wait(_ADMIN_ACTOR_SINGLE_FLIGHT_WAIT_SECONDS):
            return False
        return _is_cached_group_admin(chat_id, user_id, bot)

    try:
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

        is_group_admin = getattr(member, "status", None) in {
            "administrator",
            "creator",
        }
        if is_group_admin:
            _cache_group_admin(chat_id, user_id, bot)
        return is_group_admin
    finally:
        with _admin_actor_cache_lock:
            if _admin_actor_inflight.get(key) is event:
                del _admin_actor_inflight[key]
            event.set()
