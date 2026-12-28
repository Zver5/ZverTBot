"""Admin CRUD for owned server-wide Xray routing rules."""

import html
import json
import secrets
from copy import deepcopy

from telebot import types

from core.access import is_admin, is_admin_actor
from core.callback_response import CallbackResponse
from services.cascade.formatting import format_registered_cascade_route
from services.cascade.repository import load_registry as load_cascade_registry
from services.xray import config_manager
from services.xray.routing_manager import (
    client_route_insert_index,
    is_api_route,
)
from services.xray.routing_rule_applier import (
    add_owned_routing_rule,
    move_owned_routing_rule,
    remove_owned_routing_rule,
    update_owned_routing_rule,
)
from services.xray.routing_rule_registry import (
    load_rule_registry,
    reconcile_rule_registry,
    rule_fingerprint,
)
from utils.admin_drafts import draft_owner_id, get_owned_draft, is_draft_owner
from utils.ttl_dict import TTLDict

LIST = "xray:routing:rules"
ADD = "xray:routing:rule:add"
ADD_CONFIRM = "xray:routing:rule:add_confirm"
EDIT_PREFIX = "xray:routing:rule:edit:"
EDIT_CONFIRM = "xray:routing:rule:edit_confirm"
DELETE_PREFIX = "xray:routing:rule:delete:"
DELETE_CONFIRM = "xray:routing:rule:delete_confirm"
MOVE_PREFIX = "xray:routing:rule:move:"
MOVE_CONFIRM = "xray:routing:rule:move_confirm"
CANCEL = "xray:routing:rule:cancel"

_DRAFTS = TTLDict(ttl=900)
_TOKENS = TTLDict(ttl=900)


def _requester(cid):
    return f"telegram-admin:{cid}"


def _token(cid, rule_id):
    tokens = _TOKENS.get(cid, {})
    token = secrets.token_hex(8)
    while token in tokens:
        token = secrets.token_hex(8)
    tokens[token] = rule_id
    _TOKENS[cid] = tokens
    return token


def _unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Повторяющийся ключ JSON: {key}")
        result[key] = value
    return result


def _reject_json_constant(value):
    raise ValueError(f"Недопустимая JSON-константа: {value}")


def _parse_rule_json(payload):
    rule = json.loads(
        payload,
        object_pairs_hook=_unique_json_object,
        parse_constant=_reject_json_constant,
    )
    if not isinstance(rule, dict) or not rule:
        raise ValueError("Routing rule должен быть непустым JSON-объектом")
    return rule


def _owned_entry(cid, token, actor_id):
    rule_id = _TOKENS.get(cid, {}).get(token)
    if not rule_id:
        return None
    try:
        entries = load_rule_registry()["rules"]
    except Exception:
        return None
    entry = next(
        (item for item in entries if item["id"] == rule_id),
        None,
    )
    if entry is None or entry["owner"] != _requester(actor_id):
        return None
    return entry


def _cancel_keyboard():
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        types.InlineKeyboardButton(
            "❌ Отмена", callback_data="xray:routing:rule:cancel"
        )
    )
    return keyboard


def _rule_target(rule, config):
    tag = rule.get("outboundTag")
    if tag:
        if tag == "direct":
            return "DIRECT"
        if tag == "block":
            return "BLOCK"
        if tag == "api":
            return "API"
        if str(tag).startswith("zvertbot-cascade-"):
            chain_id = tag.removeprefix("zvertbot-cascade-")
            try:
                return format_registered_cascade_route(
                    load_cascade_registry(), chain_id
                )
            except Exception:
                return "🔀 Каскад"
        return f"через выход «{tag}»"
    balancer = rule.get("balancerTag")
    return f"через группу «{balancer}»" if balancer else "назначение не указано"


