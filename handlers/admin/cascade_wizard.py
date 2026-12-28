"""Guided end-to-end VPN cascade setup for administrators."""

import functools
import hashlib
import html
from datetime import datetime, timezone
from uuid import uuid4

from telebot import types

from core.access import is_admin
from core.bot import bot as telegram_bot
from core.callback_response import CallbackResponse
from core.navigation import (
    CASCADE_WIZARD_CANCEL_CALLBACK,
    CASCADE_WIZARD_CLIENT_PREFIX,
    CASCADE_WIZARD_CONFIRM_CALLBACK,
    CASCADE_WIZARD_ENTRY_PREFIX,
    CASCADE_WIZARD_EXIT_ADD_CALLBACK,
    CASCADE_WIZARD_EXIT_PREFIX,
    CASCADE_WIZARD_SELECT_ALL_CALLBACK,
    CASCADE_WIZARD_SELECT_SPECIFIC_CALLBACK,
    CASCADE_WIZARD_SELECTION_DONE_CALLBACK,
)
from core.state import INPUT_REQUEST_MSGS
from services.cascade.config_builder import parse_vless_reality_link
from services.cascade.connection_check import check_cascade_connection
from services.cascade.connection_status import save_connection_check
from services.cascade.credentials import get_cascade_credentials
from services.cascade.location import get_cascade_node_flag
from services.cascade.models import validate_cascade_host
from services.cascade.recovery_journal import (
    begin_cascade_operation,
    complete_cascade_operation,
    load_pending_cascade_recovery,
    record_cascade_recovery_required,
)
from services.cascade.repository import (
    create_chain,
    create_node,
    delete_chain,
    delete_node,
    load_registry,
)
from services.cascade.wizard import apply_cascade_setup
from services.vpn_config_status import get_xray_status
from services.xray import config_manager
from services.xray.client_routing import (
    discover_vless_clients as discover_cascade_clients,
)
from utils.admin_drafts import admin_draft_lock, draft_owner_id
from utils.client_operation_lock import client_operation_lock
from utils.helpers import safe_delete
from utils.logger import logger
from utils.ttl_dict import TTLDict

CASCADE_WIZARD_DRAFTS = TTLDict(ttl=1800)


def _wizard_owner_matches(draft, cid, source):
    owner_id = draft.get("owner_id", cid)
    return owner_id == draft_owner_id(source, cid)


def _wizard_actor_is_admin(cid, source):
    if not is_admin(cid):
        return False
    actor_id = draft_owner_id(source, cid)
    if actor_id == cid:
        return True
    try:
        member = telegram_bot.get_chat_member(cid, actor_id)
    except Exception:
        logger.warning(
            "cascade.wizard.group_admin_check_failed | chat_id=%s | user_id=%s",
            cid,
            actor_id,
            exc_info=True,
        )
        return False
    return getattr(member, "status", None) in {"administrator", "creator"}


def _wizard_callback_state(func):
    @admin_draft_lock(lambda bot, cid, call, *_args, **_kwargs: cid)
    @functools.wraps(func)
    def wrapper(bot, cid, call, *args, **kwargs):
        if not _wizard_actor_is_admin(cid, call):
            return CallbackResponse("Недостаточно прав", show_alert=True)
        draft = CASCADE_WIZARD_DRAFTS.get(cid)
        if draft is None:
            prompt_id = INPUT_REQUEST_MSGS.get(cid)
            callback_message_id = getattr(
                getattr(call, "message", None), "message_id", None
            )
            if prompt_id is not None and prompt_id == callback_message_id:
                telegram_bot.clear_step_handler_by_chat_id(cid)
                INPUT_REQUEST_MSGS.pop(cid, None)
        if draft is not None and not _wizard_owner_matches(draft, cid, call):
            return CallbackResponse(
                "Этот мастер запущен другим администратором.",
                show_alert=True,
            )
        result = func(bot, cid, call, *args, **kwargs)
        current = CASCADE_WIZARD_DRAFTS.get(cid)
        if current is not None and _wizard_owner_matches(current, cid, call):
            CASCADE_WIZARD_DRAFTS[cid] = current
        return result

    return wrapper


def _wizard_message_state(func):
    @functools.wraps(func)
    def wrapper(message):
        cid = message.chat.id
        if not _wizard_actor_is_admin(cid, message):
            safe_delete(telegram_bot, cid, message.message_id)
            telegram_bot.send_message(
                cid, "Недостаточно прав для настройки VPN-каскада."
            )
            telegram_bot.register_next_step_handler_by_chat_id(cid, wrapped)
            return None
        draft = CASCADE_WIZARD_DRAFTS.get(cid)
        if draft is None:
            if cid in INPUT_REQUEST_MSGS:
                INPUT_REQUEST_MSGS.pop(cid, None)
                telegram_bot.send_message(
                    cid,
                    "⌛ Сессия мастера настройки каскада истекла. "
                    "Запустите мастер заново.",
                )
            return None
        if not _wizard_owner_matches(draft, cid, message):
            safe_delete(telegram_bot, cid, message.message_id)
            telegram_bot.send_message(
                cid,
                "Этот мастер запущен другим администратором. "
                "Его ввод защищён и не был изменён.",
            )
            telegram_bot.register_next_step_handler_by_chat_id(cid, wrapped)
            return None

        result = func(message)
        current = CASCADE_WIZARD_DRAFTS.get(cid)
        if current is not None and _wizard_owner_matches(current, cid, message):
            CASCADE_WIZARD_DRAFTS[cid] = current
        return result

    wrapped = admin_draft_lock(lambda message: message.chat.id)(wrapper)
    return wrapped


def _has_rollback_failure(error):
    """Detect failed rollback in wrapped service/transaction exceptions."""
    pending = [error]
    visited = set()
    markers = ("ошибки отката", "ошибки восстановления")

    while pending:
        current = pending.pop()
        if current is None or id(current) in visited:
            continue
        visited.add(id(current))
        if any(marker in str(current).casefold() for marker in markers):
            return True
        pending.extend((current.__cause__, current.__context__))

    return False


def _exception_chain_details(error):
    """Return unique messages from an exception and its wrapped causes."""
    pending = [error]
    visited = set()
    messages = []

    while pending:
        current = pending.pop(0)
        if current is None or id(current) in visited:
            continue
        visited.add(id(current))

        message = str(current).strip()
        if message and not any(message in existing for existing in messages):
            messages.append(message)

        if current.__cause__ is not None:
            pending.append(current.__cause__)
        if current.__context__ is not None:
            pending.append(current.__context__)

    return "\nCaused by: ".join(messages)


def _format_recovery_notice(record):
    if record.get("status") == "in_progress":
        failure_label = "операция была прервана до завершения"
    elif record.get("failure_type") == "rollback_failed":
        failure_label = "ошибка отката"
    else:
        failure_label = "ошибка очистки созданных записей"
    return (
        "🚨 <b>Требуется ручная проверка VPN-каскада</b>\n\n"
        f"Каскад: <code>{html.escape(record['chain_id'])}</code>\n"
        f"Причина: <b>{failure_label}</b>\n"
        f"Время: <code>{html.escape(record['created_at'])}</code>\n\n"
        "В журнале сохранены диагностические данные:\n"
        f"<pre>{html.escape(record['details'][:3000])}</pre>\n\n"
        "Изменения конфигурации Xray через бота заблокированы до ручной проверки. "
        "Проверьте config.json, состояние Xray, реестр каскадов и параметры "
        "подключения. Перед снятием блокировки закройте мастер кнопкой "
        "«Отменить настройку», остановите zvertbot.service и убедитесь, что "
        "бот не выполняет операцию. После проверки выполните на сервере от "
        "пользователя, под которым работает zvertbot.service:\n"
        "<code>python scripts/resolve_cascade_recovery.py</code>"
    )


