"""Protocol-specific adapters for shared VPN client discovery.

This is the first migration slice: read paths move behind the new contracts
without changing protocol managers, storage formats, handlers, or mutations.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import ClassVar
from uuid import UUID

from data.storage import load_awg_registry
from services.hysteria.config_manager import get_hysteria_users, load_hysteria_config
from services.naiveproxy.config_manager import load_naive_config
from services.vpn_contracts import (
    VpnCapability,
    VpnClient,
    VpnClientListService,
    VpnProtocol,
    VpnProtocolDescriptor,
)
from services.xray.config_manager import get_vless_inbounds, load_xray_config
from utils.client_operation_lock import client_operation_lock


class _BaseVpnClientListAdapter:
    """Shared identity validation and locking for protocol client readers."""

    protocol: ClassVar[VpnProtocol]

    def __init__(self) -> None:
        self.descriptor = VpnProtocolDescriptor(
            self.protocol,
            frozenset({VpnCapability.CLIENT_LIST}),
        )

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
                raise ValueError("Xray VLESS inbound has an invalid clients section")

            for client in clients:
                if not isinstance(client, dict):
                    raise ValueError("Xray VLESS inbound contains an invalid client")
                username = client.get("email")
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
                if (
                    existing_id is not None
                    and existing_id != normalized_client_id
                ):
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


class AwgClientListAdapter(_BaseVpnClientListAdapter):
    protocol = VpnProtocol.AWG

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


class HysteriaClientListAdapter(_BaseVpnClientListAdapter):
    protocol = VpnProtocol.HYSTERIA

    def _load_usernames(self) -> Iterable[str]:
        try:
            return get_hysteria_users(load_hysteria_config()).keys()
        except FileNotFoundError:
            return ()


class NaiveProxyClientListAdapter(_BaseVpnClientListAdapter):
    protocol = VpnProtocol.NAIVEPROXY

    def _load_usernames(self) -> Iterable[str]:
        try:
            config = load_naive_config()
        except FileNotFoundError:
            return ()
        users = config.get("users")
        if not isinstance(users, dict):
            raise ValueError("NaiveProxy config has an invalid users section")
        return users.keys()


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
