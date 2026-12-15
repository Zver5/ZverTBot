"""Transactional application of a cascade VLESS outbound."""

import re
import shutil
import uuid
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

from services.cascade.config_builder import build_cascade_outbound
from services.xray import config_manager
from utils.atomic import atomic_write
from utils.client_operation_lock import client_operation_lock


def build_cascade_candidate(
    config: dict,
    connection: dict,
    chain_id: str,
) -> tuple[dict, str]:
    if not isinstance(config, dict):
        raise ValueError("Некорректная конфигурация Xray")

    if not re.fullmatch(r"[a-fA-F0-9]{32}", str(chain_id)):
        raise ValueError("Некорректный ID каскада")

    tag = f"zvertbot-cascade-{chain_id}"

    outbounds = config.get("outbounds")
    if outbounds is None:
        outbounds = []
    if not isinstance(outbounds, list):
        raise ValueError("Секция outbounds должна быть списком")

    if any(isinstance(item, dict) and item.get("tag") == tag for item in outbounds):
        raise ValueError("Исходящее подключение этого каскада уже существует")

    outbound = build_cascade_outbound(
        tag=tag,
        address=connection["address"],
        port=connection["port"],
        uuid=connection["uuid"],
        flow=connection["flow"],
        server_name=connection["server_name"],
        public_key=connection["public_key"],
        short_id=connection["short_id"],
    )

    candidate = deepcopy(config)
    candidate.setdefault("outbounds", []).append(outbound)

    return candidate, tag


def _validate_candidate_delta(candidate: dict, expected_config: dict) -> None:
    if not isinstance(candidate, dict) or not isinstance(expected_config, dict):
        raise ValueError("Некорректная конфигурация candidate")

    expected = deepcopy(expected_config)
    expected_outbounds = expected.get("outbounds")
    if expected_outbounds is None:
        expected_outbounds = []
        expected["outbounds"] = expected_outbounds

    candidate_outbounds = candidate.get("outbounds")
    if not isinstance(expected_outbounds, list):
        raise ValueError("Исходная секция outbounds должна быть списком")
    if not isinstance(candidate_outbounds, list):
        raise ValueError("Candidate outbounds должен быть списком")
    if len(candidate_outbounds) != len(expected_outbounds) + 1:
        raise ValueError("Candidate должен добавлять ровно один outbound")

    added = candidate_outbounds[-1]
    if (
        not isinstance(added, dict)
        or not isinstance(added.get("tag"), str)
        or not added["tag"].startswith("zvertbot-cascade-")
    ):
        raise ValueError("Добавляемый outbound не является каскадным")

    expected_outbounds.append(added)
    if candidate != expected:
        raise ValueError(
            "Candidate содержит изменения за пределами нового каскадного outbound"
        )


def _create_backup(path: Path) -> Path:
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    backup = path.with_name(f"{path.name}.bak-{timestamp}-{uuid.uuid4().hex[:6]}")
    shutil.copy2(path, backup)
    backup.chmod(0o600)
    return backup


@client_operation_lock
def apply_cascade_candidate(candidate: dict, expected_config: dict) -> str:
    path = config_manager.XRAY_CONF

    if not path.is_file():
        raise FileNotFoundError(f"Конфигурация Xray не найдена: {path}")

    current_config = config_manager.load_xray_config()
    if current_config != expected_config:
        raise RuntimeError(
            "Конфигурация Xray изменилась после подготовки каскада. "
            "Повторите операцию с актуальной конфигурацией."
        )

    _validate_candidate_delta(candidate, expected_config)

    if not config_manager.validate_xray_config(candidate):
        raise ValueError("Candidate каскада не прошёл проверку Xray")

    backup = _create_backup(path)

    try:
        config_manager.save_xray_config(candidate)
    except Exception as original_error:
        try:
            original_content = backup.read_text(encoding="utf-8")
            atomic_write(path, original_content)
        except Exception as rollback_error:
            raise RuntimeError(
                f"Ошибка применения каскада: {original_error}; "
                f"ошибка восстановления: {rollback_error}; "
                f"резервная копия: {backup}"
            ) from original_error
        raise

    return str(backup)
