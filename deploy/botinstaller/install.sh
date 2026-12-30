#!/bin/bash

set -e

# ==========================================================
# ZverTBot Universal Installer
# Stage 1: Fresh server installation
# ==========================================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

INSTALL_DIR="/opt/ZverTBot"

ENV_FILE="${INSTALL_DIR}/.env"
SYSTEMD_DIR="/etc/systemd/system"

LOG_FILE="/var/log/zvertbot-installer.log"

# Installer output is written both to the terminal and to a persistent log.
if [ "$EUID" -eq 0 ]; then
    touch "$LOG_FILE"
    chmod 600 "$LOG_FILE"

    exec > >(tee -a "$LOG_FILE") 2>&1

    echo
    echo "============================================================"
    echo " ZverTBot installer run: $(date '+%Y-%m-%d %H:%M:%S %Z')"
    echo " Arguments: $*"
    echo "============================================================"
    echo
fi

installer_exit() {
    local rc=$?

    if [ -n "${TMP_DIR:-}" ] && [ -d "$TMP_DIR" ]; then
        rm -rf -- "$TMP_DIR" || true
        TMP_DIR=""
    fi

    if [ "$rc" -ne 0 ]; then
        echo
        echo -e "${RED}[FAIL]${NC} Installer terminated with exit code ${rc}"
        echo "Log: ${LOG_FILE}"
    else
        echo
        echo "Installer finished successfully: $(date '+%Y-%m-%d %H:%M:%S %Z')"
    fi
}

installer_error() {
    local rc=$?

    echo
    echo -e "${RED}[FAIL]${NC} Unexpected error"
    echo "  Line: ${BASH_LINENO[0]}"
    echo "  Command: ${BASH_COMMAND}"
    echo "  Exit code: ${rc}"
    echo "  Log: ${LOG_FILE}"

    return "$rc"
}

trap installer_exit EXIT
trap installer_error ERR

# ---------- Colors ----------
RED="\033[0;31m"
GREEN="\033[0;32m"
YELLOW="\033[1;33m"
BLUE="\033[0;34m"
CYAN="\033[0;36m"
NC="\033[0m"


info() {
    echo -e "${BLUE}[INFO]${NC} $1"
}

ok() {
    echo -e "${GREEN}[ OK ]${NC} $1"
}

warn() {
    echo -e "${YELLOW}[WARN]${NC} $1"
}

# Protocol installer output is retained in the private log; the terminal shows
# concise progress percentages instead of verbose package/build diagnostics.
PROTOCOL_INSTALL_TOTAL=0
PROTOCOL_INSTALL_DONE=0

protocol_install() {
    local label="$1"
    shift
    PROTOCOL_INSTALL_DONE=$((PROTOCOL_INSTALL_DONE + 1))
    local start_percent=$(((PROTOCOL_INSTALL_DONE - 1) * 100 / PROTOCOL_INSTALL_TOTAL))
    local done_percent=$((PROTOCOL_INSTALL_DONE * 100 / PROTOCOL_INSTALL_TOTAL))
    printf "\r[%3d%%] %s..." "$start_percent" "$label"
    "$@" >> "$LOG_FILE" 2>&1
    printf "\r[%3d%%] %s — готово\n" "$done_percent" "$label"
}

fail() {
    echo -e "${RED}[FAIL]${NC} $1"
    exit 1
}


set_moscow_timezone() {
    if [ "$SET_MOSCOW_TIMEZONE" != true ]; then
        return 0
    fi

    if ! command -v timedatectl >/dev/null 2>&1; then
        fail "timedatectl is not available; cannot set timezone"
    fi

    if ! timedatectl list-timezones | grep -Fxq "Europe/Moscow"; then
        fail "Timezone Europe/Moscow is not available on this system"
    fi

    local current_timezone
    current_timezone="$(timedatectl show -p Timezone --value 2>/dev/null || true)"

    if [ "$current_timezone" = "Europe/Moscow" ]; then
        ok "Timezone is already Europe/Moscow"
        return 0
    fi

    if ! timedatectl set-timezone Europe/Moscow; then
        fail "Failed to set timezone Europe/Moscow"
    fi

    ok "Timezone set to Europe/Moscow"
}


set_root_bashrc_prompt() {
    if [ "$SET_ROOT_BASHRC1" != true ] && [ "$SET_ROOT_BASHRC2" != true ]; then
        return 0
    fi

    local bashrc="/root/.bashrc"
    if [ ! -f "$bashrc" ] || [ -L "$bashrc" ]; then
        fail "Root .bashrc is missing or is not a regular file"
    fi

    local backup="${bashrc}.zvertbot.bak.$(date +%Y%m%d-%H%M%S).$$"
    if ! cp -a "$bashrc" "$backup"; then
        fail "Failed to back up root .bashrc"
    fi

    local tmp
    tmp="$(mktemp /root/.bashrc.zvertbot.XXXXXX)"
    if ! awk '
        $0 == "# >>> ZverTBot managed prompt >>>" { skip=1; next }
        $0 == "# <<< ZverTBot managed prompt <<<" { skip=0; next }
        !skip { print }
    ' "$bashrc" > "$tmp"; then
        rm -f "$tmp"
        fail "Failed to prepare root .bashrc"
    fi

    printf "\n# >>> ZverTBot managed prompt >>>\n" >> "$tmp"

    if [ "$SET_ROOT_BASHRC1" = true ]; then
        cat >> "$tmp" <<'ZVERTBOT_PROMPT'
PS1="\[\e[1;33m\u\e[m@\e[0;32m\h,\e[m\e[0;94m load: `cat /proc/loadavg | awk '{ print $1; }'`\[\e[00m\]] (\[\e[00;35m\]\d - \t\[\e[00m\])\n\w \$ "
ZVERTBOT_PROMPT
    else
        cat >> "$tmp" <<'ZVERTBOT_PROMPT'
PS1='\[\e[0;35m\]\t \[\e[1;37;41m\]\u@\h\[\e[0;36m\] jobs:\j cmd:\! \[\e[0;32m\] $PWD\n\[\e[1;36m\]\$\[\e[00m\] '
ZVERTBOT_PROMPT
    fi

    printf "# <<< ZverTBot managed prompt <<<\n" >> "$tmp"
    chmod --reference="$bashrc" "$tmp"
    chown --reference="$bashrc" "$tmp"
    if ! mv "$tmp" "$bashrc"; then
        rm -f "$tmp"
        fail "Failed to update root .bashrc"
    fi

    ok "Root terminal prompt updated; backup: $backup"
}


INSTALL_XRAY=false
INSTALL_AWG=false
INSTALL_HYSTERIA=false
INSTALL_NAIVEPROXY=false
SET_MOSCOW_TIMEZONE=false
SET_ROOT_BASHRC1=false
SET_ROOT_BASHRC2=false

for arg in "$@"; do
    case "$arg" in
        -all)
            INSTALL_XRAY=true
            INSTALL_AWG=true
            INSTALL_HYSTERIA=true
            INSTALL_NAIVEPROXY=true
            SET_MOSCOW_TIMEZONE=true
            SET_ROOT_BASHRC2=true
            ;;
        -xray)
            INSTALL_XRAY=true
            ;;
        -awg)
            INSTALL_AWG=true
            ;;
        -hysteria)
            INSTALL_HYSTERIA=true
            ;;
        -naiveproxy)
            INSTALL_NAIVEPROXY=true
            ;;
        -tm)
            SET_MOSCOW_TIMEZONE=true
            ;;
        -bashrc1)
            SET_ROOT_BASHRC1=true
            ;;
        -bashrc2)
            SET_ROOT_BASHRC2=true
            ;;
        *)
            fail "Unknown option: $arg"
            ;;
    esac
done

if [ "$SET_ROOT_BASHRC1" = true ] && [ "$SET_ROOT_BASHRC2" = true ]; then
    fail "Use only one of -bashrc1 or -bashrc2"
fi


banner() {
clear
echo -e "${CYAN}"
echo "╔══════════════════════════════════════╗"
echo "║                                      ║"
echo "║        🐺 ZverTBot Installer         ║"
echo "║             Version ${VERSION}            ║"
echo "║                                      ║"
echo "╚══════════════════════════════════════╝"
echo -e "${NC}"
}


check_root() {
    if [ "$EUID" -ne 0 ]; then
        fail "Installer must run as root"
    fi
    ok "Root access"
}


check_os() {

    if [ ! -f /etc/os-release ]; then
        fail "Unknown Linux distribution"
    fi

    . /etc/os-release

    case "$ID" in
        ubuntu)
            ok "$PRETTY_NAME detected"
            ;;
        *)
            fail "Supported only Ubuntu"
            ;;
    esac
}


check_network() {

    info "Checking internet..."

    if curl -s --max-time 5 https://api.telegram.org >/dev/null; then
        ok "Internet connection"
    else
        warn "Telegram API unavailable"
    fi

    if getent hosts google.com >/dev/null; then
        ok "DNS resolution"
    else
        fail "DNS problem"
    fi
}


