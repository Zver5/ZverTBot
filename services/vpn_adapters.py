"""Protocol-specific adapters for VPN client reads and provisioning."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import ClassVar
from urllib.parse import urlsplit
from uuid import UUID

from config.paths import NAIVEPROXY_ACCESS_LOG
from data.storage import load_awg_registry
from data.traffic import load_usage_strict
from services.awg.client_manager import awg_add_user
from services.awg.runtime import (
    get_latest_handshakes_snapshot,
    get_runtime_peers_snapshot,
)
from services.awg_mutation_journal import (
    load_pending_awg_mutation,
    recover_pending_awg_mutation,
)
from services.hysteria.client_manager import (
    hysteria_add_user,
    hysteria_rotate_credentials,
)
from services.hysteria.config_manager import get_hysteria_users, load_hysteria_config
from services.hysteria.link_generator import hysteria_get_link
from services.hysteria.stats import get_hysteria_online, get_hysteria_traffic
from services.hysteria_mutation_journal import (
    load_pending_hysteria_mutation,
    recover_pending_hysteria_mutation,
)
from services.naiveproxy.client_manager import naiveproxy_add_user
from services.naiveproxy.config_manager import load_naive_config
from services.naiveproxy.link_generator import naiveproxy_get_link
from services.naiveproxy.traffic import (
    NAIVEPROXY_TRAFFIC_STATE,
    collect_access_log_traffic,
    load_naiveproxy_traffic_state,
)
from services.naiveproxy_mutation_journal import (
    load_pending_naiveproxy_mutation,
    recover_pending_naiveproxy_mutation,
)
from services.native_mutation import (
    NativeMutationData,
    NativeMutationResult,
    NativeMutationState,
)
from services.vpn_contracts import (
    VpnCapability,
    VpnClient,
    VpnClientConfig,
    VpnClientCreationResult,
    VpnClientListService,
    VpnClientProvisionService,
    VpnClientStatus,
    VpnClientStatusService,
    VpnConnectionLink,
    VpnCredentialRotationResult,
    VpnCredentialRotationService,
    VpnOperationResult,
    VpnOperationStatus,
    VpnProtocol,
    VpnProtocolDescriptor,
    VpnSecret,
    VpnTrafficStats,
    VpnTrafficStatsService,
)
from services.xray.client_manager import xray_add_user
from services.xray.config_manager import get_vless_inbounds, load_xray_config
from services.xray.link_generator import xray_get_link, xray_get_ports
from services.xray_mutation_journal import (
    load_pending_xray_mutation,
    recover_pending_xray_mutation,
)
from utils.client_operation_lock import client_operation_lock
from utils.service_control import get_service_invocation_id


@dataclass(frozen=True, slots=True)
class _NativeOperationOutcome:
    operation: VpnOperationResult
    data: NativeMutationData = NativeMutationData()


def _native_operation(
    result: NativeMutationResult,
    recover: Callable[[], bool] | None = None,
    load_journal: Callable[[], dict | None] | None = None,
) -> _NativeOperationOutcome:
    """Translate a native transaction into a named, typed application outcome."""
    if not isinstance(result, NativeMutationResult):
        raise TypeError("Native protocol mutations must return NativeMutationResult")
    if result.state is NativeMutationState.COMMITTED:
        return _NativeOperationOutcome(
            VpnOperationResult(VpnOperationStatus.SUCCEEDED, "VPN mutation committed"),
            result.data,
        )
    if result.state is NativeMutationState.UNCERTAIN:
        if not result.operation_id:
            raise RuntimeError(
                "Uncertain native mutation did not return a durable operation ID"
            )
        recovery_message = "automatic recovery was not attempted"
        if load_journal is not None:
            try:
                record = load_journal()
            except Exception:
                record = None
                recovery_message = "recovery journal could not be read"
            if record is not None and record.get("operation_id") == result.operation_id:
                phase = record.get("phase")
                if phase == "rolled_back":
                    return _NativeOperationOutcome(
                        VpnOperationResult(
                            VpnOperationStatus.FAILED,
                            "Native mutation was already rolled back",
                        )
                    )
                if phase == "prepared" and recover is not None:
                    try:
                        recovered = recover()
                    except Exception:
                        recovery_message = "automatic recovery failed"
                    else:
                        if recovered:
                            return _NativeOperationOutcome(
                                VpnOperationResult(
                                    VpnOperationStatus.FAILED,
                                    "Native mutation was rolled back during recovery",
                                )
                            )
                        recovery_message = "recovery did not complete"
                elif phase == "committed":
                    recovery_message = (
                        "commit phase is durable; native outcome needs reconciliation"
                    )
                else:
                    recovery_message = "recovery journal has an unexpected phase"
            else:
                recovery_message = "matching recovery journal was not found"
        return _NativeOperationOutcome(
            VpnOperationResult(
                VpnOperationStatus.RECOVERY_REQUIRED,
                (
                    "Native mutation outcome is uncertain; "
                    f"recovery: {recovery_message}"
                ),
                reconciliation_id=result.operation_id,
            )
        )
    return _NativeOperationOutcome(
        VpnOperationResult(
            VpnOperationStatus.FAILED,
            "VPN mutation failed; inspect server logs for details",
        )
    )


def _connection_links(
    protocol: VpnProtocol,
    username: str,
    raw_links: str | Iterable[str],
) -> tuple[VpnConnectionLink, ...]:
    if isinstance(raw_links, str):
        values = tuple(line.strip() for line in raw_links.splitlines() if line.strip())
    else:
        values = tuple(raw_links)
    links = []
    for index, value in enumerate(values):
        if not isinstance(value, str) or not value:
            raise ValueError("Protocol link generator returned an invalid URI")
        parsed = urlsplit(value)
        port = parsed.port
        if port is None:
            raise ValueError("Protocol link generator returned a URI without a port")
        label = None
        if protocol is VpnProtocol.VLESS:
            # Preserve the legacy labels, which follow configured inbound order.
            label = (
                "MTS/Мегафон/Tele2"
                if index == 0
                else "Билайн"
                if index == 1
                else f"VLESS {port}"
            )
        links.append(
            VpnConnectionLink(
                VpnSecret(value),
                protocol,
                username,
                endpoint_port=port,
                label=label,
            )
        )
    return tuple(links)


class _BaseVpnClientListAdapter:
    """Shared identity validation and locking for protocol client readers."""

    protocol: ClassVar[VpnProtocol]
    capabilities: ClassVar[frozenset[VpnCapability]] = frozenset(
        {VpnCapability.CLIENT_LIST}
    )

    def __init__(self) -> None:
        self.descriptor = VpnProtocolDescriptor(self.protocol, self.capabilities)

    def _load_usernames(self) -> Iterable[str]:
        raise NotImplementedError

    @client_operation_lock
    def list_clients(self) -> tuple[VpnClient, ...]:
        """Return one deterministic, unambiguous snapshot of client identities."""
        names = self._load_usernames()
        if isinstance(names, (str, bytes)):
            raise TypeError("client names must be an iterable of strings")

        clients: list[VpnClient] = []
        seen: dict[str, str] = {}
        for username in names:
            if not isinstance(username, str) or not username.strip():
                raise ValueError(
                    f"{self.protocol.value} contains an invalid client username"
                )
            identity = username.casefold()
            previous = seen.get(identity)
            if previous is not None:
                raise ValueError(
                    f"{self.protocol.value} contains ambiguous client identities "
                    f"{previous!r} and {username!r}"
                )
            seen[identity] = username
            clients.append(VpnClient(username, self.protocol))

        return tuple(
            sorted(
                clients,
                key=lambda client: (
                    client.username.casefold(),
                    client.username,
                ),
            )
        )


class VlessClientListAdapter(_BaseVpnClientListAdapter):
    protocol = VpnProtocol.VLESS
    capabilities = frozenset(
        {
            VpnCapability.CLIENT_LIST,
            VpnCapability.CLIENT_CREATE,
            VpnCapability.TRAFFIC_STATS,
        }
    )

    def _load_usernames(self) -> Iterable[str]:
        try:
            config = load_xray_config()
        except FileNotFoundError:
            return ()

        names_by_identity: dict[str, str] = {}
        identity_by_name: dict[str, str] = {}
        for inbound in get_vless_inbounds(config):
            settings = inbound.get("settings")
            clients = settings.get("clients", []) if isinstance(settings, dict) else []
            if not isinstance(clients, list):
                continue

            for client in clients:
                if not isinstance(client, dict):
                    continue
                username = client.get("email")
                if not username:
                    continue
                client_id = client.get("id")
                if (
                    not isinstance(username, str)
                    or not username.strip()
                    or not isinstance(client_id, str)
                    or not client_id.strip()
                ):
                    raise ValueError(
                        "Xray VLESS client is missing its username or UUID"
                    )
                try:
                    normalized_client_id = str(UUID(client_id))
                except ValueError as exc:
                    raise ValueError(
                        f"Xray VLESS client {username!r} has an invalid UUID"
                    ) from exc

                folded_name = username.casefold()
                existing_id = identity_by_name.get(folded_name)
                if existing_id is not None and existing_id != normalized_client_id:
                    raise ValueError(
                        f"Xray VLESS username {username!r} maps to multiple UUIDs"
                    )
                existing_name = names_by_identity.get(normalized_client_id)
                if existing_name is not None and existing_name != username:
                    raise ValueError(
                        f"Xray VLESS UUID is shared by conflicting usernames "
                        f"{existing_name!r} and {username!r}"
                    )
                identity_by_name[folded_name] = normalized_client_id
                names_by_identity[normalized_client_id] = username

        return tuple(names_by_identity.values())

    @client_operation_lock
    def get_traffic_stats(self, username: str) -> VpnTrafficStats | None:
        """Return the last successful Xray source-counter snapshot for a VLESS user."""
        if username not in self._load_usernames():
            return None
        usage = load_usage_strict()
        clients = usage.get("clients")
        if not isinstance(clients, dict):
            return None
        record = clients.get(username)
        if not isinstance(record, dict) or record.get("proto") != "vless":
            return None

        upload = record.get("_snap_up")
        download = record.get("_snap_down")
        observed_value = record.get("_source_observed_at")
        if (
            type(upload) is not int
            or upload < 0
            or type(download) is not int
            or download < 0
            or not isinstance(observed_value, str)
        ):
            return None
        try:
            observed_at = datetime.fromisoformat(observed_value)
        except ValueError:
            return None
        if observed_at.tzinfo is None or observed_at.utcoffset() is None:
            return None
        counter_epoch = record.get("_counter_epoch")
        if counter_epoch is not None and (
            not isinstance(counter_epoch, str) or not counter_epoch.strip()
        ):
            return None
        return VpnTrafficStats(
            upload_bytes=upload,
            download_bytes=download,
            observed_at=observed_at,
            counter_epoch=counter_epoch,
        )

    @client_operation_lock
    def create_client(self, username: str) -> VpnClientCreationResult:
        native = _native_operation(
            xray_add_user(username),
            recover_pending_xray_mutation,
            load_pending_xray_mutation,
        )
        result = native.operation
        credential = native.data.credential
        if result.status is VpnOperationStatus.SUCCEEDED and credential is None:
            raise RuntimeError(
                "Xray committed client creation without a credential snapshot"
            )
        if result.status is VpnOperationStatus.FAILED:
            return VpnClientCreationResult(result)
        client = VpnClient(username, self.protocol)
        if result.status is VpnOperationStatus.RECOVERY_REQUIRED:
            return VpnClientCreationResult(result, client=client)
        try:
            expected_ports = tuple(xray_get_ports(username))
            links = _connection_links(
                self.protocol,
                username,
                xray_get_link(username),
            )
            actual_ports = tuple(link.endpoint_port for link in links)
            if not expected_ports or actual_ports != expected_ports:
                # xray_get_link() deliberately skips an inbound whose Reality
                # settings cannot be read. A non-empty subset is not a
                # deliverable client snapshot: require every configured
                # client inbound, in its original order.
                links = ()
        except Exception:
            links = ()
            delivery_error = "Client committed, but connection-link generation failed"
        else:
            delivery_error = (
                "Xray committed the client but its complete connection-link "
                "snapshot could not be generated"
            )
        if not links:
            return VpnClientCreationResult(
                VpnOperationResult(
                    VpnOperationStatus.PARTIAL,
                    delivery_error,
                ),
                client=client,
                credential=VpnSecret(credential),
            )
        return VpnClientCreationResult(
            result,
            client=client,
            credential=VpnSecret(credential),
            connection_links=links,
        )


class AwgClientListAdapter(_BaseVpnClientListAdapter):
    protocol = VpnProtocol.AWG
    capabilities = frozenset(
        {
            VpnCapability.CLIENT_LIST,
            VpnCapability.CLIENT_CREATE,
            VpnCapability.CLIENT_STATUS,
            VpnCapability.TRAFFIC_STATS,
        }
    )

    def _load_usernames(self) -> Iterable[str]:
        registry = load_awg_registry()
        if not isinstance(registry, dict):
            raise ValueError("AWG registry has an invalid structure")

        public_keys: dict[str, str] = {}
        for username, peer in registry.items():
            if not isinstance(peer, dict):
                raise ValueError(f"AWG registry entry for {username!r} is invalid")
            public_key = peer.get("pubkey")
            if not isinstance(public_key, str) or not public_key.strip():
                raise ValueError(
                    f"AWG registry entry for {username!r} has no PublicKey"
                )
            previous_name = public_keys.get(public_key)
            if previous_name is not None:
                raise ValueError(
                    f"AWG PublicKey is assigned to multiple clients: "
                    f"{previous_name!r} and {username!r}"
                )
            public_keys[public_key] = username
        return registry.keys()

    @client_operation_lock
    def get_client_status(self, username: str) -> VpnClientStatus | None:
        """Return AWG handshake freshness; unavailable runtime remains unknown."""
        try:
            registry = load_awg_registry()
        except (OSError, RuntimeError):
            return None
        if not isinstance(registry, dict):
            return None
        record = registry.get(username)
        if not isinstance(record, dict):
            return None
        public_key = record.get("pubkey")
        if not isinstance(public_key, str) or not public_key.strip():
            return VpnClientStatus(
                VpnClient(username, self.protocol),
                observed_at=datetime.now(timezone.utc),
            )

        observed_at = datetime.now(timezone.utc)
        client = VpnClient(username, self.protocol)
        try:
            peers = get_runtime_peers_snapshot()
        except (OSError, ValueError, RuntimeError):
            return VpnClientStatus(client, observed_at=observed_at)
        if not isinstance(peers, dict):
            return VpnClientStatus(client, observed_at=observed_at)
        peer = peers.get(public_key)
        if peer is None:
            return VpnClientStatus(client, online=False, observed_at=observed_at)

        try:
            handshakes = get_latest_handshakes_snapshot()
        except (OSError, ValueError, RuntimeError):
            # A failed handshake query is unavailable telemetry, not evidence
            # that the client is offline.
            return VpnClientStatus(client, observed_at=observed_at)
        if not isinstance(handshakes, dict):
            return VpnClientStatus(client, observed_at=observed_at)
        timestamp = handshakes.get(public_key)
        if type(timestamp) is not int or timestamp < 0:
            return VpnClientStatus(client, observed_at=observed_at)
        if timestamp == 0:
            return VpnClientStatus(client, online=False, observed_at=observed_at)

        age = time.time() - timestamp
        if age < 0:
            return VpnClientStatus(client, observed_at=observed_at)
        last_activity = datetime.fromtimestamp(timestamp, timezone.utc)
        return VpnClientStatus(
            client,
            online=age < 300,
            last_activity_at=last_activity,
            observed_at=observed_at,
        )

    @client_operation_lock
    def get_traffic_stats(self, username: str) -> VpnTrafficStats | None:
        """Return the AWG interface's per-peer raw counters in bytes."""
        try:
            registry = load_awg_registry()
        except (OSError, RuntimeError):
            return None
        if not isinstance(registry, dict):
            return None
        record = registry.get(username)
        if not isinstance(record, dict):
            return None
        public_key = record.get("pubkey")
        if not isinstance(public_key, str) or not public_key.strip():
            return None
        try:
            peers = get_runtime_peers_snapshot()
        except (OSError, ValueError, RuntimeError):
            return None
        if not isinstance(peers, dict):
            return None
        peer = peers.get(public_key)
        if peer is None:
            return None
        tx_bytes = getattr(peer, "tx_bytes", None)
        rx_bytes = getattr(peer, "rx_bytes", None)
        if (
            type(tx_bytes) is not int
            or tx_bytes < 0
            or type(rx_bytes) is not int
            or rx_bytes < 0
        ):
            return None
        invocation_id = get_service_invocation_id("awg-quick@awg0.service")
        counter_epoch = (
            f"{invocation_id}:{public_key}" if invocation_id is not None else None
        )
        return VpnTrafficStats(
            upload_bytes=rx_bytes,
            download_bytes=tx_bytes,
            observed_at=datetime.now(timezone.utc),
            counter_epoch=counter_epoch,
        )

    @client_operation_lock
    def create_client(self, username: str) -> VpnClientCreationResult:
        native_result = awg_add_user(username)
        native = _native_operation(
            native_result,
            recover_pending_awg_mutation,
            load_pending_awg_mutation,
        )
        result = native.operation
        assigned_address = native.data.assigned_address
        if result.status is VpnOperationStatus.FAILED:
            return VpnClientCreationResult(result)
        client = VpnClient(username, self.protocol)
        if result.status is VpnOperationStatus.RECOVERY_REQUIRED:
            try:
                record = load_pending_awg_mutation()
            except Exception:
                # The reconciliation ID remains actionable even if the journal
                # is unreadable. Do not turn a typed recovery outcome into an
                # uncaught adapter exception or guess the assigned address.
                record = None
            if (
                record is not None
                and record["operation_id"] == result.reconciliation_id
                and record["username"].casefold() == username.casefold()
            ):
                assigned_address = record["ip"]
            return VpnClientCreationResult(
                result,
                client=client,
                assigned_address=assigned_address,
            )
        content = native.data.client_config
        if not isinstance(content, str) or not content.strip():
            raise RuntimeError(
                "AWG native create committed without an immutable "
                "client config snapshot"
            )
        client_config = VpnClientConfig(
            self.protocol,
            username,
            f"{username}.conf",
            "text/plain",
            VpnSecret(content),
        )
        return VpnClientCreationResult(
            result,
            client=client,
            assigned_address=assigned_address,
            client_config=client_config,
        )


