"""Telegram handlers for VPN cascade administration."""

import hashlib
import html
from datetime import datetime
from types import SimpleNamespace
from uuid import uuid4

from telebot import types

from core.access import is_admin, is_admin_actor
from core.bot import bot as telegram_bot
from core.callback_response import CallbackResponse
from core.navigation import (
    CASCADE_ADD_CALLBACK,
    CASCADE_ADVANCED_CALLBACK,
    CASCADE_CHAIN_CHECK_CALLBACK_PREFIX,
    CASCADE_CHAIN_CLIENTS_CALLBACK_PREFIX,
    CASCADE_CHAIN_CONFIGURE_CALLBACK_PREFIX,
    CASCADE_CHAIN_DELETE_CALLBACK_PREFIX,
    CASCADE_CHAIN_DELETE_CONFIRM_CALLBACK_PREFIX,
    CASCADE_CHAIN_ENTRY_CALLBACK_PREFIX,
    CASCADE_CHAIN_EXIT_CALLBACK_PREFIX,
    CASCADE_CHAIN_VIEW_CALLBACK_PREFIX,
    CASCADE_CHAINS_CALLBACK,
    CASCADE_CONNECTION_CANCEL_CALLBACK,
    CASCADE_NODE_CANCEL_CALLBACK,
    CASCADE_NODE_DELETE_CALLBACK_PREFIX,
    CASCADE_NODE_DELETE_CONFIRM_CALLBACK_PREFIX,
    CASCADE_NODES_CALLBACK,
    CASCADE_OUTBOUND_DELETE_CALLBACK_PREFIX,
    CASCADE_OUTBOUND_DELETE_CONFIRM_CALLBACK_PREFIX,
    CASCADE_OUTBOUNDS_CALLBACK,
    CASCADE_ROLE_CALLBACK_PREFIX,
    CASCADE_ROUTE_OFF_CALLBACK_PREFIX,
    CASCADE_ROUTE_ON_CALLBACK_PREFIX,
    NAV_CASCADE_CALLBACK,
)
from core.state import INPUT_REQUEST_MSGS
from services.cascade.applier import (
    build_cascade_removal_candidate,
    delete_cascade,
    inspect_cascade_outbound_removal,
    remove_cascade_outbound,
)
from services.cascade.config_builder import parse_vless_reality_link
from services.cascade.connection_check import check_cascade_connection
from services.cascade.connection_status import (
    get_connection_check,
    save_connection_check_if_current,
)
from services.cascade.credentials import get_cascade_credentials
from services.cascade.formatting import format_cascade_route_label
from services.cascade.location import (
    format_cascade_location,
    get_cascade_node_flag,
)
from services.cascade.models import validate_cascade_host
from services.cascade.repository import (
    delete_node,
    load_registry,
    save_chain,
    save_node,
)
from services.cascade.routing import inspect_client_route
from services.cascade.routing_applier import apply_client_cascade_route
from services.cascade.wizard import apply_cascade_connection_update
from services.xray import config_manager
from services.xray.client_routing import can_replace_client_outbound_route
from services.xray.client_routing import (
    discover_vless_clients as discover_cascade_clients,
)
from services.xray.dependencies import (
    inspect_outbound_dependencies,
    outbound_has_dependencies,
)
from ui.keyboards import add_buttons_two_per_row
from utils.admin_drafts import admin_draft_lock, draft_owner_id, get_owned_draft
from utils.client_operation_lock import client_operation_lock
from utils.helpers import safe_delete
from utils.ttl_dict import TTLDict

CASCADE_INPUT_DRAFT_TTL = 1800
CASCADE_NODE_DRAFTS = TTLDict(ttl=CASCADE_INPUT_DRAFT_TTL)
CASCADE_CHAIN_DRAFTS = TTLDict(ttl=CASCADE_INPUT_DRAFT_TTL)
CASCADE_CONNECTION_DRAFT_TTL = CASCADE_INPUT_DRAFT_TTL
CASCADE_CONNECTION_DRAFTS = TTLDict(ttl=CASCADE_CONNECTION_DRAFT_TTL)


def cascade_node_cancel_kb():
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton(
            "✖️ Отменить добавление",
            callback_data=CASCADE_NODE_CANCEL_CALLBACK,
        )
    )
    return kb




def cascade_nodes_kb(nodes=None):
    kb = types.InlineKeyboardMarkup(row_width=2)
    delete_buttons = [
        types.InlineKeyboardButton(
            f"🗑 {(node.get('name') or node['id'])[:30]}",
            callback_data=CASCADE_NODE_DELETE_CALLBACK_PREFIX + node["id"],
        )
        for node in reversed(list(nodes or []))
    ]
    add_buttons_two_per_row(kb, [
        *delete_buttons,
        types.InlineKeyboardButton(
            "➕ Добавить сервер", callback_data=CASCADE_ADD_CALLBACK
        ),
        types.InlineKeyboardButton(
            "⬅️ Назад", callback_data=NAV_CASCADE_CALLBACK
        ),
    ])
    return kb


def format_cascade_node_roles(roles):
    labels = {"entry": "Входящий", "exit": "Выходящий"}
    return " · ".join(labels[role] for role in ("entry", "exit") if role in roles)


def _store_cascade_draft_prompt(store, cid, draft, message):
    message_id = getattr(message, "message_id", None)
    if isinstance(message_id, int) and not isinstance(message_id, bool):
        draft["prompt_message_id"] = message_id
        store[cid] = draft
        INPUT_REQUEST_MSGS[cid] = message_id


def _cascade_draft_callback_error(store, cid, call, flow_name):
    draft = get_owned_draft(store, cid, call)
    if draft is None:
        if store.get(cid) is not None:
            return CallbackResponse(
                f"Черновик {flow_name} принадлежит другому администратору.",
                show_alert=True,
            )
        return CallbackResponse(
            f"Черновик {flow_name} истёк. Начните заново.",
            show_alert=True,
        )

    prompt_id = draft.get("prompt_message_id")
    if prompt_id is not None and prompt_id != call.message.message_id:
        return CallbackResponse(
            "Эта кнопка устарела. Откройте актуальный экран.",
            show_alert=True,
        )
    return None


def _reject_cascade_text_input(store, cid, message, handler, flow_name):
    safe_delete(telegram_bot, cid, message.message_id)
    if store.get(cid) is not None:
        telegram_bot.send_message(
            cid,
            f"⚠️ Ввод {flow_name} доступен только администратору, "
            "который начал этот шаг.",
        )
        telegram_bot.register_next_step_handler_by_chat_id(cid, handler)
        return

    telegram_bot.send_message(
        cid,
        f"⌛ Черновик {flow_name} истёк. Начните операцию заново.",
    )


def _clear_cascade_draft(bot, store, cid):
    draft = store.pop(cid, None)
    if draft is None:
        return
    prompt_id = draft.get("prompt_message_id")
    if prompt_id is not None and INPUT_REQUEST_MSGS.get(cid) == prompt_id:
        bot.clear_step_handler_by_chat_id(cid)
        INPUT_REQUEST_MSGS.pop(cid, None)


def _clear_owned_cascade_input_drafts(bot, cid, actor_id):
    stores = (
        CASCADE_NODE_DRAFTS,
        CASCADE_CHAIN_DRAFTS,
        CASCADE_CONNECTION_DRAFTS,
    )
    for store in stores:
        draft = store.get(cid)
        if draft is not None and draft.get("owner_id") == actor_id:
            _clear_cascade_draft(bot, store, cid)


def _replace_cascade_input_drafts(bot, cid, actor_id):
    stores = (
        ("добавление сервера", CASCADE_NODE_DRAFTS),
        ("создание каскада", CASCADE_CHAIN_DRAFTS),
        ("настройка подключения", CASCADE_CONNECTION_DRAFTS),
    )
    for flow_name, store in stores:
        draft = store.get(cid)
        if draft is not None and draft.get("owner_id") != actor_id:
            return flow_name

    for _, store in stores:
        _clear_cascade_draft(bot, store, cid)
    return None


@admin_draft_lock(lambda bot, cid, *_args, **_kwargs: cid)
def show_cascade_nodes(bot, cid, call, data, notice=None):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)

    _clear_owned_cascade_input_drafts(bot, cid, draft_owner_id(call, cid))
    registry = load_registry()
    nodes = registry["nodes"]

    if not nodes:
        text = (
            "🖥 <b>Серверы каскада</b>\n\n"
            "Здесь хранятся серверы, из которых собираются каскады.\n"
            "Сначала добавьте входной или выходной сервер."
        )
    else:
        ordered_nodes = sorted(
            reversed(list(nodes.values())),
            key=lambda node: 0 if "exit" in node.get("roles", []) else 1,
        )
        lines = ["🖥 <b>Серверы каскада</b>"]
        for index, node in enumerate(ordered_nodes, start=1):
            roles = format_cascade_node_roles(node.get("roles", []))
            location = format_cascade_location(node.get("location"))
            lines.append(
                f"{index}. 🖥\n"
                f"Имя: <b>{html.escape(str(node['name']))}</b>\n"
                f"Адрес: <code>{html.escape(str(node['host']))}</code>\n"
                f"Локация: {html.escape(str(location))}\n"
                f"Роль: {html.escape(roles or 'не назначена')}"
            )
        text = "\n\n".join(lines)
        text += "\n\n🗑 Кнопки с корзиной удаляют запись сервера из списка, "
        text += "не затрагивая сам сервер."

    if notice:
        text = f"✅ <b>{notice}</b>\n\n" + text

    bot.edit_message_text(
        text,
        cid,
        call.message.message_id,
        parse_mode="HTML",
        reply_markup=cascade_nodes_kb(nodes.values()),
    )
    return CallbackResponse()


@admin_draft_lock(lambda bot, cid, *_args, **_kwargs: cid)
def start_add_cascade_node(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)

    actor_id = draft_owner_id(call, cid)
    active_flow = _replace_cascade_input_drafts(bot, cid, actor_id)
    if active_flow is not None:
        return CallbackResponse(
            f"Сейчас активно {active_flow}, начатое другим администратором.",
            show_alert=True,
        )

    draft = {
        "owner_id": actor_id,
        "stage": "name",
    }
    bot.clear_step_handler_by_chat_id(cid)
    bot.edit_message_text(
        "➕ <b>Добавление сервера</b>\n\nШаг 1 из 4. Введите название сервера:",
        cid,
        call.message.message_id,
        parse_mode="HTML",
        reply_markup=cascade_node_cancel_kb(),
    )
    _store_cascade_draft_prompt(CASCADE_NODE_DRAFTS, cid, draft, call.message)
    bot.register_next_step_handler(
        call.message,
        process_cascade_node_name,
    )
    return CallbackResponse()