install_packages() {

    info "Checking package manager lock"

    LOCK_TIMEOUT=180
    LOCK_STARTED=$(date +%s)
    LOCK_LAST_REPORT=-30

    while true; do
        LOCK_PIDS=""

        for lock_file in /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock; do
            if [ -e "$lock_file" ]; then
                PIDS=$(fuser "$lock_file" 2>/dev/null || true)
                if [ -n "$PIDS" ]; then
                    LOCK_PIDS="$LOCK_PIDS $PIDS"
                fi
            fi
        done

        LOCK_PIDS=$(printf '%s\n' "$LOCK_PIDS" | xargs -r -n1 | sort -nu | xargs || true)

        if [ -z "$LOCK_PIDS" ]; then
            break
        fi

        NOW=$(date +%s)
        ELAPSED=$((NOW - LOCK_STARTED))

        if [ "$((ELAPSED - LOCK_LAST_REPORT))" -ge 30 ]; then
            LOCK_LAST_REPORT=$ELAPSED

            LOCK_DETAILS=""
            for pid in $LOCK_PIDS; do
                if [ -r "/proc/$pid/comm" ]; then
                    NAME=$(cat "/proc/$pid/comm")
                    LOCK_DETAILS="${LOCK_DETAILS} ${NAME} (PID ${pid});"
                fi
            done

            info "Package manager is busy:${LOCK_DETAILS}"
            info "Waiting for package manager... elapsed: ${ELAPSED}s"
        fi

        if [ "$ELAPSED" -ge "$LOCK_TIMEOUT" ]; then
            echo
            fail "Package manager lock is still held after ${LOCK_TIMEOUT}s"

            echo
            echo "Processes holding the package manager lock:"
            for pid in $LOCK_PIDS; do
                ps -p "$pid" -o pid,ppid,etime,%cpu,%mem,stat,cmd --no-headers 2>/dev/null || true
            done

            echo
            echo "Check package manager state with:"
            echo "  ps aux | grep -E 'apt|dpkg|unattended' | grep -v grep"
            echo "  sudo fuser -v /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock"
            echo
            echo "Wait for automatic updates to finish, then run the installer again."
            return 1
        fi

        sleep 5
    done

    info "Package manager lock released"

    info "Checking package manager state"

    DPKG_AUDIT=$(dpkg --audit 2>&1 || true)
    if [ -n "$DPKG_AUDIT" ]; then
        echo "$DPKG_AUDIT"
        fail "dpkg has unfinished package operations"
    fi

    APT_CHECK_LOG=$(mktemp)
    if ! apt-get check >"$APT_CHECK_LOG" 2>&1; then
        cat "$APT_CHECK_LOG"
        rm -f "$APT_CHECK_LOG"
        fail "Package manager has broken dependencies"
    fi
    rm -f "$APT_CHECK_LOG"

    info "Updating package list"

    APT_UPDATE_LOG=$(mktemp)
    if ! apt-get update -y >"$APT_UPDATE_LOG" 2>&1; then
        cat "$APT_UPDATE_LOG"
        rm -f "$APT_UPDATE_LOG"
        fail "Failed to update package list"
    fi

    if grep -qE '(^|[[:space:]])(Err:|Failed to fetch)' "$APT_UPDATE_LOG"; then
        cat "$APT_UPDATE_LOG"
        rm -f "$APT_UPDATE_LOG"
        fail "Failed to update package list"
    fi

    rm -f "$APT_UPDATE_LOG"

    PACKAGE_FILE="${INSTALL_DIR}/deploy/botinstaller/packages.txt"


    if [ ! -f "$PACKAGE_FILE" ]; then
        fail "packages.txt not found"
    fi


    PACKAGES=$(grep -vE '^\s*#|^\s*$' "$PACKAGE_FILE")


    info "Installing system packages"

    APT_INSTALL_LOG=$(mktemp)

    if ! DEBIAN_FRONTEND=noninteractive apt-get install -y $PACKAGES >"$APT_INSTALL_LOG" 2>&1; then
        cat "$APT_INSTALL_LOG" >>"$LOG_FILE"
        rm -f "$APT_INSTALL_LOG"
        fail "Failed to install system packages"
    fi

    cat "$APT_INSTALL_LOG" >>"$LOG_FILE"
    rm -f "$APT_INSTALL_LOG"
    ok "System packages installed"

    info "Validating package manager state"

    DPKG_AUDIT=$(dpkg --audit 2>&1 || true)
    if [ -n "$DPKG_AUDIT" ]; then
        echo "$DPKG_AUDIT"
        fail "dpkg has unfinished package operations after package installation"
    fi

    APT_CHECK_LOG=$(mktemp)
    if ! apt-get check >"$APT_CHECK_LOG" 2>&1; then
        cat "$APT_CHECK_LOG"
        rm -f "$APT_CHECK_LOG"
        fail "Package manager has broken dependencies after package installation"
    fi
    rm -f "$APT_CHECK_LOG"

    ok "System packages installed"

}






prepare_install_dir() {

    mkdir -p "$INSTALL_DIR"

    cd "$INSTALL_DIR"

}


extract_archive() {

    ARCHIVE=$(find "$SCRIPT_DIR" -maxdepth 1 -type f -name "ZverTBot-deploy-*.tar.gz" | head -1)

    if [ -z "$ARCHIVE" ] || [ ! -f "$ARCHIVE" ]; then
        fail "Deploy archive not found рядом с install.sh"
    fi

    info "Extracting ZverTBot archive"

    TMP_DIR="$(mktemp -d /tmp/zvertbot-install.XXXXXX)"

    tar -xzf "$ARCHIVE" \
        -C "$TMP_DIR"

    EXTRACTED_DIR="$TMP_DIR/ZverTBot"

    if [ ! -d "$EXTRACTED_DIR" ]; then
        fail "Extracted archive directory not found"
    fi

    # Reject incomplete or tampered packages before copying files or changing
    # the target system. New installers must never fall back to unhashed deps.
    RUNTIME_LOCK="$EXTRACTED_DIR/requirements.lock"
    if [ ! -f "$RUNTIME_LOCK" ] || [ -L "$RUNTIME_LOCK" ] || [ ! -s "$RUNTIME_LOCK" ]; then
        fail "Deploy archive must contain a non-empty regular requirements.lock"
    fi

    rsync -a \
        "$EXTRACTED_DIR/" \
        "$INSTALL_DIR/"

    rm -rf -- "$TMP_DIR"
    TMP_DIR=""

    cd "$INSTALL_DIR"

    VERSION="$(
        sed -n 's/^\s*BOT_VERSION\s*=\s*"\([^"]*\)"\s*$/\1/p' \
            "$INSTALL_DIR/config/config.py" | head -1
    )"

    if ! printf '%s' "$VERSION" | grep -qE '^[0-9]+\.[0-9]+\.[0-9]+(-beta\.[0-9]+)?$'; then
        fail "Invalid or missing BOT_VERSION in config/config.py"
    fi

    ok "Project version: $VERSION"
    ok "Archive installed"

}


install_unattended_upgrades() {
    info "Configuring unattended-upgrades"

    if ! dpkg-query -W -f='${Status}' unattended-upgrades 2>/dev/null | grep -q "install ok installed"; then
        DEBIAN_FRONTEND=noninteractive apt-get install -y unattended-upgrades
    fi

    cat > /etc/apt/apt.conf.d/20auto-upgrades <<'EOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
EOF

    cat > /etc/apt/apt.conf.d/52-zvertbot-unattended-upgrades <<'EOF'
// ZverTBot unattended security updates

Unattended-Upgrade::Allowed-Origins {
    "${distro_id}:${distro_codename}-security";
    "${distro_id}ESMApps:${distro_codename}-apps-security";
    "${distro_id}ESM:${distro_codename}-infra-security";
};

Unattended-Upgrade::Package-Blacklist {
    "xray-core";
    "wireguard";
    "wireguard-tools";
    "iptables";
    "netfilter-persistent";
};

Unattended-Upgrade::Automatic-Reboot "false";
EOF

    info "Validating unattended-upgrade configuration"

    if ! grep -q '^APT::Periodic::Update-Package-Lists "1";$' \
        /etc/apt/apt.conf.d/20auto-upgrades ||
       ! grep -q '^APT::Periodic::Unattended-Upgrade "1";$' \
        /etc/apt/apt.conf.d/20auto-upgrades; then
        fail "Invalid APT periodic update configuration"
    fi

    UPGRADE_CONFIG="/etc/apt/apt.conf.d/52-zvertbot-unattended-upgrades"

    for origin in \
        '${distro_id}:${distro_codename}-security' \
        '${distro_id}ESMApps:${distro_codename}-apps-security' \
        '${distro_id}ESM:${distro_codename}-infra-security'
    do
        if ! grep -Fq "\"$origin\";" "$UPGRADE_CONFIG"; then
            fail "Missing unattended-upgrade origin: $origin"
        fi
    done

    for package in xray-core wireguard wireguard-tools iptables netfilter-persistent
    do
        if ! grep -Fq "\"$package\";" "$UPGRADE_CONFIG"; then
            fail "Missing unattended-upgrade blacklist entry: $package"
        fi
    done

    if ! grep -q '^Unattended-Upgrade::Automatic-Reboot "false";$' \
        "$UPGRADE_CONFIG"; then
        fail "Invalid unattended-upgrade reboot configuration"
    fi

    ok "Unattended security updates configured"
}

