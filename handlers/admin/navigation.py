"""
Обработчики навигации и подменю.
Оптимизированная версия без лишних delete/send.
"""

from core.callback_response import CallbackResponse
from core.navigation import (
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
    navigation,
)
from core.state import LAST_MAIN_MENU_MSGS
from handlers.admin.menu_keyboards import (
    build_clients_manage_menu_keyboard,
    build_clients_menu_keyboard,
    build_create_menu_keyboard,
    build_main_menu_keyboard,
    build_system_services_menu_keyboard,
    build_vpn_config_menu_keyboard,
)
from services.llm_diagnosis import get_llm_configuration_error
from services.vpn_config_status import get_installed_protocols
from ui.keyboards import (
    ai_diagnosis_menu_kb,
    analytics_menu_kb,
    backups_menu_kb,
    cascade_menu_kb,
    manage_menu_kb,
    network_menu_kb,
    system_menu_kb,
    system_service_awg_kb,
    system_service_bot_kb,
    system_service_hysteria_kb,
    system_service_naiveproxy_kb,
    system_service_stats_http_kb,
    system_service_vps_monitor_kb,
    system_service_xray_kb,
)
from ui.screens import (
    ADMIN_AI_LOGS,
    ADMIN_ANALYTICS,
    ADMIN_BACKUPS,
    ADMIN_CASCADE,
    ADMIN_CLIENTS,
    ADMIN_CLIENTS_AWG,
    ADMIN_CLIENTS_HYSTERIA,
    ADMIN_CLIENTS_MANAGE,
    ADMIN_CLIENTS_NAIVEPROXY,
    ADMIN_CLIENTS_RENAME,
    ADMIN_CLIENTS_VLESS,
    ADMIN_CREATE,
    ADMIN_HOME,
    ADMIN_MANAGE,
    ADMIN_NETWORK,
    ADMIN_SYSTEM,
    ADMIN_SYSTEM_SERVICE_AWG,
    ADMIN_SYSTEM_SERVICE_BOT,
    ADMIN_SYSTEM_SERVICE_HYSTERIA,
    ADMIN_SYSTEM_SERVICE_NAIVEPROXY,
    ADMIN_SYSTEM_SERVICE_STATS_HTTP,
    ADMIN_SYSTEM_SERVICE_VPS_MONITOR,
    ADMIN_SYSTEM_SERVICE_XRAY,
    ADMIN_SYSTEM_SERVICES,
    ADMIN_UPDATE,
    ADMIN_VPN_CONFIG,
    BACKUP_HISTORY,
)
from utils.error_handler import handle_errors
from utils.formatters import get_help_text
from utils.helpers import safe_delete
from utils.logger import logger

# ============================================================
# Регистрация экранов навигационного адаптера.
#
# Каждый экран имеет единый контракт: ScreenRegistry хранит его
# renderer. NavigationManager отвечает за историю и отрисовку.
# Feature-модули регистрируют собственные экраны самостоятельно.
# ============================================================


def _render_static_screen(text_factory, keyboard_factory):
    """Создать renderer статического навигационного экрана."""

    def renderer(bot, cid, message_id):
        return _safe_edit(
            bot,
            cid,
            message_id,
            text_factory(),
            keyboard_factory(),
        )

    return renderer


def _create_screen_text():
    if not get_installed_protocols():
        return (
            "👤 *Создание клиента*\n\n"
            "❌ Не установлен ни один протокол: Xray или AmneziaWG."
        )

    return "👤 *Создание клиента*\n\nВыберите протокол:"


def _clients_manage_screen_text():
    if not get_installed_protocols():
        return (
            "👥 *Управление клиентами*\n\n"
            "❌ Не установлен ни один протокол: Xray или AmneziaWG."
        )

    return "👥 *Управление клиентами*\n\nВыберите протокол:"


def _cascade_screen_text():
    """Показать единое описание главного экрана VPN-каскада."""
    from ui.keyboards import cascade_home_text

    return cascade_home_text()


