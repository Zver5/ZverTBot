"""system routes declarations."""

from core.callback_types import CallbackAccess, CallbackRoute
from core.navigation import (
    FAIL2BAN_ALLOWLIST_ADD_CALLBACK,
    FAIL2BAN_ALLOWLIST_CALLBACK,
    FAIL2BAN_ALLOWLIST_CANCEL_CALLBACK,
    FAIL2BAN_ALLOWLIST_REMOVE_CALLBACK,
    FAIL2BAN_LOGS_CALLBACK,
    FAIL2BAN_MENU_CALLBACK,
    FAIL2BAN_UNBAN_CALLBACK,
    PROCESS_KILL_CALLBACK,
    PROCESS_MENU_CALLBACK,
    PROCESS_SEARCH_CALLBACK,
    PROCESS_TOP_CALLBACK,
    PROCESS_TOP_CPU_CALLBACK,
    PROCESS_TOP_RAM_CALLBACK,
)
from handlers.admin.management import handle_management_part2_callback
from handlers.features.fail2ban import handle_fail2ban_callback
from handlers.features.ip_reputation import handle_ip_reputation_callback
from handlers.features.network import handle_network_callback
from handlers.features.passport_check import handle_passport_check
from handlers.features.portscan import handle_portscan_callback
from handlers.features.processes import handle_processes_callback
from handlers.features.ssh_keys import handle_ssh_callback

SYSTEM_ROUTES = (
    # ------------------------------------------------------
    # Fail2Ban
    # ------------------------------------------------------
    CallbackRoute(
        FAIL2BAN_MENU_CALLBACK,
        handle_fail2ban_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        FAIL2BAN_LOGS_CALLBACK,
        handle_fail2ban_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        FAIL2BAN_UNBAN_CALLBACK,
        handle_fail2ban_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        FAIL2BAN_ALLOWLIST_CALLBACK,
        handle_fail2ban_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        FAIL2BAN_ALLOWLIST_ADD_CALLBACK,
        handle_fail2ban_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        FAIL2BAN_ALLOWLIST_REMOVE_CALLBACK,
        handle_fail2ban_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        FAIL2BAN_ALLOWLIST_CANCEL_CALLBACK,
        handle_fail2ban_callback,
        CallbackAccess.ADMIN,
    ),
    # ------------------------------------------------------
    # Processes
    # ------------------------------------------------------
    CallbackRoute(
        PROCESS_MENU_CALLBACK,
        handle_processes_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        PROCESS_TOP_CALLBACK,
        handle_processes_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        PROCESS_TOP_CPU_CALLBACK,
        handle_processes_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        PROCESS_TOP_RAM_CALLBACK,
        handle_processes_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        PROCESS_SEARCH_CALLBACK,
        handle_processes_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        PROCESS_KILL_CALLBACK,
        handle_processes_callback,
        CallbackAccess.ADMIN,
    ),
    # ------------------------------------------------------
    # Port Scanner / Passport
    # ------------------------------------------------------
    CallbackRoute(
        "port_scan",
        handle_portscan_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "passport_check",
        handle_passport_check,
        CallbackAccess.ADMIN,
    ),
    # ------------------------------------------------------
    # SSH
    # ------------------------------------------------------
    CallbackRoute("ssh_menu", handle_ssh_callback, CallbackAccess.ADMIN),
    CallbackRoute("ssh_list", handle_ssh_callback, CallbackAccess.ADMIN),
    CallbackRoute("ssh_history", handle_ssh_callback, CallbackAccess.ADMIN),
    CallbackRoute("ssh_delete", handle_ssh_callback, CallbackAccess.ADMIN),
    CallbackRoute("ssh_export", handle_ssh_callback, CallbackAccess.ADMIN),
    # ------------------------------------------------------
    # Network
    # ------------------------------------------------------
    CallbackRoute("net_mtr", handle_network_callback, CallbackAccess.ADMIN),
    CallbackRoute(
        "speedtest",
        handle_management_part2_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "ip_reputation",
        handle_ip_reputation_callback,
        CallbackAccess.ADMIN,
    ),
)