def _rule_conditions(rule, config):
    parts = []
    inbound_tags = rule.get("inboundTag")
    if inbound_tags:
        tags = inbound_tags if isinstance(inbound_tags, list) else [inbound_tags]
        labels = []
        for tag in tags:
            inbound = next(
                (item for item in config.get("inbounds", [])
                 if isinstance(item, dict) and item.get("tag") == tag),
                None,
            )
            if inbound is None:
                labels.append(str(tag))
            else:
                protocol = str(inbound.get("protocol", "VPN")).upper()
                port = inbound.get("port")
                labels.append(f"{protocol} :{port}" if port else protocol)
        parts.append("вход: " + ", ".join(labels))
    users = rule.get("user")
    if users:
        parts.append("пользователи: " + ", ".join(map(str, users)))
    for key, title in (
        ("domain", "домены"), ("ip", "IP-адреса"),
        ("source", "адреса источника"), ("protocol", "протоколы"),
        ("network", "сеть"), ("port", "порты"),
        ("sourcePort", "порты источника"),
    ):
        value = rule.get(key)
        if value:
            values = value if isinstance(value, list) else [value]
            shown = ", ".join(str(item) for item in values[:3])
            if len(values) > 3:
                shown += f" и ещё {len(values) - 3}"
            parts.append(f"{title}: {shown}")
    if not parts:
        parts.append("весь трафик, который дошёл до этого правила")
    return "; ".join(parts)


def _describe_rule(index, rule, config):
    if is_api_route(rule):
        return "Служебный API"
    return (
        f"{_rule_conditions(rule, config)} → "
        f"{_rule_target(rule, config)}"
    )


def show_routing_rules(bot, cid, call, data=None, notice=None):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    try:
        config = config_manager.load_xray_config()
        if not isinstance(config, dict):
            raise ValueError("Конфигурация Xray должна быть объектом")
        routing = config.get("routing", {})
        if not isinstance(routing, dict):
            raise ValueError("Секция routing должна быть объектом")
        rules = routing.get("rules", [])
        if not isinstance(rules, list) or any(
            not isinstance(rule, dict) for rule in rules
        ):
            raise ValueError("routing.rules должен быть списком объектов")
        report = reconcile_rule_registry(rules)
    except Exception as error:
        return CallbackResponse(
            f"Не удалось прочитать правила: {html.escape(str(error))}",
            show_alert=True,
        )

    _TOKENS[cid] = {}
    matched = {
        item["active_indexes"][0]: item
        for item in report["matched"]
        if len(item["active_indexes"]) == 1
    }
    ambiguous = {
        index
        for item in report["ambiguous"]
        for index in item["active_indexes"]
    }
    lines = [
        "📋 <b>Правила трафика</b>",
        "",
        f"Активных правил: <b>{len(rules)}</b>",
        "Правила проверяются сверху вниз: срабатывает первое совпавшее. "
        "Поэтому порядок влияет на то, куда попадёт трафик.",
    ]
    if notice:
        lines.extend(["", html.escape(notice)])

    keyboard = types.InlineKeyboardMarkup(row_width=2)
    for index, rule in enumerate(rules):
        description = html.escape(_describe_rule(index, rule, config))
        marker = "🔒" if is_api_route(rule) else "🔐"
        lines.append(f"{marker} #{index + 1} · {description}")

        entry = matched.get(index)
        if entry is None or index in ambiguous:
            continue
        if entry["owner"] != _requester(call.from_user.id):
            continue

        token = _token(cid, entry["id"])
        keyboard.add(
            types.InlineKeyboardButton(
                f"✏️ Изменить #{index + 1}",
                callback_data=f"xray:routing:rule:edit:{token}",
            ),
            types.InlineKeyboardButton(
                f"🗑 Удалить #{index + 1}",
                callback_data=f"xray:routing:rule:delete:{token}",
            ),
        )
        movement = []
        if index > 0:
            rules_without_current = rules[:index] + rules[index + 1:]
            minimum_index = client_route_insert_index(rules_without_current)
            if index - 1 >= minimum_index:
                movement.append(
                    types.InlineKeyboardButton(
                        "⬆️ Выше",
                        callback_data=f"xray:routing:rule:move:{token}:{index - 1}",
                    )
                )
        if index < len(rules) - 1:
            movement.append(
                types.InlineKeyboardButton(
                    "⬇️ Ниже",
                    callback_data=f"xray:routing:rule:move:{token}:{index + 1}",
                )
            )
        if movement:
            keyboard.add(*movement)

    keyboard.add(
        types.InlineKeyboardButton(
            "➕ Создать правило", callback_data="xray:routing:rule:add"
        ),
        types.InlineKeyboardButton("⬅️ Назад", callback_data="xray:resources"),
    )
    bot.edit_message_text(
        "\n".join(lines),
        cid,
        call.message.message_id,
        parse_mode="HTML",
        reply_markup=keyboard,
    )
    return CallbackResponse()


