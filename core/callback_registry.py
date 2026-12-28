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


def _handler_name(route: CallbackRoute) -> str:
    """Return a stable, useful handler label for registry errors."""
    handler = route.handler
    module = getattr(handler, "__module__", type(handler).__module__)
    name = getattr(
        handler,
        "__qualname__",
        getattr(handler, "__name__", type(handler).__qualname__),
    )
    return f"{module}.{name}"


def _assert_unique_patterns(routes, *, route_kind: str) -> None:
    """Reject duplicate patterns instead of silently choosing one handler."""
    seen: dict[str, CallbackRoute] = {}

    for route in routes:
        previous = seen.get(route.pattern)
        if previous is not None:
            raise ValueError(
                f"Duplicate {route_kind} callback route {route.pattern!r}: "
                f"{_handler_name(previous)} and {_handler_name(route)}"
            )
        seen[route.pattern] = route


# ==========================================================
# INDEXES
# ==========================================================


def _build_exact_index(routes=CALLBACK_ROUTES) -> dict[str, CallbackRoute]:
    """Build the exact-route index and fail on ambiguous declarations."""
    exact_routes = tuple(route for route in routes if not route.prefix)
    _assert_unique_patterns(exact_routes, route_kind="exact")
    return {route.pattern: route for route in exact_routes}


def _build_prefix_index(routes=CALLBACK_ROUTES) -> tuple[CallbackRoute, ...]:
    """Build the prefix index, rejecting duplicates and prioritizing specificity."""
    prefix_routes = tuple(route for route in routes if route.prefix)
    _assert_unique_patterns(prefix_routes, route_kind="prefix")
    return tuple(
        sorted(
            prefix_routes,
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
    """Return exact routes."""
    return dict(EXACT_ROUTES)


def all_prefixes() -> dict[str, CallbackRoute]:
    """Return prefix routes."""
    return {route.pattern: route for route in PREFIX_ROUTES}


# ==========================================================
# ROUTING
# ==========================================================


def resolve(
    data: str,
    *,
    exact_routes: dict[str, CallbackRoute] | None = None,
    prefix_routes: tuple[CallbackRoute, ...] | None = None,
) -> CallbackRoute | None:
    """
    Resolve a callback payload using the canonical exact/prefix precedence.

    Optional indexes allow the public compatibility facade to retain its
    historical patchable index attributes without duplicating this algorithm.
    """
    exact_index = EXACT_ROUTES if exact_routes is None else exact_routes
    prefix_index = PREFIX_ROUTES if prefix_routes is None else prefix_routes

    route = exact_index.get(data)
    if route is not None:
        return route

    for route in prefix_index:
        if data.startswith(route.pattern):
            return route

    return None


def get(data: str):
    """Return the callback handler for a payload."""
    route = resolve(data)
    return route.handler if route else None
