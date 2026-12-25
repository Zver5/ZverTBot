#!/bin/sh
set -eu

PROJECT_ROOT="${ZVERTBOT_PROJECT_ROOT:-/opt/ZverTBot}"
PYTHON_BIN="${ZVERTBOT_PYTHON:-$PROJECT_ROOT/.venv/bin/python}"
OPENSSL_BIN="${OPENSSL_BIN:-openssl}"
INSTALL_BIN="${INSTALL_BIN:-install}"
SYSTEMCTL_BIN="${SYSTEMCTL_BIN:-systemctl}"

EXPECTED_LINEAGE="${HYSTERIA_LINEAGE_DIR:-/etc/letsencrypt/live/hysteria-ip}"
LINEAGE="${RENEWED_LINEAGE:-$EXPECTED_LINEAGE}"
CERT_DIR="${HYSTERIA_CERT_DIR:-/etc/hysteria/certs}"
RELEASES_DIR="$CERT_DIR/releases"
RELEASE_DIR="$RELEASES_DIR/release-$(date -u +%Y%m%d%H%M%S)-$$"
TEMP_LINK="$CERT_DIR/current.new"

if [ "$LINEAGE" != "$EXPECTED_LINEAGE" ]; then
    echo "Unexpected certificate lineage: $LINEAGE" >&2
    exit 1
fi

[ -s "$LINEAGE/fullchain.pem" ] || exit 1
[ -s "$LINEAGE/privkey.pem" ] || exit 1

cd "$PROJECT_ROOT"
SERVER_IP="$("$PYTHON_BIN" -c 'from config import SERVER_IP; print(SERVER_IP or "")')"
[ -n "$SERVER_IP" ] || {
    echo "SERVER_IP is not configured" >&2
    exit 1
}

"$INSTALL_BIN" -d -o root -g hysteria -m 0750 "$RELEASES_DIR"
"$INSTALL_BIN" -d -o root -g hysteria -m 0750 "$RELEASE_DIR"
"$INSTALL_BIN" -o root -g hysteria -m 0640 "$LINEAGE/fullchain.pem" "$RELEASE_DIR/fullchain.pem"
"$INSTALL_BIN" -o root -g hysteria -m 0640 "$LINEAGE/privkey.pem" "$RELEASE_DIR/privkey.pem"

CERT_PUBLIC_KEY="$("$OPENSSL_BIN" x509 -in "$RELEASE_DIR/fullchain.pem" -pubkey -noout)"
KEY_PUBLIC_KEY="$("$OPENSSL_BIN" pkey -in "$RELEASE_DIR/privkey.pem" -pubout)"
[ "$CERT_PUBLIC_KEY" = "$KEY_PUBLIC_KEY" ] || exit 1
"$OPENSSL_BIN" x509 -in "$RELEASE_DIR/fullchain.pem" -noout -checkend 0 >/dev/null
"$OPENSSL_BIN" x509 -in "$RELEASE_DIR/fullchain.pem" -noout -checkip "$SERVER_IP" >/dev/null

PREVIOUS_TARGET="$(readlink "$CERT_DIR/current" 2>/dev/null || true)"

rm -f "$TEMP_LINK"
ln -s "releases/$(basename "$RELEASE_DIR")" "$TEMP_LINK"
mv -Tf "$TEMP_LINK" "$CERT_DIR/current"

if ! "$SYSTEMCTL_BIN" restart hysteria-server.service; then
    echo "Hysteria restart failed; restoring previous certificate" >&2

    if [ -n "$PREVIOUS_TARGET" ]; then
        rm -f "$TEMP_LINK"
        ln -s "$PREVIOUS_TARGET" "$TEMP_LINK"
        mv -Tf "$TEMP_LINK" "$CERT_DIR/current"
        "$SYSTEMCTL_BIN" restart hysteria-server.service || true
    else
        rm -f "$CERT_DIR/current"
        "$SYSTEMCTL_BIN" stop hysteria-server.service || true
    fi

    exit 1
fi

# NaiveProxy uses the same immutable certificate release. Restart it after the
# Hysteria restart so both daemons begin using the newly activated certificate.
if "$SYSTEMCTL_BIN" is-active --quiet naiveproxy.service; then
    if ! "$SYSTEMCTL_BIN" restart naiveproxy.service; then
        echo "NaiveProxy restart failed; restoring previous certificate" >&2
        if [ -n "$PREVIOUS_TARGET" ]; then
            rm -f "$TEMP_LINK"
            ln -s "$PREVIOUS_TARGET" "$TEMP_LINK"
            mv -Tf "$TEMP_LINK" "$CERT_DIR/current"
            "$SYSTEMCTL_BIN" restart hysteria-server.service || true
            "$SYSTEMCTL_BIN" restart naiveproxy.service || true
        else
            rm -f "$CERT_DIR/current"
            "$SYSTEMCTL_BIN" stop hysteria-server.service || true
            "$SYSTEMCTL_BIN" stop naiveproxy.service || true
        fi
        exit 1
    fi
fi
