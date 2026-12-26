"""Server-wide Xray inbound/outbound inventory and lifecycle UI."""

import html
import secrets
from copy import deepcopy

from telebot import types

from core.access import is_admin
from core.callback_response import CallbackResponse
from core.navigation import (
    CASCADE_CHAIN_VIEW_CALLBACK_PREFIX,
    XRAY_INBOUNDS_CALLBACK,
    XRAY_OUTBOUNDS_CALLBACK,
    XRAY_RESOURCE_ADD_INBOUND_CALLBACK,
    XRAY_RESOURCE_ADD_OUTBOUND_CALLBACK,
    XRAY_RESOURCE_DELETE_CALLBACK_PREFIX,
    XRAY_RESOURCE_DELETE_CONFIRM_CALLBACK_PREFIX,
    XRAY_RESOURCE_EDIT_CALLBACK_PREFIX,
    XRAY_RESOURCE_VIEW_CALLBACK_PREFIX,
    XRAY_RESOURCES_CALLBACK,
)
from services.cascade.repository import load_registry as load_cascade_registry
from services.xray import config_manager
from services.xray.dependencies import (
    build_inbound_removal_candidate,
    build_outbound_removal_candidate,
    inspect_inbound_dependencies,
    inspect_outbound_dependencies,
)
from services.xray.inbound_registry import delete_inbound_name
from services.xray.inbound_registry import load_registry as load_inbound_registry
from services.xray.resource_manager import remove_inbound, remove_outbound
from ui.keyboards import add_buttons_two_per_row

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


def _api_inbound(config, resource):
    api = config.get("api")
    api_tag = api.get("tag") if isinstance(api, dict) else None
    tag = resource.get("tag")
    return (api_tag is not None and tag == api_tag) or (
        tag == "api" and resource.get("protocol") == "dokodemo-door"
    )


def _primary_vpn_inbound(resource):
    """Identify the bot's main VLESS client entry point."""
    return (
        isinstance(resource, dict)
        and resource.get("protocol") == "vless"
        and resource.get("port") == 2097
    )


def _system_outbound(resource):
    return resource.get("tag") in {"direct", "block"}


def _has_external_outbound_templates(config):
    api = config.get("api")
    api_tag = api.get("tag") if isinstance(api, dict) else None
    return any(
        isinstance(item, dict)
        and isinstance(item.get("tag"), str)
        and item["tag"].strip()
        and item["tag"] == item["tag"].strip()
        and item["tag"] != api_tag
        and item["tag"] not in {"direct", "block"}
        and not item["tag"].startswith("zvertbot-cascade-")
        and isinstance(item.get("protocol"), str)
        for item in config.get("outbounds", [])
    )


def _cascade_outbound(resource):
    tag = resource.get("tag")
    return isinstance(tag, str) and tag.startswith("zvertbot-cascade-")


def _cascade_country_flag(node):
    """Return a flag for an ISO country code, or a neutral server marker."""
    location = str(node.get("location", "")).strip().upper()
    if len(location) == 2 and location.isalpha() and location.isascii():
        return "".join(chr(127397 + ord(letter)) for letter in location)
    return "🖥"


def _cascade_display_names(resources):
    """Resolve cascade IDs to flagged entry and exit server names."""
    names = {}
    try:
        registry = load_cascade_registry()
        chains = registry.get("chains", {})
        nodes = registry.get("nodes", {})
        for resource in resources:
            tag = resource.get("tag", "")
            if not _cascade_outbound(resource):
                continue
            chain_id = tag.removeprefix("zvertbot-cascade-")
            chain = chains.get(chain_id)
            if not isinstance(chain, dict):
                continue
            node_ids = chain.get("node_ids", [])
            if isinstance(node_ids, list) and len(node_ids) >= 2:
                entry = nodes.get(node_ids[0], {})
                exit_node = nodes.get(node_ids[1], {})
                entry_name = entry.get("name") if isinstance(entry, dict) else None
                exit_name = (
                    exit_node.get("name") if isinstance(exit_node, dict) else None
                )
                if entry_name and exit_name:
                    names[tag] = (
                        f"{_cascade_country_flag(entry)} {entry_name} → "
                        f"{_cascade_country_flag(exit_node)} {exit_name}"
                    )
                    continue
            if isinstance(chain.get("name"), str):
                names[tag] = chain["name"]
    except Exception:
        pass
    return names


