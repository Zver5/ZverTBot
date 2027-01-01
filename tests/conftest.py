import asyncio
import ipaddress
import os
import shlex
import socket
import subprocess
import tempfile
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import pytest

# Isolate every runtime path before importing application modules. This is
# essential when pytest is run as root on a VPS that hosts another bot.
_TEST_ROOT = Path(tempfile.mkdtemp(prefix="zvertbot-pytest-"))
_TEST_STATE_DIR = _TEST_ROOT / "state"
_TEST_LOG_DIR = _TEST_ROOT / "logs"
_TEST_TMP_DIR = _TEST_ROOT / "tmp"
for _directory in (_TEST_STATE_DIR, _TEST_LOG_DIR, _TEST_TMP_DIR):
    _directory.mkdir(parents=True, exist_ok=True)

# Never inherit credentials or remote monitor endpoints from a developer's
# .env when running the unit/component suite.
for _name, _value in {
    "ZVERTBOT_ENV": "TEST",
    "BOT_TOKEN": "000000000:PYTEST_INVALID_TOKEN",
    "ADMIN_CHAT": "123",
    "ADMIN_CHATS": "123",
    "LLM_API_KEY": "pytest-invalid-key",
    "LLM_API_URL": "https://example.invalid/v1/chat/completions",
    "CHEBURCHECK_API_TOKEN": "",
    "ABUSEIPDB_API_KEY": "",
    "BACKUP_REMOTE": "",
    "BACKUP_ROOT_DIR": "",
    "SERVER_IP": "192.0.2.1",
    "SERVER_FLAG": "TEST",
    "HA_TUNNEL_IP": "",
    "HASS_FLAG": "TEST",
    "HA_MONITOR_URL": "",
    "QNAP_MONITOR_URL": "",
    "LLM_PROVIDER": "",
    "LLM_MODEL": "openai/gpt-oss-120b",
    "LLM_MODELS": "",
}.items():
    os.environ[_name] = _value

for _name, _path in {
    "ZVERTBOT_LOG_DIR": _TEST_LOG_DIR,
    "ZVERTBOT_TMP_DIR": _TEST_TMP_DIR,
    "SSH_HOME": _TEST_ROOT / "ssh",
    "AWG_CONF": _TEST_ROOT / "etc/amnezia/amneziawg/awg0.conf",
    "XRAY_CONF": _TEST_ROOT / "etc/xray/config.json",
    "XRAY_ACCESS_LOG": _TEST_ROOT / "var/log/xray/access.log",
    "NAIVEPROXY_CONF": _TEST_ROOT / "etc/naiveproxy/config.json",
    "NAIVEPROXY_ACCESS_LOG": _TEST_ROOT / "var/log/naiveproxy/access.log",
    "HYSTERIA_CONF": _TEST_ROOT / "etc/hysteria/config.json",
    "HYSTERIA_CERT": _TEST_ROOT / "etc/hysteria/certs/fullchain.pem",
    "HYSTERIA_KEY": _TEST_ROOT / "etc/hysteria/certs/privkey.pem",
    "AWG_USERS_JSON": _TEST_STATE_DIR / "awg_users.json",
    "CLIENT_BINDINGS": _TEST_STATE_DIR / "client_bindings.json",
    "TICKETS_JSON": _TEST_STATE_DIR / "tickets.json",
    "PENDING_BINDINGS": _TEST_STATE_DIR / "pending_bindings.json",
    "BOT_HISTORY": _TEST_STATE_DIR / "bot_history.json",
    "BOT_STATS_FILE": _TEST_STATE_DIR / "bot_stats.json",
    "ZVERTBOT_RCLONE_STATUS_JSON": _TEST_STATE_DIR / "rclone_backup_status.json",
    "CONFIG_BACKUPS_DIR": _TEST_STATE_DIR / "backups",
    "ZVERTBOT_CLIENT_DELETE_JOURNAL": _TEST_STATE_DIR / "client_delete_journal.json",
    "ZVERTBOT_CLIENT_RENAME_JOURNAL": _TEST_STATE_DIR / "client_rename_journal.json",
}.items():
    os.environ[_name] = str(_path)

import data.storage as storage
from handlers.navigation_registry import register_navigation_screens


def _command_parts(args):
    """Normalize subprocess arguments, including shell command strings."""
    if isinstance(args, (str, bytes, os.PathLike)):
        raw = os.fsdecode(args)
        try:
            return shlex.split(raw)
        except ValueError:
            return [raw]
    try:
        return [os.fsdecode(part) for part in args]
    except TypeError:
        return []


