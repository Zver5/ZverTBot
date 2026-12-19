"""Guided end-to-end VPN cascade setup for administrators."""

import hashlib
import html
from datetime import datetime, timezone
from uuid import uuid4

from telebot import types

from core.access import is_admin
from core.bot import bot as telegram_bot
from core.callback_response import CallbackResponse
from core.navigation import (
    CASCADE_WIZARD_CANCEL_CALLBACK,
    CASCADE_WIZARD_CLIENT_PREFIX,
    CASCADE_WIZARD_CONFIRM_CALLBACK,
    CASCADE_WIZARD_ENTRY_PREFIX,
    CASCADE_WIZARD_EXIT_ADD_CALLBACK,
    CASCADE_WIZARD_EXIT_PREFIX,
    CASCADE_WIZARD_SELECT_ALL_CALLBACK,
    CASCADE_WIZARD_SELECT_SPECIFIC_CALLBACK,
    CASCADE_WIZARD_SELECTION_DONE_CALLBACK,
)
from core.state import INPUT_REQUEST_MSGS
from services.cascade.config_builder import parse_vless_reality_link
from services.cascade.connection_check import check_cascade_connection
from services.cascade.connection_status import (
    delete_connection_check,
    save_connection_check,
)
from services.cascade.credentials import (
    delete_cascade_credentials,
    save_cascade_credentials,
)
from services.cascade.models import validate_cascade_host
from services.cascade.repository import (
    delete_chain,
    delete_node,
    load_registry,
    save_chain,
    save_node,
)
from services.cascade.routing import discover_cascade_clients
from services.cascade.wizard import apply_cascade_setup
from services.xray import config_manager
from utils.helpers import safe_delete

CASCADE_WIZARD_DRAFTS = {}


def _cancel_keyboard():
    keyboard = types.InlineKeyboardMarkup()
    keyboard.add(
        types.InlineKeyboardButton(
            "✖️ Отменить настройку", callback_data=CASCADE_WIZARD_CANCEL_CALLBACK
        )
    )
    return keyboard


def _edit(bot, cid, call, text, keyboard):
    bot.edit_message_text(
        text, cid, call.message.message_id, parse_mode="HTML", reply_markup=keyboard
    )


