"""
Обработчики работы с клиентами: списки, поиск, создание, QR, переименование.
"""

import html
import os
import shutil
import subprocess
import tempfile
import threading

from telebot import types

from config.paths import RU_GEO_CONF
from core.access import is_admin as _is_admin
from core.access import is_admin_actor
from core.bot import bot
from core.callback_prefixes import (
    ASK_DELETE_PREFIX,
    CONF_PREFIX,
    CONFIRM_DELETE_PREFIX,
    CONFIRM_ROTATE_HYSTERIA_PREFIX,
    QR_PREFIX,
    QR_SELECT_PREFIX,
    ROTATE_HYSTERIA_PREFIX,
)
from core.callback_response import CallbackResponse
from core.navigation import (
    NAV_BACK_CALLBACK,
    NAV_CLIENTS_SEARCH_AWG_CALLBACK,
    NAV_CLIENTS_SEARCH_HYSTERIA_CALLBACK,
    NAV_CLIENTS_SEARCH_NAIVEPROXY_CALLBACK,
    NAV_CLIENTS_SEARCH_VLESS_CALLBACK,
    navigation,
)
from core.state import INPUT_REQUEST_MSGS
from handlers.admin.menu_keyboards import (
    build_clients_menu_keyboard,
    build_main_menu_keyboard,
    build_protocol_list_keyboard,
)
from handlers.client_delivery import (
    send_connection_link_snapshot,
    send_qr_or_conf,
    vless_inbound_label,
)
from services.client_service import delete_client as delete_client_service
from services.client_service import list_vpn_clients, rename_client
from services.vpn_adapters import (
    get_vpn_client_provision_service,
    get_vpn_credential_rotation_service,
)
from services.vpn_config_status import get_installed_protocols
from services.vpn_contracts import VpnOperationStatus
from services.xray.config_manager import (
    get_vless_inbounds,
    load_xray_config,
)
from services.xray.link_generator import xray_get_link_for_port
from ui.keyboards import client_card_kb
from ui.messages import build_client_card
from utils.background_tasks import submit_background_task
from utils.error_handler import handle_errors
from utils.helpers import escape_md, safe_delete
from utils.logger import logger
from utils.notifications import log_action
from utils.validators import validate_username

# Backwards-compatible module-level helper for existing integrations/tests.
is_admin = _is_admin

_DELETE_IN_PROGRESS = set()
_DELETE_IN_PROGRESS_LOCK = threading.Lock()


@handle_errors("Ошибка в handle_lists_delete_callback")
def handle_lists_delete_callback(bot, cid, call, data):
    """Обрабатывает callbacks удаления клиентов."""
    if data.startswith(ASK_DELETE_PREFIX):
        payload = data.removeprefix(ASK_DELETE_PREFIX)
        proto, username = payload.split(":", 1)
        kb_confirm = types.InlineKeyboardMarkup(row_width=2)
        kb_confirm.add(
            types.InlineKeyboardButton(
                "✅ Да, удалить",
                callback_data=f"{CONFIRM_DELETE_PREFIX}{proto}:{username}",
            )
        )
        kb_confirm.add(
            types.InlineKeyboardButton(
                "↩️ Назад",
                callback_data=NAV_BACK_CALLBACK,
            )
        )
        bot.edit_message_text(
            (
                f"⚠️ *Вы уверены, что хотите безвозвратно удалить клиента?*\n"
                f"👤 Имя: `{username}`\n"
                f"📡 Протокол: {proto.upper()}\n"
                "❗ Это действие удалит конфигурацию и обнулит статистику."
            ),
            cid,
            call.message.message_id,
            parse_mode="Markdown",
            reply_markup=kb_confirm,
        )
        return CallbackResponse()
    if data.startswith(CONFIRM_DELETE_PREFIX):
        callback_response = CallbackResponse("⏳ Удаляю...")
        payload = data[12:]
        proto, username = payload.split(":", 1)
        operation_key = (proto, username)

        with _DELETE_IN_PROGRESS_LOCK:
            if operation_key in _DELETE_IN_PROGRESS:
                return CallbackResponse("⏳ Удаление этого клиента уже выполняется.")
            _DELETE_IN_PROGRESS.add(operation_key)

        def delete_client():
            try:
                delete_client_service(username, proto)
                users = [client.username for client in list_vpn_clients(proto)]
                kb = build_protocol_list_keyboard(proto, users)

                log_action("УДАЛЕНИЕ", username, "SUCCESS", f"Protocol: {proto}")

                bot.edit_message_text(
                    f"✅ `{username}` успешно удалён",
                    cid,
                    call.message.message_id,
                    parse_mode="Markdown",
                    reply_markup=kb,
                )

            except Exception as e:
                logger.exception(
                    "admin_clients.delete.failed | protocol=%s | username=%s",
                    proto,
                    username,
                )
                bot.edit_message_text(
                    f"❌ {e}",
                    cid,
                    call.message.message_id,
                )
            finally:
                with _DELETE_IN_PROGRESS_LOCK:
                    _DELETE_IN_PROGRESS.discard(operation_key)

        try:
            bot.edit_message_text(
                f"⏳ Удаляю клиента `{username}`...",
                cid,
                call.message.message_id,
                parse_mode="Markdown",
            )

            future = submit_background_task(
                f"clients:delete:{proto}:{username}",
                "clients.delete",
                delete_client,
            )
            if future is None:
                with _DELETE_IN_PROGRESS_LOCK:
                    _DELETE_IN_PROGRESS.discard(operation_key)
                bot.edit_message_text(
                    "⚠️ Очередь фоновых задач занята. Повторите удаление позже.",
                    cid,
                    call.message.message_id,
                )
                return CallbackResponse("Фоновые задачи заняты.")
        except Exception:
            with _DELETE_IN_PROGRESS_LOCK:
                _DELETE_IN_PROGRESS.discard(operation_key)
            raise

        return callback_response

    return False


