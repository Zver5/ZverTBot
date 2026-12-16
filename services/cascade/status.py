"""Read-only inventory of shared VLESS inbounds and managed cascade outbounds."""

from copy import deepcopy

from services.cascade.routing_policy import ensure_vless_inbound_tags
from services.xray.config_manager import load_xray_config


def _values(rule, key):
    value = rule.get(key)
    if value is None:
        return ""
    if isinstance(value, list):
        return ", ".join(str(item) for item in value)
    return str(value)


def _rule_description(rule):
    inbound = _values(rule, "inboundTag") or "любой вход"
    users = _values(rule, "user") or "все клиенты"
    conditions = []
    for key, label in (
        ("domain", "домены"),
        ("ip", "IP"),
        ("port", "порты"),
        ("network", "сеть"),
        ("protocol", "протоколы"),
        ("source", "источники"),
        ("sourcePort", "исходные порты"),
    ):
        value = _values(rule, key)
        if value:
            conditions.append(f"{label}: {value}")
    extra = "; ".join(conditions) if conditions else "без дополнительных условий"
    return (
        f"  Трафик с входа: `{inbound}`; "
        f"клиенты: `{users}`; условия: {extra}."
    )


def get_cascade_status_text() -> str:
    """Describe shared VLESS inbounds separately from ZverTBot cascade outbounds."""
    try:
        config = load_xray_config()
    except Exception as error:
        return (
            "🔗 *VPN-каскад*\n\n"
            "❌ Не удалось прочитать конфигурацию Xray.\n"
            f"Причина: `{type(error).__name__}`"
        )

    preview = deepcopy(config)
    ensure_vless_inbound_tags(preview)
    inbounds = [
        item for item in config.get("inbounds", [])
        if isinstance(item, dict) and item.get("protocol") == "vless"
    ]
    preview_inbounds = [
        item for item in preview.get("inbounds", [])
        if isinstance(item, dict) and item.get("protocol") == "vless"
    ]
    outbounds = [
        item for item in config.get("outbounds", [])
        if isinstance(item, dict) and item.get("protocol") == "vless"
        and str(item.get("tag", "")).startswith("zvertbot-cascade-")
    ]
    routing = config.get("routing")
    rules = routing.get("rules", []) if isinstance(routing, dict) else []
    if not isinstance(rules, list):
        rules = []

    lines = [
        "🔗 *VPN-каскад*", "",
        f"📥 *Общие входящие VLESS сервера:* `{len(inbounds)}`",
    ]
    for inbound, preview_inbound in zip(inbounds, preview_inbounds):
        tag = inbound.get("tag")
        port = inbound.get("port", "?")
        settings = inbound.get("settings", {})
        clients = settings.get("clients", []) if isinstance(settings, dict) else []
        count = len(clients) if isinstance(clients, list) else 0
        if not isinstance(tag, str) or not tag.strip():
            tag = f"без тега (предлагается {preview_inbound.get('tag', 'автотег')})"
        lines.append(f"• `{tag}` — порт `{port}`, клиентов: `{count}`")
    lines.extend([
        "",
        "ℹ️ Входящие VLESS — общие точки доступа VPN-клиентов, "
        "а не отдельные объекты каскада. Их изменение может затронуть "
        "выданные клиентам конфигурации.",
        "",
        f"📤 *Каскадные исходящие VLESS:* `{len(outbounds)}`",
    ])
    if not outbounds:
        lines.extend([
            "• Каскадные outbound пока не добавлены.",
            "",
            "🔴 *VPN-каскад не активирован*",
            "Обычные VLESS-outbound, DIRECT и BLOCK в этот список не входят.",
            "Трафик продолжает идти по существующим правилам Xray.",
        ])
        return "\n".join(lines)

    for outbound in outbounds:
        tag = str(outbound.get("tag", "unknown"))
        settings = outbound.get("settings") or {}
        targets = settings.get("vnext", []) if isinstance(settings, dict) else []
        target = targets[0] if isinstance(targets, list) and targets else {}
        address = target.get("address", "?") if isinstance(target, dict) else "?"
        port = target.get("port", "?") if isinstance(target, dict) else "?"
        matching = [
            rule for rule in rules
            if isinstance(rule, dict) and rule.get("outboundTag") == tag
        ]
        lines.extend(["", f"• *{tag}*", f"  Сервер назначения: `{address}:{port}`"])
        if not matching:
            lines.append("  ⚪ Не используется: нет routing-правил с этим outboundTag.")
        else:
            lines.append(f"  🟢 Правил маршрутизации: `{len(matching)}`")
            lines.extend(_rule_description(rule) for rule in matching)
    lines.extend([
        "",
        "Важно: outbound сам по себе не переключает трафик. "
        "Для маршрутизации клиентам нужно назначить выходной узел "
        "в карточке соответствующей цепочки.",
        "🗑 Удаление outbound: VPN-каскад → Цепочки → нужная цепочка → "
        "«Удалить исходящее подключение».",
    ])
    return "\n".join(lines)
