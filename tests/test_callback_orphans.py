"""
Диагностический аудит сиротских callback-маршрутов.

Показывает:
1. exact callback, зарегистрированный в CALLBACK_HANDLERS,
   но не найденный среди callback_data в исходном коде;
2. prefix из PREFIX_HANDLERS, для которого не найден
   ни один callback_data с таким prefix.

Тест пока НЕ падает из-за найденных кандидатов.
Цель — сначала классифицировать реальные legacy-маршруты.
"""

from __future__ import annotations

import ast
from pathlib import Path

from core.callback_router import all_callbacks, all_prefixes

ROOT = Path(__file__).resolve().parents[1]

SCAN_DIRS = (
    ROOT / "ui",
    ROOT / "handlers",
    ROOT / "services",
    ROOT / "core",
)


def _python_files():
    for directory in SCAN_DIRS:
        if not directory.exists():
            continue

        yield from (
            path
            for path in directory.rglob("*.py")
            if "__pycache__" not in path.parts
            and path != ROOT / "core" / "callback_router.py"
        )


_MODULE_CONSTANT_CACHE = {}
_MODULE_TREE_CACHE = {}


def _module_constant_value(module: str, name: str, seen=None) -> str | None:
    """Resolve a string constant through absolute imports and re-exports."""
    cache_key = (module, name)
    if cache_key in _MODULE_CONSTANT_CACHE:
        return _MODULE_CONSTANT_CACHE[cache_key]

    seen = set() if seen is None else seen
    if cache_key in seen:
        return None
    seen.add(cache_key)

    module_path = ROOT.joinpath(*module.split(".")).with_suffix(".py")
    if not module_path.is_file():
        return None

    tree = _MODULE_TREE_CACHE.get(module)
    if tree is None:
        tree = ast.parse(
            module_path.read_text(encoding="utf-8"),
            filename=str(module_path),
        )
        _MODULE_TREE_CACHE[module] = tree

    local_constants = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target = node.targets[0]
        if (
            isinstance(target, ast.Name)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        ):
            local_constants[target.id] = node.value.value

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name) and target.id == name:
                value = _callback_prefix(node.value, local_constants)
                if value is not None:
                    _MODULE_CONSTANT_CACHE[cache_key] = value
                    return value

        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if node.target.id == name and node.value is not None:
                value = _callback_prefix(node.value, local_constants)
                if value is not None:
                    _MODULE_CONSTANT_CACHE[cache_key] = value
                    return value

        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            for alias in node.names:
                if (alias.asname or alias.name) == name and alias.name != "*":
                    value = _module_constant_value(
                        node.module,
                        alias.name,
                        seen,
                    )
                    if value is not None:
                        _MODULE_CONSTANT_CACHE[cache_key] = value
                        return value

    _MODULE_CONSTANT_CACHE[cache_key] = None
    return None


def _collect_string_constants(tree: ast.AST) -> dict[str, str]:
    constants = {}

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if (
                isinstance(target, ast.Name)
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)
            ):
                constants[target.id] = node.value.value

        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            for alias in node.names:
                if alias.name == "*":
                    continue
                value = _module_constant_value(node.module, alias.name)
                if value is not None:
                    constants[alias.asname or alias.name] = value

    return constants

def _callback_prefix(node: ast.AST, constants: dict[str, str]) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value

    if isinstance(node, ast.Name):
        return constants.get(node.id)

    if isinstance(node, ast.JoinedStr):
        result = []

        for value in node.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                result.append(value.value)
                continue

            if isinstance(value, ast.FormattedValue):
                resolved = _callback_prefix(value.value, constants)
                if resolved is not None:
                    result.append(resolved)
                    continue
                break

            break

        return "".join(result)

    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _callback_prefix(node.left, constants)
        right = _callback_prefix(node.right, constants)

        if left is None:
            return None

        return left + (right or "")

    return None


def _extract_callback_values():
    values = []

    for path in _python_files():
        tree = ast.parse(
            path.read_text(encoding="utf-8"),
            filename=str(path),
        )
        constants = _collect_string_constants(tree)

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue

            if not (
                isinstance(node.func, ast.Attribute)
                and node.func.attr == "InlineKeyboardButton"
            ):
                continue

            callback_node = next(
                (
                    keyword.value
                    for keyword in node.keywords
                    if keyword.arg == "callback_data"
                ),
                None,
            )

            if callback_node is None:
                continue

            callback_nodes = (
                (callback_node.body, callback_node.orelse)
                if isinstance(callback_node, ast.IfExp)
                else (callback_node,)
            )

            for callback_value_node in callback_nodes:
                prefix = _callback_prefix(callback_value_node, constants)

                if prefix:
                    values.append(
                        (
                            prefix,
                            str(path.relative_to(ROOT)),
                            node.lineno,
                        )
                    )

        for node in ast.walk(tree):
            if not isinstance(node, ast.Compare):
                continue

            if len(node.ops) != 1 or not isinstance(node.ops[0], ast.Eq):
                continue

            if len(node.comparators) != 1:
                continue

            left = node.left
            right = node.comparators[0]

            for callback_node in (left, right):
                prefix = _callback_prefix(callback_node, constants)

                if prefix:
                    values.append(
                        (
                            prefix,
                            str(path.relative_to(ROOT)),
                            node.lineno,
                        )
                    )
                    break

    exact_routes = set(all_callbacks())
    prefixes = tuple(all_prefixes())

    # UI factories may pass callback values through tuple/list data or helper
    # arguments rather than directly as InlineKeyboardButton(callback_data=...).
    for path in _python_files():
        if not (
            path.is_relative_to(ROOT / "handlers")
            or path.is_relative_to(ROOT / "ui")
        ):
            continue

        tree = ast.parse(
            path.read_text(encoding="utf-8"),
            filename=str(path),
        )
        constants = _collect_string_constants(tree)
        candidates = list(constants.values())
        candidates.extend(
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        )

        for value in candidates:
            if value in exact_routes or any(
                value.startswith(prefix) for prefix in prefixes
            ):
                values.append(
                    (
                        value,
                        str(path.relative_to(ROOT)),
                        1,
                    )
                )

    return values


def test_report_orphan_callback_routes():
    callback_values = _extract_callback_values()
    used = {value for value, _, _ in callback_values}

    exact_routes = set(all_callbacks())

    orphans = sorted(exact_routes - used)

    print("\n=== ORPHAN EXACT CALLBACKS ===")

    if not orphans:
        print("NONE")
    else:
        for callback in orphans:
            print(f"  {callback}")

    assert not orphans, (
        "Exact callback routes have no source references: " + ", ".join(orphans)
    )


def test_report_orphan_callback_prefixes():
    callback_values = _extract_callback_values()

    prefixes = all_prefixes()

    orphans = []

    for prefix in prefixes:
        matches = [item for item in callback_values if item[0].startswith(prefix)]

        if not matches:
            orphans.append(prefix)

    print("\n=== ORPHAN CALLBACK PREFIXES ===")

    if not orphans:
        print("NONE")
    else:
        for prefix in sorted(orphans):
            print(f"  {prefix}")

    assert not orphans, (
        "Callback prefixes have no source references: "
        + ", ".join(sorted(orphans))
    )
