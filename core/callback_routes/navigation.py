"""navigation routes declarations."""

from core.callback_prefixes import XRAY_BALANCER_VIEW_PREFIX
from core.callback_types import CallbackAccess, CallbackRoute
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
    NAV_AI_LOGS_CALLBACK,
    NAV_ANALYTICS_CALLBACK,
    NAV_BACK_CALLBACK,
    NAV_BACKUP_HISTORY_CALLBACK,
    NAV_BACKUPS_CALLBACK,
    NAV_CASCADE_CALLBACK,
    NAV_CLIENTS_AWG_CALLBACK,
    NAV_CLIENTS_CALLBACK,
    NAV_CLIENTS_HYSTERIA_CALLBACK,
    NAV_CLIENTS_MANAGE_CALLBACK,
    NAV_CLIENTS_NAIVEPROXY_CALLBACK,
    NAV_CLIENTS_RENAME_CALLBACK,
    NAV_CLIENTS_VLESS_CALLBACK,
    NAV_CREATE_CALLBACK,
    NAV_HOME_CALLBACK,
    NAV_MANAGE_CALLBACK,
    NAV_NETWORK_CALLBACK,
    NAV_SYSTEM_CALLBACK,
    NAV_UPDATE_CALLBACK,
    NAV_VPN_CONFIG_CALLBACK,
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
from handlers.admin.navigation import handle_navigation_callback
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

NAVIGATION_ROUTES = (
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
        XRAY_BALANCER_VIEW_PREFIX, show_balancer, CallbackAccess.ADMIN, prefix=True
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
)