@admin_draft_lock(lambda message: message.chat.id)
def process_cascade_node_name(message):
    cid = message.chat.id
    if not is_admin_actor(
        cid,
        getattr(getattr(message, "from_user", None), "id", None),
        telegram_bot,
    ):
        telegram_bot.register_next_step_handler_by_chat_id(cid, process_cascade_node_name)
        return

    draft = get_owned_draft(CASCADE_NODE_DRAFTS, cid, message)
    if draft is None:
        _reject_cascade_text_input(
            CASCADE_NODE_DRAFTS,
            cid,
            message,
            process_cascade_node_name,
            "добавления сервера",
        )
        return

    safe_delete(telegram_bot, cid, message.message_id)
    name = (message.text or "").strip()

    if not name or len(name) > 64:
        prompt = telegram_bot.send_message(
            cid,
            "❌ Шаг 1 из 4. Название должно содержать от 1 до 64 символов. "
            "Введите название ещё раз:",
            reply_markup=cascade_node_cancel_kb(),
        )
        _store_cascade_draft_prompt(CASCADE_NODE_DRAFTS, cid, draft, prompt)
        telegram_bot.register_next_step_handler_by_chat_id(
            cid, process_cascade_node_name
        )
        return

    draft["name"] = name
    draft["stage"] = "role"
    prompt = telegram_bot.send_message(
        cid,
        f"✅ Название сервера: <b>{html.escape(name)}</b>\n\n"
        "Шаг 2 из 4. Сначала выберите роль сервера:",
        parse_mode="HTML",
        reply_markup=cascade_role_kb(),
    )
    _store_cascade_draft_prompt(CASCADE_NODE_DRAFTS, cid, draft, prompt)


@admin_draft_lock(lambda message: message.chat.id)
def process_cascade_node_host(message):
    cid = message.chat.id
    if not is_admin_actor(
        cid,
        getattr(getattr(message, "from_user", None), "id", None),
        telegram_bot,
    ):
        telegram_bot.register_next_step_handler_by_chat_id(cid, process_cascade_node_host)
        return

    draft = get_owned_draft(CASCADE_NODE_DRAFTS, cid, message)
    if draft is None:
        _reject_cascade_text_input(
            CASCADE_NODE_DRAFTS,
            cid,
            message,
            process_cascade_node_host,
            "добавления сервера",
        )
        return

    safe_delete(telegram_bot, cid, message.message_id)
    host = (message.text or "").strip()

    try:
        host = validate_cascade_host(host)
    except ValueError as error:
        prompt = telegram_bot.send_message(
            cid,
            f"❌ Шаг 3 из 4. {html.escape(str(error))}.\nВведите адрес ещё раз:",
            reply_markup=cascade_node_cancel_kb(),
            parse_mode="HTML",
        )
        _store_cascade_draft_prompt(CASCADE_NODE_DRAFTS, cid, draft, prompt)
        telegram_bot.register_next_step_handler_by_chat_id(
            cid, process_cascade_node_host
        )
        return

    registry = load_registry()
    if any(
        str(node.get("host", "")).strip().casefold() == host.casefold()
        for node in registry["nodes"].values()
    ):
        prompt = telegram_bot.send_message(
            cid,
            "❌ Шаг 3 из 4. Сервер с таким адресом уже зарегистрирован. "
            "Введите другой адрес:",
            reply_markup=cascade_node_cancel_kb(),
        )
        _store_cascade_draft_prompt(CASCADE_NODE_DRAFTS, cid, draft, prompt)
        telegram_bot.register_next_step_handler_by_chat_id(
            cid, process_cascade_node_host
        )
        return

    draft["host"] = host
    draft["stage"] = "location"
    prompt = telegram_bot.send_message(
        cid,
        f"✅ Адрес сервера сохранён: <code>{html.escape(host)}</code>\n\n"
        "Шаг 4 из 4. Укажите локацию сервера:\n"
        "• Код страны: 🇷🇺 RU, 🇩🇪 DE, 🇫🇮 FI — "
        "бот сам добавит название.\n"
        "• Можно указать произвольный текст.\n"
        "Если локация не нужна — отправьте дефис (-).",
        parse_mode="HTML",
        reply_markup=cascade_node_cancel_kb(),
    )
    _store_cascade_draft_prompt(CASCADE_NODE_DRAFTS, cid, draft, prompt)
    telegram_bot.register_next_step_handler_by_chat_id(
        cid, process_cascade_node_location
    )


@admin_draft_lock(lambda message: message.chat.id)
@client_operation_lock
def process_cascade_node_location(message):
    cid = message.chat.id
    if not is_admin_actor(
        cid,
        getattr(getattr(message, "from_user", None), "id", None),
        telegram_bot,
    ):
        telegram_bot.register_next_step_handler_by_chat_id(cid, process_cascade_node_location)
        return

    draft = get_owned_draft(CASCADE_NODE_DRAFTS, cid, message)
    if draft is None:
        _reject_cascade_text_input(
            CASCADE_NODE_DRAFTS,
            cid,
            message,
            process_cascade_node_location,
            "добавления сервера",
        )
        return

    safe_delete(telegram_bot, cid, message.message_id)
    location = (message.text or "").strip()
    if not location:
        prompt = telegram_bot.send_message(
            cid,
            "❌ Укажите локацию текстом или отправьте дефис (-), "
            "если локация не нужна.",
            reply_markup=cascade_node_cancel_kb(),
        )
        _store_cascade_draft_prompt(CASCADE_NODE_DRAFTS, cid, draft, prompt)
        telegram_bot.register_next_step_handler_by_chat_id(
            cid, process_cascade_node_location
        )
        return
    if location == "-":
        location = ""

    draft["location"] = location
    node = {
        "id": uuid4().hex[:12],
        "name": draft["name"],
        "host": draft["host"],
        "location": location,
        "roles": draft["roles"],
        "ssh_port": 22,
        "ssh_user": "root",
        "xray_managed": False,
    }
    try:
        save_node(node)
    except (ValueError, KeyError) as exc:
        prompt = telegram_bot.send_message(
            cid,
            f"❌ Не удалось сохранить сервер: {html.escape(str(exc))}\n"
            "Повторите ввод локации или отмените добавление.",
            parse_mode="HTML",
            reply_markup=cascade_node_cancel_kb(),
        )
        _store_cascade_draft_prompt(CASCADE_NODE_DRAFTS, cid, draft, prompt)
        telegram_bot.register_next_step_handler_by_chat_id(
            cid, process_cascade_node_location
        )
        return

    CASCADE_NODE_DRAFTS.pop(cid, None)
    if INPUT_REQUEST_MSGS.get(cid) == draft.get("prompt_message_id"):
        INPUT_REQUEST_MSGS.pop(cid, None)
    telegram_bot.clear_step_handler_by_chat_id(cid)
    telegram_bot.send_message(
        cid,
        "✅ <b>Сервер добавлен</b>\n\n"
        f"Имя: <b>{html.escape(node['name'])}</b>\n"
        f"Адрес: <code>{html.escape(node['host'])}</code>\n"
        f"Локация: {html.escape(format_cascade_location(node['location']))}\n"
        f"Роль: {html.escape(format_cascade_node_roles(node['roles']))}",
        parse_mode="HTML",
        reply_markup=cascade_nodes_kb(load_registry()["nodes"].values()),
    )


def cascade_chains_kb(chains=None, nodes=None):
    kb = types.InlineKeyboardMarkup(row_width=2)
    chain_items = list(chains or [])
    node_map = nodes or {}

    if not chain_items:
        kb.row(
            types.InlineKeyboardButton(
                "➕ Создать каскад",
                callback_data="cascade:wizard:start",
            ),
            types.InlineKeyboardButton(
                "⬅️ Назад",
                callback_data=NAV_CASCADE_CALLBACK,
            ),
        )
        return kb

    chain_buttons = [
        types.InlineKeyboardButton(
            format_cascade_route_label(chain, node_map)[:48],
            callback_data=CASCADE_CHAIN_VIEW_CALLBACK_PREFIX + chain["id"],
        )
        for chain in reversed(chain_items)
    ]
    # Keep cascade choices in their own rows; action buttons start a new row.
    add_buttons_two_per_row(kb, chain_buttons)
    add_buttons_two_per_row(kb, [
        types.InlineKeyboardButton(
            "➕ Создать каскад", callback_data="cascade:wizard:start"
        ),
        types.InlineKeyboardButton("⬅️ Назад", callback_data=NAV_CASCADE_CALLBACK),
    ])
    return kb