@handle_errors("Ошибка в handle_hysteria_rotate_callback")
def handle_hysteria_rotate_callback(bot, cid, call, data):
    """Подтверждение и безопасная ротация учётных данных Hysteria."""

    if data.startswith(ROTATE_HYSTERIA_PREFIX):
        username = data[len(ROTATE_HYSTERIA_PREFIX) :]

        if not username or ":" in username:
            return CallbackResponse("❌ Некорректный клиент")

        kb = types.InlineKeyboardMarkup(row_width=1)
        kb.add(
            types.InlineKeyboardButton(
                "✅ Подтвердить ротацию",
                callback_data=f"{CONFIRM_ROTATE_HYSTERIA_PREFIX}{username}",
            )
        )
        kb.add(
            types.InlineKeyboardButton(
                "↩️ Назад",
                callback_data=NAV_BACK_CALLBACK,
            )
        )

        bot.edit_message_text(
            (
                f"⚠️ Обновить пароль и ссылку клиента "
                f"<b>{html.escape(username)}</b>?\n\n"
                "Старая ссылка после операции перестанет работать."
            ),
            cid,
            call.message.message_id,
            parse_mode="HTML",
            reply_markup=kb,
        )
        return CallbackResponse()

    if data.startswith(CONFIRM_ROTATE_HYSTERIA_PREFIX):
        username = data[len(CONFIRM_ROTATE_HYSTERIA_PREFIX) :]

        if not username or ":" in username:
            return CallbackResponse("❌ Некорректный клиент")

        callback_response = CallbackResponse("⏳ Обновляю пароль и ссылку...")

        bot.edit_message_text(
            f"⏳ Обновляю данные клиента <b>{html.escape(username)}</b>...",
            cid,
            call.message.message_id,
            parse_mode="HTML",
        )

        def rotate_client():
            rotation_applied = False
            try:
                rotation = get_vpn_credential_rotation_service(
                    "hysteria"
                ).rotate_credentials(username)
                status = rotation.operation.status

                if status is VpnOperationStatus.FAILED:
                    log_action(
                        "HYSTERIA ROTATION",
                        username,
                        "FAILED",
                        rotation.operation.message,
                    )
                    bot.edit_message_text(
                        "❌ Не удалось обновить данные клиента. "
                        "Существующие настройки сохранены.",
                        cid,
                        call.message.message_id,
                    )
                    return

                if status is VpnOperationStatus.RECOVERY_REQUIRED:
                    reconciliation_id = rotation.operation.reconciliation_id
                    log_action(
                        "HYSTERIA ROTATION",
                        username,
                        "RECOVERY_REQUIRED",
                        f"Operation: {reconciliation_id}",
                    )
                    bot.edit_message_text(
                        "⚠️ Не удалось достоверно определить итог ротации. "
                        "Не повторяйте операцию до восстановления.\n"
                        + (
                            "ID восстановления: "
                            f"<code>{html.escape(reconciliation_id)}</code>"
                        ),
                        cid,
                        call.message.message_id,
                        parse_mode="HTML",
                    )
                    return

                rotation_applied = True
                if (
                    status is VpnOperationStatus.PARTIAL
                    or not rotation.connection_links
                ):
                    log_action(
                        "HYSTERIA ROTATION",
                        username,
                        "PARTIAL",
                        rotation.operation.message,
                    )
                    bot.edit_message_text(
                        "⚠️ Пароль клиента уже обновлён, но новую ссылку "
                        "не удалось сформировать. Старая ссылка больше не работает. "
                        "Повторно запросите конфигурацию клиента.",
                        cid,
                        call.message.message_id,
                    )
                    return

                bot.send_message(
                    cid,
                    (
                        f"✅ Пароль клиента обновлён для "
                        f"<b>{html.escape(username)}</b>.\n"
                        "Отправляю новую ссылку и QR-код подключения."
                    ),
                    parse_mode="HTML",
                )
                send_connection_link_snapshot(
                    bot,
                    cid,
                    username,
                    rotation.connection_links[0],
                )

                bot.edit_message_text(
                    f"✅ Данные клиента <b>{html.escape(username)}</b> обновлены.",
                    cid,
                    call.message.message_id,
                    parse_mode="HTML",
                )

                log_action(
                    "HYSTERIA ROTATION",
                    username,
                    "SUCCESS",
                    "Credentials rotated",
                )

            except Exception:
                logger.exception(
                    "hysteria.rotation.failed | username=%s",
                    username,
                )
                if rotation_applied:
                    log_action(
                        "HYSTERIA ROTATION",
                        username,
                        "PARTIAL",
                        "Credentials committed; Telegram delivery failed",
                    )
                    error_text = (
                        "⚠️ Пароль клиента уже обновлён, "
                        "но новую ссылку не удалось получить или отправить. "
                        "Старая ссылка больше не работает. "
                        "Повторно запроси конфигурацию клиента."
                    )
                else:
                    error_text = (
                        "❌ Ошибка при обновлении данных Hysteria. "
                        "Проверь состояние службы и клиента."
                    )
                bot.edit_message_text(
                    error_text,
                    cid,
                    call.message.message_id,
                )

        future = submit_background_task(
            f"clients:hysteria-rotate:{username}",
            "clients.hysteria_rotate",
            rotate_client,
        )
        if future is None:
            bot.edit_message_text(
                "⚠️ Очередь фоновых задач занята. Повторите ротацию позже.",
                cid,
                call.message.message_id,
            )

        return callback_response

    return False


