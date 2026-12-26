"""Combined callback registry and ordered route lookup indexes."""

from core.callback_routes.bindings import BINDING_ROUTES
from core.callback_routes.clients import CLIENT_ROUTES
from core.callback_routes.management import MANAGEMENT_ROUTES
from core.callback_routes.navigation import NAVIGATION_ROUTES
from core.callback_routes.system import SYSTEM_ROUTES
from core.callback_types import CallbackRoute


CALLBACK_ROUTES = (
    *NAVIGATION_ROUTES,
    *SYSTEM_ROUTES,
    *BINDING_ROUTES,
    *MANAGEMENT_ROUTES,
    *CLIENT_ROUTES,
)

# ==========================================================
# INDEXES
# ==========================================================

def _build_exact_index() -> dict[str, CallbackRoute]:
    """Построить индекс exact-маршрутов из единого registry."""
    return {route.pattern: route for route in CALLBACK_ROUTES if not route.prefix}

def _build_prefix_index() -> tuple[CallbackRoute, ...]:
    """Построить индекс prefix-маршрутов из единого registry."""
    return tuple(
        sorted(
            (route for route in CALLBACK_ROUTES if route.prefix),
            key=lambda route: len(route.pattern),
            reverse=True,
        )
    )

EXACT_ROUTES = _build_exact_index()
PREFIX_ROUTES = _build_prefix_index()

# ==========================================================
# REGISTRY VIEWS
# ==========================================================

def all_callbacks() -> dict[str, CallbackRoute]:
    """Вернуть exact-маршруты."""
    return dict(EXACT_ROUTES)

def all_prefixes() -> dict[str, CallbackRoute]:
    """Вернуть prefix-маршруты."""
    return {route.pattern: route for route in PREFIX_ROUTES}

# ==========================================================
# ROUTING
# ==========================================================

def resolve(data: str) -> CallbackRoute | None:
    """
    Найти полный маршрут callback.

    Exact всегда проверяется первым.
    Затем prefix в порядке длины от большего к меньшему.
    """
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

