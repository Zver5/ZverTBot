"""Human-readable per-VLESS-user route management."""

import html
import secrets

from telebot import types

from core.access import is_admin
from core.callback_response import CallbackResponse
from services.cascade.formatting import format_registered_cascade_route
from services.cascade.repository import load_registry as load_cascade_registry
from services.xray import config_manager
from services.xray.client_routing import (
    discover_vless_clients,
    inspect_client_outbound_route,
)
from services.xray.client_routing_applier import apply_client_outbound_route
from services.xray.routing_manager import is_local_fallback_rule
from ui.keyboards import add_buttons_two_per_row
from utils.ttl_dict import TTLDict

LIST = "xray:routes:clients"
VIEW_PREFIX = "xray:routes:client:"
SET_PREFIX = "xray:routes:set:"

_TOKENS = TTLDict(ttl=900)


def _new_token(cid, value):
    tokens = _TOKENS.get(cid, {})
    token = secrets.token_hex(6)
    while token in tokens:
        token = secrets.token_hex(6)
    tokens[token] = value
    _TOKENS[cid] = tokens
    return token


def _outbound_label(item):
    tag = item.get("tag", "")
    if tag == "direct":
        return "🌐 Напрямую через этот сервер"
    if tag == "block":
        return "🚫 Блокировка трафика"
    if str(tag).startswith("zvertbot-cascade-"):
        chain_id = tag.removeprefix("zvertbot-cascade-")
        try:
            return format_registered_cascade_route(load_cascade_registry(), chain_id)
        except Exception:
            return "🔀 Каскад"
    protocol = str(item.get("protocol", "выход")).upper()
    settings = item.get("settings", {})
    servers = settings.get("servers", []) if isinstance(settings, dict) else []
    vnext = settings.get("vnext", []) if isinstance(settings, dict) else []
    server = (
        servers[0] if isinstance(servers, list) and servers
        else vnext[0] if isinstance(vnext, list) and vnext
        else None
    )
    if isinstance(server, dict) and isinstance(server.get("address"), str):
        address = server["address"]
        port = server.get("port")
        endpoint = f"{address}:{port}" if port else address
        return f"🌍 {protocol} · {endpoint}"
    return f"🌍 {protocol} · {tag}"


def _client_route(config, client):
    outbounds = config.get("outbounds", [])
    matches = []
    for item in outbounds:
        if not isinstance(item, dict) or not isinstance(item.get("tag"), str):
            continue
        state = inspect_client_outbound_route(
            config, item["tag"], client["name"], client
        )
        if state["route_present"]:
            matches.append((item, state))
    if len(matches) > 1:
        return None, "⚠️ Несколько индивидуальных маршрутов. Требуется проверка."
    if matches:
        item, state = matches[0]
        if state["route_count"] != 1 or not state["effective"]:
            return item, (
                "⚠️ Индивидуальное правило есть, но оно перекрыто другим правилом."
            )
        return item, "Индивидуальный маршрут назначен: " + _outbound_label(item)
    rules = config.get("routing", {}).get("rules", [])
    fallback_tag = next(
        (
            rule.get("outboundTag")
            for rule in rules
            if isinstance(rule, dict)
            and is_local_fallback_rule(config, rule)
            and isinstance(rule.get("outboundTag"), str)
        ),
        None,
    )
    fallback = next(
        (
            item for item in outbounds
            if isinstance(item, dict)
            and isinstance(item.get("tag"), str)
            and item["tag"] == fallback_tag
        ),
        None,
    )
    if fallback is None:
        fallback = next(
            (
                item for item in outbounds
                if isinstance(item, dict) and isinstance(item.get("tag"), str)
            ),
            None,
        )
    if fallback is None:
        return None, "Не найден выход по умолчанию."
    return None, (
        "Индивидуальный маршрут: не назначен. "
        "Базовый выход: "
        f"{_outbound_label(fallback)}"
    )


def _load():
    config = config_manager.load_xray_config()
    if not isinstance(config, dict):
        raise ValueError("Конфигурация Xray должна быть объектом")
    clients = discover_vless_clients(config)
    outbounds = config.get("outbounds", [])
    if not isinstance(outbounds, list) or any(
        not isinstance(item, dict) for item in outbounds
    ):
        raise ValueError("Список исходящих подключений повреждён")
    return config, clients, outbounds


def show_client_routes(bot, cid, call, data=None, notice=None):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    try:
        config, clients, _ = _load()
        summaries = [(client, _client_route(config, client)) for client in clients]
    except Exception as error:
        return CallbackResponse(
            f"Не удалось прочитать маршруты: {html.escape(str(error))}",
            show_alert=True,
        )

    _TOKENS[cid] = {}
    lines = [
        "👥 <b>Маршруты клиентов</b>",
        "",
        "Здесь настраивается индивидуальный выход для клиента. "
        "Сначала Xray проверяет включённые фильтры трафика, затем — "
        "индивидуальный маршрут клиента. Если он не задан, после остальных "
        "правил используется базовый выход.",
    ]
    if notice:
        lines.extend(["", html.escape(notice)])
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    summaries_buttons = []

    if not summaries:
        lines.extend(["", "Пользователей VLESS пока нет."])
    for client, (_assigned, route) in summaries:
        lines.extend([
            "",
            f"👤 <b>{html.escape(client['name'])}</b>",
            f"Маршрут: {html.escape(route)}",
        ])
        token = _new_token(cid, ("view", client["name"]))
        summaries_buttons.append(types.InlineKeyboardButton(
            f"👤 {client['name'][:28]}",
            callback_data="xray:routes:client:" + token,
        ))

    add_buttons_two_per_row(keyboard, [
        *summaries_buttons,
        types.InlineKeyboardButton(
            "🛡 Фильтры трафика", callback_data="xray:routing"
        ),
        types.InlineKeyboardButton("⬅️ Назад", callback_data="xray:resources"),
    ])
    bot.edit_message_text(
        "\n".join(lines), cid, call.message.message_id,
        parse_mode="HTML", reply_markup=keyboard,
    )
    return CallbackResponse()


