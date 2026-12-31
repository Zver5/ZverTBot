"""Async administrator-actor verification for the aiogram runtime.

The cache is positive-only: Telegram errors and non-admin results are never
cached. Concurrent misses for the same chat/user share one Telegram API call.
"""

from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from typing import Any

from aiogram import Bot

from config.secrets import ADMIN_CHATS
from utils.logger import logger

_ADMIN_ACTOR_CACHE_TTL_SECONDS = 30.0
_ADMIN_ACTOR_CACHE_MAX_ENTRIES = 1024
_ADMIN_ACTOR_MAX_INFLIGHT = 128
_ADMIN_ACTOR_SINGLE_FLIGHT_WAIT_SECONDS = 5.0

_CacheKey = tuple[int, str, str]
_admin_actor_cache: OrderedDict[_CacheKey, float] = OrderedDict()
_admin_actor_inflight: dict[_CacheKey, asyncio.Future[bool]] = {}
_admin_actor_cache_lock = asyncio.Lock()
_admin_actor_cache_generation = 0


def _is_allowlisted_chat(chat_id: Any) -> bool:
    return str(chat_id) in {str(value) for value in ADMIN_CHATS}


def _cached_group_admin(key: _CacheKey, now: float) -> bool:
    expires_at = _admin_actor_cache.get(key)
    if expires_at is None:
        return False
    if expires_at <= now:
        _admin_actor_cache.pop(key, None)
        return False
    _admin_actor_cache.move_to_end(key)
    return True


def _store_group_admin(key: _CacheKey) -> None:
    _admin_actor_cache[key] = time.monotonic() + _ADMIN_ACTOR_CACHE_TTL_SECONDS
    _admin_actor_cache.move_to_end(key)
    while len(_admin_actor_cache) > _ADMIN_ACTOR_CACHE_MAX_ENTRIES:
        _admin_actor_cache.popitem(last=False)


async def clear_admin_actor_cache() -> None:
    """Invalidate cached and in-flight positive decisions after a role change."""
    global _admin_actor_cache_generation
    async with _admin_actor_cache_lock:
        _admin_actor_cache_generation += 1
        _admin_actor_cache.clear()


async def is_admin_actor(
    chat_id: int | str,
    user_id: int | str | None,
    bot: Bot,
) -> bool:
    """Check chat allowlist and the actor's current Telegram administrator role.

    Private chats are accepted when the actor and chat IDs match. Group
    membership is checked through aiogram; failures, overload and follower
    timeouts fail closed.
    """
    if not _is_allowlisted_chat(chat_id) or user_id is None:
        return False
    if str(chat_id) == str(user_id):
        return True

    key: _CacheKey = (id(bot), str(chat_id), str(user_id))
    loop = asyncio.get_running_loop()

    async with _admin_actor_cache_lock:
        generation = _admin_actor_cache_generation
        if _cached_group_admin(key, time.monotonic()):
            return True

        future = _admin_actor_inflight.get(key)
        if future is None:
            if len(_admin_actor_inflight) >= _ADMIN_ACTOR_MAX_INFLIGHT:
                return False
            future = loop.create_future()
            _admin_actor_inflight[key] = future
            is_leader = True
        else:
            is_leader = False

    if not is_leader:
        try:
            return await asyncio.wait_for(
                asyncio.shield(future),
                timeout=_ADMIN_ACTOR_SINGLE_FLIGHT_WAIT_SECONDS,
            )
        except TimeoutError:
            return False

    is_group_admin = False
    try:
        member = await bot.get_chat_member(chat_id, user_id)
        is_group_admin = getattr(member, "status", None) in {
            "administrator",
            "creator",
        }
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.warning(
            "access.admin_actor_check_failed | chat_id=%s | user_id=%s",
            chat_id,
            user_id,
            exc_info=True,
        )
        return False
    finally:
        async with _admin_actor_cache_lock:
            if generation != _admin_actor_cache_generation:
                is_group_admin = False
            if is_group_admin:
                _store_group_admin(key)
            if _admin_actor_inflight.get(key) is future:
                _admin_actor_inflight.pop(key, None)
            if not future.done():
                future.set_result(is_group_admin)

    return is_group_admin
