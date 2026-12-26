"""Contract tests for the complete callback registry.

These tests exercise every declared route and compare the public compatibility
facade with the split registry implementation. They intentionally avoid Telegram
network access and do not require a running bot.
"""

from core.callback_registry import (
    CALLBACK_ROUTES,
    EXACT_ROUTES,
    PREFIX_ROUTES,
)
from core.callback_registry import resolve as resolve_registry
from core.callback_router import resolve as resolve_facade
from core.callback_types import CallbackAccess


def _probe_for_prefix(pattern: str) -> str:
    """Build a payload that extends a registered prefix."""
    return f"{pattern}__contract_probe__"


def test_every_declared_route_has_a_valid_contract():
    assert CALLBACK_ROUTES

    for route in CALLBACK_ROUTES:
        assert isinstance(route.pattern, str) and route.pattern
        assert callable(route.handler)
        assert isinstance(route.access, CallbackAccess)
        assert isinstance(route.prefix, bool)


def test_every_exact_route_is_present_in_the_exact_index_and_resolves():
    declared_exact = [route for route in CALLBACK_ROUTES if not route.prefix]

    assert len(EXACT_ROUTES) == len(declared_exact)

    for route in declared_exact:
        assert EXACT_ROUTES[route.pattern] is route
        # Exact routes must win even if their text also starts with a prefix.
        assert resolve_registry(route.pattern) is route


def test_every_prefix_probe_resolves_to_the_longest_matching_prefix():
    assert PREFIX_ROUTES
    assert tuple(
        sorted(PREFIX_ROUTES, key=lambda route: len(route.pattern), reverse=True)
    ) == PREFIX_ROUTES

    for route in PREFIX_ROUTES:
        payload = _probe_for_prefix(route.pattern)
        exact_route = EXACT_ROUTES.get(payload)

        if exact_route is not None:
            expected = exact_route
        else:
            matches = [
                candidate
                for candidate in PREFIX_ROUTES
                if payload.startswith(candidate.pattern)
            ]
            expected = max(matches, key=lambda candidate: len(candidate.pattern))

        assert resolve_registry(payload) is expected, (
            f"Wrong route for payload {payload!r}; "
            f"expected {expected.pattern!r}, got "
            f"{getattr(resolve_registry(payload), 'pattern', None)!r}"
        )


def test_public_facade_matches_registry_for_all_routes_and_probe_payloads():
    payloads = {route.pattern for route in CALLBACK_ROUTES}
    payloads.update(_probe_for_prefix(route.pattern) for route in PREFIX_ROUTES)
    payloads.update(
        {
            "callback-contract-unknown",
            "definitely-not-a-registered-callback",
        }
    )

    for payload in payloads:
        assert resolve_facade(payload) is resolve_registry(payload), payload


def test_unknown_callback_remains_unmatched():
    assert resolve_registry("callback-contract-unknown") is None
    assert resolve_facade("callback-contract-unknown") is None
