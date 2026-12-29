"""Безопасный запуск обновления ZverTBot из административного меню."""

import logging
import re
import subprocess

from config.paths import PROJECT_ROOT
from handlers.admin.navigation import _safe_edit
from services.update_checker import get_update_info, parse_version
from ui.keyboards import update_confirm_kb, update_menu_kb

logger = logging.getLogger(__name__)

ROOT = PROJECT_ROOT
UPDATER = str(ROOT / "scripts" / "update_from_release.py")
PYTHON = str(ROOT / ".venv" / "bin" / "python")
UPDATE_UNIT = "zvertbot-update"


def _format_release_notes(value):
    """Подготовить заметки GitHub Release для Telegram Markdown."""
    if not isinstance(value, str) or not value.strip():
        return "Описание релиза не указано."

    text = value.strip()
    text = re.sub(r"\[([^\]]+)\]\(https?://[^)]+\)", r"\1", text)
    text = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"(\*\*|__)(.*?)\1", r"\2", text)
    text = re.sub(r"(?m)^\s*[-*+]\s+", "• ", text)
    text = re.sub(r"(?m)^\s*>\s?", "", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\n{3,}", "\n\n", text)

    limit = 2200
    if len(text) > limit:
        text = text[:limit].rstrip() + "…"

    return re.sub(r"([_*`\[])", r"\\\1", text)


def render_update_screen(bot, cid, message_id):
    """Показать доступную версию и запросить подтверждение установки."""
    info = get_update_info()
    installed = info.get("installed_version", "неизвестно")
    available = info.get("available_version")

    if available:
        text = (
            "🚀 *Доступно обновление ZverTBot*\n\n"
            f"Установлена версия: `v{installed}`\n"
            f"Новая версия: `v{available}`\n\n"
            "📝 *Что нового:*\n"
            f"{_format_release_notes(info.get('release_notes'))}\n\n"
            "Нажмите кнопку ниже, чтобы подтвердить установку."
        )
        keyboard = update_confirm_kb()
    else:
        text = (
            "🔄 *Обновление ZverTBot*\n\n"
            f"Установлена версия: `v{installed}`\n"
            "Доступных обновлений нет."
        )
        keyboard = update_menu_kb()

    return _safe_edit(bot, cid, message_id, text, keyboard)


def handle_update_confirm_callback(bot, cid, call, data):
    """Проверить актуальность релиза и запустить отдельную systemd-задачу."""
    try:
        info = get_update_info()
    except Exception:
        logger.exception("update.check.failed")
        bot.answer_callback_query(
            call.id,
            "Не удалось проверить наличие обновления. Попробуйте позже.",
            show_alert=True,
        )
        return _safe_edit(
            bot,
            cid,
            call.message.message_id,
            "❌ Не удалось получить информацию о релизе. Попробуйте позже.",
            update_menu_kb(),
        )

    version = info.get("available_version")
    installed = info.get("installed_version", "")

    if not version or not re.fullmatch(r"\d+\.\d+\.\d+", str(version)):
        bot.answer_callback_query(
            call.id,
            "Нет доступного обновления. Обновите информацию о релизе.",
            show_alert=True,
        )
        return _safe_edit(
            bot,
            cid,
            call.message.message_id,
            "ℹ️ Доступного обновления нет. Вернитесь назад.",
            update_menu_kb(),
        )

    try:
        if parse_version(version) <= parse_version(installed):
            raise ValueError("Версия релиза не новее установленной")
    except (TypeError, ValueError):
        bot.answer_callback_query(
            call.id,
            "Версия обновления некорректна или уже установлена.",
            show_alert=True,
        )
        return _safe_edit(
            bot,
            cid,
            call.message.message_id,
            "⚠️ Версия обновления не прошла проверку.",
            update_menu_kb(),
        )

    try:
        active = subprocess.run(
            ["systemctl", "is-active", "--quiet", UPDATE_UNIT + ".service"],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        logger.exception("update.status_check.failed")
        bot.answer_callback_query(
            call.id,
            "Не удалось проверить состояние обновления.",
            show_alert=True,
        )
        return _safe_edit(
            bot,
            cid,
            call.message.message_id,
            "❌ Не удалось проверить состояние задачи обновления. "
            "Повторите попытку позже.",
            update_menu_kb(),
        )

    if active.returncode == 0:
        bot.answer_callback_query(
            call.id,
            "Обновление уже выполняется.",
            show_alert=True,
        )
        return _safe_edit(
            bot,
            cid,
            call.message.message_id,
            "⏳ Обновление уже выполняется. Дождитесь завершения.",
            update_menu_kb(),
        )

    command = [
        "systemd-run",
        "--unit=" + UPDATE_UNIT,
        "--no-block",
        "--collect",
        "--property=Type=oneshot",
        "--property=User=root",
        "--property=WorkingDirectory=" + str(ROOT),
        PYTHON,
        UPDATER,
        "--version",
        version,
        "--chat-id",
        str(cid),
        "--message-id",
        str(call.message.message_id),
    ]

    try:
        subprocess.run(
            command,
            check=True,
            capture_output=True,
            text=True,
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.exception("update.launch.failed | version=%s", version)
        details = getattr(exc, "stderr", None) or str(exc)
        bot.answer_callback_query(
            call.id,
            "Не удалось запустить обновление.",
            show_alert=True,
        )
        return _safe_edit(
            bot,
            cid,
            call.message.message_id,
            f"❌ *Не удалось запустить обновление*\n\n`{str(details)[-700:]}`",
            update_menu_kb(),
        )

    bot.answer_callback_query(call.id, "Задача обновления запущена.")
    logger.info("update.launch.accepted | version=%s | unit=%s", version, UPDATE_UNIT)

    return _safe_edit(
        bot,
        cid,
        call.message.message_id,
        "⏳ *Обновление запущено*\n\n"
        f"Целевая версия: `v{version}`\n"
        "Установка выполняется отдельной системной задачей. "
        "Бот может перезапуститься. Не запускайте обновление повторно.",
        update_menu_kb(),
    )