def _resume_text_step(bot, cid, prompt, handler):
    sent = bot.send_message(
        cid,
        prompt,
        parse_mode="HTML",
        reply_markup=_cancel_keyboard(),
    )
    INPUT_REQUEST_MSGS[cid] = sent.message_id
    bot.register_next_step_handler_by_chat_id(cid, handler)


def _resume_wizard(bot, cid, call):
    """Возвращает администратора на сохранённый этап мастера."""
    draft = CASCADE_WIZARD_DRAFTS.get(cid)
    if not draft:
        return False

    if draft.get("rollback_failed") or draft.get("cleanup_failed"):
        keyboard = types.InlineKeyboardMarkup(row_width=2)
        keyboard.add(
            types.InlineKeyboardButton(
                "✖️ Закрыть мастер",
                callback_data=CASCADE_WIZARD_CANCEL_CALLBACK,
            )
        )

        if draft.get("rollback_failed"):
            warning = (
                "⚠️ <b>Требуется ручная проверка после ошибки отката.</b>\n\n"
                "Повторное применение каскада заблокировано. "
                "Проверьте резервную копию и состояние Xray. "
                "Черновик и диагностические данные сохранены."
            )
        else:
            details = draft.get("cleanup_errors") or []
            details_text = "\n".join(f"• {html.escape(str(item))}" for item in details)
            warning = (
                "⚠️ <b>Очистка новых записей завершилась не полностью.</b>\n\n"
                "Рабочая конфигурация Xray восстановлена, но в реестре "
                "могли остаться записи. Повторное применение заблокировано. "
                "Проверьте список каскадов вручную."
            )
            if details_text:
                warning += "\n\n" + details_text

        bot.send_message(
            cid,
            warning,
            parse_mode="HTML",
            reply_markup=keyboard,
        )
        return True

    stage = draft.get("stage")

    if stage == "entry_name":
        _resume_text_step(
            bot,
            cid,
            "🧭 <b>Шаг 1 из 5 · Входной сервер</b>\n\n"
            "Введите название входного сервера:",
            process_wizard_entry_name,
        )
        return True

    if stage == "entry_host":
        _resume_text_step(
            bot,
            cid,
            "Введите IP-адрес или доменное имя входного сервера "
            "(без порта и https://):",
            process_wizard_entry_host,
        )
        return True

    if stage == "entry_location":
        _resume_text_step(
            bot,
            cid,
            "Укажите локацию входного сервера:\n"
            "• Код страны: 🇷🇺 RU, 🇩🇪 DE, 🇫🇮 FI — "
            "флаг и название определятся автоматически.\n"
            "• Код и название: 🇷🇺 RU-Россия.\n"
            "• Можно указать произвольный текст.\n"
            "Если локация не нужна — отправьте дефис (-).",
            process_wizard_entry_location,
        )
        return True

    if stage == "exit_choice":
        _show_exit_choice(cid, bot=bot, call=call)
        return True

    if stage == "exit_name":
        _resume_text_step(
            bot,
            cid,
            "➕ <b>Новый выходной сервер</b>\n\n"
            "Шаг 1 из 2. Введите короткое название сервера:",
            process_wizard_exit_name,
        )
        return True

    if stage == "exit_location":
        _resume_text_step(
            bot,
            cid,
            "Шаг 2 из 2. Укажите локацию выходного сервера:\n\n"
            "• Код страны: 🇷🇺 RU, 🇩🇪 DE, 🇫🇮 FI — "
            "флаг и название определятся автоматически.\n"
            "• Код и название: 🇷🇺 RU-Россия.\n"
            "• Можно указать произвольный текст.\n"
            "Если локация не нужна — отправьте дефис (-).",
            process_wizard_exit_location,
        )
        return True

    if stage in {"vless_link", "client_select", "preview"}:
        connection = draft.get("connection")

        if connection:
            try:
                clients = discover_cascade_clients(config_manager.load_xray_config())
            except (ValueError, KeyError):
                clients = []

            if clients:
                draft["clients"] = clients
                valid_names = {client["name"] for client in clients}
                draft["selected_clients"] = (
                    set(draft.get("selected_clients", set())) & valid_names
                )
                draft["client_tokens"] = {}

                if stage == "preview" and draft["selected_clients"]:
                    _show_wizard_preview(bot, cid, call)
                else:
                    draft["stage"] = "client_select"
                    draft["client_specific"] = bool(draft.get("client_specific"))
                    _show_client_choice(
                        cid,
                        call,
                        specific=draft["client_specific"],
                    )
                return True

        # Подключение существует только в оперативном черновике.
        draft["stage"] = "vless_link"
        draft.pop("connection", None)
        _send_link_prompt(cid)
        return True

    return False


def _cancel_keyboard():
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        types.InlineKeyboardButton(
            "✖️ Отменить настройку", callback_data=CASCADE_WIZARD_CANCEL_CALLBACK
        )
    )
    return keyboard


def _edit(bot, cid, call, text, keyboard):
    bot.edit_message_text(
        text, cid, call.message.message_id, parse_mode="HTML", reply_markup=keyboard
    )


