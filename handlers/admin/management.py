"""
Обработчики управления службами: рестарты, логи, очистка, бэкапы, статистика.
Все долгие операции вынесены в потоки.
"""


import html
import json
import queue
import subprocess
import sys
import threading
import time

from telebot import types

from config.paths import (
    BACKUP_REMOTE,
    BACKUP_ROOT_DIR,
    BACKUP_SCRIPT,
    RCLONE_STATUS_JSON,
)
from core.bot import bot
from core.callback_prefixes import (
    STATS_PREFIX,
)
from core.callback_response import CallbackResponse
from core.navigation import NAV_BACK_CALLBACK, navigation
from core.state import LAST_STATUS_MSGS
from data.traffic import load_usage
from handlers.admin.navigation import render_navigation_screen
from handlers.client_delivery import show_history_action
from services.backup import format_backup_size, format_msk_time, get_backup_history_text
from services.llm_diagnosis import analyze_logs_with_llm
from services.server_health import (
    collect_monitoring_facts_for_service,
    collect_server_health_for_ai,
)
from services.stats import (
    get_bot_stats_text,
    get_client_stats_text,
    get_status_text,
)
from services.system import get_service_logs, run_disk_cleanup, run_speedtest_and_ip
from services.vpn_config_status import get_installed_protocols
from ui.keyboards import (
    ai_diagnosis_menu_kb,
    log_close_kb,
    manage_menu_kb,  # noqa: F401 — имя патчится тестами
    system_menu_kb,
    system_service_awg_kb,
    system_service_bot_kb,
    system_service_hysteria_kb,
    system_service_naiveproxy_kb,
    system_service_stats_http_kb,
    system_service_vps_monitor_kb,
    system_service_xray_kb,
)
from ui.screens import ACTION_HISTORY, CLEANUP, SPEEDTEST
from utils.background_tasks import submit_background_task
from utils.error_handler import handle_errors
from utils.helpers import fmt_traffic, safe_delete, safe_edit_message
from utils.logger import logger
from utils.notifications import log_action
from utils.service_control import (
    restart_service,
    restart_service_detached,
    service_exists,
)

BACKUP_TIMEOUT = 300
STATUS_AUTO_DELETE = 25

# ---------- ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ ДЛЯ ЗАПУСКА В ПОТОКЕ ----------


def _service_restart_keyboard(service):
    """Возвращает клавиатуру экрана именно той службы, которую перезапускаем."""
    factories = {
        "xray": system_service_xray_kb,
        "awg-quick@awg0": system_service_awg_kb,
        "hysteria-server": system_service_hysteria_kb,
        "naiveproxy.service": system_service_naiveproxy_kb,
        "zvertbot": system_service_bot_kb,
        "stats-http.service": system_service_stats_http_kb,
        "zvertbot-vps-monitor.service": system_service_vps_monitor_kb,
    }
    factory = factories.get(service)
    return factory() if factory else system_menu_kb()


def _run_service_restart(service, name, cid, message_id):
    """Перезапуск службы в фоне"""
    service_menu_markup = _service_restart_keyboard(service)
    try:
        if not service_exists(service):
            safe_edit_message(
                bot,
                f"⚠️ {name} не установлен.",
                cid,
                message_id,
                reply_markup=service_menu_markup,
            )
            return

        safe_edit_message(bot, f"⏳ Перезапуск {name}...", cid, message_id)
        restart_service(service)
        log_action("РЕСТАРТ", name, "SUCCESS")
        safe_edit_message(
            bot,
            f"✅ {name} перезапущен!",
            cid,
            message_id,
            reply_markup=service_menu_markup,
        )
    except subprocess.TimeoutExpired:
        safe_edit_message(
            bot,
            f"⚠️ Таймаут перезапуска {name}",
            cid,
            message_id,
            reply_markup=service_menu_markup,
        )
    except Exception as e:
        log_action("ОШИБКА РЕСТАРТА", name, "ERROR", str(e))

        safe_edit_message(
            bot,
            f"❌ Ошибка перезапуска {name}: {str(e)[:150]}",
            cid,
            message_id,
            reply_markup=service_menu_markup,
        )


