#!/usr/bin/env python3

import sys
from pathlib import Path

# Если запущено системным Python — перезапускаем через venv проекта
PROJECT_DIR = Path(__file__).resolve().parent.parent
VENV_PYTHON = PROJECT_DIR / ".venv/bin/python"

if sys.executable != str(VENV_PYTHON) and VENV_PYTHON.exists():
    import os

    os.execv(str(VENV_PYTHON), [str(VENV_PYTHON)] + sys.argv)

import json  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import socket  # noqa: E402
import subprocess  # noqa: E402
import time  # noqa: E402
import urllib.request  # noqa: E402
from datetime import datetime, timezone  # noqa: E402

# Добавляем корень проекта для запуска напрямую из scripts/
INSTALL_DIR = Path(__file__).resolve().parent.parent

if str(INSTALL_DIR) not in sys.path:
    sys.path.insert(0, str(INSTALL_DIR))

import unicodedata  # noqa: E402

from config.paths import (  # noqa: E402
    AWG_DEFAULT_CONF,
    HYSTERIA_CERT,
    HYSTERIA_CONF,
    NAIVEPROXY_CONF,
    SSH_AUTHORIZED_KEYS,
    XRAY_CONF,
)
from config.secrets import HA_TUNNEL_IP, SERVER_IP  # noqa: E402
from services.hysteria.certificate_manager import validate_ip_certificate  # noqa: E402
from services.hysteria.config_manager import (  # noqa: E402
    get_hysteria_port,
    load_hysteria_config,
    validate_hysteria_config,
)
from services.naiveproxy.config_manager import load_naive_config  # noqa: E402
from services.naiveproxy.runtime import is_naiveproxy_installed  # noqa: E402
from services.passport_helpers import (  # noqa: E402
    detect_input_policy,
    is_awg_installed,
    is_xray_installed,
    nft_input_port_accept,
    nft_input_port_drop,
    traffic_timer_status,
)
from services.xray.config_manager import load_xray_config  # noqa: E402

# ============================================================
# ZverTBot SERVER PASSPORT CHECK
#
# Диагностическая проверка готовности VPS:
# - файлы и окружение ZverTBot;
# - systemd-сервисы и таймеры;
# - сетевые порты и политика доступа;
# - SSH и системная безопасность;
# - Xray / AmneziaWG / Hysteria 2 / NaiveProxy;
# - HASS data pipeline;
# - конфигурация облачного бэкапа.
#
# Скрипт НЕ является мониторингом.
# За событийный мониторинг VPS отвечает отдельный
# zvertbot-vps-monitor.service.
# ============================================================

OK = 0
WARN = 0
FAIL = 0

GREEN = "\033[92m"
YELLOW = "\033[93m"
RED = "\033[91m"
BLUE = "\033[94m"
CYAN = "\033[96m"
RESET = "\033[0m"
BOLD = "\033[1m"


def run(cmd, timeout=5):
    try:
        result = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=timeout,
            check=False,
        )
        return result.stdout.strip()
    except subprocess.TimeoutExpired:
        return ""
    except OSError:
        return ""


def header(text):
    print()
    print(f"{BLUE}{BOLD}{'═' * 50}{RESET}")
    print(f"{BLUE}{BOLD}{text.center(50)}{RESET}")
    print(f"{BLUE}{BOLD}{'═' * 50}{RESET}")


def section(text):
    print()
    print(f"{CYAN}{BOLD}{text}{RESET}")
    print("─" * 50)


def ok(text):
    global OK
    OK += 1
    print(f"{GREEN}🟢 {text}{RESET}")


def warn(text):
    global WARN
    WARN += 1
    print(f"{YELLOW}🟡 {text}{RESET}")


def fail(text):
    global FAIL
    FAIL += 1
    print(f"{RED}🔴 {text}{RESET}")


def info(text):
    """Информационная строка, не влияющая на итоговый статус."""
    print(f"{BLUE}ℹ️ {text}{RESET}")


def check_file(path):
    path = Path(path)

    if path.is_file():
        ok(f"Файл: {path}")
    elif path.exists():
        fail(f"Путь существует, но это не файл: {path}")
    else:
        fail(f"Файл отсутствует: {path}")


def check_enabled_active_unit(unit, active_label):
    """Проверяет systemd unit на enabled + active."""
    enabled = run(["systemctl", "is-enabled", unit])
    active = run(["systemctl", "is-active", unit])
    width = SERVICE_NAME_WIDTH

    if enabled == "enabled" and active == "active":
        ok(f"{unit:<{width}} ВКЛ + {active_label}")
    elif active == "active":
        warn(f"{unit:<{width}} {active_label}, НЕ ВКЛЮЧЕН")
    elif enabled == "enabled":
        fail(f"{unit:<{width}} ВКЛЮЧЕН, НО НЕ {active_label}")
    else:
        fail(
            f"{unit:<{width}} "
            f"{enabled or 'НЕ ВКЛЮЧЕН'} + "
            f"{active or f'НЕ {active_label}'}"
        )


def discover_awg_interfaces():
    """Возвращает AWG-интерфейсы по native-конфигам AmneziaWG."""
    return sorted(config.stem for config in AWG_DEFAULT_CONF.parent.glob("*.conf"))


