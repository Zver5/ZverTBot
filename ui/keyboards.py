"""Модуль клавиатур Telegram-бота.
Все функции создания InlineKeyboardMarkup вынесены из zvertbot.py.
"""


from telebot import types

from core.callback_prefixes import (
    ASK_DELETE_PREFIX,
    CLIENT_ACCOUNT_PREFIX,
    CLIENT_STATS_PREFIX,
    CONF_PREFIX,
    QR_PREFIX,
    ROTATE_HYSTERIA_PREFIX,
    STATS_PREFIX,
)
from core.navigation import (
    CASCADE_CHAINS_CALLBACK,
    CASCADE_NODES_CALLBACK,
    CASCADE_WIZARD_START_CALLBACK,
    CLIENT_CONF_CALLBACK_PREFIX,
    CLIENT_CONF_RU_CALLBACK_PREFIX,
    FAIL2BAN_ALLOWLIST_ADD_CALLBACK,
    FAIL2BAN_ALLOWLIST_CALLBACK,
    FAIL2BAN_ALLOWLIST_REMOVE_CALLBACK,
    FAIL2BAN_LOGS_CALLBACK,
    FAIL2BAN_MENU_CALLBACK,
    FAIL2BAN_UNBAN_CALLBACK,
    NAV_ADMIN_TICKETS_CALLBACK,
    NAV_AI_LOGS_CALLBACK,
    NAV_ANALYTICS_CALLBACK,
    NAV_BACK_CALLBACK,
    NAV_BACKUP_HISTORY_CALLBACK,
    NAV_BACKUPS_CALLBACK,
    NAV_CASCADE_CALLBACK,
    NAV_CLIENT_HELP_CALLBACK,
    NAV_CLIENTS_AWG_CALLBACK,
    NAV_CLIENTS_CALLBACK,
    NAV_CLIENTS_HYSTERIA_CALLBACK,
    NAV_CLIENTS_MANAGE_CALLBACK,
    NAV_CLIENTS_NAIVEPROXY_CALLBACK,
    NAV_CLIENTS_RENAME_CALLBACK,
    NAV_CLIENTS_SEARCH_AWG_CALLBACK,
    NAV_CLIENTS_SEARCH_HYSTERIA_CALLBACK,
    NAV_CLIENTS_SEARCH_NAIVEPROXY_CALLBACK,
    NAV_CLIENTS_SEARCH_VLESS_CALLBACK,
    NAV_CLIENTS_VLESS_CALLBACK,
    NAV_CREATE_CALLBACK,
    NAV_HOME_CALLBACK,
    NAV_MANAGE_CALLBACK,
    NAV_NETWORK_CALLBACK,
    NAV_SYSTEM_CALLBACK,
    NAV_UPDATE_CALLBACK,
    NAV_VPN_CONFIG_CALLBACK,
    PROCESS_KILL_CALLBACK,
    PROCESS_MENU_CALLBACK,
    PROCESS_SEARCH_CALLBACK,
    PROCESS_TOP_CALLBACK,
    SYSTEM_SERVICE_AWG_CALLBACK,
    SYSTEM_SERVICE_BOT_CALLBACK,
    SYSTEM_SERVICE_HYSTERIA_CALLBACK,
    SYSTEM_SERVICE_NAIVEPROXY_CALLBACK,
    SYSTEM_SERVICE_STATS_HTTP_CALLBACK,
    SYSTEM_SERVICE_VPS_MONITOR_CALLBACK,
    SYSTEM_SERVICE_XRAY_CALLBACK,
    SYSTEM_SERVICES_CALLBACK,
    XRAY_RESOURCES_CALLBACK,
)
from services.vpn_protocols import protocol_label


def add_buttons_two_per_row(keyboard, buttons):
    """Append buttons in stable two-column rows, including a final singleton."""
    buttons = list(buttons)
    for index in range(0, len(buttons), 2):
        keyboard.row(*buttons[index : index + 2])


