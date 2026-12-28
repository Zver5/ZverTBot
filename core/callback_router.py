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
    all_callbacks,
    all_prefixes,
    resolve,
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


def get(data: str):
    """Find the callback handler through the canonical registry."""
    from core.callback_registry import get as get_callback

    return get_callback(data)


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
