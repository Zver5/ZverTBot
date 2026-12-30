"""
services/ssh_keys.py
Модуль для управления SSH-ключами через Telegram-бот.
Функции: список ключей, удаление, история подключений, экспорт.
"""

import base64
import hashlib
import os
import re
import shlex
import shutil
import subprocess
from datetime import datetime

from config.paths import SSH_AUTHORIZED_KEYS
from config.secrets import HA_TUNNEL_IP
from utils.atomic import atomic_write
from utils.client_operation_lock import client_operation_lock
from utils.logger import logger
from utils.service_control import service_is_active

# Маппинг SHA256 отпечатков -> имена ключей (из SERVER-PASSPORT.md)
SSH_KEY_MAP = {
    "SHA256:UxaFCxSulXUszioipn6BmWgxVsclklATdtJET5Xm7jA": {
        "name": "HA_Tunnel",
        "desc": "HA -> VPS туннель (SOCKS5:1080)",
        "emoji": "🏭",
    },
    "SHA256:CfVRabOgO6p0n7pnykUnQhnfHlL+YRSS0G1tHKmg4ro": {
        "name": "PC_Work",
        "desc": "Work ПК (Win11, PowerShell + PuTTY)",
        "emoji": "💼",
    },
    "SHA256:9Zh34ityt6hkjS1APYVs9uFu39xamw40AuLLX2JPDJE": {
        "name": "PC_Home",
        "desc": "Home ПК / ноутбук",
        "emoji": "🏠",
    },
    "SHA256:W1zHG+RTUV0mTBB58UH7MyD0JaoOTusC7vZdWEkRT24": {
        "name": "iphone-termius",
        "desc": "iPhone, приложение Termius",
        "emoji": "📱",
    },
}

# Маппинг IP -> имя устройства (из истории подключений)
SSH_IP_MAP = {
    "203.0.113.11": "PC_Work",
    HA_TUNNEL_IP: "PC_Home / HA",
}


def get_ssh_keys_list():
    """Получает список SSH-ключей с отпечатками и описаниями"""
    try:
        auth_keys = SSH_AUTHORIZED_KEYS
        if not os.path.exists(auth_keys):
            return "❌ Файл authorized_keys не найден"

        # Пустой файл = ключей нет
        if os.path.getsize(auth_keys) == 0:
            return "🔐 *SSH-ключи доступа*\
\
🔑 SSH-ключи не найдены."

        # Получаем отпечатки всех ключей
        result = subprocess.run(
            ["ssh-keygen", "-lf", auth_keys], capture_output=True, text=True, timeout=10
        )
        if result.returncode != 0:
            return f"❌ Ошибка: {result.stderr}"

        full_output = result.stdout

        # Ищем SHA256 отпечатки (устойчиво к переносам строк)
        # Паттерн: SHA256:xxx (43 символа base64) + пробел + комментарий
        matches = re.findall(r"(SHA256:[A-Za-z0-9+/=]{43})\s+(\S+)", full_output)
        if not matches:
            return "🔐 *SSH-ключи доступа*\n\n🔑 SSH-ключи не найдены."

        # Формируем текст
        text = f"🔐 *SSH-ключи ({len(matches)})*\n\n"
        for fingerprint, comment in matches:
            # Определяем тип ключа из контекста вокруг fingerprint
            fp_pos = full_output.find(fingerprint)
            context = (
                full_output[max(0, fp_pos - 200) : fp_pos + 200] if fp_pos >= 0 else ""
            )
            if "ED25519" in context or "ssh-ed25519" in context.lower():
                key_type = "ED25519"
            elif "RSA" in context or "ssh-rsa" in context.lower():
                key_type = "RSA"
            else:
                key_type = "ED25519"

            # Ищем описание в маппинге
            key_info = SSH_KEY_MAP.get(
                fingerprint,
                {"name": comment, "desc": "Неизвестный ключ", "emoji": "🔑"},
            )
            text += (
                f"{key_info['emoji']} *"
                f"{key_info['name'].replace('_', ' ')}* "
                f"({key_info['desc']})\n"
            )
            text += f"🔧 {key_type}\n\n"
        return text
    except Exception as e:
        logger.error(
            "ssh.keys.list.failed | error=%s",
            e,
        )
        return f"❌ Ошибка: {e}"