def _resource_button_label(
    resource, resource_type, *, config=None, cascade_names=None, inbound_names=None
):
    protocol = str(resource.get("protocol", "unknown")).upper()
    tag = str(resource.get("tag", "no-tag"))
    if resource_type == "inbound":
        if config is not None and _api_inbound(config, resource):
            return "🛠 Служебный API"
        port = resource.get("port")
        display_name = (inbound_names or {}).get(tag, tag)
        if port:
            return f"⬇️ {str(display_name)[:22]} · {protocol} · {port}"
        return f"⬇️ {str(display_name)[:28]}"
    if tag == "direct":
        return "🔒 ⬆️ direct · freedom 🌐 Прямое подключение"
    if tag == "block":
        return "🔒 ⬆️ block · blackhole 🚫 Блокировка трафика"
    if _cascade_outbound(resource):
        name = (cascade_names or {}).get(tag)
        if name:
            return f"⬆️ Каскад · {name[:24]}"
        return f"⬆️ Каскад · {_short_tag(tag.removeprefix('zvertbot-cascade-'), 18)}"
    settings = resource.get("settings", {})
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
        return f"⬆️ {protocol} · {_short_tag(endpoint, 22)}"
    return f"⬆️ {protocol} · {_short_tag(tag, 22)}"


def _outbound_dependency_lines(report):
    """Describe every outbound reference category in administrator language."""
    labels = (
        ("direct_rules", "Правила, направляющие трафик сюда"),
        ("balancer_rules", "Правила через балансировщик"),
        ("balancer_fallbacks", "Резервные назначения балансировщика"),
        ("proxy_settings", "Подключения, зависящие от этого выхода"),
        ("reverse_portals", "Служебные reverse portal"),
        ("api_outbound", "Ссылки системного API"),
    )
    lines = []
    for key, label in labels:
        count = len(report.get(key, []))
        if count:
            lines.append(f"• {label}: {count}")
    selector_count = sum(
        len(item.get("selectors", [])) for item in report.get("balancers", [])
    )
    if selector_count:
        lines.append(
            f"• Совпадений в списках балансировщиков: {selector_count}"
        )
    observatory_count = sum(
        len(item.get("selectors", []))
        for item in report.get("observatories", [])
    )
    if observatory_count:
        lines.append(
            "• Проверок доступности, использующих этот выход: "
            f"{observatory_count}"
        )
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
        name = load_inbound_registry()["names"].get(str(resource.get("tag", "")))
        if name:
            return (
                f"<b>{html.escape(name)}</b> · {protocol}{endpoint} "
                f"· Tag: <code>{tag}</code>"
            )
    else:
        endpoint = ""
    return f"<code>{tag}</code> · {protocol}{endpoint}"


def _resource_intro(resource, resource_type, config):
    if resource_type == "inbound":
        if _api_inbound(config, resource):
            return (
                "Служебный вход Xray API. Нужен боту для управления Xray; "
                "удаление и редактирование через этот раздел запрещены."
            )
        if _primary_vpn_inbound(resource):
            return (
                "Основной вход VPN-клиентов ZverTBot. Через него подключаются "
                "клиенты сервера; удаление отключит их от VPN."
            )
        return "Принимает входящие подключения VPN-клиентов на этом сервере."
    if _system_outbound(resource):
        return (
            "Системный выход Xray. Используется для прямого подключения."
            if resource.get("tag") == "direct"
            else "Системный выход Xray для блокировки трафика."
        )
    if _cascade_outbound(resource):
        return (
            "Исходящее подключение, которым управляет VPN-каскад. "
            "Изменяйте и удаляйте его только в разделе каскадов."
        )
    return (
        "Исходящее подключение. Само по себе не направляет трафик: "
        "для использования нужен маршрут."
    )


