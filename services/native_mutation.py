"""Typed native transaction outcomes with legacy tuple compatibility."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Iterator, overload


class NativeMutationState(StrEnum):
    """What the native manager can prove about a mutation."""

    COMMITTED = "committed"
    NOT_COMMITTED = "not_committed"
    UNCERTAIN = "uncertain"


@dataclass(frozen=True, slots=True, eq=False)
class NativeMutationResult:
    """Immutable two-item result that preserves legacy unpacking semantics."""

    success: bool
    message: str
    state: NativeMutationState

    def __post_init__(self) -> None:
        if type(self.success) is not bool:
            raise TypeError("success must be bool")
        if not isinstance(self.message, str):
            raise TypeError("message must be str")
        if not isinstance(self.state, NativeMutationState):
            raise TypeError("state must be NativeMutationState")
        if self.success != (self.state is NativeMutationState.COMMITTED):
            raise ValueError("success and native mutation state are inconsistent")

    def __iter__(self) -> Iterator[bool | str]:
        yield self.success
        yield self.message

    def __len__(self) -> int:
        return 2

    @overload
    def __getitem__(self, index: int) -> bool | str: ...

    @overload
    def __getitem__(self, index: slice) -> tuple[bool | str, ...]: ...

    def __getitem__(self, index: int | slice) -> bool | str | tuple[bool | str, ...]:
        return (self.success, self.message)[index]

    def __eq__(self, other: object) -> bool:
        if isinstance(other, NativeMutationResult):
            return (
                self.success == other.success
                and self.message == other.message
                and self.state is other.state
            )
        if isinstance(other, tuple):
            return (self.success, self.message) == other
        return NotImplemented

    def __hash__(self) -> int:
        return hash((self.success, self.message, self.state))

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
