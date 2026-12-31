"""
services/stats.py
Модуль для формирования текстов статистики через Telegram-бот.
Функции: статистика бота, статистика клиента, статус VPS.
"""


import json
import time

from config import (
    BOT_NAME,
    BOT_VERSION,
    HA_MONITOR_URL,
    QNAP_MONITOR_URL,
)
from config.paths import DATA_DIR
from core.callback_prefixes import (
    ADMIN_CLOSE_TICKET_PREFIX,
    ADMIN_CLOSED_PAGE_PREFIX,
    ADMIN_CLOSED_TICKET_PREFIX,
    ADMIN_REPLY_TICKET_PREFIX,
    APPROVE_BIND_PREFIX,
    ASK_DELETE_PREFIX,
    BIND_EXISTING_PREFIX,
    CLIENT_ACCOUNT_PREFIX,
    CLIENT_STATS_PREFIX,
    CONF_PREFIX,
    CONFIRM_DELETE_PREFIX,
    DO_BIND_PREFIX,
    GET_PASSPORT_FILE_PREFIX,
    MTR_TARGET_PREFIX,
    QR_PREFIX,
    QR_SELECT_PREFIX,
    REJECT_BIND_PREFIX,
    SSH_DELETE_CONFIRM_PREFIX,
    SSH_DELETE_FINAL_PREFIX,
    STATS_PREFIX,
    TICKET_REPLY_CANCEL_PREFIX,
    TICKET_REPLY_PREFIX,
    UNBIND_CONFIRM_PREFIX,
    UNBIND_SELECT_PREFIX,
)
from core.navigation import NAV_BACK_CALLBACK, NAV_HOME_CALLBACK
from data.storage import load_awg_registry, load_stats
from data.traffic import get_client_traffic, load_usage
from services.awg.network import get_default_route_interface
from services.awg.runtime import get_latest_handshakes, get_runtime_peers_snapshot
from services.hysteria.stats import get_hysteria_online
from services.vps_status_source import load_prepared_vps_payload
from utils.helpers import escape_md, fmt_traffic
from utils.logger import logger

EXTERNAL_MONITOR_CACHE_FILE = DATA_DIR / "vps_external_monitor.json"


def _load_external_monitor_cache() -> dict:
    try:
        data = json.loads(EXTERNAL_MONITOR_CACHE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}

    return data if isinstance(data, dict) else {}


def _build_external_monitor_lines() -> list[str]:
    monitors = _load_external_monitor_cache()
    lines = []

    configured = {
        "home_assistant": HA_MONITOR_URL,
        "qnap": QNAP_MONITOR_URL,
    }

    for key in ("home_assistant", "qnap"):
        if not configured[key]:
            continue

        item = monitors.get(key)
        if not isinstance(item, dict):
            continue

        icon = item.get("icon", "🌐")
        name = item.get("name", key)
        healthy = item.get("healthy")
        details = item.get("details", "")

        if healthy:
            status_icon = "🟢"
        else:
            status_icon = "🔴"

        latency = item.get("latency_ms")
        if healthy and latency is not None:
            details = f"{details} · {latency} мс"

        lines.append(f"{status_icon} {icon} {name} · {details or 'нет данных'}")

    return lines


