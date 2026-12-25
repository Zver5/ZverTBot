"""Background connectivity monitor for active VPN cascades."""

import threading
from datetime import datetime, timezone

from services.cascade.config_builder import build_cascade_outbound
from services.cascade.connection_check import check_cascade_outbound
from services.cascade.connection_status import (
    delete_connection_check,
    save_connection_check,
)
from services.cascade.credentials import get_cascade_credentials
from services.cascade.repository import load_registry
from utils.client_operation_lock import client_operation_lock
from services.xray import config_manager
from utils.logger import logger

INITIAL_DELAY = 30
CHECK_INTERVAL = 25 * 60

_thread = None
_thread_lock = threading.Lock()
_stop_event = threading.Event()


def _is_active_chain(chain):
    return (
        isinstance(chain, dict)
        and chain.get("enabled") is True
        and chain.get("status") == "active"
    )


@client_operation_lock
def _invalidate_connection_check(chain_id):
    """Invalidate stale status without racing cascade deletion."""
    try:
        registry = load_registry()
        if chain_id not in registry["chains"]:
            return
        delete_connection_check(chain_id)
    except Exception:
        logger.exception(
            "cascade_monitor.result_invalidation_failed | chain=%s",
            chain_id,
        )


@client_operation_lock
def _save_check_if_current(chain_id, expected_chain, credentials, outbound, result):
    """Persist a check only if the chain and tested connection are still current."""
    if (
        not isinstance(result, dict)
        or type(result.get("success")) is not bool
        or not isinstance(result.get("message"), str)
    ):
        raise ValueError("Некорректный результат фоновой проверки")
    message = result["message"][:2048]
    registry = load_registry()
    chain = registry["chains"].get(chain_id)
    if chain != expected_chain or not _is_active_chain(chain):
        return False
    if get_cascade_credentials(chain_id) != credentials:
        return False

    config = config_manager.load_xray_config()
    outbounds = config.get("outbounds") if isinstance(config, dict) else None
    if not isinstance(outbounds, list):
        return False
    matching = [
        item
        for item in outbounds
        if isinstance(item, dict) and item.get("tag") == outbound["tag"]
    ]
    if len(matching) != 1 or matching[0] != outbound:
        return False

    save_connection_check(
        chain_id,
        {
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "success": result["success"],
            "message": message,
        },
    )
    return True


def run_connection_checks():
    """Проверить активные каскады по фактической конфигурации Xray."""
    try:
        registry = load_registry()
        if not isinstance(registry, dict):
            logger.error("cascade_monitor.invalid_registry")
            return

        chains = registry.get("chains")
        if not isinstance(chains, dict):
            logger.error("cascade_monitor.invalid_chains")
            return

        active_chains = [
            (chain_id, chain)
            for chain_id, chain in chains.items()
            if isinstance(chain_id, str) and _is_active_chain(chain)
        ]

        # Без активных каскадов конфигурация Xray не нужна.
        if not active_chains:
            return

        # Ошибка чтения Xray не должна стирать ранее сохранённый результат.
        config = config_manager.load_xray_config()
        if not isinstance(config, dict):
            logger.error("cascade_monitor.invalid_xray_config")
            return

    except Exception:
        logger.exception("cascade_monitor.configuration_read_failed")
        return

    outbounds = config.get("outbounds")
    if not isinstance(outbounds, list):
        logger.error("cascade_monitor.invalid_outbounds")
        return

    for chain_id, chain in active_chains:
        if _stop_event.is_set():
            return

        try:
            credentials = get_cascade_credentials(chain_id)
        except Exception:
            # Ошибка хранилища не является доказательством поломки каскада.
            logger.exception(
                "cascade_monitor.credentials_read_failed | chain=%s",
                chain_id,
            )
            continue

        if not isinstance(credentials, dict):
            _invalidate_connection_check(chain_id)
            logger.warning(
                "cascade_monitor.credentials_missing | chain=%s",
                chain_id,
            )
            continue

        expected_tag = f"zvertbot-cascade-{chain_id}"

        try:
            expected_outbound = build_cascade_outbound(
                tag=expected_tag,
                address=credentials["address"],
                port=credentials["port"],
                uuid=credentials["uuid"],
                flow=credentials["flow"],
                server_name=credentials["server_name"],
                public_key=credentials["public_key"],
                short_id=credentials["short_id"],
                spider_x=credentials.get("spider_x", ""),
            )
        except (KeyError, TypeError, ValueError):
            _invalidate_connection_check(chain_id)
            logger.warning(
                "cascade_monitor.invalid_credentials | chain=%s",
                chain_id,
            )
            continue

        matching = [
            item for item in outbounds
            if isinstance(item, dict) and item.get("tag") == expected_tag
        ]

        if len(matching) != 1 or matching[0] != expected_outbound:
            # Старый результат не может подтверждать другую конфигурацию.
            _invalidate_connection_check(chain_id)
            logger.warning(
                "cascade_monitor.outbound_mismatch | chain=%s",
                chain_id,
            )
            continue

        try:
            result = check_cascade_outbound(expected_outbound)
            if not isinstance(result, dict) or type(
                result.get("success")
            ) is not bool:
                raise ValueError("Некорректный результат проверки")
            message = result.get("message")
            if not isinstance(message, str):
                message = "Проверка завершилась без описания результата."
            result = {"success": result["success"], "message": message}
        except Exception:
            logger.exception(
                "cascade_monitor.check_failed | chain=%s",
                chain_id,
            )
            result = {
                "success": False,
                "message": "Не удалось выполнить фоновую проверку каскада.",
            }

        try:
            saved = _save_check_if_current(
                chain_id,
                chain,
                credentials,
                expected_outbound,
                result,
            )
            if saved:
                logger.info(
                    "cascade_monitor.checked | chain=%s | success=%s",
                    chain_id,
                    result["success"],
                )
            else:
                logger.info(
                    "cascade_monitor.stale_result_discarded | chain=%s",
                    chain_id,
                )
        except Exception:
            logger.exception(
                "cascade_monitor.result_save_failed | chain=%s",
                chain_id,
            )


def _monitor_loop():
    logger.info(
        "cascade_monitor.started | initial_delay=%s | interval=%s",
        INITIAL_DELAY,
        CHECK_INTERVAL,
    )

    if _stop_event.wait(INITIAL_DELAY):
        return

    while not _stop_event.is_set():
        try:
            run_connection_checks()
        except Exception:
            logger.exception("cascade_monitor.cycle_failed")

        if _stop_event.wait(CHECK_INTERVAL):
            break

    logger.info("cascade_monitor.stopped")


def start_connection_monitor():
    """Запустить единственный фоновый поток мониторинга."""
    global _thread

    with _thread_lock:
        if _thread is not None and _thread.is_alive():
            return

        _stop_event.clear()
        _thread = threading.Thread(
            target=_monitor_loop,
            name="cascade-connection-monitor",
            daemon=True,
        )
        _thread.start()


def stop_connection_monitor():
    """Остановить монитор и дождаться завершения текущей проверки."""
    global _thread

    with _thread_lock:
        thread = _thread
        _stop_event.set()

    if thread is not None and thread is not threading.current_thread():
        thread.join(timeout=45)

    with _thread_lock:
        if _thread is thread and (thread is None or not thread.is_alive()):
            _thread = None