class HysteriaClientListAdapter(_BaseVpnClientListAdapter):
    protocol = VpnProtocol.HYSTERIA
    capabilities = frozenset(
        {
            VpnCapability.CLIENT_LIST,
            VpnCapability.CLIENT_CREATE,
            VpnCapability.CREDENTIAL_ROTATE,
            VpnCapability.CLIENT_STATUS,
            VpnCapability.TRAFFIC_STATS,
        }
    )

    def _load_usernames(self) -> Iterable[str]:
        try:
            return get_hysteria_users(load_hysteria_config()).keys()
        except FileNotFoundError:
            return ()

    @client_operation_lock
    def get_client_status(self, username: str) -> VpnClientStatus | None:
        """Return authoritative Hysteria presence, or unknown on API failure."""
        try:
            users = get_hysteria_users(load_hysteria_config())
        except FileNotFoundError:
            return None
        if username not in users:
            return None
        client = VpnClient(username, self.protocol)
        observed_at = datetime.now(timezone.utc)
        online = get_hysteria_online()
        if online is None:
            return VpnClientStatus(client, observed_at=observed_at)
        devices = online.get(username, 0)
        return VpnClientStatus(
            client,
            online=devices > 0,
            active_devices=devices,
            observed_at=observed_at,
        )

    @client_operation_lock
    def get_traffic_stats(self, username: str) -> VpnTrafficStats | None:
        """Return Hysteria's cumulative tx/rx counters without inventing zero."""
        try:
            users = get_hysteria_users(load_hysteria_config())
        except FileNotFoundError:
            return None
        if username not in users:
            return None
        counters = get_hysteria_traffic()
        if counters is None:
            return None
        client_counters = counters.get(username)
        if not isinstance(client_counters, dict):
            # A valid API response without this client's row is not a measured
            # zero: it may be an incomplete snapshot or an API-side omission.
            return None
        invocation_id = get_service_invocation_id("hysteria-server.service")
        counter_epoch = (
            f"{invocation_id}:{username}" if invocation_id is not None else None
        )
        return VpnTrafficStats(
            upload_bytes=client_counters["tx"],
            download_bytes=client_counters["rx"],
            observed_at=datetime.now(timezone.utc),
            counter_epoch=counter_epoch,
        )

    @client_operation_lock
    def create_client(self, username: str) -> VpnClientCreationResult:
        native = _native_operation(
            hysteria_add_user(username),
            recover_pending_hysteria_mutation,
            load_pending_hysteria_mutation,
        )
        result = native.operation
        credential = native.data.credential
        if result.status is VpnOperationStatus.SUCCEEDED and credential is None:
            raise RuntimeError(
                "Hysteria committed client creation without a credential snapshot"
            )
        if result.status is VpnOperationStatus.FAILED:
            return VpnClientCreationResult(result)
        client = VpnClient(username, self.protocol)
        if result.status is VpnOperationStatus.RECOVERY_REQUIRED:
            return VpnClientCreationResult(result, client=client)
        try:
            links = _connection_links(
                self.protocol,
                username,
                hysteria_get_link(username, password=credential),
            )
        except Exception:
            links = ()
            delivery_error = "Client committed, but connection-link generation failed"
        else:
            delivery_error = "Hysteria committed the client but no link was generated"
        if not links:
            return VpnClientCreationResult(
                VpnOperationResult(VpnOperationStatus.PARTIAL, delivery_error),
                client=client,
                credential=VpnSecret(credential),
            )
        return VpnClientCreationResult(
            result,
            client=client,
            credential=VpnSecret(credential),
            connection_links=links,
        )

    @client_operation_lock
    def rotate_credentials(self, username: str) -> VpnCredentialRotationResult:
        native = _native_operation(
            hysteria_rotate_credentials(username),
            recover_pending_hysteria_mutation,
            load_pending_hysteria_mutation,
        )
        result = native.operation
        credential = native.data.credential
        if result.status is VpnOperationStatus.SUCCEEDED and credential is None:
            raise RuntimeError(
                "Hysteria credential rotation committed without a credential snapshot"
            )
        if result.status is VpnOperationStatus.FAILED:
            return VpnCredentialRotationResult(result)
        client = VpnClient(username, self.protocol)
        if result.status is VpnOperationStatus.RECOVERY_REQUIRED:
            return VpnCredentialRotationResult(result, client=client)
        try:
            links = _connection_links(
                self.protocol,
                username,
                hysteria_get_link(username, password=credential),
            )
        except Exception:
            links = ()
            delivery_error = "Client committed, but connection-link generation failed"
        else:
            delivery_error = (
                "Hysteria credentials rotated but no fresh connection "
                "link was generated"
            )
        if not links:
            return VpnCredentialRotationResult(
                VpnOperationResult(VpnOperationStatus.PARTIAL, delivery_error),
                client=client,
                credential=VpnSecret(credential),
            )
        return VpnCredentialRotationResult(
            result,
            client=client,
            credential=VpnSecret(credential),
            connection_links=links,
        )


