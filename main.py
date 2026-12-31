#!/usr/bin/env python3

from core.bot import bot
from core.callback_checker import check_callbacks
from core.callback_router import register_callback_router
from core.handler_loader import load_handler_modules
from handlers.admin.navigation import refresh_admin_main_menu_keyboards
from handlers.navigation_registry import register_navigation_screens
from services.awg_mutation_journal import recover_pending_awg_mutation
from services.cascade.connection_monitor import (
    start_connection_monitor,
    stop_connection_monitor,
)
from services.client_delete_journal import recover_pending_client_delete
from services.client_rename_journal import recover_pending_client_rename
from services.hysteria_mutation_journal import recover_pending_hysteria_mutation
from services.naiveproxy_mutation_journal import recover_pending_naiveproxy_mutation
from services.update_checker import start_update_checker, stop_update_checker
from services.xray_mutation_journal import recover_pending_xray_mutation
from utils.background_tasks import shutdown_background_tasks
from utils.logger import logger


def _refresh_update_menu(_state):
    """Bridge update-check state changes to the admin Telegram UI."""
    refresh_admin_main_menu_keyboards(bot)


# Recover interrupted client operations before handlers, collectors,
# or monitors start.
recover_pending_hysteria_mutation()
recover_pending_xray_mutation()
recover_pending_awg_mutation()
recover_pending_naiveproxy_mutation()
recover_pending_client_rename()
recover_pending_client_delete()

# ==========================================================
# HANDLER MODULES
# ==========================================================

load_handler_modules()

# ==========================================================
# NAVIGATION SCREENS
# ==========================================================

register_navigation_screens()


# ==========================================================
# CALLBACK ROUTER
# ==========================================================

register_callback_router(bot)
start_update_checker(on_state_changed=_refresh_update_menu)
start_connection_monitor()

# ==========================================================
# ЗАПУСК
# ==========================================================

logger.info("bot.started | mode=SAFE_STRICT")


# ==========================================================
# ПРОВЕРКА CALLBACK КНОПОК
# ==========================================================

check_callbacks()

try:
    bot.infinity_polling()
finally:
    try:
        stop_connection_monitor()
    finally:
        try:
            stop_update_checker()
        finally:
            shutdown_background_tasks(wait=False)