def main_menu_kb(
    *,
    total_clients: int = 0,
    configurable_protocols=(),
    installed_protocols=(),
    available_version: str | None = None,
):
    """Build the admin home keyboard from an explicit, preloaded state snapshot."""
    kb = types.InlineKeyboardMarkup(row_width=2)
    installed = set(installed_protocols)

    kb.add(
        types.InlineKeyboardButton(
            f"👥 Клиенты ({total_clients})",
            callback_data=NAV_CLIENTS_CALLBACK,
        ),
        types.InlineKeyboardButton("📋 Статус", callback_data="status"),
    )

    kb.add(
        types.InlineKeyboardButton(
            "🌐 Сеть и безопасность",
            callback_data=NAV_MANAGE_CALLBACK,
        ),
        types.InlineKeyboardButton(
            "🖥 VPS",
            callback_data=NAV_SYSTEM_CALLBACK,
        ),
    )

    kb.add(
        types.InlineKeyboardButton(
            "📊 Аналитика",
            callback_data=NAV_ANALYTICS_CALLBACK,
        ),
        types.InlineKeyboardButton("💾 Бэкапы", callback_data=NAV_BACKUPS_CALLBACK),
    )

    xray_installed = "xray" in installed

    if configurable_protocols and xray_installed:
        kb.add(
            types.InlineKeyboardButton(
                "⚙️ Настройка VPN",
                callback_data=NAV_VPN_CONFIG_CALLBACK,
            ),
            types.InlineKeyboardButton(
                "🚦 Маршрутизация",
                callback_data=XRAY_RESOURCES_CALLBACK,
            ),
        )
    elif configurable_protocols:
        kb.add(
            types.InlineKeyboardButton(
                "⚙️ Настройка VPN",
                callback_data=NAV_VPN_CONFIG_CALLBACK,
            )
        )
    elif xray_installed:
        kb.add(
            types.InlineKeyboardButton(
                "🚦 Маршрутизация",
                callback_data=XRAY_RESOURCES_CALLBACK,
            )
        )

    if available_version:
        kb.add(
            types.InlineKeyboardButton(
                f"🚀 Доступно обновление v{available_version}",
                callback_data=NAV_UPDATE_CALLBACK,
            )
        )

    return kb


def cascade_home_text():
    """Единое описание главного экрана VPN-каскада."""
    return (
        "🔀 VPN-каскад\n\n"
        "Создайте каскад: выберите входной и выходной серверы, затем "
        "VLESS-клиентов, чей трафик нужно направить через выходной сервер.\n\n"
        "Бот проверит соединение и покажет маршрут до применения. "
        "Изменения вступят в силу только после вашего подтверждения.\n\n"
        "Если применение завершится ошибкой, бот попытается восстановить "
        "исходную конфигурацию."
    )


def cascade_menu_kb():
    """Главный экран управления VPN-каскадами."""
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton(
            "➕ Создать каскад", callback_data=CASCADE_WIZARD_START_CALLBACK
        ),
        types.InlineKeyboardButton(
            "📋 Список каскадов", callback_data=CASCADE_CHAINS_CALLBACK
        ),
    )
    kb.add(
        types.InlineKeyboardButton(
            "🖥 Серверы", callback_data=CASCADE_NODES_CALLBACK
        ),
        types.InlineKeyboardButton("⬅️ Назад", callback_data=NAV_BACK_CALLBACK),
    )
    return kb


def cascade_advanced_kb():
    """Технические инструменты каскада, скрытые за дополнительным меню."""
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton(
            "🖥 Серверы", callback_data=CASCADE_NODES_CALLBACK
        )
    )
    kb.add(
        types.InlineKeyboardButton(
            "⬅️ Назад", callback_data=NAV_CASCADE_CALLBACK
        )
    )
    return kb


def update_menu_kb():
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(
        types.InlineKeyboardButton(
            "↩️ Назад",
            callback_data=NAV_BACK_CALLBACK,
        )
    )
    return kb