def show_xray_resources(bot, cid, call, data, notice=None):
    """Show a concise, user-oriented overview of server routing."""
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

    _RESOURCE_TOKENS[cid] = {}
    _DELETE_DRAFTS[cid] = {}
    try:
        inbound_names = load_inbound_registry()["names"]
        names_unavailable = False
    except Exception:
        inbound_names = {}
        names_unavailable = True
    user_inbounds = [
        item for item in inbounds
        if isinstance(item, dict) and not _api_inbound(config, item)
    ]
    cascade_outbounds = [
        item for item in outbounds
        if isinstance(item, dict) and _cascade_outbound(item)
    ]
    cascade_names = _cascade_display_names(cascade_outbounds)

    lines = [
        "🚦 <b>Маршрутизация сервера</b>",
        "",
        "Здесь настраивается, как пользователи подключаются к серверу "
        "и куда направляется их трафик.",
        "",
        f"⬇️ <b>Входящие подключения ({len(user_inbounds)})</b>",
    ]
    for index, item in enumerate(user_inbounds, start=1):
        protocol = html.escape(str(item.get("protocol", "не указан")).upper())
        port = html.escape(str(item.get("port", "—")))
        tag = str(item.get("tag", "без tag"))
        name = inbound_names.get(tag, tag)
        lines.extend([
            f"{index}. Имя: <b>{html.escape(name)}</b>",
            f"   Протокол: {protocol}",
            f"   Порт: <code>{port}</code>",
            f"   Tag: <code>{html.escape(tag)}</code>",
            "",
        ])
    if lines[-1] == "":
        lines.pop()
    if not user_inbounds:
        lines.append("Пока нет входящих подключений.")

    lines.extend(["", f"🔗 <b>Каскады ({len(cascade_outbounds)})</b>"])
    if cascade_outbounds:
        for index, item in enumerate(cascade_outbounds, start=1):
            name = cascade_names.get(item.get("tag"))
            lines.append(
                f"{index}. {html.escape(name or 'Каскад без названия')}"
            )
    else:
        lines.append(
            "Пока каскадов нет. Создайте их в разделе VPN-каскады."
        )

    if names_unavailable:
        lines.extend(["", "⚠️ Реестр названий недоступен; показаны технические Tag."])
    if notice:
        lines.extend(["", f"ℹ️ {html.escape(notice)}"])

    keyboard = types.InlineKeyboardMarkup(row_width=2)
    add_buttons_two_per_row(keyboard, [
        types.InlineKeyboardButton(
            "⬇️ Входящие подключения", callback_data="xray:inbounds"
        ),
        types.InlineKeyboardButton(
            "⬆️ Исходящие подключения", callback_data=XRAY_OUTBOUNDS_CALLBACK
        ),
        types.InlineKeyboardButton(
            "👥 Маршруты пользователей", callback_data="xray:routes:clients"
        ),
        types.InlineKeyboardButton(
            "🚦 Правила", callback_data="xray:routing:rules"
        ),
        types.InlineKeyboardButton("⬅️ Назад", callback_data="nav:home"),
    ])
    bot.edit_message_text(
        "\n".join(lines),
        cid,
        call.message.message_id,
        parse_mode="HTML",
        reply_markup=keyboard,
    )
    return CallbackResponse()


def show_xray_outbounds(bot, cid, call, data, notice=None):
    """Show all outbound resources and expose their safe detail workflows."""
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    try:
        config = config_manager.load_xray_config()
        if not isinstance(config, dict):
            raise ValueError("Конфигурация Xray должна быть объектом")
        outbounds = config.get("outbounds", [])
        if not isinstance(outbounds, list) or any(
            not isinstance(item, dict) for item in outbounds
        ):
            raise ValueError("Секция outbounds должна быть списком объектов")
    except Exception as error:
        return CallbackResponse(
            f"Не удалось прочитать исходящие подключения: {html.escape(str(error))}",
            show_alert=True,
        )

    _RESOURCE_TOKENS[cid] = {}
    cascade_names = _cascade_display_names(outbounds)
    lines = [
        f"⬆️ <b>Исходящие подключения ({len(outbounds)})</b>",
        "",
        "Выходы, через которые Xray отправляет трафик. Системные ресурсы "
        "доступны только для просмотра; каскадные открываются через "
        "кнопку управления каскадом.",
    ]
    if notice:
        lines.extend(["", html.escape(notice)])

    keyboard = types.InlineKeyboardMarkup(row_width=2)
    resource_buttons = []
    cascade_buttons = []
    for index, item in enumerate(outbounds):
        tag = item.get("tag")
        if not isinstance(tag, str) or not tag.strip():
            lines.extend([
                "",
                f"⚠️ Некорректный outbound #{index + 1}: отсутствует tag",
            ])
            continue
        label = _resource_button_label(
            item, "outbound", config=config, cascade_names=cascade_names
        )
        lines.extend(["", f"{index + 1}. {html.escape(label)}"])
        api = config.get("api")
        api_tag = api.get("tag") if isinstance(api, dict) else None
        read_only = (
            _system_outbound(item)
            or _cascade_outbound(item)
            or tag == api_tag
        )
        if _cascade_outbound(item):
            chain_id = tag.removeprefix("zvertbot-cascade-")
            if tag in cascade_names:
                cascade_buttons.append(types.InlineKeyboardButton(
                    f"🔗 Управлять каскадом · {label.removeprefix('⬆️ Каскад · ')[:32]}",
                    callback_data=CASCADE_CHAIN_VIEW_CALLBACK_PREFIX + chain_id,
                ))
        elif not read_only:
            token = _register_resource_token(cid, "outbound", tag)
            resource_buttons.append(types.InlineKeyboardButton(
                label[:60],
                callback_data=f"{XRAY_RESOURCE_VIEW_CALLBACK_PREFIX}outbound:{token}",
            ))

    if not outbounds:
        lines.extend(["", "Пока нет исходящих подключений."])
    actions = [*resource_buttons, *cascade_buttons]
    if _has_external_outbound_templates(config):
        actions.append(types.InlineKeyboardButton(
            "➕ Добавить", callback_data=XRAY_RESOURCE_ADD_OUTBOUND_CALLBACK
        ))
    actions.append(types.InlineKeyboardButton(
        "⬅️ Назад", callback_data=XRAY_RESOURCES_CALLBACK
    ))
    add_buttons_two_per_row(keyboard, actions)
    bot.edit_message_text(
        "\n".join(lines), cid, call.message.message_id,
        parse_mode="HTML", reply_markup=keyboard,
    )
    return CallbackResponse()