class NaiveProxyClientListAdapter(_BaseVpnClientListAdapter):
    protocol = VpnProtocol.NAIVEPROXY
    capabilities = frozenset(
        {
            VpnCapability.CLIENT_LIST,
            VpnCapability.CLIENT_CREATE,
            VpnCapability.TRAFFIC_STATS,
        }
    )

    def _load_usernames(self) -> Iterable[str]:
        try:
            config = load_naive_config()
        except FileNotFoundError:
            return ()
        users = config.get("users")
        if not isinstance(users, dict):
            raise ValueError("NaiveProxy config has an invalid users section")
        return users.keys()

    @client_operation_lock
    def get_traffic_stats(self, username: str) -> VpnTrafficStats | None:
        """Return cumulative byte counters derived from Caddy access-log events."""
        if username not in self._load_usernames():
            return None
        clients = collect_access_log_traffic(
            NAIVEPROXY_ACCESS_LOG,
            NAIVEPROXY_TRAFFIC_STATE,
        )
        counters = clients.get(username)
        if not isinstance(counters, dict):
            return None
        state = load_naiveproxy_traffic_state(NAIVEPROXY_TRAFFIC_STATE)
        observed_value = state.get("observed_at")
        if not isinstance(observed_value, str):
            return None
        try:
            observed_at = datetime.fromisoformat(observed_value)
        except ValueError:
            return None
        if observed_at.tzinfo is None or observed_at.utcoffset() is None:
            return None
        generation_id = state.get("generation_id")
        if generation_id is not None and (
            not isinstance(generation_id, str)
            or len(generation_id) != 32
            or any(char not in "0123456789abcdef" for char in generation_id)
        ):
            return None
        upload = counters.get("uplink")
        download = counters.get("downlink")
        if (
            type(upload) is not int
            or upload < 0
            or type(download) is not int
            or download < 0
        ):
            return None
        return VpnTrafficStats(
            upload_bytes=upload,
            download_bytes=download,
            observed_at=observed_at,
            counter_epoch=generation_id,
        )

    @client_operation_lock
    def create_client(self, username: str) -> VpnClientCreationResult:
        native = _native_operation(
            naiveproxy_add_user(username),
            recover_pending_naiveproxy_mutation,
            load_pending_naiveproxy_mutation,
        )
        result = native.operation
        credential = native.data.credential
        if result.status is VpnOperationStatus.SUCCEEDED and credential is None:
            raise RuntimeError(
                "NaiveProxy committed client creation without a credential snapshot"
            )
        if result.status is VpnOperationStatus.FAILED:
            return VpnClientCreationResult(result)
        client = VpnClient(username, self.protocol)
        if result.status is VpnOperationStatus.RECOVERY_REQUIRED:
            return VpnClientCreationResult(result, client=client)
        try:
            links = _connection_links(
                self.protocol,
                username,
                naiveproxy_get_link(username),
            )
        except Exception:
            links = ()
            delivery_error = "Client committed, but connection-link generation failed"
        else:
            delivery_error = "NaiveProxy committed the client but no link was generated"
        if not links:
            return VpnClientCreationResult(
                VpnOperationResult(VpnOperationStatus.PARTIAL, delivery_error),
                client=client,
                credential=VpnSecret(credential),
            )
        return VpnClientCreationResult(
            result,
            client=client,
            credential=VpnSecret(credential),
            connection_links=links,
        )