def update_confirm_kb():
    """Клавиатура явного подтверждения установки обновления."""
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(
        types.InlineKeyboardButton(
            "⬆️ Установить обновление",
            callback_data="update:confirm",
        )
    )
    kb.add(
        types.InlineKeyboardButton(
            "↩️ Назад",
            callback_data=NAV_BACK_CALLBACK,
        )
    )
    return kb


def create_menu_kb(installed_protocols):
    kb = types.InlineKeyboardMarkup(row_width=2)
    installed = set(installed_protocols)
    protocol_buttons = []

    if "xray" in installed:
        protocol_buttons.append(
            types.InlineKeyboardButton("⚡ VLESS", callback_data="add_vless")
        )

    if "awg" in installed:
        protocol_buttons.append(
            types.InlineKeyboardButton("🛡 AWG", callback_data="add_awg")
        )

    if "hysteria" in installed:
        protocol_buttons.append(
            types.InlineKeyboardButton("🌊 Hysteria 2", callback_data="add_hysteria")
        )

    if "naiveproxy" in installed:
        protocol_buttons.append(
            types.InlineKeyboardButton(
                protocol_label("naiveproxy", short=True), callback_data="add_naiveproxy"
            )
        )

    protocol_buttons.append(
        types.InlineKeyboardButton("↩️ Назад", callback_data=NAV_BACK_CALLBACK)
    )
    kb.add(*protocol_buttons, row_width=2)

    return kb


def clients_menu_kb(*, total_clients: int = 0):
    """Build the clients menu from a precomputed total client count."""
    kb = types.InlineKeyboardMarkup(row_width=2)

    kb.add(
        types.InlineKeyboardButton("👤 Создать", callback_data=NAV_CREATE_CALLBACK),
        types.InlineKeyboardButton(
            f"👥 Управление ({total_clients})",
            callback_data=NAV_CLIENTS_MANAGE_CALLBACK,
        ),
    )

    kb.add(
        types.InlineKeyboardButton(
            "✏️ Сменить имя",
            callback_data=NAV_CLIENTS_RENAME_CALLBACK,
        ),
        types.InlineKeyboardButton("📱 Привязки", callback_data="bindings_menu"),
    )

    kb.add(
        types.InlineKeyboardButton(
            "🎫 Тикеты", callback_data=NAV_ADMIN_TICKETS_CALLBACK
        ),
        types.InlineKeyboardButton(
            "🏠 Главное меню",
            callback_data=NAV_HOME_CALLBACK,
        ),
    )

    return kb


def clients_manage_menu_kb(installed_protocols, client_counts):
    kb = types.InlineKeyboardMarkup(row_width=2)
    installed = set(installed_protocols)
    protocol_buttons = []

    if "xray" in installed:
        protocol_buttons.append(
            types.InlineKeyboardButton(
                f"⚡ VLESS ({client_counts.get('vless', 0)})",
                callback_data=NAV_CLIENTS_VLESS_CALLBACK,
            )
        )

    if "awg" in installed:
        protocol_buttons.append(
            types.InlineKeyboardButton(
                f"🛡 AWG ({client_counts.get('awg', 0)})",
                callback_data=NAV_CLIENTS_AWG_CALLBACK,
            )
        )

    if "hysteria" in installed:
        protocol_buttons.append(
            types.InlineKeyboardButton(
                f"🌊 Hysteria 2 ({client_counts.get('hysteria', 0)})",
                callback_data=NAV_CLIENTS_HYSTERIA_CALLBACK,
            )
        )

    if "naiveproxy" in installed:
        protocol_buttons.append(
            types.InlineKeyboardButton(
                (
                    f"{protocol_label('naiveproxy', short=True)} "
                    f"({client_counts.get('naiveproxy', 0)})"
                ),
                callback_data=NAV_CLIENTS_NAIVEPROXY_CALLBACK,
            )
        )

    protocol_buttons.append(
        types.InlineKeyboardButton(
            "↩️ Назад",
            callback_data=NAV_BACK_CALLBACK,
        )
    )
    kb.add(*protocol_buttons, row_width=2)

    return kb


