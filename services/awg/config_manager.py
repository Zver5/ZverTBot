"""Модуль работы с конфигом AmneziaWG (awg0.conf).
Централизует операции чтения/записи файла.
Формат Peer-блока:
    # Name: username
    [Peer]
    PublicKey = ...
    AllowedIPs = 10.66.66.X/32
"""

from dataclasses import dataclass

from config.paths import AWG_CONF
from utils.atomic import atomic_write
from utils.client_operation_lock import client_operation_lock
from utils.logger import logger
from utils.perf import profile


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
        peers.append(
            AwgConfigPeer(
                name=current_name or "Unknown",
                public_key=current["public_key"],
                allowed_ip=current.get("allowed_ip", ""),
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
            flush()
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
            current["allowed_ip"] = value.split(",", 1)[0].strip().split("/", 1)[0]

    flush()
    return peers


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
def ensure_peer_name_in_config(
    public_key: str,
    old_name: str,
    new_name: str,
) -> bool:
    """Idempotently rename the comment belonging to one AWG PublicKey."""
    try:
        content = load_awg_config()
        lines = content.splitlines(keepends=True)
        key_lines = []
        for index, line in enumerate(lines):
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            if (
                key.strip().lower() == "publickey"
                and value.strip().replace(" ", "") == public_key
            ):
                key_lines.append(index)
        if len(key_lines) != 1:
            return False

        peer_start = None
        for index in range(key_lines[0], -1, -1):
            if lines[index].strip().lower() == "[peer]":
                peer_start = index
                break
            if lines[index].strip().lower() == "[interface]":
                break
        if peer_start is None:
            return False

        section_start = -1
        for index in range(peer_start - 1, -1, -1):
            if lines[index].strip().lower() in {"[peer]", "[interface]"}:
                section_start = index
                break

        name_comments = [
            index
            for index in range(section_start + 1, peer_start)
            if lines[index].lstrip().startswith("#")
            and "Name:" in lines[index]
        ]
        if len(name_comments) != 1:
            return False

        comment_index = name_comments[0]
        raw_comment = lines[comment_index]
        newline = raw_comment[len(raw_comment.rstrip("\r\n")) :]
        comment_body = raw_comment.rstrip("\r\n").strip()
        if comment_body == f"# Name: {new_name}":
            return True
        if comment_body != f"# Name: {old_name}":
            return False

        indent = raw_comment[: len(raw_comment) - len(raw_comment.lstrip())]
        lines[comment_index] = f"{indent}# Name: {new_name}{newline}"
        save_awg_config("".join(lines))
        return True
    except Exception as exc:
        logger.error(
            "awg.config.ensure_peer_name_failed | pubkey_prefix=%s | error=%s",
            public_key[:20],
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