def _run_speedtest(cid, message_id):
    """Запуск speedtest в фоне"""
    try:
        result = run_speedtest_and_ip()
        if "Speedtest Result" in result:
            log_action("SPEEDTEST", "Тест скорости", "SUCCESS")
        else:
            log_action("SPEEDTEST", "Тест скорости", "ERROR", result[:100])
        kb = types.InlineKeyboardMarkup(row_width=1)
        kb.add(
            types.InlineKeyboardButton(
                "↩️ Назад",
                callback_data=NAV_BACK_CALLBACK,
            )
        )
        safe_edit_message(
            bot,
            result,
            cid,
            message_id,
            parse_mode="Markdown",
            reply_markup=kb,
        )
    except Exception as e:
        kb = types.InlineKeyboardMarkup(row_width=1)
        kb.add(
            types.InlineKeyboardButton(
                "↩️ Назад",
                callback_data=NAV_BACK_CALLBACK,
            )
        )
        safe_edit_message(
            bot,
            f"❌ Ошибка speedtest: {e}",
            cid,
            message_id,
            parse_mode="Markdown",
            reply_markup=kb,
        )


def _run_status(cid, message_id):
    """Показывает статус VPS в фоне"""
    try:
        txt = get_status_text()
        # Удаляем предыдущее сообщение статуса (защита от дублей)
        if cid in LAST_STATUS_MSGS:
            safe_delete(bot, cid, LAST_STATUS_MSGS[cid])
        try:
            msg = bot.send_message(cid, txt, parse_mode="Markdown")
        except Exception as e:
            log_action("ОШИБКА ОТПРАВКИ СТАТУСА", str(cid), "ERROR", str(e))
            safe_edit_message(
                bot,
                f"❌ Ошибка отправки статуса: {e}",
                cid,
                message_id,
            )
            return
        LAST_STATUS_MSGS[cid] = msg.message_id
        threading.Timer(
            STATUS_AUTO_DELETE,
            lambda: safe_delete(bot, cid, msg.message_id),
        ).start()
        # Удаляем сообщение с кнопкой (оно уже не нужно)
        safe_delete(bot, cid, message_id)
    except Exception as e:
        safe_edit_message(bot, f"❌ Ошибка статуса: {e}", cid, message_id)


def _format_weekly_report(data):
    """Build a Telegram HTML report; escape all user-controlled names."""
    clients = data.get("clients", {})
    if not isinstance(clients, dict) or not clients:
        return None

    sorted_clients = sorted(
        clients.items(),
        key=lambda item: item[1].get("total", 0),
        reverse=True,
    )
    total_server_traffic = sum(
        stats.get("total", 0)
        for stats in clients.values()
        if isinstance(stats, dict)
    )
    updated_date = str(data.get("updated", "N/A")).split("T")[0]
    lines = [
        "📊 <b>ОТЧЁТ ПО ТРАФИКУ</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        f"🗓 Обновлено: <code>{html.escape(updated_date)}</code>",
        (
            "🌐 Общий трафик сервера: "
            f"<code>{html.escape(fmt_traffic(total_server_traffic))}</code>"
        ),
        "",
        "🏆 <b>ТОП-7 КЛИЕНТОВ</b>",
        "━━━━━━━━━━━━━━━━━━━━",
    ]
    for index, (name, stats) in enumerate(sorted_clients[:7], 1):
        if not isinstance(stats, dict):
            continue
        lines.extend(
            [
                "",
                f"{index}️⃣ <b>{html.escape(str(name))}</b>",
                (
                    "├ 🔹 Всего: "
                    f"<code>{html.escape(fmt_traffic(stats.get('total', 0)))}</code>"
                ),
                (
                    "└ ⬆️ "
                    f"<code>{html.escape(fmt_traffic(stats.get('uplink', 0)))}</code>"
                    " | ⬇️ "
                    f"<code>{html.escape(fmt_traffic(stats.get('downlink', 0)))}</code>"
                ),
            ]
        )
    return "\n".join(lines)