def manage_menu_kb():
    """Подменю: Сеть и безопасность."""
    kb = types.InlineKeyboardMarkup(row_width=2)

    kb.add(
        types.InlineKeyboardButton(
            "🔐 SSH",
            callback_data="ssh_menu",
        ),
        types.InlineKeyboardButton(
            "🔒 Fail2ban",
            callback_data=FAIL2BAN_MENU_CALLBACK,
        ),
    )

    kb.add(
        types.InlineKeyboardButton(
            "🌐 Сеть",
            callback_data=NAV_NETWORK_CALLBACK,
        ),
        types.InlineKeyboardButton(
            "🏠 Главное меню",
            callback_data=NAV_HOME_CALLBACK,
        ),
    )

    return kb


def system_menu_kb():
    """Главное подменю системы: службы, процессы, диагностика и очистка."""
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton("🛠 Службы", callback_data=SYSTEM_SERVICES_CALLBACK),
        types.InlineKeyboardButton("📊 Процессы", callback_data=PROCESS_MENU_CALLBACK),
    )
    kb.add(
        types.InlineKeyboardButton(
            "🤖 AI-диагностика", callback_data=NAV_AI_LOGS_CALLBACK
        ),
        types.InlineKeyboardButton("🧹 Очистка диска", callback_data="confirm_cleanup"),
    )
    kb.add(
        types.InlineKeyboardButton("🏠 Главное меню", callback_data=NAV_HOME_CALLBACK)
    )
    return kb


def ssh_menu_kb():
    """Подменю: SSH-управление (2 колонки)"""
    kb = types.InlineKeyboardMarkup(row_width=2)

    kb.add(
        types.InlineKeyboardButton("🔑 Список ключей", callback_data="ssh_list"),
        types.InlineKeyboardButton("📜 История входов", callback_data="ssh_history"),
    )

    kb.add(
        types.InlineKeyboardButton("🗑️ Удалить ключ", callback_data="ssh_delete"),
        types.InlineKeyboardButton("📥 Экспорт", callback_data="ssh_export"),
    )

    kb.add(
        types.InlineKeyboardButton("↩️ Назад", callback_data=NAV_BACK_CALLBACK),
    )

    return kb


def processes_menu_kb():
    """Подменю: Мониторинг процессов (одна кнопка + переключатель)"""
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton(
            "📊 Топ процессов",
            callback_data=PROCESS_TOP_CALLBACK,
        )
    )
    kb.add(
        types.InlineKeyboardButton(
            "🔍 Поиск процесса",
            callback_data=PROCESS_SEARCH_CALLBACK,
        ),
        types.InlineKeyboardButton(
            "🛑 Завершить процесс",
            callback_data=PROCESS_KILL_CALLBACK,
        ),
    )
    kb.add(types.InlineKeyboardButton("↩️ Назад", callback_data=NAV_BACK_CALLBACK))
    return kb


def fail2ban_menu_kb():
    """Подменю: Fail2ban."""
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton(
            "📜 Логи банов",
            callback_data=FAIL2BAN_LOGS_CALLBACK,
        ),
        types.InlineKeyboardButton(
            "🔓 Разбан IP",
            callback_data=FAIL2BAN_UNBAN_CALLBACK,
        ),
    )
    kb.add(
        types.InlineKeyboardButton(
            "🛡 Белый список",
            callback_data=FAIL2BAN_ALLOWLIST_CALLBACK,
        ),
        types.InlineKeyboardButton(
            "↩️ Назад",
            callback_data=NAV_BACK_CALLBACK,
        ),
    )
    return kb


def fail2ban_allowlist_kb():
    """Клавиатура управления белым списком: строго две кнопки в строке."""
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton(
            "➕ Добавить IP/CIDR",
            callback_data=FAIL2BAN_ALLOWLIST_ADD_CALLBACK,
        ),
        types.InlineKeyboardButton(
            "➖ Удалить IP/CIDR",
            callback_data=FAIL2BAN_ALLOWLIST_REMOVE_CALLBACK,
        ),
    )
    kb.add(
        types.InlineKeyboardButton(
            "🔄 Обновить",
            callback_data=FAIL2BAN_ALLOWLIST_CALLBACK,
        ),
        types.InlineKeyboardButton(
            "↩️ Назад",
            callback_data=NAV_BACK_CALLBACK,
        ),
    )
    return kb


