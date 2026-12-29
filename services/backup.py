"""
services/backup.py
Модуль для работы с бэкапами через Telegram-бот.
Функция: формирование текста истории бэкапов.
"""

import json
import stat
import subprocess
from datetime import datetime

from config import BOT_TZ
from config.paths import (
    BACKUP_REMOTE,
    BACKUP_ROOT_DIR,
    CONFIG_BACKUPS_DIR,
    RCLONE_STATUS_JSON,
)
from utils.logger import logger

# Маппинг статусов на русский
STATUS_MAP = {
    "success": "Успешно",
    "failed": "Ошибка",
    "running": "Выполняется",
    "warning": "Предупреждение",
    "local_only": "Только локально",
}


def format_msk_time(iso_time: str) -> str:
    """Конвертирует ISO-время в московское формат ДД.ММ.ГГГГ ЧЧ:ММ"""
    try:
        # Парсим ISO формат (2026-07-08T15:46:49+00:00)
        dt = datetime.fromisoformat(iso_time)
        # Конвертируем в MSK
        dt_msk = dt.astimezone(BOT_TZ)
        return dt_msk.strftime("%d.%m.%Y %H:%M MSK")
    except Exception as e:
        logger.warning(
            "backup.time.format_failed | error=%s",
            e,
        )
        return iso_time


def format_backup_size(status: dict) -> str:
    """Форматирует размер архива по точному количеству байтов."""
    try:
        if status.get("size_bytes") is not None:
            size = int(status["size_bytes"])
            if size >= 1024**3:
                return f"{size / (1024**3):.2f} GB"
            if size >= 1024**2:
                return f"{size / (1024**2):.1f} MB"
            if size >= 1024:
                return f"{size / 1024:.1f} KB"
            return f"{size} B"

        return f"{status.get('size_mb', 0)} MB"
    except (TypeError, ValueError):
        return "N/A"


def get_backup_remote_size() -> str:
    """Получает размер бэкапов в настроенном rclone remote."""
    if not BACKUP_REMOTE or not BACKUP_ROOT_DIR:
        return "N/A"

    remote_path = f"{BACKUP_REMOTE}:{BACKUP_ROOT_DIR}/configs/"

    try:
        result = subprocess.run(
            ["rclone", "size", remote_path, "--json"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if result.returncode != 0:
            return "N/A"
        data = json.loads(result.stdout)
        bytes_total = data.get("bytes", 0)
        count = data.get("count", 0)
        # Форматируем размер
        if bytes_total >= 1024 * 1024 * 1024:
            size_str = f"{bytes_total / (1024 * 1024 * 1024):.2f} GB"
        elif bytes_total >= 1024 * 1024:
            size_str = f"{bytes_total / (1024 * 1024):.1f} MB"
        elif bytes_total >= 1024:
            size_str = f"{bytes_total / 1024:.1f} KB"
        else:
            size_str = f"{bytes_total} B"
        return f"{size_str} ({count} шт.)"
    except Exception as e:
        logger.warning(
            "backup.remote.size_failed | error=%s",
            e,
        )
        return "N/A"


def _format_local_backup_size(size_bytes: int) -> str:
    """Format local archive sizes without depending on ls locale/output."""
    for unit, factor in (("G", 1024**3), ("M", 1024**2), ("K", 1024)):
        if size_bytes >= factor:
            value = size_bytes / factor
            if value.is_integer():
                return f"{value:.0f}{unit}"
            return f"{value:.1f}{unit}"
    return f"{size_bytes}B"


def get_backup_history_text():
    """Формирует текст с историей бэкапов."""
    try:
        local_files = []
        try:
            entries = CONFIG_BACKUPS_DIR.iterdir()
            for path in entries:
                if not path.name.startswith("vps-backup") or path.is_symlink():
                    continue
                try:
                    info = path.stat()
                except OSError:
                    continue
                if not stat.S_ISREG(info.st_mode):
                    continue
                local_files.append(
                    (
                        info.st_mtime_ns,
                        _format_local_backup_size(info.st_size),
                        path.name,
                    )
                )
        except FileNotFoundError:
            pass

        local_files.sort(key=lambda item: item[0])

        text = "💾 *История бэкапов*\n"
        text += f"📁 *Локальные ({len(local_files)} шт.):*\n"
        for _, size, name in local_files[-5:]:
            text += f"• `{name}` ({size})\n"

        remote_size = get_backup_remote_size()
        text += f"\n☁️ *В облаке:* `{remote_size}`\n"

        try:
            with open(RCLONE_STATUS_JSON) as file:
                status = json.load(file)
            last_time = format_msk_time(status.get("last_backup", ""))
            status_ru = STATUS_MAP.get(
                status.get("status", ""),
                status.get("status", "N/A"),
            )
            text += "\n📊 *Последний бэкап:*\n"
            text += f"📅 `{last_time}`\n"
            text += f"📏 `{format_backup_size(status)}`\n"
            text += f"✅ Статус: `{status_ru}`"
        except Exception as error:
            logger.error(
                "backup.history.status_read_failed | error=%s",
                error,
            )
            text += "\n⚠️ Статус недоступен"

        return text
    except Exception as error:
        logger.error(
            "backup.history.failed | error=%s",
            error,
        )
        return f"❌ Ошибка: {error}"
