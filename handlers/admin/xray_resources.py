"""Server-wide Xray inbound/outbound inventory and lifecycle UI."""

import html
import secrets
from copy import deepcopy

from telebot import types

from core.access import is_admin
from core.callback_response import CallbackResponse
from core.navigation import (
    XRAY_RESOURCE_ADD_INBOUND_CALLBACK,
    XRAY_RESOURCE_ADD_OUTBOUND_CALLBACK,
    XRAY_RESOURCE_DELETE_CALLBACK_PREFIX,
    XRAY_RESOURCE_DELETE_CONFIRM_CALLBACK_PREFIX,
    XRAY_RESOURCE_EDIT_CALLBACK_PREFIX,
    XRAY_RESOURCE_VIEW_CALLBACK_PREFIX,
    XRAY_RESOURCES_CALLBACK,
)
from services.xray import config_manager
from services.xray.dependencies import (
    build_inbound_removal_candidate,
    build_outbound_removal_candidate,
    inspect_inbound_dependencies,
    inspect_outbound_dependencies,
)
from services.xray.resource_manager import remove_inbound, remove_outbound

_RESOURCE_TOKENS = {}
_DELETE_DRAFTS = {}


def _register_resource_token(cid, resource_type, tag):
    token = f"{resource_type[0]}{secrets.token_hex(4)}"
    _RESOURCE_TOKENS.setdefault(cid, {})[token] = (resource_type, tag)
    return token


def _resolve_resource_token(cid, payload):
    resource_type, separator, token = payload.partition(":")
    if not separator or resource_type not in {"inbound", "outbound"}:
        return None, None
    stored = _RESOURCE_TOKENS.get(cid, {}).get(token)
    if stored is None or stored[0] != resource_type:
        return None, None
    return stored



def _short_tag(tag, limit=24):
    tag = str(tag)
    if len(tag) <= limit:
        return tag
    return f"{tag[:12]}…{tag[-8:]}"


def _resource_button_label(resource, resource_type):
    protocol = str(resource.get("protocol", "unknown"))
    tag = _short_tag(resource.get("tag", "no-tag"))
    if resource_type == "inbound":
        port = resource.get("port")
        endpoint = f":{port}" if port else tag
        return f"📥 {protocol[:10]} · {endpoint}"
    return f"📤 {protocol[:10]} · {tag}"


def _outbound_dependency_lines(report):
    """Describe every outbound reference category without hiding blocked links."""
    counts = (
        ("direct_rules", "прямых routing rules"),
        ("balancer_rules", "правил балансировщиков"),
        ("balancer_fallbacks", "fallbackTag"),
        ("proxy_settings", "proxySettings-зависимостей"),
        ("reverse_portals", "reverse portal"),
        ("api_outbound", "системных api-ссылок"),
    )
    lines = []
    for key, label in counts:
        count = len(report.get(key, []))
        if count:
            lines.append(f"• {label}: {count}")
    selector_count = sum(
        len(item.get("selectors", [])) for item in report.get("balancers", [])
    )
    if selector_count:
        lines.append(f"• selectors балансировщиков: {selector_count}")
    observatory_count = sum(
        len(item.get("selectors", []))
        for item in report.get("observatories", [])
    )
    if observatory_count:
        lines.append(f"• observatory selectors: {observatory_count}")
    return lines


def _resource_label(resource, resource_type):
    tag = html.escape(str(resource.get("tag", "без tag")))
    protocol = html.escape(str(resource.get("protocol", "не указан")))
    if resource_type == "inbound":
        port = resource.get("port")
        listen = resource.get("listen", "0.0.0.0")
        endpoint = (
            f" · {html.escape(str(listen))}:{html.escape(str(port))}"
            if port
            else ""
        )
    else:
        endpoint = ""
    return f"<code>{tag}</code> · {protocol}{endpoint}"


