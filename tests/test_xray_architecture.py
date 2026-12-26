"""Architecture guards for the Xray configuration transaction boundary."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOTS = ("services", "handlers", "scripts", "core", "utils")
TRANSACTION_MODULE = "services/xray/config_transaction.py"


def _production_python_files():
    files = [
        path
        for directory in SOURCE_ROOTS
        for path in (ROOT / directory).rglob("*.py")
    ]
    files.append(ROOT / "main.py")
    return sorted(path for path in files if path.is_file())


def test_xray_config_writes_are_owned_by_transaction_module():
    violations = []

    for path in _production_python_files():
        relative = path.relative_to(ROOT).as_posix()
        if relative == TRANSACTION_MODULE:
            continue

        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=relative)
        except (OSError, SyntaxError) as exc:
            violations.append(f"{relative}: unable to inspect source: {exc}")
            continue

        aliases = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == (
                "services.xray.config_manager"
            ):
                aliases.update(
                    item.asname or item.name
                    for item in node.names
                    if item.name == "save_xray_config"
                )

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            function = node.func
            direct_call = isinstance(function, ast.Name) and (
                function.id == "save_xray_config" or function.id in aliases
            )
            module_call = isinstance(function, ast.Attribute) and (
                function.attr == "save_xray_config"
            )
            if direct_call or module_call:
                violations.append(
                    f"{relative}:{node.lineno}: direct save_xray_config call"
                )

    assert not violations, (
        "Xray config writes must go through apply_xray_config; "
        "save_xray_config is private to the transaction boundary:\n"
        + "\n".join(violations)
    )


def test_legacy_direct_xray_restart_helper_has_no_callers():
    references = []

    for path in _production_python_files():
        relative = path.relative_to(ROOT).as_posix()
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=relative)
        except (OSError, SyntaxError):
            continue

        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and node.id == "reload_xray":
                references.append(f"{relative}:{node.lineno}")

    assert not references, (
        "The obsolete reload_xray helper must not be used; "
        "Xray restarts belong to config_transaction:\n"
        + "\n".join(references)
    )