def network_menu_kb():
    """Подменю: Сетевые инструменты (4 кнопки)"""
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton("🚀 Speedtest", callback_data="speedtest"),
    )
    kb.add(
        types.InlineKeyboardButton(
            "🔍 Сканирование портов",
            callback_data="port_scan",
        ),
        types.InlineKeyboardButton(
            "📡 MTR диагностика",
            callback_data="net_mtr",
        ),
    )
    kb.add(
        types.InlineKeyboardButton("🌐 Репутация IP", callback_data="ip_reputation"),
        types.InlineKeyboardButton("↩️ Назад", callback_data=NAV_BACK_CALLBACK),
    )
    return kb


def backups_menu_kb():
    """Подменю: Резервное копирование (2 кнопки в ряд)"""
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton(
            "💾 Создать бэкап",
            callback_data="create_backup",
        ),
        types.InlineKeyboardButton(
            "📜 История бэкапов",
            callback_data=NAV_BACKUP_HISTORY_CALLBACK,
        ),
    )
    kb.add(
        types.InlineKeyboardButton(
            "🏠 Главное меню",
            callback_data=NAV_HOME_CALLBACK,
        )
    )
    return kb


def analytics_menu_kb():
    """Подменю: Аналитика и отчёты (4 кнопки + Назад)"""
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton(
            "📊 Отчёт по трафику",
            callback_data="weekly_report",
        ),
        types.InlineKeyboardButton(
            "📈 Статистика бота",
            callback_data="bot_stats",
        ),
    )
    kb.add(
        types.InlineKeyboardButton(
            "📜 История действий",
            callback_data="show_history",
        ),
        types.InlineKeyboardButton(
            "🛡 Паспорт сервера",
            callback_data="passport_check",
        ),
    )
    kb.add(
        types.InlineKeyboardButton(
            "🏠 Главное меню",
            callback_data=NAV_HOME_CALLBACK,
        )
    )
    return kb


def log_close_kb():
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(types.InlineKeyboardButton("❌ Закрыть", callback_data="close_log"))
    return kb


def protocol_list_kb(proto, users, *, ports_by_user):
    """Клавиатура управления клиентами: до трёх кнопок в строке."""
    kb = types.InlineKeyboardMarkup(row_width=3)

    for u in users:
        if proto == "vless":
            vless_ports = ports_by_user.get(u, ())
            port_text = ", ".join(map(str, vless_ports))
            kb.add(
                types.InlineKeyboardButton(
                    f"{u} [{port_text}] 🗑" if port_text else f"{u} 🗑",
                    callback_data=f"{ASK_DELETE_PREFIX}{proto}:{u}",
                ),
                types.InlineKeyboardButton(
                    "📤 QR + ссылка",
                    callback_data=f"{QR_PREFIX}{proto}:{u}",
                ),
                types.InlineKeyboardButton(
                    "📊 Статистика",
                    callback_data=f"{STATS_PREFIX}{proto}_{u}",
                ),
            )
        elif proto == "naiveproxy":
            kb.add(
                types.InlineKeyboardButton(
                    f"{u} 🗑", callback_data=f"{ASK_DELETE_PREFIX}{proto}:{u}"
                ),
                types.InlineKeyboardButton(
                    "📤 QR + ссылка", callback_data=f"{QR_PREFIX}{proto}:{u}"
                ),
            )
        elif proto == "hysteria":
            kb.add(
                types.InlineKeyboardButton(
                    f"{u} 🗑",
                    callback_data=f"{ASK_DELETE_PREFIX}{proto}:{u}",
                ),
                types.InlineKeyboardButton(
                    "📤 QR + ссылка",
                    callback_data=f"{QR_PREFIX}{proto}:{u}",
                ),
                types.InlineKeyboardButton(
                    "📊 Статистика",
                    callback_data=f"{STATS_PREFIX}{proto}_{u}",
                ),
            )
            kb.add(
                types.InlineKeyboardButton(
                    "🔄 Обновить пароль и ссылку",
                    callback_data=f"{ROTATE_HYSTERIA_PREFIX}{u}",
                )
            )
        else:
            kb.add(
                types.InlineKeyboardButton(
                    f"{u} 🗑",
                    callback_data=f"{ASK_DELETE_PREFIX}{proto}:{u}",
                ),
                types.InlineKeyboardButton(
                    "📤 QR + config",
                    callback_data=f"{QR_PREFIX}{proto}:{u}",
                ),
                types.InlineKeyboardButton(
                    "📊 Статистика",
                    callback_data=f"{STATS_PREFIX}{proto}_{u}",
                ),
            )

    # Поиск и возврат — в одной строке
    kb.add(
        types.InlineKeyboardButton(
            "🔍 Поиск",
            callback_data=(
                NAV_CLIENTS_SEARCH_VLESS_CALLBACK
                if proto == "vless"
                else NAV_CLIENTS_SEARCH_HYSTERIA_CALLBACK
                if proto == "hysteria"
                else NAV_CLIENTS_SEARCH_NAIVEPROXY_CALLBACK
                if proto == "naiveproxy"
                else NAV_CLIENTS_SEARCH_AWG_CALLBACK
            ),
        ),
        types.InlineKeyboardButton(
            "↩️ Назад",
            callback_data=NAV_BACK_CALLBACK,
        ),
    )

    return kb


