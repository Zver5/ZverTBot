"""Typed outcomes for native VPN mutations."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class NativeMutationState(StrEnum):
    """What the native manager can prove about a mutation."""

    COMMITTED = "committed"
    NOT_COMMITTED = "not_committed"
    UNCERTAIN = "uncertain"


@dataclass(frozen=True, slots=True)
class NativeMutationData:
    """Protocol-specific committed output, separate from diagnostic text."""

    credential: str | None = field(default=None, repr=False)
    assigned_address: str | None = None
    client_config: str | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        for name in ("credential", "assigned_address", "client_config"):
            value = getattr(self, name)
            if value is not None and (
                not isinstance(value, str) or not value.strip()
            ):
                raise ValueError(f"{name} must be a non-empty string or None")
        if (self.assigned_address is None) != (self.client_config is None):
            raise ValueError("AWG address and client config must be supplied together")
        if self.credential is not None and self.assigned_address is not None:
            raise ValueError("credential cannot be combined with AWG client data")

    @property
    def empty(self) -> bool:
        return (
            self.credential is None
            and self.assigned_address is None
            and self.client_config is None
        )


@dataclass(frozen=True, slots=True)
class NativeMutationResult:
    """Typed transaction state with diagnostic text and separate typed output."""

    success: bool
    message: str = field(repr=False)
    state: NativeMutationState
    operation_id: str | None = None
    data: NativeMutationData = field(default_factory=NativeMutationData, repr=False)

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
            not isinstance(self.operation_id, str) or not self.operation_id.strip()
        ):
            raise ValueError("operation_id must be a non-empty string or None")
        if not isinstance(self.data, NativeMutationData):
            raise TypeError("data must be NativeMutationData")
        if self.state is not NativeMutationState.COMMITTED and not self.data.empty:
            raise ValueError("only committed mutations may return native data")

    def __repr__(self) -> str:
        return (
            "NativeMutationResult("
            f"success={self.success!r}, message=<redacted>, "
            f"state={self.state!r}, operation_id={self.operation_id!r}, "
            f"data={'<redacted>' if not self.data.empty else None})"
        )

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


class NativeJournalPublicationError(RuntimeError):
    """The write-ahead journal may be visible although its durable write failed."""

    def __init__(self, operation_id: str):
        if not isinstance(operation_id, str) or not operation_id.strip():
            raise ValueError("operation_id must be a non-empty string")
        self.operation_id = operation_id
        super().__init__(
            "Recovery journal publication is uncertain; reconciliation is required"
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
            not isinstance(operation_id, str) or not operation_id.strip()
        ):
            raise ValueError("operation_id must be a non-empty string or None")
        self.rollback_errors = errors
        self.operation_id = operation_id
        super().__init__(message)