def _start_input(bot, cid, call, operation, rule_id=None):
    try:
        config = config_manager.load_xray_config()
        if not isinstance(config, dict):
            raise ValueError("Конфигурация Xray должна быть объектом")
        routing = config.get("routing", {})
        if not isinstance(routing, dict):
            raise ValueError("Секция routing должна быть объектом")
        rules = routing.get("rules", [])
        if not isinstance(rules, list) or any(
            not isinstance(rule, dict) for rule in rules
        ):
            raise ValueError("routing.rules должен быть списком объектов")
    except Exception as error:
        return CallbackResponse(
            f"Не удалось подготовить операцию: {html.escape(str(error))}",
            show_alert=True,
        )
    draft = {
        "owner_id": draft_owner_id(call, cid),
        "requester": _requester(call.from_user.id),
        "operation": operation,
        "rule_id": rule_id,
        "config": deepcopy(config),
    }
    _DRAFTS[cid] = draft
    if operation == "add":
        prompt = (
            "Отправьте правило трафика в формате JSON. Это расширенный режим "
            "для ручной настройки Xray.\n"
            "Пример: <code>{\"type\":\"field\",\"domain\":["
            "\"geosite:category-ads-all\"], "
            "\"outboundTag\":\"block\"}</code>"
        )
    else:
        try:
            registry_entry = next(
                (
                    item for item in load_rule_registry()["rules"]
                    if item["id"] == rule_id
                ),
                None,
            )
        except Exception as error:
            _DRAFTS.pop(cid, None)
            return CallbackResponse(
                "Не удалось прочитать реестр правил трафика: "
                f"{html.escape(str(error))}",
                show_alert=True,
            )
        if registry_entry is None:
            _DRAFTS.pop(cid, None)
            return CallbackResponse(
                "Запись правила больше не найдена. Обновите список "
                "и повторите действие.",
                show_alert=True,
            )
        active = [
            rule for rule in rules
            if rule_fingerprint(rule) == registry_entry["fingerprint"]
        ]
        if len(active) != 1:
            _DRAFTS.pop(cid, None)
            return CallbackResponse(
                "Правило не найдено однозначно в активной конфигурации. "
                "Обновите список.",
                show_alert=True,
            )
        prompt = (
            f"Отправьте новое содержимое правила в формате JSON "
            f"<code>{html.escape(rule_id)}</code>. "
            "Идентификатор и владелец сохранятся. Ссылки на входы, выходы и группы "
            "будут проверены."
        )
    bot.send_message(
        cid, prompt, parse_mode="HTML", reply_markup=_cancel_keyboard()
    )
    bot.register_next_step_handler_by_chat_id(
        cid, lambda message: _receive_rule(bot, message)
    )
    return CallbackResponse()



_WIZARD_CONDITIONS = {
    "domain": ("🌐 Домен", "Примеры: domain:example.com, geosite:category-ads-all"),
    "ip": ("🌍 IP / подсеть", "Примеры: geoip:ru, 1.2.3.4/24"),
    "protocol": ("🔌 Протокол", "Например: bittorrent"),
    "inboundTag": ("⬇️ Вход", "Укажите tag входящего подключения"),
    "port": ("🔢 Порт назначения", "Например: 80, 443 или 1000-2000"),
    "source": ("📍 IP источника", "Например: 192.168.1.0/24"),
    "sourcePort": ("🔢 Порт источника", "Например: 12345"),
    "network": ("🌐 Тип сети", "Допустимые значения: tcp, udp, tcp,udp"),
    "user": ("👤 Пользователь", "Укажите email пользователя Xray"),
}