_STATIC_SCREENS = {
    ADMIN_HOME: _render_static_screen(get_help_text, build_main_menu_keyboard),
    ADMIN_VPN_CONFIG: _render_static_screen(
        lambda: (
            "⚙️ Создание серверного конфига\n\n"
            "Создайте или перенастройте VPN-службу на этом сервере. "
            "Выберите протокол для настройки:"
        ),
        build_vpn_config_menu_keyboard,
    ),
    ADMIN_CREATE: _render_static_screen(
        _create_screen_text,
        build_create_menu_keyboard,
    ),
    ADMIN_CLIENTS: _render_static_screen(
        lambda: "👥 *Клиенты*",
        build_clients_menu_keyboard,
    ),
    ADMIN_CLIENTS_MANAGE: _render_static_screen(
        _clients_manage_screen_text,
        build_clients_manage_menu_keyboard,
    ),
    ADMIN_MANAGE: _render_static_screen(
        lambda: "🌐 *Сеть и безопасность*",
        manage_menu_kb,
    ),
    ADMIN_CASCADE: _render_static_screen(
        _cascade_screen_text,
        cascade_menu_kb,
    ),
    ADMIN_SYSTEM: _render_static_screen(
        lambda: "🔧 *Система*",
        system_menu_kb,
    ),
    ADMIN_SYSTEM_SERVICES: _render_static_screen(
        lambda: "🛠 *Службы*",
        build_system_services_menu_keyboard,
    ),
    ADMIN_SYSTEM_SERVICE_BOT: _render_static_screen(
        lambda: "🤖 *Бот*",
        system_service_bot_kb,
    ),
    ADMIN_SYSTEM_SERVICE_AWG: _render_static_screen(
        lambda: "🛡 *AmneziaWG*",
        system_service_awg_kb,
    ),
    ADMIN_SYSTEM_SERVICE_XRAY: _render_static_screen(
        lambda: "🌐 *Xray*",
        system_service_xray_kb,
    ),
    ADMIN_SYSTEM_SERVICE_HYSTERIA: _render_static_screen(
        lambda: "🚀 *Hysteria 2*",
        system_service_hysteria_kb,
    ),
    ADMIN_SYSTEM_SERVICE_NAIVEPROXY: _render_static_screen(
        lambda: "🕶 *NaiveProxy*",
        system_service_naiveproxy_kb,
    ),
    ADMIN_SYSTEM_SERVICE_STATS_HTTP: _render_static_screen(
        lambda: "📊 *Stats HTTP*",
        system_service_stats_http_kb,
    ),
    ADMIN_SYSTEM_SERVICE_VPS_MONITOR: _render_static_screen(
        lambda: "🖥 *VPS Monitor*",
        system_service_vps_monitor_kb,
    ),
    ADMIN_NETWORK: _render_static_screen(
        lambda: "🌐 *Сетевые инструменты*",
        network_menu_kb,
    ),
    ADMIN_ANALYTICS: _render_static_screen(
        lambda: "📊 *Аналитика*",
        analytics_menu_kb,
    ),
    ADMIN_BACKUPS: _render_static_screen(
        lambda: "💾 *Резервные копии*",
        backups_menu_kb,
    ),
    ADMIN_AI_LOGS: _render_static_screen(
        lambda: "🤖 *AI-диагностика логов*",
        ai_diagnosis_menu_kb,
    ),
}