def _load_user_inbounds():
    config = config_manager.load_xray_config()
    inbounds = config.get("inbounds", [])
    if not isinstance(inbounds, list):
        raise ValueError("Секция inbounds должна быть списком")
    return config, [
        item for item in inbounds
        if isinstance(item, dict) and not _api_inbound(config, item)
    ]


def show_xray_inbounds(bot, cid, call, data, notice=None):
    """Dedicated inbound inventory and management menu."""
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    try:
        _config, inbounds = _load_user_inbounds()
    except Exception as error:
        return CallbackResponse(
            f"Не удалось прочитать входящие подключения: {html.escape(str(error))}",
            show_alert=True,
        )
    _RESOURCE_TOKENS[cid] = {}
    try:
        inbound_names = load_inbound_registry()["names"]
        names_unavailable = False
    except Exception:
        inbound_names = {}
        names_unavailable = True
    lines = [
        f"⬇️ <b>Входящие подключения ({len(inbounds)})</b>",
        "",
        "Входы, на которых сервер принимает подключения VPN-клиентов.",
        "",
    ]
    for item in inbounds:
        tag = str(item.get("tag", "без tag"))
        name = inbound_names.get(tag, tag)
        protocol = html.escape(str(item.get("protocol", "не указан")).upper())
        port = html.escape(str(item.get("port", "—")))
        lines.extend([
            f"⬇️ <b>{html.escape(name)}</b>",
            f"  Протокол: {protocol} · Порт: <code>{port}</code>",
            f"  Tag: <code>{html.escape(tag)}</code>",
            "",
        ])
    if lines[-1] == "":
        lines.pop()
    if not inbounds:
        lines.append("Пока нет входящих подключений.")
    if names_unavailable:
        lines.extend(["", "⚠️ Реестр названий недоступен; показаны технические Tag."])
    if notice:
        lines.extend(["", f"ℹ️ {html.escape(notice)}"])
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    add_buttons_two_per_row(keyboard, [
        types.InlineKeyboardButton(
            "➕ Добавить", callback_data=XRAY_RESOURCE_ADD_INBOUND_CALLBACK
        ),
        types.InlineKeyboardButton(
            "🗑 Удалить", callback_data="xray:inbounds:delete"
        ),
        types.InlineKeyboardButton("⬅️ Назад", callback_data=XRAY_RESOURCES_CALLBACK),
    ])
    bot.edit_message_text(
        "\n".join(lines), cid, call.message.message_id,
        parse_mode="HTML", reply_markup=keyboard,
    )
    return CallbackResponse()