def _wizard_targets(config):
    targets = []
    for item in config.get("outbounds", []):
        if not isinstance(item, dict):
            continue
        tag = item.get("tag")
        if isinstance(tag, str) and tag and tag not in {"api"}:
            targets.append(("outboundTag", tag, f"Выход · {tag}"))
    routing = config.get("routing", {})
    for item in routing.get("balancers", []) if isinstance(routing, dict) else []:
        if isinstance(item, dict):
            tag = item.get("tag")
            if isinstance(tag, str) and tag:
                targets.append(("balancerTag", tag, f"Балансировщик · {tag}"))
    return targets


def _wizard_prompt_target(bot, cid, draft):
    targets = _wizard_targets(draft["config"])
    if not targets:
        _DRAFTS.pop(cid, None)
        bot.send_message(
            cid,
            "Нет доступных выходов или балансировщиков. "
            "Сначала создайте назначение.",
        )
        return
    draft["wizard_targets"] = targets
    _DRAFTS[cid] = draft
    lines = [
        "🧭 <b>Мастер правила трафика · шаг 1 из 3</b>",
        "",
        "Куда направлять совпавший трафик? Отправьте номер назначения:",
    ]
    lines.extend(
        f"{i}. {html.escape(label)}"
        for i, (_key, _tag, label) in enumerate(targets, 1)
    )
    lines.append("")
    lines.append("Для отмены используйте кнопку ниже.")
    bot.send_message(
        cid,
        "\n".join(lines),
        parse_mode="HTML",
        reply_markup=_cancel_keyboard(),
    )
    bot.register_next_step_handler_by_chat_id(
        cid, lambda message: _receive_rule_wizard(bot, message)
    )


def _wizard_prompt_condition(bot, cid, draft):
    lines = [
        "🧭 <b>Мастер правила трафика · шаг 2</b>",
        "",
        "По какому признаку отбирать трафик? Отправьте ключ условия:",
        "<code>domain</code> — домен или geosite",
        "<code>ip</code> — IP-адрес или geoip",
        "<code>protocol</code> — протокол (например bittorrent)",
        "<code>inboundTag</code> — конкретный вход",
        "<code>port</code> — порт назначения",
        "<code>source</code> — IP источника",
        "<code>sourcePort</code> — порт источника",
        "<code>network</code> — tcp / udp",
        "<code>user</code> — email пользователя",
        "<code>all</code> — весь трафик",
    ]
    bot.send_message(
        cid,
        "\n".join(lines),
        parse_mode="HTML",
        reply_markup=_cancel_keyboard(),
    )
    bot.register_next_step_handler_by_chat_id(
        cid, lambda message: _receive_rule_wizard(bot, message)
    )


def _wizard_prompt_value(bot, cid, draft):
    key = draft["wizard_condition"]
    title, example = _WIZARD_CONDITIONS[key]
    bot.send_message(
        cid,
        f"🧭 <b>Мастер правила трафика · значение условия</b>\n\n"
        f"{title}\n{html.escape(example)}\n\n"
        "Можно указать несколько значений через запятую.",
        parse_mode="HTML",
        reply_markup=_cancel_keyboard(),
    )
    bot.register_next_step_handler_by_chat_id(
        cid, lambda message: _receive_rule_wizard(bot, message)
    )