def show_cascade_outbounds(bot, cid, call, data):
    """Show managed Xray exit nodes in an administrator-friendly format."""
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)

    try:
        config = config_manager.load_xray_config()
    except Exception as error:
        return CallbackResponse(
            f"Не удалось прочитать конфигурацию Xray: {type(error).__name__}",
            show_alert=True,
        )

    if not isinstance(config, dict):
        return CallbackResponse(
            "Конфигурация Xray имеет некорректный формат. Удаление запрещено.",
            show_alert=True,
        )
    configured_outbounds = config.get("outbounds", [])
    if not isinstance(configured_outbounds, list) or any(
        not isinstance(item, dict) for item in configured_outbounds
    ):
        return CallbackResponse(
            "Секция outbounds в Xray имеет некорректный формат.",
            show_alert=True,
        )

    outbounds = [
        item
        for item in configured_outbounds
        if item.get("protocol") == "vless"
        and isinstance(item.get("tag"), str)
        and item["tag"].startswith("zvertbot-cascade-")
    ]

    try:
        registry = load_registry()
    except Exception:
        return CallbackResponse(
            "Реестр каскадов недоступен. Просмотр выходных подключений невозможен.",
            show_alert=True,
        )
    chains = registry["chains"]
    nodes = registry["nodes"]

    lines = ["➜ <b>Выходные подключения</b>", ""]
    delete_buttons = []

    if not outbounds:
        lines.append("Выходных серверов в конфигурации Xray нет.")
    else:
        for outbound in outbounds:
            tag = str(outbound.get("tag", ""))
            chain_id = tag.removeprefix("zvertbot-cascade-")
            chain = chains.get(chain_id)

            settings = outbound.get("settings")
            if isinstance(settings, dict):
                # Xray 26.12+ uses flat VLESS outbound settings.
                # Keep the legacy vnext fallback for existing configurations.
                targets = settings.get("vnext", [])
                target = targets[0] if isinstance(targets, list) and targets else {}
                address = settings.get(
                    "address", target.get("address", "?")
                    if isinstance(target, dict) else "?"
                )
                port = settings.get(
                    "port", target.get("port", "?")
                    if isinstance(target, dict) else "?"
                )
            else:
                address, port = "?", "?"

            node_ids = chain.get("node_ids", []) if chain else []
            entry_node = (
                nodes.get(node_ids[0])
                if isinstance(node_ids, list) and len(node_ids) > 0
                else None
            )
            exit_node = (
                nodes.get(node_ids[1])
                if isinstance(node_ids, list) and len(node_ids) > 1
                else None
            )

            exit_name = (
                str(exit_node.get("name", "")).strip()
                if isinstance(exit_node, dict)
                else ""
            )
            exit_location = (
                format_cascade_location(exit_node.get("location"))
                if isinstance(exit_node, dict)
                else ""
            )
            display_name = exit_name or str(address)
            display_title = html.escape(display_name)

            if exit_location and exit_location != "не указана":
                lines.append(f"<b>{display_title} · {html.escape(exit_location)}</b>")
            else:
                lines.append(f"<b>{display_title}</b>")

            lines.append(
                f"<code>{html.escape(str(address))}:{html.escape(str(port))}</code>"
            )

            if chain:
                entry_name = (
                    str(entry_node.get("name", "")).strip()
                    if isinstance(entry_node, dict)
                    else "Входной сервер"
                )
                route_exit_name = exit_name or display_name
                route_entry_label = (
                    f"{get_cascade_node_flag(entry_node)} "
                    f"{html.escape(entry_name)}"
                )
                route_exit_label = (
                    f"{get_cascade_node_flag(exit_node)} "
                    f"{html.escape(route_exit_name)}"
                )
                lines.append(
                    f"<b>Маршрут:</b> "
                    f"{route_entry_label} → {route_exit_label}"
                )
            else:
                lines.append("⚪ не привязан к существующему каскаду")

            try:
                affected_clients = inspect_cascade_outbound_removal(config, chain_id)
                build_cascade_removal_candidate(config, chain_id)
            except ValueError as error:
                routing = config.get("routing", {})
                rules = routing.get("rules", []) if isinstance(routing, dict) else []
                balancers = (
                    routing.get("balancers", []) if isinstance(routing, dict) else []
                )

                matching_balancers = (
                    {
                        item.get("tag")
                        for item in balancers
                        if isinstance(item, dict)
                        and isinstance(item.get("selector"), list)
                        and any(
                            isinstance(selector, str)
                            and (selector == tag or tag.startswith(selector))
                            for selector in item["selector"]
                        )
                    }
                    if isinstance(balancers, list)
                    else set()
                )
                referencing_rules = (
                    [
                        rule
                        for rule in rules
                        if isinstance(rule, dict)
                        and (
                            rule.get("outboundTag") == tag
                            or rule.get("balancerTag") in matching_balancers
                        )
                    ]
                    if isinstance(rules, list)
                    else []
                )

                lines.append("")
                lines.append("<b>🔒 Удаление недоступно</b>")
                if not referencing_rules:
                    lines.append(f"Причина: {html.escape(str(error))}")
                else:
                    clients = []
                    for rule in referencing_rules:
                        users = rule.get("user", [])
                        if isinstance(users, str):
                            users = [users]
                        if isinstance(users, list):
                            for user in users:
                                name = str(user).strip()
                                if name and name not in clients:
                                    clients.append(name)

                    if clients:
                        noun = "Клиент" if len(clients) == 1 else "Клиенты"
                        lines.append(
                            f"<b>{noun}:</b> {html.escape(', '.join(clients))}"
                        )

                    if chain and isinstance(entry_node, dict):
                        entry_name = html.escape(
                            str(entry_node.get("name", "входной сервер"))
                        )
                        route_label = format_cascade_route_label(
                            chain, registry.get("nodes", {})
                        )
                        chain_name = html.escape(route_label)
                        lines.append(
                            f"Откройте карточку каскада «{chain_name}», "
                            "перейдите в раздел «Клиенты» и используйте действие "
                            "рядом с каждым клиентом, чтобы вернуть его "
                            "на входной сервер "
                            f"<b>{entry_name}</b>."
                        )
                    else:
                        lines.append(
                            "Это подключение используется правилами Xray, "
                            "но связанный каскад не найден. "
                            "Проверьте правила маршрутизации перед удалением."
                        )
            else:
                lines.append("")
                if affected_clients:
                    lines.append(
                        "🟡 <b>Будут сняты индивидуальные маршруты:</b> "
                        f"{html.escape(', '.join(affected_clients))}. "
                        "После удаления трафик этих пользователей продолжит "
                        "обрабатываться общими правилами и выходом по умолчанию."
                    )
                else:
                    lines.append(
                        "🟢 <b>Можно безопасно удалить — ссылки будут очищены</b>"
                    )
                delete_buttons.append(
                    types.InlineKeyboardButton(
                        f"⛔ Отключить {display_name[:18]}",
                        callback_data=(
                            CASCADE_OUTBOUND_DELETE_CALLBACK_PREFIX + chain_id
                        ),
                    )
                )

            lines.append("")

    kb = types.InlineKeyboardMarkup(row_width=2)
    for index in range(0, len(delete_buttons), 2):
        kb.row(*delete_buttons[index : index + 2])
    kb.add(
        types.InlineKeyboardButton(
            "⬅️ Назад", callback_data=CASCADE_ADVANCED_CALLBACK
        )
    )

    bot.edit_message_text(
        "\n".join(lines),
        cid,
        call.message.message_id,
        parse_mode="HTML",
        reply_markup=kb,
    )
    return CallbackResponse()


def cascade_chain_cancel_kb():
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(
        types.InlineKeyboardButton(
            "⬅️ К списку каскадов",
            callback_data=CASCADE_CHAINS_CALLBACK,
        )
    )
    return kb


@admin_draft_lock(lambda bot, cid, *_args, **_kwargs: cid)
def start_add_cascade_chain(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)

    actor_id = draft_owner_id(call, cid)
    active_flow = _replace_cascade_input_drafts(bot, cid, actor_id)
    if active_flow is not None:
        return CallbackResponse(
            f"Сейчас активно {active_flow}, начатое другим администратором.",
            show_alert=True,
        )

    draft = {
        "owner_id": actor_id,
        "stage": "name",
    }
    bot.clear_step_handler_by_chat_id(cid)
    bot.edit_message_text(
        "➕ <b>Создание VPN-каскада</b>\n\nШаг 1 из 3. Введите название каскада:",
        cid,
        call.message.message_id,
        parse_mode="HTML",
        reply_markup=cascade_chain_cancel_kb(),
    )
    _store_cascade_draft_prompt(CASCADE_CHAIN_DRAFTS, cid, draft, call.message)
    bot.register_next_step_handler(
        call.message,
        process_cascade_chain_name,
    )
    return CallbackResponse()


@admin_draft_lock(lambda message: message.chat.id)
def process_cascade_chain_name(message):
    cid = message.chat.id
    if not is_admin_actor(
        cid,
        getattr(getattr(message, "from_user", None), "id", None),
        telegram_bot,
    ):
        telegram_bot.register_next_step_handler_by_chat_id(cid, process_cascade_chain_name)
        return

    draft = get_owned_draft(CASCADE_CHAIN_DRAFTS, cid, message)
    if draft is None:
        _reject_cascade_text_input(
            CASCADE_CHAIN_DRAFTS,
            cid,
            message,
            process_cascade_chain_name,
            "создания каскада",
        )
        return

    safe_delete(telegram_bot, cid, message.message_id)
    name = (message.text or "").strip()

    if not name or len(name) > 64:
        prompt = telegram_bot.send_message(
            cid,
            "❌ Название должно содержать от 1 до 64 символов. "
            "Введите название ещё раз:",
            reply_markup=cascade_chain_cancel_kb(),
        )
        _store_cascade_draft_prompt(CASCADE_CHAIN_DRAFTS, cid, draft, prompt)
        telegram_bot.register_next_step_handler_by_chat_id(
            cid, process_cascade_chain_name
        )
        return

    draft["name"] = name
    draft["stage"] = "entry"
    CASCADE_CHAIN_DRAFTS[cid] = draft
    nodes = load_registry()["nodes"]
    entry_nodes = [
        node for node in nodes.values() if "entry" in node.get("roles", [])
    ]
    if not entry_nodes:
        _clear_cascade_draft(telegram_bot, CASCADE_CHAIN_DRAFTS, cid)
        kb = types.InlineKeyboardMarkup(row_width=2)
        kb.add(
            types.InlineKeyboardButton(
                "➕ Добавить сервер",
                callback_data=CASCADE_ADD_CALLBACK,
            )
        )
        kb.add(
            types.InlineKeyboardButton(
                "🖥 К списку серверов",
                callback_data=CASCADE_NODES_CALLBACK,
            )
        )
        telegram_bot.send_message(
            cid,
            "⚠️ <b>Невозможно создать каскад</b>\n\n"
            "Нет серверов с ролью «вход». Черновик очищен. "
            "Сначала добавьте входной сервер, затем создайте каскад заново.",
            reply_markup=kb,
            parse_mode="HTML",
        )
        return

    prompt = telegram_bot.send_message(
        cid,
        f"✅ Название каскада: <b>{html.escape(name)}</b>\n\n"
        "Шаг 2 из 3. Выберите входной сервер:",
        reply_markup=cascade_chain_entry_kb(entry_nodes),
        parse_mode="HTML",
    )
    _store_cascade_draft_prompt(CASCADE_CHAIN_DRAFTS, cid, draft, prompt)


def cascade_chain_entry_kb(nodes):
    kb = types.InlineKeyboardMarkup(row_width=2)
    node_buttons = [
        types.InlineKeyboardButton(
            str(node["name"])[:55],
            callback_data=CASCADE_CHAIN_ENTRY_CALLBACK_PREFIX + node["id"],
        )
        for node in sorted(nodes, key=lambda item: item["name"].lower())
    ]
    add_buttons_two_per_row(kb, [
        *node_buttons,
        types.InlineKeyboardButton(
            "⬅️ Назад", callback_data=CASCADE_CHAINS_CALLBACK
        ),
    ])
    return kb


