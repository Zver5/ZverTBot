"""Guided creation of inbound resources by cloning an existing protocol template."""

import copy
import html
import re
import secrets
import socket

from telebot import types

from core.access import is_admin, is_admin_actor
from core.callback_response import CallbackResponse
from core.navigation import (
    XRAY_INBOUNDS_CALLBACK,
    XRAY_RESOURCE_ADD_INBOUND_CANCEL_CALLBACK,
    XRAY_RESOURCE_ADD_INBOUND_CONFIRM_CALLBACK,
    XRAY_RESOURCE_ADD_INBOUND_TEMPLATE_PREFIX,
)
from core.state import INPUT_REQUEST_MSGS
from services.xray import config_manager
from services.xray.inbound_registry import save_inbound_name
from services.xray.resource_manager import add_inbound, find_inbound_port_conflict
from ui.keyboards import add_buttons_two_per_row
from utils.admin_drafts import draft_owner_id, get_owned_draft, is_draft_owner
from utils.ttl_dict import TTLDict

_DRAFTS = TTLDict(ttl=900)


def _cancel_keyboard():
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        types.InlineKeyboardButton(
            "❌ Отмена", callback_data=XRAY_RESOURCE_ADD_INBOUND_CANCEL_CALLBACK
        )
    )
    return keyboard


def _send_name_prompt(bot, cid):
    sent = bot.send_message(
        cid,
        "Введите понятное название подключения (до 48 символов).\n"
        "Например: Основной VPN или Резервный вход.",
        reply_markup=_cancel_keyboard(),
    )
    INPUT_REQUEST_MSGS[cid] = sent.message_id
    bot.register_next_step_handler_by_chat_id(
        cid, lambda message: _receive_name(bot, message)
    )