def _build_status_text():
    BT = chr(96)
    NL = chr(10)

    try:
        data = load_prepared_vps_payload()
        if not data:
            return "❌ Ошибка: не удалось загрузить VPS статистику"

        uptime_seconds = int(data.get("uptime_seconds", 0))
        d, remainder = divmod(uptime_seconds, 86400)
        h, remainder = divmod(remainder, 3600)
        m, _ = divmod(remainder, 60)

        cpu_pct = f"{data.get('cpu', 0):.1f}%"
        ram_pct = f"{data.get('mem', 0):.1f}%"

        disk_val = data.get("disk", {})
        disk_pct = (
            f"{disk_val.get('percent', 0):.1f}%"
            if isinstance(disk_val, dict)
            else f"{disk_val:.1f}%"
        )

        traffic_gb = data.get("vpn_total_gb", 0)
        if traffic_gb >= 1024:
            traffic = f"{BT}{traffic_gb / 1024:.2f} TB{BT}"
        else:
            traffic = f"{BT}{traffic_gb:.2f} GB{BT}"

        swap = data.get("swap", {})
        if isinstance(swap, dict):
            swap_used_mb = swap.get("used_mb", 0)
            swap_pct = f"{swap.get('percent', 0):.1f}%"
        else:
            swap_used_mb = 0
            swap_pct = "0.0%"

        procs = data.get("processes", 0)

        svc_dict = data.get("services", {})
        service_groups = [
            (
                "🔐 *VPN*",
                lambda name: (
                    name
                    in {
                        "xray.service",
                        "hysteria-server.service",
                        "naiveproxy.service",
                        "xray",
                    }
                    or name.startswith("awg-quick@")
                    or name == "awg"
                ),
            ),
            (
                "⚙️ *Служебные*",
                lambda name: (
                    name
                    in {
                        "stats-http.service",
                        "zvertbot.service",
                        "zvertbot-vps-monitor.service",
                        "stats-http",
                        "zvertbot",
                        "zvertbot-vps-monitor",
                    }
                ),
            ),
            (
                "🛡 *Безопасность*",
                lambda name: (
                    name
                    in {
                        "fail2ban.service",
                        "fail2ban",
                    }
                ),
            ),
        ]

        grouped_services = {title: [] for title, _ in service_groups}
        other_services = []

        for service, service_data in svc_dict.items():
            if isinstance(service_data, dict):
                state = service_data.get("status", -1)
                uptime = service_data.get("uptime")
            else:
                state = service_data
                uptime = None

            if state == 1:
                icon = "🟢"
                status = uptime or "работает"
            elif state == 0:
                icon = "🟡"
                status = "остановлен"
            else:
                icon = "⚪"
                status = "не установлен"

            display_name = {
                "xray": "xray.service",
                "awg": "awg-quick@awg0.service",
            }.get(service, service)

            line = f"{icon} {BT}{display_name}{BT} · {status}"

            for title, matches in service_groups:
                if matches(service):
                    grouped_services[title].append(line)
                    break
            else:
                other_services.append(line)

        svc_sections = []
        for title, _ in service_groups:
            lines = grouped_services[title]
            if lines:
                svc_sections.append(title + NL + NL.join(lines))

        if other_services:
            svc_sections.append("🔧 *Другие службы*" + NL + NL.join(other_services))

        services_section = (NL + NL).join(svc_sections)

        external_lines = _build_external_monitor_lines()

        external_section = ""
        if external_lines:
            external_section = (
                f"{NL}{NL}🌐 *ВНЕШНИЕ СЕРВИСЫ*{NL}{NL.join(external_lines)}"
            )

        try:
            interface = get_default_route_interface()
        except Exception:
            interface = "не определён"

        return (
            f"📊 *VPS ОТЧЕТ*{NL}"
            f"🐺 {BOT_NAME} `{BOT_VERSION}`{NL}{NL}"
            f"🟢 *Uptime* · {BT}{int(d)}д {int(h)}ч {int(m)}м{BT}{NL}"
            f"🔗 WAN-интерфейс: {interface}{NL}"
            f"🌡 *CPU* · {BT}{cpu_pct}{BT}{NL}"
            f"💾 *RAM* · {BT}{ram_pct}{BT}{NL}"
            f"🔄 *Swap* · {BT}{swap_used_mb} MB ({swap_pct}){BT}{NL}"
            f"⌚️ *Процессы* · {BT}{procs}{BT}{NL}"
            f"💿 *Disk* · {BT}{disk_pct}{BT}{NL}"
            f"📈 *Трафик* · {traffic}{NL}{NL}"
            f"{services_section}"
            f"{external_section}"
        )
    except Exception as e:
        return f"❌ Ошибка: {BT}{e!s}{BT}"


def get_status_text():
    return _build_status_text()


