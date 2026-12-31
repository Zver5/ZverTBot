"""Shared contracts for VPN protocol services.

The contracts describe the common application boundary only. Protocol adapters
remain responsible for protocol-specific configuration, credentials, runtime
operations and transactional semantics.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Mapping, Protocol, runtime_checkable


class VpnProtocol(StrEnum):
    XRAY = "xray"
    AWG = "awg"
    HYSTERIA = "hysteria"
    NAIVEPROXY = "naiveproxy"


class VpnCapability(StrEnum):
    CLIENT_CREATE = "client_create"
    CLIENT_DELETE = "client_delete"
    CLIENT_RENAME = "client_rename"
    CLIENT_STATUS = "client_status"
    TRAFFIC_STATS = "traffic_stats"
    CONNECTION_LINK = "connection_link"
    CONFIG_VALIDATE = "config_validate"
    CONFIG_APPLY = "config_apply"


@dataclass(frozen=True, slots=True)
class VpnOperationResult:
    """Stable result envelope for a VPN operation."""

    success: bool
    message: str
    value: str | None = None
    code: str | None = None


@dataclass(frozen=True, slots=True)
class VpnClient:
    """Protocol-neutral client identity; secrets are deliberately excluded."""

    username: str
    protocol: VpnProtocol
    enabled: bool = True
    metadata: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class VpnClientStatus:
    """A normalized client status without assuming every protocol has one."""

    client: VpnClient
    online: bool | None = None
    observed_at: float | None = None


@dataclass(frozen=True, slots=True)
class VpnTrafficStats:
    """Traffic counters in bytes; None means the protocol cannot report them."""

    upload_bytes: int | None = None
    download_bytes: int | None = None
    observed_at: float | None = None

    def __post_init__(self) -> None:
        for name in ("upload_bytes", "download_bytes"):
            value = getattr(self, name)
            if value is not None and value < 0:
                raise ValueError(f"{name} must be non-negative")


@dataclass(frozen=True, slots=True)
class VpnConnectionLink:
    """Generated connection material, kept separate from client credentials."""

    uri: str
    protocol: VpnProtocol
    username: str


@dataclass(frozen=True, slots=True)
class VpnConfigValidation:
    valid: bool
    problems: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class VpnProtocolDescriptor:
    protocol: VpnProtocol
    capabilities: frozenset[VpnCapability]

    def supports(self, capability: VpnCapability) -> bool:
        return capability in self.capabilities


@runtime_checkable
class VpnClientService(Protocol):
    """Common client-management boundary implemented by protocol adapters."""

    descriptor: VpnProtocolDescriptor

    def create_client(self, username: str) -> VpnOperationResult: ...

    def delete_client(self, username: str) -> VpnOperationResult: ...

    def rename_client(self, old_name: str, new_name: str) -> VpnOperationResult: ...

    def get_client_status(self, username: str) -> VpnClientStatus | None: ...

    def get_traffic_stats(self, username: str) -> VpnTrafficStats | None: ...

    def get_connection_link(self, username: str) -> VpnConnectionLink | None: ...


@runtime_checkable
class VpnConfigService(Protocol):
    """Configuration boundary; validation must not apply or mutate config."""

    descriptor: VpnProtocolDescriptor

    def validate_config(self, config: Mapping[str, object]) -> VpnConfigValidation: ...

    def apply_config(self, config: Mapping[str, object]) -> VpnOperationResult: ...


def ensure_capability(
    descriptor: VpnProtocolDescriptor,
    capability: VpnCapability,
) -> None:
    """Fail explicitly when a caller requests an unsupported operation."""
    if not descriptor.supports(capability):
        raise NotImplementedError(
            f"{descriptor.protocol.value} does not support {capability.value}"
        )