def _run_weekly_report(cid, message_id):
    """Формирует недельный отчёт в фоне."""
    try:
        safe_edit_message(bot, "⏳ Формирую отчёт...", cid, message_id)
        from config.paths import USAGE_JSON

        if not USAGE_JSON.exists():
            safe_edit_message(
                bot,
                "❌ Файл статистики usage.json не найден.",
                cid,
                message_id,
            )
            return

        text = _format_weekly_report(load_usage())
        if text is None:
            safe_edit_message(bot, "📊 Клиентов для отчёта пока нет.", cid, message_id)
            return
        kb = types.InlineKeyboardMarkup(row_width=2)
        kb.add(
            types.InlineKeyboardButton(
                "↩️ Назад",
                callback_data=NAV_BACK_CALLBACK,
            )
        )
        safe_edit_message(
            bot,
            text,
            cid,
            message_id,
            parse_mode="HTML",
            reply_markup=kb,
        )
    except Exception as e:
        safe_edit_message(bot, f"❌ Ошибка формирования отчёта: {e}", cid, message_id)


def _run_bot_stats(cid, message_id):
    """Показывает статистику бота в фоне"""
    try:
        kb = types.InlineKeyboardMarkup(row_width=2)
        kb.add(
            types.InlineKeyboardButton(
                "↩️ Назад",
                callback_data=NAV_BACK_CALLBACK,
            )
        )
        text = get_bot_stats_text()
        safe_edit_message(
            bot,
            text,
            cid,
            message_id,
            parse_mode="Markdown",
            reply_markup=kb,
        )
    except Exception as e:
        safe_edit_message(bot, f"❌ Ошибка: {e}", cid, message_id)


def render_backup_history(bot_instance, cid, message_id):
    """Отрисовать экран истории бэкапов."""
    try:
        kb = types.InlineKeyboardMarkup(row_width=2)
        kb.add(
            types.InlineKeyboardButton(
                "💾 Создать бэкап",
                callback_data="create_backup",
            ),
            types.InlineKeyboardButton(
                "↩️ Назад",
                callback_data=NAV_BACK_CALLBACK,
            ),
        )
        text = get_backup_history_text()
        safe_edit_message(
            bot_instance,
            text,
            cid,
            message_id,
            parse_mode="Markdown",
            reply_markup=kb,
        )
        return True
    except Exception as e:
        log_action("ОШИБКА ИСТОРИИ БЭКАПОВ", "backup_history", "ERROR", str(e))
        return False


def _run_client_stats(cid, message_id, proto, username):
    """Показывает статистику клиента в фоне"""
    try:
        text = get_client_stats_text(username, proto)
        safe_edit_message(bot, text, cid, message_id, parse_mode="Markdown")
    except Exception as e:
        log_action("ОШИБКА СТАТИСТИКИ КЛИЕНТА", username, "ERROR", str(e))
        safe_edit_message(
            bot,
            f"❌ Ошибка получения статистики: {e}",
            cid,
            message_id,
        )


def _run_show_history(cid, message_id):
    """Показывает историю действий в фоне"""
    try:
        show_history_action(bot, cid, message_id)
    except Exception as e:
        log_action("ОШИБКА ИСТОРИИ", "show_history", "ERROR", str(e))
        safe_edit_message(
            bot,
            f"❌ Ошибка загрузки истории: {e}",
            cid,
            message_id,
        )


def _run_cleanup(cid, message_id):
    """Запуск очистки диска в фоне"""
    try:
        result = run_disk_cleanup()
        log_action("ОЧИСТКА", "disk", "SUCCESS", result)
        kb = types.InlineKeyboardMarkup(row_width=1)
        kb.add(
            types.InlineKeyboardButton(
                "↩️ Назад",
                callback_data=NAV_BACK_CALLBACK,
            )
        )
        safe_edit_message(
            bot,
            result,
            cid,
            message_id,
            parse_mode="Markdown",
            reply_markup=kb,
        )
    except Exception as e:
        log_action("ОШИБКА ОЧИСТКИ", "disk", "ERROR", str(e))
        safe_edit_message(
            bot,
            f"❌ Ошибка очистки: {e}",
            cid,
            message_id,
        )


