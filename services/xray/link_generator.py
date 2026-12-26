"""Модуль генерации VLESS ссылок для клиентов Xray.

Формирует ссылки для всех inbound'ов, где клиент реально присутствует.
Параметры Reality берутся непосредственно из текущего Xray-конфига.
"""

import re
import subprocess
from urllib.parse import quote

from config import SERVER_IP
from services.xray.config_manager import get_vless_inbounds, load_xray_config
from utils.logger import logger


def _get_reality_public_key(private_key: str) -> str:
    """Получает PublicKey Reality из privateKey через Xray."""
    result = subprocess.run(
        ["xray", "x25519", "-i", private_key],
        capture_output=True,
        text=True,
        check=True,
    )

    match = re.search(
        r"Password \(PublicKey\):\s*(\S+)",
        result.stdout,
    )
    if not match:
        raise RuntimeError("Xray не вернул PublicKey для Reality")

    return match.group(1)


def _get_inbound_clients(inbound: dict) -> list[dict]:
    """Возвращает только корректные client-объекты из inbound."""
    settings = inbound.get("settings")
    if not isinstance(settings, dict):
        return []
    clients = settings.get("clients")
    if not isinstance(clients, list):
        return []
    return [client for client in clients if isinstance(client, dict)]


def _get_reality_settings(inbound: dict) -> tuple[str, str, str]:
    """Возвращает SNI, public key и short ID из inbound."""
    stream = inbound.get("streamSettings")
    if not isinstance(stream, dict):
        raise RuntimeError("В inbound отсутствуют streamSettings")
    reality = stream.get("realitySettings")
    if not isinstance(reality, dict):
        raise RuntimeError("В inbound отсутствуют realitySettings")

    server_names = reality.get("serverNames")
    sni = (
        server_names[0]
        if isinstance(server_names, list)
        and server_names
        and isinstance(server_names[0], str)
        else ""
    )

    private_key = reality.get("privateKey")
    if not isinstance(private_key, str) or not private_key:
        raise RuntimeError("В Reality inbound отсутствует privateKey")

    short_ids = reality.get("shortIds")
    short_id = (
        short_ids[0]
        if isinstance(short_ids, list) and short_ids and isinstance(short_ids[0], str)
        else ""
    )
    if not short_id:
        raise RuntimeError("В Reality inbound отсутствует shortIds")

    public_key = _get_reality_public_key(private_key)
    return sni, public_key, short_id


def _build_vless_link(
    uuid: str,
    port: int,
    sni: str,
    public_key: str,
    short_id: str,
    username: str,
    flow: str = "",
) -> str:
    """Строит ссылку с Flow, реально заданным у этого клиента."""
    params = [
        "encryption=none",
        "security=reality",
        "type=tcp",
    ]
    if flow:
        params.append(f"flow={quote(flow)}")
    params.extend(
        (
            f"sni={quote(sni)}",
            "fp=chrome",
            f"pbk={quote(public_key)}",
            f"sid={quote(short_id)}",
        )
    )
    return f"vless://{uuid}@{SERVER_IP}:{port}?{'&'.join(params)}#{quote(username)}"


def xray_get_sni_by_port() -> dict[int, str]:
    """Возвращает SNI Reality для каждого VLESS inbound-порта."""
    try:
        config = load_xray_config()
        sni_by_port = {}

        for inbound in get_vless_inbounds(config):
            port = inbound.get("port")
            if type(port) is not int or not 1 <= port <= 65535:
                continue
            try:
                stream = inbound.get("streamSettings")
                reality = (
                    stream.get("realitySettings") if isinstance(stream, dict) else None
                )
                server_names = (
                    reality.get("serverNames") if isinstance(reality, dict) else None
                )
                if (
                    isinstance(server_names, list)
                    and server_names
                    and isinstance(server_names[0], str)
                    and server_names[0]
                ):
                    sni_by_port[port] = server_names[0]
            except (AttributeError, TypeError):
                continue

        return sni_by_port

    except Exception as e:
        logger.error(
            "xray.link.sni_failed | error=%s",
            e,
        )
        return {}



def xray_get_flow_by_username(username: str) -> str:
    """Возвращает единый фактический Flow клиента во всех VLESS inbound."""
    config = load_xray_config()
    flows = {
        client.get("flow") or ""
        for inbound in get_vless_inbounds(config)
        for client in _get_inbound_clients(inbound)
        if client.get("email") == username
    }

    if not flows:
        raise LookupError(f"VLESS client not found: {username}")
    if len(flows) != 1:
        raise ValueError(f"VLESS client has inconsistent Flow values: {username}")

    return next(iter(flows))


def xray_get_link(username: str) -> str:
    """Возвращает VLESS ссылки для клиента."""

    try:
        config = load_xray_config()
        links = []

        for inbound in get_vless_inbounds(config):
            port = inbound.get("port")
            if type(port) is not int or not 1 <= port <= 65535:
                continue

            client = next(
                (
                    item
                    for item in _get_inbound_clients(inbound)
                    if item.get("email") == username
                    and isinstance(item.get("id"), str)
                    and item["id"]
                ),
                None,
            )
            if client is None:
                continue

            try:
                sni, public_key, short_id = _get_reality_settings(inbound)
            except Exception as exc:
                logger.warning(
                    "xray.link.inbound_skipped | port=%s | error=%s", port, exc
                )
                continue

            if sni:
                links.append(
                    _build_vless_link(
                        client["id"],
                        port,
                        sni,
                        public_key,
                        short_id,
                        username,
                        client.get("flow") or "",
                    )
                )

        if not links:
            return ""

        return "\n".join(links)

    except Exception as e:
        logger.error(
            "xray.link.generate_failed | username=%s | error=%s",
            username,
            e,
        )
        return ""


def xray_get_ports(username: str) -> list[int]:
    """Возвращает порты VLESS inbound, где присутствует клиент."""

    try:
        config = load_xray_config()
        ports = []

        for inbound in get_vless_inbounds(config):
            port = inbound.get("port")
            if type(port) is not int or not 1 <= port <= 65535:
                continue

            if any(
                client.get("email") == username
                for client in _get_inbound_clients(inbound)
            ):
                ports.append(port)

        return ports

    except Exception as e:
        logger.error(
            "xray.link.ports_failed | username=%s | error=%s",
            username,
            e,
        )
        return []


def xray_get_link_for_port(username: str, port: int) -> str:
    """Возвращает VLESS ссылку для клиента на конкретном порту."""

    try:
        config = load_xray_config()

        for inbound in get_vless_inbounds(config):
            if inbound.get("port") != port:
                continue

            client = next(
                (
                    item
                    for item in _get_inbound_clients(inbound)
                    if item.get("email") == username
                    and isinstance(item.get("id"), str)
                    and item["id"]
                ),
                None,
            )
            if client is None:
                continue

            sni, public_key, short_id = _get_reality_settings(inbound)
            if not sni:
                continue

            return _build_vless_link(
                client["id"],
                port,
                sni,
                public_key,
                short_id,
                username,
                client.get("flow") or "",
            )

        return ""

    except Exception as e:
        logger.error(
            "xray.link.port_generate_failed | username=%s | port=%s | error=%s",
            username,
            port,
            e,
        )
        return ""