def _is_host_mutation(args, *, shell=False):
    """Return True for commands capable of changing host services or networking."""
    parts = _command_parts(args)
    if not parts:
        return False

    executable = Path(parts[0]).name
    argv = parts[1:]
    while executable in {"sudo", "env", "command", "exec", "nohup"} and argv:
        if executable == "sudo":
            # sudo options precede the command; never discard argv[0], which
            # is the command that must be inspected.
            while argv and argv[0].startswith("-"):
                option = argv.pop(0)
                if option in {"-u", "-g", "-h", "-p", "-C", "-T"} and argv:
                    argv.pop(0)
                elif option == "--":
                    break
            if not argv:
                return False
        elif executable == "env":
            while argv and (argv[0].startswith("-") or "=" in argv[0]):
                option = argv.pop(0)
                if option in {"-u", "--unset", "-C", "--chdir"} and argv:
                    argv.pop(0)
            if not argv:
                return False
        else:
            # command, exec and nohup simply forward to their first argument.
            if argv[0] == "--":
                argv.pop(0)
            if not argv:
                return False
        executable = Path(argv[0]).name
        argv = argv[1:]

    # Inspect explicit shell -c payloads as well; the PATH shim alone cannot
    # protect scripts that invoke /usr/bin/systemctl by absolute path.
    if executable in {"sh", "bash", "dash", "zsh"}:
        for index, part in enumerate(argv[:-1]):
            if part == "-c":
                return _is_host_mutation(argv[index + 1], shell=True)
    if shell:
        guarded_names = {
            "systemctl", "service", "rc-service", "init", "awg-quick",
            "wg-quick", "iptables", "iptables-restore", "ip6tables",
            "ip6tables-restore", "nft", "ipset", "tc", "ufw",
            "firewall-cmd", "netplan", "nmcli", "ifconfig", "route",
            "brctl", "kill", "killall", "pkill", "systemd-run", "ip",
            "awg", "wg", "apt-get", "sysctl", "journalctl", "reboot",
            "shutdown", "poweroff", "halt", "mount", "umount",
        }
        for index, part in enumerate(parts):
            if Path(part).name in guarded_names and _is_host_mutation(parts[index:]):
                return True
        return False

    if executable in {"systemctl", "service", "rc-service", "init"}:
        if executable == "systemctl":
            read_only = {
                "status", "is-active", "is-enabled", "show", "cat",
                "list-units", "list-unit-files", "get-default",
                "list-dependencies", "help",
            }
            action = next((arg for arg in argv if not arg.startswith("-")), "")
            return bool(action) and action not in read_only
        if executable in {"service", "rc-service"}:
            return len(argv) > 1 and argv[1] not in {"status", "help"}
        return True

    if executable in {
        "awg-quick", "wg-quick", "iptables", "iptables-restore",
        "ip6tables", "ip6tables-restore", "nft", "ipset", "tc",
        "ufw", "firewall-cmd", "netplan", "nmcli", "ifconfig",
        "route", "brctl", "kill", "killall", "pkill", "systemd-run",
    }:
        return True

    if executable == "ip":
        while argv and argv[0].startswith("-"):
            argv = argv[1:]
        if not argv:
            return False
        operation = argv[0]
        if operation in {"route", "link", "addr", "address", "rule", "neigh"}:
            return len(argv) > 1 and argv[1] in {
                "add", "append", "change", "del", "delete", "replace", "set", "flush",
            }
        if operation in {"netns", "tunnel", "tuntap"}:
            return len(argv) > 1 and argv[1] not in {"list", "show", "help"}
        return False

    if executable == "awg" or executable == "wg":
        return bool(argv) and argv[0] not in {"show", "showconf", "genkey", "pubkey"}
    if executable == "apt-get":
        return bool(argv) and argv[0] in {
            "clean", "autoremove", "remove", "purge", "install", "upgrade",
            "dist-upgrade",
        }
    if executable == "sysctl":
        return "-w" in argv or "--write" in argv
    if executable == "journalctl":
        return any(arg.startswith("--vacuum-") for arg in argv)
    if executable in {"reboot", "shutdown", "poweroff", "halt", "mount", "umount"}:
        return True
    return False


def _is_loopback_address(address):
    if not isinstance(address, tuple) or not address:
        return True
    host = address[0]
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _guard_network_call(original):
    def guarded(address, *args, **kwargs):
        if not _is_loopback_address(address):
            raise RuntimeError(
                f"Blocked outbound network connection during pytest: {address!r}"
            )
        return original(address, *args, **kwargs)
    return guarded


def _guard_socket_connect(original):
    def guarded(sock, address, *args, **kwargs):
        if not _is_loopback_address(address):
            raise RuntimeError(
                f"Blocked outbound socket connection during pytest: {address!r}"
            )
        return original(sock, address, *args, **kwargs)
    return guarded


def _guarded_call(original, *, args_index=0, force_shell=False):
    def guarded(*args, **kwargs):
        command = args[args_index] if len(args) > args_index else kwargs.get("args")
        if _is_host_mutation(
            command, shell=force_shell or bool(kwargs.get("shell", False))
        ):
            raise RuntimeError(
                f"Blocked host service/network mutation during pytest: {command!r}"
            )
        return original(*args, **kwargs)
    return guarded