_SSH_KEY_TYPE_RE = re.compile(r"(?:ssh-|ecdsa-|sk-)[A-Za-z0-9@._+-]+")


def _fingerprint_authorized_key_line(line: str) -> str | None:
    """Return the OpenSSH SHA256 fingerprint for one authorized_keys entry."""
    lexer = shlex.shlex(line, posix=True)
    lexer.whitespace_split = True
    lexer.commenters = ""

    try:
        for key_type in lexer:
            if not _SSH_KEY_TYPE_RE.fullmatch(key_type):
                continue
            key_data = next(lexer)
            key_blob = base64.b64decode(key_data, validate=True)
            digest = base64.b64encode(hashlib.sha256(key_blob).digest()).decode(
                "ascii"
            )
            return f"SHA256:{digest.rstrip('=')}"
    except (ValueError, StopIteration, base64.binascii.Error):
        return None
    return None


@client_operation_lock
def delete_ssh_key(fingerprint: str):
    """Delete exactly one authorized_keys entry selected by its SHA256 fingerprint."""
    if not isinstance(fingerprint, str) or not re.fullmatch(
        r"SHA256:[A-Za-z0-9+/]{43}", fingerprint
    ):
        return False, "Некорректный отпечаток SSH-ключа"

    auth_keys = SSH_AUTHORIZED_KEYS
    try:
        if not auth_keys.is_file():
            return False, "Файл authorized_keys не найден"
        original = auth_keys.read_text(encoding="utf-8")
        lines = original.splitlines(keepends=True)
        matching_indexes = [
            index
            for index, line in enumerate(lines)
            if _fingerprint_authorized_key_line(line) == fingerprint
        ]
        if not matching_indexes:
            return False, f"Ключ {fingerprint} не найден в authorized_keys"
        if len(matching_indexes) > 1:
            return False, (
                "Найдено несколько записей с одинаковым отпечатком. "
                "Файл не изменён — удалите дубликаты вручную."
            )

        backup_path = auth_keys.with_name(
            f"{auth_keys.name}.bak_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}"
        )
        shutil.copy2(auth_keys, backup_path)
        del lines[matching_indexes[0]]
        try:
            atomic_write(auth_keys, "".join(lines))
        except Exception:
            try:
                shutil.copy2(backup_path, auth_keys)
            except Exception:
                logger.critical("ssh.keys.delete.rollback_failed")
            raise

        remaining = sum(
            1
            for line in lines
            if line.strip() and not line.lstrip().startswith("#")
        )
        previous = sum(
            1
            for line in original.splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        )
        return (
            True,
            f"Ключ {fingerprint} удалён\n"
            f"Бэкап: {backup_path}\n"
            f"Записей было: {previous}, стало: {remaining}",
        )
    except Exception as exc:
        logger.exception("ssh.keys.delete.failed | fingerprint=%s", fingerprint)
        return False, f"Ошибка: {exc}"