def _submit_management_task(key, task_name, target, *args):
    """Submit one deduplicated management task to the bounded worker pool."""
    future = submit_background_task(key, task_name, target, *args)
    if future is None:
        logger.warning(
            "management.background_task.rejected | task=%s",
            task_name,
        )
    return future


def render_speedtest(bot_instance, cid, message_id):
    """Renderer экрана Speedtest."""
    safe_edit_message(
        bot_instance,
        "⏳ Запуск Speedtest ...",
        cid,
        message_id,
    )
    if _submit_management_task(
        f"management:speedtest:{cid}",
        "management.speedtest",
        _run_speedtest,
        cid,
        message_id,
    ) is None:
        safe_edit_message(
            bot_instance,
            "⚠️ Фоновые задачи заняты. Повторите запуск немного позже.",
            cid,
            message_id,
        )
    return True


def render_cleanup(bot_instance, cid, message_id):
    """Renderer экрана подтверждения очистки диска."""
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton(
            "✅ Выполнить",
            callback_data="exec_cleanup",
        ),
        types.InlineKeyboardButton(
            "↩️ Назад",
            callback_data=NAV_BACK_CALLBACK,
        ),
    )
    safe_edit_message(
        bot_instance,
        "🧹 *Очистка диска*\n🗑 Удалить кэш пакетов (apt clean) и старые логи?",
        cid,
        message_id,
        parse_mode="Markdown",
        reply_markup=kb,
    )
    return True


def render_action_history(bot_instance, cid, message_id):
    """Renderer экрана истории действий."""
    if _submit_management_task(
        f"management:history:{cid}",
        "management.history",
        _run_show_history,
        cid,
        message_id,
    ) is None:
        safe_edit_message(
            bot_instance,
            "⚠️ Фоновые задачи заняты. Повторите попытку немного позже.",
            cid,
            message_id,
        )
    return True


# -------------------------------------------------------------------


@handle_errors("Ошибка в handle_management_part1_callback")
def handle_management_part1_callback(bot, cid, call, data):
    """Обрабатывает управление часть 1: restart_, log_"""
    protocol_actions = {
        "restart_xray": ("xray", "Xray"),
        "log_xray": ("xray", "Xray"),
        "restart_awg": ("awg", "AWG"),
        "log_awg": ("awg", "AWG"),
        "restart_hysteria": ("hysteria", "Hysteria 2"),
        "log_hysteria": ("hysteria", "Hysteria 2"),
        "restart_naiveproxy": ("naiveproxy", "NaiveProxy"),
        "log_naiveproxy": ("naiveproxy", "NaiveProxy"),
    }
    protocol_action = protocol_actions.get(data)
    if protocol_action:
        protocol, name = protocol_action
        if protocol not in get_installed_protocols():
            return CallbackResponse(f"{name} не установлен.")

    if data.startswith("restart_"):
        srv_data = {
            "restart_xray": ("xray", "Xray"),
            "restart_awg": ("awg-quick@awg0", "AWG"),
            "restart_hysteria": ("hysteria-server", "Hysteria 2"),
            "restart_naiveproxy": ("naiveproxy.service", "NaiveProxy"),
            "restart_bot": ("zvertbot", "Бот"),
            "restart_stats_http": ("stats-http.service", "Stats HTTP"),
            "restart_vps_monitor": ("zvertbot-vps-monitor.service", "VPS Monitor"),
        }
        if data in srv_data:
            srv, name = srv_data[data]
            response = CallbackResponse(f"Перезапуск {name}...")
            if srv == "zvertbot":
                log_action("РЕСТАРТ", "Бот", "SUCCESS")
                safe_delete(bot, cid, call.message.message_id)
                time.sleep(1)
                restart_service_detached("zvertbot")
                sys.exit(0)
            else:
                if _submit_management_task(
                    f"management:restart:{srv}",
                    "management.service_restart",
                    _run_service_restart,
                    srv,
                    name,
                    cid,
                    call.message.message_id,
                ) is None:
                    safe_edit_message(
                        bot,
                        "⚠️ Очередь фоновых задач занята. Повторите позже.",
                        cid,
                        call.message.message_id,
                    )
                    return CallbackResponse("Фоновые задачи заняты.")
            return response

    if data.startswith("log_"):
        bot.send_message(
            cid,
            get_service_logs(data.replace("log_", "")),
            parse_mode="Markdown",
            reply_markup=log_close_kb(),
        )
        return CallbackResponse()

    return False


