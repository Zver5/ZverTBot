"""
Обработчики подменю Fail2ban.
"""

from functools import partial

from telebot import types

from core.access import is_admin_actor
from core.callback_response import CallbackResponse
from core.navigation import (
    FAIL2BAN_ALLOWLIST_ADD_CALLBACK,
    FAIL2BAN_ALLOWLIST_CALLBACK,
    FAIL2BAN_ALLOWLIST_CANCEL_CALLBACK,
    FAIL2BAN_ALLOWLIST_REMOVE_CALLBACK,
    FAIL2BAN_LOGS_CALLBACK,
    FAIL2BAN_MENU_CALLBACK,
    FAIL2BAN_UNBAN_CALLBACK,
    NAV_BACK_CALLBACK,
    NAV_HOME_CALLBACK,
    navigation,
)
from services.fail2ban import (
    add_fail2ban_allowlist_entry,
    get_fail2ban_allowlist,
    get_fail2ban_logs,
    get_fail2ban_status,
    remove_fail2ban_allowlist_entry,
    unban_ip,
)
from ui.keyboards import fail2ban_allowlist_kb, fail2ban_menu_kb
from ui.screens import (
    FAIL2BAN_ALLOWLIST,
    FAIL2BAN_LOGS,
    FAIL2BAN_MENU,
    FAIL2BAN_UNBAN_INPUT,
)
from utils.error_handler import handle_errors
from utils.logger import logger
from utils.notifications import log_action
from utils.validators import validate_ip

# Canonical screen IDs.
# Telegram callbacks.


@handle_errors("Ошибка в handle_fail2ban_callback")
def render_fail2ban_menu(bot, cid, message_id):
    """Отрисовать главное меню Fail2ban."""
    text = get_fail2ban_status()
    return bot.edit_message_text(
        text,
        cid,
        message_id,
        parse_mode="Markdown",
        reply_markup=fail2ban_menu_kb(),
    )


# Экраны Fail2Ban принадлежат этому feature-модулю.


@handle_errors("Ошибка в render_fail2ban_unban_input")
def render_fail2ban_unban_input(bot, cid, message_id):
    """Отрисовать экран ввода IP для разбана."""
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton("↩️ Назад", callback_data=NAV_BACK_CALLBACK),
        types.InlineKeyboardButton("🏠 Главное меню", callback_data=NAV_HOME_CALLBACK),
    )
    return bot.edit_message_text(
        "🔓 *Введите IP для разбана:*\nПример: `192.168.1.100`",
        cid,
        message_id,
        parse_mode="Markdown",
        reply_markup=kb,
    )


@handle_errors("Ошибка в handle_fail2ban_callback")
def render_fail2ban_logs(bot, cid, message_id):
    """Отрисовать экран логов Fail2ban."""
    text = get_fail2ban_logs(limit=10)
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton("↩️ Назад", callback_data=NAV_BACK_CALLBACK),
        types.InlineKeyboardButton("🏠 Главное меню", callback_data=NAV_HOME_CALLBACK),
    )
    return bot.edit_message_text(
        text,
        cid,
        message_id,
        parse_mode="Markdown",
        reply_markup=kb,
    )


@handle_errors("Ошибка в render_fail2ban_allowlist")
def render_fail2ban_allowlist(bot, cid, message_id):
    """Показать активные IP/CIDR, исключённые из блокировок Fail2ban."""
    entries = get_fail2ban_allowlist()
    if entries:
        body = "\n".join(
            f"{index}. `{entry}`" for index, entry in enumerate(entries, 1)
        )
    else:
        body = "Список пока пуст."

    text = (
        "🛡 *Белый список Fail2ban*\n\n"
        f"{body}\n\n"
        "Адреса добавляются в стандартный параметр `ignoreip` "
        "и сохраняются после перезапуска."
    )
    return bot.edit_message_text(
        text,
        cid,
        message_id,
        parse_mode="Markdown",
        reply_markup=fail2ban_allowlist_kb(),
    )


def _render_allowlist_input(bot, cid, message_id, action):
    operation = "добавления" if action == "add" else "удаления"
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        types.InlineKeyboardButton(
            "↩️ Назад",
            callback_data=FAIL2BAN_ALLOWLIST_CANCEL_CALLBACK,
        ),
        types.InlineKeyboardButton(
            "❌ Отмена",
            callback_data=FAIL2BAN_ALLOWLIST_CANCEL_CALLBACK,
        ),
    )
    return bot.edit_message_text(
        f"🛡 *Белый список — {operation}*\n\n"
        "Отправь один IPv4/IPv6 адрес или CIDR.\n"
        "Примеры: `203.0.113.10`, `2001:db8::/32`, `192.168.1.0/24`",
        cid,
        message_id,
        parse_mode="Markdown",
        reply_markup=keyboard,
    )


