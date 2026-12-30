"""Модуль глобального состояния Telegram-бота.

Словари сообщений используются из нескольких worker threads TeleBot.
ThreadSafeDict сохраняет dict API, но сериализует доступ и возвращает
snapshot для итерации, чтобы параллельные изменения не ломали обход.
"""

import copy
import threading

_STATE_LOCK = threading.RLock()
_MISSING = object()


class ThreadSafeDict(dict):
    """A dict-compatible mapping protected by the shared state lock."""

    def __init__(self, *args, **kwargs):
        dict.__init__(self)
        self.update(*args, **kwargs)

    @staticmethod
    def _wrap(value):
        if isinstance(value, dict) and not isinstance(value, ThreadSafeDict):
            return ThreadSafeDict(value)
        return value

    def __getitem__(self, key):
        with _STATE_LOCK:
            return dict.__getitem__(self, key)

    def __setitem__(self, key, value):
        with _STATE_LOCK:
            dict.__setitem__(self, key, self._wrap(value))

    def __delitem__(self, key):
        with _STATE_LOCK:
            dict.__delitem__(self, key)

    def __contains__(self, key):
        with _STATE_LOCK:
            return dict.__contains__(self, key)

    def __len__(self):
        with _STATE_LOCK:
            return dict.__len__(self)

    def __iter__(self):
        with _STATE_LOCK:
            keys = tuple(dict.keys(self))
        return iter(keys)

    def get(self, key, default=None):
        with _STATE_LOCK:
            return dict.get(self, key, default)

    def setdefault(self, key, default=None):
        with _STATE_LOCK:
            if dict.__contains__(self, key):
                return dict.__getitem__(self, key)
            value = self._wrap(default)
            dict.__setitem__(self, key, value)
            return value

    def pop(self, key, default=_MISSING):
        with _STATE_LOCK:
            if default is _MISSING:
                return dict.pop(self, key)
            return dict.pop(self, key, default)

    def popitem(self):
        with _STATE_LOCK:
            return dict.popitem(self)

    def clear(self):
        with _STATE_LOCK:
            dict.clear(self)

    def update(self, *args, **kwargs):
        values = dict(*args, **kwargs)
        with _STATE_LOCK:
            for key, value in values.items():
                dict.__setitem__(self, key, self._wrap(value))

    def items(self):
        with _STATE_LOCK:
            return tuple(dict.items(self))

    def keys(self):
        with _STATE_LOCK:
            return tuple(dict.keys(self))

    def values(self):
        with _STATE_LOCK:
            return tuple(dict.values(self))

    def copy(self):
        with _STATE_LOCK:
            return ThreadSafeDict(dict.items(self))

    def __deepcopy__(self, memo):
        with _STATE_LOCK:
            return ThreadSafeDict(copy.deepcopy(dict(self.items()), memo))

    def __repr__(self):
        with _STATE_LOCK:
            return repr(dict(self.items()))


INPUT_REQUEST_MSGS = ThreadSafeDict()
LAST_MAIN_MENU_MSGS = ThreadSafeDict()
LAST_CLIENT_MENU_MSGS = ThreadSafeDict()
LAST_STATUS_MSGS = ThreadSafeDict()
LAST_MY_ID_MSGS = ThreadSafeDict()
LAST_MY_ID_ADMIN_MSGS = ThreadSafeDict()


def replace_message_id(chat_id, old_message_id, new_message_id):
    """Заменяет ID сообщения только в состоянии указанного Telegram-чата.

    Telegram message_id уникален лишь внутри одного чата, поэтому поиск по
    одному message_id во всех чатах может повредить чужое состояние.
    """
    with _STATE_LOCK:
        for state in (
            LAST_MAIN_MENU_MSGS,
            LAST_CLIENT_MENU_MSGS,
            LAST_STATUS_MSGS,
            LAST_MY_ID_MSGS,
        ):
            if state.get(chat_id) == old_message_id:
                state[chat_id] = new_message_id

        for admin_messages in LAST_MY_ID_ADMIN_MSGS.values():
            if isinstance(admin_messages, dict):
                if admin_messages.get(chat_id) == old_message_id:
                    admin_messages[chat_id] = new_message_id