@handle_errors("Ошибка в handle_management_part2_callback")
def handle_management_part2_callback(bot, cid, call, data):
    """Обрабатывает управление часть 2: close_log, speedtest"""
    if data == "close_log":
        try:
            safe_delete(bot, cid, call.message.message_id)
        except Exception as e:
            logger.exception("management.log.close_failed | error=%s", e)
        return CallbackResponse()

    if data == "speedtest":
        navigation.go(cid, SPEEDTEST)
        navigation.render(SPEEDTEST, bot, cid, call.message.message_id)
        return CallbackResponse("Запуск speedtest...")

    return False


@handle_errors("Ошибка в handle_management_part3_callback")
def handle_management_part3_callback(bot, cid, call, data):
    """Обрабатывает управление часть 3: confirm_cleanup, exec_cleanup, show_history"""
    if data == "confirm_cleanup":
        navigation.go(cid, CLEANUP)
        return bool(navigation.render(CLEANUP, bot, cid, call.message.message_id))

    if data == "exec_cleanup":
        safe_edit_message(
            bot, "🧹 Выполняется очистка... ⏳", cid, call.message.message_id
        )
        if _submit_management_task(
            f"management:cleanup:{cid}",
            "management.cleanup",
            _run_cleanup,
            cid,
            call.message.message_id,
        ) is None:
            safe_edit_message(
                bot,
                "⚠️ Очередь фоновых задач занята. Повторите позже.",
                cid,
                call.message.message_id,
            )
            return CallbackResponse("Фоновые задачи заняты.")
        return CallbackResponse("Запускаю очистку...")

    if data == "show_history":
        navigation.go(cid, ACTION_HISTORY)
        navigation.render(ACTION_HISTORY, bot, cid, call.message.message_id)
        return CallbackResponse()

    return False


def _run_backup_with_progress(bot, cid, message_id):
    """Запуск бэкапа с чтением реальной статистики rclone."""
    cmd = ["bash", BACKUP_SCRIPT]

    safe_edit_message(
        bot,
        "📦 Создание архива, ожидайте...",
        cid,
        message_id,
        parse_mode="Markdown",
    )

    process = subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )

    lines = queue.Queue()
    stderr_lines = []

    def _read_stderr():
        try:
            for line in process.stderr:
                lines.put(line)
        finally:
            lines.put(None)

    reader = threading.Thread(target=_read_stderr, daemon=True)
    reader.start()

    started = time.monotonic()
    last_edit = 0.0
    last_percentage = None
    reader_finished = False

    while True:
        if time.monotonic() - started > BACKUP_TIMEOUT:
            process.kill()
            reader.join(timeout=1)
            raise subprocess.TimeoutExpired(
                cmd,
                BACKUP_TIMEOUT,
                stderr="".join(stderr_lines),
            )

        try:
            line = lines.get(timeout=0.2)
        except queue.Empty:
            line = ""

        if line is None:
            reader_finished = True
        elif line:
            stderr_lines.append(line)

            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue

            stats = payload.get("stats")
            if not isinstance(stats, dict):
                continue

            total = int(stats.get("totalBytes") or 0)
            transferred = int(stats.get("bytes") or 0)

            transferring = stats.get("transferring") or []
            current = transferring[0] if transferring else {}

            percentage = current.get("percentage")
            if percentage is None and total:
                percentage = round(transferred * 100 / total)

            if percentage is None:
                continue

            percentage = max(0, min(100, int(percentage)))
            now = time.monotonic()

            if percentage != last_percentage or now - last_edit >= 2:
                filled = percentage // 5
                bar = "█" * filled + "░" * (20 - filled)

                done_mb = transferred / 1024 / 1024
                total_mb = total / 1024 / 1024
                speed = float(stats.get("speed") or 0)
                speed_mb = speed / 1024 / 1024
                eta = stats.get("eta")

                eta_text = f"{int(eta)} сек" if eta is not None else "—"

                text = (
                    "🔄 *Загружается бэкап...*\n\n"
                    "☁️ Загрузка на backup remote\n"
                    f"`[{bar}]` *{percentage}%*\n\n"
                    f"📦 `{done_mb:.1f} / {total_mb:.1f} MB`\n"
                    f"⚡ `{speed_mb:.1f} MB/s`\n"
                    f"⏳ Осталось: `{eta_text}`"
                )

                safe_edit_message(
                    bot,
                    text,
                    cid,
                    message_id,
                    parse_mode="Markdown",
                )

                last_percentage = percentage
                last_edit = now

        if process.poll() is not None and reader_finished:
            break

    process.wait()

    return subprocess.CompletedProcess(
        cmd,
        process.returncode,
        stdout="",
        stderr="".join(stderr_lines),
    )