install_xray() {

    if command -v xray >/dev/null 2>&1; then
        ok "Xray already installed"
    else
        info "Installing Xray"

        bash -c "$(curl -L https://github.com/XTLS/Xray-install/raw/main/install-release.sh)" @ install

        if ! command -v xray >/dev/null 2>&1; then
            fail "Xray installation failed"
        fi

        ok "Xray installed"
    fi

    XRAY_DEFAULT_CONF="/usr/local/etc/xray/config.json"
    XRAY_EXAMPLE="${INSTALL_DIR}/deploy/botinstaller/examples/xray.config.example.json"

    XRAY_CONFIG_CREATED=false

    if [ ! -f "$XRAY_DEFAULT_CONF" ] && [ -f "$XRAY_EXAMPLE" ]; then
        mkdir -p "$(dirname "$XRAY_DEFAULT_CONF")"
        install -m 644 "$XRAY_EXAMPLE" "$XRAY_DEFAULT_CONF"
        XRAY_CONFIG_CREATED=true
        ok "Xray example config installed: $XRAY_DEFAULT_CONF"
    elif [ "$(tr -d '[:space:]' < "$XRAY_DEFAULT_CONF")" = "{}" ] && [ -f "$XRAY_EXAMPLE" ]; then
        install -m 644 "$XRAY_EXAMPLE" "$XRAY_DEFAULT_CONF"
        XRAY_CONFIG_CREATED=true
        ok "Empty Xray config replaced with example: $XRAY_DEFAULT_CONF"
    fi

    if [ "$XRAY_CONFIG_CREATED" = true ]; then
        if ! python3 - "$XRAY_DEFAULT_CONF" <<'PYXRAY'
import json
import os
import socket
import stat
import sys
import tempfile
from pathlib import Path

path = Path(sys.argv[1])
config = json.loads(path.read_text(encoding="utf-8"))
inbounds = config.get("inbounds")

if not isinstance(inbounds, list):
    raise SystemExit("Invalid Xray template: inbounds must be a list")

vless = [
    item for item in inbounds
    if isinstance(item, dict) and item.get("protocol") == "vless"
]
ports = [item.get("port") for item in vless]

if len(vless) != 2 or set(ports) != {443, 2096}:
    raise SystemExit("Invalid Xray installer template: expected ports 443 and 2096")

for _ in range(10):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("0.0.0.0", 0))
        selected_port = sock.getsockname()[1]
    if selected_port != 443:
        break
else:
    raise SystemExit("Could not allocate a non-443 Xray port")

for inbound in vless:
    if inbound["port"] == 2096:
        inbound["port"] = selected_port

mode = stat.S_IMODE(path.stat().st_mode)
fd, temporary = tempfile.mkstemp(prefix=".xray-config-", dir=path.parent)

try:
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(config, stream, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.chmod(temporary, mode)
    os.replace(temporary, path)
except Exception:
    try:
        os.unlink(temporary)
    except FileNotFoundError:
        pass
    raise

print(f"Xray Reality port selected: {selected_port}")
PYXRAY
        then
            fail "Could not assign a dynamic port to the new Xray config"
        fi
    fi

    if ! id xray >/dev/null 2>&1; then
        fail "Xray service user xray does not exist"
    fi

    XRAY_LOG_DIR="/var/log/xray"
    XRAY_ACCESS_LOG="${XRAY_LOG_DIR}/access.log"
    XRAY_LOG_DROPIN_DIR="/etc/systemd/system/xray.service.d"
    XRAY_LOG_DROPIN="${XRAY_LOG_DROPIN_DIR}/98-zvertbot-logs.conf"

    if [ -L "$XRAY_LOG_DIR" ]; then
        fail "Xray log directory must not be a symlink"
    fi

    install -d -o xray -g xray -m 0700 "$XRAY_LOG_DIR"

    if [ -L "$XRAY_ACCESS_LOG" ]; then
        fail "Xray access log must not be a symlink"
    elif [ -e "$XRAY_ACCESS_LOG" ]; then
        if [ ! -f "$XRAY_ACCESS_LOG" ]; then
            fail "Xray access log is not a regular file"
        fi
        chown xray:xray "$XRAY_ACCESS_LOG"
        chmod 600 "$XRAY_ACCESS_LOG"
    fi

    if [ ! -e "$XRAY_ACCESS_LOG" ]; then
        install -o xray -g xray -m 0600 /dev/null "$XRAY_ACCESS_LOG"
    fi

    mkdir -p "$XRAY_LOG_DROPIN_DIR"

    XRAY_RESTART_REQUIRED=false

    if [ ! -f "$XRAY_LOG_DROPIN" ] || ! grep -qxF 'LogsDirectory=xray' "$XRAY_LOG_DROPIN" || ! grep -qxF 'LogsDirectoryMode=0700' "$XRAY_LOG_DROPIN"; then
        cat > "$XRAY_LOG_DROPIN" <<'EOF'
[Service]
LogsDirectory=xray
LogsDirectoryMode=0700
EOF
        XRAY_RESTART_REQUIRED=true
    fi

    XRAY_DROPIN_DIR="/etc/systemd/system/xray.service.d"
    XRAY_DROPIN="${XRAY_DROPIN_DIR}/99-zvertbot-nofile.conf"

    if [ ! -f "$XRAY_DROPIN" ] || ! grep -qxF 'LimitNOFILE=65535' "$XRAY_DROPIN"; then
        cat > "$XRAY_DROPIN" <<'EOF'
[Service]
LimitNOFILE=65535
EOF
        XRAY_RESTART_REQUIRED=true
    fi

    if [ "$XRAY_RESTART_REQUIRED" = true ]; then
        systemctl daemon-reload
    fi

    if [ "$(systemctl show xray.service -p LimitNOFILE --value 2>/dev/null)" = "65535" ]; then
        ok "Xray LimitNOFILE=65535"
    else
        warn "Xray LimitNOFILE could not be verified"
    fi

    XRAY_LOG_DIR_STATE="$(stat -c '%U:%G:%a' /var/log/xray 2>/dev/null || true)"
    if [ "$XRAY_LOG_DIR_STATE" = "xray:xray:700" ]; then
        ok "Xray log directory permissions: $XRAY_LOG_DIR_STATE"
    else
        warn "Xray log directory permissions: expected xray:xray:700, got ${XRAY_LOG_DIR_STATE:-<empty>}"
    fi

    if [ -f /var/log/xray/access.log ]; then
        XRAY_ACCESS_LOG_STATE="$(stat -c '%U:%G:%a' /var/log/xray/access.log 2>/dev/null || true)"
        if [ "$XRAY_ACCESS_LOG_STATE" = "xray:xray:600" ]; then
            ok "Xray access log permissions: $XRAY_ACCESS_LOG_STATE"
        else
            warn "Xray access log permissions: expected xray:xray:600, got ${XRAY_ACCESS_LOG_STATE:-<empty>}"
        fi
    fi
}


install_rclone() {

    if command -v rclone >/dev/null 2>&1; then
        if rclone version >/dev/null 2>&1; then
            RCLONE_VERSION=$(rclone version 2>/dev/null | awk 'NR==1 {print $2}')

            if [ -n "$RCLONE_VERSION" ]; then
                ok "rclone already installed: $RCLONE_VERSION"
            else
                ok "rclone already installed"
            fi
            return
        fi

        warn "rclone binary exists but is not working; reinstalling"
    else
        info "Installing rclone"
    fi

    if ! curl -fsSL https://rclone.org/install.sh | bash >/dev/null; then
        fail "rclone installation failed"
    fi

    if ! command -v rclone >/dev/null 2>&1 || ! rclone version >/dev/null 2>&1; then
        fail "rclone installation failed: binary is unavailable"
    fi

    RCLONE_VERSION=$(rclone version 2>/dev/null | awk 'NR==1 {print $2}')

    if [ -n "$RCLONE_VERSION" ]; then
        ok "rclone installed: $RCLONE_VERSION"
    else
        ok "rclone installed"
    fi
}


install_naiveproxy() {
    info "Building NaiveProxy Caddy runtime"

    local installer_script="${INSTALL_DIR}/deploy/botinstaller/install-naiveproxy.sh"
    if [ ! -f "$installer_script" ]; then
        fail "NaiveProxy installer script not found: $installer_script"
    fi

    if ! bash "$installer_script"; then
        fail "NaiveProxy runtime installation failed"
    fi

    ok "NaiveProxy runtime installed"
}


