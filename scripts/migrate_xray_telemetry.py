#!/usr/bin/env python3
"""Idempotent migration of Xray VLESS telemetry configuration."""

import argparse
import shutil
import sys
from pathlib import Path

# Ensure the project root is available for imports when run from any directory.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config.paths import XRAY_CONF
from services.xray import config_transaction
from services.xray.config_manager import (
    get_xray_readiness,
    load_xray_config,
    normalize_xray_api_config,
)
from utils.client_operation_lock import client_operation_lock
from utils.service_control import get_service_state, restart_service


def restart_xray() -> None:
    if get_service_state("xray") != "active":
        print("Xray is not active; restart skipped.")
        return

    restart_service("xray")
    if get_service_state("xray") != "active":
        raise RuntimeError("Xray did not return to active after restart.")
    print("Xray service restarted.")


@client_operation_lock
def migrate(restart_requested: bool = False) -> bool:
    if not shutil.which("xray"):
        print("Xray binary not found; migration skipped.")
        return False

    if not XRAY_CONF.is_file():
        raise FileNotFoundError(f"Xray config not found: {XRAY_CONF}")

    current = load_xray_config()
    ready, problems = get_xray_readiness(current)

    if not ready:
        print("Xray config is not ready for VLESS Reality; migration skipped.")
        for problem in problems:
            print(f"  - {problem}")
        if restart_requested:
            print("Xray restart deferred: VLESS Reality config is not ready.")
        return False

    normalized = normalize_xray_api_config(current)
    if normalized == current:
        print("Xray telemetry configuration already up to date.")
        if restart_requested:
            restart_xray()
        return False

    was_active = get_service_state("xray") == "active"
    result = config_transaction.apply_xray_config(
        normalized,
        expected_config=current,
        service_policy="preserve",
    )
    backup = result["backup"]
    if backup:
        print(f"Backup created: {backup}")
    print("Xray telemetry configuration migrated.")

    if was_active:
        print("Xray service restarted.")
    else:
        print("Xray is not active; restart skipped.")

    return result["changed"]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--restart",
        action="store_true",
        help="Restart active Xray after systemd drop-in changes.",
    )
    args = parser.parse_args()

    try:
        migrate(restart_requested=args.restart)
    except Exception as exc:
        print(f"Xray telemetry migration failed: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
