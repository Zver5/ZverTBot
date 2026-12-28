"""Structured, dependency-safe editing of existing Xray resource fields."""

import copy
import html
import math
import secrets

from telebot import types

from core.access import is_admin, is_admin_actor
from core.callback_response import CallbackResponse
from core.navigation import (
    XRAY_RESOURCE_EDIT_CALLBACK_PREFIX,
    XRAY_RESOURCE_EDIT_CANCEL_CALLBACK,
    XRAY_RESOURCE_EDIT_CONFIRM_CALLBACK,
    XRAY_RESOURCE_EDIT_FIELD_PREFIX,
    XRAY_RESOURCES_CALLBACK,
)
from core.state import INPUT_REQUEST_MSGS
from services.xray import config_manager
from services.xray.resource_manager import update_inbound, update_outbound
from ui.keyboards import add_buttons_two_per_row
from utils.admin_drafts import draft_owner_id, get_owned_draft, is_draft_owner
from utils.ttl_dict import TTLDict

_DRAFTS = TTLDict(ttl=900)
_EXCLUDED_KEYS = {
    "tag",
    "protocol",
    "clients",
    "users",
    "id",
    "email",
    "uuid",
    "password",
    "passwd",
    "privatekey",
    "publickey",
    "secret",
    "secretkey",
    "presharedkey",
    "auth",
    "authstr",
    "authorization",
    "obfspassword",
    "credential",
    "credentials",
    "apikey",
    "accesskey",
    "refreshkey",
    "token",
    "shortid",
    "shortids",
}


_SENSITIVE_FIELD_MARKERS = (
    "password",
    "passwd",
    "secret",
    "privatekey",
    "presharedkey",
    "token",
    "credential",
    "authorization",
)


def _walk_fields(value, path=()):
    if isinstance(value, dict):
        for key, child in value.items():
            normalized_key = str(key).casefold().replace("_", "").replace("-", "")
            if normalized_key in _EXCLUDED_KEYS or any(
                marker in normalized_key for marker in _SENSITIVE_FIELD_MARKERS
            ):
                continue
            yield from _walk_fields(child, path + (key,))
        return
    if isinstance(value, list):
        for index, child in enumerate(value):
            yield from _walk_fields(child, path + (index,))
        return
    if value is not None and isinstance(value, (str, int, float, bool)):
        yield path, value


def _path_label(path):
    result = ""
    for part in path:
        if isinstance(part, int):
            result += f"[{part}]"
        else:
            result += ("." if result else "") + str(part)
    return result


def _get_path(value, path):
    current = value
    for part in path:
        current = current[part]
    return current


def _set_path(value, path, new_value):
    current = value
    for part in path[:-1]:
        current = current[part]
    current[path[-1]] = new_value


def _keyboard_cancel():
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        types.InlineKeyboardButton(
            "❌ Отмена", callback_data=XRAY_RESOURCE_EDIT_CANCEL_CALLBACK
        )
    )
    return keyboard


def _field_title(path, value):
    label = _path_label(path)
    rendered = str(value)
    if len(rendered) > 18:
        rendered = rendered[:15] + "…"
    return f"{label[:28]} · {rendered}"