def get_bot_stats_text():
    CMD_NAMES = {
        "services_menu": "🔧 Службы",
        "network_menu": "🌐 Сеть",
        "backups_menu": "💾 Бэкапы",
        "analytics_menu": "📊 Аналитика",
        "restart_xray": "🔁 Перезапуск Xray",
        "restart_awg": "🔁 Перезапуск AWG",
        "restart_bot": "🔁 Перезапуск бота",
        "restart_stats_http": "🔁 Перезапуск статистики HTTP",
        "restart_vps_monitor": "🔁 Перезапуск мониторинга VPS",
        "restart_naiveproxy": "🔁 Перезапуск NaiveProxy",
        "log_xray": "📜 Лог Xray",
        "log_awg": "📜 Лог AWG",
        "log_naiveproxy": "📜 Лог NaiveProxy",
        "log_bot": "📜 Лог бота",
        "speedtest": "🚀 Speedtest",
        "create_backup": "💾 Создать бэкап",
        "backup_history": "📜 История бэкапов",
        "weekly_report": "📊 Недельный отчёт",
        "bot_stats": "📈 Статистика бота",
        "add_vless": "➕ Создать VLESS",
        "edit_client_menu": "✏️ Меню редактирования клиента",
        "list_awg": "🛡️ Список AWG",
        "list_vless": "⚡ Список VLESS",
        "add_awg": "➕ Создать AWG",
        "add_naiveproxy": "➕ Создать NaiveProxy",
        "confirm_cleanup": "🧹 Очистка диска",
        "exec_cleanup": "🧹 Выполнить очистку",
        "show_history": "📜 История действий",
        "list_menu": "📋 Список",
        "manage_menu": "⚙️ Меню управления",
        "status": "🖥️ Статус VPS",
        "bindings_menu": "🔗 Меню привязок",
        "hide": "🚫 Скрыть меню",
        "fail2ban_menu": "🔒 Fail2ban",
        "fail2ban_status": "📊 Статус Fail2ban",
        "fail2ban_logs": "📜 Логи банов",
        "fail2ban_unban": "🔓 Разбан IP",
        "processes_menu": "📊 Процессы",
        "process_search": "🔍 Поиск процесса",
        "process_kill": "🛑 Завершить процесс",
        "port_scan": "🔍 Сканировать порты",
        "ssh_menu": "🔐 SSH-ключи",
        "ssh_list": "🔑 Список ключей",
        "ssh_history": "📜 История входов",
        "ssh_delete": "🗑️ Удалить ключ",
        "ssh_export": "📥 Экспорт ключей",
        "bindings_active": "🔗 Активные привязки",
        "bindings_pending": "⏳ Ожидающие привязки",
        "client_back_menu": "↩️ Назад к клиенту",
        "client_help": "❓ Помощь по клиенту",
        "client_rules": "📏 Правила клиента",
        "close_log": "❌ Закрыть лог",
        "request_bind": "🔗 Запрос привязки",
        NAV_BACK_CALLBACK: "↩️ Назад",
        NAV_HOME_CALLBACK: "🏠 Главное меню",
        "system_menu": "⚙️ Системное меню",
    }
    try:
        stats = load_stats()
        commands = stats.get("commands", {})
        total = stats.get("total_commands", 0)
        start_date = stats.get("start_date", "N/A")
        if not commands:
            return (
                "📊 *Статистика бота*\n"
                "❌ Статистика пуста\n"
                "💡 Используйте бота — статистика будет собираться автоматически"
            )
        sorted_commands = sorted(
            commands.items(),
            key=lambda x: x[1],
            reverse=True,
        )[:10]
        NL = chr(10)
        BT = chr(96)
        text = f"📊 *Статистика использования бота*{NL}"
        text += f"📅 *Сбор данных с:* {BT}{start_date}{BT}{NL}"
        text += f"🔢 *Всего команд:* {BT}{total}{BT}{NL}"
        text += f"🏆 *Топ-10 команд:*{NL}"
        NAV_NAMES = {
            "nav:back": "↩️ Назад",
            "nav:home": "🏠 Главное меню",
            "nav:manage": "⚙️ Управление",
            "nav:clients": "👥 Клиенты",
            "nav:clients_manage": "👥 Управление клиентами",
            "nav:clients_vless": "⚡ Клиенты VLESS",
            "nav:clients_awg": "🛡️ Клиенты AWG",
            "nav:clients_hysteria": "🌊 Клиенты Hysteria 2",
            "nav:clients_naiveproxy": "🧭 Клиенты NaiveProxy",
            "nav:clients_rename": "✏️ Переименование клиента",
            "nav:clients_search_vless": "🔍 Поиск VLESS-клиента",
            "nav:clients_search_awg": "🔍 Поиск AWG-клиента",
            "nav:clients_search_hysteria": "🔍 Поиск Hysteria-клиента",
            "nav:clients_search_naiveproxy": "🔍 Поиск NaiveProxy-клиента",
            "nav:create": "➕ Создание конфигурации",
            "nav:vpn_config": "🔐 VPN-конфигурация",
            "nav:system": "⚙️ Система",
            "nav:network": "🌐 Сеть",
            "nav:analytics": "📊 Аналитика",
            "nav:backups": "💾 Резервные копии",
            "nav:backup_history": "📜 История резервных копий",
            "nav:ai_logs": "🤖 Диагностика ИИ",
            "nav:client_home": "🏠 Кабинет клиента",
            "nav:client_back": "↩️ Назад в кабинет",
            "nav:client_help": "❓ Помощь клиенту",
            "nav:admin_tickets": "🎫 Обращения пользователей",
            "nav:admin_tickets_new": "🆕 Новые обращения",
            "nav:admin_tickets_working": "🛠️ Обращения в работе",
            "nav:admin_tickets_closed": "✅ Закрытые обращения",
            "nav:cascade": "🧭 VPN-каскады",
            "nav:update": "🔄 Проверка обновлений",
        }
        CASCADE_NAMES = {
            "cascade:nodes": "🖥️ Cascade: узлы",
            "cascade:add": "➕ Cascade: добавить узел",
            "cascade:add:cancel": "❌ Cascade: отмена добавления узла",
            "cascade:chains": "🔗 Cascade: цепочки",
            "cascade:outbounds": "🚀 Cascade: исходящие подключения",
            "cascade:connection:cancel": "❌ Cascade: отмена подключения",
            "cascade:policy": "⚖️ Cascade: политика маршрутизации",
            "cascade:policy:apply": "✅ Cascade: применить политику",
            "cascade:status": "📊 Cascade: состояние",
            "cascade:advanced": "⚙️ Cascade: дополнительное управление",
            "cascade:wizard:start": "🧙 Cascade: мастер настройки",
            "cascade:wizard:add_exit": "➕ Cascade: добавить выходной узел",
            "cascade:wizard:clients:all": "👥 Cascade: выбрать всех клиентов",
            "cascade:wizard:clients:specific": "👥 Cascade: выбрать клиентов",
            "cascade:wizard:clients:done": "✅ Cascade: завершить выбор клиентов",
            "cascade:wizard:confirm": "✅ Cascade: подтвердить настройку",
            "cascade:wizard:cancel": "❌ Cascade: отменить мастер",
        }
        CASCADE_DYNAMIC_NAMES = (
            ("cascade:chain:entry:", "🔗 Cascade: выбор входного узла"),
            ("cascade:chain:exit:", "🔗 Cascade: выбор выходного узла"),
            ("cascade:chain:view:", "🔎 Cascade: просмотр цепочки"),
            ("cascade:node:delete_confirm:", "🗑️ Cascade: подтверждение удаления узла"),
            ("cascade:node:delete:", "🗑️ Cascade: удаление узла"),
            (
                "cascade:chain:delete_confirm:",
                "🗑️ Cascade: подтверждение удаления цепочки",
            ),
            ("cascade:chain:delete:", "🗑️ Cascade: удаление цепочки"),
            ("cascade:chain:configure:", "⚙️ Cascade: настройка цепочки"),
            ("cascade:chain:check:", "🧪 Cascade: проверка цепочки"),
            (
                "cascade:outbound:delete_confirm:",
                "🗑️ Cascade: подтверждение удаления подключения",
            ),
            ("cascade:outbound:delete:", "🗑️ Cascade: удаление подключения"),
            ("cascade:route:on:", "🟢 Cascade: включение маршрута"),
            ("cascade:route:off:", "⚪ Cascade: отключение маршрута"),
            ("cascade:policy:toggle:", "⚖️ Cascade: переключение правила маршрутизации"),
            ("cascade:role:", "🔧 Cascade: выбор роли узла"),
            ("cascade:wizard:entry:", "🧙 Cascade: выбор входного узла"),
            ("cascade:wizard:exit:", "🧙 Cascade: выбор выходного узла"),
            ("cascade:wizard:client:", "👥 Cascade: выбор клиента"),
        )
        EXTRA_NAMES = {
            "start": "🚀 Запуск бота",
            "/start": "🚀 Запуск бота",
            "help": "❓ Помощь",
            "/help": "❓ Помощь",
            "passport_check": "🛂 Проверка паспорта",
            "net_mtr": "🌐 Диагностика маршрута",
            "ip_reputation": "🛡️ Проверка репутации IP",
            "ai_log_bot": "🤖 Диагностика бота",
            "ai_log_xray": "🤖 Диагностика Xray",
            "ai_log_awg": "🤖 Диагностика AWG",
            "ai_server_health": "🤖 Диагностика сервера",
            "create_ticket": "🎫 Создание обращения",
            "ticket_topic_internet": "🌐 Обращение: интернет",
            "ticket_topic_vpn": "🔐 Обращение: VPN",
            "ticket_topic_config": "⚙️ Обращение: конфигурация",
            "ticket_topic_other": "💬 Другое обращение",
            "ticket_cancel": "❌ Отмена обращения",
        }
        DYNAMIC_NAMES = (
            (SSH_DELETE_CONFIRM_PREFIX, "🔐 Подтверждение удаления SSH-ключа"),
            (SSH_DELETE_FINAL_PREFIX, "🗑️ Удаление SSH-ключа"),
            (CONFIRM_DELETE_PREFIX, "🗑️ Подтверждение удаления клиента"),
            (ASK_DELETE_PREFIX, "🗑️ Запрос удаления клиента"),
            (CLIENT_ACCOUNT_PREFIX, "👤 Аккаунт клиента"),
            (CLIENT_STATS_PREFIX, "📊 Статистика клиента"),
            ("client:conf:", "📄 Конфигурация клиента"),
            ("client:conf_ru:", "📄 Конфигурация клиента"),
            (GET_PASSPORT_FILE_PREFIX, "🛂 Получение файла проверки"),
            (ADMIN_REPLY_TICKET_PREFIX, "✉️ Ответ на обращение"),
            (ADMIN_CLOSE_TICKET_PREFIX, "🔒 Закрытие обращения"),
            (TICKET_REPLY_PREFIX, "✉️ Ответ пользователя"),
            (ADMIN_CLOSED_PAGE_PREFIX, "📄 Страница закрытых обращений"),
            (ADMIN_CLOSED_TICKET_PREFIX, "🎫 Просмотр закрытого обращения"),
            (TICKET_REPLY_CANCEL_PREFIX, "❌ Отмена ответа"),
            (APPROVE_BIND_PREFIX, "✅ Подтверждение привязки"),
            (REJECT_BIND_PREFIX, "❌ Отклонение привязки"),
            (DO_BIND_PREFIX, "🔗 Выполнение привязки"),
            (BIND_EXISTING_PREFIX, "🔗 Привязка существующего клиента"),
            (UNBIND_SELECT_PREFIX, "🔗 Выбор отвязки"),
            (UNBIND_CONFIRM_PREFIX, "⚠️ Подтверждение отвязки"),
            (STATS_PREFIX, "📊 Статистика"),
            (MTR_TARGET_PREFIX, "🌐 Проверка маршрута"),
            (QR_SELECT_PREFIX, "🔳 Выбор QR-конфигурации"),
            (QR_PREFIX, "🔳 QR-код конфигурации"),
            (CONF_PREFIX, "📄 Просмотр конфигурации"),
        )

        for i, (cmd, count) in enumerate(sorted_commands, 1):
            raw_cmd = str(cmd).strip()
            normalized_cmd = raw_cmd.lower()
            cmd_display = (
                CMD_NAMES.get(raw_cmd)
                or CMD_NAMES.get(normalized_cmd)
                or NAV_NAMES.get(normalized_cmd)
                or EXTRA_NAMES.get(normalized_cmd)
                or CASCADE_NAMES.get(normalized_cmd)
            )

            if cmd_display is None and normalized_cmd.startswith("test:"):
                cmd_display = "🧪 Тестовое действие"

            if cmd_display is None:
                for prefix, label in (*CASCADE_DYNAMIC_NAMES, *DYNAMIC_NAMES):
                    if normalized_cmd.startswith(prefix):
                        cmd_display = label
                        break

            if cmd_display is None and normalized_cmd.startswith("nav:"):
                nav_action = normalized_cmd[4:].replace("_", " ").title()
                cmd_display = f"🧭 Навигация: {nav_action}"

            if cmd_display is None and normalized_cmd.startswith("system_service:"):
                service = normalized_cmd.split(":", 1)[1]
                service_names = {
                    "bot": "🤖 Бот",
                    "awg": "🛡️ AmneziaWG",
                    "xray": "⚡ Xray",
                    "hysteria": "🌊 Hysteria 2",
                    "naiveproxy": "🧭 NaiveProxy",
                    "stats_http": "📊 Статистика HTTP",
                    "vps_monitor": "📡 Мониторинг VPS",
                }
                service_name = service_names.get(service, "другая служба")
                cmd_display = f"⚙️ Управление службой: {service_name}"

            if cmd_display is None and normalized_cmd.startswith("test:"):
                cmd_display = "🧪 Тестовое действие"

            if cmd_display is None:
                cmd_display = "⚙️ Другое действие"

            percent = (count / total * 100) if total > 0 else 0
            text += f"{i}. {cmd_display} — {count} ({percent:.1f}%){NL}"
        return text
    except Exception as e:
        logger.error(
            "stats.bot.generate_failed | error=%s",
            e,
        )
        return f"❌ Ошибка чтения статистики: {e}"


