"""Public compatibility facade for callback routing.

Keep imports from core.callback_router stable while implementation details
are split into types, registry, access and dispatcher modules.
"""

from core.callback_access import authorize
from core.callback_dispatcher import register_callback_dispatcher
from core.callback_registry import (
    CALLBACK_ROUTES,
    EXACT_ROUTES,
    PREFIX_ROUTES,
)
from core.callback_response import CallbackResponse
from core.callback_types import CallbackAccess, CallbackRoute
from data.storage import record_stat_action
from utils.helpers import safe_answer_callback
from utils.logger import logger

__all__ = [
    "CALLBACK_ROUTES",
    "EXACT_ROUTES",
    "PREFIX_ROUTES",
    "CallbackAccess",
    "CallbackResponse",
    "CallbackRoute",
    "all_callbacks",
    "all_prefixes",
    "authorize",
    "get",
    "register_callback_router",
    "resolve",
]


def all_callbacks():
    """Вернуть exact-маршруты из публичного индекса роутера."""
    return dict(EXACT_ROUTES)


def all_prefixes():
    """Вернуть prefix-маршруты из публичного индекса роутера."""
    return {route.pattern: route for route in PREFIX_ROUTES}


def resolve(data: str) -> CallbackRoute | None:
    """Найти exact-маршрут или наиболее специфичный prefix-маршрут."""
    route = EXACT_ROUTES.get(data)
    if route is not None:
        return route

    for route in PREFIX_ROUTES:
        if data.startswith(route.pattern):
            return route

    return None


def get(data: str):
    """Найти обработчик callback."""
    route = resolve(data)
    return route.handler if route else None


def register_callback_router(bot):
    """Зарегистрировать единый callback-router в TeleBot."""
    return register_callback_dispatcher(
        bot,
        resolve_callback=resolve,
        authorize_callback=authorize,
        record_stat_action=record_stat_action,
        logger=logger,
        safe_answer_callback=safe_answer_callback,
    )
