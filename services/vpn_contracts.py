"""Shared application contracts for VPN protocol adapters.

These types describe application-facing data only. Protocol adapters retain
ownership of native configuration, credentials, runtime operations, locking,
and rollback semantics.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType
from typing import Generic, Protocol, TypeVar, runtime_checkable


class VpnProtocol(StrEnum):
    """Client protocol identifiers, not implementation/daemon names."""

    VLESS = "vless"
    AWG = "awg"
    HYSTERIA = "hysteria"
    NAIVEPROXY = "naiveproxy"


class VpnCapability(StrEnum):
    CLIENT_LIST = "client_list"
    CLIENT_CREATE = "client_create"
    CLIENT_DELETE = "client_delete"
    CLIENT_RENAME = "client_rename"
    CREDENTIAL_ROTATE = "credential_rotate"
    CLIENT_STATUS = "client_status"
    TRAFFIC_STATS = "traffic_stats"
    CONNECTION_LINK = "connection_link"
    CONFIG_VALIDATE = "config_validate"
    CONFIG_APPLY = "config_apply"


@dataclass(frozen=True, slots=True)
class VpnOperationResult:
    """Outcome of an operation.

    The value is deliberately excluded from repr: some existing create
    operations return a UUID or password. Callers must still treat it as
    sensitive and must never log it.
    """

    success: bool
    message: str
    code: str | None = None

    def __post_init__(self) -> None:
        if type(self.success) is not bool:
            raise TypeError("success must be bool")
        if not isinstance(self.message, str):
            raise TypeError("message must be str")
        if self.code is not None and not isinstance(self.code, str):
            raise TypeError("code must be str or None")


@dataclass(frozen=True, slots=True)
class VpnClient:
    """Protocol-neutral client identity; never store credentials here."""

    username: str
    protocol: VpnProtocol
    enabled: bool = True
    metadata: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.username, str) or not self.username.strip():
            raise ValueError("username must be a non-empty string")
        if not isinstance(self.protocol, VpnProtocol):
            raise TypeError("protocol must be a VpnProtocol")
        if type(self.enabled) is not bool:
            raise TypeError("enabled must be bool")
        if not isinstance(self.metadata, Mapping):
            raise TypeError("metadata must be a mapping")
        copied = dict(self.metadata)
        if any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in copied.items()
        ):
            raise TypeError("metadata keys and values must be strings")
        object.__setattr__(self, "metadata", MappingProxyType(copied))


def _validate_observed_at(value: datetime | None) -> None:
    if value is not None and (
        not isinstance(value, datetime)
        or value.tzinfo is None
        or value.utcoffset() is None
    ):
        raise ValueError("observed_at must be a timezone-aware datetime")


@dataclass(frozen=True, slots=True)
class VpnSecret:
    """Credential material that is redacted from normal object representations."""

    _value: str = field(repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self._value, str) or not self._value:
            raise ValueError("secret must be a non-empty string")

    def reveal(self) -> str:
        """Return the secret only at an explicit delivery/use boundary."""
        return self._value


@dataclass(frozen=True, slots=True)
class VpnClientCreationResult:
    """Created client plus protocol-specific delivery material."""

    operation: VpnOperationResult
    client: VpnClient | None = None
    credential: VpnSecret | None = field(default=None, repr=False)
    assigned_address: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.operation, VpnOperationResult):
            raise TypeError("operation must be a VpnOperationResult")
        if self.operation.success:
            if not isinstance(self.client, VpnClient):
                raise ValueError("successful creation must include a client")
        elif any(
            item is not None
            for item in (self.client, self.credential, self.assigned_address)
        ):
            raise ValueError("failed creation cannot include client material")
        if self.credential is not None and not isinstance(self.credential, VpnSecret):
            raise TypeError("credential must be a VpnSecret or None")
        if self.assigned_address is not None and not isinstance(
            self.assigned_address, str
        ):
            raise TypeError("assigned_address must be str or None")


@dataclass(frozen=True, slots=True)
class VpnClientStatus:
    """Client state; None means the adapter cannot determine it."""

    client: VpnClient
    online: bool | None = None
    observed_at: datetime | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.client, VpnClient):
            raise TypeError("client must be a VpnClient")
        if self.online is not None and type(self.online) is not bool:
            raise TypeError("online must be bool or None")
        _validate_observed_at(self.observed_at)


@dataclass(frozen=True, slots=True)
class VpnTrafficStats:
    """Traffic counters in bytes; None means unavailable, not zero."""

    upload_bytes: int | None = None
    download_bytes: int | None = None
    observed_at: datetime | None = None

    def __post_init__(self) -> None:
        for name in ("upload_bytes", "download_bytes"):
            value = getattr(self, name)
            if value is not None and type(value) is not int:
                raise TypeError(f"{name} must be int or None")
            if value is not None and value < 0:
                raise ValueError(f"{name} must be non-negative")
        _validate_observed_at(self.observed_at)


@dataclass(frozen=True, slots=True)
class VpnConnectionLink:
    """Connection URI; it may contain credentials and is therefore redacted."""

    uri: str = field(repr=False)
    protocol: VpnProtocol
    username: str

    def __post_init__(self) -> None:
        if not isinstance(self.uri, str) or not self.uri:
            raise ValueError("uri must be a non-empty string")
        if not isinstance(self.protocol, VpnProtocol):
            raise TypeError("protocol must be a VpnProtocol")
        if not isinstance(self.username, str) or not self.username.strip():
            raise ValueError("username must be a non-empty string")


@dataclass(frozen=True, slots=True)
class VpnConfigValidation:
    valid: bool
    problems: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if type(self.valid) is not bool:
            raise TypeError("valid must be bool")
        problems = tuple(self.problems)
        if any(not isinstance(problem, str) for problem in problems):
            raise TypeError("problems must contain only strings")
        if self.valid and problems:
            raise ValueError("a valid config cannot contain problems")
        object.__setattr__(self, "problems", problems)


@dataclass(frozen=True, slots=True)
class VpnProtocolDescriptor:
    """Capabilities actually implemented by one concrete adapter."""

    protocol: VpnProtocol
    capabilities: frozenset[VpnCapability]

    def __post_init__(self) -> None:
        if not isinstance(self.protocol, VpnProtocol):
            raise TypeError("protocol must be a VpnProtocol")
        capabilities = frozenset(self.capabilities)
        if any(not isinstance(item, VpnCapability) for item in capabilities):
            raise TypeError("capabilities must contain VpnCapability values")
        object.__setattr__(self, "capabilities", capabilities)

    def supports(self, capability: VpnCapability) -> bool:
        return capability in self.capabilities


class UnsupportedVpnCapabilityError(RuntimeError):
    """Raised when an adapter is asked to perform an undeclared capability."""

    def __init__(
        self,
        protocol: VpnProtocol,
        capability: VpnCapability,
    ) -> None:
        self.protocol = protocol
        self.capability = capability
        super().__init__(
            f"{protocol.value} does not support {capability.value}"
        )


@runtime_checkable
class VpnClientService(Protocol):
    """Core client operations shared by protocol adapters."""

    descriptor: VpnProtocolDescriptor

    def list_clients(self) -> Sequence[VpnClient]: ...

    def create_client(self, username: str) -> VpnClientCreationResult: ...

    def delete_client(self, username: str) -> VpnOperationResult: ...

    def rename_client(
        self,
        old_name: str,
        new_name: str,
    ) -> VpnOperationResult: ...


@runtime_checkable
class VpnClientStatusService(Protocol):
    """Optional interface implemented only when client status is observable."""

    def get_client_status(self, username: str) -> VpnClientStatus | None: ...


@runtime_checkable
class VpnTrafficStatsService(Protocol):
    """Optional interface for protocols with a reliable traffic source."""

    def get_traffic_stats(self, username: str) -> VpnTrafficStats | None: ...


@runtime_checkable
class VpnConnectionLinkService(Protocol):
    """Optional interface for protocols that can generate client links."""

    def get_connection_link(self, username: str) -> VpnConnectionLink | None: ...


@runtime_checkable
class VpnCredentialRotationService(Protocol):
    """Optional interface for protocols that support credential rotation."""

    def rotate_credentials(self, username: str) -> VpnOperationResult: ...


ConfigT = TypeVar("ConfigT")


@runtime_checkable
class VpnConfigService(Protocol, Generic[ConfigT]):
    """Protocol-native config boundary; config types need not be dictionaries."""

    descriptor: VpnProtocolDescriptor

    def validate_config(self, config: ConfigT) -> VpnConfigValidation: ...

    def apply_config(self, config: ConfigT) -> VpnOperationResult: ...


def ensure_capability(
    descriptor: VpnProtocolDescriptor,
    capability: VpnCapability,
) -> None:
    """Reject unsupported operations before invoking an optional interface."""
    if not descriptor.supports(capability):
        raise UnsupportedVpnCapabilityError(descriptor.protocol, capability)