def discover_tcp_port(service_name):
    """Возвращает реальный TCP LISTEN-порт systemd-сервиса."""
    # Сначала получаем MainPID именно нужного systemd-сервиса.
    pid_output = run(
        ["systemctl", "show", "-p", "MainPID", "--value", f"{service_name}.service"]
    ).strip()

    if not pid_output.isdigit() or pid_output == "0":
        return None

    pid = pid_output

    # Затем ищем LISTEN-сокет именно этого PID.
    output = run(["ss", "-H", "-ltnp"])

    for line in output.splitlines():
        if f"pid={pid}," not in line and f"pid={pid})" not in line:
            continue

        match = re.search(r":(\d+)\s", line)
        if match:
            return int(match.group(1))

    return None


def discover_udp_ports():
    """Возвращает реальные UDP LISTEN-порты AWG."""
    output = run(["awg", "show", "all", "listen-port"])
    result = []

    for line in output.splitlines():
        parts = line.split()

        if len(parts) != 2 or not parts[1].isdigit():
            continue

        result.append((parts[0], int(parts[1])))

    return result


def discover_sshd_port():
    """Возвращает реальный порт SSH из sshd effective config."""
    output = run(["sshd", "-T"])
    for line in output.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0].lower() == "port":
            try:
                return int(parts[1])
            except ValueError:
                pass

    return None


def discover_docker_subnets():
    """Возвращает реальные IPv4 subnet Docker-сетей."""
    network_ids = run(["docker", "network", "ls", "-q"]).split()

    if not network_ids:
        return []

    output = run(
        [
            "docker",
            "network",
            "inspect",
            *network_ids,
            "--format",
            "{{range .IPAM.Config}}{{.Subnet}}{{end}}",
        ]
    )

    return list(
        dict.fromkeys(subnet.strip() for subnet in output.split() if subnet.strip())
    )


def discover_docker_ports():
    """Возвращает опубликованные TCP-порты Docker-контейнеров."""
    output = run(["docker", "ps", "--format", "{{.Names}}\\t{{.Ports}}"])

    items = []

    for line in output.splitlines():
        if "\t" not in line:
            continue

        name, ports = line.split("\t", 1)

        for match in re.finditer(
            r"(?:0\.0\.0\.0|127\.0\.0\.1|\[::\]|:::):(?P<port>\d+)->",
            ports,
        ):
            items.append((name, int(match.group("port"))))

    return list(dict.fromkeys(items))


def load_xray_passport_config():
    """Читает порты и Reality SNI непосредственно из XRAY_CONF."""
    result = {
        "api_port": None,
        "reality": [],
        "error": None,
    }

    try:
        config = load_xray_config()
    except (OSError, ValueError) as e:
        result["error"] = str(e)
        return result

    for inbound in config.get("inbounds", []):
        port = inbound.get("port")
        tag = inbound.get("tag", "")

        if tag == "api":
            result["api_port"] = port

        for server_name in (
            inbound.get("streamSettings", {})
            .get("realitySettings", {})
            .get("serverNames", [])
        ):
            result["reality"].append(
                {
                    "port": port,
                    "sni": server_name,
                }
            )

    return result


XRAY_PASSPORT = load_xray_passport_config()


