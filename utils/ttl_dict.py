"""Thread-safe dictionary with fixed TTL per key assignment."""

import math
import time
from threading import RLock


class TTLDict(dict):
    """dict-like TTL storage.

    A key expires ttl seconds after its most recent assignment. Mutating a
    stored value in place does not refresh its TTL; assign it again to refresh.
    Mapping operations are protected by a re-entrant lock. Iteration and
    keys/items/values views are stable snapshots, not live dict views. Mutable
    objects stored as values still require caller-side synchronization.
    """

    def __init__(self, ttl=1800, clock=None):
        if (
            isinstance(ttl, bool)
            or not isinstance(ttl, (int, float))
            or not math.isfinite(ttl)
            or ttl <= 0
        ):
            raise ValueError("ttl must be a positive finite number")
        if clock is not None and not callable(clock):
            raise TypeError("clock must be callable")

        super().__init__()
        self.ttl = ttl
        self._clock = clock if clock is not None else time.monotonic
        self._timestamps = {}
        self._lock = RLock()

    def _cleanup(self):
        with self._lock:
            now = self._clock()
            expired = [
                key
                for key, timestamp in tuple(self._timestamps.items())
                if now - timestamp >= self.ttl
            ]

            for key in expired:
                dict.pop(self, key, None)
                self._timestamps.pop(key, None)

    def __setitem__(self, key, value):
        with self._lock:
            self._cleanup()
            timestamp = self._clock()
            dict.__setitem__(self, key, value)
            self._timestamps[key] = timestamp

    def __getitem__(self, key):
        with self._lock:
            self._cleanup()
            return dict.__getitem__(self, key)

    def get(self, key, default=None):
        with self._lock:
            self._cleanup()
            return dict.get(self, key, default)

    def __contains__(self, key):
        with self._lock:
            self._cleanup()
            return dict.__contains__(self, key)

    def keys(self):
        with self._lock:
            self._cleanup()
            return dict(dict.items(self)).keys()

    def items(self):
        with self._lock:
            self._cleanup()
            return dict(dict.items(self)).items()

    def values(self):
        with self._lock:
            self._cleanup()
            return dict(dict.items(self)).values()

    def __iter__(self):
        with self._lock:
            self._cleanup()
            return iter(tuple(dict.keys(self)))

    def __len__(self):
        with self._lock:
            self._cleanup()
            return dict.__len__(self)

    def __reversed__(self):
        with self._lock:
            self._cleanup()
            return iter(tuple(reversed(tuple(dict.keys(self)))))

    def pop(self, key, *args):
        if len(args) > 1:
            raise TypeError(f"pop expected at most 2 arguments, got {len(args) + 1}")
        with self._lock:
            self._cleanup()
            self._timestamps.pop(key, None)
            return dict.pop(self, key, *args)

    def popitem(self):
        with self._lock:
            self._cleanup()
            key, value = dict.popitem(self)
            self._timestamps.pop(key, None)
            return key, value

    def __delitem__(self, key):
        with self._lock:
            self._cleanup()
            dict.__delitem__(self, key)
            self._timestamps.pop(key, None)

    def clear(self):
        with self._lock:
            dict.clear(self)
            self._timestamps.clear()

    def setdefault(self, key, default=None):
        with self._lock:
            self._cleanup()
            if dict.__contains__(self, key):
                return dict.__getitem__(self, key)
            self[key] = default
            return default

    def update(self, other=(), /, **kwargs):
        with self._lock:
            self._cleanup()
            if hasattr(other, "keys"):
                for key in other.keys():
                    self[key] = other[key]
            else:
                for key, value in other:
                    self[key] = value
            for key, value in kwargs.items():
                self[key] = value

    def copy(self):
        with self._lock:
            self._cleanup()
            return dict(dict.items(self))

    def __ior__(self, other):
        self.update(other)
        return self

    @classmethod
    def fromkeys(cls, iterable, value=None):
        result = cls()
        for key in iterable:
            result[key] = value
        return result

    def __repr__(self):
        with self._lock:
            self._cleanup()
            return dict.__repr__(self)