@_wizard_callback_state
def start_cascade_wizard(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)

    try:
        recovery = load_pending_cascade_recovery()
    except Exception as error:
        logger.critical(
            "cascade.recovery.journal_unreadable | error=%s",
            error,
            exc_info=True,
        )
        _edit(
            bot,
            cid,
            call,
            "🚨 <b>Журнал восстановления каскада недоступен</b>\n\n"
            "Для безопасности все изменения конфигурации Xray заблокированы. "
            "Проверьте файл data/vpn_cascade_recovery.json и логи бота.",
            _cancel_keyboard(),
        )
        return CallbackResponse(
            "Нельзя продолжить: состояние восстановления не удалось проверить.",
            show_alert=True,
        )

    if recovery is not None:
        _edit(
            bot,
            cid,
            call,
            _format_recovery_notice(recovery),
            _cancel_keyboard(),
        )
        return CallbackResponse()

    # Не допускаем вход в мастер до проверки установленного и настроенного Xray.
    xray_status = get_xray_status()
    if not xray_status.installed or not xray_status.working:
        _edit(
            bot,
            cid,
            call,
            "⚠️ <b>Xray не установлен</b>\n\n"
            "Для настройки VPN-каскада необходимо, чтобы на сервере был "
            "установлен и настроен Xray.\n\n"
            "Сначала установите Xray и создайте серверную конфигурацию, "
            "затем возвращайтесь к настройке VPN-каскада.",
            _cancel_keyboard(),
        )
        return CallbackResponse()

    try:
        xray_config = config_manager.load_xray_config()
        cascade_clients = discover_cascade_clients(xray_config)
    except Exception:
        cascade_clients = []

    if not cascade_clients:
        _edit(
            bot,
            cid,
            call,
            "⚠️ <b>Нет VPN-пользователей</b>\n\n"
            "На сервере пока нет ни одного созданного VPN-пользователя.\n\n"
            "VPN-каскад настраивается для существующих пользователей, "
            "поэтому сначала создайте хотя бы одного пользователя в "
            "разделе управления клиентами.\n\n"
            "После этого вы сможете вернуться к настройке VPN-каскада.",
            _cancel_keyboard(),
        )
        return CallbackResponse()

    if cid in CASCADE_WIZARD_DRAFTS:
        if _resume_wizard(bot, cid, call):
            return CallbackResponse()
    # Reopening the wizard must not destroy an unfinished draft.
    entries = [
        node
        for node in load_registry()["nodes"].values()
        if "entry" in node.get("roles", [])
    ]
    if not entries:
        bot.clear_step_handler_by_chat_id(cid)
        existing_draft = CASCADE_WIZARD_DRAFTS.get(cid, {})
        existing_draft.setdefault("owner_id", draft_owner_id(call, cid))
        if existing_draft.get("stage") not in {
            "entry_name",
            "entry_host",
            "entry_location",
        }:
            existing_draft = {
                "owner_id": draft_owner_id(call, cid),
                "stage": "entry_name",
            }
            CASCADE_WIZARD_DRAFTS[cid] = existing_draft
        _edit(
            bot,
            cid,
            call,
            "🧭 <b>Мастер настройки VPN-каскада</b>\n\n"
            "<b>Шаг 1 из 5 · Входной сервер</b>\n"
            "Укажите сервер, на котором принимаются подключения ваших "
            "VLESS-клиентов. Он будет входной точкой каскада.\n\n"
            "Введите название входного сервера:",
            _cancel_keyboard(),
        )
        INPUT_REQUEST_MSGS[cid] = call.message.message_id
        stage_handlers = {
            "entry_name": process_wizard_entry_name,
            "entry_host": process_wizard_entry_host,
            "entry_location": process_wizard_entry_location,
        }
        bot.register_next_step_handler(
            call.message, stage_handlers[existing_draft["stage"]]
        )
        return CallbackResponse()

    if len(entries) == 1:
        entry = entries[0]
        CASCADE_WIZARD_DRAFTS[cid] = {
            "owner_id": draft_owner_id(call, cid),
            "entry_node": entry,
            "new_exit": None,
            "new_entry": False,
            "entry_step_skipped": True,
            "stage": "exit_choice",
        }
        _show_exit_choice(cid, bot=bot, call=call)
        return CallbackResponse()

    keyboard = types.InlineKeyboardMarkup(row_width=2)
    entry_buttons = [
        types.InlineKeyboardButton(
            f"➜ {str(node['name'])[:48]}",
            callback_data=CASCADE_WIZARD_ENTRY_PREFIX + node["id"],
        )
        for node in sorted(entries, key=lambda item: item["name"].lower())
    ]
    if entry_buttons:
        keyboard.add(*entry_buttons)
    keyboard.add(
        types.InlineKeyboardButton(
            "✖️ Отменить", callback_data=CASCADE_WIZARD_CANCEL_CALLBACK
        )
    )
    _edit(
        bot,
        cid,
        call,
        "🧭 <b>Мастер настройки VPN-каскада</b>\n\n"
        "<b>Шаг 1 из 5 · Входной сервер</b>\n"
        "Выберите сервер, на котором сейчас принимаются подключения клиентов.\n\n"
        "До последнего подтверждения рабочая конфигурация Xray не изменяется.",
        keyboard,
    )
    return CallbackResponse()


@_wizard_message_state
def process_wizard_entry_name(message):
    cid = message.chat.id
    if not is_admin(cid):
        return
    safe_delete(telegram_bot, cid, message.message_id)
    draft = CASCADE_WIZARD_DRAFTS.get(cid)
    name = (message.text or "").strip()
    if not draft or draft.get("stage") != "entry_name":
        return
    if not name or len(name) > 64:
        sent = telegram_bot.send_message(
            cid,
            "❌ Название должно содержать от 1 до 64 символов. Введите ещё раз:",
            reply_markup=_cancel_keyboard(),
        )
        INPUT_REQUEST_MSGS[cid] = sent.message_id
        telegram_bot.register_next_step_handler_by_chat_id(
            cid, process_wizard_entry_name
        )
        return
    draft.update({"entry_name": name, "stage": "entry_host"})
    sent = telegram_bot.send_message(
        cid,
        f"✅ Название: <b>{html.escape(name)}</b>\n\n"
        "Введите IP-адрес или доменное имя входного сервера (без порта и https://):",
        parse_mode="HTML",
        reply_markup=_cancel_keyboard(),
    )
    INPUT_REQUEST_MSGS[cid] = sent.message_id
    telegram_bot.register_next_step_handler_by_chat_id(cid, process_wizard_entry_host)


@_wizard_message_state
def process_wizard_entry_host(message):
    cid = message.chat.id
    if not is_admin(cid):
        return
    safe_delete(telegram_bot, cid, message.message_id)
    draft = CASCADE_WIZARD_DRAFTS.get(cid)
    if not draft or draft.get("stage") != "entry_host":
        return
    try:
        host = validate_cascade_host((message.text or "").strip())
        if any(
            node.get("host", "").strip().lower() == host.lower()
            for node in load_registry()["nodes"].values()
        ):
            raise ValueError(
                "Сервер с таким адресом уже зарегистрирован. "
                "Запустите мастер и выберите его."
            )
    except ValueError as error:
        sent = telegram_bot.send_message(
            cid,
            f"❌ {html.escape(str(error))}\nВведите адрес ещё раз:",
            parse_mode="HTML",
            reply_markup=_cancel_keyboard(),
        )
        INPUT_REQUEST_MSGS[cid] = sent.message_id
        telegram_bot.register_next_step_handler_by_chat_id(
            cid, process_wizard_entry_host
        )
        return
    draft.update({"entry_host": host, "stage": "entry_location"})
    sent = telegram_bot.send_message(
        cid,
        f"✅ Адрес: <code>{html.escape(host)}</code>\n\n"
        "Укажите локацию входного сервера:\n"
        "• Код страны: 🇷🇺 RU, 🇩🇪 DE, 🇫🇮 FI — "
        "флаг и название определятся автоматически.\n"
        "• Код и название: 🇷🇺 RU-Россия.\n"
        "• Можно указать произвольный текст.\n"
        "Если локация не нужна — отправьте дефис (-).",
        parse_mode="HTML",
        reply_markup=_cancel_keyboard(),
    )
    INPUT_REQUEST_MSGS[cid] = sent.message_id
    telegram_bot.register_next_step_handler_by_chat_id(
        cid, process_wizard_entry_location
    )


@_wizard_message_state
def process_wizard_entry_location(message):
    cid = message.chat.id
    if not is_admin(cid):
        return
    safe_delete(telegram_bot, cid, message.message_id)
    draft = CASCADE_WIZARD_DRAFTS.get(cid)
    if not draft or draft.get("stage") != "entry_location":
        return

    location = (message.text or "").strip()
    if location == "-":
        location = ""

    entry = draft.get("entry_node")
    if not entry:
        entry = {
            "id": uuid4().hex[:12],
            "name": draft["entry_name"],
            "host": draft["entry_host"],
            "location": location,
            "roles": ["entry"],
            "ssh_port": 22,
            "ssh_user": "root",
            "xray_managed": False,
        }
        new_entry = True
    else:
        entry = dict(entry)
        new_entry = bool(draft.get("new_entry"))
        if new_entry:
            entry["location"] = location

    draft.clear()
    draft.update(
        {
            "entry_node": entry,
            "new_entry": new_entry,
            "entry_step_skipped": False,
            "new_exit": None,
            "stage": "exit_choice",
        }
    )
    INPUT_REQUEST_MSGS.pop(cid, None)
    telegram_bot.send_message(
        cid,
        f"✅ Входной сервер подготовлен: "
        f"<b>{html.escape(entry['name'])}</b>. "
        "Он будет зарегистрирован только после подтверждения настройки.",
        parse_mode="HTML",
    )
    _show_exit_choice(cid)



