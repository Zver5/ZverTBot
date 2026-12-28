"""Telegram administration for server-wide Xray balancers."""


import html
import secrets
from copy import deepcopy

from telebot import types

from core.access import is_admin, is_admin_actor
from core.callback_prefixes import (
    XRAY_BALANCER_VIEW_PREFIX,
)
from core.callback_response import CallbackResponse
from services.xray import config_manager
from services.xray.balancer_manager import (
    add_balancer,
    remove_balancer,
    update_balancer,
)
from ui.keyboards import add_buttons_two_per_row
from utils.admin_drafts import draft_owner_id, get_owned_draft, is_draft_owner
from utils.ttl_dict import TTLDict

LIST = "xray:balancers"
ADD = "xray:balancer:add"
ADD_OK = "xray:balancer:add:confirm"
EDIT = "xray:balancer:edit:"
EDIT_OK = "xray:balancer:edit_confirm"
DELETE = "xray:balancer:delete:"
DELETE_OK = "xray:balancer:delete_confirm:"
CANCEL = "xray:balancer:cancel"

_DRAFTS = TTLDict(ttl=900)
_TOKENS = TTLDict(ttl=900)


def _token(cid, tag):
    tokens = _TOKENS.get(cid, {})
    token = secrets.token_hex(8)
    while token in tokens:
        token = secrets.token_hex(8)
    tokens[token] = tag
    _TOKENS[cid] = tokens
    return token


def _selector_label(value):
    if not isinstance(value, list) or any(
        not isinstance(item, str) for item in value
    ):
        return "⚠️ некорректный selector"
    return html.escape(", ".join(value))


def _cancel_keyboard():
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        types.InlineKeyboardButton("❌ Отмена", callback_data="xray:balancer:cancel")
    )
    return keyboard


def show_balancers(bot, cid, call, data=None, notice=None):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    try:
        config = config_manager.load_xray_config()
        if not isinstance(config, dict):
            raise ValueError("Конфигурация Xray должна быть объектом")
        routing = config.get("routing", {})
        if not isinstance(routing, dict):
            raise ValueError("Секция routing должна быть объектом")
        items = routing.get("balancers", [])
        if not isinstance(items, list) or any(
            not isinstance(item, dict) for item in items
        ):
            raise ValueError("routing.balancers должен быть списком объектов")
        rules = routing.get("rules", [])
        if not isinstance(rules, list) or any(
            not isinstance(rule, dict) for rule in rules
        ):
            raise ValueError("routing.rules должен быть списком объектов")
    except Exception as error:
        return CallbackResponse(
            f"Ошибка чтения: {html.escape(str(error))}", show_alert=True
        )

    _TOKENS[cid] = {}
    lines = [
        "⚖️ <b>Балансировщики</b>",
        "",
        "Группа объединяет несколько внешних подключений. Xray выбирает "
        "подходящий выход из этой группы, а резервный выход используется, "
        "если основные подключения недоступны.",
        "",
        "🎯 <b>Основные подключения</b>",
        "Укажите имя подключения (tag). В балансировщик попадут все "
        "подключения, чьи tag начинаются с одного из указанных значений.",
        "Пример: <code>eu-</code> выберет <code>eu-main</code> "
        "и <code>eu-backup</code>.",
        "",
        "🛟 <b>Резервное подключение</b>",
        "Подключение, которое Xray использует как запасное, если "
        "основные подключения недоступны. Указывайте имя tag подключений.",
    ]
    if notice:
        lines.extend(["", html.escape(notice)])

    keyboard = types.InlineKeyboardMarkup(row_width=2)
    item_buttons = []
    for index, item in enumerate(items):
        if not isinstance(item, dict) or not isinstance(item.get("tag"), str):
            lines.append(f"⚠️ Некорректная запись #{index + 1}")
            continue
        tag = item["tag"]
        selectors = _selector_label(item.get("selector", []))
        fallback = html.escape(str(item.get("fallbackTag") or "не задан"))
        lines.extend([
            "",
            f"{index + 1}. <b>⚖️ {html.escape(tag)}</b>",
            f"   🎯 Selector: <code>{selectors}</code>",
            f"   🛟 Fallback: <code>{fallback}</code>",
        ])
        token = _token(cid, tag)
        button = types.InlineKeyboardButton(
            f"⚖️ Группа · {tag[:24]}",
            callback_data=f"{XRAY_BALANCER_VIEW_PREFIX}{token}",
        )
        item_buttons.append(button)

    add_buttons_two_per_row(keyboard, [
        *item_buttons,
        types.InlineKeyboardButton(
            "➕ Создать", callback_data="xray:balancer:add"
        ),
        types.InlineKeyboardButton(
            "⬅️ Назад", callback_data="xray:resources"
        ),
    ])
    bot.edit_message_text(
        "\n".join(lines),
        cid,
        call.message.message_id,
        parse_mode="HTML",
        reply_markup=keyboard,
    )
    return CallbackResponse()