def client_card_kb(proto, username):
    kb = types.InlineKeyboardMarkup(row_width=2)

    if proto in ("awg", "hysteria", "naiveproxy"):
        # AWG/Hysteria/NaiveProxy: QR уже выдаёт полный конфиг/ссылку.
        label = (
            "📤 QR + ссылка"
            if proto in ("hysteria", "naiveproxy")
            else "📤 QR + Конфиг"
        )
        kb.add(
            types.InlineKeyboardButton(
                label,
                callback_data=f"{QR_PREFIX}{proto}:{username}",
            )
        )
    else:
        # VLESS: QR и конфиг остаются отдельными действиями.
        kb.add(
            types.InlineKeyboardButton(
                "📤 QR",
                callback_data=f"{QR_PREFIX}{proto}:{username}",
            ),
            types.InlineKeyboardButton(
                "📄 Конфиг",
                callback_data=f"{CONF_PREFIX}{proto}:{username}",
            ),
        )

    kb.add(
        types.InlineKeyboardButton(
            "🏠 Главное меню",
            callback_data=NAV_HOME_CALLBACK,
        )
    )
    return kb


# ============================================================
# CLIENT MENUS
# ============================================================


def client_accounts_kb(
    client_list,
    users_vless=None,
    users_awg=None,
    users_hysteria=None,
    users_naiveproxy=None,
):
    """
    Главное меню клиента: выбор аккаунтов.
    """

    from telebot import types

    users_vless = users_vless or []
    users_awg = users_awg or []
    users_hysteria = users_hysteria or []
    users_naiveproxy = users_naiveproxy or []

    kb = types.InlineKeyboardMarkup(row_width=2)

    buttons = []

    for acc in client_list:
        icon = (
            "🚀" if acc in users_vless
            else "🌊" if acc in users_hysteria
            else "🕶️" if acc in users_naiveproxy
            else "🛡️"
        )
        buttons.append(
            types.InlineKeyboardButton(
                f"{icon} {acc}", callback_data=f"{CLIENT_ACCOUNT_PREFIX}{acc}"
            )
        )

    if buttons:
        kb.add(*buttons, row_width=2)

    kb.add(
        types.InlineKeyboardButton("🆘 Создать тикет", callback_data="create_ticket"),
        types.InlineKeyboardButton(
            "📖 Инструкция", callback_data=NAV_CLIENT_HELP_CALLBACK
        ),
    )

    return kb