def start_edit_resource(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)

    from handlers.admin.xray_resources import _resolve_resource_token

    payload = data.removeprefix(XRAY_RESOURCE_EDIT_CALLBACK_PREFIX)
    resource_type, tag = _resolve_resource_token(cid, payload)
    if not tag:
        return CallbackResponse("Некорректный ресурс Xray", show_alert=True)

    try:
        config = config_manager.load_xray_config()
        section = "inbounds" if resource_type == "inbound" else "outbounds"
        matches = [
            item
            for item in config.get(section, [])
            if isinstance(item, dict) and item.get("tag") == tag
        ]
        if len(matches) != 1:
            raise ValueError("Ресурс не найден или tag неоднозначен")
        resource = copy.deepcopy(matches[0])
        if resource_type == "inbound":
            api = config.get("api")
            api_tag = api.get("tag") if isinstance(api, dict) else None
            is_api = resource.get("tag") == api_tag or (
                resource.get("tag") == "api"
                and resource.get("protocol") == "dokodemo-door"
            )
            if is_api:
                raise ValueError(
                    "Служебный API нельзя редактировать из общего списка ресурсов"
                )
        else:
            tag = resource.get("tag")
            api = config.get("api")
            api_tag = api.get("tag") if isinstance(api, dict) else None
            if tag == api_tag:
                raise ValueError(
                    "Служебный API outbound нельзя редактировать "
                    "из общего списка ресурсов"
                )
            if tag.startswith("zvertbot-cascade-"):
                raise ValueError(
                    "Каскадным подключением нужно управлять в разделе каскадов"
                )
            if tag in {"direct", "block"}:
                raise ValueError(
                    "Системный выход нельзя редактировать из общего списка ресурсов"
                )
        fields = list(_walk_fields(resource))[:40]
        if not fields:
            raise ValueError("В ресурсе нет доступных для редактирования полей")
    except Exception as error:
        return CallbackResponse(
            f"Не удалось подготовить редактор: {html.escape(str(error))}",
            show_alert=True,
        )

    draft = {
        "owner_id": draft_owner_id(call, cid),
        "config": copy.deepcopy(config),
        "resource_type": resource_type,
        "tag": tag,
        "resource": resource,
        "fields": {},
    }
    _DRAFTS[cid] = draft
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    field_buttons = []
    for path, value in fields:
        field_token = secrets.token_hex(3)
        draft["fields"][field_token] = path
        field_buttons.append(types.InlineKeyboardButton(
            _field_title(path, value),
            callback_data=XRAY_RESOURCE_EDIT_FIELD_PREFIX + field_token,
        ))
    add_buttons_two_per_row(keyboard, [
        *field_buttons,
        types.InlineKeyboardButton(
            "❌ Отмена", callback_data=XRAY_RESOURCE_EDIT_CANCEL_CALLBACK
        ),
    ])
    bot.edit_message_text(
        f"✏️ <b>Редактирование {resource_type}</b>\n\n"
        f"Ресурс: <code>{html.escape(tag)}</code>\n"
        "Выберите поле. Tag и protocol защищены от случайного изменения; "
        "списки клиентов и секретные ключи здесь не показываются.",
        cid,
        call.message.message_id,
        parse_mode="HTML",
        reply_markup=keyboard,
    )
    return CallbackResponse()