VPN_CLIENT_LIST_SERVICES: dict[VpnProtocol, VpnClientListService] = {
    VpnProtocol.VLESS: VlessClientListAdapter(),
    VpnProtocol.AWG: AwgClientListAdapter(),
    VpnProtocol.HYSTERIA: HysteriaClientListAdapter(),
    VpnProtocol.NAIVEPROXY: NaiveProxyClientListAdapter(),
}


def get_vpn_client_list_service(
    protocol: VpnProtocol | str,
) -> VpnClientListService:
    """Resolve the read adapter for one supported client protocol."""
    try:
        normalized = VpnProtocol(protocol)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Unknown VPN client protocol: {protocol!r}") from exc
    return VPN_CLIENT_LIST_SERVICES[normalized]


def get_vpn_client_provision_service(
    protocol: VpnProtocol | str,
) -> VpnClientProvisionService:
    """Resolve a protocol's typed client-creation adapter."""
    try:
        normalized = VpnProtocol(protocol)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Unknown VPN client protocol: {protocol!r}") from exc
    adapter = VPN_CLIENT_LIST_SERVICES[normalized]
    if not isinstance(adapter, VpnClientProvisionService):
        raise ValueError(f"{normalized.value} does not support client creation")
    return adapter


def get_vpn_credential_rotation_service(
    protocol: VpnProtocol | str,
) -> VpnCredentialRotationService:
    """Resolve an optional credential-rotation adapter."""
    try:
        normalized = VpnProtocol(protocol)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Unknown VPN client protocol: {protocol!r}") from exc
    adapter = VPN_CLIENT_LIST_SERVICES[normalized]
    if not isinstance(adapter, VpnCredentialRotationService):
        raise ValueError(f"{normalized.value} does not support credential rotation")
    return adapter

def get_vpn_client_status_service(
    protocol: VpnProtocol | str,
) -> VpnClientStatusService:
    """Resolve an optional typed live-status adapter."""
    try:
        normalized = VpnProtocol(protocol)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Unknown VPN client protocol: {protocol!r}") from exc
    adapter = VPN_CLIENT_LIST_SERVICES[normalized]
    if not isinstance(adapter, VpnClientStatusService):
        raise ValueError(f"{normalized.value} does not support client status")
    return adapter


def get_vpn_traffic_stats_service(
    protocol: VpnProtocol | str,
) -> VpnTrafficStatsService:
    """Resolve an optional typed traffic-counter adapter."""
    try:
        normalized = VpnProtocol(protocol)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Unknown VPN client protocol: {protocol!r}") from exc
    adapter = VPN_CLIENT_LIST_SERVICES[normalized]
    if not isinstance(adapter, VpnTrafficStatsService):
        raise ValueError(f"{normalized.value} does not support traffic stats")
    return adapter
