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
from core.callback_registry import resolve as _resolve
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
    """Return exact routes from the public router index."""
    return dict(EXACT_ROUTES)


def all_prefixes():
    """Return prefix routes from the public router index."""
    return {route.pattern: route for route in PREFIX_ROUTES}


def resolve(data: str) -> CallbackRoute | None:
    """Resolve through the canonical registry algorithm."""
    return _resolve(
        data,
        exact_routes=EXACT_ROUTES,
        prefix_routes=PREFIX_ROUTES,
    )


def get(data: str):
    """Return the handler for a callback resolved by this facade."""
    route = resolve(data)
    return route.handler if route else None


def register_callback_router(bot):
    """Register the single callback router with TeleBot."""
    return register_callback_dispatcher(
        bot,
        resolve_callback=resolve,
        authorize_callback=authorize,
        record_stat_action=record_stat_action,
        logger=logger,
        safe_answer_callback=safe_answer_callback,
    )