def _show_exit_choice(cid, bot=None, call=None):
    draft = CASCADE_WIZARD_DRAFTS[cid]
    entry = draft["entry_node"]
    exits = [
        node
        for node in load_registry()["nodes"].values()
        if "exit" in node.get("roles", []) and node["id"] != entry["id"]
    ]
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    buttons = []
    for node in sorted(exits, key=lambda item: item["name"].lower()):
        country_flag = get_cascade_node_flag(node)
        buttons.append(
            types.InlineKeyboardButton(
                f"{country_flag} {str(node['name'])[:48]}",
                callback_data=CASCADE_WIZARD_EXIT_PREFIX + node["id"],
            )
        )
    if buttons:
        keyboard.add(*buttons)
    keyboard.add(
        types.InlineKeyboardButton(
            "➕ Выходной сервер",
            callback_data=CASCADE_WIZARD_EXIT_ADD_CALLBACK,
        ),
        types.InlineKeyboardButton(
            "✖️ Отменить", callback_data=CASCADE_WIZARD_CANCEL_CALLBACK
        ),
    )
    message_text = (
        f"{get_cascade_node_flag(entry)} Входной сервер: "
        f"<b>{html.escape(str(entry['name']))}</b>\n"
        + (
            "\nℹ️ Входной сервер уже зарегистрирован — поэтому первый этап "
            "пропущен. Если вам нужен другой входной сервер, добавьте его "
            "в раздел «Серверы».\n"
            if draft.get("entry_step_skipped")
            else ""
        )
        + "\n<b>Шаг 2 из 5 · Выходной сервер</b>\n"
        "Выберите сервер или добавьте новый."
    )
    target = bot or telegram_bot
    if call:
        _edit(target, cid, call, message_text, keyboard)
    else:
        target.send_message(cid, message_text, parse_mode="HTML", reply_markup=keyboard)


