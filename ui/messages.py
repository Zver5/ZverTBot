"""Модуль форматирования сообщений Telegram-бота.
Функции построения текстовых карточек клиентов вынесены из zvertbot.py.
"""

from config import SERVER_IP
from data.storage import load_awg_registry
from services.awg.config_generator import get_awg_port
from services.hysteria.config_manager import get_hysteria_port, load_hysteria_config
from services.naiveproxy.config_manager import load_naive_config
from services.xray.link_generator import xray_get_flow_by_username, xray_get_sni_by_port


def build_client_card(username: str, proto: str) -> str:
    """
    Формирует текстовую карточку клиента после создания.

    Args:
        username: Имя клиента
        proto: Протокол ('vless' или 'awg')

    Returns:
        Отформатированный текст карточки (Markdown)
    """
    if proto == "naiveproxy":
        config = load_naive_config()
        return (
            "✅ *Клиент успешно создан*\n"
            "🕶 *Протокол:* NaiveProxy\n"
            f"👤 *Имя:* `{username}`\n"
            f"🌐 *Сервер:* `{config['host']}:{config['port']}/TCP`\n"
            "🔐 *Транспорт:* TLS + HTTP/2\n"
            "📥 *QR-код и ссылка доступны ниже.*"
        )

    if proto == "hysteria":
        try:
            port = get_hysteria_port(load_hysteria_config()) or "N/A"
        except Exception:
            port = "N/A"
        return (
            "✅ *Клиент успешно создан*\n"
            "🌊 *Протокол:* Hysteria 2\n"
            f"👤 *Имя:* `{username}`\n"
            f"🌐 *Сервер:* `{SERVER_IP}:{port}/UDP`\n"
            f"🔹 *SNI:* `{SERVER_IP}`\n"
            "🔐 *TLS:* Let's Encrypt (IP)\n"
            "📥 *QR-код и ссылка доступны ниже.*"
        )

    if proto == "vless":
        header = (
            f"✅ *Клиент успешно создан*\n"
            f"⚡ *Протокол:* VLESS (Reality)\n"
            f"👤 *Имя:* `{username}`\n"
        )

        try:
            flow = xray_get_flow_by_username(username)
            flow_line = (
                f"🔹 *Flow:* `{flow}`\n"
                if flow
                else "🔹 *Flow:* не задан\n"
            )
        except Exception:
            flow_line = "⚠️ *Flow:* не удалось определить\n"

        try:
            sni_by_port = xray_get_sni_by_port()
            servers = "".join(
                f"🌐 *Сервер {index}:* `{SERVER_IP}:{port}`\n🔹 SNI: `{sni}`\n"
                for index, (port, sni) in enumerate(sorted(sni_by_port.items()), 1)
            )
            return header + flow_line + servers
        except Exception:
            return header + flow_line
    else:
        ip = load_awg_registry().get(username, {}).get("ip", "N/A")
        return (
            f"✅ *Клиент успешно создан*\n"
            f"🛡 *Протокол:* AmneziaWG\n"
            f"👤 *Имя:* `{username}`\n"
            f"🌐 *Сервер:* `{SERVER_IP}:{get_awg_port()}`\n"
            f"📍 *Ваш IP:* `{ip}`\n"
            f"📥 *Выберите действие:*\n"
        )
