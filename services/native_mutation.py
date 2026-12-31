"""Typed native transaction outcomes with legacy tuple compatibility.

The legacy Telegram/application boundary still unpacks a two-item
(success, message) result. This module preserves rollback certainty without
breaking those callers while the shared VPN adapters are migrated.
"""

from __future__ import annotations

from enum import StrEnum


class NativeMutationState(StrEnum):
    """What the native manager can prove about a mutation."""

    COMMITTED = "committed"
    NOT_COMMITTED = "not_committed"
    UNCERTAIN = "uncertain"


class NativeMutationResult(tuple):
    """Two-item legacy result carrying an explicit native transaction state."""

    def __new__(
        cls,
        success: bool,
        message: str,
        *,
        state: NativeMutationState,
    ):
        if type(success) is not bool:
            raise TypeError("success must be bool")
        if not isinstance(message, str):
            raise TypeError("message must be str")
        if not isinstance(state, NativeMutationState):
            raise TypeError("state must be NativeMutationState")
        if success != (state is NativeMutationState.COMMITTED):
            raise ValueError("success and native mutation state are inconsistent")
        instance = super().__new__(cls, (success, message))
        instance.state = state
        return instance

    def __setattr__(self, name: str, value: object) -> None:
        if hasattr(self, name):
            raise AttributeError("native mutation outcomes are immutable")
        super().__setattr__(name, value)

    def __delattr__(self, name: str) -> None:
        raise AttributeError("native mutation outcomes are immutable")

    @property
    def success(self) -> bool:
        return self[0]

    @property
    def message(self) -> str:
        return self[1]

    @property
    def uncertain(self) -> bool:
        return self.state is NativeMutationState.UNCERTAIN


class NativeRollbackError(RuntimeError):
    """Native transaction failed and at least one compensating step also failed."""

    def __init__(self, message: str, rollback_errors: tuple[str, ...] | list[str]):
        if not isinstance(message, str) or not message:
            raise ValueError("message must be a non-empty string")
        errors = tuple(rollback_errors)
        if not errors or any(not isinstance(error, str) for error in errors):
            raise ValueError("rollback_errors must contain at least one string")
        self.rollback_errors = errors
        super().__init__(message)