def render_protocol_screen(bot, cid, message_id, proto):
    """Отрисовать список клиентов выбранного протокола."""
    try:
        users = [client.username for client in list_vpn_clients(proto)]
    except Exception:
        logger.exception("admin_clients.list.failed | protocol=%s", proto)
        users = None

    if users is None:
        text = "❌ Не удалось загрузить список клиентов. Попробуйте позже."
        kb = build_protocol_list_keyboard(proto, [])
    else:
        text = (
            f"📭 {proto.upper()} список пуст"
            if not users
            else "👥 Управление клиентами"
        )
        kb = build_protocol_list_keyboard(proto, users)

    try:
        bot.edit_message_text(
            text,
            cid,
            message_id,
            parse_mode="Markdown",
            reply_markup=kb,
        )
    except Exception as e:
        if "message is not modified" not in str(e):
            logger.exception("admin_clients.render.failed | protocol=%s", proto)
            return False

    return True


def _render_vless_screen(bot, cid, message_id):
    return render_protocol_screen(
        bot,
        cid,
        message_id,
        "vless",
    )


def _render_awg_screen(bot, cid, message_id):
    return render_protocol_screen(
        bot,
        cid,
        message_id,
        "awg",
    )


def _render_hysteria_screen(bot, cid, message_id):
    return render_protocol_screen(
        bot,
        cid,
        message_id,
        "hysteria",
    )


