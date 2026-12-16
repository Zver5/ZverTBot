"""Краткое состояние VPN-каскада."""

from copy import deepcopy

from services.cascade.routing_policy import ensure_vless_inbound_tags
from services.xray.config_manager import load_xray_config


def get_cascade_status_text() -> str:
    """Показать входящие подключения и выходные узлы каскада."""
    try:
        config = load_xray_config()
    except Exception as error:
        return (
            "🔗 *VPN-каскад*\n\n"
            "❌ Не удалось получить состояние VPN-сервера.\n"
            f"Причина: `{type(error).__name__}`"
        )

    preview = deepcopy(config)
    ensure_vless_inbound_tags(preview)

    inbounds = [
        item
        for item in config.get("inbounds", [])
        if isinstance(item, dict) and item.get("protocol") == "vless"
    ]
    preview_inbounds = [
        item
        for item in preview.get("inbounds", [])
        if isinstance(item, dict) and item.get("protocol") == "vless"
    ]
    outbounds = [
        item
        for item in config.get("outbounds", [])
        if isinstance(item, dict)
        and item.get("protocol") == "vless"
        and str(item.get("tag", "")).startswith("zvertbot-cascade-")
    ]

    routing = config.get("routing")
    rules = routing.get("rules", []) if isinstance(routing, dict) else []
    if not isinstance(rules, list):
        rules = []

    lines = [
        "🔗 *VPN-каскад*",
        "",
        f"📥 *Входящие подключения: `{len(inbounds)}`*",
    ]

    for inbound, preview_inbound in zip(inbounds, preview_inbounds):
        port = inbound.get("port", "?")
        settings = inbound.get("settings", {})
        clients = settings.get("clients", []) if isinstance(settings, dict) else []
        client_count = len(clients) if isinstance(clients, list) else 0
        tag = inbound.get("tag")

        lines.extend(
            [
                "",
                f"• Порт: `{port}`",
                f"  Клиентов: `{client_count}`",
            ]
        )

        if isinstance(tag, str) and tag.strip():
            lines.append(f"  Тег: `{tag}`")
        else:
            suggested_tag = preview_inbound.get("tag", "будет назначен автоматически")
            lines.append(f"  Тег: не задан (будет назначен `{suggested_tag}`)")

    lines.extend(
        [
            "",
            f"📤 *Выходные узлы: `{len(outbounds)}`*",
        ]
    )

    if not outbounds:
        lines.extend(
            [
                "Пока не добавлены.",
                "",
                "⚪ *Каскад не настроен*",
                "Сейчас трафик проходит по обычным правилам VPN.",
            ]
        )
        return "\n".join(lines)

    for outbound in outbounds:
        tag = str(outbound.get("tag", ""))
        settings = outbound.get("settings") or {}
        targets = settings.get("vnext", []) if isinstance(settings, dict) else []
        target = targets[0] if isinstance(targets, list) and targets else {}
        address = target.get("address", "?") if isinstance(target, dict) else "?"
        port = target.get("port", "?") if isinstance(target, dict) else "?"

        is_used = any(
            isinstance(rule, dict) and rule.get("outboundTag") == tag for rule in rules
        )

        lines.extend(
            [
                "",
                f"• `{tag}`",
                f"  Сервер: `{address}:{port}`",
                "  🟢 Используется" if is_used else "  ⚪ Пока не используется",
            ]
        )

    return "\n".join(lines)