def cascade_chain_exit_kb(nodes):
    kb = types.InlineKeyboardMarkup(row_width=2)
    node_buttons = [
        types.InlineKeyboardButton(
            str(node["name"])[:55],
            callback_data=CASCADE_CHAIN_EXIT_CALLBACK_PREFIX + node["id"],
        )
        for node in sorted(nodes, key=lambda item: item["name"].lower())
    ]
    add_buttons_two_per_row(kb, [
        *node_buttons,
        types.InlineKeyboardButton(
            "↩️ К списку каскадов", callback_data=CASCADE_CHAINS_CALLBACK
        ),
    ])
    return kb


@admin_draft_lock(lambda bot, cid, *_args, **_kwargs: cid)
def handle_cascade_chain_entry_callback(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)

    error = _cascade_draft_callback_error(
        CASCADE_CHAIN_DRAFTS, cid, call, "создания каскада"
    )
    if error is not None:
        return error

    node_id = data.removeprefix(CASCADE_CHAIN_ENTRY_CALLBACK_PREFIX)
    if not node_id:
        return CallbackResponse("Не указан ID входного сервера", show_alert=True)

    draft = get_owned_draft(CASCADE_CHAIN_DRAFTS, cid, call)
    if draft is None:
        return CallbackResponse(
            "Черновик каскада истёк. Начните создание заново.",
            show_alert=True,
        )

    node = load_registry()["nodes"].get(node_id)
    if not node or "entry" not in node.get("roles", []):
        return CallbackResponse(
            "Сервер не найден или не отмечен как входной.",
            show_alert=True,
        )

    registry = load_registry()
    exit_nodes = [
        item
        for item in registry["nodes"].values()
        if "exit" in item.get("roles", []) and item["id"] != node_id
    ]
    if not exit_nodes:
        return CallbackResponse(
            "Для выбранного входного сервера нет другого сервера с ролью «выход». "
            "Серверы каскада должны различаться. Выберите другой входной сервер "
            "или добавьте ещё один выходной сервер.",
            show_alert=True,
        )

    draft["entry_node_id"] = node_id
    draft["stage"] = "exit"
    _store_cascade_draft_prompt(CASCADE_CHAIN_DRAFTS, cid, draft, call.message)
    bot.edit_message_text(
        f"✅ Входной сервер: <b>{html.escape(str(node['name']))}</b>\n\n"
        "Шаг 3 из 3. Выберите выходной сервер:",
        cid,
        call.message.message_id,
        reply_markup=cascade_chain_exit_kb(exit_nodes),
        parse_mode="HTML",
    )
    return CallbackResponse("Выберите выходной сервер")


@admin_draft_lock(lambda bot, cid, *_args, **_kwargs: cid)
@client_operation_lock
def handle_cascade_chain_exit_callback(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)

    error = _cascade_draft_callback_error(
        CASCADE_CHAIN_DRAFTS, cid, call, "создания каскада"
    )
    if error is not None:
        return error

    node_id = data.removeprefix(CASCADE_CHAIN_EXIT_CALLBACK_PREFIX)
    if not node_id:
        return CallbackResponse("Не указан ID выходного сервера", show_alert=True)

    draft = get_owned_draft(CASCADE_CHAIN_DRAFTS, cid, call)
    if not draft or not draft.get("entry_node_id"):
        return CallbackResponse(
            "Черновик каскада истёк. Начните создание заново.",
            show_alert=True,
        )

    registry = load_registry()
    node = registry["nodes"].get(node_id)
    if not node or "exit" not in node.get("roles", []):
        return CallbackResponse(
            "Сервер не найден или не отмечен как выходной.",
            show_alert=True,
        )

    entry_node_id = draft["entry_node_id"]
    if node_id == entry_node_id:
        return CallbackResponse(
            "Входной и выходной серверы должны различаться.",
            show_alert=True,
        )

    chain_id = uuid4().hex
    try:
        save_chain(
            {
                "id": chain_id,
                "name": draft["name"],
                "node_ids": [entry_node_id, node_id],
            }
        )
    except ValueError as err:
        return CallbackResponse(str(err), show_alert=True)

    CASCADE_CHAIN_DRAFTS.pop(cid, None)
    if INPUT_REQUEST_MSGS.get(cid) == draft.get("prompt_message_id"):
        INPUT_REQUEST_MSGS.pop(cid, None)
    bot.clear_step_handler_by_chat_id(cid)
    show_cascade_chains(bot, cid, call, data, notice="Каскад создан")
    return CallbackResponse("Каскад создан")


@admin_draft_lock(lambda bot, cid, *_args, **_kwargs: cid)
def show_cascade_chains(bot, cid, call, data, notice=None):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)

    _clear_owned_cascade_input_drafts(bot, cid, draft_owner_id(call, cid))
    registry = load_registry()
    chains = registry["chains"]
    nodes = registry["nodes"]
    nl = chr(10)

    if not chains:
        text = (
            "🔀 <b>Список VPN-каскадов</b>"
            + nl
            + nl
            + "Создайте каскад с помощью мастера настроек.\n"
            "Если нужных серверов нет, их можно добавить вручную "
            "в разделе «Серверы»."
        )
    else:
        lines = ["🔀 <b>Список VPN-каскадов</b>"]
        for index, chain in enumerate(reversed(list(chains.values())), start=1):
            route_name = html.escape(format_cascade_route_label(chain, nodes))

            outbound_state = _cascade_outbound_state(chain["id"])
            assigned_clients = _cascade_assigned_clients(chain["id"])
            if outbound_state is None or assigned_clients is None:
                usage_line = "⚠️ Не удалось определить назначения"
            elif outbound_state is False:
                usage_line = "⚪ Outbound не установлен в Xray"
            elif assigned_clients:
                names = ", ".join(
                    f"<code>{html.escape(name)}</code>"
                    for name in assigned_clients
                )
                usage_line = f"👥 Используют: {names}"
            else:
                usage_line = "⚪ Пока не назначен ни одному клиенту"

            lines.append(
                f"{index}. <b>{route_name}</b>" + nl + usage_line
            )
        text = (nl + nl).join(lines)

    if notice:
        text = f"✅ <b>{notice}</b>\n\n" + text

    bot.edit_message_text(
        text,
        cid,
        call.message.message_id,
        parse_mode="HTML",
        reply_markup=cascade_chains_kb(chains.values(), nodes),
    )
    return CallbackResponse()


def _cascade_outbound_state(chain_id):
    """Return True/False for an installed outbound, None if unreadable."""
    try:
        config = config_manager.load_xray_config()
    except Exception:
        return None
    if not isinstance(config, dict):
        return None
    outbounds = config.get("outbounds", [])
    if not isinstance(outbounds, list):
        return None
    expected_tag = f"zvertbot-cascade-{chain_id}"
    return any(
        isinstance(item, dict) and item.get("tag") == expected_tag for item in outbounds
    )


def _cascade_route_summary(chain_id):
    outbound_state = _cascade_outbound_state(chain_id)
    if outbound_state is False:
        return "Не настроена", "Каскад не задействован"
    if outbound_state is None:
        return "Не удалось определить", "Состояние не определено"

    try:
        config = config_manager.load_xray_config()
        clients = discover_cascade_clients(config)
        if not clients:
            return "Не настроена", "Нет назначенных клиентов"

        enabled_count = sum(
            inspect_client_route(config, chain_id, client["name"], client)["effective"]
            for client in clients
        )
    except Exception:
        return "Не удалось определить", "Не удалось прочитать маршруты каскада"

    if enabled_count == 0:
        return (
            "Не настроена",
            f"Каскадом не пользуется ни один клиент (0 из {len(clients)})",
        )
    usage_verb = "пользуется" if enabled_count == 1 else "пользуются"
    return (
        "Настроена" if enabled_count == len(clients) else "Частично включена",
        f"Каскадом {usage_verb} {enabled_count} из {len(clients)} клиентов",
    )


def _cascade_chain_delete_block_reason(chain_id):
    try:
        config = config_manager.load_xray_config()
    except Exception:
        return "Не удалось прочитать конфигурацию Xray. Удаление запрещено."
    if not isinstance(config, dict):
        return "Конфигурация Xray недоступна. Удаление запрещено."
    tag = f"zvertbot-cascade-{chain_id}"
    outbounds = config.get("outbounds")
    routing = config.get("routing", {})
    if not isinstance(outbounds, list) or not isinstance(routing, dict):
        return "Структура конфигурации Xray некорректна. Удаление запрещено."
    matches = [
        item for item in outbounds
        if isinstance(item, dict) and item.get("tag") == tag
    ]
    try:
        if len(matches) > 1:
            return "Outbound каскада имеет неоднозначный tag. Удаление запрещено."
        if matches:
            inspect_cascade_outbound_removal(config, chain_id)
            build_cascade_removal_candidate(config, chain_id)
            return None
        dependencies = inspect_outbound_dependencies(config, tag)
    except ValueError as error:
        return str(error)
    if outbound_has_dependencies(dependencies):
        return (
            "В конфигурации Xray остались ссылки на подключение или его "
            "балансировщики. Удаление запрещено."
        )
    return None


def _add_buttons_two_per_row(keyboard, buttons):
    """Add inline buttons in rows of two."""
    for index in range(0, len(buttons), 2):
        keyboard.row(*buttons[index : index + 2])


