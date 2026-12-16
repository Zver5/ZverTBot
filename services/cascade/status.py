"""Read-only status view for configured cascade routing."""

from copy import deepcopy

from services.cascade.routing_policy import ensure_vless_inbound_tags
from services.xray.config_manager import load_xray_config


def get_cascade_status_text() -> str:
    """Describe managed cascade routing without exposing credentials."""
    try:
        config = load_xray_config()
    except Exception as error:
        return (
            "🔗 *VPN-каскад*\n\n"
            "❌ Не удалось прочитать конфигурацию Xray.\n"
            f"Причина: `{type(error).__name__}`"
        )

    preview_config = deepcopy(config)
    ensure_vless_inbound_tags(preview_config)
    inbounds = [
        item
        for item in config.get("inbounds", [])
        if isinstance(item, dict) and item.get("protocol") == "vless"
    ]
    preview_inbounds = [
        item
        for item in preview_config.get("inbounds", [])
        if isinstance(item, dict) and item.get("protocol") == "vless"
    ]
    vless_outbounds = [
        item
        for item in config.get("outbounds", [])
        if isinstance(item, dict) and item.get("protocol") == "vless"
    ]
    cascade_outbounds = [
        item
        for item in vless_outbounds
        if str(item.get("tag", "")).startswith("zvertbot-cascade-")
    ]

    routing = config.get("routing")
    rules = routing.get("rules", []) if isinstance(routing, dict) else []
    routed_tags = {
        rule.get("outboundTag")
        for rule in rules
        if isinstance(rule, dict)
        and str(rule.get("outboundTag", "")).startswith("zvertbot-cascade-")
    }

    lines = ["🔗 *VPN-каскад*", ""]
    lines.append(f"📥 Входящие VLESS: `{len(inbounds)}`")
    for inbound, preview in zip(inbounds, preview_inbounds):
        tag = inbound.get("tag")
        port = inbound.get("port", "?")
        if isinstance(tag, str) and tag.strip():
            lines.append(f"• `{tag}` — порт `{port}`")
        else:
            suggested_tag = preview.get("tag", "будет назначен автоматически")
            lines.append(
                f"• `без тега` — порт `{port}`; "
                f"будет назначен `{suggested_tag}` при первом применении маршрутизации"
            )

    lines.extend(["", f"📤 Исходящие VLESS: `{len(vless_outbounds)}`"])
    if not vless_outbounds:
        lines.append("• Пока не настроены")
    for outbound in vless_outbounds:
        tag = outbound.get("tag", "без тега")
        targets = (outbound.get("settings") or {}).get("vnext") or [{}]
        target = targets[0]
        address = target.get("address", "?")
        port = target.get("port", "?")
        lines.append(f"• `{tag}` — `{address}:{port}`")

    if not cascade_outbounds:
        lines.extend(
            [
                "",
                "🔴 *VPN-каскад не активирован*",
                "Выходной узел ещё не подключён к Xray.",
                "Пользовательский трафик продолжает идти по текущим правилам.",
                "",
                "Следующий этап: подключение выходного узла, "
                "служебный VLESS Reality-канал "
                "и безопасное применение маршрутизации с Fail Closed.",
            ]
        )
        return "\n".join(lines)

    lines.extend(["", "🟢 *Исходящее подключение каскада добавлено в Xray*"])
    for outbound in cascade_outbounds:
        tag = outbound.get("tag", "unknown")
        lines.append(
            "  Правило маршрутизации: "
            + ("найдено" if tag in routed_tags else "не найдено")
        )
    return "\n".join(lines)