def run_manual_backup(bot, cid, message_id):
    """Запуск бэкапа в фоне с уведомлением о результате"""

    def _do_backup():
        try:
            result = _run_backup_with_progress(
                bot,
                cid,
                message_id,
            )

            try:
                with open(RCLONE_STATUS_JSON) as f:
                    status = json.load(f)
                backup_name = status.get("file_name", "N/A")
                size_label = format_backup_size(status)

                if status.get("status") == "local_only":
                    text = (
                        f"⚠️ *Бэкап создан локально*\n\n"
                        f"📦 Файл: `{backup_name}`\n"
                        f"📏 Размер: `{size_label}`\n\n"
                        f"☁️ Backup remote не настроен.\n"
                        f"Бэкап сохранён только на сервере."
                    )
                    log_action(
                        "БЭКАП СОЗДАН ТОЛЬКО ЛОКАЛЬНО",
                        backup_name,
                        "WARNING",
                        "Backup remote не настроен",
                    )

                elif result.returncode == 0:
                    text = (
                        f"✅ *Бэкап создан успешно!*\n\n"
                        f"📦 Файл: `{backup_name}`\n"
                        f"📏 Размер: `{size_label}`\n"
                        f"☁️ Загружен на: `{BACKUP_REMOTE}:{BACKUP_ROOT_DIR}/configs/`\n"
                        f"⏱ Время создания: "
                        f"`{status.get('duration_sec', 'N/A')} секунд`\n"
                        f"📅 Время: "
                        f"`{format_msk_time(status.get('last_backup', '')) or 'N/A'}`"
                    )
                    log_action(
                        "СОЗДАНИЕ БЭКАПА",
                        backup_name,
                        "SUCCESS",
                        f"Размер: {size_label}",
                    )
                else:
                    stderr = (result.stderr or "").lower()

                    if result.returncode == 127 and "rclone" in stderr:
                        text = (
                            f"⚠️ *Бэкап создан локально*\n\n"
                            f"📦 Файл: `{backup_name}`\n"
                            f"📏 Размер: `{size_label}`\n\n"
                            f"☁️ rclone не установлен.\n"
                            f"Облачная отправка пропущена."
                        )
                        log_action(
                            "СОЗДАНИЕ БЭКАПА",
                            backup_name,
                            "WARNING",
                            "rclone не установлен",
                        )
                    elif (
                        result.returncode == 2 and backup_name and backup_name != "N/A"
                    ):
                        text = (
                            f"⚠️ *Бэкап создан только локально*\n"
                            f"📦 Файл: `{backup_name}`\n"
                            f"📏 Размер: `{size_label}`\n"
                            f"☁️ В Облако/Яндекс Диск не загружен: отсутствует токен"
                        )
                        log_action(
                            "БЭКАП СОЗДАН ТОЛЬКО ЛОКАЛЬНО",
                            backup_name,
                            "WARNING",
                            "Отсутствует токен облачного хранилища",
                        )
                    else:
                        import re

                        error = (
                            str(status.get("error") or "Причина ошибки не сохранена")
                            .replace("`", "'")
                            .replace("\\n", " ")
                        )

                        # rclone повторяет одну причину для каждой попытки.
                        # Показываем первую фактическую ошибку без повторов.
                        attempts = re.findall(
                            r"Attempt \d+/\d+ failed with \d+ errors and:\s*"
                            r"(.*?)(?=(?:;?\s*Attempt \d+/\d+ failed)|$)",
                            error,
                        )
                        if attempts:
                            error = attempts[0].strip()

                        if "[410 - GoneError]" in error:
                            error = error.replace(
                                "[410 - GoneError] Gone (Ресурс больше недоступен.)",
                                "410 GoneError — Ресурс больше недоступен",
                            )

                        error = error[:700]

                        is_yandex_unavailable = "410" in error and (
                            "GoneError" in error or "Ресурс больше недоступен" in error
                        )

                        if is_yandex_unavailable:
                            reason_title = "☁️ Яндекс Диск временно недоступен."
                        else:
                            reason_title = "☁️ Не удалось загрузить бэкап в облако."

                        text = (
                            f"⚠️ *Бэкап создан локально*\n\n"
                            f"📦 Файл: `{backup_name}`\n"
                            f"📏 Размер: `{size_label}`\n\n"
                            f"{reason_title}\n"
                            f"Причина: `{error}`\n\n"
                            f"Архив сохранён на сервере.\n"
                            f"⚠️ Код возврата: {result.returncode}"
                        )
                        log_action(
                            "СОЗДАНИЕ БЭКАПА",
                            backup_name,
                            "ERROR",
                            error[:500],
                        )
            except Exception as e:
                logger.exception("management.backup.status_failed | error=%s", e)
                if result.returncode == 0:
                    text = "✅ *Бэкап создан успешно!*\n\n⚠️ Не удалось прочитать статус"
                else:
                    text = (
                        "❌ *Ошибка бэкапа*\n\n"
                        f"Код: {result.returncode}\n"
                        f"`\n{result.stderr[:500]}\n`"
                    )

            kb = types.InlineKeyboardMarkup(row_width=1)
            kb.add(
                types.InlineKeyboardButton(
                    "↩️ Назад",
                    callback_data=NAV_BACK_CALLBACK,
                )
            )
            safe_edit_message(
                bot,
                text,
                cid,
                message_id,
                parse_mode="Markdown",
                reply_markup=kb,
            )

        except subprocess.TimeoutExpired:
            kb = types.InlineKeyboardMarkup(row_width=1)
            kb.add(
                types.InlineKeyboardButton(
                    "↩️ Назад",
                    callback_data=NAV_BACK_CALLBACK,
                )
            )
            safe_edit_message(
                bot,
                "❌ *Таймаут бэкапа* (>5 минут)",
                cid,
                message_id,
                parse_mode="Markdown",
                reply_markup=kb,
            )
        except Exception as e:
            kb = types.InlineKeyboardMarkup(row_width=1)
            kb.add(
                types.InlineKeyboardButton(
                    "↩️ Назад",
                    callback_data=NAV_BACK_CALLBACK,
                )
            )
            safe_edit_message(
                bot,
                f"❌ *Ошибка бэкапа:* `{str(e)[:200]}`",
                cid,
                message_id,
                parse_mode="Markdown",
                reply_markup=kb,
            )

    if _submit_management_task(
        f"management:backup:{cid}",
        "management.backup",
        _do_backup,
    ) is None:
        safe_edit_message(
            bot,
            "⚠️ Очередь фоновых задач занята. Повторите создание бэкапа позже.",
            cid,
            message_id,
        )