def _cascade_route_controls(chain_id, keyboard):
    try:
        config = config_manager.load_xray_config()
        clients = discover_cascade_clients(config)
    except Exception as error:
        return f"⚠️ Не удалось определить клиентов: {html.escape(type(error).__name__)}"

    if not clients:
        return "VLESS-пользователи не найдены."

    registry = load_registry()
    chain = registry["chains"].get(chain_id, {})
    node_ids = chain.get("node_ids", [])
    entry_node = registry["nodes"].get(node_ids[0], {}) if node_ids else {}
    exit_node = registry["nodes"].get(node_ids[1], {}) if len(node_ids) > 1 else {}
    entry_label = html.escape(
        format_cascade_location(
            entry_node.get("location") or entry_node.get("name") or "текущий сервер"
        )
    )
    exit_label = html.escape(
        format_cascade_location(
            exit_node.get("location") or exit_node.get("name") or "выходной сервер"
        )
    )

    connection_check = get_connection_check(chain_id)
    cascade_available = bool(
        connection_check and connection_check.get("success") is True
    )

    lines = [
        "Выберите пользователей, которым назначить этот каскад. "
        "Изменение применяется сразу после нажатия."
    ]
    route_buttons = []
    has_unverified_active_route = False
    has_blocked_clients = False
    for client in clients:
        name = client["name"]
        safe_name = html.escape(name)
        try:
            route_state = inspect_client_route(config, chain_id, name, client)
        except Exception as error:
            lines.append(
                f"⚠️ <code>{safe_name}</code>: "
                f"не удалось определить состояние ({html.escape(type(error).__name__)})"
            )
            continue

        enabled = route_state["effective"]
        replace_existing = False
        if not enabled and route_state["conflict"]:
            try:
                replace_existing = can_replace_client_outbound_route(
                    config, client
                )
            except Exception:
                replace_existing = False
            if not replace_existing:
                lines.append(
                    f"⚠️ <code>{safe_name}</code>: уже действует другое правило. "
                    "Автоматическая замена небезопасна."
                )
                continue

        digest = hashlib.sha256(name.encode("utf-8")).hexdigest()[:12]
        short_name = name[:32] + ("…" if len(name) > 32 else "")
        if enabled:
            lines.append(f"👤 <code>{safe_name}</code> → {exit_label}")
            if cascade_available:
                label = f"↩️ Снять: {short_name}"
            else:
                has_unverified_active_route = True
                label = f"↩️ Вернуть клиента на {entry_label}: {short_name}"
            route_buttons.append(
                types.InlineKeyboardButton(
                    label,
                    callback_data=(
                        f"{CASCADE_ROUTE_OFF_CALLBACK_PREFIX}{chain_id}:{digest}"
                    ),
                )
            )
        else:
            if replace_existing:
                lines.append(
                    f"👤 <code>{safe_name}</code> · назначен другой выход"
                )
            else:
                lines.append(f"👤 <code>{safe_name}</code> · без каскада")
            if not cascade_available:
                has_blocked_clients = True
                continue
            label = (
                f"🔁 Заменить: {short_name}"
                if replace_existing
                else f"➕ Назначить: {short_name}"
            )
            route_buttons.append(
                types.InlineKeyboardButton(
                    label,
                    callback_data=(
                        f"{CASCADE_ROUTE_ON_CALLBACK_PREFIX}{chain_id}:{digest}"
                    ),
                )
            )

    if has_unverified_active_route:
        lines.extend(
            [
                "",
                "⚠️ Проверка подключения не пройдена. Новые назначения заблокированы; "
                "уже назначенным пользователям можно вернуть общий маршрут.",
            ]
        )
    if has_blocked_clients:
        lines.extend(
            [
                "",
                "⛔ Чтобы назначить каскад, сначала проверьте подключение "
                "к выходному серверу.",
            ]
        )

    _add_buttons_two_per_row(keyboard, route_buttons)
    return "\n".join(lines)


def handle_cascade_route_callback(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)

    enabled = data.startswith(CASCADE_ROUTE_ON_CALLBACK_PREFIX)
    prefix = (
        CASCADE_ROUTE_ON_CALLBACK_PREFIX
        if enabled
        else CASCADE_ROUTE_OFF_CALLBACK_PREFIX
    )
    payload = data.removeprefix(prefix)
    chain_id, separator, digest = payload.partition(":")
    if not separator or len(digest) != 12:
        return CallbackResponse("Некорректная команда маршрутизации", show_alert=True)

    registry = load_registry()
    if chain_id not in registry["chains"]:
        return CallbackResponse("Каскад не найден", show_alert=True)

    try:
        clients = discover_cascade_clients(config_manager.load_xray_config())
        matches = [
            item
            for item in clients
            if hashlib.sha256(item["name"].encode("utf-8")).hexdigest()[:12] == digest
        ]
        if len(matches) != 1:
            raise ValueError("Клиент не найден или идентификатор неоднозначен")

        client_name = matches[0]["name"]
        if enabled:
            connection_check = get_connection_check(chain_id)
            if not connection_check or connection_check.get("success") is not True:
                return CallbackResponse(
                    "Каскад не включён: соединение с выходным сервером "
                    "не проверено или проверка не пройдена. "
                    "Сначала выполните успешную проверку связи.",
                    show_alert=True,
                )

        result = apply_client_cascade_route(chain_id, client_name, enabled=enabled)
    except Exception as error:
        return CallbackResponse(
            f"Маршрут не изменён: {html.escape(type(error).__name__)}: "
            f"{html.escape(str(error))}",
            show_alert=True,
        )

    show_cascade_chain_clients(
        bot, cid, call, f"{CASCADE_CHAIN_CLIENTS_CALLBACK_PREFIX}{chain_id}"
    )
    return CallbackResponse(result["message"])


def _cascade_rule_details(chain_id):
    try:
        config = config_manager.load_xray_config()
    except Exception:
        return "⚠️ Не удалось прочитать правила использования каскада."
    tag = f"zvertbot-cascade-{chain_id}"
    routing = config.get("routing", {})
    rules = routing.get("rules", []) if isinstance(routing, dict) else []
    if not isinstance(rules, list):
        return "⚠️ Не удалось определить правила использования каскада."
    matching = [
        rule
        for rule in rules
        if isinstance(rule, dict) and rule.get("outboundTag") == tag
    ]
    if not matching:
        return "⚪ Пока ни один клиент не использует этот каскад."
    lines = []
    for rule in matching:
        inbound = rule.get("inboundTag")
        users = rule.get("user")
        inbound_text = (
            ", ".join(map(str, inbound)) if isinstance(inbound, list) else "любой вход"
        )
        users_text = (
            ", ".join(map(str, users)) if isinstance(users, list) else "все клиенты"
        )
        condition_labels = {
            "domain": "домены",
            "ip": "IP",
            "port": "порты",
            "network": "сеть",
            "protocol": "протоколы",
            "source": "источники",
            "sourcePort": "исходные порты",
        }
        conditions = [
            f"{label}: {rule[key]}"
            for key, label in condition_labels.items()
            if key in rule
        ]
        extra = "; ".join(conditions) if conditions else "без дополнительных условий"
        lines.append(
            f"Трафик с входа <code>{html.escape(inbound_text)}</code>, "
            f"клиенты <code>{html.escape(users_text)}</code>; "
            f"{html.escape(extra)}."
        )
    return "\n".join(lines)


def show_cascade_chain(bot, cid, call, data):
    return _render_cascade_chain(bot, cid, call, data, manage_clients=False)


def show_cascade_chain_clients(bot, cid, call, data):
    return _render_cascade_chain(bot, cid, call, data, manage_clients=True)


def _cascade_assigned_clients(chain_id):
    try:
        config = config_manager.load_xray_config()
        clients = discover_cascade_clients(config)
        return [
            client["name"]
            for client in clients
            if inspect_client_route(
                config, chain_id, client["name"], client
            )["effective"]
        ]
    except Exception:
        return None