def _render_naiveproxy_screen(bot, cid, message_id):
    return render_protocol_screen(bot, cid, message_id, "naiveproxy")


def handle_search_callback(bot, cid, call, data):
    """Обрабатывает поиск клиентов через навигационный callback."""
    search_protocols = {
        NAV_CLIENTS_SEARCH_VLESS_CALLBACK: "vless",
        NAV_CLIENTS_SEARCH_AWG_CALLBACK: "awg",
        NAV_CLIENTS_SEARCH_HYSTERIA_CALLBACK: "hysteria",
        NAV_CLIENTS_SEARCH_NAIVEPROXY_CALLBACK: "naiveproxy",
    }

    proto = search_protocols.get(data)
    if proto is None:
        return False

    search_kb = types.InlineKeyboardMarkup(row_width=2)
    search_kb.add(
        types.InlineKeyboardButton(
            "↩️ Назад",
            callback_data=NAV_BACK_CALLBACK,
        )
    )

    bot.edit_message_text(
        "🔍 Введите имя клиента для поиска:\n💡 Можно ввести часть имени.",
        cid,
        call.message.message_id,
        reply_markup=search_kb,
    )
    INPUT_REQUEST_MSGS[cid] = call.message.message_id
    bot.register_next_step_handler(
        call.message,
        process_search_input,
        proto,
    )
    return CallbackResponse()


def process_search_input(message, proto):
    """Обрабатывает ввод имени для поиска"""
    cid = message.chat.id
    if not is_admin_actor(
        cid,
        getattr(getattr(message, "from_user", None), "id", None),
        bot,
    ):
        bot.register_next_step_handler_by_chat_id(
            cid, process_search_input, proto
        )
        return
    query = (message.text or "").strip().lower()
    if not query:
        bot.send_message(cid, "❌ Введите имя клиента для поиска.")
        bot.register_next_step_handler(message, process_search_input, proto)
        return

    input_message_id = INPUT_REQUEST_MSGS.pop(cid, None)
    if input_message_id is not None:
        try:
            safe_delete(bot, cid, input_message_id)
        except Exception as e:
            logger.exception("admin_clients.operation.failed | error=%s", e)
    users = [client.username for client in list_vpn_clients(proto)]
    filtered = [u for u in users if query in u.lower()]
    if filtered:
        bot.send_message(
            cid,
            f"🔍 Найдено {len(filtered)} клиентов:",
            reply_markup=build_protocol_list_keyboard(proto, filtered),
        )
    else:
        kb = types.InlineKeyboardMarkup(row_width=2)
        kb.add(
            types.InlineKeyboardButton(
                "↩️ Назад",
                callback_data=NAV_BACK_CALLBACK,
            )
        )
        bot.send_message(
            cid, f"❌ Клиенты не найдены по запросу '{query}'", reply_markup=kb
        )


def handle_create_client_callback(bot, cid, call, data):
    """Обрабатывает создание клиентов: add_vless, add_awg"""
    if data in ["add_vless", "add_awg", "add_hysteria", "add_naiveproxy"]:
        protocol_key = {
            "add_vless": "xray",
            "add_awg": "awg",
            "add_hysteria": "hysteria",
            "add_naiveproxy": "naiveproxy",
        }[data]
        proto = {
            "add_vless": "VLESS",
            "add_awg": "AmneziaWG",
            "add_hysteria": "Hysteria 2",
            "add_naiveproxy": "NaiveProxy",
        }[data]

        if protocol_key not in get_installed_protocols():
            protocol_names = {
                "xray": "Xray",
                "awg": "AmneziaWG",
                "hysteria": "Hysteria 2",
                "naiveproxy": "NaiveProxy",
            }
            missing = protocol_names[protocol_key]
            return CallbackResponse(
                f"❌ {missing} не установлен.",
                show_alert=True,
            )

        bot.clear_step_handler_by_chat_id(cid)

        kb = types.InlineKeyboardMarkup(row_width=2)
        kb.add(
            types.InlineKeyboardButton(
                "↩️ Назад",
                callback_data=NAV_BACK_CALLBACK,
            )
        )

        bot.edit_message_text(
            (
                f"✏️ Введите имя пользователя {proto}:\n"
                "🔣 Только латиница: a-z\n"
                "🔢 Цифры и символы: 0-9 _ -\n"
                "👍 Пример: client_01, vpn-user"
            ),
            cid,
            call.message.message_id,
            reply_markup=kb,
        )

        INPUT_REQUEST_MSGS[cid] = call.message.message_id
        bot.register_next_step_handler(call.message, handle_add_input, data)
        return CallbackResponse()
    return False