header("🐺 ZverTBot SERVER PASSPORT CHECK")
print(f"{BOLD}Дата:{RESET} {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
print(f"{BOLD}Сервер:{RESET} {socket.gethostname()}")
print(f"{BOLD}Установка:{RESET} {INSTALL_DIR}")


section("📦 ПРОЕКТ")
check_file(INSTALL_DIR / "main.py")
check_file(INSTALL_DIR / ".env")
check_file(INSTALL_DIR / ".venv/bin/python")


section("⚙️ SYSTEMD SERVICES")

# Все имена сервисов занимают одинаковую ширину.
SERVICE_NAME_WIDTH = 32

main_services = [
    "stats-http.service",
    "zvertbot-vps-monitor.service",
]

for s in main_services:
    check_enabled_active_unit(s, "РАБОТАЕТ")

# Остальные системные сервисы.
for s in ["fail2ban.service"] + [
    f"awg-quick@{iface}.service" for iface in discover_awg_interfaces()
]:
    active = run(["systemctl", "is-active", s])

    if active == "active":
        ok(f"{s:<{SERVICE_NAME_WIDTH}} РАБОТАЕТ")
    else:
        fail(f"{s:<{SERVICE_NAME_WIDTH}} {active or 'НЕ РАБОТАЕТ'}")

section("⏱ TIMERS")

timers = [
    "vps-stats.timer",
    "geoip-collect.timer",
    "zvertbot-backup.timer",
]

for t in timers:
    check_enabled_active_unit(t, "АКТИВЕН")

if (
    shutil.which("hysteria")
    or is_naiveproxy_installed()
    or NAIVEPROXY_CONF.exists()
):
    check_enabled_active_unit("zvertbot-hysteria-cert-renew.timer", "АКТИВЕН")

# Сборщик статистики нужен, если установлен хотя бы один VPN-протокол.
timer_xray_installed = is_xray_installed(
    shutil.which("xray"),
    XRAY_CONF.exists(),
    bool(run(["systemctl", "cat", "xray.service"])),
)
timer_awg_installed = is_awg_installed(
    shutil.which("awg"),
    discover_awg_interfaces(),
)

traffic_timer_enabled = run(["systemctl", "is-enabled", "xray-traffic.timer"])
traffic_timer_active = run(["systemctl", "is-active", "xray-traffic.timer"])

traffic_status = traffic_timer_status(
    timer_xray_installed,
    timer_awg_installed,
    traffic_timer_enabled == "enabled",
    traffic_timer_active == "active",
    shutil.which("hysteria") is not None,
)

if traffic_status == "skip":
    info("xray-traffic.timer          НЕ ТРЕБУЕТСЯ (VPN-протоколы не установлены)")
elif traffic_status == "ok":
    ok("xray-traffic.timer          ВКЛ + АКТИВЕН")
else:
    warn(
        "xray-traffic.timer          "
        f"{traffic_timer_enabled or 'not-found'} + "
        f"{traffic_timer_active or 'inactive'}"
    )


section("🌐 HTTP ПРОВЕРКИ")
for url, name in [
    ("http://127.0.0.1:8080/vps-status.json", "Stats HTTP"),
]:
    if run(["curl", "-fs", "--max-time", "3", url]):
        ok(f"{name:<25} ДОСТУПЕН")
    else:
        warn(f"{name:<25} НЕДОСТУПЕН")


section("🌍 ПОРТЫ И ПОЛИТИКА ДОСТУПА")

# ============================================================
# ПОРТЫ И ПОЛИТИКА ДОСТУПА
#
# ВАЖНО:
# - один порт = одна итоговая проверка;
# - здесь не печатается сырой вывод ss;
# - отдельные проверки rate-limit / PasswordAuthentication
#   ниже повторно НЕ выполняются.
# ============================================================


def port_listening(port, proto):
    if proto == "TCP":
        return bool(run(["ss", "-H", "-ltn", f"( sport = :{port} )"]))
    return bool(run(["ss", "-H", "-lun", f"( sport = :{port} )"]))


def port_policy_ok(
    port,
    proto,
    policy_type,
    firewall="",
    docker_subnets=None,
    input_policy="UNKNOWN",
):
    """Проверяет firewall-политику для конкретного порта."""
    if docker_subnets is None:
        docker_subnets = []

    port = str(port)
    rules = [line.split() for line in firewall.splitlines() if line.strip()]

    def rule_matches(tokens, proto=None, source=None, target="ACCEPT"):
        if "-A" not in tokens or "-j" not in tokens:
            return False

        try:
            action = tokens[tokens.index("-j") + 1]
        except (ValueError, IndexError):
            return False

        if action != target:
            return False

        if proto:
            try:
                if tokens[tokens.index("-p") + 1] != proto:
                    return False
            except (ValueError, IndexError):
                return False

        try:
            rule_port = tokens[tokens.index("--dport") + 1]
        except (ValueError, IndexError):
            return False

        if rule_port != port:
            return False

        if source is not None:
            try:
                rule_source = tokens[tokens.index("-s") + 1]
            except (ValueError, IndexError):
                return False

            if rule_source != source:
                return False

        return True

    def input_accept(proto):
        explicit_accept = any(
            tokens[1] == "INPUT" and rule_matches(tokens, proto=proto)
            for tokens in rules
            if len(tokens) > 1
        ) or nft_input_port_accept(firewall, proto, port)
        explicit_drop = any(
            tokens[1] == "INPUT"
            and rule_matches(tokens, proto=proto, target="DROP")
            for tokens in rules
            if len(tokens) > 1
        ) or nft_input_port_drop(firewall, proto, port)

        if explicit_drop or input_policy == "MIXED":
            return False
        return explicit_accept or input_policy == "ACCEPT"

    def source_accept(source):
        return any(
            tokens[1] == "INPUT" and rule_matches(tokens, source=source)
            for tokens in rules
            if len(tokens) > 1
        )

    def listening_output():
        if proto == "TCP":
            return run(["ss", "-H", "-ltn", f"( sport = :{port} )"])
        if proto == "UDP":
            return run(["ss", "-H", "-lun", f"( sport = :{port} )"])
        return ""

    if policy_type == "world":
        return input_accept(proto.lower())

    if policy_type == "localhost":
        listening = listening_output()

        has_localhost = f"127.0.0.1:{port}" in listening or f"[::1]:{port}" in listening

        has_public = f"0.0.0.0:{port}" in listening or f"[::]:{port}" in listening

        return has_localhost and not has_public

    if policy_type == "local":
        listening = listening_output()

        if f"127.0.0.1:{port}" in listening or f"[::1]:{port}" in listening:
            return True

        return any(source_accept(subnet) for subnet in docker_subnets)

    if policy_type == "docker":
        allowed_sources = list(docker_subnets)

        if HA_TUNNEL_IP:
            allowed_sources.append(f"{HA_TUNNEL_IP}/32")

        allowed_sources.append("127.0.0.1/32")

        has_allowed = any(source_accept(source) for source in allowed_sources)

        has_drop = any(
            len(tokens) > 1
            and tokens[1] == "DOCKER-USER"
            and rule_matches(tokens, target="DROP")
            for tokens in rules
        )

        return has_allowed and has_drop

    return True


def visual_width(text):
    """Возвращает ширину строки в терминале с учётом Unicode/emoji."""
    width = 0

    for char in str(text):
        if unicodedata.combining(char):
            continue

        east = unicodedata.east_asian_width(char)

        if east in ("W", "F"):
            width += 2
        else:
            width += 1

    return width


def visual_ljust(text, width):
    """Дополняет строку пробелами до заданной визуальной ширины."""
    text = str(text)
    return text + " " * max(0, width - visual_width(text))


def print_port_table(title, ports):
    print()
    print(title)

    # Фиксированные визуальные ширины колонок.
    # Важно: ширина считается с учётом emoji.
    port_w = 16
    service_w = 16
    policy_w = 40
    status_w = 12

    print(
        visual_ljust("ПОРТ/ПРОТОКОЛ", port_w)
        + visual_ljust("   СЕРВИС", service_w)
        + visual_ljust("    ПОЛИТИКА", policy_w)
        + visual_ljust("    СТАТУС", status_w)
    )

    print("─" * port_w + "─" * service_w + "─" * policy_w + "───────")

    rules = run(["iptables-save"])
    nft_rules = run(["nft", "list", "ruleset"])
    firewall = "\n".join(part for part in (rules, nft_rules) if part)
    input_policy = detect_input_policy(rules, nft_rules)
    if title == "🔴 ВНЕШНИЙ ДОСТУП":
        policy_label = {
            "DROP": "INPUT DROP · входящие закрыты по умолчанию",
            "ACCEPT": "INPUT ACCEPT · входящие разрешены по умолчанию",
            "MIXED": "INPUT MIXED · политики input-цепочек различаются",
            "UNKNOWN": "INPUT UNKNOWN · не удалось определить политику",
        }[input_policy]
        print(f"{CYAN}   {policy_label}{RESET}")
    docker_subnets = discover_docker_subnets()
    policy_warnings = []

    for port, proto, service, policy, policy_type in ports:
        listening = port_listening(port, proto)
        policy_ok = listening and port_policy_ok(
            port,
            proto,
            policy_type,
            firewall,
            docker_subnets,
            input_policy,
        )

        if listening and policy_ok:
            status = "ДОСТУПЕН"
            result = ok
        elif listening:
            policy_warnings.append((port, proto, service, policy_type))
            # Несоответствие политики — рекомендация, а не
            # критическая ошибка. Сам сервис при этом доступен.
            status = "ПОЛИТИКА"
            result = warn
        else:
            # Сам порт ожидается, но сервис его не слушает.
            # Это уже фактическая проблема доступности.
            status = "НЕДОСТУПЕН"
            result = fail

        line = (
            visual_ljust(f"{port}/{proto}", port_w)
            + visual_ljust(service, service_w)
            + visual_ljust(policy, policy_w)
            + visual_ljust(status.lstrip(), status_w)
        )

        result(line)

    if policy_warnings:
        world_ports = [
            f"{port}/{proto}"
            for port, proto, _service, policy_type in policy_warnings
            if policy_type == "world"
        ]

        print(f"{YELLOW}💡 РЕКОМЕНДАЦИЯ{RESET}")

        if world_ports:
            if input_policy == "ACCEPT":
                print(
                    f"{YELLOW}   Сейчас INPUT ACCEPT: входящие соединения "
                    f"разрешены по умолчанию.{RESET}"
                )
                print(f"{YELLOW}   Рекомендуется перейти на INPUT DROP.{RESET}")
            elif input_policy == "DROP":
                print(
                    f"{YELLOW}   INPUT DROP активен, но для этих портов "
                    f"не найдено явное разрешение.{RESET}"
                )
            else:
                print(
                    f"{YELLOW}   Не удалось подтвердить безопасную "
                    f"политику INPUT ({input_policy}).{RESET}"
                )
            print(
                f"{YELLOW}   Проверьте разрешения для портов: "
                f"{', '.join(world_ports)}.{RESET}"
            )
        else:
            ports_text = ", ".join(
                f"{p}/{proto}" for p, proto, _s, _t in policy_warnings
            )
            print(
                f"{YELLOW}   Проверьте правила firewall для портов: "
                f"{ports_text}.{RESET}"
            )

    if (
        title == "🔴 ВНЕШНИЙ ДОСТУП"
        and input_policy == "ACCEPT"
        and not policy_warnings
    ):
        required_ports = [
            f"{port}/{proto}"
            for port, proto, _service, _policy, policy_type in ports
            if policy_type == "world"
        ]
        print(f"{YELLOW}💡 РЕКОМЕНДАЦИЯ{RESET}")
        print(
            f"{YELLOW}   INPUT ACCEPT разрешает входящие соединения "
            f"по умолчанию; рекомендуется INPUT DROP.{RESET}"
        )
        if required_ports:
            print(
                f"{YELLOW}   Сохраните явные разрешения для: "
                f"{', '.join(required_ports)}.{RESET}"
            )


# ============================================================
# Динамически обнаруженные сетевые сервисы
# ============================================================

ssh_port = discover_sshd_port()

tcp_services = []

if ssh_port:
    tcp_services.append(
        (
            ssh_port,
            "TCP",
            "sshd",
            "🌐 WORLD · 🔑 SSH KEY · 🛡 Fail2ban",
            "world",
        )
    )

for item in XRAY_PASSPORT["reality"]:
    if item.get("port"):
        tcp_services.append(
            (
                item["port"],
                "TCP",
                "xray",
                f"🌐 WORLD · SNI {item['sni']}",
                "world",
            )
        )

udp_services = [
    (
        port,
        "UDP",
        iface,
        "🌐 WORLD · AmneziaWG",
        "world",
    )
    for iface, port in discover_udp_ports()
]

# Hysteria 2: UDP-порт берём из проверенной конфигурации.
try:
    if HYSTERIA_CONF.is_file():
        hysteria_config = load_hysteria_config()
        hysteria_ready, _ = validate_hysteria_config(hysteria_config)
        if hysteria_ready:
            hysteria_port = get_hysteria_port(hysteria_config)
            if hysteria_port and not any(
                port == hysteria_port and proto == "UDP"
                for port, proto, *_ in udp_services
            ):
                udp_services.append(
                    (
                        hysteria_port,
                        "UDP",
                        "hysteria",
                        "🌐 WORLD · Hysteria 2",
                        "world",
                    )
                )
except Exception:
    pass

print_port_table(
    "🔴 ВНЕШНИЙ ДОСТУП",
    tcp_services + udp_services,
)


# ============================================================
# Локальные сервисы.
# Порты берём из фактических LISTEN.
# ============================================================

local_services = []

for service_name, pattern in (("stats-http", "stats-http"),):
    port = discover_tcp_port(pattern)
    if port:
        local_services.append(
            (
                port,
                "TCP",
                service_name,
                "127.0.0.1",
                "local",
            )
        )

api_port = XRAY_PASSPORT.get("api_port")
if api_port:
    local_services.append(
        (
            api_port,
            "TCP",
            "xray-api",
            "127.0.0.1 ONLY",
            "localhost",
        )
    )

print_port_table(
    "🔵 ЛОКАЛЬНЫЙ ДОСТУП",
    local_services,
)


section("🛡️ БЕЗОПАСНОСТЬ И ДОСТУП (SSH)")
auth_keys = SSH_AUTHORIZED_KEYS

if auth_keys.is_file():
    mode = oct(auth_keys.stat().st_mode)[-3:]

    if mode == "600":
        ok("SSH authorized_keys             права 600")
    else:
        warn(f"SSH authorized_keys             права {mode} (рекомендуется 600)")
else:
    warn("SSH authorized_keys       ФАЙЛ НЕ НАЙДЕН")


ssh_password_auth = run(["sshd", "-T"])

if any(
    line.strip().lower() == "passwordauthentication no"
    for line in ssh_password_auth.splitlines()
):
    ok("SSH PasswordAuthentication OFF")
else:
    warn("SSH PasswordAuthentication НЕ ОТКЛЮЧЕН")


section("🌐 СЕТЬ И ЯДРО")

if "1" in run(["sysctl", "-n", "net.ipv4.ip_forward"]):
    ok("IPv4 forwarding           ВКЛЮЧЕН")
else:
    warn("IPv4 forwarding           ОТКЛЮЧЕН")


# Системный приоритет IPv4/IPv6
gai_conf = Path("/etc/gai.conf")

if gai_conf.exists():
    try:
        gai_config = any(
            line.strip().split() == ["precedence", "::ffff:0:0/96", "100"]
            for line in gai_conf.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        )
    except OSError:
        gai_config = False

    if gai_config:
        ok("IPv4 priority             precedence ::ffff:0:0/96 100")
    else:
        warn("IPv4 priority                   не настроен")
else:
    warn("IPv4 priority             /etc/gai.conf НЕ НАЙДЕН")


conntrack_value = run(["sysctl", "-n", "net.netfilter.nf_conntrack_max"]).strip()

if conntrack_value.isdigit() and int(conntrack_value) >= 262144:
    ok(f"nf_conntrack_max          {conntrack_value}")
else:
    warn(f"nf_conntrack_max          {conntrack_value or 'НЕ ОПРЕДЕЛЁН'} < 262144")


if run(["systemctl", "is-active", "netfilter-persistent"]) == "active":
    ok("netfilter-persistent      РАБОТАЕТ")
else:
    warn("netfilter-persistent      НЕ АКТИВЕН")


section("🗜️ ЛОГИ И ОБНОВЛЕНИЯ")

journald_conf = Path("/etc/systemd/journald.conf")

try:
    journald_config = any(
        line.strip() == "SystemMaxUse=100M"
        for line in journald_conf.read_text(encoding="utf-8").splitlines()
    )
except OSError:
    journald_config = False

if journald_config:
    ok("journald                  SystemMaxUse=100M")
else:
    warn("journald                  SystemMaxUse НЕ НАСТРОЕН")


unattended_conf = Path("/etc/apt/apt.conf.d/50unattended-upgrades")

try:
    unattended_config = any(
        "wireguard" in line.lower() and not line.lstrip().startswith("//")
        for line in unattended_conf.read_text(encoding="utf-8").splitlines()
    )
except OSError:
    unattended_config = False

if unattended_config:
    ok("unattended-upgrades        ЧЁРНЫЙ СПИСОК ВКЛЮЧЕН")


section("💾 БЭКАПЫ В ОБЛАКО")

rclone_conf = Path.home() / ".config" / "rclone" / "rclone.conf"

if rclone_conf.is_file():
    ok("rclone.conf               НАСТРОЕН")
else:
    warn("rclone.conf               НЕ НАЙДЕН — необходимо настроить rclone")

backup_status = run(
    [
        "systemctl",
        "show",
        "zvertbot-backup.service",
        "-p",
        "Result",
        "-p",
        "ExecMainStatus",
        "-p",
        "ExecMainExitTimestamp",
    ]
)

backup_timer = run(
    [
        "systemctl",
        "show",
        "zvertbot-backup.timer",
        "-p",
        "ActiveState",
    ]
)

section("🔐 XRAY")

# Xray является опциональным компонентом.
# Если Xray вообще не установлен, это не ошибка для произвольного VPS.
xray_binary = shutil.which("xray")
xray_unit = run(["systemctl", "cat", "xray.service"])
xray_installed = is_xray_installed(
    xray_binary,
    XRAY_CONF.exists(),
    bool(xray_unit),
)

if not xray_installed:
    info("Xray                      НЕ УСТАНОВЛЕН")
else:
    if XRAY_PASSPORT.get("error"):
        warn(f"Xray passport config: не удалось прочитать ({XRAY_PASSPORT['error']})")
        print(f"{YELLOW}💡 РЕКОМЕНДАЦИЯ{RESET}")
        print(f"{YELLOW}   Проверьте XRAY_CONF и наличие конфигурации Xray.{RESET}")

    if XRAY_CONF.exists():
        xray_binary_path = xray_binary or "/usr/local/bin/xray"
        xray_test = run(
            [
                xray_binary_path,
                "run",
                "-test",
                "-config",
                str(XRAY_CONF),
            ]
        )

        if "Configuration OK." in xray_test:
            ok("Xray configuration         ПРОВЕРЕН")
        else:
            fail("Xray configuration         НЕКОРРЕКТНО")

            error_lines = [
                line.strip() for line in xray_test.splitlines() if line.strip()
            ]
            error_line = error_lines[-1] if error_lines else "неизвестная ошибка"

            print(f"{YELLOW}   Ошибка Xray: {error_line}{RESET}")
            print(f"{YELLOW}💡 РЕКОМЕНДАЦИЯ{RESET}")

            lowered = xray_test.lower()

            if "reality" in lowered and "password" in lowered:
                recommendation = "Проверьте REALITY password в конфигурации Xray."
            elif "reality" in lowered:
                recommendation = "Проверьте параметры REALITY в конфигурации Xray."
            elif "failed to build inbound" in lowered:
                recommendation = "Проверьте параметры inbound в конфигурации Xray."
            else:
                recommendation = "Проверьте конфигурацию Xray и указанную выше ошибку."

            print(f"{YELLOW}   {recommendation}{RESET}")
    else:
        fail(f"Xray configuration         НЕ НАЙДЕН: {XRAY_CONF}")
        print(f"{YELLOW}💡 РЕКОМЕНДАЦИЯ{RESET}")
        print(f"{YELLOW}   Проверьте XRAY_CONF и наличие конфигурации Xray.{RESET}")

    if run(["systemctl", "is-active", "xray.service"]) == "active":
        ok("Xray service               РАБОТАЕТ")
    else:
        fail("Xray service               НЕ АКТИВЕН")
        print(f"{YELLOW}💡 РЕКОМЕНДАЦИЯ{RESET}")

        if XRAY_CONF.exists():
            print(
                f"{YELLOW}   Исправьте конфигурацию Xray, "
                f"затем перезапустите xray.service.{RESET}"
            )
        else:
            print(
                f"{YELLOW}   Проверьте наличие конфигурации Xray "
                f"и затем запустите xray.service.{RESET}"
            )


section("🛡 AMNEZIAWG")

awg_interfaces = discover_awg_interfaces()
awg_binary = shutil.which("awg")
awg_installed = is_awg_installed(awg_binary, awg_interfaces)

if not awg_installed:
    info("AmneziaWG                  НЕ УСТАНОВЛЕН")
else:
    if awg_binary:
        ok("awg binary                 НАЙДЕН")
    else:
        fail("awg binary                 НЕ НАЙДЕН")

    if Path("/sys/module/amneziawg").exists():
        ok("kernel module amneziawg    ЗАГРУЖЕН")
    elif run(["modinfo", "amneziawg"]):
        warn("kernel module amneziawg    НЕ ЗАГРУЖЕН (модуль доступен)")
        print(f"{YELLOW}💡 РЕКОМЕНДАЦИЯ{RESET}")
        print(
            f"{YELLOW}   Загрузите модуль amneziawg "
            f"и проверьте активность AWG-интерфейса.{RESET}"
        )
    else:
        warn("kernel module amneziawg    НЕ НАЙДЕН")
        print(f"{YELLOW}💡 РЕКОМЕНДАЦИЯ{RESET}")
        print(
            f"{YELLOW}   Если AmneziaWG используется, "
            f"установите модуль amneziawg.{RESET}"
        )

    for iface in awg_interfaces:
        if run(["awg", "show", iface]):
            ok(f"{iface} интерфейс АКТИВЕН")
        else:
            fail(f"{iface} интерфейс НЕ АКТИВЕН или не существует")

            service = f"awg-quick@{iface}.service"
            service_state = run(["systemctl", "is-active", service]).strip()

            print(f"{YELLOW}💡 РЕКОМЕНДАЦИЯ{RESET}")

            if service_state != "active":
                print(
                    f"{YELLOW}   {service} не активен "
                    f"(состояние: {service_state or 'unknown'}).{RESET}"
                )
                print(
                    f"{YELLOW}   Проверьте конфигурацию "
                    f"/etc/amnezia/amneziawg/{iface}.conf "
                    f"и журнал systemd.{RESET}"
                )
            else:
                print(
                    f"{YELLOW}   {service} активен, но интерфейс "
                    f"{iface} не обнаружен.{RESET}"
                )
                print(
                    f"{YELLOW}   Проверьте создание интерфейса "
                    f"и конфигурацию AWG.{RESET}"
                )


section("🌊 HYSTERIA 2")

hysteria_binary = shutil.which("hysteria")
hysteria_unit = run(["systemctl", "cat", "hysteria-server.service"])
hysteria_installed = bool(hysteria_binary or hysteria_unit)

if not hysteria_installed:
    info("Hysteria 2                 НЕ УСТАНОВЛЕНА")
else:
    if hysteria_binary:
        ok("Hysteria binary            НАЙДЕН")
    else:
        fail("Hysteria binary            НЕ НАЙДЕН")

    if HYSTERIA_CONF.is_file():
        try:
            hysteria_config = load_hysteria_config()
            ready, problems = validate_hysteria_config(hysteria_config)
            if ready:
                ok(
                    f"Hysteria config            UDP/"
                    f"{get_hysteria_port(hysteria_config)}"
                )
                cert_ok, cert_message = validate_ip_certificate(
                    HYSTERIA_CERT, SERVER_IP or ""
                )
                if cert_ok:
                    ok(f"Hysteria IP certificate    {cert_message}")
                else:
                    fail(f"Hysteria IP certificate    {cert_message}")
            else:
                fail("Hysteria config            НЕКОРРЕКТНА")
                for problem in problems:
                    print(f"{YELLOW}   {problem}{RESET}")
        except Exception as exc:
            fail(f"Hysteria config            ОШИБКА: {exc}")
    else:
        warn(f"Hysteria config            НЕ НАЙДЕН: {HYSTERIA_CONF}")

    hysteria_service_state = run(["systemctl", "is-active", "hysteria-server.service"])
    if hysteria_service_state == "active":
        ok("Hysteria service           РАБОТАЕТ")
    else:
        warn(f"Hysteria service           {hysteria_service_state or 'НЕ АКТИВНА'}")


section("🧭 NAIVEPROXY")

naiveproxy_binary = shutil.which("caddy-naive") or (
    "/usr/local/bin/caddy-naive"
    if Path("/usr/local/bin/caddy-naive").is_file()
    else None
)
naiveproxy_unit = run(["systemctl", "cat", "naiveproxy.service"])
naiveproxy_installed = bool(
    is_naiveproxy_installed() or naiveproxy_unit or NAIVEPROXY_CONF.exists()
)

if not naiveproxy_installed:
    info("NaiveProxy                НЕ УСТАНОВЛЕН")
else:
    if naiveproxy_binary:
        ok("NaiveProxy binary          НАЙДЕН")
    else:
        fail("NaiveProxy binary          НЕ НАЙДЕН")

    if NAIVEPROXY_CONF.is_file():
        try:
            naiveproxy_config = load_naive_config(NAIVEPROXY_CONF)
            ok(
                f"NaiveProxy config          TCP/"
                f"{naiveproxy_config['port']} · "
                f"{len(naiveproxy_config['users'])} пользователей"
            )
        except (OSError, ValueError) as error:
            fail(f"NaiveProxy config          НЕКОРРЕКТНА: {error}")
    else:
        warn(f"NaiveProxy config          НЕ НАЙДЕН: {NAIVEPROXY_CONF}")

    naiveproxy_service_state = run(
        ["systemctl", "is-active", "naiveproxy.service"]
    )
    if naiveproxy_service_state == "active":
        ok("NaiveProxy service         РАБОТАЕТ")
    else:
        warn(
            "NaiveProxy service         "
            f"{naiveproxy_service_state or 'НЕ АКТИВНА'}"
        )


# ============================================================
# КОНВЕЙЕР ДАННЫХ HASS
# ============================================================

section("📡 КОНВЕЙЕР ДАННЫХ HASS")


def check_json_endpoint(url, name):
    try:
        with urllib.request.urlopen(url, timeout=3) as r:
            data = r.read().decode()

        obj = json.loads(data)

        return obj

    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        warn(f"{name:<25} ОШИБКА ДАННЫХ ({e})")
        return None


# ------------------------------------------------------------
# vps-status.json — каноническая публичная статистика HASS
# ------------------------------------------------------------

vps_status = check_json_endpoint(
    "http://127.0.0.1:8080/vps-status.json",
    "vps-status.json",
)

if vps_status is not None and not isinstance(vps_status, dict):
    warn("vps-status.json          НЕКОРРЕКТНЫЙ ФОРМАТ: ожидается JSON-объект")

if isinstance(vps_status, dict):
    required_fields = (
        "server",
        "system",
        "services",
        "backup",
        "fail2ban",
        "connections",
        "awg",
        "xray",
        "updated_at",
    )

    missing_fields = [key for key in required_fields if key not in vps_status]

    if missing_fields:
        warn(
            "vps-status.json          "
            "НЕКОРРЕКТНО: отсутствуют " + ", ".join(missing_fields)
        )
    else:
        ok("vps-status.json          ПРОВЕРЕН")

    awg = vps_status.get("awg")
    awg_clients = awg.get("clients") if isinstance(awg, dict) else None

    if isinstance(awg_clients, list):
        ok(f"AWG клиентов               {len(awg_clients)}")
    else:
        warn("AWG клиентов               ДАННЫЕ НЕКОРРЕКТНЫ")

    hysteria = vps_status.get("hysteria")
    hysteria_clients = hysteria.get("clients") if isinstance(hysteria, dict) else None
    if not isinstance(hysteria_clients, list):
        hysteria_clients = vps_status.get("hysteria_clients")
    if isinstance(hysteria_clients, list):
        ok(f"Hysteria клиентов          {len(hysteria_clients)}")
    else:
        warn("Hysteria клиентов          ДАННЫЕ НЕКОРРЕКТНЫ")

    xray = vps_status.get("xray")
    xray_clients = xray.get("clients") if isinstance(xray, dict) else None

    if isinstance(xray_clients, list):
        ok(f"Xray клиентов              {len(xray_clients)}")
    else:
        warn("Xray клиентов              ДАННЫЕ НЕКОРРЕКТНЫ")

    updated_at = vps_status.get("updated_at")

    if not isinstance(updated_at, str) or not updated_at:
        warn("Статистика свежести       TIMESTAMP ОТСУТСТВУЕТ")
    else:
        try:
            checked_at = datetime.fromisoformat(updated_at)

            if checked_at.tzinfo is None:
                checked_at = checked_at.replace(tzinfo=timezone.utc)

            age = int(
                (
                    datetime.now(timezone.utc) - checked_at.astimezone(timezone.utc)
                ).total_seconds()
            )

            if age < 0:
                warn(f"Статистика свежести       TIMESTAMP ИЗ БУДУЩЕГО ({age}s)")
            elif age <= 300:
                ok(f"Статистика свежести       СВЕЖАЯ ({age}s)")
            else:
                warn(f"Статистика свежести       УСТАРЕЛА ({age}s)")

        except ValueError:
            warn(f"Статистика свежести       НЕКОРРЕКТНЫЙ TIMESTAMP ({updated_at})")


section("📁 ФАЙЛЫ ДАННЫХ HASS")

for name, path in [
    (
        "stats.json",
        INSTALL_DIR / "hass/stats/stats.json",
    ),
    (
        "usage.json",
        INSTALL_DIR / "hass/traffic/usage.json",
    ),
    (
        "geoip.json",
        INSTALL_DIR / "hass/geo/geoip.json",
    ),
]:
    if path.is_file():
        mtime = path.stat().st_mtime
        age = max(0, int(time.time() - mtime))
        modified_at = (
            datetime.fromtimestamp(mtime).astimezone().strftime("%d.%m.%Y %H:%M:%S")
        )

        if age < 3600:
            ok(f"{name:<15} СВЕЖИЙ ({age}s) | изменён: {modified_at}")
        else:
            warn(f"{name:<15} устарел ({age}s) | изменён: {modified_at}")
    else:
        warn(f"{name:<15} отсутствует")


# ============================================================
# RESULT (В САМОМ КОНЦЕ)
# ============================================================

section("📊 РЕЗУЛЬТАТ")

total = OK + WARN + FAIL

print()
print(f"Всего проверок: {total}")
print(f"{GREEN}Успешно: {OK}{RESET}")
print(f"{YELLOW}Предупреждений: {WARN}{RESET}")
print(f"{RED}Ошибок: {FAIL}{RESET}")
print()

if FAIL:
    print("PASSPORT_STATUS: FAIL")
    print(f"{RED}{BOLD}❌ СЕРВЕР НЕ ГОТОВ (Есть критические ошибки){RESET}")
elif WARN:
    print("PASSPORT_STATUS: WARN")
    print(f"{YELLOW}{BOLD}⚠️ СЕРВЕР: ЕСТЬ ПРЕДУПРЕЖДЕНИЯ{RESET}")
else:
    print("PASSPORT_STATUS: READY")
    print(
        f"{GREEN}{BOLD}"
        "✅ СЕРВЕР ГОТОВ К ИСПОЛЬЗОВАНИЮ "
        "(Все проверки пройдены успешно)"
        f"{RESET}"
    )

print()

sys.exit(FAIL)