def _render_cascade_chain(bot, cid, call, data, manage_clients=False):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    callback_prefix = (
        CASCADE_CHAIN_CLIENTS_CALLBACK_PREFIX
        if manage_clients
        else CASCADE_CHAIN_VIEW_CALLBACK_PREFIX
    )
    chain_id = data.removeprefix(callback_prefix)
    registry = load_registry()
    chain = registry["chains"].get(chain_id)
    if chain is None:
        return CallbackResponse("Каскад не найден", show_alert=True)

    nodes = registry["nodes"]
    ids = chain.get("node_ids", [])
    entry = nodes.get(ids[0], {}) if len(ids) > 0 else {}
    exit_node = nodes.get(ids[1], {}) if len(ids) > 1 else {}
    chain_name = html.escape(
        format_cascade_route_label(chain, nodes, include_icon=False)
    )
    outbound_state = _cascade_outbound_state(chain_id)
    keyboard = types.InlineKeyboardMarkup(row_width=2)

    # Экран клиентов отвечает только за назначения маршрутов.
    # Управление выходным подключением остаётся в основной карточке каскада.
    if manage_clients:
        if outbound_state is True:
            clients_text = _cascade_route_controls(chain_id, keyboard)
            try:
                connection = get_cascade_credentials(chain_id)
            except Exception:
                connection = None
            if not connection:
                keyboard.row(
                    types.InlineKeyboardButton(
                        "🔌 Настроить подключение",
                        callback_data=(
                            f"{CASCADE_CHAIN_CONFIGURE_CALLBACK_PREFIX}{chain_id}"
                        ),
                    )
                )
            else:
                connection_check = get_connection_check(chain_id)
                if not connection_check or connection_check.get("success") is not True:
                    keyboard.row(
                        types.InlineKeyboardButton(
                            "🔎 Проверить подключение",
                            callback_data=(
                                f"{CASCADE_CHAIN_CHECK_CALLBACK_PREFIX}{chain_id}:clients"
                            ),
                        )
                    )
        elif outbound_state is None:
            clients_text = "⚠️ Не удалось прочитать настройки Xray."
        else:
            try:
                saved_connection = get_cascade_credentials(chain_id)
            except Exception:
                saved_connection = None
            if saved_connection:
                clients_text = (
                    "Подключение сохранено, но outbound отсутствует в Xray. "
                    "Сначала восстановите его."
                )
                keyboard.row(
                    types.InlineKeyboardButton(
                        "🔌 Восстановить подключение в Xray",
                        callback_data=(
                            f"{CASCADE_CHAIN_CONFIGURE_CALLBACK_PREFIX}"
                            f"{chain_id}:restore"
                        ),
                    )
                )
            else:
                clients_text = "Сначала добавьте выходное подключение каскада."
                keyboard.row(
                    types.InlineKeyboardButton(
                        "🔌 Добавить подключение",
                        callback_data=f"{CASCADE_CHAIN_CONFIGURE_CALLBACK_PREFIX}{chain_id}",
                    )
                )

        add_buttons_two_per_row(keyboard, [
            types.InlineKeyboardButton(
                "⬅️ Назад",
                callback_data=f"{CASCADE_CHAIN_VIEW_CALLBACK_PREFIX}{chain_id}",
            )
        ])
        screen_text = (
            f"👥 <b>Назначение клиентов · {chain_name}</b>\n\n"
            f"{clients_text}"
        )
        bot.edit_message_text(
            screen_text,
            cid,
            call.message.message_id,
            parse_mode="HTML",
            reply_markup=keyboard,
        )
        return CallbackResponse()

    connection = get_cascade_credentials(chain_id)
    check = get_connection_check(chain_id) if connection else None
    assigned_clients = _cascade_assigned_clients(chain_id)
    if assigned_clients is None:
        clients_status = "⚠️ Не удалось прочитать назначения клиентов."
    elif assigned_clients:
        clients_status = "\n".join(
            f"👤 <code>{html.escape(name)}</code>" for name in assigned_clients
        )
    else:
        clients_status = "Пока нет клиентов, использующих этот каскад."

    if connection:
        address = html.escape(str(connection["address"]))
        port = html.escape(str(connection["port"]))
        connection_status = (
            f"✅ <b>Параметры VLESS сохранены</b>\n<code>{address}:{port}</code>"
        )
        if check:
            try:
                checked_at = (
                    datetime.fromisoformat(check["checked_at"])
                    .astimezone()
                    .strftime("%d.%m.%Y · %H:%M")
                )
            except (KeyError, TypeError, ValueError):
                checked_at = "дата неизвестна"
            success = check.get("success") is True
            indicator = "🟢" if success else "🔴"
            check_label = (
                "HTTPS-запрос выполнен" if success else "HTTPS-запрос не выполнен"
            )
            connection_status += (
                f"\n{indicator} <b>{check_label}</b>\n<code>{checked_at}</code>"
            )
        else:
            connection_status += "\n⚪ HTTPS-запрос ещё не проверялся"
    else:
        connection_status = "⚪ Выходное подключение не настроено"

    if outbound_state is True:
        connection_status += "\n📦 Добавлено в конфигурацию Xray"
    elif outbound_state is None:
        connection_status += "\n⚠️ Не удалось прочитать конфигурацию Xray"
    else:
        connection_status += "\n⚪ Не добавлено в конфигурацию Xray"

    entry_name = html.escape(str(entry.get("name", "—")))
    entry_host = html.escape(str(entry.get("host", "—")))
    exit_name = html.escape(str(exit_node.get("name", "—")))
    exit_host = html.escape(str(exit_node.get("host", "—")))
    entry_location = html.escape(
        format_cascade_location(
            entry.get("location") or entry.get("name") or "Входной сервер"
        )
    )
    exit_location = html.escape(
        format_cascade_location(
            exit_node.get("location") or exit_node.get("name") or "Выходной сервер"
        )
    )

    _, cascade_label = _cascade_route_summary(chain_id)
    if outbound_state is True and (not check or check.get("success") is not True):
        state_icon = "⚠️"
        cascade_label = (
            "Проверка не пройдена"
            if check and check.get("success") is False
            else "Проверка не выполнялась"
        )
    elif assigned_clients is None:
        state_icon = "⚠️"
        cascade_label = "Не удалось определить назначенных клиентов"
    elif outbound_state is True:
        count = len(assigned_clients)
        state_icon = "✅" if count else "⚪"
        if count == 1:
            client_label = "1 клиент"
        elif count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14):
            client_label = f"{count} клиента"
        else:
            client_label = f"{count} клиентов"
        cascade_label = f"Используют каскад: {client_label}"
    elif cascade_label in ("Состояние не определено", "Нет VLESS-клиентов"):
        state_icon = "⚠️"
    else:
        state_icon = "⚪"

    screen_text = (
        f"🔗 <b>VPN-каскад · {chain_name}</b>\n\n"
        "<b>🌐 Серверы маршрута</b>\n"
        f"➜ <b>ВХОД</b> · {entry_name} · {entry_location}\n"
        f"<code>{entry_host}</code>\n"
        "⬇️\n"
        f"➜ <b>ВЫХОД</b> · {exit_name} · {exit_location}\n"
        f"<code>{exit_host}</code>\n\n"
        f"{connection_status}\n\n"
        f"<b>👥 Используют каскад</b>\n"
        f"{clients_status}\n\n"
        f"{state_icon} <b>{cascade_label}</b>"
    )

    action_buttons = []
    if outbound_state is False and connection:
        action_buttons.append(
            types.InlineKeyboardButton(
                "🔌 Восстановить подключение в Xray",
                callback_data=(
                    f"{CASCADE_CHAIN_CONFIGURE_CALLBACK_PREFIX}{chain_id}:restore"
                ),
            )
        )
    if outbound_state is True and connection:
        action_buttons.extend(
            [
                types.InlineKeyboardButton(
                    "🧪 Проверить подключение",
                    callback_data=f"{CASCADE_CHAIN_CHECK_CALLBACK_PREFIX}{chain_id}",
                ),
                types.InlineKeyboardButton(
                    "👥 Назначить клиентам",
                    callback_data=f"{CASCADE_CHAIN_CLIENTS_CALLBACK_PREFIX}{chain_id}",
                ),
            ]
        )
    if connection:
        action_buttons.append(
            types.InlineKeyboardButton(
                "🔧 Изменить параметры VLESS",
                callback_data=f"{CASCADE_CHAIN_CONFIGURE_CALLBACK_PREFIX}{chain_id}",
            )
        )
    else:
        action_buttons.append(
            types.InlineKeyboardButton(
                "🔌 Добавить подключение",
                callback_data=f"{CASCADE_CHAIN_CONFIGURE_CALLBACK_PREFIX}{chain_id}",
            )
        )
    if outbound_state is True:
        action_buttons.append(
            types.InlineKeyboardButton(
                "⛔ Отключить от Xray",
                callback_data=f"{CASCADE_OUTBOUND_DELETE_CALLBACK_PREFIX}{chain_id}",
            )
        )
    if _cascade_chain_delete_block_reason(chain_id) is None:
        action_buttons.append(
            types.InlineKeyboardButton(
                "🗑 Удалить каскад",
                callback_data=CASCADE_CHAIN_DELETE_CALLBACK_PREFIX + chain_id,
            )
        )

    _add_buttons_two_per_row(
        keyboard,
        [
            *action_buttons,
            types.InlineKeyboardButton(
                "⬅️ Назад", callback_data=CASCADE_CHAINS_CALLBACK
            ),
        ],
    )
    bot.edit_message_text(
        screen_text,
        cid,
        call.message.message_id,
        parse_mode="HTML",
        reply_markup=keyboard,
    )
    return CallbackResponse()


def check_cascade_chain_connection(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)

    chain_id = data.removeprefix(CASCADE_CHAIN_CHECK_CALLBACK_PREFIX)
    return_to_clients = chain_id.endswith(":clients")
    if return_to_clients:
        chain_id = chain_id.removesuffix(":clients")
    try:
        registry = load_registry()
    except Exception:
        return CallbackResponse(
            "Реестр каскадов недоступен. Проверка невозможна.",
            show_alert=True,
        )
    chain = registry["chains"].get(chain_id)
    if chain is None:
        return CallbackResponse("Каскад не найден", show_alert=True)

    try:
        connection = get_cascade_credentials(chain_id)
    except Exception:
        return CallbackResponse(
            "Хранилище подключений каскада недоступно. Проверка невозможна.",
            show_alert=True,
        )
    if not connection:
        return CallbackResponse(
            "Сначала настройте выходное подключение",
            show_alert=True,
        )

    bot.edit_message_text(
        "⏳ <b>Проверка соединения</b>\n\n"
        "Проверяем VLESS Reality через выходной сервер.\n"
        "Работающий Xray не затрагивается.",
        cid,
        call.message.message_id,
        parse_mode="HTML",
    )

    try:
        result = check_cascade_connection(connection, chain_id)
    except Exception:
        result = {
            "success": False,
            "message": "Во время проверки произошла внутренняя ошибка.",
        }

    if (
        not isinstance(result, dict)
        or type(result.get("success")) is not bool
    ):
        result = {
            "success": False,
            "message": "Проверка вернула некорректный результат.",
        }
    message = result.get("message")
    if not isinstance(message, str):
        message = "Результат проверки отсутствует."
    try:
        saved = save_connection_check_if_current(
            chain_id,
            chain,
            connection,
            {"success": result["success"], "message": message},
        )
    except Exception:
        return CallbackResponse(
            "Не удалось безопасно сохранить результат проверки.",
            show_alert=True,
        )
    if not saved:
        return CallbackResponse(
            "Каскад или его подключение изменились во время проверки. "
            "Устаревший результат не сохранён.",
            show_alert=True,
        )

    if return_to_clients:
        show_cascade_chain_clients(
            bot,
            cid,
            call,
            f"{CASCADE_CHAIN_CLIENTS_CALLBACK_PREFIX}{chain_id}",
        )
    else:
        show_cascade_chain(
            bot,
            cid,
            call,
            f"{CASCADE_CHAIN_VIEW_CALLBACK_PREFIX}{chain_id}",
        )
    return CallbackResponse()


@admin_draft_lock(lambda bot, cid, *_args, **_kwargs: cid)
def cancel_cascade_connection(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)

    draft = get_owned_draft(CASCADE_CONNECTION_DRAFTS, cid, call)
    if draft is None:
        if CASCADE_CONNECTION_DRAFTS.get(cid) is None:
            if INPUT_REQUEST_MSGS.get(cid) == call.message.message_id:
                bot.clear_step_handler_by_chat_id(cid)
                INPUT_REQUEST_MSGS.pop(cid, None)
            return CallbackResponse(
                "Сессия настройки истекла. Начните настройку заново.",
                show_alert=True,
            )
        return CallbackResponse(
            "Сессию настройки начал другой администратор.",
            show_alert=True,
        )

    if INPUT_REQUEST_MSGS.get(cid) != call.message.message_id:
        return CallbackResponse(
            "Эта кнопка устарела. Откройте актуальную карточку каскада.",
            show_alert=True,
        )

    chain_id = draft["chain_id"]
    CASCADE_CONNECTION_DRAFTS.pop(cid, None)
    bot.clear_step_handler_by_chat_id(cid)
    INPUT_REQUEST_MSGS.pop(cid, None)

    return show_cascade_chain(
        bot,
        cid,
        call,
        f"{CASCADE_CHAIN_VIEW_CALLBACK_PREFIX}{chain_id}",
    )


def cascade_connection_cancel_kb():
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton(
            "✖️ Отмена",
            callback_data=CASCADE_CONNECTION_CANCEL_CALLBACK,
        )
    )
    return kb


