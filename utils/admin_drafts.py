# ruff: noqa: I001

import functools
import threading
import weakref


_DRAFT_LOCKS = weakref.WeakValueDictionary()
_DRAFT_LOCKS_GUARD = threading.threading.RLock()


def admin_draft_lock(chat_id_getter):
    """Serialize draft transitions per chat without blocking other chats."""

    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            chat_id = chat_id_getter(*args, **kwargs)
            with _DRAFT_LOCKS_GUARD:
                lock = _DRAFT_LOCKS.get(chat_id)
                if lock is None:
                    lock = RLock()
                    _DRAFT_LOCKS[chat_id] = lock
            with lock:
                return func(*args, **kwargs)

        return wrapper

    return decorator


def draft_owner_id(source, chat_id):
    """Return the initiating Telegram user ID, falling back to the chat ID."""
    user = getattr(source, "from_user", None)
    actor_id = getattr(user, "id", None)
    if isinstance(actor_id, int) and not isinstance(actor_id, bool):
        return actor_id
    return chat_id


def get_owned_draft(store, chat_id, source):
    """Return a draft only when the incoming Telegram actor owns it."""
    draft = store.get(chat_id)
    if draft is None:
        return None
    if draft.get("owner_id") != draft_owner_id(source, chat_id):
        return None
    return draft
