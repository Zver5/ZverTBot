"""
services/fail2ban.py
Модуль для работы с Fail2ban через Telegram-бот.
Функции: статус jail, логи банов, разбан IP.
"""

import ipaddress
import os
import re
import subprocess
import tempfile
from pathlib import Path

from config.paths import FAIL2BAN_LOG
from utils.logger import logger
from utils.service_control import service_is_active
from utils.validators import validate_ip


def get_fail2ban_status():
    """Получает статус fail2ban и всех jail"""
    try:
        # Проверяем статус службы
        if not service_is_active("fail2ban"):
            return "❌ Fail2ban не активен"

        # Получаем список jail
        result = subprocess.run(
            ["fail2ban-client", "status"],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            return f"❌ Ошибка: {result.stderr}"

        num_jails = 0
        jail_list = []

        for line in result.stdout.splitlines():
            key, separator, value = line.partition(":")
            if not separator:
                continue

            key = key.lstrip("`|- ").strip()
            value = value.strip()

            if key == "Number of jail":
                try:
                    num_jails = int(value)
                except ValueError:
                    logger.warning(
                        "fail2ban.status.invalid_jail_count | value=%s",
                        value,
                    )

            elif key == "Jail list":
                jail_list = [j.strip() for j in value.split(",") if j.strip()]

        text = "🔒 *Fail2ban Status*\n\n"
        text += "✅ Служба: активна\n"
        text += f"📊 Активных jail: {num_jails}\n\n"

        # Для каждого jail получаем детали
        for jail in jail_list:
            result = subprocess.run(
                ["fail2ban-client", "status", jail],
                capture_output=True,
                text=True,
            )
            if result.returncode == 0:
                current_banned = 0
                total_banned = 0

                for jl in result.stdout.splitlines():
                    key, separator, value = jl.partition(":")
                    if not separator:
                        continue

                    key = key.lstrip("`|- ").strip()
                    value = value.strip()

                    if key == "Currently banned":
                        try:
                            current_banned = int(value)
                        except ValueError:
                            logger.warning(
                                "fail2ban.status.invalid_banned_count | "
                                "field=currently_banned | value=%s",
                                value,
                            )

                    elif key == "Total banned":
                        try:
                            total_banned = int(value)
                        except ValueError:
                            logger.warning(
                                "fail2ban.status.invalid_banned_count | "
                                "field=total_banned | value=%s",
                                value,
                            )

                text += f"🛡 *{jail}*\n"
                text += f"├─ Забанено сейчас: {current_banned}\n"
                text += f"└─ Всего банов: {total_banned}\n\n"

        return text
    except Exception as e:
        logger.error(
            "fail2ban.status.failed | error=%s",
            e,
        )
        return f"❌ Ошибка: {e}"


def get_fail2ban_logs(limit=10):
    """Получает последние реальные события Ban из логов Fail2ban."""
    try:
        result = subprocess.run(
            ["grep", "Ban ", FAIL2BAN_LOG],
            capture_output=True,
            text=True,
        )

        if result.returncode != 0:
            result = subprocess.run(
                ["journalctl", "-u", "fail2ban", "-n", "100", "--no-pager"],
                capture_output=True,
                text=True,
            )
            lines = result.stdout.splitlines()
        else:
            lines = result.stdout.splitlines()

        entries = []

        for line in lines:
            match = re.search(
                r"(?P<date>\d{4}-\d{2}-\d{2})"
                r"[ T]"
                r"(?P<time>\d{2}:\d{2}:\d{2})"
                r"(?:,\d+)?"
                r".*?\[(?P<jail>[^\]]+)\]"
                r"\s+Ban\s+"
                r"(?P<ip>[^\s]+)",
                line,
            )

            if not match:
                continue

            ip = match.group("ip").strip("[](),")

            try:
                ipaddress.ip_address(ip)
            except ValueError:
                logger.debug(
                    "fail2ban.logs.invalid_ip | ip=%s | line=%s",
                    ip,
                    line[:160],
                )
                continue

            entries.append(
                (
                    match.group("date"),
                    match.group("time"),
                    match.group("jail"),
                    ip,
                )
            )

        if not entries:
            return "📜 *Последние баны*\n\n❌ Банов не найдено"

        recent = entries[-limit:]

        text = f"📜 *Последние {len(recent)} банов:*\n\n"

        for i, (date, time, jail, ip) in enumerate(recent, 1):
            text += f"{i}. `{ip}` | {jail} | {date} {time}\n"

        return text
    except Exception as e:
        logger.error(
            "fail2ban.logs.failed | error=%s",
            e,
        )
        return f"❌ Ошибка: {e}"


def unban_ip(ip_address):
    """Разбанивает IP во всех jail."""
    try:
        if not validate_ip(ip_address):
            return False, "❌ Неверный формат IP"

        result = subprocess.run(
            ["fail2ban-client", "status"],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            return False, f"❌ Ошибка: {result.stderr}"

        jail_list = []
        for line in result.stdout.splitlines():
            key, separator, value = line.partition(":")
            if not separator:
                continue

            key = key.lstrip("`|- ").strip()
            if key == "Jail list":
                jail_list = [j.strip() for j in value.split(",") if j.strip()]

        banned_in = []

        for jail in jail_list:
            result = subprocess.run(
                ["fail2ban-client", "get", jail, "banip"],
                capture_output=True,
                text=True,
            )

            if result.returncode != 0:
                logger.warning(
                    "fail2ban.unban.ban_list_failed | jail=%s | error=%s",
                    jail,
                    result.stderr.strip(),
                )
                continue

            banned_ips = set(result.stdout.split())

            if ip_address not in banned_ips:
                continue

            result = subprocess.run(
                ["fail2ban-client", "set", jail, "unbanip", ip_address],
                capture_output=True,
                text=True,
            )

            if result.returncode != 0:
                return False, (
                    f"❌ Ошибка разбана IP {ip_address} "
                    f"в jail {jail}: {result.stderr.strip()}"
                )

            banned_in.append(jail)

        if banned_in:
            jails = ", ".join(banned_in)
            return True, f"✅ IP {ip_address} разбанен в jail: {jails}"

        return True, f"ℹ️ IP {ip_address} уже не заблокирован"

    except Exception as e:
        logger.error(
            "fail2ban.unban.failed | error=%s",
            e,
        )
        return False, f"❌ Ошибка: {e}"


# Dedicated override managed by the bot. Existing active ignoreip entries are
# copied into this file before the first change so the override does not drop them.
FAIL2BAN_ALLOWLIST_CONFIG = Path(
    "/etc/fail2ban/jail.d/99-zvertbot-allowlist.local"
)


def _normalise_allowlist_entry(value):
    """Validate and canonicalise one IP address or network."""
    raw = str(value or "").strip()
    if not raw or any(char.isspace() for char in raw):
        raise ValueError("Укажи один IP-адрес или CIDR без пробелов.")
    try:
        return str(ipaddress.ip_address(raw))
    except ValueError:
        try:
            return str(ipaddress.ip_network(raw, strict=False))
        except ValueError as exc:
            raise ValueError("Некорректный IP-адрес или CIDR.") from exc


def _parse_allowlist_values(value):
    entries = set()
    for token in re.split(r"[\s,]+", str(value or "")):
        token = token.strip("[](){}'\\\",;")
        if not token:
            continue
        try:
            entries.add(_normalise_allowlist_entry(token))
        except ValueError:
            continue
    return entries


def _sort_allowlist(entries):
    def sort_key(value):
        network = ipaddress.ip_network(value, strict=False)
        return network.version, int(network.network_address), network.prefixlen

    return sorted(set(entries), key=sort_key)


def _get_live_allowlist():
    """Read the currently active ignoreip values from all configured jails."""
    status = subprocess.run(
        ["fail2ban-client", "status"],
        capture_output=True,
        text=True,
    )
    if status.returncode != 0:
        raise RuntimeError(
            status.stderr.strip() or "Не удалось получить список jail."
        )
    jails = []
    for line in status.stdout.splitlines():
        key, separator, value = line.partition(":")
        if separator and key.lstrip("`|- ").strip() == "Jail list":
            jails = [item.strip() for item in value.split(",") if item.strip()]
            break
    if not jails:
        raise RuntimeError("Fail2ban не вернул список активных jail.")

    entries = set()
    failed_jails = []
    successful_reads = 0
    for jail in jails:
        result = subprocess.run(
            ["fail2ban-client", "get", jail, "ignoreip"],
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            successful_reads += 1
            entries.update(_parse_allowlist_values(result.stdout))
        else:
            failed_jails.append(jail)
            logger.warning(
                "fail2ban.allowlist.read_jail_failed | jail=%s | error=%s",
                jail,
                result.stderr.strip(),
            )
    if failed_jails or not successful_reads:
        raise RuntimeError(
            "Не удалось безопасно прочитать ignoreip для jail: "
            + ", ".join(failed_jails or jails)
        )
    return entries


def _read_allowlist_file():
    """Read only the dedicated ZverTBot override, not arbitrary jail files."""
    if not FAIL2BAN_ALLOWLIST_CONFIG.is_file():
        return None
    entries = set()
    for line in FAIL2BAN_ALLOWLIST_CONFIG.read_text(encoding="utf-8").splitlines():
        key, separator, value = line.partition("=")
        if separator and key.strip().lower() == "ignoreip":
            entries.update(_parse_allowlist_values(value))
    return entries


def get_fail2ban_allowlist():
    """Return active ignoreip addresses and networks, sorted for display."""
    entries = _read_allowlist_file()
    if entries is None:
        entries = _get_live_allowlist()
    return _sort_allowlist(entries)


def _write_allowlist_and_reload(entries):
    path = FAIL2BAN_ALLOWLIST_CONFIG
    path.parent.mkdir(parents=True, exist_ok=True)
    old_content = path.read_text(encoding="utf-8") if path.exists() else None
    content = (
        "# Managed by ZverTBot. Existing ignoreip values are preserved.\n"
        "[DEFAULT]\n"
        f"ignoreip = {' '.join(_sort_allowlist(entries))}\n"
    )
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=".zvertbot-allowlist-",
            delete=False,
        ) as temp_file:
            temp_file.write(content)
            temp_path = Path(temp_file.name)
        os.chmod(temp_path, 0o644)
        os.replace(temp_path, path)
        try:
            result = subprocess.run(
                ["fail2ban-client", "reload"],
                capture_output=True,
                text=True,
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            error = str(exc)
        else:
            if result.returncode == 0:
                return (
                    True,
                    "✅ Белый список сохранён. Конфигурация Fail2ban перезагружена.",
                )
            error = (
                result.stderr.strip()
                or result.stdout.strip()
                or "неизвестная ошибка"
            )

        if old_content is None:
            path.unlink(missing_ok=True)
        else:
            path.write_text(old_content, encoding="utf-8")
        try:
            subprocess.run(
                ["fail2ban-client", "reload"],
                capture_output=True,
                text=True,
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            logger.error("fail2ban.allowlist.rollback_reload_failed | error=%s", exc)
        return (
            False,
            f"❌ Fail2ban не принял изменение; файл восстановлен. {error}",
        )
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def add_fail2ban_allowlist_entry(value):
    """Persist one validated IP/CIDR in Fail2ban's standard ignoreip option."""
    try:
        entry = _normalise_allowlist_entry(value)
        current = _read_allowlist_file()
        if current is None:
            current = _get_live_allowlist()
        if entry in current:
            return True, f"ℹ️ {entry} уже находится в белом списке."
        current.add(entry)
        return _write_allowlist_and_reload(current)
    except (OSError, ValueError, RuntimeError) as exc:
        logger.error("fail2ban.allowlist.add_failed | error=%s", exc)
        return False, f"❌ Не удалось добавить адрес: {exc}"


def remove_fail2ban_allowlist_entry(value):
    """Remove one exact IP/CIDR entry from the managed ignoreip option."""
    try:
        entry = _normalise_allowlist_entry(value)
        current = _read_allowlist_file()
        if current is None:
            current = _get_live_allowlist()
        if entry not in current:
            return True, f"ℹ️ {entry} не найден в белом списке."
        current.remove(entry)
        return _write_allowlist_and_reload(current)
    except (OSError, ValueError, RuntimeError) as exc:
        logger.error("fail2ban.allowlist.remove_failed | error=%s", exc)
        return False, f"❌ Не удалось удалить адрес: {exc}"