install_hysteria() {
    info "Installing Hysteria 2"

    local machine arch binary_url temp_binary
    machine="$(uname -m)"
    case "$machine" in
        x86_64|amd64) arch="amd64" ;;
        aarch64|arm64) arch="arm64" ;;
        armv7l|armv7) arch="arm" ;;
        i386|i686) arch="386" ;;
        *) fail "Unsupported Hysteria architecture: $machine" ;;
    esac

    binary_url="https://download.hysteria.network/app/latest/hysteria-linux-${arch}"
    temp_binary="$(mktemp /tmp/hysteria.XXXXXX)"
    if ! curl -fL --retry 3 --connect-timeout 15 --max-time 180 \
        "$binary_url" -o "$temp_binary"; then
        rm -f "$temp_binary"
        fail "Hysteria 2 binary download failed"
    fi
    chmod 0755 "$temp_binary"
    if ! "$temp_binary" version >/dev/null 2>&1; then
        rm -f "$temp_binary"
        fail "Downloaded Hysteria binary failed its version check"
    fi
    install -o root -g root -m 0755 "$temp_binary" /usr/local/bin/hysteria
    rm -f "$temp_binary"
    ok "Hysteria 2 binary installed: $(/usr/local/bin/hysteria version 2>&1 | head -1)"

    if ! getent group hysteria >/dev/null 2>&1; then
        groupadd --system hysteria
    fi
    if ! id hysteria >/dev/null 2>&1; then
        useradd --system --gid hysteria --home-dir /var/lib/hysteria \
            --shell /usr/sbin/nologin hysteria
    fi
    install -d -o root -g hysteria -m 0750 /etc/hysteria /etc/hysteria/certs
    install -d -o hysteria -g hysteria -m 0750 /var/lib/hysteria

    info "Installing Certbot 5.4+ in an isolated virtual environment"
    if [ ! -x /opt/zvertbot-certbot/bin/certbot ]; then
        python3 -m venv /opt/zvertbot-certbot
    fi
    if ! /opt/zvertbot-certbot/bin/pip install --upgrade 'certbot>=5.4'; then
        fail "Certbot 5.4+ installation failed"
    fi
    CERTBOT_VERSION="$(/opt/zvertbot-certbot/bin/certbot --version 2>/dev/null | awk '{print $2}')"
    if [ -z "$CERTBOT_VERSION" ] || [ "$(printf '%s\n' 5.4 "$CERTBOT_VERSION" | sort -V | head -1)" != "5.4" ]; then
        fail "Certbot version 5.4 or newer is required for IP certificates (found: ${CERTBOT_VERSION:-unknown})"
    fi
    ok "Hysteria 2 and Certbot runtime installed"
}


install_awg() {

    if command -v awg >/dev/null 2>&1; then
        ok "AmneziaWG already installed"
    else
        info "Installing AmneziaWG from PPA"

        DEBIAN_FRONTEND=noninteractive apt-get install -y software-properties-common >/dev/null

        add-apt-repository ppa:amnezia/ppa -y
        apt-get update -y >/dev/null
        DEBIAN_FRONTEND=noninteractive apt-get install -y amneziawg-dkms amneziawg-tools >/dev/null

        if ! command -v awg >/dev/null 2>&1; then
            fail "AmneziaWG installation failed"
        fi

        ok "AmneziaWG installed"
    fi

    AWG_DEFAULT_CONF="/etc/amnezia/amneziawg/awg0.conf"
    AWG_EXAMPLE="${INSTALL_DIR}/deploy/botinstaller/examples/awg0.conf.example"

    if [ ! -f "$AWG_DEFAULT_CONF" ] && [ -f "$AWG_EXAMPLE" ]; then
        mkdir -p "$(dirname "$AWG_DEFAULT_CONF")"
        install -m 600 "$AWG_EXAMPLE" "$AWG_DEFAULT_CONF"
        ok "AWG example config installed: $AWG_DEFAULT_CONF"
    fi
}


detect_service_config_paths() {

    # --------------------------------------------------------
    # Xray:
    # путь берём непосредственно из systemd ExecStart.
    # --------------------------------------------------------

    XRAY_CONF=""

    if command -v systemctl >/dev/null 2>&1; then
        XRAY_EXECSTART=$(systemctl cat xray.service 2>/dev/null \
            | grep -E '^[[:space:]]*ExecStart=.*xray.*run.*-config[[:space:]]+' \
            | tail -1 || true)

        if [[ "$XRAY_EXECSTART" =~ -config[[:space:]]+([^[:space:]]+) ]]; then
            XRAY_CANDIDATE="${BASH_REMATCH[1]}"

            if [ -f "$XRAY_CANDIDATE" ]; then
                XRAY_CONF="$XRAY_CANDIDATE"
                ok "Xray config detected: $XRAY_CONF"
            else
                warn "Xray config path detected but file not found: $XRAY_CANDIDATE"
            fi
        fi
    fi

    if [ -z "$XRAY_CONF" ]; then
        XRAY_DEFAULT_CONF="/usr/local/etc/xray/config.json"

        if [ -f "$XRAY_DEFAULT_CONF" ]; then
            XRAY_CONF="$XRAY_DEFAULT_CONF"
            ok "Xray config path: $XRAY_CONF"
        else
            XRAY_CONF="$XRAY_DEFAULT_CONF"
            info "Xray config not found yet, using default path: $XRAY_CONF"
        fi
    fi


    # --------------------------------------------------------
    # AWG:
    # ищем экземпляр awg-quick@<interface>.service.
    # Для найденного интерфейса используем только native
    # /etc/amnezia/amneziawg/<interface>.conf.
    # --------------------------------------------------------

    AWG_CONF=""

    if command -v systemctl >/dev/null 2>&1; then
        AWG_UNITS=$(systemctl list-units --all --no-legend \
            'awg-quick@*.service' 2>/dev/null \
            | awk '{print $1}' || true)

        for AWG_UNIT in $AWG_UNITS; do
            if [[ "$AWG_UNIT" =~ ^awg-quick@(.+)\.service$ ]]; then
                AWG_INTERFACE="${BASH_REMATCH[1]}"

                AWG_CANDIDATE="/etc/amnezia/amneziawg/${AWG_INTERFACE}.conf"

                if [ -f "$AWG_CANDIDATE" ]; then
                    AWG_CONF="$AWG_CANDIDATE"
                    ok "AWG config detected for ${AWG_UNIT}: $AWG_CONF"
                    break
                fi
            fi
        done
    fi

    if [ -z "$AWG_CONF" ] && [ "$INSTALL_AWG" = true ]; then
        warn "AWG config path not detected."
        warn "Please set AWG_CONF manually in .env"
    fi

}

