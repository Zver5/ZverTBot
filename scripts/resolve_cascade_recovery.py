#!/usr/bin/env python3
"""Acknowledge a manually verified VPN cascade recovery incident."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from services.cascade.recovery_journal import (  # noqa: E402
    clear_pending_cascade_recovery,
    load_pending_cascade_recovery,
)


def main() -> int:
    record = load_pending_cascade_recovery()
    if record is None:
        print("Незавершённых инцидентов восстановления каскада нет.")
        return 0

    try:
        service = subprocess.run(
            ["systemctl", "is-active", "zvertbot.service"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as error:
        print(f"Не удалось проверить zvertbot.service: {error}")
        print("Журнал оставлен без изменений.")
        return 1

    service_state = service.stdout.strip()
    if service_state not in {"inactive", "failed", "dead"}:
        print(
            "Сначала остановите zvertbot.service и убедитесь, что процесс бота "
            f"не выполняет операцию (текущее состояние: {service_state or 'unknown'})."
        )
        print("Журнал оставлен без изменений.")
        return 1

    print("Найден незавершённый инцидент VPN-каскада:")
    print(json.dumps(record, ensure_ascii=False, indent=2))
    print()
    print(
        "Перед снятием блокировки вручную проверьте config.json, "
        "состояние Xray, реестр каскадов и файл параметров подключения."
    )
    print("Запускайте скрипт от пользователя, под которым работает zvertbot.service.")
    expected = f"RESOLVE {record['chain_id']}"
    confirmation = input(f"Для снятия блокировки введите точно: {expected}\n> ")
    if confirmation != expected:
        print("Подтверждение не совпало. Журнал оставлен без изменений.")
        return 1

    clear_pending_cascade_recovery(record["operation_id"], record["chain_id"])
    print("Блокировка снята. Журнал восстановления удалён.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