def handle_add_input(message, add_type):
    if not is_admin_actor(
        message.chat.id,
        getattr(getattr(message, "from_user", None), "id", None),
        bot,
    ):
        bot.register_next_step_handler_by_chat_id(
            message.chat.id, handle_add_input, add_type
        )
        return
    cid = message.chat.id
    if message.text and message.text.startswith("/"):
        from handlers.commands import cmd_start

        cmd_start(message)
        return
    username = (message.text or "").strip()
    if not username:
        bot.send_message(cid, "❌ Пустое имя", reply_markup=build_main_menu_keyboard())
        return
    progress_msg = bot.send_message(cid, f"⏳ Создаю клиента {username}...")
    protocol_by_type = {
        "add_vless": "vless",
        "add_awg": "awg",
        "add_hysteria": "hysteria",
        "add_naiveproxy": "naiveproxy",
    }
    proto = protocol_by_type.get(add_type)
    if proto is None:
        safe_delete(bot, cid, progress_msg.message_id)
        bot.send_message(
            cid,
            "❌ Ошибка: неизвестный протокол",
            reply_markup=build_main_menu_keyboard(),
        )
        return

    logger.info(
        "admin_clients.add.started | protocol=%s | username=%s",
        proto,
        username,
    )
    creation = get_vpn_client_provision_service(proto).create_client(username)
    status = creation.operation.status
    if status is VpnOperationStatus.FAILED:
        safe_delete(bot, cid, progress_msg.message_id)
        bot.send_message(
            cid,
            creation.operation.message,
            reply_markup=build_main_menu_keyboard(),
        )
        return
    if status is VpnOperationStatus.RECOVERY_REQUIRED:
        reconciliation_id = creation.operation.reconciliation_id
        log_action(
            "СОЗДАНИЕ",
            username,
            "RECOVERY_REQUIRED",
            f"Protocol: {proto}; operation: {reconciliation_id}",
        )
        safe_delete(bot, cid, progress_msg.message_id)
        bot.send_message(
            cid,
            (
                "⚠️ Итог создания клиента пока не подтверждён. "
                "Не повторяйте создание до завершения восстановления.\n"
                f"ID восстановления: `{reconciliation_id}`"
            ),
            parse_mode="Markdown",
            reply_markup=build_main_menu_keyboard(),
        )
        return
    try:
        bot.clear_step_handler_by_chat_id(cid)
    except Exception as e:
        logger.exception("admin_clients.operation.failed | error=%s", e)

    input_message_id = INPUT_REQUEST_MSGS.pop(cid, None)
    if input_message_id is not None:
        safe_delete(bot, cid, input_message_id)

    safe_delete(bot, cid, progress_msg.message_id)
    delivery_failed = False

    if status is VpnOperationStatus.PARTIAL:
        try:
            bot.send_message(
                cid,
                (
                    "⚠️ Клиент создан, но часть данных для подключения "
                    "не удалось сформировать. Карточка клиента доступна ниже."
                ),
            )
        except Exception:
            delivery_failed = True
            logger.exception(
                "admin_clients.create.partial_notice_failed | protocol=%s | "
                "username=%s",
                proto,
                username,
            )

    try:
        try:
            card_text = build_client_card(username, proto)
        except Exception as exc:
            logger.warning(
                "admin_clients.card.build_failed | protocol=%s | "
                "username=%s | error=%s",
                proto,
                username,
                exc,
            )
            card_text = (
                f"⚠️ Клиент `{escape_md(username)}` создан, "
                "но карточку конфигурации не удалось сформировать."
            )
        bot.send_message(
            cid,
            card_text,
            parse_mode="Markdown",
            reply_markup=client_card_kb(proto, username),
        )

        if status is VpnOperationStatus.SUCCEEDED:
            if proto == "awg":
                send_qr_or_conf(
                    bot,
                    cid,
                    username,
                    proto,
                    config_snapshot=creation.client_config.content.reveal(),
                    assigned_address=creation.assigned_address,
                )
            else:
                for connection_link in creation.connection_links:
                    send_connection_link_snapshot(
                        bot,
                        cid,
                        username,
                        connection_link,
                    )
    except Exception as exc:
        delivery_failed = True
        logger.warning(
            "admin_clients.create.delivery_failed | protocol=%s | "
            "username=%s | error=%s",
            proto,
            username,
            exc,
        )
        try:
            bot.send_message(
                cid,
                (
                    "⚠️ Клиент создан, но не удалось отправить QR/конфигурацию. "
                    "Повторно запросите данные из карточки клиента."
                ),
            )
        except Exception:
            logger.exception(
                "admin_clients.create.delivery_warning_failed | protocol=%s | "
                "username=%s",
                proto,
                username,
            )

    log_action(
        "СОЗДАНИЕ",
        username,
        (
            "PARTIAL"
            if status is VpnOperationStatus.PARTIAL or delivery_failed
            else "SUCCESS"
        ),
        f"Protocol: {proto}"
        + ("; Telegram delivery failed" if delivery_failed else ""),
    )


