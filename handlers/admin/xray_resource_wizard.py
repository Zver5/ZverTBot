"""Guided creation of safe, standalone Xray outbound resources."""

import html
import re
from copy import deepcopy

from telebot import types

from core.access import is_admin, is_admin_actor
from core.callback_response import CallbackResponse
from core.navigation import (
    XRAY_RESOURCE_ADD_OUTBOUND_CANCEL_CALLBACK,
    XRAY_RESOURCE_ADD_OUTBOUND_CONFIRM_CALLBACK,
    XRAY_RESOURCE_ADD_OUTBOUND_TYPE_PREFIX,
    XRAY_RESOURCES_CALLBACK,
)
from core.state import INPUT_REQUEST_MSGS
from services.xray import config_manager
from services.xray.resource_manager import add_outbound
from ui.keyboards import add_buttons_two_per_row
from utils.admin_drafts import draft_owner_id, get_owned_draft, is_draft_owner
from utils.ttl_dict import TTLDict

_DRAFTS = TTLDict(ttl=900)


def _keyboard():
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        types.InlineKeyboardButton(
            "❌ Отмена",
            callback_data=XRAY_RESOURCE_ADD_OUTBOUND_CANCEL_CALLBACK,
        )
    )
    return keyboard


def _outbound_templates(config):
    api = config.get("api")
    api_tag = api.get("tag") if isinstance(api, dict) else None
    outbounds = config.get("outbounds", [])
    return [
        (index, item)
        for index, item in enumerate(outbounds)
        if isinstance(item, dict)
        and isinstance(item.get("tag"), str)
        and item["tag"].strip()
        and item["tag"] == item["tag"].strip()
        and item["tag"] != api_tag
        and item["tag"] not in {"direct", "block"}
        and not item["tag"].startswith("zvertbot-cascade-")
        and isinstance(item.get("protocol"), str)
    ]