@_wizard_callback_state
def handle_wizard_entry(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    node_id = data.removeprefix(CASCADE_WIZARD_ENTRY_PREFIX)
    entry = load_registry()["nodes"].get(node_id)
    if not entry or "entry" not in entry.get("roles", []):
        return CallbackResponse(
            "Входной сервер не найден или не имеет нужной роли", show_alert=True
        )
    CASCADE_WIZARD_DRAFTS[cid] = {
        "owner_id": draft_owner_id(call, cid),
        "entry_node": entry,
        "new_exit": None,
        "new_entry": False,
        "entry_step_skipped": False,
        "stage": "exit_choice",
    }
    _show_exit_choice(cid, bot=bot, call=call)
    return CallbackResponse()


@_wizard_callback_state
def handle_wizard_exit(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    draft = CASCADE_WIZARD_DRAFTS.get(cid)
    if not draft:
        return CallbackResponse(
            "Сессия мастера не найдена. Запустите мастер заново.", show_alert=True
        )
    node_id = data.removeprefix(CASCADE_WIZARD_EXIT_PREFIX)
    node = load_registry()["nodes"].get(node_id)
    if (
        not node
        or "exit" not in node.get("roles", [])
        or node_id == draft["entry_node"]["id"]
    ):
        return CallbackResponse(
            "Выходной сервер не найден или выбран неверно", show_alert=True
        )
    draft["exit_node"] = node
    draft["stage"] = "vless_link"
    matching_chains = [
        chain
        for chain in load_registry()["chains"].values()
        if chain.get("node_ids") == [draft["entry_node"]["id"], node_id]
    ]
    if len(matching_chains) > 1:
        return CallbackResponse(
            "Для этой пары серверов найдено несколько каскадов. "
            "Сначала устраните дубликаты в управлении каскадами.",
            show_alert=True,
        )
    if matching_chains:
        chain = matching_chains[0]
        connection = get_cascade_credentials(chain["id"])
        if connection:
            return _prepare_existing_chain(bot, cid, call, draft, chain, connection)
        draft.update({"chain_id": chain["id"], "existing_chain": True})
    draft["stage"] = "vless_link"
    return _request_vless_link(bot, cid, call)


def _prepare_existing_chain(bot, cid, call, draft, chain, connection):
    status_message = bot.send_message(
        cid,
        "⏳ Найден существующий каскад. Проверяю сохранённые параметры подключения.",
    )
    try:
        result = check_cascade_connection(connection, chain["id"])
    except Exception:
        return CallbackResponse(
            "Не удалось проверить сохранённое подключение. "
            "Проверьте доступность выходного сервера и повторите попытку. "
            "Сохранённые параметры подключения не изменены.",
            show_alert=True,
        )
    finally:
        safe_delete(bot, cid, status_message.message_id)
    if not result.get("success"):
        draft.update({"chain_id": chain["id"], "existing_chain": True})
        return _request_vless_link(bot, cid, call)
    try:
        clients = discover_cascade_clients(config_manager.load_xray_config())
    except ValueError as error:
        return CallbackResponse(
            f"Не удалось безопасно получить список VLESS-клиентов: {error}",
            show_alert=True,
        )
    if not clients:
        return CallbackResponse(
            "В конфигурации Xray не найдено VLESS-клиентов", show_alert=True
        )
    draft.update(
        {
            "chain_id": chain["id"],
            "existing_chain": True,
            "connection": connection,
            "clients": clients,
            "selected_clients": set(),
            "client_tokens": {},
            "client_specific": False,
            "stage": "client_select",
        }
    )
    _show_client_choice(cid)
    return CallbackResponse("Существующий каскад найден и проверен")


@_wizard_callback_state
def start_add_wizard_exit(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    if cid not in CASCADE_WIZARD_DRAFTS:
        return CallbackResponse(
            "Сессия мастера не найдена. Запустите мастер заново.", show_alert=True
        )
    telegram_bot.clear_step_handler_by_chat_id(cid)
    draft = CASCADE_WIZARD_DRAFTS[cid]
    draft["stage"] = "exit_name"
    _edit(
        bot,
        cid,
        call,
        "➕ <b>Новый выходной сервер</b>\n\n"
        "Шаг 1 из 2. Введите короткое название сервера:",
        _cancel_keyboard(),
    )
    INPUT_REQUEST_MSGS[cid] = call.message.message_id
    bot.register_next_step_handler(call.message, process_wizard_exit_name)
    return CallbackResponse()


@_wizard_message_state
def process_wizard_exit_name(message):
    cid = message.chat.id
    if not is_admin(cid):
        return
    safe_delete(telegram_bot, cid, message.message_id)
    name = (message.text or "").strip()
    if not name or len(name) > 64:
        telegram_bot.send_message(
            cid,
            "❌ Название должно содержать от 1 до 64 символов. Введите ещё раз:",
            reply_markup=_cancel_keyboard(),
        )
        telegram_bot.register_next_step_handler_by_chat_id(
            cid, process_wizard_exit_name
        )
        return
    draft = CASCADE_WIZARD_DRAFTS.get(cid)
    if not draft:
        return
    draft["new_exit"] = {"name": name}
    draft["stage"] = "exit_location"
    sent = telegram_bot.send_message(
        cid,
        f"✅ Название: <b>{html.escape(name)}</b>\n\n"
        "Шаг 2 из 2. Укажите локацию выходного сервера:\n\n"
        "• Код страны: 🇷🇺 RU, 🇩🇪 DE, 🇫🇮 FI — "
        "флаг и название определятся автоматически.\n"
        "• Код и название: 🇷🇺 RU-Россия.\n"
        "• Можно указать произвольный текст.\n"
        "Если локация не нужна — отправьте дефис (-).",
        parse_mode="HTML",
        reply_markup=_cancel_keyboard(),
    )
    INPUT_REQUEST_MSGS[cid] = sent.message_id
    telegram_bot.register_next_step_handler_by_chat_id(
        cid, process_wizard_exit_location
    )


@_wizard_message_state
def process_wizard_exit_location(message):
    cid = message.chat.id
    if not is_admin(cid):
        return
    safe_delete(telegram_bot, cid, message.message_id)
    draft = CASCADE_WIZARD_DRAFTS.get(cid)
    if not draft or not draft.get("new_exit"):
        return
    location = (message.text or "").strip()
    draft["new_exit"]["location"] = "" if location == "-" else location
    draft["exit_node"] = {
        **draft["new_exit"],
        "id": uuid4().hex[:12],
        "roles": ["exit"],
        "ssh_port": 22,
        "ssh_user": "root",
        "xray_managed": False,
    }
    draft["stage"] = "vless_link"
    _send_link_prompt(cid)


def _request_vless_link(bot, cid, call):
    draft = CASCADE_WIZARD_DRAFTS.get(cid)
    if draft:
        draft["stage"] = "vless_link"
    _edit(
        bot,
        cid,
        call,
        "🔑 <b>Параметры выходного подключения</b>\n\n"
        "<b>Шаг 3 из 5</b>\n"
        "Отправьте VLESS Reality-ссылку выходного сервера. Бот проверит её параметры, "
        "сверит адрес с выбранным сервером и проверит реальный "
        "проход HTTPS-трафика.\n\n"
        "Ссылка будет удалена из чата после получения.",
        _cancel_keyboard(),
    )
    INPUT_REQUEST_MSGS[cid] = call.message.message_id
    bot.register_next_step_handler(call.message, process_wizard_vless_link)
    return CallbackResponse()


def _send_link_prompt(cid):
    sent = telegram_bot.send_message(
        cid,
        "🔑 <b>Параметры выходного подключения</b>\n\n"
        "<b>Шаг 3 из 5</b>\n"
        "Отправьте VLESS Reality-ссылку выходного сервера. Бот проверит её параметры, "
        "сверит адрес и проверит реальный проход HTTPS-трафика.\n\n"
        "Ссылка будет удалена из чата после получения.",
        parse_mode="HTML",
        reply_markup=_cancel_keyboard(),
    )
    INPUT_REQUEST_MSGS[cid] = sent.message_id
    telegram_bot.register_next_step_handler_by_chat_id(cid, process_wizard_vless_link)


@_wizard_message_state
def process_wizard_vless_link(message):
    cid = message.chat.id
    if not is_admin(cid):
        cancel_cascade_wizard_state(cid)
        return

    safe_delete(telegram_bot, cid, message.message_id)
    draft = CASCADE_WIZARD_DRAFTS.get(cid)
    if not draft or not draft.get("exit_node"):
        telegram_bot.send_message(
            cid, "❌ Сессия мастера не найдена. Запустите настройку заново."
        )
        return

    link = (message.text or "").strip()
    if link.lower() == "/cancel":
        failure_type = cancel_cascade_wizard_state(cid)
        if failure_type == "rollback":
            message_text = (
                "⚠️ Мастер закрыт после ошибки отката. "
                "Проверьте резервную копию и состояние Xray вручную."
            )
        elif failure_type == "cleanup":
            message_text = (
                "⚠️ Мастер закрыт, но очистка новых записей завершилась "
                "не полностью. Проверьте список каскадов вручную."
            )
        else:
            message_text = "Настройка каскада отменена."
        telegram_bot.send_message(cid, message_text)
        return

    try:
        connection = parse_vless_reality_link(link)
        actual = connection["address"].strip().rstrip(".").lower()
        if not actual:
            raise ValueError("В VLESS-ссылке отсутствует адрес выходного сервера")
        if draft.get("new_exit"):
            # Для нового сервера адрес берём из ссылки — не просим вводить его дважды.
            draft["exit_node"]["host"] = actual
            draft["new_exit"]["host"] = actual
            if any(
                node.get("host", "").strip().lower() == actual
                for node in load_registry()["nodes"].values()
            ):
                raise ValueError(
                    "Сервер с таким адресом уже зарегистрирован — отмените добавление "
                    "и выберите его из списка"
                )
        else:
            expected = draft["exit_node"].get("host", "").strip().rstrip(".").lower()
            if expected != actual:
                raise ValueError(
                    "Адрес в VLESS-ссылке не совпадает с выбранным выходным сервером"
                )

        chain_id = draft.get("chain_id") or uuid4().hex
        status_message = telegram_bot.send_message(
            cid,
            "⏳ Проверяю VLESS Reality и прохождение HTTPS-трафика. "
            "Рабочая конфигурация пока не меняется.",
        )
        try:
            result = check_cascade_connection(connection, chain_id)
        finally:
            safe_delete(telegram_bot, cid, status_message.message_id)

        if not result.get("success"):
            raise ValueError(
                str(result.get("message") or "Проверка соединения не пройдена")
            )
    except ValueError as error:
        sent = telegram_bot.send_message(
            cid,
            f"❌ <b>Проверка не пройдена</b>\n\n"
            f"{html.escape(str(error))}\n\n"
            "Отправьте ссылку ещё раз или отмените настройку.",
            parse_mode="HTML",
            reply_markup=_cancel_keyboard(),
        )
        INPUT_REQUEST_MSGS[cid] = sent.message_id
        telegram_bot.register_next_step_handler_by_chat_id(
            cid, process_wizard_vless_link
        )
        return
    except Exception as error:
        sent = telegram_bot.send_message(
            cid,
            f"❌ Не удалось проверить подключение "
            f"({html.escape(type(error).__name__)}). "
            "Отправьте ссылку ещё раз или отмените настройку.",
            parse_mode="HTML",
            reply_markup=_cancel_keyboard(),
        )
        INPUT_REQUEST_MSGS[cid] = sent.message_id
        telegram_bot.register_next_step_handler_by_chat_id(
            cid, process_wizard_vless_link
        )
        return

    try:
        clients = discover_cascade_clients(config_manager.load_xray_config())
    except ValueError as error:
        INPUT_REQUEST_MSGS.pop(cid, None)
        telegram_bot.send_message(
            cid,
            "❌ Не удалось безопасно получить список VLESS-клиентов: "
            f"{html.escape(str(error))}. Исправьте конфигурацию "
            "и запустите мастер заново.",
            parse_mode="HTML",
            reply_markup=_cancel_keyboard(),
        )
        return

    if not clients:
        INPUT_REQUEST_MSGS.pop(cid, None)
        telegram_bot.send_message(
            cid,
            "❌ В конфигурации Xray не найдено VLESS-клиентов. "
            "Создайте хотя бы одного клиента и запустите мастер заново.",
            reply_markup=_cancel_keyboard(),
        )
        return

    draft.update(
        {
            "chain_id": chain_id,
            "connection": connection,
            "connection_updated": True,
            "clients": clients,
            "selected_clients": set(),
            "client_tokens": {},
            "client_specific": False,
            "stage": "client_select",
        }
    )
    _show_client_choice(cid)


def _client_keyboard(cid, specific=False):
    draft = CASCADE_WIZARD_DRAFTS[cid]
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    if not specific:
        keyboard.add(
            types.InlineKeyboardButton(
                "👥 Все клиенты", callback_data=CASCADE_WIZARD_SELECT_ALL_CALLBACK
            ),
            types.InlineKeyboardButton(
                "👤 Выбрать клиентов",
                callback_data=CASCADE_WIZARD_SELECT_SPECIFIC_CALLBACK,
            ),
        )
    else:
        tokens = {}
        client_buttons = []
        for client in draft["clients"]:
            name = client["name"]
            token = hashlib.sha256(name.encode("utf-8")).hexdigest()[:12]
            tokens[token] = name
            mark = "☑️" if name in draft["selected_clients"] else "⬜"
            client_buttons.append(
                types.InlineKeyboardButton(
                    f"{mark} {name[:42]}",
                    callback_data=CASCADE_WIZARD_CLIENT_PREFIX + token,
                )
            )
        draft["client_tokens"] = tokens
        if client_buttons:
            keyboard.add(*client_buttons)
        keyboard.add(
            types.InlineKeyboardButton(
                "➡️ Продолжить", callback_data=CASCADE_WIZARD_SELECTION_DONE_CALLBACK
            ),
            types.InlineKeyboardButton(
                "✖️ Отменить", callback_data=CASCADE_WIZARD_CANCEL_CALLBACK
            ),
        )
        return keyboard

    keyboard.add(
        types.InlineKeyboardButton(
            "✖️ Отменить", callback_data=CASCADE_WIZARD_CANCEL_CALLBACK
        )
    )
    return keyboard


def _show_client_choice(cid, call=None, specific=False):
    draft = CASCADE_WIZARD_DRAFTS[cid]
    text = (
        "👥 <b>Шаг 4 из 5 · Клиенты</b>\n\n"
        "Проверка подключения пройдена. Найдено клиентов: "
        f"<b>{len(draft['clients'])}</b>.\n"
        "Выберите, чей трафик направить через выходной сервер. "
        "Остальные клиенты продолжат работать по текущим правилам."
    )
    keyboard = _client_keyboard(cid, specific=specific)
    if call:
        _edit(telegram_bot, cid, call, text, keyboard)
    else:
        prompt_id = INPUT_REQUEST_MSGS.pop(cid, None)
        if prompt_id:
            telegram_bot.edit_message_text(
                text, cid, prompt_id, parse_mode="HTML", reply_markup=keyboard
            )
        else:
            telegram_bot.send_message(
                cid, text, parse_mode="HTML", reply_markup=keyboard
            )


@_wizard_callback_state
def handle_wizard_select_all(bot, cid, call, data):
    if not is_admin(cid) or cid not in CASCADE_WIZARD_DRAFTS:
        return CallbackResponse("Сессия мастера не найдена", show_alert=True)
    draft = CASCADE_WIZARD_DRAFTS[cid]
    draft["selected_clients"] = {client["name"] for client in draft["clients"]}
    draft["stage"] = "preview"
    return _show_wizard_preview(bot, cid, call)


@_wizard_callback_state
def handle_wizard_select_specific(bot, cid, call, data):
    if not is_admin(cid) or cid not in CASCADE_WIZARD_DRAFTS:
        return CallbackResponse("Сессия мастера не найдена", show_alert=True)
    draft = CASCADE_WIZARD_DRAFTS[cid]
    draft["stage"] = "client_select"
    draft["client_specific"] = True
    _show_client_choice(cid, call, specific=True)
    return CallbackResponse()


@_wizard_callback_state
def handle_wizard_toggle_client(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    draft = CASCADE_WIZARD_DRAFTS.get(cid)
    token = data.removeprefix(CASCADE_WIZARD_CLIENT_PREFIX)
    name = draft.get("client_tokens", {}).get(token) if draft else None
    if not name:
        return CallbackResponse("Клиент не найден в текущем выборе", show_alert=True)
    selected = draft["selected_clients"]
    if name in selected:
        selected.remove(name)
    else:
        selected.add(name)
    draft["stage"] = "client_select"
    draft["client_specific"] = True
    _show_client_choice(cid, call, specific=True)
    return CallbackResponse()


@_wizard_callback_state
def handle_wizard_selection_done(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    draft = CASCADE_WIZARD_DRAFTS.get(cid)
    if not draft or not draft.get("selected_clients"):
        return CallbackResponse("Выберите хотя бы одного клиента", show_alert=True)
    draft["stage"] = "preview"
    return _show_wizard_preview(bot, cid, call)


def _show_wizard_preview(bot, cid, call):
    draft = CASCADE_WIZARD_DRAFTS[cid]
    draft["stage"] = "preview"
    entry, exit_node = draft["entry_node"], draft["exit_node"]
    names = sorted(draft["selected_clients"], key=str.lower)
    clients_text = "\n".join(f"• {html.escape(name)}" for name in names)
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        types.InlineKeyboardButton(
            "✅ Подтвердить и применить", callback_data=CASCADE_WIZARD_CONFIRM_CALLBACK
        ),
        types.InlineKeyboardButton(
            "✖️ Отменить", callback_data=CASCADE_WIZARD_CANCEL_CALLBACK
        ),
    )
    _edit(
        bot,
        cid,
        call,
        "🧾 <b>Шаг 5 из 5 · Проверка и подтверждение</b>\n\n"
        f"➜ Вход: <b>{html.escape(entry['name'])}</b>\n"
        f"➜ Выход: <b>{html.escape(exit_node['name'])}</b>\n"
        f"🌐 Адрес: <code>{html.escape(exit_node['host'])}</code>\n"
        "🔐 VLESS Reality: <b>проверено</b>\n"
        "📡 HTTPS-трафик: <b>проверен</b>\n\n"
        f"👥 <b>Через каскад пойдут {len(names)} клиентов:</b>\n{clients_text}\n\n"
        "После подтверждения бот добавит подключение и настроит маршруты "
        "выбранных клиентов, проверит конфигурацию и перезапустит Xray. "
        "При ошибке бот попытается восстановить исходную конфигурацию.",
        keyboard,
    )
    return CallbackResponse()


@_wizard_callback_state
@client_operation_lock
def handle_wizard_confirm(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)

    try:
        recovery = load_pending_cascade_recovery()
    except Exception as error:
        logger.critical(
            "cascade.recovery.journal_unreadable | error=%s",
            error,
            exc_info=True,
        )
        return CallbackResponse(
            "Изменения заблокированы: журнал восстановления каскада "
            "не удалось проверить.",
            show_alert=True,
        )
    if recovery is not None:
        return CallbackResponse(
            "Изменения Xray заблокированы до ручной проверки каскада "
            f"{recovery['chain_id']}.",
            show_alert=True,
        )

    draft = CASCADE_WIZARD_DRAFTS.get(cid)
    if draft and draft.get("rollback_failed"):
        return CallbackResponse(
            "Повторное применение заблокировано: сначала проверьте "
            "резервную копию и состояние Xray после ошибки отката.",
            show_alert=True,
        )

    if draft and draft.get("cleanup_failed"):
        return CallbackResponse(
            "Повторное применение заблокировано: при очистке не удалось "
            "удалить все созданные записи. Сначала проверьте реестр "
            "каскада вручную.",
            show_alert=True,
        )

    if not draft or not draft.get("chain_id") or not draft.get("selected_clients"):
        return CallbackResponse(
            "Данные мастера неполные. Запустите настройку заново.", show_alert=True
        )

    if draft.get("applying"):
        return CallbackResponse(
            "Применение уже выполняется. Дождитесь результата.",
            show_alert=True,
        )

    draft["applying"] = True

    created_nodes = []
    created_chain = False
    operation_record = None

    try:
        _edit(
            bot,
            cid,
            call,
            "⏳ <b>Применяю каскад</b>\n\n"
            "Повторно проверяю подключение, регистрирую новые ресурсы "
            "и применяю конфигурацию Xray. При ошибке будет выполнен откат.",
            types.InlineKeyboardMarkup(row_width=2),
        )
        chain_id = draft["chain_id"]
        entry = draft["entry_node"]
        exit_node = draft["exit_node"]
        expected_node_ids = [entry["id"], exit_node["id"]]

        # Повторная проверка до изменения постоянных данных.
        check_result = check_cascade_connection(draft["connection"], chain_id)
        if not check_result.get("success"):
            raise RuntimeError(
                str(
                    check_result.get("message")
                    or "Повторная проверка VLESS Reality не пройдена"
                )
            )

        # Проверяем актуальный реестр непосредственно перед созданием.
        registry = load_registry()
        registered_nodes = registry["nodes"]
        registered_chains = registry["chains"]

        operation_record = begin_cascade_operation(
            chain_id,
            (
                f"Настройка каскада {chain_id}: "
                f"{entry.get('name', entry['id'])} -> "
                f"{exit_node.get('name', exit_node['id'])}; "
                "клиенты: "
                + ", ".join(sorted(draft["selected_clients"], key=str.lower))
            ),
        )

        if draft.get("new_entry"):
            if entry["id"] in registered_nodes:
                raise ValueError(
                    "ID нового входного сервера уже занят. Запустите мастер заново."
                )
            create_node(entry)
            created_nodes.append(entry["id"])
        else:
            registered = registered_nodes.get(entry["id"])
            if (
                not registered
                or registered.get("host", "").strip().lower()
                != entry.get("host", "").strip().lower()
                or registered.get("name") != entry.get("name")
                or "entry" not in registered.get("roles", [])
            ):
                raise ValueError(
                    "Входной сервер изменился или отсутствует в реестре. "
                    "Запустите мастер заново."
                )

        if draft.get("new_exit"):
            if exit_node["id"] in registered_nodes:
                raise ValueError(
                    "ID нового выходного сервера уже занят. Запустите мастер заново."
                )
            create_node(exit_node)
            created_nodes.append(exit_node["id"])
        else:
            registered = registered_nodes.get(exit_node["id"])
            if (
                not registered
                or registered.get("host", "").strip().lower()
                != exit_node.get("host", "").strip().lower()
                or registered.get("name") != exit_node.get("name")
                or "exit" not in registered.get("roles", [])
            ):
                raise ValueError(
                    "Выходной сервер изменился или отсутствует в реестре. "
                    "Запустите мастер заново."
                )

        existing_chain = bool(draft.get("existing_chain"))
        registered_chain = registered_chains.get(chain_id)

        if existing_chain:
            if (
                not registered_chain
                or registered_chain.get("node_ids") != expected_node_ids
            ):
                raise ValueError(
                    "Состав существующего каскада изменился. Применение остановлено."
                )
        else:
            if registered_chain:
                raise ValueError("ID нового каскада уже занят другой конфигурацией.")

            create_chain(
                {
                    "id": chain_id,
                    "name": f"{entry['name']} → {exit_node['name']}"[:64],
                    "node_ids": expected_node_ids,
                }
            )
            created_chain = True

        # Xray меняется только после успешных проверок и регистрации.
        result = apply_cascade_setup(
            chain_id,
            draft["connection"],
            sorted(draft["selected_clients"], key=str.lower),
            expected_node_ids=expected_node_ids,
            recovery_operation_id=operation_record["operation_id"],
        )

    except Exception as error:
        rollback_failed = _has_rollback_failure(error)

        # При неудачном откате ничего не удаляем:
        # ресурсы нужны для диагностики фактического состояния.
        cleanup_errors = []

        if not rollback_failed:
            chain_cleanup_failed = False

            if created_chain:
                try:
                    delete_chain(draft["chain_id"])
                except Exception as cleanup_error:
                    chain_cleanup_failed = True
                    cleanup_errors.append(
                        "каскад "
                        f"{draft['chain_id']}: "
                        f"{type(cleanup_error).__name__}: {cleanup_error}"
                    )

            # Не удаляем серверы, если не удалось удалить созданную каскад:
            # они могут оставаться связанными с ней.
            if not chain_cleanup_failed:
                for node_id in reversed(created_nodes):
                    try:
                        delete_node(node_id)
                    except Exception as cleanup_error:
                        cleanup_errors.append(
                            "сервер "
                            f"{node_id}: "
                            f"{type(cleanup_error).__name__}: {cleanup_error}"
                        )
            elif created_nodes:
                cleanup_errors.append(
                    "серверы оставлены, поскольку не удалось удалить "
                    "ссылающуюся на них новую каскад: " + ", ".join(created_nodes)
                )

        draft["applying"] = False

        if rollback_failed:
            draft["rollback_failed"] = True

        if cleanup_errors:
            draft["cleanup_failed"] = True
            draft["cleanup_errors"] = cleanup_errors

        journal_error = None
        if rollback_failed or cleanup_errors:
            failure_type = (
                "rollback_failed" if rollback_failed else "cleanup_failed"
            )
            details = _exception_chain_details(error)
            if cleanup_errors:
                details += "\n" + "\n".join(cleanup_errors)
            try:
                record_cascade_recovery_required(
                    draft["chain_id"],
                    failure_type,
                    details,
                    operation_id=(
                        operation_record["operation_id"] if operation_record else None
                    ),
                )
            except Exception as persistence_error:
                journal_error = persistence_error
                draft["recovery_journal_failed"] = True
                logger.critical(
                    "cascade.recovery.journal_write_failed | chain_id=%s | error=%s",
                    draft.get("chain_id"),
                    persistence_error,
                    exc_info=True,
                )

        if (
            operation_record is not None
            and not rollback_failed
            and not cleanup_errors
        ):
            try:
                complete_cascade_operation(
                    operation_record["operation_id"], draft["chain_id"]
                )
            except Exception as persistence_error:
                journal_error = persistence_error
                draft["recovery_journal_failed"] = True
                logger.critical(
                    "cascade.recovery.journal_complete_failed | chain_id=%s | error=%s",
                    draft.get("chain_id"),
                    persistence_error,
                    exc_info=True,
                )

        keyboard = types.InlineKeyboardMarkup(row_width=2)
        if not rollback_failed and not cleanup_errors and journal_error is None:
            keyboard.add(
                types.InlineKeyboardButton(
                    "🔁 Повторить применение",
                    callback_data=CASCADE_WIZARD_CONFIRM_CALLBACK,
                )
            )
        keyboard.add(
            types.InlineKeyboardButton(
                "✖️ Отменить мастер",
                callback_data=CASCADE_WIZARD_CANCEL_CALLBACK,
            )
        )

        if rollback_failed:
            recovery_note = (
                "⚠️ Восстановление завершилось с ошибками. Созданные записи "
                "сохранены для диагностики. Проверьте резервную копию, "
                "реестр, параметры подключения и состояние Xray вручную. "
                "Повторное применение заблокировано."
            )
        elif cleanup_errors:
            cleanup_details = "\n".join(
                f"• {html.escape(item)}" for item in cleanup_errors
            )
            recovery_note = (
                "⚠️ Рабочая конфигурация Xray восстановлена, "
                "но очистка новых записей завершилась не полностью. "
                "Оставшиеся записи сохранены для диагностики. "
                "Повторное применение заблокировано.\n" + cleanup_details
            )
        else:
            recovery_note = (
                "Рабочая конфигурация восстановлена. Новые записи, "
                "созданные этим подтверждением, удалены. "
                "Существующие ресурсы не затронуты."
            )

        if journal_error is not None:
            recovery_note += (
                "\n\n🚨 <b>КРИТИЧНО: не удалось записать журнал блокировки.</b> "
                "Не перезапускайте бота до ручной проверки Xray и реестра. "
                f"Ошибка записи: {html.escape(str(journal_error))}"
            )
        elif rollback_failed or cleanup_errors:
            recovery_note += (
                "\n\nДолговременная блокировка записана. Все изменения "
                "конфигурации Xray через бота заблокированы до ручной проверки."
            )

        _edit(
            bot,
            cid,
            call,
            "❌ <b>Каскад не применён</b>\n\n"
            f"{html.escape(_exception_chain_details(error)[:2500])}\n\n{recovery_note}",
            keyboard,
        )
        return CallbackResponse("Применение не выполнено", show_alert=True)

    # Credentials are committed atomically with Xray by apply_cascade_setup().
    metadata_warnings = []

    try:
        save_connection_check(
            chain_id,
            {
                "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "success": True,
                "message": str(
                    check_result.get("message", "HTTPS-трафик успешно проверен")
                ),
            },
        )
    except Exception as error:
        metadata_warnings.append(
            "⚠️ Не удалось сохранить результат проверки: "
            f"{html.escape(type(error).__name__)}."
        )

    try:
        complete_cascade_operation(
            operation_record["operation_id"], draft["chain_id"]
        )
    except Exception as persistence_error:
        metadata_warnings.append(
            "🚨 Журнал незавершённой операции не удалось закрыть. "
            "Изменения Xray заблокированы до ручной проверки; "
            "проверьте data/vpn_cascade_recovery.json и выполните "
            "scripts/resolve_cascade_recovery.py."
        )
        logger.critical(
            "cascade.recovery.journal_complete_failed | chain_id=%s | error=%s",
            draft.get("chain_id"),
            persistence_error,
            exc_info=True,
        )

    names = ", ".join(
        html.escape(name) for name in sorted(draft["selected_clients"], key=str.lower)
    )
    backup = html.escape(str(result["backup"]))
    entry_name = html.escape(draft["entry_node"]["name"])
    exit_name = html.escape(draft["exit_node"]["name"])

    CASCADE_WIZARD_DRAFTS.pop(cid, None)
    INPUT_REQUEST_MSGS.pop(cid, None)

    warning_text = "\n\n" + "\n".join(metadata_warnings) if metadata_warnings else ""

    _edit(
        bot,
        cid,
        call,
        "✅ <b>VPN-каскад настроен и включён</b>\n\n"
        f"➜ {entry_name} → ➜ {exit_name}\n"
        f"👥 Клиенты: {names}\n"
        f"💾 Резервная копия: <code>{backup}</code>\n\n"
        "Xray работает, выбранные клиенты подключены к каскаду." + warning_text,
        _success_keyboard(),
    )
    return CallbackResponse("Каскад настроен и включён")


def _success_keyboard():
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        types.InlineKeyboardButton(
            "📊 Статус", callback_data="cascade:status"
        ),
        types.InlineKeyboardButton("⬅️ Назад", callback_data="nav:cascade"),
    )
    return keyboard


def cancel_cascade_wizard_state(cid):
    draft = CASCADE_WIZARD_DRAFTS.pop(cid, None)
    telegram_bot.clear_step_handler_by_chat_id(cid)
    INPUT_REQUEST_MSGS.pop(cid, None)

    if draft and draft.get("rollback_failed"):
        return "rollback"
    if draft and draft.get("cleanup_failed"):
        return "cleanup"
    return None


@_wizard_callback_state
@client_operation_lock(allow_pending_delete=True)
def cancel_cascade_wizard(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    draft = CASCADE_WIZARD_DRAFTS.get(cid)
    if draft is None:
        return CallbackResponse(
            "Мастер уже завершён или неактивен.",
            show_alert=True,
        )
    if draft.get("applying"):
        return CallbackResponse(
            "Каскад сейчас применяется. Дождитесь завершения операции.",
            show_alert=True,
        )
    failure_type = cancel_cascade_wizard_state(cid)
    if failure_type is None:
        # Мастер запускается из главного меню каскада, а не из экрана состояния.
        from ui.keyboards import cascade_home_text, cascade_menu_kb

        _edit(
            bot,
            cid,
            call,
            cascade_home_text(),
            cascade_menu_kb(),
        )
        return CallbackResponse("Настройка отменена")

    keyboard = types.InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        types.InlineKeyboardButton("⬅️ Назад", callback_data="nav:cascade")
    )

    if failure_type == "rollback":
        message = (
            "⚠️ Мастер закрыт. Постоянные записи оставлены для диагностики "
            "после ошибки отката. Проверьте резервную копию и состояние Xray."
        )
    elif failure_type == "cleanup":
        message = (
            "⚠️ Мастер закрыт. Очистка новых записей завершилась не полностью. "
            "Проверьте список каскадов вручную. Повторное применение "
            "до проверки заблокировано."
        )
    else:
        message = "Настройка каскада отменена. Рабочая конфигурация Xray не изменена."
    _edit(bot, cid, call, message, keyboard)
    return CallbackResponse("Настройка отменена")


def show_cascade_status(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    from services.cascade.status import get_cascade_status_text

    keyboard = types.InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        types.InlineKeyboardButton(
            "➕ Создать каскад", callback_data="cascade:wizard:start"
        ),
        types.InlineKeyboardButton("⬅️ Назад", callback_data="nav:cascade"),
    )
    bot.edit_message_text(
        get_cascade_status_text(),
        cid,
        call.message.message_id,
        parse_mode="Markdown",
        reply_markup=keyboard,
    )
    return CallbackResponse()


def show_cascade_advanced(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    from ui.keyboards import cascade_advanced_kb

    _edit(
        bot,
        cid,
        call,
        "⚙️ <b>Настройки VPN-каскада</b>\n\n"
        "Управление серверами и подключениями VPN-каскада.",
        cascade_advanced_kb(),
    )
    return CallbackResponse()