def show_client_route(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    token = data.removeprefix(VIEW_PREFIX)
    stored = _TOKENS.get(cid, {}).get(token)
    if not stored or stored[0] != "view":
        return CallbackResponse(
            "Список устарел. Откройте его заново.", show_alert=True
        )
    client_name = stored[1]
    try:
        config, clients, outbounds = _load()
        client = next(
            (item for item in clients if item["name"] == client_name), None
        )
        if client is None:
            raise ValueError("Пользователь больше не существует")
        assigned, route_text = _client_route(config, client)
    except Exception as error:
        return CallbackResponse(
            f"Не удалось открыть маршрут: {html.escape(str(error))}",
            show_alert=True,
        )

    lines = [
        f"👤 <b>{html.escape(client_name)}</b>",
        "",
        f"<b>Состояние маршрута:</b> {html.escape(route_text)}",
        "",
        "Порядок обработки каждого соединения:",
        "1. Xray проверяет включённые фильтры трафика (например, блокировку "
        "рекламы или прямой выход для российских ресурсов).",
        "2. Если фильтр подошёл, применяется его действие.",
        "3. Если фильтры не подошли, применяется индивидуальный маршрут клиента.",
        "4. Если индивидуальный маршрут не задан, Xray проверяет остальные "
        "правила, а затем использует базовый выход.",
        "",
        "Совпадение фильтра зависит от адреса, домена и протокола конкретного "
        "соединения. Поэтому на этом экране нельзя заранее показать, "
        "сработает ли фильтр для всего клиента.",
        "",
        "Выберите подключение, чтобы назначить индивидуальный маршрут. "
        "Он действует после включённых фильтров трафика и раньше остальных "
        "правил. Системную блокировку и VPN-каскады здесь изменить нельзя.",
    ]
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    cascade_assigned = (
        assigned is not None
        and str(assigned.get("tag", "")).startswith("zvertbot-cascade-")
    )
    if not cascade_assigned:
        output_buttons = []
        for item in outbounds:
            tag = item.get("tag")
            if (
                not isinstance(tag, str) or not tag
                or tag in {"block", "api"}
                or tag.startswith("zvertbot-cascade-")
            ):
                continue
            token = _new_token(cid, ("set", client_name, tag, True))
            output_buttons.append(
                types.InlineKeyboardButton(
                    (("🌐 Закрепить индивидуально: напрямую" if tag == "direct" else f"Назначить индивидуально: {_outbound_label(item)}"))[:60],
                    callback_data="xray:routes:set:" + token,
                )
            )
        if assigned is not None:
            token = _new_token(cid, ("set", client_name, assigned["tag"], False))
            output_buttons.append(types.InlineKeyboardButton(
                "↩️ Снять индивидуальный маршрут", 
                callback_data="xray:routes:set:" + token,
            ))
        output_buttons.append(types.InlineKeyboardButton(
            "⬅️ Назад", callback_data="xray:routes:clients"
        ))
        add_buttons_two_per_row(keyboard, output_buttons)
    else:
        lines.extend([
            "",
            "Для этого клиента уже назначен VPN-каскад. Изменяйте его "
            "в разделе «VPN-каскады», чтобы не нарушить цепочку подключений.",
        ])
        keyboard.add(
            types.InlineKeyboardButton("⬅️ Назад", callback_data="xray:routes:clients")
        )
    bot.edit_message_text(
        "\n".join(lines), cid, call.message.message_id,
        parse_mode="HTML", reply_markup=keyboard,
    )
    return CallbackResponse()


def set_client_route(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    token = data.removeprefix(SET_PREFIX)
    stored = _TOKENS.get(cid, {}).get(token)
    if not stored or stored[0] != "set":
        return CallbackResponse(
            "Действие устарело. Откройте список заново.", show_alert=True
        )
    _, client_name, outbound_tag, enabled = stored
    try:
        result = apply_client_outbound_route(
            outbound_tag, client_name, enabled=enabled
        )
    except Exception as error:
        return CallbackResponse(
            f"Маршрут не изменён: {html.escape(str(error))}",
            show_alert=True,
        )
    action = (
        f"Для {client_name} назначен маршрут через «{outbound_tag}»."
        if enabled
        else (
            f"Для клиента {client_name} снят индивидуальный маршрут. "
            "Теперь действует общий маршрут."
        )
    )
    if not result["changed"]:
        action = "Маршрут уже был в выбранном состоянии."
    return show_client_routes(bot, cid, call, LIST, notice=action)
