#!/usr/bin/env bash
# Run long VPS maintenance checks independently of an SSH session.
set -Eeuo pipefail
umask 077

INSTALL_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
LOG_FILE="${ZVERTBOT_MAINTENANCE_LOG:-/var/log/zvertbot-maintenance.log}"
LOCK_FILE="${ZVERTBOT_MAINTENANCE_LOCK:-/run/lock/zvertbot-maintenance.lock}"
MODE="${1:-verify}"

usage() {
    echo "Usage: $0 {verify|status}" >&2
    exit 2
}

case "$MODE" in
    status)
        if [[ -f "$LOG_FILE" ]]; then
            tail -n 80 "$LOG_FILE"
        else
            echo "No maintenance log found: $LOG_FILE"
            exit 1
        fi
        exit 0
        ;;
    verify) ;;
    *) usage ;;
esac

if [[ "$EUID" -ne 0 ]]; then
    echo "Run this command as root (for example via systemd-run)." >&2
    exit 1
fi

mkdir -p "$(dirname "$LOG_FILE")" "$(dirname "$LOCK_FILE")"
touch "$LOG_FILE"
chmod 600 "$LOG_FILE"
exec >>"$LOG_FILE" 2>&1

exec 9>"$LOCK_FILE"
if ! flock -n 9; then
    echo "Another ZverTBot maintenance run is already active."
    exit 1
fi

cd "$INSTALL_DIR"

# Include project and root-local tool locations; systemd has a smaller PATH than an interactive shell.
export HOME="${HOME:-/root}"
export PATH="$INSTALL_DIR/.venv/bin:$HOME/.local/bin:$PATH"

# systemd runs this script as root while the checkout may belong to the deploy user.
# Scope Git safe.directory to this invocation; do not modify global Git configuration.
git() {
    command git -c "safe.directory=$INSTALL_DIR" "$@"
}

STARTED_AT="$(date --iso-8601=seconds)"
echo
echo "===== ZverTBot maintenance started: $STARTED_AT ====="
echo "Install: $INSTALL_DIR"

finish() {
    rc=$?
    echo "===== ZverTBot maintenance finished: $(date --iso-8601=seconds), exit=$rc ====="
    exit "$rc"
}
trap finish EXIT

echo "===== Git state ====="
git --no-pager status --short --branch
if [[ "$(git branch --show-current)" != "main" ]]; then
    echo "ERROR: deployment is not on main."
    exit 1
fi
if [[ -n "$(git status --porcelain)" ]]; then
    echo "ERROR: working tree is not clean; refusing to run release verification."
    exit 1
fi

git -c pager.branch=false fetch --quiet origin main --tags
LOCAL_SHA="$(git rev-parse HEAD)"
REMOTE_SHA="$(git rev-parse origin/main)"
echo "Local:  $LOCAL_SHA"
echo "Origin: $REMOTE_SHA"
if [[ "$LOCAL_SHA" != "$REMOTE_SHA" ]]; then
    echo "ERROR: local main is not synchronized with origin/main. No automatic reset or pull performed."
    exit 1
fi

if ! grep -Eq '^BOT_VERSION[[:space:]]*=[[:space:]]*"[^"]+"' config/config.py; then
    echo "ERROR: BOT_VERSION was not found."
    exit 1
fi
grep -E '^BOT_VERSION[[:space:]]*=' config/config.py

PYTHON="$INSTALL_DIR/.venv/bin/python"
if [[ ! -x "$PYTHON" ]]; then
    echo "ERROR: project virtualenv Python not found: $PYTHON"
    exit 1
fi
RUFF="$(command -v ruff || true)"
if [[ -z "$RUFF" ]]; then
    echo "ERROR: ruff is not installed in the project venv, root user-local bin, or system PATH."
    exit 1
fi

echo "===== pip check ====="
"$PYTHON" -m pip check

echo "===== Ruff ====="
"$RUFF" check .

echo "===== compileall ====="
"$PYTHON" -m compileall -q main.py config core data handlers hass scripts services ui utils

echo "===== pytest ====="
"$PYTHON" -m pytest -q

echo "===== Service health ====="
systemctl is-active zvertbot
systemctl show zvertbot -p ActiveEnterTimestamp -p NRestarts -p MainPID

echo "ALL CHECKS PASSED"
