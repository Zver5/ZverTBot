"""Server-wide Xray routing policy administration.

The policy applies to all Xray clients and is intentionally independent
of VPN cascade management. Legacy cascade callbacks remain supported.
"""

import html

from telebot import types

from core.access import is_admin
from core.callback_response import CallbackResponse
from core.navigation import (
    CASCADE_ADVANCED_CALLBACK,
    CASCADE_POLICY_APPLY_CALLBACK,
    CASCADE_POLICY_CALLBACK,
    CASCADE_POLICY_TOGGLE_CALLBACK_PREFIX,
    XRAY_ROUTING_APPLY_CALLBACK,
    XRAY_ROUTING_CALLBACK,
    XRAY_ROUTING_TOGGLE_CALLBACK_PREFIX,
)
from services.xray.routing_applier import apply_routing_policy
from services.xray.routing_manager import (
    RULE_DEFAULTS,
    RULE_LABELS,
    load_routing_policy,
    set_desired_rule,
)

RULE_BUTTON_LABELS = {
    "ads_block": "Реклама",
    "bittorrent_block": "BitTorrent",
    "private_ip_block": "Частные IP",
    "ru_ip_direct": "Российские IP",
    "ru_domain_direct": "Российские домены",
}


def _legacy(data):
    return (
        data == CASCADE_POLICY_CALLBACK
        or data.startswith(CASCADE_POLICY_TOGGLE_CALLBACK_PREFIX)
        or data == CASCADE_POLICY_APPLY_CALLBACK
    )


def show_routing_policy(bot, cid, call, data, notice=None):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)

    legacy = _legacy(data)
    policy = load_routing_policy()
    desired = policy["desired"]
    applied = policy["applied"]
    lines = [
        "🛡 <b>Фильтры трафика</b>",
        "",
        "Эти общие фильтры применяются ко всем клиентам, чей трафик "
        "подходит под условие. Включите нужные фильтры, затем примените изменения.",
        "Напрямую — отправить трафик через текущий VPN-сервер, без внешнего прокси.",
        "Блокировать — запретить такое соединение.",
        "",
        "Порядок обработки правил:",
        "Служебные правила API → блокировка и прямые маршруты → "
        "индивидуальные маршруты клиентов → остальные правила.", 
        "🔒 Служебные правила API — всегда включены",
        "",
    ]
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    toggle_buttons = []

    display_order = (
        "ads_block",
        "bittorrent_block",
        "private_ip_block",
        "ru_ip_direct",
        "ru_domain_direct",
    )
    for key in display_order:
        wanted = desired[key]
        active = applied[key]
        state = "🟢 ВКЛ" if wanted else "⚪️ ВЫКЛ"
        pending = " · ожидает применения" if wanted != active else ""
        lines.append(f"{state} — {html.escape(RULE_LABELS[key])}{pending}")
        action = "Выкл" if wanted else "Вкл"
        button_label = f"{action}: {RULE_BUTTON_LABELS[key]}"
        toggle_buttons.append(
            types.InlineKeyboardButton(
                button_label,
                callback_data=(
                    f"{CASCADE_POLICY_TOGGLE_CALLBACK_PREFIX}{key}"
                    if legacy
                    else f"{XRAY_ROUTING_TOGGLE_CALLBACK_PREFIX}{key}"
                ),
            )
        )

    if desired != applied:
        for index in range(0, len(toggle_buttons), 2):
            keyboard.row(*toggle_buttons[index : index + 2])
    else:
        # Pair the final toggle with Back instead of leaving a one-button row.
        for index in range(0, len(toggle_buttons) - 1, 2):
            keyboard.row(*toggle_buttons[index : index + 2])

    if desired != applied:
        lines.extend(
            [
                "",
                "⚠️ Изменения сохранены, но пока не действуют.",
                "Нажмите «Применить изменения», чтобы передать настройки в Xray.",
            ]
        )
        apply_button = types.InlineKeyboardButton(
            "💾 Применить изменения и перезапустить Xray", 
            callback_data=(
                CASCADE_POLICY_APPLY_CALLBACK
                if legacy
                else XRAY_ROUTING_APPLY_CALLBACK
            ),
        )
    else:
        apply_button = None
        lines.extend(
            [
                "",
                "✅ Все сохранённые настройки уже действуют в Xray.",
                "Повторно применять настройки не нужно.",
            ]
        )

    lines.append("")
    if applied["private_ip_block"]:
        lines.append(
            "Блокировка локальных и частных IP включена; "
            "доступ к домашней и локальной сети может быть ограничен."
        )
    else:
        lines.append(
            "Блокировка локальных и частных IP выключена, "
            "чтобы сохранялся доступ к домашней и локальной сети."
        )

    if notice:
        lines.insert(1, f"\n{html.escape(notice)}")

    back_button = types.InlineKeyboardButton(
        "⬅️ К правилам трафика", 
        callback_data=(
            CASCADE_ADVANCED_CALLBACK if legacy else "xray:routing:rules"
        ),
    )
    if apply_button is not None:
        keyboard.row(apply_button, back_button)
    else:
        keyboard.row(toggle_buttons[-1], back_button)

    bot.edit_message_text(
        "\n".join(lines),
        cid,
        call.message.message_id,
        parse_mode="HTML",
        reply_markup=keyboard,
    )
    return CallbackResponse()


def handle_routing_policy_toggle(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)

    legacy = data.startswith(CASCADE_POLICY_TOGGLE_CALLBACK_PREFIX)
    prefix = (
        CASCADE_POLICY_TOGGLE_CALLBACK_PREFIX
        if legacy
        else XRAY_ROUTING_TOGGLE_CALLBACK_PREFIX
    )
    key = data.removeprefix(prefix)
    if key not in RULE_DEFAULTS:
        return CallbackResponse("Неизвестное правило маршрутизации", show_alert=True)

    try:
        current = load_routing_policy()
        set_desired_rule(key, not current["desired"][key])
    except Exception as error:
        return CallbackResponse(
            f"Настройка не изменена: {html.escape(str(error))}",
            show_alert=True,
        )

    callback = (
        CASCADE_POLICY_CALLBACK
        if legacy
        else XRAY_ROUTING_CALLBACK
    )
    return show_routing_policy(bot, cid, call, callback)


def handle_routing_policy_apply(bot, cid, call, data):
    if not is_admin(cid):
        return CallbackResponse("Недостаточно прав", show_alert=True)

    try:
        result = apply_routing_policy()
    except Exception as error:
        return CallbackResponse(
            f"Политика не применена: {html.escape(type(error).__name__)}: "
            f"{html.escape(str(error))}",
            show_alert=True,
        )

    legacy = data == CASCADE_POLICY_APPLY_CALLBACK
    callback = (
        CASCADE_POLICY_CALLBACK
        if legacy
        else XRAY_ROUTING_CALLBACK
    )
    return show_routing_policy(
        bot, cid, call, callback, notice=result["message"]
    )
