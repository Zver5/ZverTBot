"""Pure Telegram message formatting for client-facing cards."""

from services.client_queries import get_client_card_data


def build_client_card(username: str, proto: str) -> str:
    """Format a client card from a service-layer presentation DTO."""
    data = get_client_card_data(username, proto)

    if proto == "naiveproxy":
        return (
            "✅ *Клиент успешно создан*\n"
            "🕶 *Протокол:* NaiveProxy\n"
            f"👤 *Имя:* `{username}`\n"
            f"🌐 *Сервер:* `{data.host}:{data.port}/TCP`\n"
            "🔐 *Транспорт:* TLS + HTTP/2\n"
            "📥 *QR-код и ссылка доступны ниже.*"
        )

    if proto == "hysteria":
        port = data.port or "N/A"
        return (
            "✅ *Клиент успешно создан*\n"
            "🌊 *Протокол:* Hysteria 2\n"
            f"👤 *Имя:* `{username}`\n"
            f"🌐 *Сервер:* `{data.server_ip}:{port}/UDP`\n"
            f"🔹 *SNI:* `{data.server_ip}`\n"
            "🔐 *TLS:* Let's Encrypt (IP)\n"
            "📥 *QR-код и ссылка доступны ниже.*"
        )

    if proto == "vless":
        header = (
            "✅ *Клиент успешно создан*\n"
            "⚡ *Протокол:* VLESS (Reality)\n"
            f"👤 *Имя:* `{username}`\n"
        )

        if data.flow_error:
            flow_line = "⚠️ *Flow:* не удалось определить\n"
        elif data.flow:
            flow_line = f"🔹 *Flow:* `{data.flow}`\n"
        else:
            flow_line = "🔹 *Flow:* не задан\n"

        servers = "".join(
            f"🌐 *Сервер {index}:* `{data.server_ip}:{port}`\n"
            f"🔹 SNI: `{sni}`\n"
            for index, (port, sni) in enumerate(data.sni_by_port, 1)
        )
        return header + flow_line + servers

    port = data.port or "N/A"
    client_ip = data.client_ip or "N/A"
    return (
        "✅ *Клиент успешно создан*\n"
        "🛡 *Протокол:* AmneziaWG\n"
        f"👤 *Имя:* `{username}`\n"
        f"🌐 *Сервер:* `{data.server_ip}:{port}`\n"
        f"📍 *Ваш IP:* `{client_ip}`\n"
        "📥 *Выберите действие:*\n"
    )