def _wizard_preview(bot, cid, draft):
    rule = deepcopy(draft.get("wizard_rule", {"type": "field"}))
    pretty = html.escape(json.dumps(rule, ensure_ascii=False, indent=2))
    draft["replacement"] = rule
    draft["wizard_state"] = "preview"
    _DRAFTS[cid] = draft
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        types.InlineKeyboardButton(
            "✅ Применить",
            callback_data=ADD_CONFIRM if draft["operation"] == "add" else EDIT_CONFIRM,
        ),
        types.InlineKeyboardButton("❌ Отмена", callback_data=CANCEL),
    )
    bot.send_message(
        cid,
        "🔎 <b>Проверьте правило перед сохранением</b>\n"
        f"<pre>{pretty}</pre>\n"
        "Условия внутри правила должны совпасть одновременно. "
        "Xray проверит конфигурацию и ссылки на входы/выходы. "
        "Правило будет добавлено в конец списка; "
        "порядок можно изменить после сохранения.",
        parse_mode="HTML",
        reply_markup=keyboard,
    )


def _receive_rule_wizard(bot, message):
    cid = message.chat.id
    if not is_admin_actor(cid, getattr(getattr(message, "from_user", None), "id", None), bot):
        bot.register_next_step_handler_by_chat_id(
            cid, lambda next_message: _receive_rule_wizard(bot, next_message)
        )
        return
    if _DRAFTS.get(cid) is not None and not is_draft_owner(
        _DRAFTS, cid, message
    ):
        bot.register_next_step_handler_by_chat_id(
            cid, lambda next_message: _receive_rule_wizard(bot, next_message)
        )
        return
    draft = get_owned_draft(_DRAFTS, cid, message)
    if not draft or draft.get("wizard_state") in (None, "preview"):
        return
    answer = (message.text or "").strip()
    state = draft["wizard_state"]
    try:
        if state == "target":
            if not answer.isdigit():
                raise ValueError("Отправьте номер назначения из списка.")
            index = int(answer) - 1
            targets = draft["wizard_targets"]
            if not 0 <= index < len(targets):
                raise ValueError("Такого номера нет в списке.")
            key, tag, _label = targets[index]
            rule = deepcopy(draft.get("wizard_rule", {"type": "field"}))
            rule.pop("outboundTag", None)
            rule.pop("balancerTag", None)
            rule[key] = tag
            draft["wizard_rule"] = rule
            draft["wizard_state"] = "condition"
            _DRAFTS[cid] = draft
            _wizard_prompt_condition(bot, cid, draft)
            return
        if state == "condition":
            if answer == "all":
                rule = deepcopy(draft["wizard_rule"])
                for key in _WIZARD_CONDITIONS:
                    rule.pop(key, None)
                draft["wizard_rule"] = rule
                _wizard_preview(bot, cid, draft)
                return
            if answer not in _WIZARD_CONDITIONS:
                raise ValueError("Неизвестное условие. Выберите ключ из списка.")
            draft["wizard_condition"] = answer
            draft["wizard_state"] = "value"
            _DRAFTS[cid] = draft
            _wizard_prompt_value(bot, cid, draft)
            return
        if state == "value":
            values = [value.strip() for value in answer.split(",") if value.strip()]
            if not values:
                raise ValueError("Нужно указать хотя бы одно значение.")
            if len(values) != len(set(values)):
                raise ValueError("Повторяющиеся значения не допускаются.")
            key = draft["wizard_condition"]
            if key in {"port", "sourcePort", "network"}:
                if key == "network" and any(
                    value not in {"tcp", "udp"} for value in values
                ):
                    raise ValueError("Для network допустимы только tcp и udp.")
                rule_value = ",".join(values)
            else:
                rule_value = values
            rule = deepcopy(draft["wizard_rule"])
            rule[key] = rule_value
            draft["wizard_rule"] = rule
            draft["wizard_state"] = "more"
            _DRAFTS[cid] = draft
            bot.send_message(
                cid,
                "Добавить ещё одно условие? Отправьте его ключ "
                "(domain, ip, protocol, inboundTag, port, source, "
                "sourcePort, network, user) "
                "или <code>готово</code> для предпросмотра.",
                parse_mode="HTML",
                reply_markup=_cancel_keyboard(),
            )
            bot.register_next_step_handler_by_chat_id(
                cid,
                lambda next_message: _receive_rule_wizard(bot, next_message),
            )
            return
        if state == "more":
            if answer.lower() in {"готово", "нет", "no", "done"}:
                _wizard_preview(bot, cid, draft)
                return
            if answer not in _WIZARD_CONDITIONS:
                raise ValueError(
                    "Укажите ключ условия из списка или отправьте «готово». "
                )
            draft["wizard_condition"] = answer
            draft["wizard_state"] = "value"
            _DRAFTS[cid] = draft
            _wizard_prompt_value(bot, cid, draft)
            return
    except ValueError as error:
        bot.send_message(
            cid,
            f"❌ {html.escape(str(error))}\n\nПовторите ввод:",
            reply_markup=_cancel_keyboard(),
        )
        bot.register_next_step_handler_by_chat_id(
            cid,
            lambda next_message: _receive_rule_wizard(bot, next_message),
        )


