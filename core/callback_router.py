"""
Центральный роутер callback-кнопок ZverTBot.

Единый registry содержит:
- точные callback-маршруты;
- динамические prefix-маршруты;
- обработчик;
- политику доступа.

Правила маршрутизации:
1. exact callback имеет приоритет над prefix;
2. среди prefix побеждает самый длинный;
3. доступ определяется самим маршрутом;
4. router не зависит от callback-логики в core.access.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from core.callback_response import CallbackResponse
from core.navigation import (
    CASCADE_ADD_CALLBACK,
    CASCADE_ADVANCED_CALLBACK,
    CASCADE_CHAIN_ADD_CALLBACK,
    CASCADE_CHAIN_CHECK_CALLBACK_PREFIX,
    CASCADE_CHAIN_CLIENTS_CALLBACK_PREFIX,
    CASCADE_CHAIN_CONFIGURE_CALLBACK_PREFIX,
    CASCADE_CHAIN_DELETE_CALLBACK_PREFIX,
    CASCADE_CHAIN_DELETE_CONFIRM_CALLBACK_PREFIX,
    CASCADE_CHAIN_ENTRY_CALLBACK_PREFIX,
    CASCADE_CHAIN_EXIT_CALLBACK_PREFIX,
    CASCADE_CHAIN_VIEW_CALLBACK_PREFIX,
    CASCADE_CHAINS_CALLBACK,
    CASCADE_CONNECTION_CANCEL_CALLBACK,
    CASCADE_NODE_CANCEL_CALLBACK,
    CASCADE_NODE_DELETE_CALLBACK_PREFIX,
    CASCADE_NODE_DELETE_CONFIRM_CALLBACK_PREFIX,
    CASCADE_NODES_CALLBACK,
    CASCADE_OUTBOUND_DELETE_CALLBACK_PREFIX,
    CASCADE_OUTBOUND_DELETE_CONFIRM_CALLBACK_PREFIX,
    CASCADE_OUTBOUNDS_CALLBACK,
    CASCADE_POLICY_APPLY_CALLBACK,
    CASCADE_POLICY_CALLBACK,
    CASCADE_POLICY_TOGGLE_CALLBACK_PREFIX,
    CASCADE_ROLE_CALLBACK_PREFIX,
    CASCADE_ROUTE_OFF_CALLBACK_PREFIX,
    CASCADE_ROUTE_ON_CALLBACK_PREFIX,
    CASCADE_STATUS_CALLBACK,
    CASCADE_WIZARD_CANCEL_CALLBACK,
    CASCADE_WIZARD_CLIENT_PREFIX,
    CASCADE_WIZARD_CONFIRM_CALLBACK,
    CASCADE_WIZARD_ENTRY_PREFIX,
    CASCADE_WIZARD_EXIT_ADD_CALLBACK,
    CASCADE_WIZARD_EXIT_PREFIX,
    CASCADE_WIZARD_SELECT_ALL_CALLBACK,
    CASCADE_WIZARD_SELECT_SPECIFIC_CALLBACK,
    CASCADE_WIZARD_SELECTION_DONE_CALLBACK,
    CASCADE_WIZARD_START_CALLBACK,
    CLIENT_CONF_CALLBACK_PREFIX,
    CLIENT_CONF_RU_CALLBACK_PREFIX,
    FAIL2BAN_LOGS_CALLBACK,
    FAIL2BAN_MENU_CALLBACK,
    FAIL2BAN_UNBAN_CALLBACK,
    NAV_ADMIN_TICKETS_CALLBACK,
    NAV_ADMIN_TICKETS_CLOSED_CALLBACK,
    NAV_ADMIN_TICKETS_NEW_CALLBACK,
    NAV_ADMIN_TICKETS_WORKING_CALLBACK,
    NAV_AI_LOGS_CALLBACK,
    NAV_ANALYTICS_CALLBACK,
    NAV_BACK_CALLBACK,
    NAV_BACKUP_HISTORY_CALLBACK,
    NAV_BACKUPS_CALLBACK,
    NAV_CASCADE_CALLBACK,
    NAV_CLIENT_BACK_CALLBACK,
    NAV_CLIENT_HELP_CALLBACK,
    NAV_CLIENT_HOME_CALLBACK,
    NAV_CLIENTS_AWG_CALLBACK,
    NAV_CLIENTS_CALLBACK,
    NAV_CLIENTS_HYSTERIA_CALLBACK,
    NAV_CLIENTS_MANAGE_CALLBACK,
    NAV_CLIENTS_NAIVEPROXY_CALLBACK,
    NAV_CLIENTS_RENAME_CALLBACK,
    NAV_CLIENTS_SEARCH_AWG_CALLBACK,
    NAV_CLIENTS_SEARCH_HYSTERIA_CALLBACK,
    NAV_CLIENTS_SEARCH_NAIVEPROXY_CALLBACK,
    NAV_CLIENTS_SEARCH_VLESS_CALLBACK,
    NAV_CLIENTS_VLESS_CALLBACK,
    NAV_CREATE_CALLBACK,
    NAV_HOME_CALLBACK,
    NAV_MANAGE_CALLBACK,
    NAV_NETWORK_CALLBACK,
    NAV_SYSTEM_CALLBACK,
    NAV_UPDATE_CALLBACK,
    NAV_VPN_CONFIG_CALLBACK,
    PROCESS_KILL_CALLBACK,
    PROCESS_MENU_CALLBACK,
    PROCESS_SEARCH_CALLBACK,
    PROCESS_TOP_CALLBACK,
    PROCESS_TOP_CPU_CALLBACK,
    PROCESS_TOP_RAM_CALLBACK,
    SYSTEM_SERVICE_AWG_CALLBACK,
    SYSTEM_SERVICE_BOT_CALLBACK,
    SYSTEM_SERVICE_HYSTERIA_CALLBACK,
    SYSTEM_SERVICE_NAIVEPROXY_CALLBACK,
    SYSTEM_SERVICE_STATS_HTTP_CALLBACK,
    SYSTEM_SERVICE_VPS_MONITOR_CALLBACK,
    SYSTEM_SERVICE_XRAY_CALLBACK,
    SYSTEM_SERVICES_CALLBACK,
    VPN_CONFIG_CALLBACK_PREFIX,
    XRAY_INBOUNDS_CALLBACK,
    XRAY_INBOUNDS_DELETE_CALLBACK,
    XRAY_OUTBOUNDS_CALLBACK,
    XRAY_RESOURCE_ADD_INBOUND_CALLBACK,
    XRAY_RESOURCE_ADD_INBOUND_CANCEL_CALLBACK,
    XRAY_RESOURCE_ADD_INBOUND_CONFIRM_CALLBACK,
    XRAY_RESOURCE_ADD_INBOUND_TEMPLATE_PREFIX,
    XRAY_RESOURCE_ADD_OUTBOUND_CALLBACK,
    XRAY_RESOURCE_ADD_OUTBOUND_CANCEL_CALLBACK,
    XRAY_RESOURCE_ADD_OUTBOUND_CONFIRM_CALLBACK,
    XRAY_RESOURCE_ADD_OUTBOUND_TYPE_PREFIX,
    XRAY_RESOURCE_DELETE_CALLBACK_PREFIX,
    XRAY_RESOURCE_DELETE_CONFIRM_CALLBACK_PREFIX,
    XRAY_RESOURCE_EDIT_CALLBACK_PREFIX,
    XRAY_RESOURCE_EDIT_CANCEL_CALLBACK,
    XRAY_RESOURCE_EDIT_CONFIRM_CALLBACK,
    XRAY_RESOURCE_EDIT_FIELD_PREFIX,
    XRAY_RESOURCE_VIEW_CALLBACK_PREFIX,
    XRAY_RESOURCES_CALLBACK,
    XRAY_ROUTING_APPLY_CALLBACK,
    XRAY_ROUTING_CALLBACK,
    XRAY_ROUTING_TOGGLE_CALLBACK_PREFIX,
)
from data.storage import record_stat_action
from handlers.admin.bindings import (
    handle_bind_existing_callback,
    handle_bindings_part1_callback,
    handle_bindings_part2_callback,
    handle_bindings_part3_callback,
)
from handlers.admin.cascade import (
    cancel_cascade_connection,
    cancel_cascade_node_add,
    check_cascade_chain_connection,
    confirm_cascade_chain_delete,
    confirm_cascade_node_delete,
    confirm_cascade_outbound_delete,
    handle_cascade_chain_entry_callback,
    handle_cascade_chain_exit_callback,
    handle_cascade_role_callback,
    handle_cascade_route_callback,
    request_cascade_chain_delete,
    request_cascade_node_delete,
    request_cascade_outbound_delete,
    show_cascade_chain,
    show_cascade_chain_clients,
    show_cascade_chains,
    show_cascade_nodes,
    show_cascade_outbounds,
    start_add_cascade_chain,
    start_add_cascade_node,
    start_configure_cascade_connection,
)
from handlers.admin.cascade_wizard import (
    cancel_cascade_wizard,
    handle_wizard_confirm,
    handle_wizard_entry,
    handle_wizard_exit,
    handle_wizard_select_all,
    handle_wizard_select_specific,
    handle_wizard_selection_done,
    handle_wizard_toggle_client,
    show_cascade_advanced,
    show_cascade_status,
    start_add_wizard_exit,
    start_cascade_wizard,
)
from handlers.admin.clients import (
    handle_create_client_callback,
    handle_hysteria_rotate_callback,
    handle_lists_delete_callback,
    handle_qr_config_callback,
    handle_search_callback,
)
from handlers.admin.management import (
    handle_ai_diagnosis_callback,
    handle_management_part1_callback,
    handle_management_part2_callback,
    handle_management_part3_callback,
    handle_management_part4_callback,
)
from handlers.admin.navigation import handle_navigation_callback
from handlers.admin.tickets import (
    handle_admin_close,
    handle_admin_reply,
    handle_admin_tickets,
    show_closed_ticket,
    show_closed_tickets,
    show_new_tickets,
    show_working_tickets,
)
from handlers.admin.update import handle_update_confirm_callback
from handlers.admin.vpn_config import handle_vpn_config_callback
from handlers.admin.xray_balancers import ADD as BALANCER_ADD
from handlers.admin.xray_balancers import ADD_OK as BALANCER_ADD_OK
from handlers.admin.xray_balancers import CANCEL as BALANCER_CANCEL
from handlers.admin.xray_balancers import DELETE as BALANCER_DELETE
from handlers.admin.xray_balancers import DELETE_OK as BALANCER_DELETE_OK
from handlers.admin.xray_balancers import EDIT as BALANCER_EDIT
from handlers.admin.xray_balancers import EDIT_OK as BALANCER_EDIT_OK
from handlers.admin.xray_balancers import LIST as BALANCERS_LIST
from handlers.admin.xray_balancers import cancel as cancel_balancer
from handlers.admin.xray_balancers import confirm_change as confirm_balancer_change
from handlers.admin.xray_balancers import confirm_delete as confirm_balancer_delete
from handlers.admin.xray_balancers import request_delete as request_balancer_delete
from handlers.admin.xray_balancers import show_balancer, show_balancers
from handlers.admin.xray_balancers import start_add as start_add_balancer
from handlers.admin.xray_balancers import start_edit as start_edit_balancer
from handlers.admin.xray_client_routes import LIST as XRAY_CLIENT_ROUTES_LIST
from handlers.admin.xray_client_routes import SET_PREFIX as XRAY_CLIENT_ROUTE_SET
from handlers.admin.xray_client_routes import VIEW_PREFIX as XRAY_CLIENT_ROUTE_VIEW
from handlers.admin.xray_client_routes import (
    set_client_route,
    show_client_route,
    show_client_routes,
)
from handlers.admin.xray_inbound_wizard import (
    cancel_add_inbound,
    confirm_add_inbound,
    handle_add_inbound_template,
    start_add_inbound,
)
from handlers.admin.xray_resource_editor import (
    cancel_edit_resource,
    confirm_edit_resource,
    handle_edit_resource_field,
    start_edit_resource,
)
from handlers.admin.xray_resource_wizard import (
    cancel_add_outbound,
    confirm_add_outbound,
    handle_add_outbound_type,
    start_add_outbound,
)
from handlers.admin.xray_resources import (
    confirm_xray_resource_delete,
    request_xray_resource_delete,
    show_xray_inbound_delete_list,
    show_xray_inbounds,
    show_xray_outbounds,
    show_xray_resource,
    show_xray_resources,
)
from handlers.admin.xray_routing import (
    handle_routing_policy_apply,
    handle_routing_policy_toggle,
    show_routing_policy,
)
from handlers.admin.xray_routing_rules import ADD as ROUTING_RULE_ADD
from handlers.admin.xray_routing_rules import ADD_CONFIRM as ROUTING_RULE_ADD_CONFIRM
from handlers.admin.xray_routing_rules import CANCEL as ROUTING_RULE_CANCEL
from handlers.admin.xray_routing_rules import (
    DELETE_CONFIRM as ROUTING_RULE_DELETE_CONFIRM,
)
from handlers.admin.xray_routing_rules import (
    DELETE_PREFIX as ROUTING_RULE_DELETE_PREFIX,
)
from handlers.admin.xray_routing_rules import EDIT_CONFIRM as ROUTING_RULE_EDIT_CONFIRM
from handlers.admin.xray_routing_rules import EDIT_PREFIX as ROUTING_RULE_EDIT_PREFIX
from handlers.admin.xray_routing_rules import LIST as ROUTING_RULES_LIST
from handlers.admin.xray_routing_rules import MOVE_CONFIRM as ROUTING_RULE_MOVE_CONFIRM
from handlers.admin.xray_routing_rules import MOVE_PREFIX as ROUTING_RULE_MOVE_PREFIX
from handlers.admin.xray_routing_rules import (
    cancel_rule_operation,
    confirm_delete_rule,
    confirm_move_rule,
    confirm_rule_change,
    request_delete_rule,
    request_move_rule,
    show_routing_rules,
    start_add_rule,
    start_edit_rule,
)
from handlers.client.menu import handle_request_bind
from handlers.client.navigation import handle_client_navigation_callback
from handlers.client.tickets import (
    handle_create_ticket,
    handle_ticket_reply,
    handle_ticket_reply_cancel,
)
from handlers.features.fail2ban import handle_fail2ban_callback
from handlers.features.ip_reputation import handle_ip_reputation_callback
from handlers.features.network import handle_network_callback
from handlers.features.passport_check import handle_passport_check
from handlers.features.portscan import handle_portscan_callback
from handlers.features.processes import handle_processes_callback
from handlers.features.ssh_keys import handle_ssh_callback
from utils.helpers import safe_answer_callback
from utils.logger import logger


class CallbackAccess(str, Enum):
    """Политика доступа callback-маршрута."""

    PUBLIC = "public"
    CLIENT = "client"
    ADMIN = "admin"
    CLIENT_OR_ADMIN = "client_or_admin"


@dataclass(frozen=True)
class CallbackRoute:
    """Полное описание callback-маршрута."""

    pattern: str
    handler: Callable
    access: CallbackAccess
    prefix: bool = False


# ==========================================================
# ЕДИНЫЙ CALLBACK REGISTRY
# ==========================================================


CALLBACK_ROUTES = (
    # ------------------------------------------------------
    # Навигация
    # ------------------------------------------------------
    CallbackRoute(
        NAV_BACK_CALLBACK,
        handle_navigation_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        NAV_HOME_CALLBACK,
        handle_navigation_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        NAV_MANAGE_CALLBACK,
        handle_navigation_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        NAV_CLIENTS_CALLBACK,
        handle_navigation_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        NAV_CLIENTS_MANAGE_CALLBACK,
        handle_navigation_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        NAV_CLIENTS_VLESS_CALLBACK,
        handle_navigation_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        NAV_CLIENTS_AWG_CALLBACK,
        handle_navigation_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        NAV_CLIENTS_HYSTERIA_CALLBACK,
        handle_navigation_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        NAV_CLIENTS_NAIVEPROXY_CALLBACK,
        handle_navigation_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        NAV_CLIENTS_RENAME_CALLBACK,
        handle_navigation_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        NAV_CREATE_CALLBACK,
        handle_navigation_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        NAV_VPN_CONFIG_CALLBACK,
        handle_navigation_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        NAV_SYSTEM_CALLBACK,
        handle_navigation_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        NAV_CASCADE_CALLBACK,
        handle_navigation_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(CASCADE_STATUS_CALLBACK, show_cascade_status, CallbackAccess.ADMIN),
    CallbackRoute(
        CASCADE_ADVANCED_CALLBACK, show_cascade_advanced, CallbackAccess.ADMIN
    ),
    CallbackRoute(
        CASCADE_WIZARD_START_CALLBACK, start_cascade_wizard, CallbackAccess.ADMIN
    ),
    CallbackRoute(
        CASCADE_WIZARD_EXIT_ADD_CALLBACK, start_add_wizard_exit, CallbackAccess.ADMIN
    ),
    CallbackRoute(
        CASCADE_WIZARD_SELECT_ALL_CALLBACK,
        handle_wizard_select_all,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        CASCADE_WIZARD_SELECT_SPECIFIC_CALLBACK,
        handle_wizard_select_specific,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        CASCADE_WIZARD_SELECTION_DONE_CALLBACK,
        handle_wizard_selection_done,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        CASCADE_WIZARD_CONFIRM_CALLBACK, handle_wizard_confirm, CallbackAccess.ADMIN
    ),
    CallbackRoute(
        CASCADE_WIZARD_CANCEL_CALLBACK, cancel_cascade_wizard, CallbackAccess.ADMIN
    ),
    CallbackRoute(
        CASCADE_WIZARD_ENTRY_PREFIX,
        handle_wizard_entry,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        CASCADE_WIZARD_EXIT_PREFIX,
        handle_wizard_exit,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        CASCADE_WIZARD_CLIENT_PREFIX,
        handle_wizard_toggle_client,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        CASCADE_NODES_CALLBACK,
        show_cascade_nodes,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        CASCADE_CHAINS_CALLBACK,
        show_cascade_chains,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        CASCADE_OUTBOUNDS_CALLBACK,
        show_cascade_outbounds,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        CASCADE_CHAIN_ADD_CALLBACK,
        start_add_cascade_chain,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        CASCADE_ADD_CALLBACK,
        start_add_cascade_node,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        CASCADE_NODE_CANCEL_CALLBACK,
        cancel_cascade_node_add,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        CASCADE_NODE_DELETE_CALLBACK_PREFIX,
        request_cascade_node_delete,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        CASCADE_NODE_DELETE_CONFIRM_CALLBACK_PREFIX,
        confirm_cascade_node_delete,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        CASCADE_CHAIN_DELETE_CALLBACK_PREFIX,
        request_cascade_chain_delete,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        CASCADE_CHAIN_DELETE_CONFIRM_CALLBACK_PREFIX,
        confirm_cascade_chain_delete,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        CASCADE_OUTBOUND_DELETE_CALLBACK_PREFIX,
        request_cascade_outbound_delete,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        CASCADE_OUTBOUND_DELETE_CONFIRM_CALLBACK_PREFIX,
        confirm_cascade_outbound_delete,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        CASCADE_ROLE_CALLBACK_PREFIX,
        handle_cascade_role_callback,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        CASCADE_CHAIN_ENTRY_CALLBACK_PREFIX,
        handle_cascade_chain_entry_callback,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        CASCADE_CHAIN_EXIT_CALLBACK_PREFIX,
        handle_cascade_chain_exit_callback,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        CASCADE_CHAIN_VIEW_CALLBACK_PREFIX,
        show_cascade_chain,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        CASCADE_CHAIN_CLIENTS_CALLBACK_PREFIX,
        show_cascade_chain_clients,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        CASCADE_CHAIN_CONFIGURE_CALLBACK_PREFIX,
        start_configure_cascade_connection,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        CASCADE_CONNECTION_CANCEL_CALLBACK,
        cancel_cascade_connection,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        CASCADE_CHAIN_CHECK_CALLBACK_PREFIX,
        check_cascade_chain_connection,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        CASCADE_ROUTE_ON_CALLBACK_PREFIX,
        handle_cascade_route_callback,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        CASCADE_ROUTE_OFF_CALLBACK_PREFIX,
        handle_cascade_route_callback,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        CASCADE_POLICY_CALLBACK,
        show_routing_policy,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        CASCADE_POLICY_TOGGLE_CALLBACK_PREFIX,
        handle_routing_policy_toggle,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        CASCADE_POLICY_APPLY_CALLBACK,
        handle_routing_policy_apply,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        XRAY_ROUTING_CALLBACK,
        show_routing_policy,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        XRAY_CLIENT_ROUTES_LIST, show_client_routes, CallbackAccess.ADMIN
    ),
    CallbackRoute(
        XRAY_CLIENT_ROUTE_VIEW, show_client_route, CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        XRAY_CLIENT_ROUTE_SET, set_client_route, CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        XRAY_ROUTING_TOGGLE_CALLBACK_PREFIX,
        handle_routing_policy_toggle,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        XRAY_ROUTING_APPLY_CALLBACK,
        handle_routing_policy_apply,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        ROUTING_RULES_LIST, show_routing_rules, CallbackAccess.ADMIN
    ),
    CallbackRoute(ROUTING_RULE_ADD, start_add_rule, CallbackAccess.ADMIN),
    CallbackRoute(
        ROUTING_RULE_ADD_CONFIRM, confirm_rule_change, CallbackAccess.ADMIN
    ),
    CallbackRoute(
        ROUTING_RULE_EDIT_CONFIRM, confirm_rule_change, CallbackAccess.ADMIN
    ),
    CallbackRoute(
        ROUTING_RULE_DELETE_CONFIRM, confirm_delete_rule, CallbackAccess.ADMIN
    ),
    CallbackRoute(
        ROUTING_RULE_MOVE_CONFIRM, confirm_move_rule, CallbackAccess.ADMIN
    ),
    CallbackRoute(ROUTING_RULE_CANCEL, cancel_rule_operation, CallbackAccess.ADMIN),
    CallbackRoute(
        ROUTING_RULE_EDIT_PREFIX, start_edit_rule,
        CallbackAccess.ADMIN, prefix=True,
    ),
    CallbackRoute(
        ROUTING_RULE_DELETE_PREFIX, request_delete_rule,
        CallbackAccess.ADMIN, prefix=True,
    ),
    CallbackRoute(
        ROUTING_RULE_MOVE_PREFIX, request_move_rule,
        CallbackAccess.ADMIN, prefix=True,
    ),
    CallbackRoute(BALANCERS_LIST, show_balancers, CallbackAccess.ADMIN),
    CallbackRoute(BALANCER_ADD, start_add_balancer, CallbackAccess.ADMIN),
    CallbackRoute(BALANCER_ADD_OK, confirm_balancer_change, CallbackAccess.ADMIN),
    CallbackRoute(BALANCER_EDIT_OK, confirm_balancer_change, CallbackAccess.ADMIN),
    CallbackRoute(BALANCER_CANCEL, cancel_balancer, CallbackAccess.ADMIN),
    CallbackRoute(
        "xray:balancer:view:", show_balancer, CallbackAccess.ADMIN, prefix=True
    ),
    CallbackRoute(
        BALANCER_EDIT, start_edit_balancer, CallbackAccess.ADMIN, prefix=True
    ),
    CallbackRoute(
        BALANCER_DELETE, request_balancer_delete, CallbackAccess.ADMIN, prefix=True
    ),
    CallbackRoute(
        BALANCER_DELETE_OK, confirm_balancer_delete, CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        XRAY_RESOURCE_EDIT_CALLBACK_PREFIX,
        start_edit_resource,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        XRAY_RESOURCE_EDIT_FIELD_PREFIX,
        handle_edit_resource_field,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        XRAY_RESOURCE_EDIT_CONFIRM_CALLBACK,
        confirm_edit_resource,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        XRAY_RESOURCE_EDIT_CANCEL_CALLBACK,
        cancel_edit_resource,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        XRAY_RESOURCE_ADD_INBOUND_CALLBACK,
        start_add_inbound,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        XRAY_RESOURCE_ADD_INBOUND_TEMPLATE_PREFIX,
        handle_add_inbound_template,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        XRAY_RESOURCE_ADD_INBOUND_CONFIRM_CALLBACK,
        confirm_add_inbound,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        XRAY_RESOURCE_ADD_INBOUND_CANCEL_CALLBACK,
        cancel_add_inbound,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        XRAY_RESOURCE_ADD_OUTBOUND_CALLBACK,
        start_add_outbound,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        XRAY_RESOURCE_ADD_OUTBOUND_TYPE_PREFIX,
        handle_add_outbound_type,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        XRAY_RESOURCE_ADD_OUTBOUND_CONFIRM_CALLBACK,
        confirm_add_outbound,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        XRAY_RESOURCE_ADD_OUTBOUND_CANCEL_CALLBACK,
        cancel_add_outbound,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        XRAY_RESOURCES_CALLBACK,
        show_xray_resources,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        XRAY_INBOUNDS_CALLBACK,
        show_xray_inbounds,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        XRAY_OUTBOUNDS_CALLBACK,
        show_xray_outbounds,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        XRAY_INBOUNDS_DELETE_CALLBACK,
        show_xray_inbound_delete_list,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        XRAY_RESOURCE_VIEW_CALLBACK_PREFIX,
        show_xray_resource,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        XRAY_RESOURCE_DELETE_CALLBACK_PREFIX,
        request_xray_resource_delete,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        XRAY_RESOURCE_DELETE_CONFIRM_CALLBACK_PREFIX,
        confirm_xray_resource_delete,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        SYSTEM_SERVICES_CALLBACK,
        handle_navigation_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        SYSTEM_SERVICE_BOT_CALLBACK,
        handle_navigation_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        SYSTEM_SERVICE_AWG_CALLBACK,
        handle_navigation_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        SYSTEM_SERVICE_XRAY_CALLBACK,
        handle_navigation_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        SYSTEM_SERVICE_HYSTERIA_CALLBACK,
        handle_navigation_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        SYSTEM_SERVICE_NAIVEPROXY_CALLBACK,
        handle_navigation_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        SYSTEM_SERVICE_STATS_HTTP_CALLBACK,
        handle_navigation_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        SYSTEM_SERVICE_VPS_MONITOR_CALLBACK,
        handle_navigation_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        NAV_UPDATE_CALLBACK,
        handle_navigation_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "update:confirm",
        handle_update_confirm_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        NAV_NETWORK_CALLBACK,
        handle_navigation_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        NAV_ANALYTICS_CALLBACK,
        handle_navigation_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        NAV_BACKUPS_CALLBACK,
        handle_navigation_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        NAV_BACKUP_HISTORY_CALLBACK,
        handle_navigation_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        NAV_AI_LOGS_CALLBACK,
        handle_navigation_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        VPN_CONFIG_CALLBACK_PREFIX,
        handle_vpn_config_callback,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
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
    # ------------------------------------------------------
    # Bindings
    # ------------------------------------------------------
    CallbackRoute(
        "bindings_menu",
        handle_bindings_part2_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "bindings_pending",
        handle_bindings_part2_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "bindings_active",
        handle_bindings_part2_callback,
        CallbackAccess.ADMIN,
    ),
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
        "ai_log_routing",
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
    # ------------------------------------------------------
    # Clients
    # ------------------------------------------------------
    CallbackRoute(
        NAV_CLIENTS_SEARCH_VLESS_CALLBACK,
        handle_search_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        NAV_CLIENTS_SEARCH_AWG_CALLBACK,
        handle_search_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        NAV_CLIENTS_SEARCH_HYSTERIA_CALLBACK,
        handle_search_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        NAV_CLIENTS_SEARCH_NAIVEPROXY_CALLBACK,
        handle_search_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "add_vless",
        handle_create_client_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "add_awg",
        handle_create_client_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "add_hysteria",
        handle_create_client_callback,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        "add_naiveproxy",
        handle_create_client_callback,
        CallbackAccess.ADMIN,
    ),
    # ------------------------------------------------------
    # Client menu / public flow
    # ------------------------------------------------------
    CallbackRoute(
        "request_bind",
        handle_request_bind,
        CallbackAccess.PUBLIC,
    ),
    CallbackRoute(
        "create_ticket",
        handle_create_ticket,
        CallbackAccess.PUBLIC,
    ),
    CallbackRoute(
        "ticket_topic_internet",
        handle_create_ticket,
        CallbackAccess.PUBLIC,
    ),
    CallbackRoute(
        "ticket_topic_vpn",
        handle_create_ticket,
        CallbackAccess.PUBLIC,
    ),
    CallbackRoute(
        "ticket_topic_config",
        handle_create_ticket,
        CallbackAccess.PUBLIC,
    ),
    CallbackRoute(
        "ticket_topic_other",
        handle_create_ticket,
        CallbackAccess.PUBLIC,
    ),
    CallbackRoute(
        "ticket_cancel",
        handle_create_ticket,
        CallbackAccess.PUBLIC,
    ),
    CallbackRoute(
        NAV_ADMIN_TICKETS_CALLBACK,
        handle_admin_tickets,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        NAV_ADMIN_TICKETS_NEW_CALLBACK,
        show_new_tickets,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        NAV_ADMIN_TICKETS_WORKING_CALLBACK,
        show_working_tickets,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        NAV_ADMIN_TICKETS_CLOSED_CALLBACK,
        show_closed_tickets,
        CallbackAccess.ADMIN,
    ),
    CallbackRoute(
        NAV_CLIENT_HOME_CALLBACK,
        handle_client_navigation_callback,
        CallbackAccess.CLIENT,
    ),
    CallbackRoute(
        NAV_CLIENT_BACK_CALLBACK,
        handle_client_navigation_callback,
        CallbackAccess.CLIENT,
    ),
    CallbackRoute(
        NAV_CLIENT_HELP_CALLBACK,
        handle_client_navigation_callback,
        CallbackAccess.CLIENT,
    ),
    # ------------------------------------------------------
    # Dynamic callbacks
    # ------------------------------------------------------
    CallbackRoute(
        "get_passport_file:",
        handle_passport_check,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        "admin_reply_ticket:",
        handle_admin_reply,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        "admin_close_ticket:",
        handle_admin_close,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        "ticket_reply:",
        handle_ticket_reply,
        CallbackAccess.PUBLIC,
        prefix=True,
    ),
    CallbackRoute(
        "admin_closed_page:",
        show_closed_tickets,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        "admin_closed_ticket:",
        show_closed_ticket,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        "ticket_reply_cancel:",
        handle_ticket_reply_cancel,
        CallbackAccess.PUBLIC,
        prefix=True,
    ),
    CallbackRoute(
        "approve_bind_",
        handle_bindings_part1_callback,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        "reject_bind_",
        handle_bindings_part1_callback,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        "do_bind_",
        handle_bindings_part1_callback,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        "bind_existing_",
        handle_bind_existing_callback,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        "unbind_select_",
        handle_bindings_part3_callback,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        "unbind_confirm_",
        handle_bindings_part3_callback,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        "stats_",
        handle_management_part4_callback,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        "mtr_target_",
        handle_network_callback,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        "ssh_delete_confirm_",
        handle_ssh_callback,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        "ssh_delete_final_",
        handle_ssh_callback,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        "qr:",
        handle_qr_config_callback,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        "qr_select_",
        handle_qr_config_callback,
        CallbackAccess.CLIENT_OR_ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        "conf:",
        handle_qr_config_callback,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        "ask_del:",
        handle_lists_delete_callback,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        "confirm_del:",
        handle_lists_delete_callback,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        "rotate_hysteria:",
        handle_hysteria_rotate_callback,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        "confirm_rotate_hysteria:",
        handle_hysteria_rotate_callback,
        CallbackAccess.ADMIN,
        prefix=True,
    ),
    CallbackRoute(
        "client:account:",
        handle_client_navigation_callback,
        CallbackAccess.CLIENT,
        prefix=True,
    ),
    CallbackRoute(
        "client:stats:",
        handle_client_navigation_callback,
        CallbackAccess.CLIENT,
        prefix=True,
    ),
    CallbackRoute(
        CLIENT_CONF_CALLBACK_PREFIX,
        handle_client_navigation_callback,
        CallbackAccess.CLIENT,
        prefix=True,
    ),
    CallbackRoute(
        CLIENT_CONF_RU_CALLBACK_PREFIX,
        handle_client_navigation_callback,
        CallbackAccess.CLIENT,
        prefix=True,
    ),
)


# ==========================================================
# INDEXES
# ==========================================================


def _build_exact_index() -> dict[str, CallbackRoute]:
    """Построить индекс exact-маршрутов из единого registry."""
    return {route.pattern: route for route in CALLBACK_ROUTES if not route.prefix}


def _build_prefix_index() -> tuple[CallbackRoute, ...]:
    """Построить индекс prefix-маршрутов из единого registry."""
    return tuple(
        sorted(
            (route for route in CALLBACK_ROUTES if route.prefix),
            key=lambda route: len(route.pattern),
            reverse=True,
        )
    )


EXACT_ROUTES = _build_exact_index()
PREFIX_ROUTES = _build_prefix_index()


# ==========================================================
# REGISTRY VIEWS
# ==========================================================


def all_callbacks() -> dict[str, CallbackRoute]:
    """Вернуть exact-маршруты."""
    return dict(EXACT_ROUTES)


def all_prefixes() -> dict[str, CallbackRoute]:
    """Вернуть prefix-маршруты."""
    return {route.pattern: route for route in PREFIX_ROUTES}


# ==========================================================
# ROUTING
# ==========================================================


def resolve(data: str) -> CallbackRoute | None:
    """
    Найти полный маршрут callback.

    Exact всегда проверяется первым.
    Затем prefix в порядке длины от большего к меньшему.
    """
    route = EXACT_ROUTES.get(data)

    if route is not None:
        return route

    for route in PREFIX_ROUTES:
        if data.startswith(route.pattern):
            return route

    return None


def get(data: str):
    """Найти обработчик callback."""
    route = resolve(data)
    return route.handler if route else None


# ==========================================================
# ACCESS
# ==========================================================


def authorize(chat_id: int, route: CallbackRoute, data: str = "") -> bool:
    """
    Проверить доступ к уже найденному callback-маршруту.

    Поиск маршрута выполняется только через resolve().
    Авторизация работает с готовым CallbackRoute.

    PUBLIC:
        callback доступен без авторизации.

    CLIENT:
        callback доступен только привязанному клиенту.
        Дополнительно динамический callback с username проверяется
        на принадлежность аккаунта текущему chat_id.

    ADMIN:
        callback доступен только администратору.
    """
    if route.access is CallbackAccess.PUBLIC:
        return True

    from core.access import is_admin, is_client

    if route.access is CallbackAccess.ADMIN:
        return is_admin(chat_id)

    if route.access is CallbackAccess.CLIENT_OR_ADMIN:
        if is_admin(chat_id):
            return True
        if not is_client(chat_id):
            return False

        if route.prefix and route.pattern == "qr_select_":
            payload = data.removeprefix("qr_select_")
            if payload.endswith("_both"):
                username = payload[:-5]
            elif "*" in payload:
                username, _ = payload.rsplit("*", 1)
            else:
                username = payload

            if not username:
                return False

            from ui.client_menu import get_client_list

            return username in get_client_list(chat_id)

        return True

    if route.access is CallbackAccess.CLIENT:
        if not is_client(chat_id):
            return False

        if route.prefix and route.pattern in {
            "client:account:",
            "client:stats:",
            CLIENT_CONF_CALLBACK_PREFIX,
            CLIENT_CONF_RU_CALLBACK_PREFIX,
        }:
            username = data.removeprefix(route.pattern)

            if not username:
                return False

            from ui.client_menu import get_client_list

            return username in get_client_list(chat_id)

        return True

    return False


# ==========================================================
# TELEBOT DISPATCH
# ==========================================================


def register_callback_router(bot):
    """Зарегистрировать единый callback-router в TeleBot."""

    @bot.callback_query_handler(func=lambda call: True)
    def callback_handler(call):
        result = None
        started_at = time.perf_counter()

        try:
            data = call.data
            cid = call.message.chat.id

            logger.debug(
                "callback.received | chat_id=%s | data=%s",
                cid,
                data,
            )

            route = resolve(data)

            if route is None:
                logger.debug(
                    "callback.unmatched | chat_id=%s | data=%s",
                    cid,
                    data,
                )
                return

            logger.debug(
                "callback.routed | chat_id=%s | data=%s | pattern=%s | access=%s",
                cid,
                data,
                route.pattern,
                route.access.value,
            )

            authorized = authorize(cid, route, data)

            if not authorized:
                logger.warning(
                    "callback.denied | chat_id=%s | data=%s | pattern=%s | access=%s",
                    cid,
                    data,
                    route.pattern,
                    route.access.value,
                )
                result = CallbackResponse("❌ Недостаточно прав.")
                return

            result = route.handler(bot, cid, call, data)

            if result is not False:
                try:
                    record_stat_action(route.pattern)
                except Exception:
                    logger.exception(
                        "stats.callback.record_failed | pattern=%s",
                        route.pattern,
                    )

            logger.debug(
                (
                    "callback.completed | chat_id=%s | data=%s | pattern=%s | "
                    "result=%r | elapsed_ms=%.1f"
                ),
                cid,
                data,
                route.pattern,
                result,
                (time.perf_counter() - started_at) * 1000,
            )

            if result is False:
                return False

        except Exception:
            logger.exception(
                "callback.failed | callback_id=%s | data=%r | elapsed_ms=%.1f",
                getattr(call, "id", None),
                getattr(call, "data", None),
                (time.perf_counter() - started_at) * 1000,
            )
            return False

        finally:
            response = locals().get("result")

            if isinstance(response, CallbackResponse):
                safe_answer_callback(
                    bot,
                    getattr(call, "id", None),
                    response.text,
                    response.show_alert,
                )
            else:
                safe_answer_callback(
                    bot,
                    getattr(call, "id", None),
                )

    return callback_handler