def show_balancer(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    token = data.removeprefix(XRAY_BALANCER_VIEW_PREFIX)
    tag = _TOKENS.get(cid, {}).get(token)
    if not tag:
        return CallbackResponse("Список устарел. Откройте его заново.", show_alert=True)

    try:
        config = config_manager.load_xray_config()
        if not isinstance(config, dict):
            raise ValueError("Конфигурация Xray должна быть объектом")
        routing = config.get("routing", {})
        if not isinstance(routing, dict):
            raise ValueError("Секция routing должна быть объектом")
        items = routing.get("balancers", [])
        if not isinstance(items, list) or any(
            not isinstance(item, dict) for item in items
        ):
            raise ValueError("routing.balancers должен быть списком объектов")
        rules = routing.get("rules", [])
        if not isinstance(rules, list) or any(
            not isinstance(rule, dict) for rule in rules
        ):
            raise ValueError("routing.rules должен быть списком объектов")
    except Exception as error:
        return CallbackResponse(
            f"Ошибка чтения: {html.escape(str(error))}", show_alert=True
        )
    matches = [item for item in items if item.get("tag") == tag]
    if len(matches) != 1:
        return CallbackResponse(
            "Балансировщик не найден или tag неоднозначен.",
            show_alert=True,
        )

    item = matches[0]
    references = [
        index + 1
        for index, rule in enumerate(rules)
        if rule.get("balancerTag") == tag
    ]
    selector = _selector_label(item.get("selector", []))
    fallback = html.escape(str(item.get("fallbackTag") or "не задан"))
    message = (
        "⚖️ <b>Настройки балансировщика</b>\n\n"
        f"Tag: <code>{html.escape(tag)}</code>\n"
        f"🎯 <b>Основные подключения</b>\n<code>{selector}</code>\n"
        f"🛟 <b>Резервное подключение</b>\n<code>{fallback}</code>\n"
        f"Правил, использующих этот балансировщик: {len(references)}"
    )

    keyboard = types.InlineKeyboardMarkup(row_width=2)
    add_buttons_two_per_row(keyboard, [
        types.InlineKeyboardButton(
            "✏️ Изменить", callback_data=f"xray:balancer:edit:{_token(cid, tag)}"
        ),
        types.InlineKeyboardButton(
            "🗑 Удалить", callback_data=f"xray:balancer:delete:{_token(cid, tag)}"
        ),
        types.InlineKeyboardButton("⬅️ Назад", callback_data="xray:balancers"),
    ])
    bot.edit_message_text(
        message, cid, call.message.message_id,
        parse_mode="HTML", reply_markup=keyboard,
    )
    return CallbackResponse()


def _begin(bot, cid, call, operation, tag=None):
    try:
        config = config_manager.load_xray_config()
        if not isinstance(config, dict):
            raise ValueError("Конфигурация Xray должна быть объектом")
        routing = config.get("routing", {})
        if not isinstance(routing, dict):
            raise ValueError("Секция routing должна быть объектом")
        balancers = routing.get("balancers", [])
        if not isinstance(balancers, list) or any(
            not isinstance(item, dict) for item in balancers
        ):
            raise ValueError("routing.balancers должен быть списком объектов")
        original_balancer = None
        if operation == "edit":
            matches = [item for item in balancers if item.get("tag") == tag]
            if len(matches) != 1:
                raise ValueError(
                    "Балансировщик исчез или его tag неоднозначен. Обновите список."
                )
            original_balancer = deepcopy(matches[0])
            if (
                not isinstance(original_balancer.get("selector"), list)
                or any(
                    not isinstance(value, str)
                    for value in original_balancer["selector"]
                )
            ):
                raise ValueError(
                    "У балансировщика повреждён selector. "
                    "Сначала исправьте конфигурацию."
                )
    except Exception as error:
        return CallbackResponse(
            f"Не удалось подготовить операцию: {html.escape(str(error))}",
            show_alert=True,
        )
    _DRAFTS[cid] = {
        "owner_id": draft_owner_id(call, cid),
        "operation": operation,
        "tag": tag,
        "config": deepcopy(config),
    }
    if operation == "add":
        prompt = (
            "⚖️ <b>Новая группа подключений</b>\n\n"
            "Создайте балансировщик из нескольких подключений. Укажите его "
            "техническое имя, начала tag основных подключений и tag "
            "резервного выхода.\n\n"
            "Отправьте значения в одной строке через точку с запятой:\n"
            "<code>tag; префиксы selector через запятую; fallbackTag</code>\n"
            "Пример: <code>pool-eu; eu-, finland-; direct</code>. "
            "Если резервный выход не нужен, укажите <code>-</code>."
        )
    else:
        item = original_balancer
        _DRAFTS[cid]["original_balancer"] = item
        selectors = _selector_label(item.get("selector", []))
        fallback = html.escape(str(item.get("fallbackTag") or "-"))
        prompt = (
            f"✏️ <b>Изменение балансировщика {html.escape(tag)}</b>\n\n"
            "Основные подключения задаются по началу tag. Например, "
            "<code>eu-</code> включает <code>eu-main</code>. Fallback — "
            "резервное подключение.\n\n"
            "Отправьте значения в одной строке через точку с запятой:\n"
            "<code>tag; префиксы selector через запятую; fallbackTag</code>\n"
            f"Сейчас selector: <code>{selectors}</code>; fallback: "
            f"<code>{fallback}</code>. Tag пула менять нельзя."
        )
    _DRAFTS[cid]["message_id"] = call.message.message_id
    _DRAFTS[cid]["prompt"] = prompt
    bot.edit_message_text(
        prompt,
        cid,
        call.message.message_id,
        parse_mode="HTML",
        reply_markup=_cancel_keyboard(),
    )
    bot.register_next_step_handler_by_chat_id(
        cid, lambda message: _receive(bot, message)
    )
    return CallbackResponse()


def start_add(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    return _begin(bot, cid, call, "add")


def start_edit(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    token = data.removeprefix(EDIT)
    tag = _TOKENS.get(cid, {}).get(token)
    if not tag:
        return CallbackResponse("Список устарел.", show_alert=True)
    return _begin(bot, cid, call, "edit", tag)


def _receive(bot, message):
    cid = message.chat.id
    if not is_admin_actor(cid, getattr(getattr(message, "from_user", None), "id", None), bot):
        bot.register_next_step_handler_by_chat_id(
            cid, lambda next_message: _receive(bot, next_message)
        )
        return
    if _DRAFTS.get(cid) is not None and not is_draft_owner(
        _DRAFTS, cid, message
    ):
        bot.register_next_step_handler_by_chat_id(
            cid, lambda next_message: _receive(bot, next_message)
        )
        return
    draft = get_owned_draft(_DRAFTS, cid, message)
    if not draft:
        return
    try:
        parts = [part.strip() for part in (message.text or "").split(";")]
        if len(parts) != 3:
            raise ValueError("Нужно три части через точку с запятой")
        tag = draft["tag"] or parts[0]
        if draft["tag"] and parts[0] != tag:
            raise ValueError("Tag менять нельзя")
        selectors = [part.strip() for part in parts[1].split(",") if part.strip()]
        item = (
            deepcopy(draft["original_balancer"])
            if draft["operation"] == "edit"
            else {}
        )
        item["tag"] = tag
        item["selector"] = selectors
        if parts[2] and parts[2] != "-":
            item["fallbackTag"] = parts[2]
        else:
            item.pop("fallbackTag", None)
        draft["replacement"] = item

        keyboard = types.InlineKeyboardMarkup(row_width=2)
        confirm_button = types.InlineKeyboardButton(
            "✅ Применить",
            callback_data=(
                "xray:balancer:add:confirm"
                if draft["operation"] == "add"
                else "xray:balancer:edit_confirm"
            ),
        )
        keyboard.add(
            confirm_button,
            types.InlineKeyboardButton(
                "❌ Отмена", callback_data="xray:balancer:cancel"
            ),
        )
        selector_text = html.escape(", ".join(selectors))
        fallback_text = html.escape(item.get("fallbackTag") or "не задан")
        bot.edit_message_text(
            "🔎 <b>Проверьте балансировщик перед сохранением</b>\n"
            f"Действие: {'создание' if draft['operation'] == 'add' else 'изменение'}\n"
            f"Tag: <code>{html.escape(tag)}</code>\n"
            f"Основные подключения (по началу tag): <code>{selector_text}</code>\n"
            f"Резервное подключение: <code>{fallback_text}</code>\n\n"
            "Перед применением конфигурация будет проверена Xray.",
            cid,
            draft["message_id"],
            parse_mode="HTML",
            reply_markup=keyboard,
        )
    except Exception as error:
        bot.edit_message_text(
            f"❌ {html.escape(str(error))}. Повторите ввод.\n\n"
            f"{draft['prompt']}",
            cid,
            draft["message_id"],
            parse_mode="HTML",
            reply_markup=_cancel_keyboard(),
        )
        bot.register_next_step_handler_by_chat_id(
            cid, lambda next_message: _receive(bot, next_message)
        )


def confirm_change(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    draft = get_owned_draft(_DRAFTS, cid, call)
    if not draft or "replacement" not in draft:
        return CallbackResponse("Предпросмотр устарел.", show_alert=True)
    try:
        if draft["operation"] == "add":
            result = add_balancer(
                draft["replacement"], expected_config=draft["config"]
            )
        else:
            result = update_balancer(
                draft["tag"],
                draft["replacement"],
                expected_config=draft["config"],
            )
    except Exception as error:
        return CallbackResponse(
            f"Не применено: {html.escape(str(error))}", show_alert=True
        )

    _DRAFTS.pop(cid, None)
    bot.clear_step_handler_by_chat_id(cid)
    notice = (
        f"{result['operation']}: {result['tag']}; "
        f"Резервная копия: {result['backup'] or 'не потребовалась'}"
    )
    return show_balancers(bot, cid, call, notice=notice)


def request_delete(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    token = data.removeprefix(DELETE)
    tag = _TOKENS.get(cid, {}).get(token)
    if not tag:
        return CallbackResponse("Список устарел.", show_alert=True)

    try:
        config = config_manager.load_xray_config()
        if not isinstance(config, dict):
            raise ValueError("Конфигурация Xray должна быть объектом")
        routing = config.get("routing", {})
        if not isinstance(routing, dict):
            raise ValueError("Секция routing должна быть объектом")
        balancers = routing.get("balancers", [])
        rules = routing.get("rules", [])
        if not isinstance(balancers, list) or any(
            not isinstance(item, dict) for item in balancers
        ):
            raise ValueError("routing.balancers должен быть списком объектов")
        if not isinstance(rules, list) or any(
            not isinstance(rule, dict) for rule in rules
        ):
            raise ValueError("routing.rules должен быть списком объектов")
        if sum(item.get("tag") == tag for item in balancers) != 1:
            raise ValueError("Балансировщик не найден или его tag неоднозначен")
    except Exception as error:
        return CallbackResponse(
            f"Не удалось подготовить удаление: {html.escape(str(error))}",
            show_alert=True,
        )
    references = [
        index + 1
        for index, rule in enumerate(rules)
        if rule.get("balancerTag") == tag
    ]
    if references:
        return CallbackResponse(
            "Удаление заблокировано: используется в rules "
            + ", ".join(map(str, references)),
            show_alert=True,
        )

    _DRAFTS[cid] = {
        "owner_id": draft_owner_id(call, cid),
        "operation": "remove",
        "tag": tag,
        "config": deepcopy(config),
    }
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        types.InlineKeyboardButton(
            "🗑 Подтвердить", callback_data=f"xray:balancer:delete_confirm:{token}"
        ),
        types.InlineKeyboardButton("❌ Отмена", callback_data="xray:balancers"),
    )
    bot.edit_message_text(
        f"Удалить <code>{html.escape(tag)}</code>? "
        "Конфигурация будет проверена повторно.",
        cid, call.message.message_id,
        parse_mode="HTML", reply_markup=keyboard,
    )
    return CallbackResponse()


def confirm_delete(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    draft = get_owned_draft(_DRAFTS, cid, call)
    if not draft or draft.get("operation") != "remove":
        return CallbackResponse("Предпросмотр удаления устарел.", show_alert=True)
    try:
        result = remove_balancer(
            draft["tag"], expected_config=draft["config"]
        )
    except Exception as error:
        return CallbackResponse(
            f"Не удалён: {html.escape(str(error))}", show_alert=True
        )
    _DRAFTS.pop(cid, None)
    notice = (
        f"Удалён {result['tag']}; "
        f"backup: {result['backup'] or 'не потребовался'}"
    )
    return show_balancers(bot, cid, call, notice=notice)


def cancel(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    if get_owned_draft(_DRAFTS, cid, call) is None:
        return CallbackResponse("Сессия устарела или чужая.", show_alert=True)
    _DRAFTS.pop(cid, None)
    bot.clear_step_handler_by_chat_id(cid)
    return show_balancers(bot, cid, call, notice="Операция отменена.")