def _start_rule_wizard(bot, cid, call, operation, rule_id=None):
    try:
        config = config_manager.load_xray_config()
        if not isinstance(config, dict):
            raise ValueError("Конфигурация Xray должна быть объектом")
        routing = config.get("routing", {})
        if not isinstance(routing, dict):
            raise ValueError("Секция routing должна быть объектом")
        rules = routing.get("rules", [])
        if not isinstance(rules, list) or any(
            not isinstance(rule, dict) for rule in rules
        ):
            raise ValueError("routing.rules должен быть списком объектов")
        base_rule = {"type": "field"}
        if operation == "edit":
            registry_entry = next(
                (
                    item
                    for item in load_rule_registry()["rules"]
                    if item["id"] == rule_id
                ),
                None,
            )
            if registry_entry is None:
                raise ValueError("Запись правила не найдена. Обновите список.")
            active = [
                rule
                for rule in rules
                if rule_fingerprint(rule) == registry_entry["fingerprint"]
            ]
            if len(active) != 1:
                raise ValueError(
                    "Правило не найдено однозначно в активной конфигурации."
                )
            base_rule = deepcopy(active[0])
            for key in (*_WIZARD_CONDITIONS, "outboundTag", "balancerTag"):
                base_rule.pop(key, None)
        draft = {
            "owner_id": draft_owner_id(call, cid),
            "requester": _requester(call.from_user.id),
            "operation": operation,
            "rule_id": rule_id,
            "config": deepcopy(config),
            "wizard_state": "target",
            "wizard_rule": base_rule,
        }
        _DRAFTS[cid] = draft
        _wizard_prompt_target(bot, cid, draft)
    except Exception as error:
        _DRAFTS.pop(cid, None)
        return CallbackResponse(
            f"Не удалось запустить мастер: {html.escape(str(error))}",
            show_alert=True,
        )
    return CallbackResponse()

