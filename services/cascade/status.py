"""Краткое состояние VPN-каскада."""

from copy import deepcopy

from services.xray.config_manager import load_xray_config
from services.xray.routing_manager import ensure_vless_inbound_tags


def get_cascade_status_text() -> str:
    """Показать входные серверы и выходные подключения каскада."""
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
        f"⬇️ *ВХОДЯЩИЕ ПОДКЛЮЧЕНИЯ · {len(inbounds)}*",
    ]

    if not inbounds:
        lines.append("Пока нет входных серверов.")

    for inbound, preview_inbound in zip(inbounds, preview_inbounds):
        port = inbound.get("port", "?")
        settings = inbound.get("settings", {})
        clients = settings.get("clients", []) if isinstance(settings, dict) else []
        client_count = len(clients) if isinstance(clients, list) else 0
        tag = inbound.get("tag") or preview_inbound.get(
            "tag", "будет назначен автоматически"
        )

        lines.extend(
            [
                f"🔌 Порт: `{port}`",
                f"👥 Клиентов: `{client_count}`",
                f"🏷️ Тег: `{tag}`",
            ]
        )

    lines.extend(
        [
            "",
            "⬇️",
            "",
            f"⬆️ *ВЫХОДЯЩИЕ ПОДКЛЮЧЕНИЯ · {len(outbounds)}*",
        ]
    )

    if not outbounds:
        lines.extend(
            [
                "Пока нет выходных подключений.",
                "",
                "⚪ *Каскад не настроен*",
                "Трафик проходит по обычным правилам VPN.",
            ]
        )
        return "\n".join(lines)

    used_count = 0

    for index, outbound in enumerate(outbounds):
        tag = str(outbound.get("tag", ""))
        settings = outbound.get("settings") or {}
        targets = settings.get("vnext", []) if isinstance(settings, dict) else []
        target = targets[0] if isinstance(targets, list) and targets else {}
        address = target.get("address", "?") if isinstance(target, dict) else "?"
        port = target.get("port", "?") if isinstance(target, dict) else "?"

        is_used = any(
            isinstance(rule, dict) and rule.get("outboundTag") == tag for rule in rules
        )
        if is_used:
            used_count += 1

        if index:
            lines.append("")

        lines.extend(
            [
                f"↗️ Сервер: `{address}:{port}`",
                "🚦 Маршрутизация настроена"
                if is_used
                else "⚪ Маршрутизация не настроена",
                f"🏷️ Тег: `{tag}`",
            ]
        )

    lines.extend(
        [
            "",
            (
                "✅ *Каскад задействован*"
                if used_count
                else "⚪ *Каскад пока не задействован*"
            ),
        ]
    )

    return "\n".join(lines)
