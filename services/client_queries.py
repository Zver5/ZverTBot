"""Read-only client query DTOs used by UI and callback authorization."""

from dataclasses import dataclass

from config import SERVER_IP
from data.storage import load_awg_registry
from services.awg.config_generator import get_awg_port
from services.bindings import get_client_bindings
from services.client_service import list_vpn_clients
from services.hysteria.config_manager import get_hysteria_port, load_hysteria_config
from services.naiveproxy.config_manager import load_naive_config
from services.xray.link_generator import xray_get_flow_by_username, xray_get_sni_by_port
from utils.client_operation_lock import client_operation_lock


@dataclass(frozen=True)
class ClientMenuSnapshot:
    """One consistent read of a chat's bindings and available protocol users."""

    client_names: tuple[str, ...]
    vless_users: tuple[str, ...]
    awg_users: tuple[str, ...]
    hysteria_users: tuple[str, ...]
    naiveproxy_users: tuple[str, ...]
    single_client_protocol: str | None


@dataclass(frozen=True)
class ClientCardData:
    """Protocol-specific data required to render a newly created client card."""

    server_ip: str
    host: str | None = None
    port: int | str | None = None
    client_ip: str | None = None
    flow: str | None = None
    flow_error: bool = False
    sni_by_port: tuple[tuple[int, str], ...] = ()


def _resolve_protocol(username: str, users_by_protocol: dict[str, tuple[str, ...]]):
    target = username.casefold()
    matches = [
        protocol
        for protocol, users in users_by_protocol.items()
        if any(user.casefold() == target for user in users)
    ]
    if len(matches) > 1:
        raise ValueError(
            f"Клиент {username!r} одновременно присутствует в протоколах: "
            f"{', '.join(matches)}"
        )
    return matches[0] if matches else None


@client_operation_lock
def get_client_menu_snapshot(chat_id: int | str) -> ClientMenuSnapshot:
    """Load bindings and each protocol user list exactly once for menu rendering."""
    client_names = tuple(get_client_bindings(str(chat_id)))
    users_by_protocol = {
        "vless": tuple(client.username for client in list_vpn_clients("vless")),
        "awg": tuple(client.username for client in list_vpn_clients("awg")),
        "hysteria": tuple(client.username for client in list_vpn_clients("hysteria")),
        "naiveproxy": tuple(
            client.username for client in list_vpn_clients("naiveproxy")
        ),
    }
    single_client_protocol = (
        _resolve_protocol(client_names[0], users_by_protocol)
        if len(client_names) == 1
        else None
    )
    return ClientMenuSnapshot(
        client_names=client_names,
        vless_users=users_by_protocol["vless"],
        awg_users=users_by_protocol["awg"],
        hysteria_users=users_by_protocol["hysteria"],
        naiveproxy_users=users_by_protocol["naiveproxy"],
        single_client_protocol=single_client_protocol,
    )


@client_operation_lock
def get_client_card_data(username: str, protocol: str) -> ClientCardData:
    """Read protocol configuration once and return presentation-ready values."""
    if protocol == "naiveproxy":
        config = load_naive_config()
        return ClientCardData(
            server_ip=SERVER_IP,
            host=config["host"],
            port=config["port"],
        )

    if protocol == "hysteria":
        try:
            port = get_hysteria_port(load_hysteria_config()) or "N/A"
        except Exception:
            port = "N/A"
        return ClientCardData(server_ip=SERVER_IP, port=port)

    if protocol == "vless":
        flow = None
        flow_error = False
        try:
            flow = xray_get_flow_by_username(username)
        except Exception:
            flow_error = True

        try:
            sni_by_port = tuple(sorted(xray_get_sni_by_port().items()))
        except Exception:
            sni_by_port = ()

        return ClientCardData(
            server_ip=SERVER_IP,
            flow=flow,
            flow_error=flow_error,
            sni_by_port=sni_by_port,
        )

    registry = load_awg_registry()
    client = registry.get(username, {})
    try:
        port = get_awg_port() or "N/A"
    except Exception:
        port = "N/A"
    return ClientCardData(
        server_ip=SERVER_IP,
        port=port,
        client_ip=client.get("ip", "N/A"),
    )
