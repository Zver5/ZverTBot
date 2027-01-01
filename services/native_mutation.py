"""Typed native outcomes; tuple emulation remains only for unmigrated
 delete/rename callers."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Iterator, overload


class NativeMutationState(StrEnum):
    """What the native manager can prove about a mutation."""

    COMMITTED = "committed"
    NOT_COMMITTED = "not_committed"
    UNCERTAIN = "uncertain"


@dataclass(frozen=True, slots=True, eq=False)
class NativeMutationResult:
    """Typed transaction state with temporary unpacking for legacy callers."""

    success: bool
    message: str = field(repr=False)
    state: NativeMutationState
    operation_id: str | None = None
    payload: object | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if type(self.success) is not bool:
            raise TypeError("success must be bool")
        if not isinstance(self.message, str):
            raise TypeError("message must be str")
        if not isinstance(self.state, NativeMutationState):
            raise TypeError("state must be NativeMutationState")
        if self.success != (self.state is NativeMutationState.COMMITTED):
            raise ValueError("success and native mutation state are inconsistent")
        if self.operation_id is not None and (
            not isinstance(self.operation_id, str) or not self.operation_id
        ):
            raise ValueError("operation_id must be a non-empty string or None")

    def __repr__(self) -> str:
        return (
            "NativeMutationResult("
            f"success={self.success!r}, message=<redacted>, "
            f"state={self.state!r}, operation_id={self.operation_id!r}, "
            f"payload={'<redacted>' if self.payload is not None else None})"
        )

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
                and self.operation_id == other.operation_id
            )
        if isinstance(other, tuple):
            return (self.success, self.message) == other
        return NotImplemented

    __hash__ = None

    @property
    def uncertain(self) -> bool:
        return self.state is NativeMutationState.UNCERTAIN


def native_not_committed(message: str) -> NativeMutationResult:
    """Build a typed result when the manager can prove no mutation was applied."""
    return NativeMutationResult(
        success=False,
        message=message,
        state=NativeMutationState.NOT_COMMITTED,
    )


class NativeRollbackError(RuntimeError):
    """Native transaction failed and at least one compensating step also failed."""

    def __init__(
        self,
        message: str,
        rollback_errors: tuple[str, ...] | list[str],
        *,
        operation_id: str | None = None,
    ):
        if not isinstance(message, str) or not message:
            raise ValueError("message must be a non-empty string")
        errors = tuple(rollback_errors)
        if not errors or any(not isinstance(error, str) for error in errors):
            raise ValueError("rollback_errors must contain at least one string")
        if operation_id is not None and (
            not isinstance(operation_id, str) or not operation_id
        ):
            raise ValueError("operation_id must be a non-empty string or None")
        self.rollback_errors = errors
        self.operation_id = operation_id
        super().__init__(message)
