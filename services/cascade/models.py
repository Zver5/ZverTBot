"""Validated, geography-independent models for two-node VPN cascades."""

import re
from dataclasses import asdict, dataclass
from typing import Literal

_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}$")
_HOST_RE = re.compile(r"^(?=.{1,253}$)[a-zA-Z0-9](?:[a-zA-Z0-9.-]*[a-zA-Z0-9])?$")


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
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("Название узла не может быть пустым")
        if not isinstance(self.host, str) or not _HOST_RE.fullmatch(self.host):
            raise ValueError("Некорректный адрес узла")
        if not self.roles or len(set(self.roles)) != len(self.roles):
            raise ValueError("У узла должна быть хотя бы одна уникальная роль")
        if any(role not in {"entry", "exit"} for role in self.roles):
            raise ValueError("Недопустимая роль узла")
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
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("Название цепочки не может быть пустым")
        if len(self.node_ids) != 2 or not all(
            isinstance(item, str) and item for item in self.node_ids
        ):
            raise ValueError("Первая версия поддерживает ровно два узла: вход → выход")
        if self.node_ids[0] == self.node_ids[1]:
            raise ValueError("Входной и выходной узлы должны различаться")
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
