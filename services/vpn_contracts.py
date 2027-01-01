"""Shared application contracts for VPN protocol adapters.

These types describe application-facing data only. Protocol adapters retain
ownership of native configuration, credentials, runtime operations, locking,
and rollback semantics.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Generic, Protocol, TypeVar, runtime_checkable
from urllib.parse import parse_qs, unquote, urlsplit
from uuid import UUID


class VpnProtocol(StrEnum):
    """Client protocol identifiers, not implementation/daemon names."""

    VLESS = "vless"
    AWG = "awg"
    HYSTERIA = "hysteria"
    NAIVEPROXY = "naiveproxy"


class VpnCapability(StrEnum):
    """Capabilities exposed by a protocol adapter, not by the whole application."""

    CLIENT_LIST = "client_list"
    CLIENT_CREATE = "client_create"
    CREDENTIAL_ROTATE = "credential_rotate"
    CLIENT_STATUS = "client_status"
    TRAFFIC_STATS = "traffic_stats"
    CONNECTION_LINK = "connection_link"
    CLIENT_CONFIG_EXPORT = "client_config_export"
    CONFIG_VALIDATE = "config_validate"


class VpnOperationStatus(StrEnum):
    """Mutation outcome; PARTIAL is committed-but-undelivered, recovery is uncertain.

    FAILED means no mutation remains committed. PARTIAL means the server-side
    mutation committed but a post-commit step such as Telegram delivery failed.
    RECOVERY_REQUIRED means state is uncertain/inconsistent and a durable
    reconciliation record is required.
    """

    SUCCEEDED = "succeeded"
    FAILED = "failed"
    PARTIAL = "partial"
    RECOVERY_REQUIRED = "recovery_required"


@dataclass(frozen=True, slots=True)
class VpnOperationResult:
    """Sanitized operation outcome, including incomplete transaction states."""

    status: VpnOperationStatus
    message: str
    code: str | None = None
    details: tuple[str, ...] = ()
    reconciliation_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.status, VpnOperationStatus):
            raise TypeError("status must be a VpnOperationStatus")
        if not isinstance(self.message, str):
            raise TypeError("message must be str")
        if self.code is not None and not isinstance(self.code, str):
            raise TypeError("code must be str or None")
        if self.reconciliation_id is not None and (
            not isinstance(self.reconciliation_id, str)
            or not self.reconciliation_id.strip()
        ):
            raise TypeError("reconciliation_id must be a non-empty string or None")
        if (
            self.status is VpnOperationStatus.RECOVERY_REQUIRED
            and self.reconciliation_id is None
        ):
            raise ValueError(
                "recovery-required operation must include a durable reconciliation_id"
            )
        if (
            self.status is not VpnOperationStatus.RECOVERY_REQUIRED
            and self.reconciliation_id is not None
        ):
            raise ValueError(
                "reconciliation_id is only valid for recovery-required operations"
            )
        if isinstance(self.details, str):
            raise TypeError("details must be a sequence of strings")
        details = tuple(self.details)
        if any(not isinstance(item, str) for item in details):
            raise TypeError("details must contain only strings")
        object.__setattr__(self, "details", details)

    @property
    def success(self) -> bool:
        """True only when the operation committed completely."""
        return self.status is VpnOperationStatus.SUCCEEDED

    @property
    def recovery_required(self) -> bool:
        return self.status is VpnOperationStatus.RECOVERY_REQUIRED


@dataclass(frozen=True, slots=True)
class VpnClient:
    """Minimal protocol-neutral identity; unknown enabled state stays unknown."""

    username: str
    protocol: VpnProtocol
    enabled: bool | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.username, str) or not self.username.strip():
            raise ValueError("username must be a non-empty string")
        if not isinstance(self.protocol, VpnProtocol):
            raise TypeError("protocol must be a VpnProtocol")
        if self.enabled is not None and type(self.enabled) is not bool:
            raise TypeError("enabled must be bool or None")


@dataclass(frozen=True, slots=True)
class VpnSecret:
    """Redacted value wrapper; repr protection is not secure secret storage.

    The value remains accessible through reveal() and Python introspection.
    Never serialize this object, use dataclasses.asdict(), log the revealed
    value, or include it in exceptions. Reveal only at a delivery/use boundary.
    """

    _value: str = field(repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self._value, str) or not self._value:
            raise ValueError("secret must be a non-empty string")

    def reveal(self) -> str:
        """Return the secret only at an explicit delivery/use boundary."""
        return self._value


@dataclass(frozen=True, slots=True)
class VpnClientCreationResult:
    """Committed client identity and protocol-specific creation material.

    Retain generated credentials and immutable connection-link snapshots for
    password/UUID protocols, plus the exact client-config snapshot for AWG.
    A server-side commit does not mean Telegram delivery succeeded; callers
    must never retry creation merely because a QR, link or document could not
    be sent.
    """

    operation: VpnOperationResult
    client: VpnClient | None = None
    credential: VpnSecret | None = field(default=None, repr=False)
    assigned_address: str | None = None
    client_config: VpnClientConfig | None = field(default=None, repr=False)
    connection_links: tuple[VpnConnectionLink, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.operation, VpnOperationResult):
            raise TypeError("operation must be a VpnOperationResult")
        if self.client is not None and not isinstance(self.client, VpnClient):
            raise TypeError("client must be a VpnClient or None")
        if self.credential is not None and not isinstance(
            self.credential, VpnSecret
        ):
            raise TypeError("credential must be a VpnSecret or None")
        if self.assigned_address is not None and (
            not isinstance(self.assigned_address, str)
            or not self.assigned_address.strip()
        ):
            raise TypeError("assigned_address must be a non-empty str or None")
        if self.client_config is not None and not isinstance(
            self.client_config, VpnClientConfig
        ):
            raise TypeError("client_config must be a VpnClientConfig or None")
        if self.client_config is not None and (
            self.client is None
            or self.client_config.username != self.client.username
            or self.client_config.protocol is not self.client.protocol
        ):
            raise ValueError("client_config must belong to the created client")
        if isinstance(self.connection_links, (str, bytes)) or not isinstance(
            self.connection_links, Sequence
        ):
            raise TypeError("connection_links must be an ordered sequence of links")
        links = tuple(self.connection_links)
        if any(not isinstance(link, VpnConnectionLink) for link in links):
            raise TypeError("connection_links must contain VpnConnectionLink values")
        if self.client is not None and any(
            link.username != self.client.username
            or link.protocol is not self.client.protocol
            for link in links
        ):
            raise ValueError("connection links must belong to the created client")
        if self.credential is not None:
            for link in links:
                parsed_uri = urlsplit(link.uri.reveal())
                if link.protocol is VpnProtocol.VLESS:
                    link_credential = unquote(parsed_uri.username or "")
                elif link.protocol is VpnProtocol.HYSTERIA:
                    auth = unquote(parsed_uri.username or "")
                    _, separator, link_credential = auth.partition(":")
                    if not separator:
                        link_credential = ""
                else:
                    link_credential = unquote(parsed_uri.password or "")
                if link_credential != self.credential.reveal():
                    raise ValueError(
                        "connection link credential does not match creation credential"
                    )
        object.__setattr__(self, "connection_links", links)
        if self.operation.status is VpnOperationStatus.FAILED and (
            any(
                item is not None
                for item in (
                    self.client,
                    self.credential,
                    self.assigned_address,
                    self.client_config,
                )
            )
            or links
        ):
            raise ValueError("failed creation cannot include committed client material")
        if (
            self.operation.status is not VpnOperationStatus.FAILED
            and self.client is None
        ):
            raise ValueError(
                "non-failed creation must identify the client for reconciliation"
            )
        if self.client is not None and self.client.protocol is VpnProtocol.AWG:
            if self.operation.status is not VpnOperationStatus.FAILED:
                if self.assigned_address is None:
                    raise ValueError(
                        "non-failed AWG creation must include assigned_address "
                        "for reconciliation"
                    )
                try:
                    ipaddress.ip_address(self.assigned_address)
                except ValueError as exc:
                    raise ValueError(
                        "AWG assigned_address must be a valid IP address"
                    ) from exc
                if self.client_config is not None:
                    _validate_awg_client_config(
                        self.client_config,
                        self.assigned_address,
                    )
        elif self.assigned_address is not None:
            raise ValueError("assigned_address is only valid for AWG clients")
        if self.client is not None and self.client.protocol is VpnProtocol.AWG:
            if (
                self.operation.status
                in {VpnOperationStatus.SUCCEEDED, VpnOperationStatus.PARTIAL}
                and self.client_config is None
            ):
                raise ValueError(
                    "committed AWG creation must include an immutable "
                    "client_config snapshot"
                )
        elif self.operation.status in {
            VpnOperationStatus.SUCCEEDED,
            VpnOperationStatus.PARTIAL,
        }:
            if self.credential is None:
                raise ValueError(
                    "committed non-AWG creation must include its generated credential"
                )
            if (
                self.operation.status is VpnOperationStatus.SUCCEEDED
                and not links
            ):
                raise ValueError(
                    "successful non-AWG creation must include an immutable "
                    "connection-link snapshot"
                )


def _validate_observed_at(value: datetime | None, field_name: str) -> None:
    if value is not None and (
        not isinstance(value, datetime)
        or value.tzinfo is None
        or value.utcoffset() is None
    ):
        raise ValueError(f"{field_name} must be a timezone-aware datetime")


@dataclass(frozen=True, slots=True)
class VpnClientStatus:
    """Observed state; online is live presence, not merely recent activity."""

    client: VpnClient
    online: bool | None = None
    active_devices: int | None = None
    last_activity_at: datetime | None = None
    observed_at: datetime | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.client, VpnClient):
            raise TypeError("client must be a VpnClient")
        if self.online is not None and type(self.online) is not bool:
            raise TypeError("online must be bool or None")
        if self.active_devices is not None and (
            type(self.active_devices) is not int
            or self.active_devices < 0
        ):
            raise ValueError("active_devices must be a non-negative int or None")
        _validate_observed_at(self.last_activity_at, "last_activity_at")
        _validate_observed_at(self.observed_at, "observed_at")
        if self.active_devices is not None:
            if self.client.protocol is not VpnProtocol.HYSTERIA:
                raise ValueError(
                    "active_devices is only available from Hysteria online telemetry"
                )
            if self.online is None:
                raise ValueError(
                    "active_devices requires an authoritative online state"
                )
            if self.online is not (self.active_devices > 0):
                raise ValueError(
                    "online must agree with the active_devices count"
                )
        if self.online is not None and self.observed_at is None:
            raise ValueError("known online state requires observed_at")


@dataclass(frozen=True, slots=True)
class VpnTrafficStats:
    """Raw cumulative source-counter snapshot in bytes.

    These are not necessarily lifetime totals. Daemon restarts may reset Xray,
    AWG or Hysteria counters; consumers must retain a baseline, add deltas and
    treat a decreasing counter as a source reset. Prefer counter_epoch to
    detect a source restart even when its new counter has already exceeded the
    previous snapshot. None means unavailable, not zero. Do not overwrite
    persistent usage totals with this snapshot.
    """

    upload_bytes: int | None = None
    download_bytes: int | None = None
    observed_at: datetime | None = None
    counter_epoch: str | None = None

    def __post_init__(self) -> None:
        for name in ("upload_bytes", "download_bytes"):
            value = getattr(self, name)
            if value is not None and type(value) is not int:
                raise TypeError(f"{name} must be int or None")
            if value is not None and value < 0:
                raise ValueError(f"{name} must be non-negative")
        _validate_observed_at(self.observed_at, "observed_at")
        if (
            self.upload_bytes is not None or self.download_bytes is not None
        ) and self.observed_at is None:
            raise ValueError(
                "observed_at is required when traffic counters are available"
            )
        if self.counter_epoch is not None and (
            not isinstance(self.counter_epoch, str) or not self.counter_epoch.strip()
        ):
            raise ValueError("counter_epoch must be a non-empty string or None")


@dataclass(frozen=True, slots=True)
class VpnConnectionLink:
    """Connection URI; it contains credential material and is redacted."""

    uri: VpnSecret = field(repr=False)
    protocol: VpnProtocol
    username: str
    endpoint_port: int
    label: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.uri, VpnSecret):
            raise TypeError("uri must be a VpnSecret")
        if not isinstance(self.protocol, VpnProtocol):
            raise TypeError("protocol must be a VpnProtocol")
        if not isinstance(self.username, str) or not self.username.strip():
            raise ValueError("username must be a non-empty string")
        if type(self.endpoint_port) is not int or not 1 <= self.endpoint_port <= 65535:
            raise ValueError("endpoint_port must be between 1 and 65535")
        expected_schemes = {
            VpnProtocol.VLESS: "vless",
            VpnProtocol.HYSTERIA: "hysteria2",
            VpnProtocol.NAIVEPROXY: "naive+https",
        }
        expected_scheme = expected_schemes.get(self.protocol)
        if expected_scheme is None:
            raise ValueError("AWG uses a client config, not a connection URI")
        try:
            parsed_uri = urlsplit(self.uri.reveal())
            parsed_port = parsed_uri.port
        except ValueError as exc:
            raise ValueError("connection URI is malformed") from exc
        if parsed_uri.scheme != expected_scheme:
            raise ValueError("connection URI scheme does not match protocol")
        if not parsed_uri.hostname or not parsed_uri.username or parsed_port is None:
            raise ValueError("connection URI must include credentials, host and port")
        if self.protocol is VpnProtocol.VLESS:
            if parsed_uri.password is not None:
                raise ValueError("VLESS URI userinfo must contain only its UUID")
            try:
                UUID(unquote(parsed_uri.username or ""))
            except ValueError as exc:
                raise ValueError("VLESS URI userinfo must be a valid UUID") from exc
            query = parse_qs(parsed_uri.query, keep_blank_values=True)
            required_values = {
                "encryption": ["none"],
                "security": ["reality"],
                "type": ["tcp"],
                "fp": ["chrome"],
            }
            if any(query.get(key) != value for key, value in required_values.items()):
                raise ValueError(
                    "VLESS URI must preserve the native Reality transport parameters"
                )
            if any(
                len(query.get(key, [])) != 1 or not query[key][0]
                for key in ("sni", "pbk", "sid")
            ):
                raise ValueError(
                    "VLESS Reality URI must include one non-empty SNI, "
                    "public key and short ID"
                )
            if "flow" in query and (
                len(query["flow"]) != 1 or not query["flow"][0]
            ):
                raise ValueError("VLESS URI flow parameter must be a single "
                    "non-empty value")
        elif self.protocol is VpnProtocol.HYSTERIA:
            # The existing Hysteria generator percent-encodes the complete
            # "username:password" auth field, so urlsplit().password is None.
            auth = unquote(parsed_uri.username or "")
            uri_username, separator, uri_password = auth.partition(":")
            if not separator or not uri_password:
                raise ValueError(
                    "connection URI must include a non-empty password for this protocol"
                )
            query = parse_qs(parsed_uri.query, keep_blank_values=True)
            if (
                query.get("obfs") != ["salamander"]
                or len(query.get("obfs-password", [])) != 1
                or not query["obfs-password"][0]
                or len(query.get("sni", [])) != 1
                or not query["sni"][0]
                or query.get("insecure") != ["0"]
            ):
                raise ValueError(
                    "Hysteria URI must preserve Salamander, SNI and "
                    "TLS verification parameters"
                )
        elif self.protocol is VpnProtocol.NAIVEPROXY:
            uri_username = unquote(parsed_uri.username or "")
            uri_password = unquote(parsed_uri.password or "")
            if not uri_password:
                raise ValueError(
                    "connection URI must include a non-empty password for this protocol"
                )
        else:
            uri_username = unquote(parsed_uri.username or "")
        if self.protocol in {VpnProtocol.HYSTERIA, VpnProtocol.NAIVEPROXY}:
            if uri_username != self.username:
                raise ValueError(
                    "connection URI username does not match link identity"
                )
        if parsed_port != self.endpoint_port:
            raise ValueError("endpoint_port does not match the connection URI")
        if self.label is not None and (
            not isinstance(self.label, str) or not self.label.strip()
        ):
            raise ValueError("label must be a non-empty string or None")


@dataclass(frozen=True, slots=True)
class VpnClientConfig:
    """Exportable client config; content may contain private keys or passwords."""

    protocol: VpnProtocol
    username: str
    filename: str
    media_type: str
    content: VpnSecret = field(repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self.protocol, VpnProtocol):
            raise TypeError("protocol must be a VpnProtocol")
        for name in ("username", "filename", "media_type"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string")
        if (
            self.filename in {".", ".."}
            or "/" in self.filename
            or "\\" in self.filename
            or ":" in self.filename
            or "\x00" in self.filename
        ):
            raise ValueError("filename must be a safe basename, not a path")
        if not isinstance(self.content, VpnSecret):
            raise TypeError("content must be a VpnSecret")


def _validate_awg_client_config(
    config: VpnClientConfig,
    assigned_address: str,
) -> None:
    """Reject incomplete AWG exports or a config for a different assigned IP."""
    sections: dict[str, list[dict[str, str]]] = {}
    current: dict[str, str] | None = None

    for raw_line in config.content.reveal().splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip().casefold()
            current = {}
            sections.setdefault(section, []).append(current)
            continue
        if current is None or "=" not in line:
            raise ValueError("AWG client config contains malformed lines")
        key, value = line.split("=", 1)
        key = key.strip().casefold()
        value = value.strip()
        if not key or not value:
            raise ValueError("AWG client config contains empty fields")
        current[key] = value

    interfaces = sections.get("interface", [])
    peers = sections.get("peer", [])
    if len(interfaces) != 1 or not peers:
        raise ValueError(
            "AWG client config must contain one Interface and at least one Peer"
        )
    interface = interfaces[0]
    required_interface_fields = {
        "privatekey",
        "address",
        "jc",
        "jmin",
        "jmax",
        "s1",
        "s2",
        "s3",
        "s4",
        "h1",
        "h2",
        "h3",
        "h4",
    }
    missing_fields = required_interface_fields - interface.keys()
    if missing_fields:
        raise ValueError(
            "AWG client config is missing required AmneziaWG Interface fields"
        )
    addresses = interface.get("address", "").split(",")
    try:
        configured_addresses = {
            ipaddress.ip_interface(value.strip()).ip
            for value in addresses
            if value.strip()
        }
        expected_address = ipaddress.ip_address(assigned_address)
    except ValueError as exc:
        raise ValueError("AWG client config contains an invalid Address") from exc
    if expected_address not in configured_addresses:
        raise ValueError("AWG client config Address does not match assigned_address")
    for peer in peers:
        if not all(peer.get(key) for key in ("publickey", "endpoint", "allowedips")):
            raise ValueError(
                "AWG client config Peer must include PublicKey, Endpoint and AllowedIPs"
            )


@dataclass(frozen=True, slots=True)
class VpnCredentialRotationResult:
    """Rotation outcome plus material needed to deliver the new credentials.

    A successful rotation must return at least one fresh connection link for
    immediate delivery. If the server-side password changed but the link could
    not be produced, retain the exact new secret and report PARTIAL; if that
    secret was also lost, report RECOVERY_REQUIRED.
    """

    operation: VpnOperationResult
    client: VpnClient | None = None
    credential: VpnSecret | None = field(default=None, repr=False)
    connection_links: tuple[VpnConnectionLink, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.operation, VpnOperationResult):
            raise TypeError("operation must be a VpnOperationResult")
        if self.client is not None and not isinstance(self.client, VpnClient):
            raise TypeError("client must be a VpnClient or None")
        if self.credential is not None and not isinstance(
            self.credential, VpnSecret
        ):
            raise TypeError("credential must be a VpnSecret or None")
        if isinstance(self.connection_links, (str, bytes)) or not isinstance(
            self.connection_links, Sequence
        ):
            raise TypeError("connection_links must be an ordered sequence of links")
        links = tuple(self.connection_links)
        if any(not isinstance(link, VpnConnectionLink) for link in links):
            raise TypeError("connection_links must contain VpnConnectionLink values")
        if self.client is not None and any(
            link.username != self.client.username
            or link.protocol is not self.client.protocol
            for link in links
        ):
            raise ValueError("connection links must belong to the rotated client")
        if self.credential is not None:
            for link in links:
                parsed_uri = urlsplit(link.uri.reveal())
                if link.protocol is VpnProtocol.VLESS:
                    link_credential = unquote(parsed_uri.username or "")
                elif link.protocol is VpnProtocol.HYSTERIA:
                    auth = unquote(parsed_uri.username or "")
                    _, separator, link_credential = auth.partition(":")
                    if not separator:
                        link_credential = ""
                else:
                    link_credential = unquote(parsed_uri.password or "")
                if link_credential != self.credential.reveal():
                    raise ValueError(
                        "connection link credential does not match rotation credential"
                    )
        object.__setattr__(self, "connection_links", links)

        if (
            self.operation.status is not VpnOperationStatus.FAILED
            and self.client is None
        ):
            raise ValueError(
                "non-failed rotation must identify the client for reconciliation"
            )
        if self.operation.status is VpnOperationStatus.SUCCEEDED:
            if not links:
                raise ValueError(
                    "successful rotation must include a fresh connection-link snapshot"
                )
        elif self.operation.status is VpnOperationStatus.PARTIAL:
            if self.credential is None and not links:
                raise ValueError(
                    "partial rotation must retain new delivery material "
                    "or require recovery"
                )
        elif self.operation.status is VpnOperationStatus.FAILED:
            if self.client is not None or self.credential is not None or links:
                raise ValueError(
                    "failed rotation cannot include committed client material"
                )


@dataclass(frozen=True, slots=True)
class VpnConfigValidation:
    valid: bool
    problems: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if type(self.valid) is not bool:
            raise TypeError("valid must be bool")
        if isinstance(self.problems, str):
            raise TypeError("problems must be a sequence of strings")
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
        if not isinstance(protocol, VpnProtocol):
            raise TypeError("protocol must be a VpnProtocol")
        if not isinstance(capability, VpnCapability):
            raise TypeError("capability must be a VpnCapability")
        self.protocol = protocol
        self.capability = capability
        super().__init__(
            f"{protocol.value} does not support {capability.value}"
        )


@runtime_checkable
class VpnClientListService(Protocol):
    """Read-only client discovery boundary.

    This narrower interface lets the application migrate list/query paths
    before a protocol's mutation and recovery semantics are ready.
    """

    descriptor: VpnProtocolDescriptor

    def list_clients(self) -> Sequence[VpnClient]: ...


@runtime_checkable
class VpnClientProvisionService(Protocol):
    """Client creation boundary, enabled only after typed native outcomes exist."""

    descriptor: VpnProtocolDescriptor

    def create_client(self, username: str) -> VpnClientCreationResult: ...


@runtime_checkable
class VpnClientService(VpnClientListService, VpnClientProvisionService, Protocol):
    """Combined list/create interface for a fully migrated protocol adapter.

    Deliberately excludes delete/rename. Those remain application-level
    transactions in services.client_service, which owns journals, shared
    metadata, service state and rollback. Do not route handlers directly to
    protocol-level delete/rename methods.
    """


@runtime_checkable
class VpnClientStatusService(Protocol):
    """Optional interface for protocols with a meaningful status source.

    Return None only when the client does not exist. If the client exists but
    presence cannot be determined, return a status with online=None.
    """

    def get_client_status(self, username: str) -> VpnClientStatus | None: ...


@runtime_checkable
class VpnTrafficStatsService(Protocol):
    """Optional interface for protocols with a reliable counter source.

    Return None when no reliable snapshot is available; never substitute zero
    for an API/read failure. The returned counters are source snapshots, not
    the application's persistent lifetime usage totals.
    """

    def get_traffic_stats(self, username: str) -> VpnTrafficStats | None: ...


@runtime_checkable
class VpnConnectionLinkService(Protocol):
    """Optional interface; a client may have multiple links/inbounds."""

    def get_connection_links(self, username: str) -> Sequence[VpnConnectionLink]: ...


@runtime_checkable
class VpnClientConfigExportService(Protocol):
    """Optional interface for protocols that export client configuration files."""

    def export_client_config(self, username: str) -> VpnClientConfig | None: ...


@runtime_checkable
class VpnCredentialRotationService(Protocol):
    """Optional interface; success includes material for the new credentials."""

    def rotate_credentials(
        self,
        username: str,
    ) -> VpnCredentialRotationResult: ...


ConfigT = TypeVar("ConfigT")


@runtime_checkable
class VpnConfigValidationService(Protocol, Generic[ConfigT]):
    """Read-only validation boundary for protocol-native config objects.

    Applying config is intentionally not standardized here: Xray, AWG,
    Hysteria and NaiveProxy have different runtime update and service-state
    semantics. Mutations stay inside their existing native transaction paths.
    """

    descriptor: VpnProtocolDescriptor

    def validate_config(self, config: ConfigT) -> VpnConfigValidation: ...


def ensure_capability(
    descriptor: VpnProtocolDescriptor,
    capability: VpnCapability,
) -> None:
    """Reject unsupported operations before invoking an optional interface."""
    if not isinstance(descriptor, VpnProtocolDescriptor):
        raise TypeError("descriptor must be a VpnProtocolDescriptor")
    if not isinstance(capability, VpnCapability):
        raise TypeError("capability must be a VpnCapability")
    if not descriptor.supports(capability):
        raise UnsupportedVpnCapabilityError(descriptor.protocol, capability)
