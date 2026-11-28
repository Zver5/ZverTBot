"""Экран информации о доступном обновлении."""

from handlers.admin.navigation import _safe_edit
from services.update_checker import get_update_info
from ui.keyboards import update_menu_kb


def render_update_screen(bot, cid, message_id):
    info = get_update_info()
    installed = info.get("installed_version", "неизвестно")
    available = info.get("available_version")

    if available:
        text = (
            "🚀 *Доступно обновление ZverTBot*\n\n"
            f"Установлена версия: `v{installed}`\n"
            f"Новая версия: `v{available}`\n\n"
            "Установка будет подключена отдельным безопасным механизмом "
            "с резервным копированием и проверкой запуска."
        )
    else:
        text = (
            "🔄 *Проверка обновлений*\n\n"
            f"Установлена версия: `v{installed}`\n"
            "Новых стабильных релизов сейчас не обнаружено."
        )

    return _safe_edit(bot, cid, message_id, text, update_menu_kb())