def client_account_kb(username, proto):
    """Меню выбранного аккаунта."""

    from telebot import types

    kb = types.InlineKeyboardMarkup(row_width=2)

    if proto == "naiveproxy":
        kb.add(
            types.InlineKeyboardButton(
                "📱 QR-код и ссылка",
                callback_data=f"{CLIENT_CONF_CALLBACK_PREFIX}{username}",
            )
        )
    elif proto == "hysteria":
        kb.add(
            types.InlineKeyboardButton(
                "📊 Статистика", callback_data=f"{CLIENT_STATS_PREFIX}{username}"
            ),
            types.InlineKeyboardButton(
                "📱 QR-код и ссылка",
                callback_data=f"{CLIENT_CONF_CALLBACK_PREFIX}{username}",
            ),
        )
    else:
        kb.add(
            types.InlineKeyboardButton(
                "📊 Статистика", callback_data=f"{CLIENT_STATS_PREFIX}{username}"
            ),
            types.InlineKeyboardButton(
                "📱 QR-код", callback_data=f"{CLIENT_CONF_CALLBACK_PREFIX}{username}"
            ),
        )

    if proto == "vless":
        kb.add(
            types.InlineKeyboardButton(
                "🆘 Создать тикет", callback_data="create_ticket"
            ),
            types.InlineKeyboardButton(
                "📦 Конфигурация + RU",
                callback_data=f"{CLIENT_CONF_RU_CALLBACK_PREFIX}{username}",
            ),
        )
        kb.add(
            types.InlineKeyboardButton(
                "📖 Инструкция", callback_data=NAV_CLIENT_HELP_CALLBACK
            )
        )
    else:
        kb.add(
            types.InlineKeyboardButton(
                "🆘 Создать тикет", callback_data="create_ticket"
            ),
            types.InlineKeyboardButton(
                "📖 Инструкция", callback_data=NAV_CLIENT_HELP_CALLBACK
            ),
        )

    return kb


def ai_diagnosis_menu_kb():
    """Подменю AI-диагностики логов установленных служб."""
    kb = types.InlineKeyboardMarkup(row_width=2)

    kb.add(
        types.InlineKeyboardButton("🤖 ZverTBot", callback_data="ai_log_bot"),
        types.InlineKeyboardButton("🛡 AWG", callback_data="ai_log_awg"),
    )

    kb.add(
        types.InlineKeyboardButton("⚡ Xray", callback_data="ai_log_xray"),
        types.InlineKeyboardButton("🌊 Hysteria 2", callback_data="ai_log_hysteria"),
    )

    kb.add(
        types.InlineKeyboardButton("🕶️ NaiveProxy", callback_data="ai_log_naiveproxy"),
        types.InlineKeyboardButton("🖥 Сервер", callback_data="ai_server_health"),
    )

    kb.add(
        types.InlineKeyboardButton("↩️ Назад", callback_data=NAV_BACK_CALLBACK)
    )

    return kb


def vpn_config_menu_kb(protocols):
    """Выбор VPN-протокола: два варианта в одной строке."""

    kb = types.InlineKeyboardMarkup(row_width=2)
    buttons = []
    for protocol in protocols:
        label = protocol_label(protocol, short=True)
        buttons.append(
            types.InlineKeyboardButton(
                label,
                callback_data=f"vpn_config:protocol:{protocol}",
            )
        )

    buttons.append(
        types.InlineKeyboardButton(
            "🔀 VPN-каскад",
            callback_data=NAV_CASCADE_CALLBACK,
        )
    )
    buttons.append(
        types.InlineKeyboardButton(
            "↩️ Назад",
            callback_data=NAV_BACK_CALLBACK,
        )
    )
    kb.add(*buttons, row_width=2)
    return kb


def vpn_config_params_kb(protocol, existing=False):
    """Клавиатура экрана параметров VPN: действие и возврат в одной строке."""
    kb = types.InlineKeyboardMarkup(row_width=2)
    button_text = (
        "⚙️ Перенастроить Hysteria 2"
        if protocol == "hysteria" and existing
        else "➡️ Далее"
    )
    kb.add(
        types.InlineKeyboardButton(
            button_text,
            callback_data=f"vpn_config:review:{protocol}",
        ),
        types.InlineKeyboardButton(
            "↩️ Назад",
            callback_data=NAV_BACK_CALLBACK,
        ),
        row_width=2,
    )
    return kb