def handle_edit_resource_field(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    draft = get_owned_draft(_DRAFTS, cid, call)
    if not draft:
        return CallbackResponse("Сессия редактора устарела.", show_alert=True)
    token = data.removeprefix(XRAY_RESOURCE_EDIT_FIELD_PREFIX)
    path = draft["fields"].get(token)
    if path is None:
        return CallbackResponse(
            "Поле больше недоступно. Откройте редактор заново.",
            show_alert=True,
        )

    old_value = _get_path(draft["resource"], path)
    draft["path"] = path
    draft["old_value"] = old_value
    prompt = bot.send_message(
        cid,
        f"Введите новое значение для <code>{html.escape(_path_label(path))}</code>.\n"
        f"Тип данных: <b>{type(old_value).__name__}</b>",
        parse_mode="HTML",
        reply_markup=_keyboard_cancel(),
    )
    INPUT_REQUEST_MSGS[cid] = prompt.message_id
    bot.register_next_step_handler_by_chat_id(
        cid, lambda message: _receive_value(bot, message)
    )
    return CallbackResponse()


def _parse_value(raw, old_value):
    value = raw.strip()
    if isinstance(old_value, bool):
        lowered = value.casefold()
        if lowered in {"true", "1", "yes", "да"}:
            return True
        if lowered in {"false", "0", "no", "нет"}:
            return False
        raise ValueError("Для boolean используйте true или false")
    if isinstance(old_value, int):
        try:
            return int(value)
        except ValueError as error:
            raise ValueError("Ожидается целое число") from error
    if isinstance(old_value, float):
        try:
            parsed = float(value)
        except ValueError as error:
            raise ValueError("Ожидается число") from error
        if not math.isfinite(parsed):
            raise ValueError("Число должно быть конечным")
        return parsed
    if not isinstance(old_value, str):
        raise ValueError("Этот тип поля нельзя изменить через мастер")
    if len(value) > 512 or any(ord(char) < 32 for char in value):
        raise ValueError("Строка слишком длинная или содержит управляющие символы")
    return value


def _receive_value(bot, message):
    cid = message.chat.id
    if not is_admin_actor(
        cid,
        getattr(getattr(message, "from_user", None), "id", None),
        bot,
    ):
        bot.register_next_step_handler_by_chat_id(
            cid, lambda next_message: _receive_value(bot, next_message)
        )
        return
    if _DRAFTS.get(cid) is not None and not is_draft_owner(
        _DRAFTS, cid, message
    ):
        bot.register_next_step_handler_by_chat_id(
            cid, lambda next_message: _receive_value(bot, next_message)
        )
        return
    draft = get_owned_draft(_DRAFTS, cid, message)
    if not draft or "path" not in draft:
        return
    try:
        new_value = _parse_value(message.text or "", draft["old_value"])
    except ValueError as error:
        sent = bot.send_message(
            cid,
            f"❌ {html.escape(str(error))}. Повторите ввод:",
            reply_markup=_keyboard_cancel(),
        )
        INPUT_REQUEST_MSGS[cid] = sent.message_id
        bot.register_next_step_handler_by_chat_id(
            cid, lambda next_message: _receive_value(bot, next_message)
        )
        return

    replacement = copy.deepcopy(draft["resource"])
    _set_path(replacement, draft["path"], new_value)
    draft["replacement"] = replacement
    label = html.escape(_path_label(draft["path"]))
    old_text = html.escape(str(draft["old_value"]))
    new_text = html.escape(str(new_value))
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        types.InlineKeyboardButton(
            "✅ Применить",
            callback_data=XRAY_RESOURCE_EDIT_CONFIRM_CALLBACK,
        ),
        types.InlineKeyboardButton(
            "❌ Отмена", callback_data=XRAY_RESOURCE_EDIT_CANCEL_CALLBACK
        ),
    )
    bot.send_message(
        cid,
        "🔎 <b>Проверьте изменение</b>\n\n"
        f"Ресурс: <code>{html.escape(draft['tag'])}</code>\n"
        f"Поле: <code>{label}</code>\n"
        f"Было: <code>{old_text}</code>\n"
        f"Станет: <code>{new_text}</code>\n\n"
        "Имя подключения, правила маршрутизации и другие ресурсы не изменятся. "
        "Перед сохранением Xray проверит всю конфигурацию. Если проверка "
        "не пройдёт, изменения будут отменены.",
        parse_mode="HTML",
        reply_markup=keyboard,
    )
    INPUT_REQUEST_MSGS.pop(cid, None)


def confirm_edit_resource(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    draft = get_owned_draft(_DRAFTS, cid, call)
    if not draft or "replacement" not in draft:
        return CallbackResponse(
            "Предпросмотр устарел. Начните редактирование заново.",
            show_alert=True,
        )
    try:
        update = (
            update_inbound
            if draft["resource_type"] == "inbound"
            else update_outbound
        )
        result = update(
            draft["tag"],
            draft["replacement"],
            expected_config=draft["config"],
        )
    except Exception as error:
        message = (
            f"Изменение не применено: {html.escape(type(error).__name__)}: "
            f"{html.escape(str(error))}"
        )
        return CallbackResponse(message, show_alert=True)

    _DRAFTS.pop(cid, None)
    INPUT_REQUEST_MSGS.pop(cid, None)
    from handlers.admin.xray_resources import show_xray_resources

    return show_xray_resources(
        bot,
        cid,
        call,
        XRAY_RESOURCES_CALLBACK,
        notice=(
            f"Подключение {draft['tag']} изменено. "
            f"Резервная копия: {result['backup'] or 'не потребовалась'}"
        ),
    )


def cancel_edit_resource(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    if get_owned_draft(_DRAFTS, cid, call) is None:
        return CallbackResponse(
            "Сессия редактора устарела или принадлежит другому администратору.",
            show_alert=True,
        )
    _DRAFTS.pop(cid, None)
    bot.clear_step_handler_by_chat_id(cid)
    INPUT_REQUEST_MSGS.pop(cid, None)
    from handlers.admin.xray_resources import show_xray_resources

    return show_xray_resources(
        bot,
        cid,
        call,
        XRAY_RESOURCES_CALLBACK,
        notice="Редактирование отменено. Конфигурация не изменена.",
    )
