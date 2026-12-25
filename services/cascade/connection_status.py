"""Storage for cascade connection check results."""

import os

from config.paths import DATA_DIR
from data.storage import update_json

CASCADE_CONNECTION_STATUS = DATA_DIR / "vpn_cascade_connection_status.json"

_DEFAULT = {"schema_version": 1, "checks": {}}


def load_connection_checks() -> dict:
    from data.storage import _load_json

    data = _load_json(str(CASCADE_CONNECTION_STATUS), _DEFAULT)
    if (
        not isinstance(data, dict)
        or type(data.get("schema_version")) is not int
        or data["schema_version"] != 1
        or not isinstance(data.get("checks"), dict)
    ):
        raise ValueError("Повреждено хранилище результатов проверки VPN-каскада")

    checks = data["checks"]
    for chain_id, record in checks.items():
        if (
            not isinstance(chain_id, str)
            or not chain_id
            or not isinstance(record, dict)
            or set(record) != {"checked_at", "success", "message"}
            or not isinstance(record.get("checked_at"), str)
            or type(record.get("success")) is not bool
            or not isinstance(record.get("message"), str)
        ):
            raise ValueError("Повреждена запись результата проверки VPN-каскада")
    return checks


def get_connection_check(chain_id: str) -> dict | None:
    if not isinstance(chain_id, str) or not chain_id:
        return None
    return load_connection_checks().get(chain_id)


def save_connection_check(chain_id: str, result: dict) -> None:
    if not isinstance(chain_id, str) or not chain_id:
        raise ValueError("Не указан ID каскада")
    if not isinstance(result, dict):
        raise ValueError("Некорректный результат проверки")

    checked_at = result.get("checked_at")
    success = result.get("success")
    message = result.get("message")

    if (
        not isinstance(checked_at, str)
        or type(success) is not bool
        or not isinstance(message, str)
    ):
        raise ValueError("Некорректные данные результата проверки")

    record = {
        "checked_at": checked_at,
        "success": success,
        "message": message,
    }

    def update(current):
        if (
            not isinstance(current, dict)
            or type(current.get("schema_version")) is not int
            or current["schema_version"] != 1
            or not isinstance(current.get("checks"), dict)
        ):
            raise ValueError("Повреждено хранилище результатов проверки VPN-каскада")
        current["checks"][chain_id] = record
        return current

    update_json(CASCADE_CONNECTION_STATUS, _DEFAULT, update)
    os.chmod(CASCADE_CONNECTION_STATUS, 0o600)


def delete_connection_check(chain_id: str) -> None:
    if not isinstance(chain_id, str) or not chain_id:
        return

    def update(current):
        if (
            not isinstance(current, dict)
            or current.get("schema_version") != 1
            or not isinstance(current.get("checks"), dict)
        ):
            raise ValueError("Повреждено хранилище результатов проверки VPN-каскада")
        current["checks"].pop(chain_id, None)
        return current

    update_json(CASCADE_CONNECTION_STATUS, _DEFAULT, update)
    os.chmod(CASCADE_CONNECTION_STATUS, 0o600)
