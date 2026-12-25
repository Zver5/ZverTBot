"""Storage for cascade connection check results."""

import os
from datetime import datetime, timezone

from config.paths import DATA_DIR
from data.storage import update_json
from utils.client_operation_lock import client_operation_lock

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


def _validate_store(data: object) -> dict:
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


def load_connection_checks() -> dict:
    from data.storage import _load_json

    return _validate_store(_load_json(str(CASCADE_CONNECTION_STATUS), _DEFAULT))


def get_connection_check(chain_id: str) -> dict | None:
    if not isinstance(chain_id, str) or not chain_id:
        return None
    return load_connection_checks().get(chain_id)


def save_connection_check(chain_id: str, result: dict) -> None:
    if not isinstance(chain_id, str) or not chain_id:
        raise ValueError("Не указан ID каскада")
    record = _validate_check_record(result)

    def update(current):
        checks = _validate_store(current)
        checks[chain_id] = record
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


@client_operation_lock
def save_connection_check_if_current(
    chain_id,
    expected_chain,
    expected_credentials,
    result,
    *,
    expected_outbound=None,
    require_active=False,
):
    """Save a connectivity result only if its cascade snapshot is still current."""
    if (
        not isinstance(chain_id, str)
        or not chain_id
        or not isinstance(expected_chain, dict)
        or not isinstance(expected_credentials, dict)
        or not isinstance(result, dict)
        or type(result.get("success")) is not bool
        or not isinstance(result.get("message"), str)
        or type(require_active) is not bool
    ):
        raise ValueError("Некорректные данные для сохранения результата проверки")

    from services.cascade.credentials import get_cascade_credentials
    from services.cascade.repository import load_registry

    registry = load_registry()
    chain = registry["chains"].get(chain_id)
    if chain != expected_chain:
        return False
    if require_active and not (
        chain.get("enabled") is True and chain.get("status") == "active"
    ):
        return False
    if get_cascade_credentials(chain_id) != expected_credentials:
        return False

    if expected_outbound is not None:
        from services.xray import config_manager

        if not isinstance(expected_outbound, dict):
            raise ValueError("Некорректный ожидаемый outbound каскада")
        config = config_manager.load_xray_config()
        outbounds = config.get("outbounds") if isinstance(config, dict) else None
        if not isinstance(outbounds, list):
            return False
        matching = [
            item
            for item in outbounds
            if isinstance(item, dict)
            and item.get("tag") == expected_outbound.get("tag")
        ]
        if len(matching) != 1 or matching[0] != expected_outbound:
            return False

    save_connection_check(
        chain_id,
        {
            "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "success": result["success"],
            "message": result["message"][:2048],
        },
    )
    return True
