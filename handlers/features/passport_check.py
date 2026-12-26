"""Telegram UI for the read-only server passport."""


from core.callback_prefixes import (
    GET_PASSPORT_FILE_PREFIX,
)
import os
import re
import subprocess
import time

from telebot import types

from config.paths import PROJECT_ROOT
from core.callback_response import CallbackResponse
from core.navigation import NAV_BACK_CALLBACK
from utils.error_handler import handle_errors
from utils.logger import logger

PASSPORT_TIMEOUT = 45
REPORT_DIR = "/tmp/zvertbot_reports"
REPORT_FILENAME_RE = re.compile(r"passport_[0-9]+_[0-9]+\.txt\Z")
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")

os.makedirs(REPORT_DIR, mode=0o700, exist_ok=True)


def strip_ansi(text: str) -> str:
    """Remove ANSI terminal styling before sending output to Telegram."""
    return ANSI_RE.sub("", text)


def resolve_report_path(filename):
    """Accept only generated report names located directly in REPORT_DIR."""
    if not isinstance(filename, str) or not REPORT_FILENAME_RE.fullmatch(filename):
        return None
    root = os.path.realpath(REPORT_DIR)
    path = os.path.realpath(os.path.join(root, filename))
    if os.path.dirname(path) != root:
        return None
    return path


@handle_errors("Ошибка в handle_passport_check")
def handle_passport_check(bot, cid, call, data):
    """Run the current passport CLI or send a previously generated report."""
    if data == "passport_check":
        try:
            result = subprocess.run(
                [
                    str(PROJECT_ROOT / ".venv" / "bin" / "python"),
                    str(PROJECT_ROOT / "scripts" / "check_passport.py"),
                ],
                capture_output=True,
                text=True,
                timeout=PASSPORT_TIMEOUT,
                cwd=str(PROJECT_ROOT / "scripts"),
            )
            output = strip_ansi((result.stdout or "") + (result.stderr or ""))
            lines = output.strip().splitlines()
            prefixes = (
                "Всего проверок:",
                "Успешно:",
                "Предупреждений:",
                "Ошибок:",
                "❌ СЕРВЕР НЕ ГОТОВ",
                "⚠️ СЕРВЕР ГОТОВ С ПРЕДУПРЕЖДЕНИЯМИ",
                "⚠️ СЕРВЕР: ЕСТЬ ПРЕДУПРЕЖДЕНИЯ",
                "✅ СЕРВЕР ГОТОВ К ИСПОЛЬЗОВАНИЮ",
            )
            key_lines = [
                line.strip()
                for line in lines
                if line.strip().startswith(prefixes)
            ]
            summary = "\n".join(key_lines) or "Не удалось сформировать краткий итог."
            if result.returncode not in (0, 1):
                summary += (
                    "\n\n⚠️ Диагностическая команда завершилась "
                    "с технической ошибкой."
                )

            filename = f"passport_{cid}_{int(time.time())}.txt"
            os.makedirs(REPORT_DIR, mode=0o700, exist_ok=True)
            filepath = resolve_report_path(filename)
            if filepath is None:
                raise ValueError("Не удалось сформировать безопасный путь отчёта")
            with open(filepath, "w", encoding="utf-8") as report_file:
                report_file.write(output)

            keyboard = types.InlineKeyboardMarkup(row_width=1)
            keyboard.add(
                types.InlineKeyboardButton(
                    "📄 Скачать полный отчёт",
                    callback_data=f"{GET_PASSPORT_FILE_PREFIX}{filename}",
                )
            )
            keyboard.add(
                types.InlineKeyboardButton(
                    "↩️ Назад",
                    callback_data=NAV_BACK_CALLBACK,
                )
            )
            bot.edit_message_text(
                f"🛡 ПАСПОРТ СЕРВЕРА\n\n{summary}",
                cid,
                call.message.message_id,
                reply_markup=keyboard,
            )
        except subprocess.TimeoutExpired:
            bot.edit_message_text(
                f"⏱ Превышено время ожидания проверки ({PASSPORT_TIMEOUT}с).",
                cid,
                call.message.message_id,
            )
        except Exception as error:
            logger.error("passport_check.failed | error=%s", error)
            bot.edit_message_text(
                "❌ Ошибка при проверке паспорта сервера.",
                cid,
                call.message.message_id,
            )
        return CallbackResponse("Проверяю паспорт сервера...")

    if data.startswith(GET_PASSPORT_FILE_PREFIX):
        filename = data.split(":", 1)[1]
        filepath = resolve_report_path(filename)
        if filepath and os.path.isfile(filepath):
            try:
                with open(filepath, "rb") as report_file:
                    bot.send_document(
                        cid,
                        report_file,
                        caption="📄 Полный отчёт проверки паспорта сервера",
                    )
                return CallbackResponse("Отчёт отправлен в чат!")
            except Exception as error:
                logger.error("passport_check.file_send.failed | error=%s", error)
                return CallbackResponse("Ошибка отправки файла", show_alert=True)
        return CallbackResponse("Файл не найден или устарел", show_alert=True)

    return False