def _render_rename_screen(bot, cid, message_id, error=None):
    """Отрисовать экран переименования клиента."""
    INPUT_REQUEST_MSGS[cid] = message_id

    text = (
        "✏️ *Смена имени клиента*\n\n"
        "Введите старое и новое имя через пробел:\n"
        "Пример: `client_01 client_02`"
    )

    if error:
        text = f"{error}\n\n{text}"

    bot.edit_message_text(
        text=text,
        chat_id=cid,
        message_id=message_id,
        parse_mode="Markdown",
        reply_markup=types.InlineKeyboardMarkup(row_width=2).add(
            types.InlineKeyboardButton(
                "↩️ Назад",
                callback_data=NAV_BACK_CALLBACK,
            )
        ),
    )

    bot.register_next_step_handler_by_chat_id(
        cid,
        process_rename_menu,
    )


def process_rename_menu(message):
    """Обработка переименования из меню списка"""
    if not is_admin_actor(
        message.chat.id,
        getattr(getattr(message, "from_user", None), "id", None),
        bot,
    ):
        bot.register_next_step_handler_by_chat_id(
            message.chat.id, process_rename_menu
        )
        return
    cid = message.chat.id
    input_message_id = INPUT_REQUEST_MSGS.get(cid)

    # Удаляем сообщение пользователя с введёнными именами.
    # Сам экран переименования (input_message_id) оставляем.
    safe_delete(bot, cid, message.message_id)

    args = (message.text or "").strip().split()
    if len(args) != 2:
        error = "❌ Формат: `СтароеИмя НовоеИмя`"
        if input_message_id is not None:
            _render_rename_screen(bot, cid, input_message_id, error)
        else:
            bot.reply_to(message, error, parse_mode="Markdown")
        bot.register_next_step_handler_by_chat_id(cid, process_rename_menu)
        return
    old_name, new_name = args
    if not validate_username(new_name):
        error = "❌ Новое имя: только латиница, цифры, `_` или `-`"
        if input_message_id is not None:
            _render_rename_screen(bot, cid, input_message_id, error)
        else:
            bot.reply_to(message, error)
        bot.register_next_step_handler_by_chat_id(cid, process_rename_menu)
        return

    users_vless = {client.username for client in list_vpn_clients("vless")}
    users_awg = {client.username for client in list_vpn_clients("awg")}
    users_hysteria = {client.username for client in list_vpn_clients("hysteria")}
    users_naiveproxy = {
        client.username for client in list_vpn_clients("naiveproxy")
    }
    if (
        old_name not in users_vless
        and old_name not in users_awg
        and old_name not in users_hysteria
        and old_name not in users_naiveproxy
    ):
        error = f"❌ Клиент `{old_name}` не найден"
        if input_message_id is not None:
            _render_rename_screen(bot, cid, input_message_id, error)
        else:
            bot.reply_to(message, error, parse_mode="Markdown")
        bot.register_next_step_handler_by_chat_id(cid, process_rename_menu)
        return
    if (
        any(new_name.lower() == u.lower() for u in users_vless)
        or any(new_name.lower() == u.lower() for u in users_awg)
        or any(new_name.lower() == u.lower() for u in users_hysteria)
        or any(new_name.lower() == u.lower() for u in users_naiveproxy)
    ):
        error = f"❌ Имя `{new_name}` уже занято (без учёта регистра)"
        if input_message_id is not None:
            _render_rename_screen(bot, cid, input_message_id, error)
        else:
            bot.reply_to(message, error, parse_mode="Markdown")
        bot.register_next_step_handler_by_chat_id(cid, process_rename_menu)
        return

    INPUT_REQUEST_MSGS.pop(cid, None)

    progress_msg = bot.send_message(
        cid,
        f"🔄 Переименовываю `{old_name}` → `{new_name}`...",
        parse_mode="Markdown",
    )

    errors = rename_client(old_name, new_name)

    safe_delete(bot, cid, progress_msg.message_id)

    if errors:
        bot.send_message(
            message.chat.id,
            "⚠️ Частично выполнено:\n" + "\n".join(errors),
        )
    else:
        log_action("ПЕРЕИМЕНОВАНИЕ", f"{old_name}->{new_name}", "SUCCESS")

        # Старое окно переименования превращаем в SUCCESS.
        # Новое сообщение с меню отправляем после него,
        # поэтому SUCCESS визуально находится выше меню.
        if input_message_id is not None:
            bot.edit_message_text(
                f"✅ Успешно переименовано: {old_name} → {new_name}",
                cid,
                input_message_id,
            )

        navigation.back(cid)

        bot.send_message(
            cid,
            "👥 *Клиенты*",
            parse_mode="Markdown",
            reply_markup=build_clients_menu_keyboard(),
        )