@pytest.fixture(scope="session", autouse=True)
def isolate_host_side_effects(tmp_path_factory):
    """Prevent pytest from restarting host services or changing host networking."""
    bin_dir = tmp_path_factory.mktemp("zvertbot-test-bin")
    systemctl = bin_dir / "systemctl"
    systemctl.write_text(
        """#!/usr/bin/env bash
case "$1" in
  start|stop|restart|try-restart|reload|reload-or-restart|enable|disable|mask|unmask|\\
  daemon-reload|preset|preset-all|reenable|reset-failed|kill)
    echo "Blocked systemctl mutation during tests: $*" >&2
    exit 97
    ;;
  # The default test host has no optional VPN services installed.
  # Individual tests must model installed/active units explicitly.
  list-unit-files|list-units) exit 0 ;;
  is-active) exit 3 ;;
  is-enabled) exit 1 ;;
  show) exit 1 ;;
  *) exit 1 ;;
esac
""",
        encoding="utf-8",
    )
    systemctl.chmod(0o755)

    original_path = os.environ.get("PATH", "")
    os.environ["PATH"] = f"{bin_dir}{os.pathsep}{original_path}"

    with ExitStack() as stack:
        stack.enter_context(patch(
            "subprocess.run", _guarded_call(subprocess.run)
        ))
        stack.enter_context(patch(
            "subprocess.Popen", _guarded_call(subprocess.Popen)
        ))
        stack.enter_context(patch(
            "subprocess.call", _guarded_call(subprocess.call)
        ))
        stack.enter_context(patch(
            "subprocess.check_call", _guarded_call(subprocess.check_call)
        ))
        stack.enter_context(patch(
            "subprocess.check_output", _guarded_call(subprocess.check_output)
        ))
        stack.enter_context(patch(
            "asyncio.create_subprocess_exec",
            _guarded_call(asyncio.create_subprocess_exec),
        ))
        stack.enter_context(patch(
            "asyncio.create_subprocess_shell",
            _guarded_call(asyncio.create_subprocess_shell, force_shell=True),
        ))
        stack.enter_context(patch(
            "os.system", _guarded_call(os.system, force_shell=True)
        ))
        stack.enter_context(patch(
            "os.popen", _guarded_call(os.popen, force_shell=True)
        ))
        stack.enter_context(patch(
            "socket.create_connection",
            _guard_network_call(socket.create_connection),
        ))
        stack.enter_context(patch.object(
            socket.socket,
            "connect",
            _guard_socket_connect(socket.socket.connect),
        ))
        stack.enter_context(patch.object(
            socket.socket,
            "connect_ex",
            _guard_socket_connect(socket.socket.connect_ex),
        ))
        try:
            yield
        finally:
            os.environ["PATH"] = original_path


# В тестах используем ту же единую startup-регистрацию screens, что и main.py.
register_navigation_screens()


@pytest.fixture(scope="session")
def deploy_archive(tmp_path_factory):
    """Build a fresh deployment archive in a temporary directory."""
    root = Path(__file__).resolve().parent.parent
    output_dir = tmp_path_factory.mktemp("deploy-output")
    build_dir = tmp_path_factory.mktemp("deploy-build")

    env = os.environ.copy()
    env["OUTPUT_DIR"] = str(output_dir)
    env["BUILD_DIR"] = str(build_dir)

    subprocess.run(
        ["bash", str(root / "deploy/build.sh")],
        cwd=root,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    archives = sorted(output_dir.glob("ZverTBot-deploy-*.tar.gz"))
    assert len(archives) == 1, (
        f"Expected exactly one deploy archive, found {len(archives)}"
    )

    return archives[0]


@pytest.fixture(autouse=True)
def isolate_bot_history(tmp_path, monkeypatch):
    original_history_path = Path(storage.BOT_HISTORY)
    test_history_path = tmp_path / "bot_history.json"

    original_load_json = storage._load_json
    original_save_json = storage._save_json

    def isolated_load_json(path, default):
        if Path(path) == original_history_path:
            path = str(test_history_path)
        return original_load_json(path, default)

    def isolated_save_json(path, data):
        if Path(path) == original_history_path:
            path = str(test_history_path)
        return original_save_json(path, data)

    monkeypatch.setattr(storage, "_load_json", isolated_load_json)
    monkeypatch.setattr(storage, "_save_json", isolated_save_json)




@pytest.fixture(autouse=True)
def isolate_client_operation_lock(tmp_path, monkeypatch):
    """Keep every test process away from the production /run/lock inode."""
    import utils.client_operation_lock as lock_module

    lock_file = tmp_path / "client-operation.lock"
    monkeypatch.setattr(lock_module, "LOCK_FILE", lock_file)
    monkeypatch.setenv("ZVERTBOT_TEST_LOCK_FILE", str(lock_file))


@pytest.fixture(autouse=True)
def isolate_client_delete_state(monkeypatch):
    """Изолирует состояние параллельного удаления клиентов между тестами."""
    from handlers.admin import clients

    monkeypatch.setattr(clients, "_DELETE_IN_PROGRESS", set())


@pytest.fixture(autouse=True)
def isolate_management_bot(monkeypatch):
    """Изолирует глобальный bot management от реального Telegram."""
    from unittest.mock import Mock

    from handlers.admin import management

    monkeypatch.setattr(management, "bot", Mock())
