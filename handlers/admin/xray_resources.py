"""Server-wide Xray inbound/outbound inventory and lifecycle UI."""

import html

from telebot import types

from core.access import is_admin
from core.callback_response import CallbackResponse
from core.navigation import (
    XRAY_RESOURCES_CALLBACK,
    XRAY_RESOURCE_DELETE_CALLBACK_PREFIX,
    XRAY_RESOURCE_DELETE_CONFIRM_CALLBACK_PREFIX,
    XRAY_RESOURCE_VIEW_CALLBACK_PREFIX,
)
from services.xray import config_manager
from services.xray.dependencies import (
    build_inbound_removal_candidate,
    build_outbound_removal_candidate,
)
from services.xray.resource_manager import remove_inbound, remove_outbound


def _keyboard():
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        types.InlineKeyboardButton(
            "↩️ Назад",
            callback_data=XRAY_RESOURCES_CALLBACK,
        )
    )
    return keyboard


def _resource_label(resource, resource_type):
    tag = html.escape(str(resource.get("tag", "без tag")))
    protocol = html.escape(str(resource.get("protocol", "не указан")))
    if resource_type == "inbound":
        port = resource.get("port")
        listen = resource.get("listen", "0.0.0.0")
        endpoint = f" · {html.escape(str(listen))}:{html.escape(str(port))}" if port else ""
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
    keyboard = types.InlineKeyboardMarkup(row_width=1)

    for index, inbound in enumerate(inbounds):
        if not isinstance(inbound, dict):
            lines.append(f"⚠️ Некорректная запись inbounds[{index}]")
            continue
        tag = inbound.get("tag")
        if not isinstance(tag, str) or not tag:
            lines.append(f"⚠️ Inbound #{index + 1}: отсутствует tag")
            continue
        lines.append(f"• {_resource_label(inbound, 'inbound')}")
        keyboard.add(
            types.InlineKeyboardButton(
                f"📥 {tag[:35]}",
                callback_data=f"{XRAY_RESOURCE_VIEW_CALLBACK_PREFIX}inbound:{tag}",
            )
        )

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
        keyboard.add(
            types.InlineKeyboardButton(
                f"📤 {tag[:35]}",
                callback_data=f"{XRAY_RESOURCE_VIEW_CALLBACK_PREFIX}outbound:{tag}",
            )
        )

    if notice:
        lines.insert(1, html.escape(notice))
    keyboard.add(
        types.InlineKeyboardButton("↩️ Назад", callback_data="nav:home")
    )
    bot.edit_message_text(
        "\\n".join(lines),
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
    resource_type, separator, tag = payload.partition(":")
    if not separator or resource_type not in {"inbound", "outbound"} or not tag:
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
            return CallbackResponse("Ресурс не найден или tag неоднозначен", show_alert=True)
        resource = matches[0]
        if resource_type == "inbound":
            _, report = build_inbound_removal_candidate(config, tag)
            blocked = bool(report["api"])
            dependencies = len(report["routing_rules"])
        else:
            _, report = build_outbound_removal_candidate(config, tag)
            blocked = bool(report["proxy_settings"])
            dependencies = (
                len(report["direct_rules"])
                + len(report["balancers"])
                + len(report["balancer_rules"])
                + len(report["observatories"])
            )
    except ValueError as error:
        blocked = True
        dependencies = None
        report = {"error": str(error)}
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
        lines.append("🔒 Удаление заблокировано: ресурс используется служебной зависимостью.")
    elif dependencies:
        lines.append(f"⚠️ Найдено зависимостей: {dependencies}. Они будут обработаны вместе с ресурсом.")
    else:
        lines.append("✅ Зависимости не обнаружены.")

    keyboard = types.InlineKeyboardMarkup(row_width=2)
    if not blocked and dependencies is not None:
        keyboard.add(
            types.InlineKeyboardButton(
                "🗑 Удалить ресурс",
                callback_data=(
                    f"{XRAY_RESOURCE_DELETE_CALLBACK_PREFIX}{resource_type}:{tag}"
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
        "\\n".join(lines),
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
    resource_type, separator, tag = payload.partition(":")
    if not separator or resource_type not in {"inbound", "outbound"} or not tag:
        return CallbackResponse("Некорректный ресурс Xray", show_alert=True)

    try:
        config = config_manager.load_xray_config()
        builder = (
            build_inbound_removal_candidate
            if resource_type == "inbound"
            else build_outbound_removal_candidate
        )
        _candidate, report = builder(config, tag)
        if resource_type == "inbound":
            impact = f"Будут удалены ссылки из {len(report['routing_rules'])} routing rules."
        else:
            impact = (
                f"Будут очищены {len(report['direct_rules'])} прямых routing rules, "
                f"{len(report['balancers'])} selectors балансировщиков, "
                f"{len(report['balancer_rules'])} balancer rules и "
                f"{len(report['observatories'])} observatory references."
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
                f"{XRAY_RESOURCE_DELETE_CONFIRM_CALLBACK_PREFIX}{resource_type}:{tag}"
            ),
        ),
        types.InlineKeyboardButton(
            "❌ Отмена",
            callback_data=f"{XRAY_RESOURCE_VIEW_CALLBACK_PREFIX}{resource_type}:{tag}",
        ),
    )
    label = html.escape(tag)
    warning = (
        "Клиенты, использующие этот inbound, потеряют вход через него."
        if resource_type == "inbound"
        else "Трафик, направлявшийся этими правилами, изменит маршрут после удаления."
    )
    bot.edit_message_text(
        "⚠️ <b>Подтверждение удаления ресурса Xray</b>\\n\\n"
        f"Тип: <b>{resource_type}</b>\\n"
        f"Tag: <code>{label}</code>\\n\\n"
        f"{html.escape(impact)}\\n"
        f"{warning}\\n\\n"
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
    resource_type, separator, tag = payload.partition(":")
    if not separator or resource_type not in {"inbound", "outbound"} or not tag:
        return CallbackResponse("Некорректный ресурс Xray", show_alert=True)

    try:
        result = (
            remove_inbound(tag)
            if resource_type == "inbound"
            else remove_outbound(tag)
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
