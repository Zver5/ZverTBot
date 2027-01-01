"""Модуль работы с конфигом AmneziaWG (awg0.conf).
Централизует операции чтения/записи файла.
Формат Peer-блока:
    # Name: username
    [Peer]
    PublicKey = ...
    AllowedIPs = 10.66.66.X/32
"""

import ipaddress
from dataclasses import dataclass
from urllib.parse import urlsplit

from config.paths import AWG_CONF
from utils.atomic import atomic_write
from utils.client_operation_lock import client_operation_lock
from utils.logger import logger
from utils.perf import profile
from utils.validators import validate_username


def get_awg_readiness(content: str) -> tuple[bool, list[str]]:
    """Проверяет, готов ли AWG-конфиг серверного интерфейса."""
    problems: list[str] = []

    if not isinstance(content, str) or not content.strip():
        return False, ["Конфигурация AWG пустая"]

    interface_lines: list[str] = []
    in_interface = False

    for line in content.splitlines():
        stripped = line.strip()

        if stripped.startswith("["):
            in_interface = stripped.lower() == "[interface]"
            continue

        if in_interface and stripped and not stripped.startswith("#"):
            interface_lines.append(stripped)

    if not interface_lines:
        return False, ["[Interface] не найден"]

    fields: dict[str, str] = {}
    for line in interface_lines:
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        fields[key.strip().lower()] = value.strip()

    private_key = fields.get("privatekey")
    if not private_key:
        problems.append("не указан PrivateKey")
    elif private_key.startswith("REPLACE_WITH_"):
        problems.append("PrivateKey содержит шаблонное значение")

    if not fields.get("address"):
        problems.append("не указан Address")

    if not fields.get("listenport"):
        problems.append("не указан ListenPort")

    return not problems, problems


@dataclass(frozen=True)
class AwgConfigPeer:
    """Peer из серверного AWG-конфига."""

    name: str
    public_key: str
    allowed_ip: str
    allowed_ips: tuple[str, ...] = ()


def load_awg_config() -> str:
    """Загружает содержимое awg0.conf."""
    with open(AWG_CONF, encoding="utf-8") as f:
        return f.read()


def parse_awg_interface(content: str) -> dict[str, str]:
    """Разбирает параметры секции [Interface]."""
    fields: dict[str, str] = {}
    in_interface = False

    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("["):
            in_interface = line.lower() == "[interface]"
            continue
        if not in_interface or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        fields[key.strip().lower()] = value.strip()

    return fields


def get_awg_interface_params() -> dict[str, str]:
    """Возвращает параметры серверной секции [Interface]."""
    return parse_awg_interface(load_awg_config())


def get_awg_listen_port() -> str | None:
    """Возвращает ListenPort серверного AWG-конфига."""
    return get_awg_interface_params().get("listenport")


def parse_awg_peers(content: str) -> list[AwgConfigPeer]:
    """Разбирает клиентские [Peer]-блоки из серверного AWG-конфига."""
    peers: list[AwgConfigPeer] = []
    current_name: str | None = None
    current: dict[str, str] | None = None

    def flush() -> None:
        if current is None or not current.get("public_key"):
            return
        raw_allowed_ips = current.get("allowed_ip", "")
        allowed_ips = tuple(
            value.strip()
            for value in raw_allowed_ips.split(",")
            if value.strip()
        )
        first_ip = allowed_ips[0].split("/", 1)[0] if allowed_ips else ""
        peers.append(
            AwgConfigPeer(
                name=current_name or "Unknown",
                public_key=current["public_key"],
                allowed_ip=first_ip,
                allowed_ips=allowed_ips,
            )
        )

    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        if line.startswith("#"):
            if "Name:" in line:
                if current is not None:
                    flush()
                    current = None
                current_name = line.split("Name:", 1)[1].strip()
            continue

        if line.lower() == "[peer]":
            if current is not None:
                flush()
                current_name = None
            current = {"public_key": "", "allowed_ip": ""}
            continue

        if current is None or "=" not in line:
            continue

        key, value = line.split("=", 1)
        key = key.strip().lower()
        value = value.strip()

        if key == "publickey":
            current["public_key"] = value.replace(" ", "")
        elif key == "allowedips":
            current["allowed_ip"] = value.strip()

    flush()
    return peers



