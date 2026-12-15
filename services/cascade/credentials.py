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


def _validate_connection(connection: dict) -> dict:
    if not isinstance(connection, dict):
        raise ValueError("Некорректные параметры подключения")

    if set(connection) != set(_FIELDS):
        raise ValueError("Неполный набор параметров подключения")

    result = {key: connection[key] for key in _FIELDS}

    if not all(
        isinstance(value, str) for key, value in result.items() if key != "port"
    ):
        raise ValueError("Некорректные параметры подключения")

    if not isinstance(result["port"], int) or not 1 <= result["port"] <= 65535:
        raise ValueError("Некорректный порт подключения")

    if not result["address"] or not result["uuid"]:
        raise ValueError("Не указан адрес или UUID подключения")

    return result


def load_cascade_credentials() -> dict:
    from data.storage import _load_json

    data = _load_json(str(CASCADE_CREDENTIALS), _DEFAULT)

    if data.get("schema_version") != 1 or not isinstance(data.get("connections"), dict):
        raise ValueError("Повреждено хранилище подключений VPN-каскада")

    return data["connections"]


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
            or current.get("schema_version") != 1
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
