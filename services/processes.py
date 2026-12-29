"""
services/processes.py
Модуль для мониторинга процессов через Telegram-бот.
Функции: топ процессов по CPU/RAM, поиск, завершение.
"""

import os
import select
import signal
import subprocess
from pathlib import Path

from config.paths import PROJECT_ROOT
from utils.logger import logger
from utils.validators import validate_pid


def get_top_processes(sort_by="cpu", limit=10):
    """Получает топ процессов по CPU или RAM (исключая ps aux и grep)"""
    try:
        sort_key = "-%cpu" if sort_by == "cpu" else "-%mem"
        result = subprocess.run(
            ["ps", "aux", f"--sort={sort_key}"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if result.returncode != 0:
            return []
        lines = result.stdout.strip().split("\n")
        processes = []
        # Увеличиваем лимит для компенсации фильтрации
        max_lines = limit + 10
        for line in lines[1 : max_lines + 1]:
            # Исключаем ps aux и grep (артефакты измерения)
            if "ps aux" in line or "ps  aux" in line:
                continue
            if line.strip().startswith("grep"):
                continue

            parts = line.split(None, 10)
            if len(parts) >= 11:
                try:
                    proc = {
                        "user": parts[0],
                        "pid": parts[1],
                        "cpu": float(parts[2]),
                        "mem": float(parts[3]),
                        "vsz": int(parts[4]) // 1024,
                        "rss": int(parts[5]) // 1024,
                        "stat": parts[7],
                        "start": parts[8],
                        "time": parts[9],
                        "command": parts[10][:60],
                    }
                    processes.append(proc)
                    if len(processes) >= limit:
                        break
                except (ValueError, IndexError):
                    continue
        return processes
    except Exception as e:
        logger.error(
            "processes.list.failed | error=%s",
            e,
        )
        return []


def format_processes_text(sort_by="cpu"):
    """Форматирует текст с топ-процессами"""
    try:
        processes = get_top_processes(sort_by=sort_by, limit=10)
        if not processes:
            return "❌ Не удалось получить список процессов"
        sort_text = "🔥 CPU" if sort_by == "cpu" else "💾 RAM"
        text = f"📊 *Топ-10 процессов ({sort_text})*\n"
        for i, proc in enumerate(processes, 1):
            cmd = proc["command"]
            if len(cmd) > 50:
                cmd = cmd[:47] + "..."
            cmd = cmd.replace("_", "\\_").replace("*", "\\*").replace("`", "\\`")
            text += f"*{i}.* `{proc['pid']}` {cmd}\n"
            text += (
                f"   👤 {proc['user']} | 💻 {proc['cpu']}% | "
                f"🧠 {proc['mem']}% | 💿 {proc['rss']}MB\n"
            )

        # Подсчёт общего CPU с учётом количества ядер
        total_cpu = sum(p["cpu"] for p in processes)
        total_mem = sum(p["mem"] for p in processes)
        total_rss = sum(p["rss"] for p in processes)

        # Количество ядер CPU
        cpu_cores = os.cpu_count() or 1

        text += "━━━━━━━━━━━━━━━━━━━━━\n"
        text += "📈 *Итого в топ-10:*\n"
        text += f"💻 CPU: {total_cpu:.1f}% (ядер: {cpu_cores})\n"
        text += f"🧠 RAM: {total_mem:.1f}% ({total_rss} MB)\n"
        return text
    except Exception as e:
        logger.error(
            "processes.format.failed | error=%s",
            e,
        )
        return f"❌ Ошибка: {e}"


PROTECTED_PROCESS_NAMES = {
    "systemd",
    "init",
    "sshd",
    "sshd-session",
    "systemd-journald",
    "systemd-udevd",
    "systemd-logind",
    "dbus-daemon",
    "fail2ban-server",
    "cron",
    "crond",
    "xray",
    "hysteria",
    "caddy",
    "naiveproxy",
    "awg",
    "awg-quick",
}


PROTECTED_SYSTEMD_UNITS = {
    "apache2.service",
    "containerd.service",
    "cron.service",
    "crond.service",
    "dbus.service",
    "docker.service",
    "fail2ban.service",
    "firewalld.service",
    "libvirtd.service",
    "lxc.service",
    "mariadb.service",
    "memcached.service",
    "mongod.service",
    "mysql.service",
    "networkmanager.service",
    "nginx.service",
    "podman.service",
    "postgresql.service",
    "rabbitmq-server.service",
    "redis-server.service",
    "redis.service",
    "ssh.service",
    "sshd.service",
    "systemd-resolved.service",
    "ufw.service",
    "unattended-upgrades.service",
}
PROTECTED_CGROUP_MARKERS = (
    "docker-",
    "libpod-",
    "crio-",
    "kubepods",
    "lxc.payload",
    "machine-qemu",
)


def get_process_cgroup(pid):
    """Return all cgroup paths for a PID, or None when they cannot be read."""
    if not validate_pid(pid):
        return None
    try:
        lines = Path(f"/proc/{int(pid)}/cgroup").read_text(
            encoding="utf-8"
        ).splitlines()
    except (OSError, UnicodeDecodeError):
        return None

    paths = []
    for line in lines:
        fields = line.split(":", 2)
        if len(fields) == 3 and fields[2]:
            paths.append(fields[2])
    return tuple(paths) if paths else None


def _protected_cgroup_component(cgroup_paths):
    """Identify protected systemd services and container cgroups."""
    for cgroup_path in cgroup_paths:
        for component in cgroup_path.split("/"):
            if not component:
                continue
            normalized = component.casefold()
            if normalized in PROTECTED_SYSTEMD_UNITS:
                return component
            if normalized.endswith(".service"):
                unit_base = normalized.split("@", 1)[0] + ".service"
                if unit_base in PROTECTED_SYSTEMD_UNITS:
                    return component
            if normalized in {"docker", "kubepods", "libpod", "machine.slice"}:
                return component
            if normalized.startswith(PROTECTED_CGROUP_MARKERS):
                return component
    return None


def get_process_start_time(pid):
    """Return Linux /proc starttime (field 22) to detect PID reuse."""
    if not validate_pid(pid):
        return None
    try:
        stat_text = Path(f"/proc/{int(pid)}/stat").read_text(encoding="utf-8")
        closing_parenthesis = stat_text.rfind(")")
        if closing_parenthesis < 0:
            return None
        fields = stat_text[closing_parenthesis + 1 :].split()
        if len(fields) <= 19:
            return None
        return fields[19]
    except (OSError, ValueError):
        return None


def get_process_name(pid):
    """Return the process comm name, or None if it cannot be inspected."""
    if not validate_pid(pid):
        return None
    try:
        return Path(f"/proc/{int(pid)}/comm").read_text(
            encoding="utf-8"
        ).strip() or None
    except OSError:
        return None


def kill_process_by_pid(pid, expected_start_time=None):
    """Terminate a process through a pidfd to avoid PID-reuse races."""
    try:
        if not validate_pid(pid):
            return False, "❌ Неверный формат PID"

        process_id = int(pid)
        if process_id <= 1:
            return False, "❌ Защищённый системный PID"

        if process_id in {os.getpid(), os.getppid()}:
            return False, "❌ Нельзя завершить текущий процесс или его родителя"

        pidfd_open = getattr(os, "pidfd_open", None)
        pidfd_send_signal = getattr(signal, "pidfd_send_signal", None)
        if not callable(pidfd_open) or not callable(pidfd_send_signal):
            return (
                False,
                "❌ Безопасное завершение процессов не поддерживается ядром/Python",
            )

        try:
            pidfd = pidfd_open(process_id, 0)
        except ProcessLookupError:
            return False, f"❌ Процесс {process_id} не найден"
        except OSError as error:
            return False, f"❌ Не удалось безопасно открыть процесс: {error}"

        try:
            if expected_start_time is not None:
                current_start_time = get_process_start_time(process_id)
                if current_start_time != str(expected_start_time):
                    return (
                        False,
                        f"❌ PID {process_id} уже принадлежит другому процессу "
                        "или процесс завершился. Повторите выбор PID.",
                    )

            process_name = get_process_name(process_id)
            if process_name is None:
                return False, f"❌ Не удалось прочитать процесс {process_id}"
            command_line = (
                Path(f"/proc/{process_id}/cmdline")
                .read_bytes()
                .replace(b"\x00", b" ")
                .decode("utf-8", errors="replace")
                .strip()
            )
            if process_name.casefold() in PROTECTED_PROCESS_NAMES:
                return False, f"❌ Защищённый системный процесс: {process_name}"

            cgroup_paths = get_process_cgroup(process_id)
            if cgroup_paths is None:
                return (
                    False,
                    (
                        "❌ Не удалось определить принадлежность процесса "
                        "к системной службе"
                    ),
                )
            protected_component = _protected_cgroup_component(cgroup_paths)
            if protected_component is not None:
                return (
                    False,
                    "❌ Защищённая системная служба или контейнер: "
                    f"{protected_component}",
                )

            if (
                str(PROJECT_ROOT) in command_line
                or "zvertbot" in command_line.casefold()
            ):
                return False, "❌ Нельзя завершать процессы самого ZverTBot"

            poller = select.poll()
            poller.register(pidfd, select.POLLIN)

            try:
                pidfd_send_signal(pidfd, signal.SIGTERM)
            except ProcessLookupError:
                return True, f"✅ Процесс {process_id} уже завершился"

            if poller.poll(5000):
                return True, (
                    f"✅ Процесс {process_id} завершён успешно (SIGTERM)\\n"
                    f"📋 `{process_name}`"
                )

            try:
                pidfd_send_signal(pidfd, signal.SIGKILL)
            except ProcessLookupError:
                return True, f"✅ Процесс {process_id} завершился до SIGKILL"

            if poller.poll(1000):
                return True, (
                    f"⚠️ Процесс {process_id} завершён принудительно (SIGKILL)\\n"
                    f"📋 `{process_name}`"
                )
            return False, f"❌ Процесс {process_id} не завершился после SIGKILL"
        finally:
            try:
                os.close(pidfd)
            except OSError:
                pass
    except Exception as error:
        return False, f"❌ Ошибка: {error}"

def search_process_by_name(name):
    """Ищет процессы по имени"""
    try:
        if not name or len(name) < 2:
            return "❌ Введите минимум 2 символа для поиска"
        result = subprocess.run(
            ["pgrep", "-a", "-i", name],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if result.returncode != 0 or not result.stdout.strip():
            return f"🔍 *Поиск:* `{name}`\n❌ Процессы не найдены"
        lines = result.stdout.strip().split("\n")[:10]
        text = f"🔍 *Поиск:* `{name}`\n"
        text += f"📊 Найдено: {len(lines)} процессов\n"
        for line in lines:
            parts = line.split(None, 1)
            if len(parts) == 2:
                pid, cmd = parts
                cmd = cmd[:60].replace("*", "\\*").replace("`", "\\`")
                text += f"`{pid}` {cmd}\n"
        return text
    except Exception as e:
        logger.error(
            "processes.search.failed | error=%s",
            e,
        )
        return f"❌ Ошибка: {e}"
