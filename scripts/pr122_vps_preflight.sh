#!/usr/bin/env bash
set -Eeuo pipefail

readonly EXPECTED_INSTALL_DIR="/opt/ZverTBot-pr122"
readonly PRODUCTION_INSTALL_DIR="/opt/ZverTBot"
readonly REQUIRED_PORT="8080"
readonly CORE_UNITS=(
  "zvertbot.service"
  "stats-http.service"
  "zvertbot-vps-monitor.service"
)

fail() {
  printf 'PREFLIGHT FAIL: %s\n' "$*" >&2
  exit 1
}

info() {
  printf 'CHECK: %s\n' "$*"
}

[[ "${EUID}" -eq 0 ]] || fail "run as root (sudo bash scripts/pr122_vps_preflight.sh)"
[[ "${1:-$EXPECTED_INSTALL_DIR}" == "$EXPECTED_INSTALL_DIR" ]] ||
  fail "the only permitted test path is $EXPECTED_INSTALL_DIR"

command -v systemctl >/dev/null 2>&1 || fail "systemctl is unavailable"
command -v python3 >/dev/null 2>&1 || fail "python3 is unavailable"

[[ ! -e "$PRODUCTION_INSTALL_DIR" ]] ||
  fail "production path exists: $PRODUCTION_INSTALL_DIR; this is not a clean dedicated test host"

[[ ! -e "$EXPECTED_INSTALL_DIR" ]] ||
  fail "test path already exists; refusing to reuse or overwrite it"

for unit in "${CORE_UNITS[@]}"; do
  if systemctl cat "$unit" >/dev/null 2>&1; then
    fail "systemd unit already exists: $unit"
  fi
done

if ! python3 - "$REQUIRED_PORT" <<'PY'
import socket
import sys

port = int(sys.argv[1])
sock = socket.socket()
try:
    sock.bind(("127.0.0.1", port))
except OSError as exc:
    print(f"127.0.0.1:{port} is unavailable: {exc}", file=sys.stderr)
    raise SystemExit(1)
finally:
    sock.close()
PY
then
  fail "required local stats port $REQUIRED_PORT is unavailable"
fi

info "production install path is absent"
info "PR test install path is unused"
info "no existing core ZverTBot systemd units found"
info "127.0.0.1:$REQUIRED_PORT is available"
printf 'PREFLIGHT OK: dedicated host is suitable for the initial PR #122 setup.\n'