def show_xray_inbound_delete_list(bot, cid, call, data):
    """Offer only deletable user inbounds; protected entries remain informational."""
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    try:
        config, inbounds = _load_user_inbounds()
    except Exception as error:
        return CallbackResponse(
            f"Не удалось прочитать входящие подключения: {html.escape(str(error))}",
            show_alert=True,
        )
    _RESOURCE_TOKENS[cid] = {}
    lines = [
        "🗑 <b>Удаление входящего подключения</b>",
        "",
        "Выберите подключение. Перед удалением бот проверит зависимости "
        "и покажет, какие правила маршрутизации будут затронуты.",
    ]
    try:
        inbound_names = load_inbound_registry()["names"]
    except Exception:
        inbound_names = {}
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    resource_buttons = []
    deletable = []
    for item in inbounds:
        tag = item.get("tag")
        if not isinstance(tag, str) or not tag:
            continue
        token = _register_resource_token(cid, "inbound", tag)
        deletable.append(item)
        resource_buttons.append(types.InlineKeyboardButton(
            _resource_button_label(
                item, "inbound", config=config, inbound_names=inbound_names
            ),
            callback_data=f"{XRAY_RESOURCE_DELETE_CALLBACK_PREFIX}inbound:{token}",
        ))
    if not deletable:
        lines.extend(["", "Нет входящих подключений, доступных для удаления."])
    add_buttons_two_per_row(keyboard, [
        *resource_buttons,
        types.InlineKeyboardButton("⬅️ Назад", callback_data="xray:inbounds"),
    ])
    bot.edit_message_text(
        "\n".join(lines), cid, call.message.message_id,
        parse_mode="HTML", reply_markup=keyboard,
    )
    return CallbackResponse()


