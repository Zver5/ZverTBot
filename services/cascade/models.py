"""Validated, geography-independent models for two-node VPN cascades."""

import ipaddress
import re
from dataclasses import asdict, dataclass
from typing import Literal

_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}$")


def validate_cascade_host(host: str) -> str:
    """Validate an IPv4/IPv6 address or a DNS hostname."""
    if not isinstance(host, str):
        raise ValueError("Введите IP-адрес или доменное имя без протокола и порта")

    value = host.strip()
    if not value or len(value) > 253:
        raise ValueError("Введите корректный IP-адрес или доменное имя")

    try:
        ipaddress.ip_address(value)
        return value
    except ValueError:
        pass

    if re.fullmatch(r"[0-9.]+", value):
        raise ValueError("Некорректный IP-адрес")

    hostname = value[:-1] if value.endswith(".") else value
    labels = hostname.split(".")
    if not hostname or any(
        not label
        or len(label) > 63
        or label.startswith("-")
        or label.endswith("-")
        or not re.fullmatch(r"[a-zA-Z0-9-]+", label)
        for label in labels
    ):
        raise ValueError(
            "Введите корректный IP-адрес или доменное имя без протокола и порта"
        )

    return value


@dataclass(frozen=True)
class CascadeServer:
    """A registered machine; its name/location are descriptive, not routing rules."""

    id: str
    name: str
    host: str
    location: str = ""
    roles: tuple[Literal["entry", "exit"], ...] = ("entry", "exit")
    ssh_port: int = 22
    ssh_user: str = "root"
    xray_managed: bool = False

    def __post_init__(self):
        if not isinstance(self.id, str) or not _ID_RE.fullmatch(self.id):
            raise ValueError("Некорректный ID узла")
        if (
            not isinstance(self.name, str)
            or not self.name.strip()
            or any(ord(char) < 32 for char in self.name)
        ):
            raise ValueError(
                "Название узла не может быть пустым или содержать управляющие символы"
            )
        if not isinstance(self.location, str) or any(
            ord(char) < 32 for char in self.location
        ):
            raise ValueError("Местоположение узла должно быть корректной строкой")
        if not isinstance(self.host, str) or self.host != self.host.strip():
            raise ValueError("Некорректный адрес узла")
        try:
            validate_cascade_host(self.host)
        except ValueError as exc:
            raise ValueError("Некорректный адрес узла") from exc
        if not isinstance(self.roles, (list, tuple)):
            raise ValueError("Роли узла должны быть списком или кортежем")
        if not self.roles or any(not isinstance(role, str) for role in self.roles):
            raise ValueError("У узла должна быть хотя бы одна корректная роль")
        if len(set(self.roles)) != len(self.roles):
            raise ValueError("У узла должна быть хотя бы одна уникальная роль")
        if any(role not in {"entry", "exit"} for role in self.roles):
            raise ValueError("Недопустимая роль узла")
        if not isinstance(self.xray_managed, bool):
            raise ValueError("xray_managed должен иметь логический тип")
        if (
            isinstance(self.ssh_port, bool)
            or not isinstance(self.ssh_port, int)
            or not 1 <= self.ssh_port <= 65535
        ):
            raise ValueError("SSH-порт должен быть в диапазоне 1–65535")
        if not isinstance(self.ssh_user, str) or not self.ssh_user.strip():
            raise ValueError("SSH-пользователь не может быть пустым")

    def to_dict(self) -> dict:
        result = asdict(self)
        result["roles"] = list(self.roles)
        return result


@dataclass(frozen=True)
class Cascade:
    """A named chain. The first release validates exactly entry -> exit."""

    id: str
    name: str
    node_ids: tuple[str, ...]
    enabled: bool = False
    status: str = "draft"

    def __post_init__(self):
        if not isinstance(self.id, str) or not _ID_RE.fullmatch(self.id):
            raise ValueError("Некорректный ID цепочки")
        if (
            not isinstance(self.name, str)
            or not self.name.strip()
            or any(ord(char) < 32 for char in self.name)
        ):
            raise ValueError(
                "Название цепочки не может быть пустым или содержать "
                "управляющие символы"
            )
        if not isinstance(self.node_ids, (list, tuple)):
            raise ValueError("Состав цепочки должен быть списком или кортежем")
        if len(self.node_ids) != 2 or not all(
            isinstance(item, str) and _ID_RE.fullmatch(item)
            for item in self.node_ids
        ):
            raise ValueError("Первая версия поддерживает ровно два узла: вход → выход")
        if self.node_ids[0] == self.node_ids[1]:
            raise ValueError("Входной и выходной узлы должны различаться")
        if not isinstance(self.enabled, bool):
            raise ValueError("enabled должен иметь логический тип")
        if not isinstance(self.status, str):
            raise ValueError("Статус цепочки должен быть строкой")
        if self.status not in {"draft", "active", "degraded", "disabled", "error"}:
            raise ValueError("Недопустимый статус цепочки")

    @property
    def entry_node_id(self) -> str:
        return self.node_ids[0]

    @property
    def exit_node_id(self) -> str:
        return self.node_ids[1]

    def to_dict(self) -> dict:
        result = asdict(self)
        result["node_ids"] = list(self.node_ids)
        return result
