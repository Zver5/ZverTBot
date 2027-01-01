"""Test package helpers for ZverTBot."""

from services.vpn_contracts import VpnClient, VpnProtocol


def make_vpn_clients(names, protocol="vless"):
    """Build typed VPN identities for application-service test doubles."""
    selected_protocol = VpnProtocol(protocol)
    return tuple(
        VpnClient(username=name, protocol=selected_protocol)
        for name in names
    )
