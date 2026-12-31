"""Protocol-specific adapters for shared VPN client discovery.

This is the first migration slice: read paths move behind the new contracts
without changing protocol managers, storage formats, handlers, or mutations.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import ClassVar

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
from services.xray.config_manager import get_all_vless_clients, load_xray_config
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
            return get_all_vless_clients(load_xray_config())
        except FileNotFoundError:
            return ()


class AwgClientListAdapter(_BaseVpnClientListAdapter):
    protocol = VpnProtocol.AWG

    def _load_usernames(self) -> Iterable[str]:
        return load_awg_registry().keys()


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