def show_xray_resource(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)

    payload = data.removeprefix(XRAY_RESOURCE_VIEW_CALLBACK_PREFIX)
    resource_type, tag = _resolve_resource_token(cid, payload)
    if not tag:
        return CallbackResponse("Некорректный ресурс Xray", show_alert=True)

    is_api = False
    is_cascade = False
    is_system = False
    try:
        config = config_manager.load_xray_config()
        section = "inbounds" if resource_type == "inbound" else "outbounds"
        matches = [
            item for item in config.get(section, [])
            if isinstance(item, dict) and item.get("tag") == tag
        ]
        if len(matches) != 1:
            return CallbackResponse(
                "Ресурс не найден или tag неоднозначен",
                show_alert=True,
            )
        resource = matches[0]
        is_api = resource_type == "inbound" and _api_inbound(config, resource)
        is_primary_inbound = (
            resource_type == "inbound" and _primary_vpn_inbound(resource)
        )
        is_cascade = resource_type == "outbound" and _cascade_outbound(resource)
        is_system = is_api or is_primary_inbound or (
            resource_type == "outbound" and _system_outbound(resource)
        )
        if resource_type == "inbound":
            report = inspect_inbound_dependencies(config, tag)
            build_inbound_removal_candidate(config, tag)
            blocked = bool(report["reverse_bridges"]) or is_api
            dependencies = len(report["routing_rules"])
        else:
            report = inspect_outbound_dependencies(config, tag)
            is_system = is_system or bool(report["api_outbound"])
            build_outbound_removal_candidate(config, tag)
            blocked = bool(
                report["proxy_settings"]
                or report["balancer_fallbacks"]
                or report["reverse_portals"]
                or report["api_outbound"]
                or is_system
                or is_cascade
            )
            dependencies = sum(
                len(report[key])
                for key in (
                    "direct_rules", "balancers", "balancer_rules",
                    "balancer_fallbacks", "proxy_settings", "observatories",
                    "reverse_portals", "api_outbound",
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

    resource_title = (
        "Входящее подключение"
        if resource_type == "inbound"
        else "Исходящее подключение"
    )
    lines = [
        f"🧩 <b>{resource_title}</b>",
        "",
        _resource_label(resource, resource_type),
        "",
        html.escape(_resource_intro(resource, resource_type, config)),
        "",
    ]
    if is_api:
        lines.append(
            "🔒 Служебный ресурс. Его нельзя изменять или удалять из общего списка."
        )
    elif is_primary_inbound:
        lines.append(
            "✏️ Редактирование основного VPN-входа отключено. "
            "Удалить его можно в меню «Входящие подключения»."
        )
    elif is_cascade:
        lines.append(
            "🔗 Это подключение принадлежит VPN-каскаду. Его параметры и "
            "маршруты пользователей изменяются в карточке каскада."
        )
    elif is_system:
        lines.append("🔒 Системный ресурс. Изменение и удаление здесь отключены.")
    elif dependencies is None:
        lines.append(
            "⚠️ Невозможно безопасно проверить зависимости: "
            f"{html.escape(report['error'])}"
        )
    elif blocked:
        lines.append(
            "🔒 Удаление заблокировано: ресурс используется служебной зависимостью."
        )
    elif dependencies:
        if resource_type == "inbound":
            lines.append(
                f"⚠️ При удалении будут удалены ссылки на этот вход в {dependencies} "
                "правилах маршрутизации. Если правило использует другие входы, "
                "они сохранятся."
            )
        else:
            lines.append(
                f"⚠️ Найдено {dependencies} связанных элементов. "
                "Их состав показан ниже."
            )
    else:
        lines.append("✅ Связанные правила и компоненты не найдены.")

    if resource_type == "outbound" and isinstance(report, dict):
        detail_lines = _outbound_dependency_lines(report)
        if detail_lines:
            lines.extend(["", "<b>Что будет затронуто</b>", *detail_lines])

    keyboard = types.InlineKeyboardMarkup(row_width=2)
    token = payload.partition(":")[2]
    action_buttons = []
    if resource_type == "outbound" and is_cascade:
        chain_id = tag.removeprefix("zvertbot-cascade-")
        if tag in _cascade_display_names([resource]):
            action_buttons.append(types.InlineKeyboardButton(
                "🔗 Управлять каскадом",
                callback_data=CASCADE_CHAIN_VIEW_CALLBACK_PREFIX + chain_id,
            ))
    if (
        resource_type == "outbound"
        and not is_cascade
        and not is_api
        and not is_system
        and not blocked
    ):
        action_buttons.extend([
            types.InlineKeyboardButton(
                "✏️ Изменить",
                callback_data=(
                    f"{XRAY_RESOURCE_EDIT_CALLBACK_PREFIX}{resource_type}:{token}"
                ),
            ),
            types.InlineKeyboardButton(
                "🗑 Удалить",
                callback_data=(
                    f"{XRAY_RESOURCE_DELETE_CALLBACK_PREFIX}{resource_type}:{token}"
                ),
            ),
        ])
    elif (
        resource_type == "outbound"
        and not is_cascade
        and not is_api
        and not is_system
    ):
        action_buttons.append(types.InlineKeyboardButton(
            "✏️ Изменить",
            callback_data=(
                f"{XRAY_RESOURCE_EDIT_CALLBACK_PREFIX}{resource_type}:{token}"
            ),
        ))
    action_buttons.append(types.InlineKeyboardButton(
        "⬅️ Назад", callback_data=XRAY_RESOURCES_CALLBACK
    ))
    add_buttons_two_per_row(keyboard, action_buttons)
    bot.edit_message_text(
        "\n".join(lines), cid, call.message.message_id,
        parse_mode="HTML", reply_markup=keyboard,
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
        section = "inbounds" if resource_type == "inbound" else "outbounds"
        matches = [
            item for item in config.get(section, [])
            if isinstance(item, dict) and item.get("tag") == tag
        ]
        if len(matches) != 1:
            raise ValueError("Ресурс не найден или tag неоднозначен")
        resource = matches[0]
        if resource_type == "inbound" and _api_inbound(config, resource):
            raise ValueError("Служебный API нельзя удалять из общего списка ресурсов")
        if resource_type == "outbound" and _system_outbound(resource):
            raise ValueError("Системный выход нельзя удалять из общего списка ресурсов")
        if resource_type == "outbound" and _cascade_outbound(resource):
            raise ValueError(
                "Каскадным подключением нужно управлять в разделе каскадов"
            )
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
                "правил маршрутизации."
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
                "xray:inbounds"
                if resource_type == "inbound"
                else f"{XRAY_RESOURCE_VIEW_CALLBACK_PREFIX}{resource_type}:{token}"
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
        current = config_manager.load_xray_config()
        section = "inbounds" if resource_type == "inbound" else "outbounds"
        matches = [
            item for item in current.get(section, [])
            if isinstance(item, dict) and item.get("tag") == tag
        ]
        if len(matches) != 1:
            raise ValueError("Ресурс не найден или tag неоднозначен")
        resource = matches[0]
        if resource_type == "inbound" and _api_inbound(current, resource):
            raise ValueError("Служебный API нельзя удалять из общего списка ресурсов")
        if resource_type == "outbound" and (
            _system_outbound(resource) or _cascade_outbound(resource)
        ):
            raise ValueError("Этот исходящий ресурс нельзя удалять из общего списка")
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

    if resource_type == "inbound":
        try:
            delete_inbound_name(tag)
        except Exception:
            pass
        return show_xray_inbounds(
            bot, cid, call, XRAY_INBOUNDS_CALLBACK,
            notice=(
                f"Inbound {tag} удалён. "
                f"Резервная копия: {result['backup'] or 'не потребовалась'}"
            ),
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
