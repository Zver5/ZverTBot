"""binding routes declarations."""

from core.callback_types import (
    CallbackAccess,
    CallbackRoute,
)
from handlers.admin.bindings import handle_bindings_part2_callback

BINDING_ROUTES = (
    # ------------------------------------------------------
    # Bindings
    # ------------------------------------------------------
    CallbackRoute(
        "bindings_menu",
        handle_bindings_part2_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "bindings_pending",
        handle_bindings_part2_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "bindings_active",
        handle_bindings_part2_callback,
        CallbackAccess.ADMIN,
    ),
)