def get_ssh_history(limit=10):
    """Показывает последние SSH-входы в компактном виде."""
    try:
        result = subprocess.run(
            ["last", "-ai"],
            capture_output=True,
            text=True,
            timeout=10,
        )

        if result.returncode != 0:
            logger.error(
                "ssh.history.command_failed | error=%s",
                result.stderr.strip(),
            )
            return "📜 *SSH-входы*\n❌ Не удалось получить историю SSH"

        entries = []
        seen = set()

        for line in result.stdout.splitlines():
            parts = line.split()

            if len(parts) < 7:
                continue

            if parts[0] in ("wtmp", "reboot", "shutdown"):
                continue

            user = parts[0]
            terminal = parts[1]

            if not (terminal.startswith("pts/") or terminal.startswith("tty")):
                continue

            month = parts[3]
            day = parts[4]
            time_str = parts[5]

            ip = parts[-1]

            if ip in ("0.0.0.0", "::1", "localhost", "-"):
                continue

            date_str = f"{day}.{month}"

            dedup_key = (user, terminal, date_str, time_str, ip)
            if dedup_key in seen:
                continue
            seen.add(dedup_key)

            entries.append(
                {
                    "date": date_str,
                    "time": time_str,
                    "ip": ip,
                    "name": user,
                    "emoji": "🔐",
                }
            )

        if not entries:
            return "📜 *SSH-входы*\n❌ Успешных подключений не найдено"

        # `last` выводит записи от новых к старым.
        entries = entries[:limit]

        logger.info(
            "ssh.history.formatted | entries=%s",
            len(entries),
        )

        text = f"📜 *SSH-входы* · {len(entries)}\n\n"

        for entry in entries:
            text += (
                f"{entry['emoji']} *{entry['name']}* · "
                f"{entry['date']} {entry['time']}\n"
                f"🌐 `{entry['ip']}`\n\n"
            )

        return text.rstrip()

    except Exception as e:
        logger.error(
            "ssh.history.failed | error=%s",
            e,
        )
        return f"❌ Ошибка: {e}"


def get_ssh_status():
    """
    Безопасная диагностика SSH.
    Только чтение.
    """

    NL = chr(10)
    BT = chr(96)

    try:
        # Проверяем правильное имя службы
        service_status = "unknown"

        for unit in ("ssh", "sshd"):
            if service_is_active(unit):
                service_status = "active"
                break

        service_text = "🟢 работает" if service_status == "active" else "🔴 не работает"

        # A failed sshd -T call must not be presented as a valid default config.
        ssh_config = {}
        ssh_config_available = False

        try:
            result = subprocess.run(
                ["sshd", "-T"], capture_output=True, text=True, timeout=5
            )
            if result.returncode == 0:
                for line in result.stdout.splitlines():
                    parts = line.split(None, 1)
                    if len(parts) == 2:
                        ssh_config[parts[0]] = parts[1]
                ssh_config_available = bool(ssh_config)
            else:
                logger.warning(
                    "ssh.status.config_command_failed | returncode=%s",
                    result.returncode,
                )
        except Exception as error:
            logger.warning(
                "ssh.status.config_unavailable | error=%s",
                error,
            )

        port = ssh_config.get("port", "unknown")
        if not port.isdigit():
            port = "unknown"

        password_auth = ssh_config.get("passwordauthentication", "unknown").lower()

        permit_root = ssh_config.get("permitrootlogin", "unknown").lower()

        if password_auth == "yes":
            password_text = "⚠️ разрешён"
        elif password_auth == "no":
            password_text = "✅ отключён"
        else:
            password_text = "❓ неизвестно"

        if permit_root == "without-password":
            root_text = "🔑 только ключи"
        elif permit_root == "no":
            root_text = "🚫 запрещён полностью"
        elif permit_root == "yes":
            root_text = "⚠️ разрешён"
        else:
            root_text = permit_root

        config_status = (
            "прочитана" if ssh_config_available else "не удалось прочитать"
        )

        return (
            f"🔐 *SSH-меню*{NL}"
            f"🖥 Сервис: {BT}{service_text}{BT}{NL}"
            f"⚙️ Конфигурация: {BT}{config_status}{BT}{NL}"
            f"🔌 Порт: {BT}{port}{BT}{NL}{NL}"
            f"🔐 Авторизация по паролю:{NL}"
            f"🔓 Пользователь: {BT}{password_text}{BT}{NL}"
            f"👤 Root вход: {BT}{root_text}{BT}"
        )

    except Exception as e:
        return f"❌ Ошибка SSH статуса: {BT}{e}{BT}"


def get_authorized_keys_path():
    """Возвращает путь к authorized_keys для экспорта"""
    return str(SSH_AUTHORIZED_KEYS)


# Экспорт словарей для использования в zvertbot.py
__all__ = [
    "SSH_IP_MAP",
    "SSH_KEY_MAP",
    "delete_ssh_key",
    "get_authorized_keys_path",
    "get_ssh_history",
    "get_ssh_keys_list",
    "get_ssh_status",
]
