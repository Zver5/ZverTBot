"""Shared types for Telegram callback routing."""

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum


class CallbackAccess(str, Enum):
    """Политика доступа callback-маршрута."""

    PUBLIC = "public"
    CLIENT = "client"
    ADMIN = "admin"
    CLIENT_OR_ADMIN = "client_or_admin"


@dataclass(frozen=True)
class CallbackRoute:
    """Полное описание callback-маршрута."""

    pattern: str
    handler: Callable
    access: CallbackAccess
    prefix: bool = False