def vpn_config_confirm_kb(protocol, replacing=False):
    """Подтверждение VPN-конфигурации: действие и возврат в одной строке."""
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton(
            "⚠️ Подтвердить перенастройку" if replacing else "✅ Создать конфиг",
            callback_data=f"vpn_config:confirm:{protocol}",
        ),
        types.InlineKeyboardButton(
            "↩️ Назад",
            callback_data=NAV_BACK_CALLBACK,
        ),
        row_width=2,
    )
    return kb


def vpn_config_result_kb():
    """Клавиатура результата VPN-настройки (одна доступная команда)."""
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton(
            "↩️ Назад",
            callback_data=NAV_BACK_CALLBACK,
        )
    )
    return kb


def system_services_menu_kb(installed_protocols):
    """Список основных служб и установленных VPN-служб."""
    kb = types.InlineKeyboardMarkup(row_width=2)
    buttons = [
        types.InlineKeyboardButton("🤖 Бот", callback_data=SYSTEM_SERVICE_BOT_CALLBACK),
        types.InlineKeyboardButton(
            "📊 Stats HTTP", callback_data=SYSTEM_SERVICE_STATS_HTTP_CALLBACK
        ),
        types.InlineKeyboardButton(
            "🖥 VPS Monitor", callback_data=SYSTEM_SERVICE_VPS_MONITOR_CALLBACK
        ),
    ]

    installed = set(installed_protocols)
    if "awg" in installed:
        buttons.append(
            types.InlineKeyboardButton(
                "🛡 AmneziaWG", callback_data=SYSTEM_SERVICE_AWG_CALLBACK
            )
        )
    if "xray" in installed:
        buttons.append(
            types.InlineKeyboardButton(
                "🌐 Xray", callback_data=SYSTEM_SERVICE_XRAY_CALLBACK
            )
        )
    if "hysteria" in installed:
        buttons.append(
            types.InlineKeyboardButton(
                "🚀 Hysteria 2", callback_data=SYSTEM_SERVICE_HYSTERIA_CALLBACK
            )
        )
    if "naiveproxy" in installed:
        buttons.append(
            types.InlineKeyboardButton(
                protocol_label("naiveproxy", short=True),
                callback_data=SYSTEM_SERVICE_NAIVEPROXY_CALLBACK
            )
        )

    if len(buttons) % 2 == 0:
        buttons.append(
            types.InlineKeyboardButton(
                "🏠 Главное меню", callback_data=NAV_HOME_CALLBACK
            )
        )
    buttons.append(
        types.InlineKeyboardButton("↩️ Назад", callback_data=NAV_BACK_CALLBACK)
    )
    kb.add(*buttons, row_width=2)
    return kb


def _system_service_actions_kb(restart_callback, log_callback):
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton("🔁 Перезапустить", callback_data=restart_callback),
        types.InlineKeyboardButton("📜 Просмотреть логи", callback_data=log_callback),
    )
    kb.add(
        types.InlineKeyboardButton("↩️ К списку служб", callback_data=NAV_BACK_CALLBACK)
    )
    return kb


def system_service_bot_kb():
    return _system_service_actions_kb("restart_bot", "log_bot")


def system_service_awg_kb():
    return _system_service_actions_kb("restart_awg", "log_awg")


def system_service_xray_kb():
    return _system_service_actions_kb("restart_xray", "log_xray")


def system_service_hysteria_kb():
    return _system_service_actions_kb("restart_hysteria", "log_hysteria")


def system_service_naiveproxy_kb():
    return _system_service_actions_kb("restart_naiveproxy", "log_naiveproxy")


def system_service_stats_http_kb():
    return _system_service_actions_kb("restart_stats_http", "log_stats_http")


def system_service_vps_monitor_kb():
    return _system_service_actions_kb("restart_vps_monitor", "log_vps_monitor")