def show_xray_resources(bot, cid, call, data, notice=None):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)

    try:
        config = config_manager.load_xray_config()
        inbounds = config.get("inbounds", [])
        outbounds = config.get("outbounds", [])
        if not isinstance(inbounds, list) or not isinstance(outbounds, list):
            raise ValueError("Секции inbounds/outbounds должны быть списками")
    except Exception as error:
        return CallbackResponse(
            f"Не удалось прочитать конфигурацию Xray: {type(error).__name__}",
            show_alert=True,
        )

    lines = [
        "🧩 <b>Ресурсы Xray · весь сервер</b>",
        "",
        "Управление входящими и исходящими подключениями независимо от каскадов.",
        "",
        f"📥 <b>Inbound ({len(inbounds)})</b>",
    ]
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    _RESOURCE_TOKENS[cid] = {}
    _DELETE_DRAFTS[cid] = {}

    inbound_buttons = []
    outbound_buttons = []

    for index, inbound in enumerate(inbounds):
        if not isinstance(inbound, dict):
            lines.append(f"⚠️ Некорректная запись inbounds[{index}]")
            continue
        tag = inbound.get("tag")
        if not isinstance(tag, str) or not tag:
            lines.append(f"⚠️ Inbound #{index + 1}: отсутствует tag")
            continue
        lines.append(f"• {_resource_label(inbound, 'inbound')}")
        token = _register_resource_token(cid, "inbound", tag)
        inbound_buttons.append(
            types.InlineKeyboardButton(
                _resource_button_label(inbound, "inbound"),
                callback_data=f"{XRAY_RESOURCE_VIEW_CALLBACK_PREFIX}inbound:{token}",
            )
        )

    if inbound_buttons:
        keyboard.add(*inbound_buttons)

    lines.extend(["", f"📤 <b>Outbound ({len(outbounds)})</b>"])
    for index, outbound in enumerate(outbounds):
        if not isinstance(outbound, dict):
            lines.append(f"⚠️ Некорректная запись outbounds[{index}]")
            continue
        tag = outbound.get("tag")
        if not isinstance(tag, str) or not tag:
            lines.append(f"⚠️ Outbound #{index + 1}: отсутствует tag")
            continue
        lines.append(f"• {_resource_label(outbound, 'outbound')}")
        token = _register_resource_token(cid, "outbound", tag)
        outbound_buttons.append(
            types.InlineKeyboardButton(
                _resource_button_label(outbound, "outbound"),
                callback_data=f"{XRAY_RESOURCE_VIEW_CALLBACK_PREFIX}outbound:{token}",
            )
        )

    if outbound_buttons:
        keyboard.add(*outbound_buttons)

    keyboard.add(
        types.InlineKeyboardButton(
            "⚖️ Балансировщики", callback_data="xray:balancers"
        )
    )
    keyboard.add(
        types.InlineKeyboardButton(
            "⚖️ Балансировщики", callback_data="xray:balancers"
        )
    )
    keyboard.add(
        types.InlineKeyboardButton(
            "➕ Добавить inbound", callback_data=XRAY_RESOURCE_ADD_INBOUND_CALLBACK
        ),
        types.InlineKeyboardButton(
            "➕ Добавить outbound", callback_data=XRAY_RESOURCE_ADD_OUTBOUND_CALLBACK
        ),
    )
    if notice:
        lines.insert(1, html.escape(notice))
    keyboard.add(
        types.InlineKeyboardButton("↩️ Назад", callback_data="nav:home")
    )
    bot.edit_message_text(
        "\n".join(lines),
        cid,
        call.message.message_id,
        parse_mode="HTML",
        reply_markup=keyboard,
    )
    return CallbackResponse()


def show_xray_resource(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)

    payload = data.removeprefix(XRAY_RESOURCE_VIEW_CALLBACK_PREFIX)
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
            return CallbackResponse(
                "Ресурс не найден или tag неоднозначен", show_alert=True
            )
        resource = matches[0]
        if resource_type == "inbound":
            report = inspect_inbound_dependencies(config, tag)
            build_inbound_removal_candidate(config, tag)
            blocked = bool(report["reverse_bridges"])
            dependencies = len(report["routing_rules"])
        else:
            report = inspect_outbound_dependencies(config, tag)
            build_outbound_removal_candidate(config, tag)
            blocked = bool(
                report["proxy_settings"]
                or report["balancer_fallbacks"]
                or report["reverse_portals"]
                or report["api_outbound"]
            )
            dependencies = sum(
                len(report[key])
                for key in (
                    "direct_rules",
                    "balancers",
                    "balancer_rules",
                    "balancer_fallbacks",
                    "proxy_settings",
                    "observatories",
                    "reverse_portals",
                    "api_outbound",
                )
            )
    except ValueError as error:
        blocked = True
        dependencies = None
        if "report" not in locals() or not isinstance(report, dict):
            report = {}
        report["error"] = str(error)
        resource = matches[0] if "matches" in locals() and matches else {"tag": tag}
    except Exception as error:
        return CallbackResponse(
            f"Не удалось проверить зависимости: {type(error).__name__}: {error}",
            show_alert=True,
        )

    lines = [
        f"🧩 <b>{'Inbound' if resource_type == 'inbound' else 'Outbound'}</b>",
        "",
        _resource_label(resource, resource_type),
        "",
    ]
    if dependencies is None:
        lines.append(f"⚠️ Удаление заблокировано: {html.escape(report['error'])}")
    elif blocked:
        lines.append(
            "🔒 Удаление заблокировано: ресурс используется служебной зависимостью."
        )
    elif dependencies:
        lines.append(
            f"⚠️ Найдено зависимостей: {dependencies}. "
            "Они будут обработаны вместе с ресурсом."
        )
    else:
        lines.append("✅ Зависимости не обнаружены.")

    if resource_type == "outbound" and isinstance(report, dict):
        detail_lines = _outbound_dependency_lines(report)
        if detail_lines:
            lines.extend(["", "<b>Карта зависимостей</b>", *detail_lines])

    keyboard = types.InlineKeyboardMarkup(row_width=2)
    token = payload.partition(":")[2]
    can_edit = not (
        resource_type == "outbound"
        and isinstance(report, dict)
        and bool(report.get("api_outbound"))
    )
    if can_edit:
        keyboard.add(
            types.InlineKeyboardButton(
                "✏️ Изменить поля",
                callback_data=(
                    f"{XRAY_RESOURCE_EDIT_CALLBACK_PREFIX}{resource_type}:{token}"
                ),
            )
        )
    if not blocked and dependencies is not None:
        keyboard.add(
            types.InlineKeyboardButton(
                "🗑 Удалить ресурс",
                callback_data=(
                    f"{XRAY_RESOURCE_DELETE_CALLBACK_PREFIX}{resource_type}:{token}"
                ),
            )
        )
    keyboard.add(
        types.InlineKeyboardButton(
            "⬅️ К ресурсам",
            callback_data=XRAY_RESOURCES_CALLBACK,
        )
    )
    bot.edit_message_text(
        "\n".join(lines),
        cid,
        call.message.message_id,
        parse_mode="HTML",
        reply_markup=keyboard,
    )
    return CallbackResponse()