create_env() {

    ENV_FILE="${INSTALL_DIR}/.env"


    if [ -f "$ENV_FILE" ]; then
        warn ".env already exists"

        if [ ! -s "$ENV_FILE" ]; then
            fail ".env exists but is empty"
        fi

        if grep -q '^XRAY_CONF=$' "$ENV_FILE"; then
            sed -i 's|^XRAY_CONF=$|XRAY_CONF=/usr/local/etc/xray/config.json|' "$ENV_FILE"
            ok "XRAY_CONF was empty, set to /usr/local/etc/xray/config.json"
        fi

        chmod 600 "$ENV_FILE"
        return
    fi


    info "Detecting server IP"

    SERVER_IP=$(curl -4 -s ifconfig.me || echo "")

    if [ -z "$SERVER_IP" ]; then
        warn "Cannot detect public IP"
    else
        ok "Server IP: $SERVER_IP"
    fi


    echo
    echo -e "${CYAN}Telegram configuration${NC}"
    echo

    read -p "BOT_TOKEN: " BOT_TOKEN

    read -p "ADMIN_CHAT: " ADMIN_CHAT



    echo
    echo -e "${CYAN}VPN configuration${NC}"
    echo

    info "Xray Reality parameters are read from the Xray config"
    info "They are NOT stored in .env"

    detect_service_config_paths


    echo

    read -p "HA_TUNNEL_IP (optional, Enter to skip): " HA_TUNNEL_IP
    HA_TUNNEL_IP=${HA_TUNNEL_IP:-}

    HA_MONITOR_URL=""
    if [[ -n "$HA_TUNNEL_IP" ]]; then
        if ! python3 -c 'import ipaddress, sys; ipaddress.IPv4Address(sys.argv[1])' "$HA_TUNNEL_IP" >/dev/null 2>&1; then
            fail "HA_TUNNEL_IP must be a valid IPv4 address"
            return 1
        fi
        HA_MONITOR_URL="${HA_TUNNEL_IP}:8123"
    fi

    HASS_FLAG="🌍"





    SERVER_FLAG="🌍"

    declare -A COUNTRY_FLAGS=(
        [RU]="🇷🇺"
        [NL]="🇳🇱"
        [DE]="🇩🇪"
        [TR]="🇹🇷"
        [FI]="🇫🇮"
        [SE]="🇸🇪"
        [US]="🇺🇸"
        [CH]="🇨🇭"
        [FR]="🇫🇷"
        [GB]="🇬🇧"
        [PL]="🇵🇱"
        [CZ]="🇨🇿"
        [AT]="🇦🇹"
        [NO]="🇳🇴"
        [DK]="🇩🇰"
        [EE]="🇪🇪"
        [LV]="🇱🇻"
        [LT]="🇱🇹"
        [IT]="🇮🇹"
        [ES]="🇪🇸"
    )

    if command -v curl >/dev/null; then

        COUNTRY=""

        # 1. ipapi.co
        COUNTRY=$(curl -4 -s --max-time 5 https://ipapi.co/country/ 2>/dev/null || true)

        # 2. ipinfo.io fallback
        if [[ ! "$COUNTRY" =~ ^[A-Z]{2}$ ]]; then
            COUNTRY=$(curl -4 -s --max-time 5 https://ipinfo.io/country 2>/dev/null || true)
        fi

        # 3. ip-api fallback
        if [[ ! "$COUNTRY" =~ ^[A-Z]{2}$ ]]; then
            COUNTRY=$(curl -4 -s --max-time 5 http://ip-api.com/line?fields=countryCode 2>/dev/null || true)
        fi

        COUNTRY=$(echo "$COUNTRY" | tr -d '[:space:]' | tr '[:lower:]' '[:upper:]')

        if [[ -n "${COUNTRY_FLAGS[$COUNTRY]}" ]]; then
            SERVER_FLAG="${COUNTRY_FLAGS[$COUNTRY]}"
        fi

    fi


    # Определяем страну HASS по HA_TUNNEL_IP
    if [[ -n "$HA_TUNNEL_IP" ]] && command -v curl >/dev/null; then

        HASS_COUNTRY=""

        HASS_COUNTRY=$(curl -s --max-time 5 "https://ipapi.co/${HA_TUNNEL_IP}/country/" 2>/dev/null || true)

        if [[ ! "$HASS_COUNTRY" =~ ^[A-Z]{2}$ ]]; then
            HASS_COUNTRY=$(curl -s --max-time 5 "https://ipinfo.io/${HA_TUNNEL_IP}/country" 2>/dev/null || true)
        fi

        if [[ ! "$HASS_COUNTRY" =~ ^[A-Z]{2}$ ]]; then
            HASS_COUNTRY=$(curl -s --max-time 5 "http://ip-api.com/line?query=${HA_TUNNEL_IP}&fields=countryCode" 2>/dev/null || true)
        fi

        HASS_COUNTRY=$(echo "$HASS_COUNTRY" | tr -d '[:space:]' | tr '[:lower:]' '[:upper:]')

        if [[ -n "${COUNTRY_FLAGS[$HASS_COUNTRY]}" ]]; then
            HASS_FLAG="${COUNTRY_FLAGS[$HASS_COUNTRY]}"
        fi

    fi



    mkdir -p "$INSTALL_DIR"

    ENV_TEMPLATE="${INSTALL_DIR}/deploy/botinstaller/.env.example"
    ENV_TEMPLATE_TARGET="${INSTALL_DIR}/.env.example"

    if [ ! -s "$ENV_TEMPLATE" ]; then
        warn "Required .env.example not found or empty: $ENV_TEMPLATE"
        exit 1
    fi

    # Keep the template in the root of the installed application.
    install -m 644 "$ENV_TEMPLATE" "$ENV_TEMPLATE_TARGET"

    if ! cmp -s "$ENV_TEMPLATE" "$ENV_TEMPLATE_TARGET"; then
        warn "Failed to install .env.example into: $ENV_TEMPLATE_TARGET"
        exit 1
    fi

    # Create the runtime .env from the template.
    cp "$ENV_TEMPLATE" "$ENV_FILE"

    python3 - "$ENV_FILE" \
        "$BOT_TOKEN" \
        "$ADMIN_CHAT" \
        "$SERVER_IP" \
        "$SERVER_FLAG" \
        "$HA_TUNNEL_IP" \
        "$HA_MONITOR_URL" \
        "$HASS_FLAG" \
        "$XRAY_CONF" \
        "$AWG_CONF" <<'PYENV'
import sys
from pathlib import Path

(
    env_file,
    bot_token,
    admin_chat,
    server_ip,
    server_flag,
    ha_tunnel_ip,
    ha_monitor_url,
    hass_flag,
    xray_conf,
    awg_conf,
) = sys.argv[1:]

path = Path(env_file)
text = path.read_text()

values = {
    "BOT_TOKEN": bot_token,
    "ADMIN_CHAT": admin_chat,
    "SERVER_IP": server_ip,
    "SERVER_FLAG": server_flag,
    "HA_TUNNEL_IP": ha_tunnel_ip,
    "HA_MONITOR_URL": ha_monitor_url,
    "HASS_FLAG": hass_flag,
    "XRAY_CONF": xray_conf,
    "AWG_CONF": awg_conf,
    "BACKUP_ROOT_DIR": f"VPS_{server_ip}" if server_ip else "VPS",
}

lines = text.splitlines()
result = []

for line in lines:
    replaced = False

    for key, value in values.items():
        if line.startswith(key + "="):
            result.append(f"{key}={value}")
            replaced = True
            break

    if not replaced:
        result.append(line)

path.write_text("\n".join(result) + "\n")
PYENV


    chmod 600 "$ENV_FILE"


    ok ".env created"

}



enable_ip_forwarding() {

    info "Enabling IPv4 forwarding"

    if grep -q "^net.ipv4.ip_forward" /etc/sysctl.conf; then
        sed -i 's/^net\.ipv4\.ip_forward.*/net.ipv4.ip_forward=1/' /etc/sysctl.conf
    else
        echo "" >> /etc/sysctl.conf
        echo "net.ipv4.ip_forward=1" >> /etc/sysctl.conf
    fi

    if ! sysctl -p >/dev/null 2>&1; then
        warn "Failed to apply sysctl configuration"
    fi

    if [ "$(cat /proc/sys/net/ipv4/ip_forward)" = "1" ]; then
        ok "IPv4 forwarding enabled"
    else
        warn "IPv4 forwarding could not be enabled"
    fi

}

create_runtime_files() {

    info "Creating runtime directories"

    mkdir -p "${INSTALL_DIR}/data"
    mkdir -p "${INSTALL_DIR}/hass/stats"
    mkdir -p "${INSTALL_DIR}/hass/traffic"
    mkdir -p "${INSTALL_DIR}/hass/geo"
    mkdir -p "${INSTALL_DIR}/hass/backup"
    mkdir -p "${INSTALL_DIR}/logs"

    # -------------------------------------------------------------------------
    # Clean installation state
    #
    # These files contain server-specific/user data. They are intentionally
    # NOT restored from the project package on a new server.
    #
    # If old data is required, it must be restored separately from backup.
    # Keeping these files empty prevents accidental dependency on the old
    # server state.
    # -------------------------------------------------------------------------

    # Persistent user data — empty on a new server.
    # If not restored from backup, the corresponding old data is lost:
    #   awg_users       -> AWG client registry
    #   client_bindings -> Telegram user/client bindings
    #   tickets         -> ticket history/state
    [ -f "${INSTALL_DIR}/data/awg_users.json" ] || echo "{}" > "${INSTALL_DIR}/data/awg_users.json"
    [ -f "${INSTALL_DIR}/data/client_bindings.json" ] || echo "{}" > "${INSTALL_DIR}/data/client_bindings.json"
    [ -f "${INSTALL_DIR}/data/tickets.json" ] || echo "{}" > "${INSTALL_DIR}/data/tickets.json"

    # Runtime/application state — starts empty and is rebuilt automatically.
    [ -f "${INSTALL_DIR}/data/pending_bindings.json" ] || echo "{}" > "${INSTALL_DIR}/data/pending_bindings.json"
    [ -f "${INSTALL_DIR}/data/bot_history.json" ] || echo "[]" > "${INSTALL_DIR}/data/bot_history.json"
    [ -f "${INSTALL_DIR}/data/bot_stats.json" ] || echo "{}" > "${INSTALL_DIR}/data/bot_stats.json"

    # Runtime snapshots/state — generated or updated automatically.
    [ -f "${INSTALL_DIR}/hass/stats/stats.json" ] || echo "{}" > "${INSTALL_DIR}/hass/stats/stats.json"
    [ -f "${INSTALL_DIR}/hass/traffic/usage.json" ] || echo "{}" > "${INSTALL_DIR}/hass/traffic/usage.json"
    [ -f "${INSTALL_DIR}/hass/traffic/archive.json" ] || echo "{}" > "${INSTALL_DIR}/hass/traffic/archive.json"
    [ -f "${INSTALL_DIR}/hass/geo/geoip.json" ] || echo "{}" > "${INSTALL_DIR}/hass/geo/geoip.json"
    [ -f "${INSTALL_DIR}/hass/backup/rclone_backup_status.json" ] || echo "{}" > "${INSTALL_DIR}/hass/backup/rclone_backup_status.json"

    # data/asn_types.json and data/ru_geo.conf are NOT generated here.
    # They are static project files and must be supplied by the package.

    ok "Runtime files created"

}


create_venv() {

    cd "${INSTALL_DIR}"

    if [ ! -d ".venv" ]; then

        info "Creating Python virtual environment"

        python3 -m venv .venv

    fi


    if [ ! -f "requirements.lock" ] || [ -L "requirements.lock" ] || [ ! -s "requirements.lock" ]; then
        fail "Required hash-locked requirements.lock is missing, empty, or not a regular file"
    fi

    .venv/bin/python -m pip install --upgrade "pip==26.3.1" >/dev/null
    .venv/bin/python -m pip install --require-hashes -r requirements.lock >/dev/null

    ok "Python dependencies installed"

    download_geoip_databases
}


download_geoip_databases() {

    info "Installing DB-IP Lite GeoIP databases"

    GEOIP_DIR="${INSTALL_DIR}/data/geoip"
    mkdir -p "$GEOIP_DIR"

    CITY_DB="${GEOIP_DIR}/dbip-city-lite.mmdb"
    ASN_DB="${GEOIP_DIR}/dbip-asn-lite.mmdb"

    # DB-IP Lite выпускается ежемесячно.
    # Пробуем текущий месяц, затем предыдущий.
    CURRENT_MONTH="$(date +%Y-%m)"
    PREVIOUS_MONTH="$(date -d '1 month ago' +%Y-%m)"

    download_and_extract_geoip() {

        local url="$1"
        local target="$2"
        local label="$3"

        local tmp_gz="${target}.download.gz"
        local tmp_mmdb="${target}.download"

        rm -f "$tmp_gz" "$tmp_mmdb"

        info "Downloading ${label}: ${url}"

        if ! curl -fL \
            --retry 3 \
            --retry-delay 2 \
            --connect-timeout 15 \
            --max-time 900 \
            "$url" \
            -o "$tmp_gz" >>"$LOG_FILE" 2>&1
        then
            rm -f "$tmp_gz" "$tmp_mmdb"
            return 1
        fi

        if ! gzip -t "$tmp_gz" >/dev/null 2>&1; then
            rm -f "$tmp_gz" "$tmp_mmdb"
            warn "${label}: downloaded archive is invalid"
            return 1
        fi

        if ! gzip -dc "$tmp_gz" > "$tmp_mmdb"; then
            rm -f "$tmp_gz" "$tmp_mmdb"
            warn "${label}: failed to extract archive"
            return 1
        fi

        if [ ! -s "$tmp_mmdb" ]; then
            rm -f "$tmp_gz" "$tmp_mmdb"
            warn "${label}: MMDB is empty"
            return 1
        fi

        # City Lite ~125 MB, ASN Lite ~9 MB.
        # Anything below 1 MB is definitely not a valid database.
        if [ "$(stat -c%s "$tmp_mmdb")" -lt 1048576 ]; then
            rm -f "$tmp_gz" "$tmp_mmdb"
            warn "${label}: MMDB is suspiciously small"
            return 1
        fi

        # Проверяем MMDB до замены существующей базы.
    if ! "${INSTALL_DIR}/.venv/bin/python" \
        - "$tmp_mmdb" <<'PYCHECK'
import sys
import maxminddb

path = sys.argv[1]

with maxminddb.open_database(path) as db:
    db.get("1.1.1.1")

print("MMDB validation: OK")
PYCHECK
    then
            rm -f "$tmp_gz" "$tmp_mmdb"
            warn "${label}: MMDB validation failed"
            return 1
        fi

        mv -f "$tmp_mmdb" "$target"
        rm -f "$tmp_gz"

        ok "${label} installed: $(du -h "$target" | awk '{print $1}')"

        return 0
    }

    install_geoip_database() {

        local database="$1"
        local target="$2"
        local label="$3"

        # Если база уже есть — не скачиваем её заново.
        if [ -s "$target" ]; then
            ok "${label} already exists"
            return 0
        fi

        local url

        for month in "$CURRENT_MONTH" "$PREVIOUS_MONTH"
        do
            DBIP_SCHEME="https"
            DBIP_HOST="download.db-ip.com"
            DBIP_PATH="/free"
            url="${DBIP_SCHEME}://${DBIP_HOST}${DBIP_PATH}/${database}-${month}.mmdb.gz"
            info "Trying ${label} release ${month}"

            if download_and_extract_geoip "$url" "$target" "$label"; then
                return 0
            fi

            warn "${label} release ${month} is unavailable or invalid"
        done

        fail "Unable to install ${label}: no usable monthly release found"
    }

    install_geoip_database \
        "dbip-city-lite" \
        "$CITY_DB" \
        "DB-IP City Lite"

    install_geoip_database \
        "dbip-asn-lite" \
        "$ASN_DB" \
        "DB-IP ASN Lite"

    # Финальная проверка обеих баз.
    if ! "${INSTALL_DIR}/.venv/bin/python" \
        - "$CITY_DB" "$ASN_DB" <<'PYCHECK'
import sys
import maxminddb

for path in sys.argv[1:]:
    with maxminddb.open_database(path) as db:
        db.get("1.1.1.1")

print("GeoIP MMDB validation: OK")
PYCHECK
    then
        fail "GeoIP MMDB final validation failed"
    fi

    ok "DB-IP GeoIP databases ready"
}

create_service() {

    info "Installing systemd services"

    SYSTEMD_TEMPLATE_DIR="${INSTALL_DIR}/deploy/botinstaller/systemd/core"

    if [ ! -d "$SYSTEMD_TEMPLATE_DIR" ]; then
        fail "systemd template directory not found"
    fi


    for file in "$SYSTEMD_TEMPLATE_DIR"/*.service "$SYSTEMD_TEMPLATE_DIR"/*.timer
    do
        [ -e "$file" ] || continue

        name=$(basename "$file")

        sed \
            "s#{{INSTALL_DIR}}#${INSTALL_DIR}#g" \
            "$file" \
            > "${SYSTEMD_DIR}/${name}"

        ok "Installed ${name}"
    done


    systemctl daemon-reload


    CORE_SERVICES="
zvertbot.service
stats-http.service
vps-stats.service
vps-stats.timer
geoip-collect.timer
zvertbot-vps-monitor.service
"


    for service in $CORE_SERVICES
    do
        if [[ "$service" == *.timer ]]; then
            if ! systemctl enable --now "$service" >/dev/null 2>&1; then
                fail "Failed to enable/start $service"
            fi

            if ! systemctl is-active --quiet "$service"; then
                fail "$service is not active after start"
            fi
        else
            if ! systemctl enable "$service" >/dev/null 2>&1; then
                fail "Failed to enable $service"
            fi

            if ! systemctl restart "$service" >/dev/null 2>&1; then
                fail "Failed to start $service"
            fi
        fi

        ok "Started $service"
    done


    OPTIONAL_DIR="${INSTALL_DIR}/deploy/botinstaller/systemd/optional"

    if [ -d "$OPTIONAL_DIR" ]; then

        info "Installing optional systemd templates"

        for file in "$OPTIONAL_DIR"/*.service "$OPTIONAL_DIR"/*.timer
        do
            [ -e "$file" ] || continue

            name=$(basename "$file")

            if [[ "$name" == xray-traffic.* && "$INSTALL_XRAY" != true && "$INSTALL_AWG" != true && "$INSTALL_HYSTERIA" != true && "$INSTALL_NAIVEPROXY" != true ]]; then
                continue
            fi
            if [[ ( "$name" == hysteria-* || "$name" == zvertbot-hysteria-cert-renew.* ) && "$INSTALL_HYSTERIA" != true ]]; then
                continue
            fi
            if [[ "$name" == naiveproxy* && "$INSTALL_NAIVEPROXY" != true ]]; then
                continue
            fi

            sed \
                "s#{{INSTALL_DIR}}#${INSTALL_DIR}#g" \
                "$file" \
                > "${SYSTEMD_DIR}/${name}"

            ok "Optional template installed: ${name}"
        done

        systemctl daemon-reload

        OPTIONAL_SERVICES="
zvertbot-backup.timer
"

        if [ "$INSTALL_XRAY" = true ] || [ "$INSTALL_AWG" = true ] || [ "$INSTALL_HYSTERIA" = true ] || [ "$INSTALL_NAIVEPROXY" = true ]; then
            OPTIONAL_SERVICES="xray-traffic.timer
${OPTIONAL_SERVICES}"
        fi
        if [ "$INSTALL_HYSTERIA" = true ]; then
            OPTIONAL_SERVICES="zvertbot-hysteria-cert-renew.timer
${OPTIONAL_SERVICES}"
        fi
        if [ "$INSTALL_NAIVEPROXY" = true ]; then
            OPTIONAL_SERVICES="naiveproxy.service
${OPTIONAL_SERVICES}"
            if [ "$INSTALL_HYSTERIA" != true ] && ! systemctl is-enabled --quiet zvertbot-hysteria-cert-renew.timer 2>/dev/null; then
                OPTIONAL_SERVICES="naiveproxy-cert-renew.timer
${OPTIONAL_SERVICES}"
            fi
        fi

        for service in $OPTIONAL_SERVICES
        do
            if [[ "$service" == "naiveproxy.service" ]] &&
                { [ ! -s /etc/naiveproxy/config.json ] || [ ! -s /etc/naiveproxy/Caddyfile ]; }; then
                info "NaiveProxy will be started after its first configuration in Telegram"
                continue
            fi

            if [[ "$service" == *.timer ]]; then
                if ! systemctl enable --now "$service" >/dev/null 2>&1; then
                    fail "Failed to enable/start optional $service"
                fi

                if ! systemctl is-active --quiet "$service"; then
                    fail "Optional $service is not active after start"
                fi
            else
                if ! systemctl enable "$service" >/dev/null 2>&1; then
                    fail "Failed to enable optional $service"
                fi

                if ! systemctl restart "$service" >/dev/null 2>&1; then
                    systemctl status "$service" --no-pager -l || true
                    journalctl -u "$service" -n 40 --no-pager || true
                    fail "Failed to start optional $service"
                fi

                # systemctl restart can return before a service has completed
                # initialization. Confirm that it remains active before
                # reporting a successful installation.
                local attempt
                local service_active=false
                for attempt in {1..10}; do
                    if systemctl is-active --quiet "$service"; then
                        service_active=true
                        break
                    fi
                    sleep 1
                done
                if [ "$service_active" != true ]; then
                    systemctl status "$service" --no-pager -l || true
                    journalctl -u "$service" -n 40 --no-pager || true
                    fail "Optional $service did not become active"
                fi
            fi

            ok "Started optional $service"
        done

    fi


    ok "Systemd services installed"

}



verify_install() {

    VERIFY_PASS=0
    VERIFY_FAIL=0
    VERIFY_SKIP=0
    VERIFY_INFO=0

    verify_pass() {
        printf "  ${GREEN}✓${NC} %-28s %s\n" "$1" "$2"
        VERIFY_PASS=$((VERIFY_PASS + 1))
    }

    verify_fail() {
        printf "  ${RED}✗${NC} %-28s %s\n" "$1" "$2"
        VERIFY_FAIL=$((VERIFY_FAIL + 1))
    }

    verify_skip() {
        printf "  ${YELLOW}·${NC} %-28s %s\n" "$1" "$2"
        VERIFY_SKIP=$((VERIFY_SKIP + 1))
    }

    verify_info() {
        printf "  ${BLUE}•${NC} %-28s %s\n" "$1" "$2"
        VERIFY_INFO=$((VERIFY_INFO + 1))
    }

    verify_service() {
        local service="$1"

        if systemctl is-active --quiet "$service"; then
            verify_pass "$service" "active"
        else
            verify_fail "$service" "not active"
        fi
    }

    verify_enabled() {
        local unit="$1"

        if systemctl is-enabled --quiet "$unit"; then
            verify_pass "$unit" "enabled"
        else
            verify_fail "$unit" "disabled"
        fi
    }

    verify_value() {
        local name="$1"
        local actual="$2"
        local expected="$3"

        if [ "$actual" = "$expected" ]; then
            verify_pass "$name" "$actual"
        else
            verify_fail "$name" "expected ${expected}, got ${actual:-<empty>}"
        fi
    }

    echo
    echo -e "${CYAN}╔════════════════════════════════════════════════════════════╗${NC}"
    echo -e "${CYAN}║                INSTALLATION VERIFICATION                 ║${NC}"
    echo -e "${CYAN}╚════════════════════════════════════════════════════════════╝${NC}"

    echo
    echo -e "${CYAN}CORE SERVICES${NC}"

    verify_service "zvertbot.service"
    verify_service "zvertbot-vps-monitor.service"
    verify_service "stats-http.service"

    echo
    echo -e "${CYAN}TIMERS${NC}"

    verify_service "vps-stats.timer"
    verify_service "geoip-collect.timer"

    verify_enabled "vps-stats.timer"
    verify_enabled "geoip-collect.timer"

    echo
    echo -e "${CYAN}SECURITY UPDATES${NC}"

    if dpkg-query -W -f='${Status}' unattended-upgrades 2>/dev/null \
        | grep -q "install ok installed"; then
        verify_pass "unattended-upgrades" "installed"
    else
        verify_fail "unattended-upgrades" "not installed"
    fi

    if [ -f /etc/apt/apt.conf.d/20auto-upgrades ]; then
        verify_pass "APT periodic updates" "configured"
    else
        verify_fail "APT periodic updates" "configuration missing"
    fi

    if [ -f /etc/apt/apt.conf.d/52-zvertbot-unattended-upgrades ]; then
        verify_pass "Security update policy" "configured"
    else
        verify_fail "Security update policy" "configuration missing"
    fi

    echo
    echo -e "${CYAN}SYSTEM TUNING${NC}"

    if grep -q "^precedence ::ffff:0:0/96  100" /etc/gai.conf 2>/dev/null; then
        verify_pass "IPv4 address preference" "configured"
    else
        verify_fail "IPv4 address preference" "not configured"
    fi

    CONNTRACK_MAX="$(sysctl -n net.netfilter.nf_conntrack_max 2>/dev/null || true)"
    if [ "$CONNTRACK_MAX" = "262144" ]; then
        verify_pass "nf_conntrack_max" "$CONNTRACK_MAX"
    else
        verify_fail "nf_conntrack_max" "expected 262144, got ${CONNTRACK_MAX:-<empty>}"
    fi

    IP_FORWARD="$(sysctl -n net.ipv4.ip_forward 2>/dev/null || true)"
    verify_value "IPv4 forwarding" "$IP_FORWARD" "1"

    JOURNALD="/etc/systemd/journald.conf"

    JOURNAL_SYSTEM_MAX="$(grep -E '^[[:space:]]*SystemMaxUse=' "$JOURNALD" 2>/dev/null | tail -1 | cut -d= -f2-)"
    JOURNAL_RUNTIME_MAX="$(grep -E '^[[:space:]]*RuntimeMaxUse=' "$JOURNALD" 2>/dev/null | tail -1 | cut -d= -f2-)"
    JOURNAL_RETENTION="$(grep -E '^[[:space:]]*MaxRetentionSec=' "$JOURNALD" 2>/dev/null | tail -1 | cut -d= -f2-)"
    JOURNAL_COMPRESS="$(grep -E '^[[:space:]]*Compress=' "$JOURNALD" 2>/dev/null | tail -1 | cut -d= -f2-)"

    verify_value "journald SystemMaxUse" "$JOURNAL_SYSTEM_MAX" "100M"
    verify_value "journald RuntimeMaxUse" "$JOURNAL_RUNTIME_MAX" "50M"
    verify_value "journald MaxRetentionSec" "$JOURNAL_RETENTION" "7day"
    verify_value "journald Compress" "$JOURNAL_COMPRESS" "yes"

    echo
    echo -e "${CYAN}OPTIONAL COMPONENTS${NC}"

    if [ "$INSTALL_XRAY" = true ]; then

        if command -v xray >/dev/null 2>&1; then
            verify_pass "Xray" "installed"
        else
            verify_fail "Xray" "not installed"
        fi

        if systemctl is-active --quiet xray.service; then
            verify_pass "xray.service" "active"
        else
            verify_info "xray.service" "not active (template config)"
        fi

        verify_enabled "xray.service"

        XRAY_LIMIT="$(systemctl show xray.service -p LimitNOFILE --value 2>/dev/null || true)"
        verify_value "Xray LimitNOFILE" "$XRAY_LIMIT" "65535"

        if [ -f /usr/local/etc/xray/config.json ]; then
            verify_pass "Xray config" "detected"
        elif [ -f /etc/xray/config.json ]; then
            verify_pass "Xray config" "detected"
        else
            verify_fail "Xray config" "not found"
        fi

    else
        verify_skip "Xray" "not requested"
    fi

    if [ "$INSTALL_XRAY" = true ] || [ "$INSTALL_AWG" = true ] || [ "$INSTALL_HYSTERIA" = true ] || [ "$INSTALL_NAIVEPROXY" = true ]; then
        if systemctl is-enabled --quiet xray-traffic.timer 2>/dev/null; then
            verify_pass "xray-traffic.timer" "enabled"
        else
            verify_fail "xray-traffic.timer" "disabled"
        fi
    fi

    if [ "$INSTALL_AWG" = true ]; then

        if command -v awg >/dev/null 2>&1; then
            verify_pass "AmneziaWG" "installed"
        else
            verify_fail "AmneziaWG" "not installed"
        fi

        if [ -f /etc/amnezia/amneziawg/awg0.conf ]; then
            verify_pass "AWG config" "detected"
        else
            verify_info "AWG config" "not created by installer"
        fi

    else
        verify_skip "AmneziaWG" "not requested"
    fi

    if [ "$INSTALL_HYSTERIA" = true ]; then
        if command -v hysteria >/dev/null 2>&1; then
            verify_pass "Hysteria 2 binary" "$(hysteria version 2>&1 | head -1)"
        else
            verify_fail "Hysteria 2 binary" "not installed"
        fi

        if [ -x /opt/zvertbot-certbot/bin/certbot ]; then
            CERTBOT_VERSION="$(/opt/zvertbot-certbot/bin/certbot --version 2>/dev/null | awk '{print $2}')"
            CERTBOT_MINIMUM="$(printf '%s\n' 5.4 "$CERTBOT_VERSION" | sort -V | head -1)"
            if [ -n "$CERTBOT_VERSION" ] && [ "$CERTBOT_MINIMUM" = "5.4" ]; then
                verify_pass "Certbot version" "$CERTBOT_VERSION"
            else
                verify_fail "Certbot version" "expected >=5.4, got ${CERTBOT_VERSION:-unknown}"
            fi
        else
            verify_fail "Certbot runtime" "not installed"
        fi

        if id hysteria >/dev/null 2>&1; then
            verify_pass "Hysteria service user" "created"
        else
            verify_fail "Hysteria service user" "missing"
        fi

        if [ -f /etc/systemd/system/hysteria-server.service ]; then
            verify_pass "hysteria-server.service" "installed; activation waits for VPN setup"
        else
            verify_fail "hysteria-server.service" "unit missing"
        fi

        if systemctl is-enabled --quiet zvertbot-hysteria-cert-renew.timer 2>/dev/null; then
            verify_pass "Hysteria cert timer" "enabled"
        else
            verify_fail "Hysteria cert timer" "disabled"
        fi
    else
        verify_skip "Hysteria 2" "not requested"
    fi


    if [ "$INSTALL_NAIVEPROXY" = true ]; then
        if [ -x /usr/local/bin/caddy-naive ] && /usr/local/bin/caddy-naive list-modules | grep -Fxq "http.handlers.forward_proxy"; then
            verify_pass "NaiveProxy Caddy" "forward_proxy module installed"
        else
            verify_fail "NaiveProxy Caddy" "binary or forward_proxy module missing"
        fi

        if [ -s /etc/naiveproxy/config.json ] && [ -s /etc/naiveproxy/Caddyfile ]; then
            verify_pass "NaiveProxy config" "created"

            if systemctl is-active --quiet naiveproxy.service; then
                verify_pass "naiveproxy.service" "active"
            else
                verify_fail "naiveproxy.service" "not active"
            fi

            if systemctl is-enabled --quiet zvertbot-hysteria-cert-renew.timer 2>/dev/null; then
                CERT_TIMER="zvertbot-hysteria-cert-renew.timer"
            else
                CERT_TIMER="naiveproxy-cert-renew.timer"
            fi
            if systemctl is-enabled --quiet "$CERT_TIMER" 2>/dev/null; then
                verify_pass "NaiveProxy cert timer" "$CERT_TIMER enabled"
            else
                verify_fail "NaiveProxy cert timer" "$CERT_TIMER disabled"
            fi
        else
            verify_skip "NaiveProxy config" "initial setup is pending in Telegram"
            verify_skip "naiveproxy.service" "starts after initial configuration"
            verify_skip "NaiveProxy cert timer" "activated during initial configuration"
        fi
    else
        verify_skip "NaiveProxy" "not requested"
    fi

    echo
    echo -e "${CYAN}VERIFICATION RESULT${NC}"
    echo
    printf "  ${GREEN}PASS${NC}: %d\n" "$VERIFY_PASS"
    printf "  ${YELLOW}SKIP${NC}: %d\n" "$VERIFY_SKIP"
    printf "  ${BLUE}INFO${NC}: %d\n" "$VERIFY_INFO"
    printf "  ${RED}FAIL${NC}: %d\n" "$VERIFY_FAIL"

    if [ "$VERIFY_FAIL" -ne 0 ]; then
        echo
        echo -e "${RED}Installation verification FAILED.${NC}"
        echo "Review the checks above and the installer log:"
        echo "  ${LOG_FILE}"
        VERIFY_FAILED=1
        return 0
    fi

    echo
    echo -e "${GREEN}Installation verification PASSED.${NC}"
    VERIFY_FAILED=0
}

summary() {
    local title="ZverTBot INSTALLATION COMPLETE"
    local version="Version: ${VERSION:-unknown}"
    local inner=62
    local title_padding=$(( (inner - ${#title}) / 2 ))
    local version_padding=$(( (inner - ${#version}) / 2 ))

    printf '\n'
    printf -v border '%*s' "$inner" ''
    border=${border// /═}

    printf "${GREEN}╔%s╗${NC}\n" "$border"
    printf "${GREEN}║%*s%s%*s║${NC}\n" \
        "$title_padding" "" "$title" \
        "$((inner - title_padding - ${#title}))" ""
    printf "${GREEN}║%*s%s%*s║${NC}\n" \
        "$version_padding" "" "$version" \
        "$((inner - version_padding - ${#version}))" ""
    printf "${GREEN}╚%s╝${NC}\n" "$border"

    echo
    echo "Installation directory:"
    echo "  ${INSTALL_DIR}"

    echo
    echo "System timezone:"
    if command -v timedatectl >/dev/null 2>&1; then
        timedatectl show -p Timezone --value 2>/dev/null || echo "unknown"
    else
        echo "unknown"
    fi

    echo
    echo "Installer log:"
    echo "  ${LOG_FILE}"

    echo
    echo "Useful commands:"
    echo "  systemctl status zvertbot"
    echo "  journalctl -u zvertbot -f"
    echo "  tail -100 ${LOG_FILE}"

    echo
    echo "Troubleshooting:"
    echo "  grep -nEi 'error|fail|warning|warn|✗' ${LOG_FILE}"
    echo
}

main() {



check_root

check_os

check_network

# Validate the package before changing host settings or installing software.
extract_archive
banner

set_root_bashrc_prompt

set_moscow_timezone

CHECK_SCRIPT="${INSTALL_DIR}/deploy/botinstaller/checks.sh"

if [ -f "$CHECK_SCRIPT" ]; then
    bash "$CHECK_SCRIPT"
else
    warn "checks.sh not found"
fi


install_packages
install_rclone


# Automatic security updates
install_unattended_upgrades

# System tuning
TUNING_SCRIPT="${INSTALL_DIR}/deploy/botinstaller/system_tuning.sh"

if [ -f "$TUNING_SCRIPT" ]; then
    bash "$TUNING_SCRIPT"
else
    warn "system_tuning.sh not found"
fi


PROTOCOL_INSTALL_TOTAL=0
[ "$INSTALL_XRAY" = true ] && PROTOCOL_INSTALL_TOTAL=$((PROTOCOL_INSTALL_TOTAL + 1))
[ "$INSTALL_AWG" = true ] && PROTOCOL_INSTALL_TOTAL=$((PROTOCOL_INSTALL_TOTAL + 1))
[ "$INSTALL_HYSTERIA" = true ] && PROTOCOL_INSTALL_TOTAL=$((PROTOCOL_INSTALL_TOTAL + 1))
[ "$INSTALL_NAIVEPROXY" = true ] && PROTOCOL_INSTALL_TOTAL=$((PROTOCOL_INSTALL_TOTAL + 1))

if [ "$INSTALL_XRAY" = true ]; then
    protocol_install "Xray" install_xray
fi
if [ "$INSTALL_AWG" = true ]; then
    protocol_install "AmneziaWG" install_awg
fi
if [ "$INSTALL_HYSTERIA" = true ]; then
    protocol_install "Hysteria 2" install_hysteria
fi
if [ "$INSTALL_NAIVEPROXY" = true ]; then
    protocol_install "NaiveProxy" install_naiveproxy
fi

create_env
enable_ip_forwarding
create_runtime_files
create_venv

if [ "$INSTALL_NAIVEPROXY" = true ]; then
    .venv/bin/python - <<'PYNAIVEPROXY'
from services.naiveproxy.installer import setup_naiveproxy_server
from services.naiveproxy.link_generator import naiveproxy_get_link

result = setup_naiveproxy_server()
print(result.message)
if result.username and result.password:
    print(f"Первый клиент: {result.username}")
    print(f"Пароль NaiveProxy: {result.password}")
    print(f"Ссылка для импорта: {naiveproxy_get_link(result.username)}")
PYNAIVEPROXY
fi

if [ "$INSTALL_XRAY" = true ]; then
    if [ "$XRAY_RESTART_REQUIRED" = true ]; then
        .venv/bin/python scripts/migrate_xray_telemetry.py --restart
    else
        .venv/bin/python scripts/migrate_xray_telemetry.py
    fi
fi

create_service

verify_install

if [ "$VERIFY_FAILED" -eq 1 ]; then
    exit 1
fi

summary

}


main
