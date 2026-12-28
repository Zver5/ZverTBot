"""
Модуль работы с файлами трафика для ZverTBot.
Централизует операции load/save для usage.json (накопительный учёт трафика).
"""

import json
import os
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path

from config.paths import USAGE_JSON
from utils.atomic import atomic_write
from utils.client_operation_lock import client_operation_lock
from utils.logger import logger


def load_usage(usage_path: str = USAGE_JSON) -> dict:
    """Загрузка накопительного трафика из usage.json

    Args:
        usage_path: Путь к usage.json

    Returns:
        Словарь с данными трафика (clients, updated) или пустой словарь
    """
    try:
        if os.path.exists(usage_path):
            with open(usage_path) as f:
                return json.load(f)
    except Exception as e:
        logger.error(
            "traffic.load.failed | error=%s",
            e,
        )
    return {}


def save_usage(data: dict, usage_path: str = USAGE_JSON):
    """Сохранение накопительного трафика в usage.json

    Args:
        data: Словарь с данными трафика
        usage_path: Путь к usage.json
    """
    try:
        content = json.dumps(data, indent=2, ensure_ascii=False)
        atomic_write(usage_path, content)
    except Exception as e:
        logger.error(
            "traffic.save.failed | error=%s",
            e,
        )


def get_client_traffic(username: str, usage_path: str = USAGE_JSON) -> dict:
    """Получение трафика конкретного клиента"""

    try:
        data = load_usage(usage_path)

        clients = data.get("clients", {})

        client = clients.get(username)

        if not client:
            logger.warning(
                "traffic.client.not_found | username=%s",
                username,
            )
            return {"uplink": 0, "downlink": 0, "total": 0}

        return {
            "uplink": int(client.get("uplink", 0)),
            "downlink": int(client.get("downlink", 0)),
            "total": int(client.get("total", 0)),
        }

    except Exception as e:
        logger.error(
            "traffic.client.get_failed | username=%s | error=%s",
            username,
            e,
        )

    return {"uplink": 0, "downlink": 0, "total": 0}


def _preserve_corrupt_usage(usage_path: str | os.PathLike) -> Path:
    """Preserve the original usage file before rejecting corrupt data."""
    path = Path(usage_path)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    preserved = path.with_name(
        f"{path.name}.corrupt-{timestamp}-{uuid.uuid4().hex[:8]}"
    )
    try:
        shutil.copy2(path, preserved)
    except OSError as error:
        raise RuntimeError(
            f"Cannot preserve corrupt usage store {path}"
        ) from error
    return preserved


def load_usage_strict(usage_path: str | os.PathLike = USAGE_JSON) -> dict:
    """Load usage data and quarantine corruption before raising.

    Mutating operations and the traffic collector must never treat an unreadable
    store as empty and subsequently overwrite accumulated traffic history.
    """
    if not os.path.exists(usage_path):
        return {}

    try:
        with open(usage_path, encoding="utf-8") as file:
            data = json.load(file)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        preserved = _preserve_corrupt_usage(usage_path)
        raise RuntimeError(
            f"Corrupt usage store {usage_path}; preserved at {preserved}"
        ) from error

    if not isinstance(data, dict):
        preserved = _preserve_corrupt_usage(usage_path)
        raise ValueError(
            f"Invalid usage root in {usage_path}; preserved at {preserved}"
        )

    clients = data.get("clients", {})
    if not isinstance(clients, dict):
        preserved = _preserve_corrupt_usage(usage_path)
        raise ValueError(
            f"Invalid clients section in {usage_path}; preserved at {preserved}"
        )
    return data


def save_usage_strict(data: dict, usage_path: str = USAGE_JSON) -> None:
    """Persist usage data and propagate every write failure to the caller."""
    if not isinstance(data, dict):
        raise TypeError("usage data must be a dictionary")
    atomic_write(
        usage_path,
        json.dumps(data, indent=2, ensure_ascii=False),
    )


@client_operation_lock
def remove_client_from_usage(
    username: str,
    usage_path: str = USAGE_JSON,
) -> bool:
    """Удалить клиента из usage.json.

    Возвращает True, если запись клиента была удалена.
    """
    data = load_usage_strict(usage_path)
    clients = data.get("clients", {})

    if username not in clients:
        return False

    del clients[username]
    save_usage_strict(data, usage_path)
    return True


@client_operation_lock
def rename_client_in_usage(
    old_name: str,
    new_name: str,
    usage_path: str = USAGE_JSON,
) -> bool:
    """Переименование клиента в usage.json

    Args:
        old_name: Старое имя клиента
        new_name: Новое имя клиента
        usage_path: Путь к usage.json

    Returns:
        True если переименование успешно, False иначе
    """
    data = load_usage_strict(usage_path)
    clients = data.get("clients", {})

    if old_name not in clients:
        return False

    clients[new_name] = clients.pop(old_name)
    save_usage_strict(data, usage_path)
    return True
