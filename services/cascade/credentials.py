"""Secure storage for VPN cascade connection credentials."""

import os

from config.paths import DATA_DIR
from data.storage import update_json

CASCADE_CREDENTIALS = DATA_DIR / "vpn_cascade_credentials.json"

_DEFAULT = {"schema_version": 1, "connections": {}}

_FIELDS = (
    "address",
    "port",
    "uuid",
    "flow",
    "server_name",
    "public_key",
    "short_id",
)
_OPTIONAL_FIELDS = ("spider_x",)


def _validate_connection(connection: dict) -> dict:
    if not isinstance(connection, dict):
        raise ValueError("Некорректные параметры подключения")

    if not set(_FIELDS).issubset(connection) or set(connection) - set(
        _FIELDS + _OPTIONAL_FIELDS
    ):
        raise ValueError("Неполный или неподдерживаемый набор параметров подключения")

    result = {key: connection[key] for key in _FIELDS}
    if "spider_x" in connection:
        result["spider_x"] = connection["spider_x"]

    if not all(
        isinstance(value, str) for key, value in result.items() if key != "port"
    ):
        raise ValueError("Некорректные параметры подключения")

    if type(result["port"]) is not int or not 1 <= result["port"] <= 65535:
        raise ValueError("Некорректный порт подключения")

    if not result["address"] or not result["uuid"]:
        raise ValueError("Не указан адрес или UUID подключения")
    try:
        from services.cascade.config_builder import build_cascade_outbound

        build_cascade_outbound(
            tag="zvertbot-cascade-validation",
            address=result["address"],
            port=result["port"],
            uuid=result["uuid"],
            flow=result["flow"],
            server_name=result["server_name"],
            public_key=result["public_key"],
            short_id=result["short_id"],
            spider_x=result.get("spider_x", ""),
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("Некорректные параметры подключения VPN-каскада") from exc

    return result


def load_cascade_credentials() -> dict:
    from data.storage import _load_json

    data = _load_json(str(CASCADE_CREDENTIALS), _DEFAULT)

    if (
        not isinstance(data, dict)
        or type(data.get("schema_version")) is not int
        or data["schema_version"] != 1
        or not isinstance(data.get("connections"), dict)
    ):
        raise ValueError("Повреждено хранилище подключений VPN-каскада")

    connections = data["connections"]
    try:
        for chain_id, connection in connections.items():
            if not isinstance(chain_id, str) or not chain_id:
                raise ValueError("Некорректный ID цепочки в хранилище подключений")
            _validate_connection(connection)
    except (TypeError, ValueError) as exc:
        raise ValueError("Повреждено хранилище подключений VPN-каскада") from exc
    return connections


def get_cascade_credentials(chain_id: str) -> dict | None:
    if not isinstance(chain_id, str) or not chain_id:
        return None

    return load_cascade_credentials().get(chain_id)


def save_cascade_credentials(chain_id: str, connection: dict) -> None:
    if not isinstance(chain_id, str) or not chain_id:
        raise ValueError("Не указан ID цепочки")

    validated = _validate_connection(connection)

    def update(current):
        if (
            not isinstance(current, dict)
            or type(current.get("schema_version")) is not int
            or current["schema_version"] != 1
            or not isinstance(current.get("connections"), dict)
        ):
            raise ValueError("Повреждено хранилище подключений VPN-каскада")

        current["connections"][chain_id] = validated
        return current

    update_json(CASCADE_CREDENTIALS, _DEFAULT, update)
    os.chmod(CASCADE_CREDENTIALS, 0o600)


def delete_cascade_credentials(chain_id: str) -> None:
    if not isinstance(chain_id, str) or not chain_id:
        return

    def update(current):
        if (
            not isinstance(current, dict)
            or current.get("schema_version") != 1
            or not isinstance(current.get("connections"), dict)
        ):
            raise ValueError("Повреждено хранилище подключений VPN-каскада")

        current["connections"].pop(chain_id, None)
        return current

    update_json(CASCADE_CREDENTIALS, _DEFAULT, update)
    os.chmod(CASCADE_CREDENTIALS, 0o600)
