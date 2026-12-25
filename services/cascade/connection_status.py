"""Storage for cascade connection check results."""

import os
from datetime import datetime

from config.paths import DATA_DIR
from data.storage import update_json

CASCADE_CONNECTION_STATUS = DATA_DIR / "vpn_cascade_connection_status.json"

_DEFAULT = {"schema_version": 1, "checks": {}}


def _validate_check_record(record: object) -> dict:
    if (
        not isinstance(record, dict)
        or set(record) != {"checked_at", "success", "message"}
        or not isinstance(record.get("checked_at"), str)
        or len(record["checked_at"]) > 64
        or type(record.get("success")) is not bool
        or not isinstance(record.get("message"), str)
        or len(record["message"]) > 2048
    ):
        raise ValueError("Некорректные данные результата проверки VPN-каскада")
    try:
        checked_at = datetime.fromisoformat(record["checked_at"])
    except ValueError as exc:
        raise ValueError("Некорректное время проверки VPN-каскада") from exc
    if checked_at.tzinfo is None or checked_at.utcoffset() is None:
        raise ValueError("Время проверки должно содержать часовой пояс")
    return {
        "checked_at": record["checked_at"],
        "success": record["success"],
        "message": record["message"],
    }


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
        if not isinstance(chain_id, str) or not chain_id:
            raise ValueError("Повреждён ID каскада в результатах проверки")
        try:
            _validate_check_record(record)
        except ValueError as exc:
            raise ValueError(
                "Повреждена запись результата проверки VPN-каскада"
            ) from exc
    return checks


def get_connection_check(chain_id: str) -> dict | None:
    if not isinstance(chain_id, str) or not chain_id:
        return None
    return load_connection_checks().get(chain_id)


def save_connection_check(chain_id: str, result: dict) -> None:
    if not isinstance(chain_id, str) or not chain_id:
        raise ValueError("Не указан ID каскада")
    record = _validate_check_record(result)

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
