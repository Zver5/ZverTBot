#!/usr/bin/env bash
set -euo pipefail

if [ "$EUID" -ne 0 ]; then
    echo "Run this script as root" >&2
    exit 1
fi

for command in curl python3 tar sha256sum git systemctl; do
    command -v "$command" >/dev/null 2>&1 || {
        echo "Required command is missing: $command" >&2
        exit 1
    }
done

MACHINE="$(uname -m)"
case "$MACHINE" in
    x86_64|amd64) GO_ARCH="amd64" ;;
    aarch64|arm64) GO_ARCH="arm64" ;;
    *) echo "Unsupported architecture for NaiveProxy build: $MACHINE" >&2; exit 1 ;;
esac

GO_ROOT="/opt/zvertbot-go"
if [ ! -x "$GO_ROOT/bin/go" ]; then
    GO_META="$(curl -fsSL --retry 3 https://go.dev/dl/?mode=json)"
    read -r GO_FILE GO_SHA < <(
        printf '%s' "$GO_META" | python3 -c '
import json, sys
releases = json.load(sys.stdin)
for release in releases:
    if release.get("stable"):
        for item in release.get("files", []):
            if item.get("os") == "linux" and item.get("arch") == sys.argv[1] and item.get("kind") == "archive":
                print(item["filename"], item["sha256"])
                raise SystemExit(0)
raise SystemExit("No stable Go archive found for this architecture")
' "$GO_ARCH"
    )
    GO_TMP="$(mktemp /tmp/zvertbot-go.XXXXXX.tar.gz)"
    curl -fL --retry 3 --connect-timeout 15 --max-time 600         "https://go.dev/dl/$GO_FILE" -o "$GO_TMP"
    printf '%s  %s\n' "$GO_SHA" "$GO_TMP" | sha256sum -c -
    rm -rf "$GO_ROOT"
    mkdir -p "$GO_ROOT"
    tar -xzf "$GO_TMP" -C "$GO_ROOT" --strip-components=1
    rm -f "$GO_TMP"
fi

export PATH="$GO_ROOT/bin:/usr/local/bin:$PATH"
export GOBIN="/usr/local/bin"

go version
go install github.com/caddyserver/xcaddy/cmd/xcaddy@v0.4.7

BUILD_DIR="$(mktemp -d /tmp/zvertbot-naiveproxy.XXXXXX)"
CADDY_BIN="/usr/local/bin/caddy-naive"
CADDY_BACKUP=""
CADDY_REPLACED=0
CADDY_SERVICE_WAS_ACTIVE=0
if systemctl is-active --quiet naiveproxy.service; then
    CADDY_SERVICE_WAS_ACTIVE=1
fi

cleanup() {
    local exit_code=$?
    if [ "$exit_code" -ne 0 ] && [ "$CADDY_REPLACED" -eq 1 ]; then
        if [ -n "$CADDY_BACKUP" ] && [ -f "$CADDY_BACKUP" ]; then
            install -o root -g root -m 0755 "$CADDY_BACKUP" "$CADDY_BIN" || true
            if [ "$CADDY_SERVICE_WAS_ACTIVE" -eq 1 ]; then
                systemctl restart naiveproxy.service || true
            fi
        fi
    fi
    rm -rf "$BUILD_DIR"
    if [ -n "$CADDY_BACKUP" ]; then
        rm -f "$CADDY_BACKUP"
    fi
}
trap cleanup EXIT

xcaddy build v2.11.9 \
    --with github.com/caddyserver/forwardproxy=github.com/klzgrad/forwardproxy@e747854e78743dba85c039b38ed185fb11d93667 \
    --replace golang.org/x/net=golang.org/x/net@v0.64.0 \
    --replace github.com/klauspost/compress=github.com/klauspost/compress@v1.20.3 \
    --output "$BUILD_DIR/caddy-naive"

if ! "$BUILD_DIR/caddy-naive" list-modules | grep -Fxq "http.handlers.forward_proxy"; then
    echo "Built Caddy binary does not contain http.handlers.forward_proxy" >&2
    exit 1
fi

"$BUILD_DIR/caddy-naive" version
if [ -x "$CADDY_BIN" ]; then
    CADDY_BACKUP="$(mktemp /tmp/caddy-naive.backup.XXXXXX)"
    cp -p "$CADDY_BIN" "$CADDY_BACKUP"
fi
CADDY_REPLACED=1
install -o root -g root -m 0755 "$BUILD_DIR/caddy-naive" "$CADDY_BIN"
"$CADDY_BIN" list-modules | grep -Fx "http.handlers.forward_proxy"
if systemctl is-active --quiet naiveproxy.service; then
    systemctl restart naiveproxy.service
fi

if [ ! -x /opt/zvertbot-certbot/bin/certbot ]; then
    python3 -m venv /opt/zvertbot-certbot
    /opt/zvertbot-certbot/bin/pip install --upgrade pip
    /opt/zvertbot-certbot/bin/pip install certbot
fi

echo "NaiveProxy Caddy runtime and Certbot are installed."
