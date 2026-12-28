"""Regression tests for duplicate callback route declarations."""

import pytest

from core.callback_registry import _build_exact_index, _build_prefix_index
from core.callback_types import CallbackAccess, CallbackRoute


def _route(pattern: str, *, prefix: bool = False, name: str = "handler"):
    def handler(*_args):
        return name

    handler.__name__ = name
    handler.__qualname__ = name
    return CallbackRoute(
        pattern=pattern,
        handler=handler,
        access=CallbackAccess.ADMIN,
        prefix=prefix,
    )


def test_duplicate_exact_routes_fail_fast_instead_of_overwriting():
    routes = (
        _route("same_callback", name="first_handler"),
        _route("same_callback", name="second_handler"),
    )

    with pytest.raises(ValueError) as error:
        _build_exact_index(routes)

    message = str(error.value)
    assert "Duplicate exact callback route 'same_callback'" in message
    assert "first_handler" in message
    assert "second_handler" in message


def test_duplicate_prefix_routes_fail_fast_instead_of_using_declaration_order():
    routes = (
        _route("dynamic:", prefix=True, name="first_handler"),
        _route("dynamic:", prefix=True, name="second_handler"),
    )

    with pytest.raises(ValueError) as error:
        _build_prefix_index(routes)

    message = str(error.value)
    assert "Duplicate prefix callback route 'dynamic:'" in message
    assert "first_handler" in message
    assert "second_handler" in message


def test_exact_and_prefix_routes_with_same_text_remain_distinct():
    exact = _route("legacy")
    prefix = _route("legacy", prefix=True)

    assert _build_exact_index((exact, prefix)) == {"legacy": exact}
    assert _build_prefix_index((exact, prefix)) == (prefix,)
