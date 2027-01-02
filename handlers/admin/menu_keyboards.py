"""Application-layer adapters that collect data for pure admin keyboards."""

from services.client_service import list_vpn_clients
from services.update_checker import get_update_info
from services.vpn_config_status import (
    get_configurable_protocols,
    get_installed_protocols,
)
from services.xray.link_generator import xray_get_ports
from ui.keyboards import (
    clients_manage_menu_kb,
    clients_menu_kb,
    create_menu_kb,
    main_menu_kb,
    protocol_list_kb,
    system_services_menu_kb,
    vpn_config_menu_kb,
)

_PROTOCOLS = ("vless", "awg", "hysteria", "naiveproxy")


def _total_clients() -> int:
    return sum(len(list_vpn_clients(protocol)) for protocol in _PROTOCOLS)


def build_main_menu_keyboard():
    """Collect live server state, then delegate rendering to the UI layer."""
    total_clients = _total_clients()
    configurable_protocols = get_configurable_protocols()
    installed_protocols = get_installed_protocols()
    update_info = get_update_info()

    return main_menu_kb(
        total_clients=total_clients,
        configurable_protocols=configurable_protocols,
        installed_protocols=installed_protocols,
        available_version=update_info.get("available_version"),
    )


def build_clients_menu_keyboard():
    """Collect the live client count outside the UI layer."""
    return clients_menu_kb(total_clients=_total_clients())


def build_create_menu_keyboard():
    """Load installed protocols outside UI and render the create-client menu."""
    return create_menu_kb(installed_protocols=get_installed_protocols())


def build_clients_manage_menu_keyboard():
    """Load installed protocols and their client counts before rendering."""
    installed = set(get_installed_protocols())
    protocol_by_service = {
        "xray": "vless",
        "awg": "awg",
        "hysteria": "hysteria",
        "naiveproxy": "naiveproxy",
    }
    client_counts = {
        protocol: len(list_vpn_clients(protocol))
        for service, protocol in protocol_by_service.items()
        if service in installed
    }
    return clients_manage_menu_kb(
        installed_protocols=installed,
        client_counts=client_counts,
    )


def build_vpn_config_menu_keyboard():
    """Load configurable protocols outside UI and render their menu."""
    return vpn_config_menu_kb(protocols=get_configurable_protocols())


def build_system_services_menu_keyboard():
    """Load installed protocols outside UI and render the service menu."""
    return system_services_menu_kb(installed_protocols=get_installed_protocols())


def build_protocol_list_keyboard(proto, users):
    """Load VLESS inbound ports outside UI, then render the client list."""
    ports_by_user = (
        {username: xray_get_ports(username) for username in users}
        if proto == "vless"
        else {}
    )
    return protocol_list_kb(proto, users, ports_by_user=ports_by_user)
