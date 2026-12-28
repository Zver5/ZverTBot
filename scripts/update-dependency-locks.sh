#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

PYTHON_BIN="${PYTHON:-python3}"
"$PYTHON_BIN" -m pip install --upgrade "pip==26.3.1"
"$PYTHON_BIN" -m pip install "pip-tools==7.7.0"

PIP_COMPILE_ARGS=(--resolver=backtracking --generate-hashes --constraint requirements-constraints.txt)
if [[ "${UPGRADE:-0}" == "1" ]]; then
    PIP_COMPILE_ARGS+=(--upgrade)
fi

pip-compile "${PIP_COMPILE_ARGS[@]}" --output-file=requirements.lock requirements.txt
pip-compile "${PIP_COMPILE_ARGS[@]}" --output-file=requirements-dev.lock requirements-dev.txt