@handle_errors("Ошибка в handle_qr_config_callback")
def handle_qr_config_callback(bot, cid, call, data):
    """Обрабатывает QR/Конфиги."""

    # --------------------------------------------------------
    # Выбор VLESS QR по порту
    # Формат:
    # qr_select_USERNAME_443
    # qr_select_USERNAME_2096
    # qr_select_USERNAME_both
    # --------------------------------------------------------
    if data.startswith(QR_SELECT_PREFIX):
        payload = data[len(QR_SELECT_PREFIX) :]

        if payload.endswith("_both"):
            username = payload[:-5]
            port_choice = "both"
        elif "*" in payload:
            username, port_choice = payload.rsplit("*", 1)
            if not port_choice.isdigit():
                raise ValueError("Invalid QR port")
        else:
            username = payload
            port_choice = "both"

        config = load_xray_config()
        vless_inbounds = get_vless_inbounds(config)

        if port_choice == "both":
            ports = [
                int(inbound["port"])
                for inbound in vless_inbounds
                if inbound.get("port")
            ]
        else:
            ports = [int(port_choice)]

        for index, port in enumerate(ports):
            link = xray_get_link_for_port(username, port)

            if not link:
                continue

            # Never derive a temporary path from the username or use shared /tmp.
            # mkdtemp creates a private directory (0700), preventing path
            # substitution while qrencode opens the output file.
            qr_dir = tempfile.mkdtemp(prefix="zvertbot-qr-")
            qr_path = os.path.join(qr_dir, "qr.png")

            try:
                subprocess.run(
                    ["qrencode", "-o", qr_path, link],
                    check=True,
                )

                caption = f"🗺️ *QR-код для {escape_md(username)}*\\n"

                if index == 0:
                    caption += "📱 Оператор: MTS/Megafon/Tele2\\n"
                    caption += "🎯 Zver_VPS для своих c 💝"
                elif index == 1:
                    caption += "🐝 Оператор: Beeline\\n"
                    caption += "🎯 Zver_VPS для своих c 💘"
                else:
                    caption += f"📱 VLESS:{port}\\n"
                    caption += "🎯 Zver_VPS для своих c 💘"

                with open(qr_path, "rb") as photo:
                    bot.send_photo(
                        cid,
                        photo,
                        caption=caption,
                    )
            finally:
                shutil.rmtree(qr_dir, ignore_errors=True)

        return CallbackResponse()

    # --------------------------------------------------------
    # Единый QR callback
    # qr:proto:username
    # --------------------------------------------------------
    if data.startswith(QR_PREFIX):
        parts = data.split(":", 2)

        if len(parts) != 3:
            return CallbackResponse("❌ Некорректный QR callback")

        _, proto, username = parts

        if proto not in ("vless", "awg", "hysteria", "naiveproxy"):
            return CallbackResponse("❌ Неизвестный протокол")

        callback_response = CallbackResponse(f"📤 Отправляю для {username}")

        send_qr_or_conf(
            bot,
            cid,
            username,
            proto,
        )

        # VLESS: вместе с QR отправляем все ссылки и RU Rules.
        # При нескольких портах выбор QR остаётся без изменений.
        if proto == "vless":
            send_qr_or_conf(
                bot,
                cid,
                username,
                proto,
                config_only=True,
            )

            if os.path.isfile(RU_GEO_CONF):
                with open(RU_GEO_CONF, "rb") as f:
                    bot.send_document(
                        cid,
                        f,
                        caption=(
                            "📋 *Правила маршрутизации для 🚀 Shadowrocket*\n\n"
                            "💡 *Как применить:*\n"
                            "1️⃣ Скачайте файл 👆 на 📱 телефон\n"
                            "2️⃣ Откройте 🚀 Shadowrocket\n"
                            "3️⃣ Перейдите: ⚙️ *Маршрутизация* → *Настройка*\n"
                            "4️⃣ Откройте: 📂 *Настройка* → *Импортировать...*\n"
                            "5️⃣ Выберите этот файл (🟠 точка)\n\n"
                            "🎉 *Готово!*\n"
                            "🇷🇺 Ru-сайты идут напрямую,\n"
                            "🌐 остальной трафик — через туннель"
                        ),
                        parse_mode="Markdown",
                    )

        return callback_response

    # --------------------------------------------------------
    # Единый CONF callback
    # conf:proto:username
    # --------------------------------------------------------
    if data.startswith(CONF_PREFIX):
        parts = data.split(":", 2)

        if len(parts) != 3:
            return CallbackResponse("❌ Некорректный config callback")

        _, proto, username = parts

        if proto not in ("vless", "awg", "hysteria"):
            return CallbackResponse("❌ Неизвестный протокол")

        if proto == "vless" and "*" in username:
            username, selection = username.rsplit("*", 1)
            if selection == "all":
                send_qr_or_conf(
                    bot,
                    cid,
                    username,
                    proto,
                    config_only=True,
                    force_all=True,
                )
                return CallbackResponse(
                    f"📄 Отправляю все конфигурации для {username}"
                )
            if not selection.isdigit():
                return CallbackResponse("❌ Некорректный порт inbound")
            port = int(selection)
            link = xray_get_link_for_port(username, port)
            if not link:
                return CallbackResponse(
                    "❌ Для этого inbound конфигурация не найдена"
                )
            title = escape_md(vless_inbound_label(port))
            bot.send_message(
                cid,
                (
                    f"🔗 *Конфигурация для {escape_md(username)}*\n\n"
                    f"*{title}:*\n```{link}```"
                ),
                parse_mode="Markdown",
            )
            return CallbackResponse(f"📄 Отправлена конфигурация {port}")

        callback_response = CallbackResponse(f"📄 Отправляю конфиг для {username}")

        send_qr_or_conf(
            bot,
            cid,
            username,
            proto,
            config_only=(proto == "vless"),
        )

        # Для VLESS вместе с конфигурацией отправляем правила RU.
        if proto == "vless" and os.path.isfile(RU_GEO_CONF):
            with open(RU_GEO_CONF, "rb") as f:
                bot.send_document(
                    cid,
                    f,
                    caption=(
                        "📋 *Правила маршрутизации для 🚀 Shadowrocket*\n\n"
                        "💡 *Как применить:*\n"
                        "1️⃣ Скачайте файл 👆 на 📱 телефон\n"
                        "2️⃣ Откройте 🚀 Shadowrocket\n"
                        "3️⃣ Перейдите: ⚙️ *Маршрутизация* → *Настройка*\n"
                        "4️⃣ Откройте: 📂 *Настройка* → *Импортировать...*\n"
                        "5️⃣ Выберите этот файл (🟠 точка)\n\n"
                        "🎉 *Готово!*\n"
                        "🇷🇺 Ru-сайты идут напрямую,\n"
                        "🌐 остальной трафик — через туннель"
                    ),
                    parse_mode="Markdown",
                )

        return callback_response
    return False
