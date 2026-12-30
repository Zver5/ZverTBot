#!/bin/bash

set -e

BASE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
OUTPUT_DIR="${OUTPUT_DIR:-$BASE_DIR/deploy/output}"

APP_NAME="$(
    "$BASE_DIR/.venv/bin/python" - "$BASE_DIR/config/config.py" <<'PY_PROJECT_NAME'
from pathlib import Path
import re
import sys

config = Path(sys.argv[1])
text = config.read_text(encoding="utf-8")

match = re.search(
    r'^\s*BOT_NAME\s*=\s*"([^"]+)"\s*$',
    text,
    re.MULTILINE,
)

if not match:
    raise SystemExit("BOT_NAME not found in config/config.py")

print(match.group(1))
PY_PROJECT_NAME
)"

if [ -z "$APP_NAME" ]; then
    echo "Unable to determine BOT_NAME from config/config.py" >&2
    exit 1
fi

BUILD_ROOT="${BUILD_DIR:-/tmp/${APP_NAME}-build}"
BUILD_ROOT="$(realpath -m "$BUILD_ROOT")"

case "$BUILD_ROOT" in
    "/"|"$BASE_DIR"|"$BASE_DIR/"*|"$OUTPUT_DIR"|"$OUTPUT_DIR/"*)
        echo "ERROR: Unsafe BUILD_DIR: $BUILD_ROOT" >&2
        exit 1
        ;;
esac

mkdir -p "$(dirname "$BUILD_ROOT")"
BUILD_DIR="$(mktemp -d "${BUILD_ROOT}.XXXXXX")"

cleanup_build() {
    local rc=$?
    trap - EXIT
    rm -rf -- "$BUILD_DIR"
    exit "$rc"
}
trap cleanup_build EXIT

VERSION="$(
    "$BASE_DIR/.venv/bin/python" - <<'PY_VERSION'
import re
from pathlib import Path

path = Path("config/config.py")
text = path.read_text(encoding="utf-8")

match = re.search(
    r'^\s*BOT_VERSION\s*=\s*"([^"]+)"\s*$',
    text,
    re.MULTILINE,
)

if not match:
    raise SystemExit("BOT_VERSION not found in config/config.py")

version = match.group(1)

if not re.fullmatch(r"\d+\.\d+\.\d+(?:-beta\.\d+)?", version):
    raise SystemExit(f"Invalid BOT_VERSION: {version}")

print(version)
PY_VERSION
)"

echo "================================="
echo " ZverTBot Builder ${VERSION}"
echo "================================="

RUNTIME_LOCK="$BASE_DIR/requirements.lock"
if [ ! -f "$RUNTIME_LOCK" ] || [ -L "$RUNTIME_LOCK" ] || [ ! -s "$RUNTIME_LOCK" ]; then
    echo "ERROR: Required hash-locked requirements.lock is missing, empty, or not a regular file: $RUNTIME_LOCK" >&2
    exit 1
fi

mkdir -p "$BUILD_DIR/$APP_NAME"
mkdir -p "$OUTPUT_DIR"

rsync -a \
--exclude=".git" \
--exclude=".venv" \
--exclude=".env*" \
--exclude=".ssh" \
--exclude="authorized_keys" \
--exclude="id_rsa*" \
--exclude="id_ed25519*" \
--exclude="*.pem" \
--exclude="*.key" \
--exclude="*.token" \
--exclude="*.p12" \
--exclude="*.pfx" \
--exclude="*.keystore" \
--exclude="*.jks" \
--exclude="*.p8" \
--exclude="requirements-dev.txt" \
--exclude="requirements-dev.lock" \
--exclude="__pycache__" \
--exclude="*.pyc" \
--exclude=".pytest_cache" \
--exclude=".ruff_cache" \
--exclude=".coverage" \
--exclude="htmlcov" \
--exclude="deploy/output" \
--filter="+ data/" \
--filter="+ data/asn_types.json" \
--filter="+ data/ru_geo.conf" \
--filter="+ data/storage.py" \
--filter="+ data/traffic.py" \
--exclude="data/geoip/*" \
--filter="+ data/__init__.py" \
--filter="- data/*" \
--exclude="hass/stats/*.json" \
--exclude="hass/traffic/*.json" \
--exclude="hass/geo/*.json" \
--exclude="hass/backup/*.json" \
--exclude="logs" \
--exclude="*.log" \
--exclude="*.bak" \
--exclude="*.bak-*" \
--exclude="*.backup" \
--exclude="*.backup_*" \
--exclude="*.before*" \
--exclude="scripts/*fix_*.py" \
--exclude="scripts/*patch_*.py" \
--exclude="scripts/*cleanup_*.py" \
"$BASE_DIR/" \
"$BUILD_DIR/$APP_NAME/"