@admin_draft_lock(lambda bot, cid, *_args, **_kwargs: cid)
def start_configure_cascade_connection(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)

    action = data.removeprefix(CASCADE_CHAIN_CONFIGURE_CALLBACK_PREFIX)
    restore_requested = action.endswith(":restore")
    chain_id = action.removesuffix(":restore") if restore_requested else action
    registry = load_registry()
    chain = registry["chains"].get(chain_id)
    if chain is None:
        return CallbackResponse("Каскад не найден", show_alert=True)

    if restore_requested:
        outbound_state = _cascade_outbound_state(chain_id)
        if outbound_state is not False:
            return CallbackResponse(
                "Восстановление доступно только когда outbound отсутствует в Xray.",
                show_alert=True,
            )
        try:
            connection = get_cascade_credentials(chain_id)
        except Exception:
            return CallbackResponse(
                "Не удалось прочитать сохранённые параметры VLESS.",
                show_alert=True,
            )
        if not connection:
            return CallbackResponse(
                "Сохранённые параметры VLESS не найдены. Добавьте подключение заново.",
                show_alert=True,
            )
        try:
            apply_result = apply_cascade_connection_update(chain_id, connection)
        except Exception as error:
            return CallbackResponse(
                "Не удалось восстановить подключение в Xray: "
                f"{html.escape(str(error))}",
                show_alert=True,
            )
        show_cascade_chain(
            bot,
            cid,
            call,
            f"{CASCADE_CHAIN_VIEW_CALLBACK_PREFIX}{chain_id}",
        )
        return CallbackResponse(
            "Подключение восстановлено в Xray. "
            f"Резервная копия: {apply_result['backup']}"
        )

    node_ids = chain.get("node_ids", [])
    exit_node = registry["nodes"].get(node_ids[1], {}) if len(node_ids) > 1 else {}
    if "exit" not in exit_node.get("roles", []):
        return CallbackResponse(
            "У каскада не настроен выходной сервер", show_alert=True
        )

    owner_id = draft_owner_id(call, cid)
    active_flow = _replace_cascade_input_drafts(bot, cid, owner_id)
    if active_flow is not None:
        return CallbackResponse(
            f"Сейчас активно {active_flow}, начатое другим администратором.",
            show_alert=True,
        )

    bot.clear_step_handler_by_chat_id(cid)
    CASCADE_CONNECTION_DRAFTS[cid] = {
        "owner_id": owner_id,
        "chain_id": chain_id,
    }
    connection = get_cascade_credentials(chain_id)
    action = "Изменение" if connection else "Добавление"
    bot.edit_message_text(
        f"🔌 <b>{action} выходного подключения</b>\n\n"
        "Отправьте VLESS Reality TCP-ссылку для текущего выходного сервера.\n"
        "Сообщение со ссылкой бот удалит автоматически после получения.",
        cid,
        call.message.message_id,
        parse_mode="HTML",
        reply_markup=cascade_connection_cancel_kb(),
    )
    INPUT_REQUEST_MSGS[cid] = call.message.message_id
    bot.register_next_step_handler(call.message, process_cascade_vless_link)
    return CallbackResponse()


@admin_draft_lock(lambda message: message.chat.id)
def process_cascade_vless_link(message):
    cid = message.chat.id
    if not is_admin_actor(
        cid,
        getattr(getattr(message, "from_user", None), "id", None),
        telegram_bot,
    ):
        telegram_bot.register_next_step_handler_by_chat_id(cid, process_cascade_vless_link)
        return

    draft = get_owned_draft(CASCADE_CONNECTION_DRAFTS, cid, message)
    if draft is None:
        if CASCADE_CONNECTION_DRAFTS.get(cid) is not None:
            # This input may contain a VLESS secret; remove it from shared chats.
            safe_delete(telegram_bot, cid, message.message_id)
            telegram_bot.send_message(
                cid,
                "⚠️ Настройку подключения начал другой администратор. "
                "Его ввод не был изменён.",
            )
            telegram_bot.register_next_step_handler_by_chat_id(
                cid, process_cascade_vless_link
            )
        else:
            INPUT_REQUEST_MSGS.pop(cid, None)
            telegram_bot.send_message(
                cid,
                "⌛ Сессия настройки подключения истекла. "
                "Откройте карточку каскада и начните заново.",
            )
        return

    link = (message.text or "").strip()
    safe_delete(telegram_bot, cid, message.message_id)
    chain_id = draft["chain_id"]

    if link.lower() == "/cancel":
        CASCADE_CONNECTION_DRAFTS.pop(cid, None)
        telegram_bot.clear_step_handler_by_chat_id(cid)
        request_message_id = INPUT_REQUEST_MSGS.pop(cid, None)
        if request_message_id:
            return_call = SimpleNamespace(
                message=SimpleNamespace(message_id=request_message_id)
            )
            show_cascade_chain(
                telegram_bot,
                cid,
                return_call,
                f"{CASCADE_CHAIN_VIEW_CALLBACK_PREFIX}{chain_id}",
            )
        return

    try:
        connection = parse_vless_reality_link(link)
        registry = load_registry()
        chain = registry["chains"].get(chain_id)
        if chain is None:
            raise ValueError("Каскад больше не существует")
        node_ids = chain.get("node_ids", [])
        exit_node = registry["nodes"].get(node_ids[1], {}) if len(node_ids) > 1 else {}
        expected_host = exit_node.get("host", "").strip().rstrip(".").lower()
        actual_host = connection["address"].strip().rstrip(".").lower()
        if not expected_host or actual_host != expected_host:
            raise ValueError(
                "Адрес в ссылке не совпадает с адресом выходного сервера каскада"
            )
    except ValueError as error:
        sent_message = telegram_bot.send_message(
            cid,
            f"❌ {error}\n\nОтправьте корректную ссылку подключения.",
            reply_markup=cascade_connection_cancel_kb(),
        )
        CASCADE_CONNECTION_DRAFTS[cid] = draft
        INPUT_REQUEST_MSGS[cid] = sent_message.message_id
        telegram_bot.register_next_step_handler_by_chat_id(
            cid, process_cascade_vless_link
        )
        return

    try:
        apply_result = apply_cascade_connection_update(chain_id, connection)
    except Exception as error:
        sent_message = telegram_bot.send_message(
            cid,
            "❌ Не удалось применить новое подключение.\n\n"
            f"{html.escape(str(error))}\n\n"
            "Исходные данные восстановлены, если откат завершился успешно. "
            "Отправьте другую ссылку или отмените операцию.",
            parse_mode="HTML",
            reply_markup=cascade_connection_cancel_kb(),
        )
        CASCADE_CONNECTION_DRAFTS[cid] = draft
        INPUT_REQUEST_MSGS[cid] = sent_message.message_id
        telegram_bot.register_next_step_handler_by_chat_id(
            cid, process_cascade_vless_link
        )
        return

    CASCADE_CONNECTION_DRAFTS.pop(cid, None)
    INPUT_REQUEST_MSGS.pop(cid, None)
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton(
            "⬅️ Назад",
            callback_data=f"{CASCADE_CHAIN_VIEW_CALLBACK_PREFIX}{chain_id}",
        )
    )
    telegram_bot.send_message(
        cid,
        "✅ <b>Выходное подключение сохранено</b>\n\n"
        f"Сервер: <code>{html.escape(str(connection['address']))}:"
        f"{connection['port']}</code>\n"
        "Xray обновлён и перезапущен. Проверьте связь кнопкой проверки.\n"
        f"Резервная копия: <code>{html.escape(str(apply_result['backup']))}</code>",
        parse_mode="HTML",
        reply_markup=kb,
    )


def cascade_role_kb():
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton(
            "⬅ Входной сервер",
            callback_data=f"{CASCADE_ROLE_CALLBACK_PREFIX}entry",
        ),
        types.InlineKeyboardButton(
            "➡ Выходной сервер",
            callback_data=f"{CASCADE_ROLE_CALLBACK_PREFIX}exit",
        ),
        types.InlineKeyboardButton(
            "↔ Оба назначения",
            callback_data=f"{CASCADE_ROLE_CALLBACK_PREFIX}both",
        ),
    )
    kb.add(
        types.InlineKeyboardButton(
            "✖️ Отменить добавление",
            callback_data=CASCADE_NODE_CANCEL_CALLBACK,
        )
    )
    return kb


@admin_draft_lock(lambda bot, cid, *_args, **_kwargs: cid)
def cancel_cascade_node_add(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)

    error = _cascade_draft_callback_error(
        CASCADE_NODE_DRAFTS, cid, call, "добавления сервера"
    )
    if error is not None:
        return error
    _clear_cascade_draft(bot, CASCADE_NODE_DRAFTS, cid)
    return show_cascade_nodes(
        bot,
        cid,
        call,
        CASCADE_NODES_CALLBACK,
        notice="Добавление сервера отменено",
    )


@admin_draft_lock(lambda bot, cid, *_args, **_kwargs: cid)
def handle_cascade_role_callback(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)

    error = _cascade_draft_callback_error(
        CASCADE_NODE_DRAFTS, cid, call, "добавления сервера"
    )
    if error is not None:
        return error

    role = data.removeprefix(CASCADE_ROLE_CALLBACK_PREFIX)
    role_mapping = {
        "entry": ["entry"],
        "exit": ["exit"],
        "both": ["entry", "exit"],
    }
    roles = role_mapping.get(role)
    if roles is None:
        return CallbackResponse("Некорректная роль", show_alert=True)

    draft = get_owned_draft(CASCADE_NODE_DRAFTS, cid, call)
    if not draft or not draft.get("name"):
        return CallbackResponse(
            "Черновик сервера не найден. Начните добавление заново.",
            show_alert=True,
        )

    draft["roles"] = roles
    draft["stage"] = "host"
    prompt = telegram_bot.send_message(
        cid,
        "✅ Роль сервера: <b>"
        f"{html.escape(format_cascade_node_roles(roles))}</b>\n\n"
        "Шаг 3 из 4. Введите IPv4/IPv6-адрес или доменное имя "
        "(без порта и https://):",
        parse_mode="HTML",
        reply_markup=cascade_node_cancel_kb(),
    )
    _store_cascade_draft_prompt(CASCADE_NODE_DRAFTS, cid, draft, prompt)
    telegram_bot.register_next_step_handler_by_chat_id(
        cid, process_cascade_node_host
    )
    return CallbackResponse("Теперь укажите адрес сервера")


