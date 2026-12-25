"""Server-wide Xray inbound/outbound inventory and lifecycle UI."""

import html
import secrets
from copy import deepcopy

from telebot import types

from core.access import is_admin
from core.callback_response import CallbackResponse
from core.navigation import (
    CASCADE_CHAINS_CALLBACK,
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


def _api_inbound(config, resource):
    api = config.get("api")
    api_tag = api.get("tag") if isinstance(api, dict) else None
    tag = resource.get("tag")
    return tag == api_tag or (
        tag == "api" and resource.get("protocol") == "dokodemo-door"
    )


def _system_outbound(resource):
    return resource.get("tag") in {"direct", "block"}


def _cascade_outbound(resource):
    tag = resource.get("tag")
    return isinstance(tag, str) and tag.startswith("zvertbot-cascade-")


def _cascade_display_names(resources):
    """Resolve cascade outbound IDs to names without breaking the inventory."""
    names = {}
    try:
        chains = load_cascade_registry().get("chains", {})
        for resource in resources:
            tag = resource.get("tag", "")
            if not _cascade_outbound(resource):
                continue
            chain_id = tag.removeprefix("zvertbot-cascade-")
            chain = chains.get(chain_id)
            if isinstance(chain, dict) and isinstance(chain.get("name"), str):
                names[tag] = chain["name"]
    except Exception:
        pass
    return names


def _resource_button_label(
    resource, resource_type, *, config=None, cascade_names=None
):
    protocol = str(resource.get("protocol", "unknown")).upper()
    tag = str(resource.get("tag", "no-tag"))
    if resource_type == "inbound":
        if config is not None and _api_inbound(config, resource):
            return "🛠 Служебный API"
        port = resource.get("port")
        if port:
            return f"📥 {protocol} · порт {port}"
        return f"📥 {protocol} · {_short_tag(tag)}"
    if tag == "direct":
        return "🌐 Прямое подключение"
    if tag == "block":
        return "🚫 Блокировка трафика"
    if _cascade_outbound(resource):
        name = (cascade_names or {}).get(tag)
        if name:
            return f"🔗 Каскад · {name[:24]}"
        return f"🔗 Каскад · {_short_tag(tag.removeprefix('zvertbot-cascade-'), 18)}"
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
        return f"🌍 {protocol} · {_short_tag(endpoint, 22)}"
    return f"🌍 {protocol} · {_short_tag(tag, 22)}"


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
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    lines = [
        "🌐 <b>VPN-сеть сервера</b>",
        "",
        "Здесь настраивается, как пользователи подключаются к серверу и "
        "куда направляется их трафик. Индивидуальные маршруты задаются "
        "для пользователей, общие правила действуют для всех.",
    ]
    if notice:
        lines.extend(["", f"ℹ️ {html.escape(notice)}"])

    def add_group(title, resources, resource_type):
        if not resources:
            return
        lines.extend(["", f"<b>{title} ({len(resources)})</b>"])
        buttons = []
        for resource in resources:
            if not isinstance(resource, dict):
                continue
            tag = resource.get("tag")
            if not isinstance(tag, str) or not tag:
                lines.append("⚠️ Найдена запись без корректного tag.")
                continue
            token = _register_resource_token(cid, resource_type, tag)
            buttons.append(
                types.InlineKeyboardButton(
                    _resource_button_label(
                        resource,
                        resource_type,
                        config=config,
                        cascade_names=cascade_names,
                    ),
                    callback_data=(
                        f"{XRAY_RESOURCE_VIEW_CALLBACK_PREFIX}"
                        f"{resource_type}:{token}"
                    ),
                )
            )
        if buttons:
            keyboard.add(*buttons)

    user_inbounds = [
        item for item in inbounds
        if isinstance(item, dict) and not _api_inbound(config, item)
    ]
    system_inbounds = [
        item for item in inbounds
        if isinstance(item, dict) and _api_inbound(config, item)
    ]
    cascade_outbounds = [
        item for item in outbounds
        if isinstance(item, dict) and _cascade_outbound(item)
    ]
    cascade_names = _cascade_display_names(cascade_outbounds)
    system_outbounds = [
        item for item in outbounds
        if isinstance(item, dict) and _system_outbound(item)
    ]
    ordinary_outbounds = [
        item for item in outbounds
        if isinstance(item, dict)
        and not _cascade_outbound(item)
        and not _system_outbound(item)
    ]
    invalid_inbounds = sum(
        not isinstance(item, dict)
        or not isinstance(item.get("tag"), str)
        or not item.get("tag")
        for item in inbounds
    )
    invalid_outbounds = sum(
        not isinstance(item, dict)
        or not isinstance(item.get("tag"), str)
        or not item.get("tag")
        for item in outbounds
    )
    if invalid_inbounds or invalid_outbounds:
        lines.extend([
            "",
            f"⚠️ Некорректные записи: входящие — {invalid_inbounds}, "
            f"исходящие — {invalid_outbounds}. Они скрыты из списка.",
        ])

    add_group("📥 Входящие подключения", user_inbounds, "inbound")
    add_group("📤 Исходящие подключения", ordinary_outbounds, "outbound")
    if cascade_outbounds:
        lines.extend([
            "",
            f"<b>🔗 Каскады ({len(cascade_outbounds)})</b>",
        ])
        for item in cascade_outbounds:
            tag = item.get("tag", "")
            name = cascade_names.get(tag)
            if name:
                lines.append(f"• {html.escape(name)}")
            else:
                lines.append("• Каскад (название не найдено в реестре)")
    else:
        lines.extend([
            "",
            "🔗 Внешние VPN-серверы добавляются через каскады. "
            "Откройте управление каскадами, чтобы создать первое подключение.",
        ])
    if system_inbounds or system_outbounds:
        lines.extend([
            "",
            "<b>🛠 Встроенные функции Xray</b>",
            "Служебный API, прямое подключение и блокировка трафика. "
            "Это системные назначения — они не отображаются как редактируемые ресурсы.",
        ])
    if not ordinary_outbounds:
        lines.extend([
            "",
            "ℹ️ Пока нет внешних серверов, которые можно скопировать. "
            "Чтобы подключить другой VPN-сервер через каскад, откройте "
            "«Управление каскадами».",
        ])


    keyboard.add(
        types.InlineKeyboardButton(
            "👥 Маршруты пользователей", callback_data="xray:routes:clients"
        ),
        types.InlineKeyboardButton(
            "📜 Правила трафика", callback_data="xray:routing"
        ),
    )
    keyboard.add(
        types.InlineKeyboardButton(
            "🔗 Управление каскадами", callback_data=CASCADE_CHAINS_CALLBACK
        )
    )
    keyboard.add(
        types.InlineKeyboardButton(
            "⚖️ Балансировка", callback_data="xray:balancers"
        )
    )
    add_buttons = [
        types.InlineKeyboardButton(
            "➕ Создать точку подключения",
            callback_data=XRAY_RESOURCE_ADD_INBOUND_CALLBACK,
        )
    ]
    if ordinary_outbounds:
        add_buttons.append(
            types.InlineKeyboardButton(
                "📋 Копировать внешний сервер",
                callback_data=XRAY_RESOURCE_ADD_OUTBOUND_CALLBACK,
            )
        )
    keyboard.add(*add_buttons)
    keyboard.add(types.InlineKeyboardButton("⬅️ Назад", callback_data="nav:home"))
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
        is_cascade = resource_type == "outbound" and _cascade_outbound(resource)
        is_system = is_api or (
            resource_type == "outbound" and _system_outbound(resource)
        )
        if resource_type == "inbound":
            report = inspect_inbound_dependencies(config, tag)
            build_inbound_removal_candidate(config, tag)
            blocked = bool(report["reverse_bridges"]) or is_api
            dependencies = len(report["routing_rules"])
        else:
            report = inspect_outbound_dependencies(config, tag)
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
    elif is_cascade:
        lines.append(
            "🔗 Управляется каскадом. Удаление здесь запрещено, чтобы не "
            "рассинхронизировать каскад и конфигурацию Xray."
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
    if is_cascade:
        keyboard.add(types.InlineKeyboardButton(
            "🔗 Управление каскадами", callback_data=CASCADE_CHAINS_CALLBACK
        ))
    elif not is_api and not is_system and not blocked:
        keyboard.add(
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
        )
    elif not is_api and not is_system and resource_type == "outbound":
        keyboard.add(types.InlineKeyboardButton(
            "✏️ Изменить",
            callback_data=(
                f"{XRAY_RESOURCE_EDIT_CALLBACK_PREFIX}{resource_type}:{token}"
            ),
        ))
    keyboard.add(
        types.InlineKeyboardButton(
            "⬅️ Назад", callback_data=XRAY_RESOURCES_CALLBACK
        )
    )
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