def start_add_outbound(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    try:
        config = config_manager.load_xray_config()
        if not isinstance(config, dict):
            raise ValueError("Конфигурация Xray должна быть объектом")
        if not isinstance(config.get("outbounds"), list):
            raise ValueError("Секция outbounds должна быть списком")
        templates_available = bool(_outbound_templates(config))
    except Exception as error:
        message = f"Не удалось прочитать Xray: {type(error).__name__}"
        return CallbackResponse(message, show_alert=True)

    if not templates_available:
        return CallbackResponse(
            "Нет внешних исходящих подключений, которые можно использовать как шаблон",
            show_alert=True,
        )

    _DRAFTS[cid] = {"owner_id": draft_owner_id(call, cid), "config": deepcopy(config)}
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    add_buttons_two_per_row(keyboard, [
        types.InlineKeyboardButton(
            "📋 Создать копию внешнего подключения",
            callback_data=XRAY_RESOURCE_ADD_OUTBOUND_TYPE_PREFIX + "clone",
        ),
        types.InlineKeyboardButton(
            "❌ Отмена",
            callback_data=XRAY_RESOURCE_ADD_OUTBOUND_CANCEL_CALLBACK,
        ),
    ])
    bot.edit_message_text(
        "➕ <b>Добавление внешнего подключения</b>\n\n"
        "Выберите уже настроенное внешнее подключение, которое нужно скопировать. "
        "Параметры будут перенесены в новую запись, а вы зададите ей отдельный tag.\n\n"
        "Важно: создание подключения само по себе не меняет маршруты. Чтобы "
        "направить через него трафик, назначьте его клиенту или правилу.", 
        cid,
        call.message.message_id,
        parse_mode="HTML",
        reply_markup=keyboard,
    )
    return CallbackResponse()


def _ask_outbound_tag(bot, cid):
    prompt = bot.send_message(
        cid,
        "Придумайте короткое техническое имя подключения (tag). Допустимы "
        "латинские буквы, цифры, точка, _ и -. Длина — от 1 до 64 символов.\n"
        "Например: <code>proxy-eu</code>",
        parse_mode="HTML",
        reply_markup=_keyboard(),
    )
    INPUT_REQUEST_MSGS[cid] = prompt.message_id
    bot.register_next_step_handler_by_chat_id(
        cid, lambda message: _receive_tag(bot, message)
    )


def handle_add_outbound_type(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    draft = get_owned_draft(_DRAFTS, cid, call)
    if draft is None:
        return CallbackResponse(
            "Сессия мастера не найдена или принадлежит другому администратору.",
            show_alert=True,
        )

    protocol = data.removeprefix(XRAY_RESOURCE_ADD_OUTBOUND_TYPE_PREFIX)
    if protocol == "clone":
        config = draft["config"]
        templates = _outbound_templates(config)
        if not templates:
            return CallbackResponse(
                "Нет outbound, которые можно использовать как шаблон.",
                show_alert=True,
            )
        draft["templates"] = templates
        keyboard = types.InlineKeyboardMarkup(row_width=2)
        template_buttons = []
        for index, item in templates:
            label = f"{item['protocol']} · {item['tag']}"
            template_buttons.append(types.InlineKeyboardButton(
                label[:60],
                callback_data=(
                    XRAY_RESOURCE_ADD_OUTBOUND_TYPE_PREFIX + f"clone:{index}"
                ),
            ))
        add_buttons_two_per_row(keyboard, [
            *template_buttons,
            types.InlineKeyboardButton(
                "❌ Отмена",
                callback_data=XRAY_RESOURCE_ADD_OUTBOUND_CANCEL_CALLBACK,
            ),
        ])
        bot.edit_message_text(
            "📋 <b>Выбор подключения для копирования</b>\n\n"
            "Выберите подключение, настройки которого нужно скопировать. "
            "Исходная запись останется без изменений; новая получит отдельный tag.", 
            cid,
            call.message.message_id,
            parse_mode="HTML",
            reply_markup=keyboard,
        )
        return CallbackResponse()

    if protocol.startswith("clone:"):
        raw_index = protocol.removeprefix("clone:")
        if not raw_index.isdigit():
            return CallbackResponse("Некорректный шаблон outbound", show_alert=True)
        index = int(raw_index)
        template = next(
            (
                item
                for item_index, item in draft.get("templates", [])
                if item_index == index
            ),
            None,
        )
        if template is None:
            return CallbackResponse("Шаблон outbound не найден", show_alert=True)
        draft["template"] = deepcopy(template)
        draft["protocol"] = template["protocol"]
        _ask_outbound_tag(bot, cid)
        return CallbackResponse()

    if protocol not in {"freedom", "blackhole"}:
        return CallbackResponse("Неизвестный тип outbound", show_alert=True)

    draft["protocol"] = protocol
    _ask_outbound_tag(bot, cid)
    return CallbackResponse()


def _receive_tag(bot, message):
    cid = message.chat.id
    if not is_admin_actor(
        cid,
        getattr(getattr(message, "from_user", None), "id", None),
        bot,
    ):
        bot.register_next_step_handler_by_chat_id(
            cid, lambda next_message: _receive_tag(bot, next_message)
        )
        return
    if _DRAFTS.get(cid) is not None and not is_draft_owner(
        _DRAFTS, cid, message
    ):
        bot.register_next_step_handler_by_chat_id(
            cid, lambda next_message: _receive_tag(bot, next_message)
        )
        return
    draft = get_owned_draft(_DRAFTS, cid, message)
    if not draft or "protocol" not in draft:
        return

    tag = (message.text or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", tag):
        sent = bot.send_message(
            cid,
            "❌ Некорректный tag. Введите 1–64 допустимых символа:",
            reply_markup=_keyboard(),
        )
        INPUT_REQUEST_MSGS[cid] = sent.message_id
        bot.register_next_step_handler_by_chat_id(
            cid, lambda msg: _receive_tag(bot, msg)
        )
        return

    draft["tag"] = tag
    if "template" in draft:
        resource = deepcopy(draft["template"])
        resource["tag"] = tag
        label = f"Копия {draft['protocol']}"
    else:
        resource = {"tag": tag, "protocol": draft["protocol"]}
        if draft["protocol"] == "freedom":
            resource["settings"] = {}
            label = "Прямое подключение"
        else:
            resource["settings"] = {"response": {"type": "none"}}
            label = "Блокировка трафика"
    draft["resource"] = resource

    keyboard = types.InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        types.InlineKeyboardButton(
            "✅ Создать подключение",
            callback_data=XRAY_RESOURCE_ADD_OUTBOUND_CONFIRM_CALLBACK,
        ),
        types.InlineKeyboardButton(
            "❌ Отмена",
            callback_data=XRAY_RESOURCE_ADD_OUTBOUND_CANCEL_CALLBACK,
        ),
    )
    bot.send_message(
        cid,
        "🔎 <b>Проверьте новое подключение</b>\n\n"
        f"Тип: <b>{label}</b>\nИмя (tag): <code>{html.escape(tag)}</code>\n"
        f"Протокол: <code>{draft['protocol']}</code>\n\n"
        "Существующие маршруты и подключения не изменятся. Новое подключение "
        "пока не будет использоваться, пока вы отдельно не назначите его "
        "клиенту или правилу трафика. После подтверждения " 
        "конфигурация пройдёт транзакционную проверку; при ошибке Xray "
        "будет восстановлен.",
        parse_mode="HTML",
        reply_markup=keyboard,
    )
    INPUT_REQUEST_MSGS.pop(cid, None)


def confirm_add_outbound(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    draft = get_owned_draft(_DRAFTS, cid, call)
    if not draft or "resource" not in draft:
        message = "Предпросмотр устарел. Начните создание заново."
        return CallbackResponse(message, show_alert=True)
    _DRAFTS.pop(cid, None)
    try:
        result = add_outbound(
            draft["resource"], expected_config=draft["config"]
        )
    except Exception as error:
        _DRAFTS[cid] = draft
        message = (
            f"Outbound не создан: {html.escape(type(error).__name__)}: "
            f"{html.escape(str(error))}"
        )
        return CallbackResponse(message, show_alert=True)

    INPUT_REQUEST_MSGS.pop(cid, None)
    notice = (
        f"Подключение {draft['tag']} создано. "
        f"Резервная копия: {result['backup'] or 'не потребовалась'}"
    )
    return _show_inventory(bot, cid, call, notice)


def cancel_add_outbound(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    if get_owned_draft(_DRAFTS, cid, call) is None:
        return CallbackResponse(
            "Сессия мастера устарела или принадлежит другому администратору.",
            show_alert=True,
        )
    _DRAFTS.pop(cid, None)
    bot.clear_step_handler_by_chat_id(cid)
    INPUT_REQUEST_MSGS.pop(cid, None)
    notice = "Создание outbound отменено. Конфигурация не изменена."
    return _show_inventory(bot, cid, call, notice)


def _show_inventory(bot, cid, call, notice):
    from handlers.admin.xray_resources import show_xray_resources

    return show_xray_resources(
        bot, cid, call, XRAY_RESOURCES_CALLBACK, notice=notice
    )
