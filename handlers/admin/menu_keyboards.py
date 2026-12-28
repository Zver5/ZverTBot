"""Application-layer adapters that collect data for pure admin keyboards."""

from services.client_service import get_users_list
from services.update_checker import get_update_info
from services.vpn_config_status import (
    get_configurable_protocols,
    get_installed_protocols,
)

from ui.keyboards import clients_menu_kb, main_menu_kb


_PROTOCOLS = ("vless", "awg", "hysteria", "naiveproxy")


def _total_clients() -> int:
    return sum(len(get_users_list(protocol)) for protocol in _PROTOCOLS)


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