def _safe_edit(bot, cid, mid, text, kb):
    """Отрисовать экран в существующем сообщении или создать новое."""
    try:
        bot.edit_message_text(
            text=text,
            chat_id=cid,
            message_id=mid,
            parse_mode="Markdown",
            reply_markup=kb,
        )
        return True

    except Exception as e:
        err = str(e)

        if "message is not modified" in err:
            return True

        if "message to edit not found" in err:
            try:
                replacement = bot.send_message(
                    chat_id=cid,
                    text=text,
                    parse_mode="Markdown",
                    reply_markup=kb,
                )
                new_message_id = getattr(replacement, "message_id", None)
                if new_message_id is None:
                    logger.error(
                        "navigation.edit.fallback_missing_message_id | chat_id=%s",
                        cid,
                    )
                    return False

                from core.state import replace_message_id

                replace_message_id(cid, mid, new_message_id)
                logger.debug(
                    "navigation.edit.fallback | chat_id=%s | message_id=%s",
                    cid,
                    mid,
                )
                return True
            except Exception:
                logger.exception(
                    "navigation.edit.fallback_failed | chat_id=%s | message_id=%s",
                    cid,
                    mid,
                )
                return False

        logger.exception(
            "navigation.edit.failed | chat_id=%s | message_id=%s | text=%r",
            cid,
            mid,
            text,
        )
        return False


def render_navigation_screen(bot, cid, message_id, screen_id):
    """Отрисовать экран исключительно через зарегистрированный renderer."""
    try:
        navigation.render(screen_id, bot, cid, message_id)
        return True
    except Exception:
        logger.exception(
            "navigation.render.failed | screen_id=%s",
            screen_id,
        )
        return False


@handle_errors("Ошибка handle_navigation_callback")
def refresh_admin_main_menu_keyboards(bot):
    """Обновить клавиатуры только тех администраторов, кто на главном экране."""
    refreshed = 0

    for cid, message_id in list(LAST_MAIN_MENU_MSGS.items()):
        if navigation.current(cid) != ADMIN_HOME:
            continue

        try:
            bot.edit_message_reply_markup(
                chat_id=cid,
                message_id=message_id,
                reply_markup=build_main_menu_keyboard(),
            )
            refreshed += 1
        except Exception as exc:
            if "message is not modified" not in str(exc).lower():
                logger.exception(
                    "navigation.main_menu_keyboard_refresh_failed | chat_id=%s",
                    cid,
                )

    return refreshed