# .env.example is required by the installer to create the initial .env.
ENV_TEMPLATE="$BASE_DIR/.env.example"
ENV_TARGET="$BUILD_DIR/$APP_NAME/deploy/botinstaller/.env.example"

if [ ! -s "$ENV_TEMPLATE" ]; then
    echo "ERROR: Required .env.example is missing or empty: $ENV_TEMPLATE" >&2
    exit 1
fi

mkdir -p "$(dirname "$ENV_TARGET")"
cp "$ENV_TEMPLATE" "$ENV_TARGET"

if ! cmp -s "$ENV_TEMPLATE" "$ENV_TARGET"; then
    echo "ERROR: .env.example copy verification failed" >&2
    exit 1
fi

echo "Verified .env.example in deploy package."

# Record the exact files owned by this release. The updater uses the previous
# manifest to remove only obsolete application files, never local runtime data.
"$BASE_DIR/.venv/bin/python" - "$BUILD_DIR/$APP_NAME" <<'PY_RELEASE_MANIFEST'
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
manifest = root / ".zvertbot-release-manifest.json"
files = sorted(
    path.relative_to(root).as_posix()
    for path in root.rglob("*")
    if path.is_file() and path != manifest
)
manifest.write_text(
    json.dumps(
        {"schema_version": 1, "files": files},
        ensure_ascii=False,
        indent=2,
    ) + "\n",
    encoding="utf-8",
)
PY_RELEASE_MANIFEST

if [ ! -s "$BUILD_DIR/$APP_NAME/.zvertbot-release-manifest.json" ]; then
    echo "ERROR: Release ownership manifest is missing or empty." >&2
    exit 1
fi

echo "Generated release ownership manifest."


cd "$BUILD_DIR"

ARCHIVE="$OUTPUT_DIR/${APP_NAME}-deploy-${VERSION}.tar.gz"

tar -czf "$ARCHIVE" "$APP_NAME"

ARCHIVE_FILE_LIST="$BUILD_DIR/archive-files.txt"
if ! tar -tzf "$ARCHIVE" > "$ARCHIVE_FILE_LIST"; then
    echo "ERROR: Unable to read deployment archive file list." >&2
    exit 1
fi

if ! grep -Fx -- "$APP_NAME/data/__init__.py" "$ARCHIVE_FILE_LIST" >/dev/null; then
    echo "ERROR: data/__init__.py missing from deploy archive" >&2
    exit 1
fi

echo "Verified data/__init__.py inside deploy archive."

if ! grep -Fx -- "$APP_NAME/deploy/botinstaller/.env.example" "$ARCHIVE_FILE_LIST" >/dev/null; then
    echo "ERROR: .env.example is missing from deploy archive" >&2
    exit 1
fi

echo "Verified .env.example inside deploy archive."

if ! grep -Fx -- "$APP_NAME/requirements.lock" "$ARCHIVE_FILE_LIST" >/dev/null; then
    echo "ERROR: requirements.lock is missing from deploy archive" >&2
    exit 1
fi

echo "Verified requirements.lock inside deploy archive."

echo
echo "================================="
echo " ГОТОВО"
echo "================================="

ls -lh "$OUTPUT_DIR/${APP_NAME}-deploy-${VERSION}.tar.gz"

cp "$BASE_DIR/deploy/botinstaller/install.sh" \
"$OUTPUT_DIR/install.sh"

chmod +x "$OUTPUT_DIR/install.sh"

echo
echo "Installer:"
ls -lh "$OUTPUT_DIR/install.sh"