def validate_awg_client_config(content: str, assigned_address: str) -> None:
    """Validate a generated client export before its native mutation is committed."""
    if not isinstance(content, str) or not content.strip():
        raise ValueError("AWG client config must be a non-empty string")

    sections: dict[str, list[dict[str, str]]] = {}
    current: dict[str, str] | None = None
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip().casefold()
            if not section:
                raise ValueError("AWG client config contains an empty section")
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
        if key in current:
            raise ValueError(f"AWG client config contains duplicate field {key}")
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
    if required_interface_fields - interface.keys():
        raise ValueError(
            "AWG client config is missing required AmneziaWG Interface fields"
        )

    raw_addresses = interface["address"].split(",")
    if any(not value.strip() for value in raw_addresses):
        raise ValueError("AWG client config contains an empty Address entry")
    try:
        configured_addresses = {
            ipaddress.ip_interface(value.strip()).ip for value in raw_addresses
        }
        expected_address = ipaddress.ip_address(assigned_address)
    except ValueError as exc:
        raise ValueError("AWG client config contains an invalid Address") from exc
    if expected_address not in configured_addresses:
        raise ValueError("AWG client config Address does not match assigned_address")

    for peer in peers:
        public_key = peer.get("publickey")
        endpoint = peer.get("endpoint")
        allowed_ips = peer.get("allowedips")
        if not public_key or not endpoint or not allowed_ips:
            raise ValueError(
                "AWG client config Peer must include PublicKey, Endpoint and AllowedIPs"
            )
        try:
            parsed_endpoint = urlsplit(f"//{endpoint}")
            hostname = parsed_endpoint.hostname
            port = parsed_endpoint.port
            username = parsed_endpoint.username
            password = parsed_endpoint.password
        except ValueError as exc:
            raise ValueError("AWG client config contains an invalid Endpoint") from exc
        if (
            not hostname
            or any(char.isspace() for char in hostname)
            or parsed_endpoint.path
            or parsed_endpoint.query
            or parsed_endpoint.fragment
            or port is None
            or not 1 <= port <= 65535
            or username is not None
            or password is not None
        ):
            raise ValueError("AWG client config contains an invalid Endpoint")

        networks = [value.strip() for value in allowed_ips.split(",")]
        if not networks or any(not value for value in networks):
            raise ValueError("AWG client config contains an empty AllowedIPs entry")
        try:
            for network in networks:
                ipaddress.ip_network(network, strict=False)
        except ValueError as exc:
            raise ValueError("AWG client config contains invalid AllowedIPs") from exc

def get_awg_peers() -> list[AwgConfigPeer]:
    """Возвращает клиентские peers из серверного AWG-конфига."""
    return parse_awg_peers(load_awg_config())


@client_operation_lock
def save_awg_config(content: str) -> None:
    """
    Сохраняет содержимое awg0.conf.

    Args:
        content: Новое содержимое файла
    """
    atomic_write(AWG_CONF, content)


@client_operation_lock
def add_peer_to_config(username: str, pub: str, ip: str) -> None:
    """
    Добавляет Peer-блок в awg0.conf.

    Args:
        username: Имя клиента (для комментария)
        pub: PublicKey клиента
        ip: IP-адрес клиента (например: 10.66.66.12)
    """
    if not validate_username(username):
        raise ValueError("Некорректное имя клиента AWG")
    peer_block = (
        f"\n# Name: {username}\n[Peer]\nPublicKey = {pub}\nAllowedIPs = {ip}/32\n"
    )

    content = load_awg_config()
    content += peer_block

    atomic_write(AWG_CONF, content)

    logger.info(
        "awg.config.peer_added | username=%s | ip=%s",
        username,
        ip,
    )


@client_operation_lock
def remove_peer_from_config(pub: str) -> bool:
    """Remove exactly one peer block from awg0.conf by normalized PublicKey."""
    try:
        with open(AWG_CONF, encoding="utf-8") as file:
            lines = file.readlines()

        matches = []
        for index, line in enumerate(lines):
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            if (
                key.strip().lower() == "publickey"
                and value.strip().replace(" ", "") == pub
            ):
                matches.append(index)

        if len(matches) != 1:
            logger.warning(
                "awg.config.peer_remove_match_count | pubkey_prefix=%s | count=%s",
                pub[:20],
                len(matches),
            )
            return False

        public_key_index = matches[0]
        peer_start = None
        for index in range(public_key_index, -1, -1):
            if lines[index].strip().lower() == "[peer]":
                peer_start = index
                break
            if lines[index].strip().lower() == "[interface]":
                break
        if peer_start is None:
            logger.error(
                "awg.config.peer_block_invalid | pubkey_prefix=%s",
                pub[:20],
            )
            return False

        start_index = peer_start
        if (
            start_index > 0
            and lines[start_index - 1].strip().lower().startswith("# name:")
        ):
            start_index -= 1

        end_index = len(lines)
        for index in range(public_key_index + 1, len(lines)):
            if lines[index].strip().startswith("["):
                end_index = index
                if (
                    lines[index].strip().lower() == "[peer]"
                    and index > 0
                    and lines[index - 1].strip().lower().startswith("# name:")
                ):
                    end_index = index - 1
                break

        del lines[start_index:end_index]
        atomic_write(AWG_CONF, "".join(lines))

        logger.info(
            "awg.config.peer_removed | pubkey_prefix=%s",
            pub[:20],
        )
        return True

    except Exception as exc:
        logger.error(
            "awg.config.peer_remove_failed | error=%s",
            exc,
        )
        return False


@profile()
@client_operation_lock
def rename_peer_in_config(old_name: str, new_name: str) -> bool:
    """
    Переименовывает клиента в awg0.conf (замена комментария # Name:).

    Args:
        old_name: Старое имя клиента
        new_name: Новое имя клиента

    Returns:
        bool: True если клиент найден и переименован, False иначе
    """
    try:
        if not validate_username(new_name):
            return False
        content = load_awg_config()
        old_comment = f"# Name: {old_name}"
        new_comment = f"# Name: {new_name}"

        lines = content.splitlines(keepends=True)
        changed = False

        for index, line in enumerate(lines):
            line_body = line.rstrip("\r\n")
            if line_body == old_comment:
                lines[index] = new_comment + line[len(line_body) :]
                changed = True

        if not changed:
            logger.warning(
                "awg.config.rename_not_found | username=%s",
                old_name,
            )
            return False

        save_awg_config("".join(lines))

        logger.info(
            "awg.config.peer_renamed | old_username=%s | new_username=%s",
            old_name,
            new_name,
        )
        return True

    except Exception as e:
        logger.error(
            "awg.config.rename_failed | old_username=%s | new_username=%s | error=%s",
            old_name,
            new_name,
            e,
        )
        return False