def request_xray_resource_delete(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)

    payload = data.removeprefix(XRAY_RESOURCE_DELETE_CALLBACK_PREFIX)
    resource_type, tag = _resolve_resource_token(cid, payload)
    if not tag:
        return CallbackResponse("Некорректный ресурс Xray", show_alert=True)
    token = payload.partition(":")[2]

    try:
        config = config_manager.load_xray_config()
        builder = (
            build_inbound_removal_candidate
            if resource_type == "inbound"
            else build_outbound_removal_candidate
        )
        _candidate, report = builder(config, tag)
        protected = (
            bool(report["reverse_bridges"])
            if resource_type == "inbound"
            else bool(report["proxy_settings"])
        )
        if protected:
            raise ValueError(
                "Ресурс используется служебной зависимостью и не может быть удалён"
            )
        _DELETE_DRAFTS.setdefault(cid, {})[token] = deepcopy(config)
        if resource_type == "inbound":
            impact = (
                f"Будут удалены ссылки из {len(report['routing_rules'])} "
                "routing rules."
            )
        else:
            impact_lines = _outbound_dependency_lines(report)
            impact = (
                "Будут обработаны следующие зависимости:\n"
                + ("\n".join(impact_lines) if impact_lines else "• Ссылок не найдено.")
            )
    except Exception as error:
        return CallbackResponse(
            f"Удаление невозможно: {html.escape(str(error))}",
            show_alert=True,
        )

    keyboard = types.InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        types.InlineKeyboardButton(
            "🗑 Да, удалить",
            callback_data=(
                f"{XRAY_RESOURCE_DELETE_CONFIRM_CALLBACK_PREFIX}{resource_type}:{token}"
            ),
        ),
        types.InlineKeyboardButton(
            "❌ Отмена",
            callback_data=(
                f"{XRAY_RESOURCE_VIEW_CALLBACK_PREFIX}{resource_type}:{token}"
            ),
        ),
    )
    label = html.escape(tag)
    warning = (
        "Клиенты, использующие этот inbound, потеряют вход через него."
        if resource_type == "inbound"
        else "Трафик, направлявшийся этими правилами, изменит маршрут после удаления."
    )
    bot.edit_message_text(
        "⚠️ <b>Подтверждение удаления ресурса Xray</b>\n\n"
        f"Тип: <b>{resource_type}</b>\n"
        f"Tag: <code>{label}</code>\n\n"
        f"{html.escape(impact)}\n"
        f"{warning}\n\n"
        "Конфигурация будет проверена, сохранена транзакционно, "
        "а Xray перезапущен с проверкой состояния и откатом при ошибке. "
        "Продолжить?",
        cid,
        call.message.message_id,
        parse_mode="HTML",
        reply_markup=keyboard,
    )
    return CallbackResponse()


def confirm_xray_resource_delete(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)

    payload = data.removeprefix(XRAY_RESOURCE_DELETE_CONFIRM_CALLBACK_PREFIX)
    resource_type, tag = _resolve_resource_token(cid, payload)
    if not tag:
        return CallbackResponse("Некорректный ресурс Xray", show_alert=True)
    token = payload.partition(":")[2]

    expected_config = _DELETE_DRAFTS.get(cid, {}).pop(token, None)
    if expected_config is None:
        return CallbackResponse(
            "Предпросмотр устарел. Откройте ресурс и повторите удаление.",
            show_alert=True,
        )

    try:
        result = (
            remove_inbound(tag, expected_config=expected_config)
            if resource_type == "inbound"
            else remove_outbound(tag, expected_config=expected_config)
        )
    except Exception as error:
        return CallbackResponse(
            f"Ресурс не удалён: {html.escape(type(error).__name__)}: "
            f"{html.escape(str(error))}",
            show_alert=True,
        )

    return show_xray_resources(
        bot,
        cid,
        call,
        XRAY_RESOURCES_CALLBACK,
        notice=(
            f"{resource_type.capitalize()} {tag} удалён. "
            f"Резервная копия: {result['backup'] or 'не потребовалась'}"
        ),
    )