def start_cascade_wizard(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    cancel_cascade_wizard_state(cid)
    entries = [
        node
        for node in load_registry()["nodes"].values()
        if "entry" in node.get("roles", [])
    ]
    if not entries:
        keyboard = types.InlineKeyboardMarkup(row_width=2)
        keyboard.add(
            types.InlineKeyboardButton(
                "🖥 Зарегистрировать входной сервер", callback_data="cascade:add"
            ),
            types.InlineKeyboardButton("✖️ Закрыть", callback_data="nav:cascade"),
        )
        _edit(
            bot,
            cid,
            call,
            "🧭 <b>Мастер настройки VPN-каскада</b>\n\n"
            "Сначала зарегистрируйте входной сервер. После этого мастер "
            "поможет выбрать выход, проверить VLESS Reality и назначить клиентов.",
            keyboard,
        )
        return CallbackResponse()

    keyboard = types.InlineKeyboardMarkup(row_width=2)
    entry_buttons = [
        types.InlineKeyboardButton(
            f"📥 {str(node['name'])[:48]}",
            callback_data=CASCADE_WIZARD_ENTRY_PREFIX + node["id"],
        )
        for node in sorted(entries, key=lambda item: item["name"].lower())
    ]
    if entry_buttons:
        keyboard.add(*entry_buttons)
    keyboard.add(
        types.InlineKeyboardButton(
            "✖️ Отменить", callback_data=CASCADE_WIZARD_CANCEL_CALLBACK
        )
    )
    _edit(
        bot,
        cid,
        call,
        "🧭 <b>Мастер настройки VPN-каскада</b>\n\n"
        "<b>Шаг 1 из 5 · Входной сервер</b>\n"
        "Выберите сервер, на котором сейчас принимаются подключения клиентов.\n\n"
        "До последнего подтверждения рабочая конфигурация Xray не изменяется.",
        keyboard,
    )
    return CallbackResponse()


def handle_wizard_entry(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    node_id = data.removeprefix(CASCADE_WIZARD_ENTRY_PREFIX)
    entry = load_registry()["nodes"].get(node_id)
    if not entry or "entry" not in entry.get("roles", []):
        return CallbackResponse(
            "Входной сервер не найден или не имеет нужной роли", show_alert=True
        )
    CASCADE_WIZARD_DRAFTS[cid] = {"entry_node": entry, "new_exit": None}
    exits = [
        node
        for node in load_registry()["nodes"].values()
        if "exit" in node.get("roles", []) and node["id"] != node_id
    ]
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    exit_buttons = [
        types.InlineKeyboardButton(
            f"🌐 {str(node['name'])[:48]}",
            callback_data=CASCADE_WIZARD_EXIT_PREFIX + node["id"],
        )
        for node in sorted(exits, key=lambda item: item["name"].lower())
    ]
    if exit_buttons:
        keyboard.add(*exit_buttons)
    keyboard.add(
        types.InlineKeyboardButton(
            "➕ Добавить выходной сервер",
            callback_data=CASCADE_WIZARD_EXIT_ADD_CALLBACK,
        ),
        types.InlineKeyboardButton(
            "✖️ Отменить", callback_data=CASCADE_WIZARD_CANCEL_CALLBACK
        ),
    )
    _edit(
        bot,
        cid,
        call,
        f"📥 Вход: <b>{html.escape(str(entry['name']))}</b>\n\n"
        "<b>Шаг 2 из 5 · Выходной сервер</b>\n"
        "Выберите уже зарегистрированный сервер или добавьте новый.",
        keyboard,
    )
    return CallbackResponse()


def handle_wizard_exit(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    draft = CASCADE_WIZARD_DRAFTS.get(cid)
    if not draft:
        return CallbackResponse(
            "Сессия мастера не найдена. Запустите мастер заново.", show_alert=True
        )
    node_id = data.removeprefix(CASCADE_WIZARD_EXIT_PREFIX)
    node = load_registry()["nodes"].get(node_id)
    if (
        not node
        or "exit" not in node.get("roles", [])
        or node_id == draft["entry_node"]["id"]
    ):
        return CallbackResponse(
            "Выходной сервер не найден или выбран неверно", show_alert=True
        )
    draft["exit_node"] = node
    return _request_vless_link(bot, cid, call)


def start_add_wizard_exit(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    if cid not in CASCADE_WIZARD_DRAFTS:
        return CallbackResponse(
            "Сессия мастера не найдена. Запустите мастер заново.", show_alert=True
        )
    telegram_bot.clear_step_handler_by_chat_id(cid)
    _edit(
        bot,
        cid,
        call,
        "➕ <b>Новый выходной сервер</b>\n\n"
        "Шаг 1 из 3. Введите короткое название сервера:",
        _cancel_keyboard(),
    )
    INPUT_REQUEST_MSGS[cid] = call.message.message_id
    bot.register_next_step_handler(call.message, process_wizard_exit_name)
    return CallbackResponse()


def process_wizard_exit_name(message):
    cid = message.chat.id
    if not is_admin(cid):
        return
    safe_delete(telegram_bot, cid, message.message_id)
    name = (message.text or "").strip()
    if not name or len(name) > 64:
        telegram_bot.send_message(
            cid,
            "❌ Название должно содержать от 1 до 64 символов. Введите ещё раз:",
            reply_markup=_cancel_keyboard(),
        )
        telegram_bot.register_next_step_handler_by_chat_id(
            cid, process_wizard_exit_name
        )
        return
    draft = CASCADE_WIZARD_DRAFTS.get(cid)
    if not draft:
        return
    draft["new_exit"] = {"name": name}
    sent = telegram_bot.send_message(
        cid,
        f"✅ Название: <b>{html.escape(name)}</b>\n\n"
        "Шаг 2 из 3. Введите IP-адрес или доменное имя выходного "
        "сервера (без порта и https://):",
        parse_mode="HTML",
        reply_markup=_cancel_keyboard(),
    )
    INPUT_REQUEST_MSGS[cid] = sent.message_id
    telegram_bot.register_next_step_handler_by_chat_id(cid, process_wizard_exit_host)


def process_wizard_exit_host(message):
    cid = message.chat.id
    if not is_admin(cid):
        return
    safe_delete(telegram_bot, cid, message.message_id)
    draft = CASCADE_WIZARD_DRAFTS.get(cid)
    if not draft or not draft.get("new_exit"):
        return
    try:
        host = validate_cascade_host((message.text or "").strip())
        if any(
            node.get("host", "").strip().lower() == host.lower()
            for node in load_registry()["nodes"].values()
        ):
            raise ValueError(
                "Сервер с таким адресом уже зарегистрирован — выберите его в списке"
            )
    except ValueError as error:
        sent = telegram_bot.send_message(
            cid,
            f"❌ {html.escape(str(error))}\nВведите адрес ещё раз:",
            parse_mode="HTML",
            reply_markup=_cancel_keyboard(),
        )
        INPUT_REQUEST_MSGS[cid] = sent.message_id
        telegram_bot.register_next_step_handler_by_chat_id(
            cid, process_wizard_exit_host
        )
        return
    draft["new_exit"]["host"] = host
    sent = telegram_bot.send_message(
        cid,
        f"✅ Адрес: <code>{html.escape(host)}</code>\n\n"
        "Шаг 3 из 3. Укажите локацию выходного узла:\\n\\n"
        "• Код страны: 🇷🇺 RU, 🇩🇪 DE, 🇫🇮 FI — "
        "флаг и название определятся автоматически.\\n"
        "• Код и название: 🇷🇺 RU-Россия.\\n"
        "• Можно указать произвольный текст.\\n"
        "Если локация не нужна — отправьте дефис (-).",
        parse_mode="HTML",
        reply_markup=_cancel_keyboard(),
    )
    INPUT_REQUEST_MSGS[cid] = sent.message_id
    telegram_bot.register_next_step_handler_by_chat_id(
        cid, process_wizard_exit_location
    )


def process_wizard_exit_location(message):
    cid = message.chat.id
    if not is_admin(cid):
        return
    safe_delete(telegram_bot, cid, message.message_id)
    draft = CASCADE_WIZARD_DRAFTS.get(cid)
    if not draft or not draft.get("new_exit"):
        return
    location = (message.text or "").strip()
    draft["new_exit"]["location"] = "" if location == "-" else location
    draft["exit_node"] = {
        **draft["new_exit"],
        "id": uuid4().hex[:12],
        "roles": ["exit"],
        "ssh_port": 22,
        "ssh_user": "root",
        "xray_managed": False,
    }
    _send_link_prompt(cid)


def _request_vless_link(bot, cid, call):
    _edit(
        bot,
        cid,
        call,
        "🔑 <b>Параметры выходного подключения</b>\n\n"
        "<b>Шаг 3 из 5</b>\n"
        "Отправьте VLESS Reality-ссылку выходного сервера. Бот проверит её параметры, "
        "сверит адрес с выбранным сервером и проверит реальный "
        "проход HTTPS-трафика.\n\n"
        "Ссылка будет удалена из чата после получения.",
        _cancel_keyboard(),
    )
    INPUT_REQUEST_MSGS[cid] = call.message.message_id
    bot.register_next_step_handler(call.message, process_wizard_vless_link)
    return CallbackResponse()


def _send_link_prompt(cid):
    sent = telegram_bot.send_message(
        cid,
        "🔑 <b>Параметры выходного подключения</b>\n\n"
        "<b>Шаг 3 из 5</b>\n"
        "Отправьте VLESS Reality-ссылку выходного сервера. Бот проверит её параметры, "
        "сверит адрес и проверит реальный проход HTTPS-трафика.\n\n"
        "Ссылка будет удалена из чата после получения.",
        parse_mode="HTML",
        reply_markup=_cancel_keyboard(),
    )
    INPUT_REQUEST_MSGS[cid] = sent.message_id
    telegram_bot.register_next_step_handler_by_chat_id(cid, process_wizard_vless_link)


def process_wizard_vless_link(message):
    cid = message.chat.id
    if not is_admin(cid):
        cancel_cascade_wizard_state(cid)
        return
    safe_delete(telegram_bot, cid, message.message_id)
    draft = CASCADE_WIZARD_DRAFTS.get(cid)
    if not draft or not draft.get("exit_node"):
        telegram_bot.send_message(
            cid, "❌ Сессия мастера не найдена. Запустите настройку заново."
        )
        return
    link = (message.text or "").strip()
    if link.lower() == "/cancel":
        cancel_cascade_wizard_state(cid)
        telegram_bot.send_message(cid, "Настройка каскада отменена.")
        return
    try:
        connection = parse_vless_reality_link(link)
        expected = draft["exit_node"]["host"].strip().rstrip(".").lower()
        actual = connection["address"].strip().rstrip(".").lower()
        if expected != actual:
            raise ValueError(
                "Адрес в VLESS-ссылке не совпадает с выбранным выходным сервером"
            )
        chain_id = uuid4().hex
        status_message = telegram_bot.send_message(
            cid,
            "⏳ Проверяю VLESS Reality и прохождение HTTPS-трафика. "
            "Рабочая конфигурация пока не меняется.",
        )
        try:
            result = check_cascade_connection(connection, chain_id)
        finally:
            safe_delete(telegram_bot, cid, status_message.message_id)
        if not result.get("success"):
            raise ValueError(
                str(result.get("message") or "Проверка соединения не пройдена")
            )
    except ValueError as error:
        sent = telegram_bot.send_message(
            cid,
            f"❌ <b>Проверка не пройдена</b>\n\n{html.escape(str(error))}\n\n"
            "Отправьте ссылку ещё раз или отмените настройку.",
            parse_mode="HTML",
            reply_markup=_cancel_keyboard(),
        )
        INPUT_REQUEST_MSGS[cid] = sent.message_id
        telegram_bot.register_next_step_handler_by_chat_id(
            cid, process_wizard_vless_link
        )
        return
    except Exception as error:
        sent = telegram_bot.send_message(
            cid,
            f"❌ Не удалось проверить подключение "
            f"({html.escape(type(error).__name__)}). "
            "Отправьте ссылку ещё раз или отмените настройку.",
            parse_mode="HTML",
            reply_markup=_cancel_keyboard(),
        )
        INPUT_REQUEST_MSGS[cid] = sent.message_id
        telegram_bot.register_next_step_handler_by_chat_id(
            cid, process_wizard_vless_link
        )
        return

    try:
        clients = discover_cascade_clients(config_manager.load_xray_config())
    except ValueError as error:
        INPUT_REQUEST_MSGS.pop(cid, None)
        telegram_bot.send_message(
            cid,
            "❌ Не удалось безопасно получить список VLESS-клиентов: "
            f"{html.escape(str(error))}. Исправьте конфигурацию "
            "и запустите мастер заново.",
            parse_mode="HTML",
            reply_markup=_cancel_keyboard(),
        )
        return
    if not clients:
        INPUT_REQUEST_MSGS.pop(cid, None)
        telegram_bot.send_message(
            cid,
            "❌ В конфигурации Xray не найдено VLESS-клиентов. "
            "Создайте хотя бы одного клиента и запустите мастер заново.",
            reply_markup=_cancel_keyboard(),
        )
        return

    created_node = False
    chain_saved = False
    try:
        exit_node = draft["exit_node"]
        if draft.get("new_exit"):
            save_node(exit_node)
            created_node = True
        entry = draft["entry_node"]
        chain_name = f"{entry['name']} → {exit_node['name']}"[:64]
        save_chain(
            {
                "id": chain_id,
                "name": chain_name,
                "node_ids": [entry["id"], exit_node["id"]],
            }
        )
        chain_saved = True
        save_cascade_credentials(chain_id, connection)
        save_connection_check(
            chain_id,
            {
                "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "success": True,
                "message": str(result.get("message", "HTTPS-трафик успешно проверен")),
            },
        )
    except Exception:
        if chain_saved:
            delete_chain(chain_id)
        delete_cascade_credentials(chain_id)
        delete_connection_check(chain_id)
        if created_node:
            delete_node(draft["exit_node"]["id"])
        sent = telegram_bot.send_message(
            cid,
            "❌ Не удалось сохранить параметры каскада. "
            "Ничего не применено. Отправьте ссылку ещё раз.",
            reply_markup=_cancel_keyboard(),
        )
        INPUT_REQUEST_MSGS[cid] = sent.message_id
        telegram_bot.register_next_step_handler_by_chat_id(
            cid, process_wizard_vless_link
        )
        return

    draft.update(
        {
            "chain_id": chain_id,
            "connection": connection,
            "clients": clients,
            "selected_clients": set(),
            "client_tokens": {},
            "created_node": created_node,
        }
    )
    _show_client_choice(cid)


def _client_keyboard(cid, specific=False):
    draft = CASCADE_WIZARD_DRAFTS[cid]
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    if not specific:
        keyboard.add(
            types.InlineKeyboardButton(
                "👥 Все клиенты", callback_data=CASCADE_WIZARD_SELECT_ALL_CALLBACK
            ),
            types.InlineKeyboardButton(
                "👤 Выбрать клиентов",
                callback_data=CASCADE_WIZARD_SELECT_SPECIFIC_CALLBACK,
            ),
        )
    else:
        tokens = {}
        client_buttons = []
        for client in draft["clients"]:
            name = client["name"]
            token = hashlib.sha256(name.encode("utf-8")).hexdigest()[:12]
            tokens[token] = name
            mark = "☑️" if name in draft["selected_clients"] else "⬜"
            client_buttons.append(
                types.InlineKeyboardButton(
                    f"{mark} {name[:42]}",
                    callback_data=CASCADE_WIZARD_CLIENT_PREFIX + token,
                )
            )
        draft["client_tokens"] = tokens
        if client_buttons:
            keyboard.add(*client_buttons)
        keyboard.add(
            types.InlineKeyboardButton(
                "➡️ Продолжить", callback_data=CASCADE_WIZARD_SELECTION_DONE_CALLBACK
            ),
            types.InlineKeyboardButton(
                "✖️ Отменить", callback_data=CASCADE_WIZARD_CANCEL_CALLBACK
            ),
        )
        return keyboard

    keyboard.add(
        types.InlineKeyboardButton(
            "✖️ Отменить", callback_data=CASCADE_WIZARD_CANCEL_CALLBACK
        )
    )
    return keyboard


def _show_client_choice(cid, call=None, specific=False):
    draft = CASCADE_WIZARD_DRAFTS[cid]
    text = (
        "👥 <b>Шаг 4 из 5 · Клиенты</b>\n\n"
        "Проверка подключения пройдена. Найдено клиентов: "
        f"<b>{len(draft['clients'])}</b>.\n"
        "Выберите, чей трафик направить через выходной сервер. "
        "Остальные клиенты продолжат работать по текущим правилам."
    )
    keyboard = _client_keyboard(cid, specific=specific)
    if call:
        _edit(telegram_bot, cid, call, text, keyboard)
    else:
        prompt_id = INPUT_REQUEST_MSGS.pop(cid, None)
        if prompt_id:
            telegram_bot.edit_message_text(
                text, cid, prompt_id, parse_mode="HTML", reply_markup=keyboard
            )
        else:
            telegram_bot.send_message(
                cid, text, parse_mode="HTML", reply_markup=keyboard
            )


def handle_wizard_select_all(bot, cid, call, data):
    if not is_admin(cid) or cid not in CASCADE_WIZARD_DRAFTS:
        return CallbackResponse("Сессия мастера не найдена", show_alert=True)
    draft = CASCADE_WIZARD_DRAFTS[cid]
    draft["selected_clients"] = {client["name"] for client in draft["clients"]}
    return _show_wizard_preview(bot, cid, call)


def handle_wizard_select_specific(bot, cid, call, data):
    if not is_admin(cid) or cid not in CASCADE_WIZARD_DRAFTS:
        return CallbackResponse("Сессия мастера не найдена", show_alert=True)
    _show_client_choice(cid, call, specific=True)
    return CallbackResponse()


def handle_wizard_toggle_client(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    draft = CASCADE_WIZARD_DRAFTS.get(cid)
    token = data.removeprefix(CASCADE_WIZARD_CLIENT_PREFIX)
    name = draft.get("client_tokens", {}).get(token) if draft else None
    if not name:
        return CallbackResponse("Клиент не найден в текущем выборе", show_alert=True)
    selected = draft["selected_clients"]
    if name in selected:
        selected.remove(name)
    else:
        selected.add(name)
    _show_client_choice(cid, call, specific=True)
    return CallbackResponse()


def handle_wizard_selection_done(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    draft = CASCADE_WIZARD_DRAFTS.get(cid)
    if not draft or not draft.get("selected_clients"):
        return CallbackResponse("Выберите хотя бы одного клиента", show_alert=True)
    return _show_wizard_preview(bot, cid, call)


def _show_wizard_preview(bot, cid, call):
    draft = CASCADE_WIZARD_DRAFTS[cid]
    entry, exit_node = draft["entry_node"], draft["exit_node"]
    names = sorted(draft["selected_clients"], key=str.lower)
    clients_text = "\n".join(f"• {html.escape(name)}" for name in names)
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        types.InlineKeyboardButton(
            "✅ Подтвердить и применить", callback_data=CASCADE_WIZARD_CONFIRM_CALLBACK
        ),
        types.InlineKeyboardButton(
            "✖️ Отменить", callback_data=CASCADE_WIZARD_CANCEL_CALLBACK
        ),
    )
    _edit(
        bot,
        cid,
        call,
        "🧾 <b>Шаг 5 из 5 · Проверка и подтверждение</b>\n\n"
        f"📥 Вход: <b>{html.escape(entry['name'])}</b>\n"
        f"📤 Выход: <b>{html.escape(exit_node['name'])}</b>\n"
        f"🌐 Адрес: <code>{html.escape(exit_node['host'])}</code>\n"
        "🔐 VLESS Reality: <b>проверено</b>\n"
        "📡 HTTPS-трафик: <b>проверен</b>\n\n"
        f"👥 <b>Через каскад пойдут {len(names)} клиентов:</b>\n{clients_text}\n\n"
        "После подтверждения бот добавит outbound и правила выбранных клиентов, "
        "проверит конфигурацию, перезапустит Xray и проверит его состояние. "
        "При ошибке будет выполнен откат.",
        keyboard,
    )
    return CallbackResponse()


def handle_wizard_confirm(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    draft = CASCADE_WIZARD_DRAFTS.get(cid)
    if not draft or not draft.get("chain_id") or not draft.get("selected_clients"):
        return CallbackResponse(
            "Данные мастера неполные. Запустите настройку заново.", show_alert=True
        )
    _edit(
        bot,
        cid,
        call,
        "⏳ <b>Применяю каскад</b>\n\n"
        "Создаю outbound и правила маршрутизации. Проверяю Xray; "
        "при ошибке верну исходную конфигурацию.",
        types.InlineKeyboardMarkup(),
    )
    try:
        check_result = check_cascade_connection(draft["connection"], draft["chain_id"])
        save_connection_check(
            draft["chain_id"],
            {
                "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "success": bool(check_result.get("success")),
                "message": str(
                    check_result.get("message", "Повторная проверка не выполнена")
                ),
            },
        )
        if not check_result.get("success"):
            raise RuntimeError(
                str(
                    check_result.get("message")
                    or "Повторная проверка VLESS Reality не пройдена"
                )
            )
        result = apply_cascade_setup(
            draft["chain_id"],
            draft["connection"],
            sorted(draft["selected_clients"], key=str.lower),
        )
    except Exception as error:
        if "ОШИБКИ ОТКАТА" in str(error):
            draft["rollback_failed"] = True
        keyboard = types.InlineKeyboardMarkup(row_width=2)
        keyboard.add(
            types.InlineKeyboardButton(
                "🔁 Повторить применение", callback_data=CASCADE_WIZARD_CONFIRM_CALLBACK
            ),
            types.InlineKeyboardButton(
                "✖️ Отменить мастер", callback_data=CASCADE_WIZARD_CANCEL_CALLBACK
            ),
        )
        if draft.get("rollback_failed"):
            recovery_note = (
                "⚠️ Откат завершился с ошибками. Сохраните резервную копию и проверьте "
                "состояние Xray вручную. Мастер сохранит записи "
                "подключения для диагностики."
            )
        else:
            recovery_note = (
                "До применения Xray конфигурация не меняется; если ошибка произошла "
                "во время применения, мастер восстанавливает исходный "
                "файл и перезапускает Xray. "
                "Можно повторить после устранения причины."
            )
        _edit(
            bot,
            cid,
            call,
            f"❌ <b>Каскад не применён</b>\n\n"
            f"{html.escape(str(error))}\n\n{recovery_note}",
            keyboard,
        )
        return CallbackResponse("Применение не выполнено", show_alert=True)

    metadata_warning = ""
    try:
        chain = load_registry()["chains"][draft["chain_id"]]
        chain["enabled"] = True
        chain["status"] = "active"
        save_chain(chain)
    except Exception as error:
        metadata_warning = (
            "\n\n⚠️ Конфигурация Xray применена, но статус в реестре не обновлён: "
            f"{html.escape(type(error).__name__)}."
        )

    names = ", ".join(
        html.escape(name) for name in sorted(draft["selected_clients"], key=str.lower)
    )
    backup = html.escape(str(result["backup"]))
    CASCADE_WIZARD_DRAFTS.pop(cid, None)
    INPUT_REQUEST_MSGS.pop(cid, None)
    _edit(
        bot,
        cid,
        call,
        "✅ <b>VPN-каскад настроен</b>\n\n"
        f"📥 {html.escape(draft['entry_node']['name'])} → "
        f"📤 {html.escape(draft['exit_node']['name'])}\n"
        f"👥 Клиенты: {names}\n"
        f"🏷 Outbound: <code>{html.escape(result['outbound_tag'])}</code>\n"
        f"💾 Резервная копия: <code>{backup}</code>\n\n"
        "Xray активен, маршруты применены." + metadata_warning,
        _success_keyboard(),
    )
    return CallbackResponse("Каскад успешно настроен")


def _success_keyboard():
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        types.InlineKeyboardButton(
            "📊 Состояние каскада", callback_data="cascade:status"
        ),
        types.InlineKeyboardButton("↩️ В меню каскада", callback_data="nav:cascade"),
    )
    return keyboard


def cancel_cascade_wizard_state(cid):
    draft = CASCADE_WIZARD_DRAFTS.pop(cid, None)
    telegram_bot.clear_step_handler_by_chat_id(cid)
    INPUT_REQUEST_MSGS.pop(cid, None)
    if not draft:
        return False
    if draft.get("rollback_failed"):
        return True
    chain_id = draft.get("chain_id")
    if chain_id:
        try:
            delete_chain(chain_id)
        except ValueError:
            pass
        delete_cascade_credentials(chain_id)
        delete_connection_check(chain_id)
    if draft.get("created_node") and draft.get("exit_node"):
        try:
            delete_node(draft["exit_node"]["id"])
        except ValueError:
            pass
    return False


def cancel_cascade_wizard(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    rollback_failed = cancel_cascade_wizard_state(cid)
    keyboard = types.InlineKeyboardMarkup()
    keyboard.add(
        types.InlineKeyboardButton("↩️ В меню каскада", callback_data="nav:cascade")
    )
    message = (
        "⚠️ Мастер закрыт. Записи и параметры каскада сохранены для диагностики, "
        "поскольку предыдущий откат завершился с ошибками. "
        "Проверьте резервную копию и Xray."
        if rollback_failed
        else "Настройка каскада отменена. Рабочая конфигурация Xray не изменена."
    )
    _edit(bot, cid, call, message, keyboard)
    return CallbackResponse("Настройка отменена")


def show_cascade_status(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    from services.cascade.status import get_cascade_status_text

    keyboard = types.InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        types.InlineKeyboardButton(
            "🧭 Настроить каскад", callback_data="cascade:wizard:start"
        ),
        types.InlineKeyboardButton("↩️ В меню каскада", callback_data="nav:cascade"),
    )
    bot.edit_message_text(
        get_cascade_status_text(),
        cid,
        call.message.message_id,
        parse_mode="Markdown",
        reply_markup=keyboard,
    )
    return CallbackResponse()


def show_cascade_advanced(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    from ui.keyboards import cascade_advanced_kb

    _edit(
        bot,
        cid,
        call,
        "⚙️ <b>Дополнительное управление каскадом</b>\n\n"
        "Эти инструменты нужны для ручного управления узлами, цепочками, "
        "исходящими подключениями и глобальной политикой маршрутизации.",
        cascade_advanced_kb(),
    )
    return CallbackResponse()