def process_fail2ban_allowlist_input(bot, prompt_message_id, action, message):
    """Обработать ввод IP/CIDR и вернуть пользователя к экрану белого списка."""
    cid = message.chat.id
    if not is_admin_actor(cid, getattr(message.from_user, "id", None), bot):
        bot.register_next_step_handler_by_chat_id(
            cid,
            partial(
                process_fail2ban_allowlist_input,
                bot,
                prompt_message_id,
                action,
            ),
        )
        return

    bot.clear_step_handler_by_chat_id(cid)
    try:
        bot.delete_message(cid, message.message_id)
    except Exception as exc:
        logger.debug("fail2ban.allowlist.input_cleanup_failed | error=%s", exc)

    value = (message.text or "").strip()
    if action == "add":
        ok, result = add_fail2ban_allowlist_entry(value)
        action_name = "ДОБАВЛЕНИЕ В БЕЛЫЙ СПИСОК"
    else:
        ok, result = remove_fail2ban_allowlist_entry(value)
        action_name = "УДАЛЕНИЕ ИЗ БЕЛОГО СПИСКА"

    log_action(
        action_name,
        value[:80] or "<empty>",
        "SUCCESS" if ok else "ERROR",
        result[:100],
    )
    try:
        navigation.render(FAIL2BAN_ALLOWLIST, bot, cid, prompt_message_id)
    except Exception as exc:
        logger.warning("fail2ban.allowlist.screen_refresh_failed | error=%s", exc)
    bot.send_message(cid, result)


def handle_fail2ban_callback(bot, cid, call, data):
    """Обрабатывает подменю Fail2ban: status, logs, unban"""
    try:
        screen_callbacks = {
            FAIL2BAN_MENU_CALLBACK: (
                FAIL2BAN_MENU,
                None,
            ),
            FAIL2BAN_LOGS_CALLBACK: (
                FAIL2BAN_LOGS,
                "Загружаю логи...",
            ),
            FAIL2BAN_ALLOWLIST_CALLBACK: (
                FAIL2BAN_ALLOWLIST,
                None,
            ),
        }

        if data in screen_callbacks:
            screen_id, notice = screen_callbacks[data]
            navigation.go(cid, screen_id)
            navigation.render(
                screen_id,
                bot,
                cid,
                call.message.message_id,
            )
            return CallbackResponse(notice)
        if data == FAIL2BAN_ALLOWLIST_CANCEL_CALLBACK:
            bot.clear_step_handler_by_chat_id(cid)
            previous_screen = navigation.back(cid)
            if previous_screen:
                navigation.render(
                    previous_screen,
                    bot,
                    cid,
                    call.message.message_id,
                )
            return CallbackResponse()
        if data in (
            FAIL2BAN_ALLOWLIST_ADD_CALLBACK,
            FAIL2BAN_ALLOWLIST_REMOVE_CALLBACK,
        ):
            action = (
                "add"
                if data == FAIL2BAN_ALLOWLIST_ADD_CALLBACK
                else "remove"
            )
            _render_allowlist_input(
                bot,
                cid,
                call.message.message_id,
                action,
            )
            bot.register_next_step_handler(
                call.message,
                partial(
                    process_fail2ban_allowlist_input,
                    bot,
                    call.message.message_id,
                    action,
                ),
            )
            return CallbackResponse()
        if data == FAIL2BAN_UNBAN_CALLBACK:
            navigation.go(cid, FAIL2BAN_UNBAN_INPUT)
            navigation.render(
                FAIL2BAN_UNBAN_INPUT,
                bot,
                cid,
                call.message.message_id,
            )
            bot.register_next_step_handler(
                call.message,
                partial(
                    process_fail2ban_unban,
                    bot,
                    call.message.message_id,
                ),
            )
            return CallbackResponse()

    except Exception as e:
        err_text = str(e)
        if "message is not modified" in err_text or (
            "400" in err_text and "message" in err_text.lower()
        ):
            pass
        else:
            logger.error("fail2ban.handler.callback_failed | error=%s", e)
    return False


def process_fail2ban_unban(bot, prompt_message_id, message):
    """Обрабатывает ввод IP для разбана"""
    cid = message.chat.id
    if not is_admin_actor(cid, getattr(message.from_user, "id", None), bot):
        bot.register_next_step_handler_by_chat_id(
            cid, partial(process_fail2ban_unban, bot, prompt_message_id)
        )
        return

    bot.clear_step_handler_by_chat_id(cid)
    navigation.back(cid)

    try:
        bot.delete_message(cid, prompt_message_id)
    except Exception as e:
        logger.debug("fail2ban.handler.input_cleanup_failed | error=%s", e)

    try:
        bot.delete_message(cid, message.message_id)
    except Exception as e:
        logger.debug("fail2ban.handler.ip_message_cleanup_failed | error=%s", e)

    ip = (message.text or "").strip()

    if not validate_ip(ip):
        bot.send_message(cid, "❌ Неверный IPv4-адрес")
        return

    ok, result = unban_ip(ip)
    # Логирование действия
    if ok:
        log_action("РАЗБАН IP", ip, "SUCCESS")
    else:
        log_action("РАЗБАН IP", ip, "ERROR", result[:100])
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton("↩️ Назад", callback_data=NAV_BACK_CALLBACK),
        types.InlineKeyboardButton("🏠 Главное меню", callback_data=NAV_HOME_CALLBACK),
    )
    bot.send_message(cid, result, parse_mode="Markdown", reply_markup=kb)