@handle_errors("Ошибка в handle_management_part4_callback")
def handle_management_part4_callback(bot, cid, call, data):
    """Обрабатывает управление часть 4: weekly_report, status, stats_"""
    if data == "weekly_report":
        if _submit_management_task(
            f"management:weekly-report:{cid}",
            "management.weekly_report",
            _run_weekly_report,
            cid,
            call.message.message_id,
        ) is None:
            safe_edit_message(
                bot,
                "⚠️ Очередь фоновых задач занята. Повторите позже.",
                cid,
                call.message.message_id,
            )
        return CallbackResponse()

    if data == "bot_stats":
        if _submit_management_task(
            f"management:bot-stats:{cid}",
            "management.bot_stats",
            _run_bot_stats,
            cid,
            call.message.message_id,
        ) is None:
            safe_edit_message(
                bot,
                "⚠️ Очередь фоновых задач занята. Повторите позже.",
                cid,
                call.message.message_id,
            )
        return CallbackResponse()

    if data == "create_backup":
        run_manual_backup(bot, cid, call.message.message_id)
        return CallbackResponse("Запускаю бэкап...")

    if data == "backup_history":
        from ui.screens import BACKUP_HISTORY

        if navigation.current(cid) != BACKUP_HISTORY:
            navigation.go(cid, BACKUP_HISTORY)

        return render_navigation_screen(
            bot,
            cid,
            call.message.message_id,
            BACKUP_HISTORY,
        )

    if data == "status":
        # Запускаем в потоке
        if _submit_management_task(
            f"management:status:{cid}",
            "management.status",
            _run_status,
            cid,
            call.message.message_id,
        ) is None:
            safe_edit_message(
                bot,
                "⚠️ Очередь фоновых задач занята. Повторите позже.",
                cid,
                call.message.message_id,
            )
        return CallbackResponse()

    if data.startswith(STATS_PREFIX):
        parts = data.split("_", 2)
        if len(parts) == 3:
            proto, username = parts[1], parts[2]
            # Запускаем в потоке
            if _submit_management_task(
                f"management:client-stats:{cid}:{proto}:{username}",
                "management.client_stats",
                _run_client_stats,
                cid,
                call.message.message_id,
                proto,
                username,
            ) is None:
                safe_edit_message(
                    bot,
                    "⚠️ Очередь фоновых задач занята. Повторите позже.",
                    cid,
                    call.message.message_id,
                )
            return CallbackResponse()

    return False