def start_add_inbound(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    try:
        config = config_manager.load_xray_config()
        inbounds = config.get("inbounds")
        if not isinstance(inbounds, list):
            raise ValueError("Секция inbounds должна быть списком")
        supported_protocols = {
            "vless",
            "vmess",
            "trojan",
            "shadowsocks",
            "socks",
            "http",
        }
        api_tag = (config.get("api") or {}).get("tag")
        templates = [
            (index, item)
            for index, item in enumerate(inbounds)
            if isinstance(item, dict)
            and item.get("protocol") in supported_protocols
            and isinstance(item.get("tag"), str)
            and item.get("tag") != api_tag
            and isinstance(item.get("port"), int)
            and not isinstance(item.get("port"), bool)
            and 1 <= item["port"] <= 65535
            and isinstance(item.get("settings"), dict)
        ]
        if not templates:
            raise ValueError(
                "Не найден inbound с поддерживаемым протоколом и settings для шаблона"
            )
    except Exception as error:
        return CallbackResponse(
            f"Не удалось подготовить inbound: {html.escape(str(error))}",
            show_alert=True,
        )

    _DRAFTS[cid] = {
        "owner_id": draft_owner_id(call, cid),
        "config": copy.deepcopy(config),
        "templates": templates,
    }
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    template_buttons = []
    for index, item in templates:
        protocol = str(item.get("protocol", "VPN")).upper()
        listen = item.get("listen", "0.0.0.0")
        port = item.get("port", "—")
        template_buttons.append(types.InlineKeyboardButton(
            f"{protocol} · {listen}:{port}",
            callback_data=f"{XRAY_RESOURCE_ADD_INBOUND_TEMPLATE_PREFIX}{index}",
        ))
    add_buttons_two_per_row(keyboard, [
        *template_buttons,
        types.InlineKeyboardButton(
            "❌ Отмена", callback_data=XRAY_RESOURCE_ADD_INBOUND_CANCEL_CALLBACK
        ),
    ])
    bot.edit_message_text(
        "➕ <b>Новое входящее подключение</b>\n\n"
        "Выберите существующее входящее подключение как шаблон. "
        "Параметры протокола и транспорта "
        "сохраняются; списки clients/accounts очищаются. "
        "Маршруты автоматически не меняются.",
        cid,
        call.message.message_id,
        parse_mode="HTML",
        reply_markup=keyboard,
    )
    return CallbackResponse()


def handle_add_inbound_template(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    draft = get_owned_draft(_DRAFTS, cid, call)
    if not draft:
        return CallbackResponse(
            "Сессия мастера устарела. Начните заново.", show_alert=True
        )
    raw_index = data.removeprefix(XRAY_RESOURCE_ADD_INBOUND_TEMPLATE_PREFIX)
    if not raw_index.isdigit():
        return CallbackResponse("Некорректный шаблон inbound", show_alert=True)
    index = int(raw_index)
    template = next(
        (item for item_index, item in draft["templates"] if item_index == index),
        None,
    )
    if template is None:
        return CallbackResponse("Шаблон inbound не найден", show_alert=True)
    draft["template"] = copy.deepcopy(template)
    _send_name_prompt(bot, cid)
    return CallbackResponse()


def _find_available_inbound_port(config, listen, *, attempts=64):
    """Choose an OS-available ephemeral TCP port not used by an Xray inbound."""
    for _ in range(attempts):
        try:
            # Bind only to loopback while asking the OS for an ephemeral port.
            # The probe must not expose a listening socket on every interface.
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.bind(("127.0.0.1", 0))
                port = int(sock.getsockname()[1])
        except OSError:
            continue
        if find_inbound_port_conflict(
            config, {"listen": listen, "port": port}
        ) is None:
            return port
    raise RuntimeError("Не удалось автоматически подобрать свободный TCP-порт")


def _receive_name(bot, message):
    cid = message.chat.id
    if not is_admin_actor(
        cid,
        getattr(getattr(message, "from_user", None), "id", None),
        bot,
    ):
        bot.register_next_step_handler_by_chat_id(
            cid, lambda next_message: _receive_name(bot, next_message)
        )
        return
    if _DRAFTS.get(cid) is not None and not is_draft_owner(
        _DRAFTS, cid, message
    ):
        bot.register_next_step_handler_by_chat_id(
            cid, lambda next_message: _receive_name(bot, next_message)
        )
        return
    draft = get_owned_draft(_DRAFTS, cid, message)
    if not draft or "template" not in draft:
        return
    name = (message.text or "").strip()
    if not name or len(name) > 48 or any(ord(char) < 32 for char in name):
        sent = bot.send_message(
            cid,
            "❌ Название должно содержать от 1 до 48 символов. Попробуйте ещё раз:",
            reply_markup=_cancel_keyboard(),
        )
        INPUT_REQUEST_MSGS[cid] = sent.message_id
        bot.register_next_step_handler_by_chat_id(
            cid, lambda next_message: _receive_name(bot, next_message)
        )
        return

    config = draft["config"]
    template = draft["template"]
    listen = template.get("listen", "0.0.0.0")
    try:
        port = _find_available_inbound_port(config, listen)
    except Exception as error:
        bot.send_message(
            cid,
            f"❌ Не удалось подобрать порт: {html.escape(str(error))}",
            parse_mode="HTML",
            reply_markup=_cancel_keyboard(),
        )
        _DRAFTS.pop(cid, None)
        INPUT_REQUEST_MSGS.pop(cid, None)
        return

    resource = copy.deepcopy(template)
    stream = resource.get("streamSettings")
    transport = stream.get("network", "tcp") if isinstance(stream, dict) else "tcp"
    if not isinstance(transport, str) or not re.fullmatch(
        r"[A-Za-z0-9_-]{1,16}", transport
    ):
        transport = "tcp"
    existing_tags = {
        item.get("tag")
        for section in ("inbounds", "outbounds")
        for item in config.get(section, [])
        if isinstance(item, dict) and isinstance(item.get("tag"), str)
    }
    api_config = config.get("api")
    if isinstance(api_config, dict) and isinstance(api_config.get("tag"), str):
        existing_tags.add(api_config["tag"])
    for _ in range(100):
        tag = f"in-{secrets.randbelow(90000) + 10000}-{transport.lower()}"
        if tag not in existing_tags:
            break
    else:
        bot.send_message(cid, "❌ Не удалось подобрать уникальный технический Tag.")
        _DRAFTS.pop(cid, None)
        INPUT_REQUEST_MSGS.pop(cid, None)
        return
    resource["tag"] = tag
    resource["port"] = port
    resource_settings = resource.get("settings")
    if not isinstance(resource_settings, dict):
        bot.send_message(cid, "❌ Шаблон содержит некорректные settings.")
        _DRAFTS.pop(cid, None)
        INPUT_REQUEST_MSGS.pop(cid, None)
        return
    for client_key in ("clients", "accounts"):
        if isinstance(resource_settings.get(client_key), list):
            resource_settings[client_key] = []
    draft["tag"] = tag
    draft["name"] = name
    draft["resource"] = resource

    keyboard = types.InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        types.InlineKeyboardButton(
            "✅ Создать вход",
            callback_data=XRAY_RESOURCE_ADD_INBOUND_CONFIRM_CALLBACK,
        ),
        types.InlineKeyboardButton(
            "❌ Отмена", callback_data=XRAY_RESOURCE_ADD_INBOUND_CANCEL_CALLBACK
        ),
    )
    bot.send_message(
        cid,
        "🔎 <b>Предпросмотр входящего подключения</b>\n\n"
        f"Название: <b>{html.escape(name)}</b>\n"
        f"Tag: <code>{html.escape(tag)}</code> (автоматически)\n"
        f"Protocol: <code>{html.escape(str(resource.get('protocol')))}</code>\n"
        f"Listen: <code>{html.escape(str(listen))}</code> · "
        f"Port: <code>{port}</code> <i>(подобран автоматически)</i>\n"
        "Списки clients/accounts очищены.\n\n"
        "Настройки протокола и транспорта будут скопированы из шаблона. "
        "Существующие правила маршрутизации не изменяются.",
        parse_mode="HTML",
        reply_markup=keyboard,
    )
    INPUT_REQUEST_MSGS.pop(cid, None)


def confirm_add_inbound(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    draft = get_owned_draft(_DRAFTS, cid, call)
    if not draft or "resource" not in draft:
        return CallbackResponse(
            "Предпросмотр устарел. Начните создание заново.", show_alert=True
        )
    _DRAFTS.pop(cid, None)
    try:
        result = add_inbound(
            draft["resource"], expected_config=draft["config"]
        )
    except Exception as error:
        _DRAFTS[cid] = draft
        return CallbackResponse(
            f"Inbound не создан: {html.escape(type(error).__name__)}: "
            f"{html.escape(str(error))}",
            show_alert=True,
        )
    try:
        save_inbound_name(draft["tag"], draft["name"])
        metadata_notice = ""
    except Exception:
        metadata_notice = (
            " Название не удалось сохранить; пока отображается технический Tag."
        )
    INPUT_REQUEST_MSGS.pop(cid, None)
    from handlers.admin.xray_resources import show_xray_inbounds

    return show_xray_inbounds(
        bot,
        cid,
        call,
        XRAY_INBOUNDS_CALLBACK,
        notice=(
            f"Inbound «{draft['name']}» создан. "
            f"Резервная копия: {result['backup'] or 'не потребовалась'}."
            f"{metadata_notice}"
        ),
    )


def cancel_add_inbound(bot, cid, call, data):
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
    from handlers.admin.xray_resources import show_xray_inbounds

    return show_xray_inbounds(
        bot,
        cid,
        call,
        XRAY_INBOUNDS_CALLBACK,
        notice="Создание inbound отменено. Конфигурация не изменена.",
    )