def handle_navigation_callback(bot, cid, call, data):
    """Единый Telegram-адаптер навигации."""

    def clear_input_context(delete_message=True):
        bot.clear_step_handler_by_chat_id(cid)

        from core.state import INPUT_REQUEST_MSGS

        message_id = INPUT_REQUEST_MSGS.pop(cid, None)

        # При возврате назад текущее сообщение нужно сохранить:
        # renderer должен отредактировать его и показать предыдущий экран.
        if delete_message and message_id is not None:
            safe_delete(bot, cid, message_id)

    if data == NAV_BACK_CALLBACK:
        logger.debug(
            "navigation.back.started | chat_id=%s | current=%s | "
            "history=%s | callback_message_id=%s",
            cid,
            navigation.current(cid),
            navigation.history(cid),
            call.message.message_id,
        )

        screen_id = navigation.back(cid)

        logger.debug(
            "navigation.back.completed | screen_id=%s | current=%s | history=%s",
            screen_id,
            navigation.current(cid),
            navigation.history(cid),
        )

        if screen_id is None:
            screen_id = ADMIN_HOME
            navigation.start(cid, screen_id)

        clear_input_context(delete_message=True)

        ok = render_navigation_screen(
            bot,
            cid,
            call.message.message_id,
            screen_id,
        )

        if ok and screen_id == ADMIN_HOME:
            LAST_MAIN_MENU_MSGS[cid] = call.message.message_id

        return ok

    if data == NAV_HOME_CALLBACK:
        screen_id = navigation.home(cid)

        if screen_id is None:
            screen_id = ADMIN_HOME
            navigation.start(cid, screen_id)

        clear_input_context()

        ok = render_navigation_screen(
            bot,
            cid,
            call.message.message_id,
            screen_id,
        )

        if ok and screen_id == ADMIN_HOME:
            LAST_MAIN_MENU_MSGS[cid] = call.message.message_id

        return ok

    if data == NAV_AI_LOGS_CALLBACK:
        configuration_error = get_llm_configuration_error()
        if configuration_error:
            return CallbackResponse(configuration_error, show_alert=True)

    screen_id = {
        NAV_CREATE_CALLBACK: ADMIN_CREATE,
        NAV_VPN_CONFIG_CALLBACK: ADMIN_VPN_CONFIG,
        NAV_CLIENTS_CALLBACK: ADMIN_CLIENTS,
        NAV_CLIENTS_MANAGE_CALLBACK: ADMIN_CLIENTS_MANAGE,
        NAV_CLIENTS_VLESS_CALLBACK: ADMIN_CLIENTS_VLESS,
        NAV_CLIENTS_AWG_CALLBACK: ADMIN_CLIENTS_AWG,
        NAV_CLIENTS_HYSTERIA_CALLBACK: ADMIN_CLIENTS_HYSTERIA,
        NAV_CLIENTS_NAIVEPROXY_CALLBACK: ADMIN_CLIENTS_NAIVEPROXY,
        NAV_CLIENTS_RENAME_CALLBACK: ADMIN_CLIENTS_RENAME,
        NAV_MANAGE_CALLBACK: ADMIN_MANAGE,
        NAV_SYSTEM_CALLBACK: ADMIN_SYSTEM,
        NAV_CASCADE_CALLBACK: ADMIN_CASCADE,
        SYSTEM_SERVICES_CALLBACK: ADMIN_SYSTEM_SERVICES,
        SYSTEM_SERVICE_BOT_CALLBACK: ADMIN_SYSTEM_SERVICE_BOT,
        SYSTEM_SERVICE_AWG_CALLBACK: ADMIN_SYSTEM_SERVICE_AWG,
        SYSTEM_SERVICE_XRAY_CALLBACK: ADMIN_SYSTEM_SERVICE_XRAY,
        SYSTEM_SERVICE_HYSTERIA_CALLBACK: ADMIN_SYSTEM_SERVICE_HYSTERIA,
        SYSTEM_SERVICE_NAIVEPROXY_CALLBACK: ADMIN_SYSTEM_SERVICE_NAIVEPROXY,
        SYSTEM_SERVICE_STATS_HTTP_CALLBACK: ADMIN_SYSTEM_SERVICE_STATS_HTTP,
        SYSTEM_SERVICE_VPS_MONITOR_CALLBACK: ADMIN_SYSTEM_SERVICE_VPS_MONITOR,
        NAV_UPDATE_CALLBACK: ADMIN_UPDATE,
        NAV_NETWORK_CALLBACK: ADMIN_NETWORK,
        NAV_ANALYTICS_CALLBACK: ADMIN_ANALYTICS,
        NAV_BACKUPS_CALLBACK: ADMIN_BACKUPS,
        NAV_BACKUP_HISTORY_CALLBACK: BACKUP_HISTORY,
        NAV_AI_LOGS_CALLBACK: ADMIN_AI_LOGS,
    }.get(data)

    if screen_id is None:
        return False

    required_protocol = {
        NAV_CLIENTS_VLESS_CALLBACK: "xray",
        NAV_CLIENTS_AWG_CALLBACK: "awg",
        NAV_CLIENTS_HYSTERIA_CALLBACK: "hysteria",
        NAV_CLIENTS_NAIVEPROXY_CALLBACK: "naiveproxy",
    }.get(data)

    if required_protocol and required_protocol not in get_installed_protocols():
        protocol_names = {
            "xray": "Xray",
            "awg": "AmneziaWG",
            "hysteria": "Hysteria 2",
            "naiveproxy": "NaiveProxy",
        }
        missing = protocol_names[required_protocol]
        return CallbackResponse(
            f"❌ {missing} не установлен.",
            show_alert=True,
        )

    if navigation.current(cid) != screen_id:
        # A screen transition abandons any pending text-input step. Without
        # this, the next message can be consumed by a handler from the old screen.
        clear_input_context()
        navigation.go(cid, screen_id)

    return render_navigation_screen(
        bot,
        cid,
        call.message.message_id,
        screen_id,
    )