def request_cascade_node_delete(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)

    node_id = data.removeprefix(CASCADE_NODE_DELETE_CALLBACK_PREFIX)
    try:
        registry = load_registry()
    except Exception:
        return CallbackResponse(
            "Реестр каскадов недоступен. Удаление запрещено.",
            show_alert=True,
        )
    node = registry["nodes"].get(node_id)
    if node is None:
        return CallbackResponse("Сервер не найден", show_alert=True)

    used_by = [
        format_cascade_route_label(chain, registry["nodes"])
        for chain in registry["chains"].values()
        if node_id in chain.get("node_ids", [])
    ]
    if used_by:
        return CallbackResponse(
            "Нельзя удалить сервер: он используется в каскаде " + ", ".join(used_by),
            show_alert=True,
        )

    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton(
            "🗑 Да, удалить сервер",
            callback_data=CASCADE_NODE_DELETE_CONFIRM_CALLBACK_PREFIX + node_id,
        ),
        types.InlineKeyboardButton(
            "↩️ Отмена",
            callback_data=CASCADE_NODES_CALLBACK,
        ),
    )
    bot.edit_message_text(
        f"⚠️ <b>Удаление сервера</b>\n\n"
        f"Сервер: <b>{html.escape(node['name'])}</b>\n"
        f"Адрес: <code>{html.escape(node['host'])}</code>\n\n"
        "Будет удалена только запись из реестра. Сам сервер и его Xray "
        "не затрагиваются. Продолжить?",
        cid,
        call.message.message_id,
        parse_mode="HTML",
        reply_markup=kb,
    )
    return CallbackResponse()


@admin_draft_lock(lambda bot, cid, *_args, **_kwargs: cid)
@client_operation_lock
def confirm_cascade_node_delete(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)

    node_id = data.removeprefix(CASCADE_NODE_DELETE_CONFIRM_CALLBACK_PREFIX)
    try:
        registry = load_registry()
    except Exception:
        return CallbackResponse(
            "Реестр каскадов недоступен. Удаление запрещено.",
            show_alert=True,
        )
    if node_id not in registry["nodes"]:
        return CallbackResponse("Сервер уже отсутствует", show_alert=True)

    try:
        delete_node(node_id)
    except ValueError as exc:
        return CallbackResponse(str(exc), show_alert=True)
    except Exception as exc:
        return CallbackResponse(
            f"Ошибка удаления сервера: {type(exc).__name__}",
            show_alert=True,
        )

    show_cascade_nodes(bot, cid, call, CASCADE_NODES_CALLBACK, notice="Сервер удалён")
    return CallbackResponse("Сервер удалён")


def request_cascade_chain_delete(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)

    chain_id = data.removeprefix(CASCADE_CHAIN_DELETE_CALLBACK_PREFIX)
    try:
        registry = load_registry()
    except Exception:
        return CallbackResponse(
            "Реестр каскадов недоступен. Удаление запрещено.",
            show_alert=True,
        )
    chain = registry["chains"].get(chain_id)
    if chain is None:
        return CallbackResponse("Каскад не найден", show_alert=True)

    reason = _cascade_chain_delete_block_reason(chain_id)
    if reason:
        return CallbackResponse(reason, show_alert=True)

    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton(
            "🗑 Да, удалить каскад",
            callback_data=CASCADE_CHAIN_DELETE_CONFIRM_CALLBACK_PREFIX + chain_id,
        ),
        types.InlineKeyboardButton(
            "↩️ Отмена",
            callback_data=CASCADE_CHAIN_VIEW_CALLBACK_PREFIX + chain_id,
        ),
    )
    chain_label = html.escape(
        format_cascade_route_label(chain, registry["nodes"])
    )
    bot.edit_message_text(
        f"⚠️ <b>Удаление каскада</b>\n\n"
        f"Каскад: <b>{chain_label}</b>\n"
        f"ID: <code>{chain_id}</code>\n\n"
        "Будут удалены каскад, сохранённые параметры подключения "
        "и результаты проверок. Если выходное подключение есть в Xray, "
        "оно и принадлежащие ему индивидуальные маршруты будут удалены "
        "в той же операции.\n\n"
        "Продолжить?",
        cid,
        call.message.message_id,
        parse_mode="HTML",
        reply_markup=kb,
    )
    return CallbackResponse()


@admin_draft_lock(lambda bot, cid, *_args, **_kwargs: cid)
@client_operation_lock
def confirm_cascade_chain_delete(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)

    chain_id = data.removeprefix(CASCADE_CHAIN_DELETE_CONFIRM_CALLBACK_PREFIX)
    try:
        registry = load_registry()
    except Exception:
        return CallbackResponse(
            "Реестр каскадов недоступен. Удаление запрещено.",
            show_alert=True,
        )
    chain = registry["chains"].get(chain_id)
    if chain is None:
        return CallbackResponse("Каскад уже отсутствует", show_alert=True)

    reason = _cascade_chain_delete_block_reason(chain_id)
    if reason:
        return CallbackResponse(reason, show_alert=True)

    try:
        backup = delete_cascade(chain_id)
    except Exception as exc:
        return CallbackResponse(
            f"Не удалось удалить каскад: {html.escape(type(exc).__name__)}: "
            f"{html.escape(str(exc))}",
            show_alert=True,
        )

    show_cascade_chains(
        bot, cid, call, CASCADE_CHAINS_CALLBACK, notice="Каскад удалён"
    )
    message = "Каскад удалён"
    if backup:
        message += f". Резервная копия Xray: {backup}"
    return CallbackResponse(message)


def request_cascade_outbound_delete(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)

    chain_id = data.removeprefix(CASCADE_OUTBOUND_DELETE_CALLBACK_PREFIX)
    try:
        registry = load_registry()
    except Exception:
        return CallbackResponse(
            "Реестр каскадов недоступен. Удаление запрещено.",
            show_alert=True,
        )
    chain = registry["chains"].get(chain_id)
    try:
        config = config_manager.load_xray_config()
        affected_clients = inspect_cascade_outbound_removal(config, chain_id)
        _, tag = build_cascade_removal_candidate(config, chain_id)
    except ValueError as error:
        return CallbackResponse(str(error), show_alert=True)
    except Exception as error:
        return CallbackResponse(
            f"Не удалось подготовить удаление: {type(error).__name__}",
            show_alert=True,
        )

    outbound = next(
        item
        for item in config.get("outbounds", [])
        if isinstance(item, dict) and item.get("tag") == tag
    )
    settings = outbound.get("settings")
    if isinstance(settings, dict):
        targets = settings.get("vnext")
        target = targets[0] if isinstance(targets, list) and targets else {}
        address = settings.get(
            "address",
            target.get("address", "?") if isinstance(target, dict) else "?",
        )
        port = settings.get(
            "port",
            target.get("port", "?") if isinstance(target, dict) else "?",
        )
    else:
        address, port = "?", "?"
    chain_label = (
        html.escape(format_cascade_route_label(chain, registry["nodes"]))
        if chain
        else "не привязан к существующему каскаду"
    )
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton(
            "⛔ Отключить от Xray",
            callback_data=CASCADE_OUTBOUND_DELETE_CONFIRM_CALLBACK_PREFIX + chain_id,
        ),
        types.InlineKeyboardButton(
            "❌ Отмена",
            callback_data=(
                f"{CASCADE_CHAIN_VIEW_CALLBACK_PREFIX}{chain_id}"
                if chain
                else CASCADE_OUTBOUNDS_CALLBACK
            ),
        ),
    )
    bot.edit_message_text(
        "⚠️ <b>Отключить каскад от Xray?</b>\n\n"
        f"🔗 <b>Каскад:</b> {chain_label}\n"
        f"🎯 <b>Выходное подключение:</b> <code>{html.escape(tag)}</code>\n"
        f"🌐 <b>Сервер назначения:</b> "
        f"<code>{html.escape(str(address))}:{html.escape(str(port))}</code>\n\n"
        "<b>1. Что будет удалено из Xray</b>\n"
        "• выходное VLESS-подключение каскада;\n"
        "• индивидуальные правила маршрутизации этого каскада;\n"
        "• ссылки на подключение в балансировщиках и наблюдателях;\n"
        "• пустые балансировщики и связанные с ними правила.\n\n"
        "<b>2. Что останется сохранённым</b>\n"
        "• сам каскад и его серверы;\n"
        "• сохранённые параметры VLESS — их не придётся вводить заново;\n"
        "• возможность снова добавить подключение в Xray.\n"
        "Результат последней проверки будет сброшен.\n\n"
        "<b>3. Что произойдёт с пользователями</b>\n"
        + (
            "• Индивидуальные маршруты будут сняты у: "
            + html.escape(", ".join(affected_clients))
            + ".\n"
            "• Их трафик продолжит идти по общим правилам и через выход "
            "по умолчанию.\n\n"
            if affected_clients
            else "• Пользовательских маршрутов через это подключение нет.\n\n"
        )
        + "⚠️ <b>Когда удаление будет запрещено</b>\n"
        "Сторонние правила или опасные зависимости "
        "(fallbackTag, proxySettings, reverse, api) заблокируют операцию.\n\n"
        "Продолжить?",
        cid,
        call.message.message_id,
        parse_mode="HTML",
        reply_markup=kb,
    )
    return CallbackResponse()


def confirm_cascade_outbound_delete(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)

    chain_id = data.removeprefix(CASCADE_OUTBOUND_DELETE_CONFIRM_CALLBACK_PREFIX)
    try:
        registry = load_registry()
    except Exception:
        return CallbackResponse(
            "Реестр каскадов недоступен. Удаление запрещено.",
            show_alert=True,
        )
    chain = registry["chains"].get(chain_id)
    try:
        backup = remove_cascade_outbound(chain_id)
    except Exception as error:
        return CallbackResponse(
            f"Подключение не удалено: {html.escape(type(error).__name__)}: "
            f"{html.escape(str(error))}",
            show_alert=True,
        )

    if chain:
        show_cascade_chain(
            bot, cid, call, f"{CASCADE_CHAIN_VIEW_CALLBACK_PREFIX}{chain_id}"
        )
    else:
        show_cascade_outbounds(bot, cid, call, CASCADE_OUTBOUNDS_CALLBACK)
    return CallbackResponse(
        "Каскад отключён от Xray. Запись каскада и параметры VLESS сохранены. "
        f"Резервная копия: {backup}"
    )
