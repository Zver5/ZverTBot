"""management routes declarations."""

from core.callback_types import (
    CallbackAccess,
    CallbackRoute,
)
from handlers.admin.management import (
    handle_ai_diagnosis_callback,
    handle_management_part1_callback,
    handle_management_part2_callback,
    handle_management_part3_callback,
    handle_management_part4_callback,
)

MANAGEMENT_ROUTES = (
    # ------------------------------------------------------
    # Management Part 1
    # ------------------------------------------------------
    CallbackRoute(
        "log_bot",
        handle_management_part1_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "log_awg",
        handle_management_part1_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "log_xray",
        handle_management_part1_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "log_hysteria",
        handle_management_part1_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "log_naiveproxy",
        handle_management_part1_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "log_stats_http",
        handle_management_part1_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "log_vps_monitor",
        handle_management_part1_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "restart_xray",
        handle_management_part1_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "restart_awg",
        handle_management_part1_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "restart_hysteria",
        handle_management_part1_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "restart_naiveproxy",
        handle_management_part1_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "restart_bot",
        handle_management_part1_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "restart_stats_http",
        handle_management_part1_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "restart_vps_monitor",
        handle_management_part1_callback,
        CallbackAccess.ADMIN,
    ),
    # ------------------------------------------------------
    # AI Diagnostics
    # ------------------------------------------------------
    CallbackRoute(
        "ai_log_bot",
        handle_ai_diagnosis_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "ai_log_xray",
        handle_ai_diagnosis_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "ai_log_awg",
        handle_ai_diagnosis_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "ai_log_hysteria",
        handle_ai_diagnosis_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "ai_log_naiveproxy",
        handle_ai_diagnosis_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "ai_server_health",
        handle_ai_diagnosis_callback,
        CallbackAccess.ADMIN,
    ),
    # ------------------------------------------------------
    # Management Part 2
    # ------------------------------------------------------
    CallbackRoute(
        "close_log",
        handle_management_part2_callback,
        CallbackAccess.ADMIN,
    ),
    # ------------------------------------------------------
    # Management Part 3
    # ------------------------------------------------------
    CallbackRoute(
        "confirm_cleanup",
        handle_management_part3_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "exec_cleanup",
        handle_management_part3_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "show_history",
        handle_management_part3_callback,
        CallbackAccess.ADMIN,
    ),
    # ------------------------------------------------------
    # Management Part 4
    # ------------------------------------------------------
    CallbackRoute(
        "weekly_report",
        handle_management_part4_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "bot_stats",
        handle_management_part4_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "create_backup",
        handle_management_part4_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "status",
        handle_management_part4_callback,
        CallbackAccess.ADMIN,
    ),
)