def start_add_rule(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    return _start_rule_wizard(bot, cid, call, "add")


def start_edit_rule(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    token = data.removeprefix(EDIT_PREFIX)
    entry = _owned_entry(cid, token, call.from_user.id)
    if entry is None:
        return CallbackResponse(
            "Правило не найдено или принадлежит другому владельцу.",
            show_alert=True,
        )
    return _start_rule_wizard(bot, cid, call, "edit", entry["id"])


def _receive_rule(bot, message):
    cid = message.chat.id
    if not is_admin_actor(cid, getattr(getattr(message, "from_user", None), "id", None), bot):
        bot.register_next_step_handler_by_chat_id(
            cid, lambda next_message: _receive_rule(bot, next_message)
        )
        return
    if _DRAFTS.get(cid) is not None and not is_draft_owner(
        _DRAFTS, cid, message
    ):
        bot.register_next_step_handler_by_chat_id(
            cid, lambda next_message: _receive_rule(bot, next_message)
        )
        return
    draft = get_owned_draft(_DRAFTS, cid, message)
    if not draft:
        return
    try:
        rule = _parse_rule_json(message.text or "")
        draft["replacement"] = rule
        _DRAFTS[cid] = draft
        pretty = html.escape(json.dumps(rule, ensure_ascii=False, indent=2))
        keyboard = types.InlineKeyboardMarkup(row_width=2)
        confirm_button = types.InlineKeyboardButton(
            "✅ Применить",
            callback_data=(
                "xray:routing:rule:add_confirm"
                if draft["operation"] == "add"
                else "xray:routing:rule:edit_confirm"
            ),
        )
        keyboard.add(
            confirm_button,
            types.InlineKeyboardButton(
                "❌ Отмена", callback_data="xray:routing:rule:cancel"
            ),
        )
        bot.send_message(
            cid,
            "🔎 <b>Проверка правила перед сохранением</b>\n"
            f"<pre>{pretty}</pre>\n"
            "Бот проверит ссылки на входы, выходы и группы, "
            "затем проверит конфигурацию в Xray. "
            "Если конфигурация изменилась после просмотра, сохранение "
            "будет отменено — откройте мастер заново.",
            parse_mode="HTML",
            reply_markup=keyboard,
        )
    except (json.JSONDecodeError, ValueError) as error:
        bot.send_message(
            cid,
            f"❌ {html.escape(str(error))}. Отправьте JSON ещё раз:",
            reply_markup=_cancel_keyboard(),
        )
        bot.register_next_step_handler_by_chat_id(
            cid, lambda next_message: _receive_rule(bot, next_message)
        )


def confirm_rule_change(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    draft = get_owned_draft(_DRAFTS, cid, call)
    if not draft or "replacement" not in draft:
        return CallbackResponse("Предпросмотр устарел.", show_alert=True)
    try:
        if draft["operation"] == "add":
            result = add_owned_routing_rule(
                draft["replacement"],
                requester=draft["requester"],
                expected_config=draft["config"],
            )
        else:
            result = update_owned_routing_rule(
                draft["rule_id"],
                draft["replacement"],
                requester=draft["requester"],
                expected_config=draft["config"],
            )
    except Exception as error:
        return CallbackResponse(
            f"Правило не изменено: {html.escape(str(error))}",
            show_alert=True,
        )
    _DRAFTS.pop(cid, None)
    bot.clear_step_handler_by_chat_id(cid)
    notice = (
        f"{result['operation']}: rule {result['rule_id']}, "
        f"позиция {result['index'] + 1}; "
        f"backup: {result['backup'] or 'не потребовался'}"
    )
    return show_routing_rules(bot, cid, call, notice=notice)


def request_delete_rule(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    entry = _owned_entry(cid, data.removeprefix(DELETE_PREFIX), call.from_user.id)
    if entry is None:
        return CallbackResponse(
            "Правило не найдено или принадлежит другому владельцу.",
            show_alert=True,
        )
    try:
        config = config_manager.load_xray_config()
        if not isinstance(config, dict):
            raise ValueError("Конфигурация Xray должна быть объектом")
        routing = config.get("routing", {})
        if not isinstance(routing, dict):
            raise ValueError("Секция routing должна быть объектом")
        rules = routing.get("rules", [])
        if not isinstance(rules, list) or any(
            not isinstance(rule, dict) for rule in rules
        ):
            raise ValueError("routing.rules должен быть списком объектов")
    except Exception as error:
        return CallbackResponse(
            f"Не удалось подготовить удаление: {html.escape(str(error))}",
            show_alert=True,
        )
    _DRAFTS[cid] = {
        "owner_id": draft_owner_id(call, cid),
        "requester": _requester(call.from_user.id),
        "operation": "remove",
        "rule_id": entry["id"],
        "config": deepcopy(config),
    }
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        types.InlineKeyboardButton(
            "🗑 Подтвердить удаление",
            callback_data="xray:routing:rule:delete_confirm",
        ),
        types.InlineKeyboardButton(
            "❌ Отмена", callback_data="xray:routing:rule:cancel"
        ),
    )
    bot.edit_message_text(
        f"Удалить ваше правило <code>{html.escape(entry['id'])}</code>? "
        "Другие правила и владельцы не затрагиваются.",
        cid,
        call.message.message_id,
        parse_mode="HTML",
        reply_markup=keyboard,
    )
    return CallbackResponse()


def confirm_delete_rule(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    draft = get_owned_draft(_DRAFTS, cid, call)
    if not draft or draft.get("operation") != "remove":
        return CallbackResponse(
            "Предпросмотр удаления устарел.", show_alert=True
        )
    try:
        result = remove_owned_routing_rule(
            draft["rule_id"],
            requester=draft["requester"],
            expected_config=draft["config"],
        )
    except Exception as error:
        return CallbackResponse(
            f"Правило не удалено: {html.escape(str(error))}",
            show_alert=True,
        )
    _DRAFTS.pop(cid, None)
    notice = (
        f"Удалено правило {result['rule_id']}; "
        f"backup: {result['backup'] or 'не потребовался'}"
    )
    return show_routing_rules(bot, cid, call, notice=notice)


def request_move_rule(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    payload = data.removeprefix(MOVE_PREFIX)
    token, separator, index_text = payload.partition(":")
    entry = _owned_entry(cid, token, call.from_user.id)
    if entry is None or not separator or not index_text.isdigit():
        return CallbackResponse(
            "Некорректная или устаревшая позиция правила.",
            show_alert=True,
        )
    try:
        config = config_manager.load_xray_config()
        if not isinstance(config, dict):
            raise ValueError("Конфигурация Xray должна быть объектом")
        routing = config.get("routing", {})
        if not isinstance(routing, dict):
            raise ValueError("Секция routing должна быть объектом")
        rules = routing.get("rules", [])
        if not isinstance(rules, list) or any(
            not isinstance(rule, dict) for rule in rules
        ):
            raise ValueError("routing.rules должен быть списком объектов")
    except Exception as error:
        return CallbackResponse(
            f"Не удалось подготовить перемещение: {html.escape(str(error))}",
            show_alert=True,
        )
    new_index = int(index_text)
    if not 0 <= new_index < len(rules):
        return CallbackResponse("Позиция правила вне диапазона.", show_alert=True)
    _DRAFTS[cid] = {
        "owner_id": draft_owner_id(call, cid),
        "requester": _requester(call.from_user.id),
        "operation": "move",
        "rule_id": entry["id"],
        "new_index": new_index,
        "config": deepcopy(config),
    }
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    keyboard.add(
        types.InlineKeyboardButton(
            "✅ Подтвердить",
            callback_data="xray:routing:rule:move_confirm",
        ),
        types.InlineKeyboardButton(
            "❌ Отмена", callback_data="xray:routing:rule:cancel"
        ),
    )
    bot.edit_message_text(
        f"Переместить правило <code>{html.escape(entry['id'])}</code> "
        f"на позицию <b>{new_index + 1}</b>? Xray применит новый порядок правил.",
        cid,
        call.message.message_id,
        parse_mode="HTML",
        reply_markup=keyboard,
    )
    return CallbackResponse()


def confirm_move_rule(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    draft = get_owned_draft(_DRAFTS, cid, call)
    if not draft or draft.get("operation") != "move":
        return CallbackResponse(
            "Предпросмотр перемещения устарел.", show_alert=True
        )
    try:
        result = move_owned_routing_rule(
            draft["rule_id"],
            draft["new_index"],
            requester=draft["requester"],
            expected_config=draft["config"],
        )
    except Exception as error:
        return CallbackResponse(
            f"Порядок не изменён: {html.escape(str(error))}",
            show_alert=True,
        )
    _DRAFTS.pop(cid, None)
    notice = (
        f"Правило перемещено на позицию {result['index'] + 1}; "
        f"backup: {result['backup'] or 'не потребовался'}"
    )
    return show_routing_rules(bot, cid, call, notice=notice)


def cancel_rule_operation(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)
    if get_owned_draft(_DRAFTS, cid, call) is None:
        return CallbackResponse(
            "Сессия устарела или принадлежит другому администратору.",
            show_alert=True,
        )
    _DRAFTS.pop(cid, None)
    bot.clear_step_handler_by_chat_id(cid)
    return show_routing_rules(bot, cid, call, notice="Операция отменена.")