def get_client_stats_text(username, proto):
    NL = chr(10)
    BT = chr(96)
    if proto == "awg":
        reg = load_awg_registry()
        if username not in reg:
            return "❌ Клиент не найден"
        ip = reg[username].get("ip")
        if not ip:
            return "❌ Нет IP"
        traffic = get_client_traffic(username)
        up, down, total = traffic["uplink"], traffic["downlink"], traffic["total"]
        status = "⚪ Статус подключения недоступен"
        handshake = None
        try:
            runtime_peers = get_runtime_peers_snapshot()
            if runtime_peers is None:
                runtime_peers = None
            matching_peer = next(
                (
                    peer
                    for peer in (runtime_peers or {}).values()
                    if peer.allowed_ip == ip
                ),
                None,
            )
            if runtime_peers is not None and matching_peer is None:
                status = "⚫ Оффлайн"
            elif matching_peer is not None:
                handshakes = get_latest_handshakes()
                timestamp = handshakes.get(matching_peer.public_key)
                if timestamp is not None:
                    if timestamp == 0:
                        status = "⚫ Оффлайн"
                    else:
                        age = time.time() - timestamp
                        if 0 <= age <= 300:
                            status = "✅ Активен"
                            handshake = matching_peer.latest_handshake
                        elif age > 300:
                            status = "⚫ Оффлайн"
        except Exception as e:
            logger.exception(
                "stats.client.awg_status_failed | username=%s | error=%s",
                username,
                e,
            )
        handshake_line = (
            f"🔹 Рукопожатие: {BT}{handshake}{BT}{NL}"
            if handshake is not None
            else ""
        )
        return (
            f"📊 *Статистика: {escape_md(username)}*{NL}"
            f"🔹 Статус: {status}{NL}"
            f"🔹 IP: {BT}{ip}{BT}{NL}"
            f"{handshake_line}"
            f"⬇️ Получено: {BT}{fmt_traffic(down)}{BT}{NL}"
            f"⬆️ Отправлено: {BT}{fmt_traffic(up)}{BT}{NL}"
            f"🔹 Итого: {BT}{fmt_traffic(total)}{BT}"
        )
    elif proto == "vless":
        data = load_usage()
        if not data:
            return "⏳ Ожидание сбора..."
        client = data.get("clients", {}).get(username)
        if client is None:
            return f"⏳ Сбор данных... ({data.get('updated', 'N/A').split('T')[0]})"
        up = client.get("uplink", 0)
        down = client.get("downlink", 0)
        total = client.get("total", 0)
        return (
            f"📊 *Статистика: {escape_md(username)}*{NL}"
            f"⬆️ Отправлено: {BT}{fmt_traffic(up)}{BT}{NL}"
            f"⬇️ Получено: {BT}{fmt_traffic(down)}{BT}{NL}"
            f"🔹 Итого: {BT}{fmt_traffic(total)}{BT}"
        )
    elif proto == "hysteria":
        data = load_usage()
        if not data:
            return "⏳ Ожидание сбора..."
        client = data.get("clients", {}).get(username)
        if client is None:
            return f"⏳ Сбор данных... ({data.get('updated', 'N/A').split('T')[0]})"
        up = client.get("uplink", 0)
        down = client.get("downlink", 0)
        total = client.get("total", 0)
        online = get_hysteria_online()
        if online is None:
            status = "⚪ Статус подключения недоступен"
        elif username in online:
            devices = online[username]
            status = f"✅ Активен · устройств: {devices}"
        else:
            status = "⚫ Оффлайн"
        return (
            f"📊 *Статистика: {escape_md(username)}*{NL}"
            f"🔹 Статус: {status}{NL}"
            f"⬆️ Отправлено: {BT}{fmt_traffic(up)}{BT}{NL}"
            f"⬇️ Получено: {BT}{fmt_traffic(down)}{BT}{NL}"
            f"🔹 Итого: {BT}{fmt_traffic(total)}{BT}"
        )
    return "❌ Неизвестный протокол"