@handle_errors("Ошибка в handle_ai_diagnosis_callback")
def handle_ai_diagnosis_callback(bot, cid, call, data):
    """Обрабатывает AI-диагностику логов."""
    message_id = call.message.message_id

    if data == "ai_server_health":
        safe_edit_message(
            bot,
            "⏳ Анализирую состояние сервера...\nЭто может занять до 30 секунд.",
            cid,
            message_id,
            reply_markup=None,
        )

        try:
            health_report = collect_server_health_for_ai()

            result = analyze_logs_with_llm(
                health_report,
                "server",
            )

            safe_edit_message(
                bot,
                result,
                cid,
                message_id,
                reply_markup=ai_diagnosis_menu_kb(),
            )

        except Exception as e:
            safe_edit_message(
                bot,
                f"❌ Ошибка анализа сервера: {str(e)[:200]}",
                cid,
                message_id,
                reply_markup=ai_diagnosis_menu_kb(),
            )

        return CallbackResponse()

    if data.startswith("ai_log_"):
        service_name = data.removeprefix("ai_log_")

        safe_edit_message(
            bot,
            f"⏳ Анализирую логи **{service_name}**...\nЭто может занять до 30 секунд.",
            cid,
            message_id,
            reply_markup=None,
        )

        try:
            logs = get_service_logs(service_name)
            monitoring_facts = collect_monitoring_facts_for_service(service_name)

            analysis_input = monitoring_facts + "\n\n" + logs

            result = analyze_logs_with_llm(
                analysis_input,
                service_name,
            )

            safe_edit_message(
                bot,
                result,
                cid,
                message_id,
                reply_markup=ai_diagnosis_menu_kb(),
            )
        except Exception as e:
            safe_edit_message(
                bot,
                f"❌ Ошибка диагностики: {str(e)[:200]}",
                cid,
                message_id,
                reply_markup=ai_diagnosis_menu_kb(),
            )

        return CallbackResponse()
