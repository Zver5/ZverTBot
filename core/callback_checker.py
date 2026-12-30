"""Static integrity checks for callback_data expressions in project Python code."""

from __future__ import annotations

import ast
from pathlib import Path

from core.callback_router import CALLBACK_ROUTES, resolve
from utils.logger import logger

BASE_DIR = Path(__file__).resolve().parent.parent
SCAN_DIRS = ("ui", "handlers", "services", "core")

# Compatibility for constants imported by isolated scanner fixtures.
FALLBACK_CONSTANTS = {
    "CLIENT_CONF_CALLBACK_PREFIX": "client:conf:",
    "CLIENT_CONF_RU_CALLBACK_PREFIX": "client:conf_ru:",
}


def _python_files() -> list[Path]:
    files = []
    for directory_name in SCAN_DIRS:
        directory = BASE_DIR / directory_name
        if directory.exists():
            files.extend(
                path
                for path in directory.rglob("*.py")
                if "__pycache__" not in path.parts
            )
    return files


def _module_string_constants(tree: ast.Module) -> dict[str, ast.AST]:
    """Collect simple module-level string and alias assignments."""
    assignments: dict[str, ast.AST] = {}
    for statement in tree.body:
        if isinstance(statement, ast.Assign):
            for target in statement.targets:
                if isinstance(target, ast.Name):
                    assignments[target.id] = statement.value
        elif isinstance(statement, ast.AnnAssign) and isinstance(
            statement.target, ast.Name
        ):
            if statement.value is not None:
                assignments[statement.target.id] = statement.value
        elif isinstance(statement, ast.ImportFrom):
            for alias in statement.names:
                assignments[alias.asname or alias.name] = ast.Name(
                    id=alias.name, ctx=ast.Load()
                )
    return assignments


def _resolve_expression(
    node: ast.AST,
    assignments: dict[str, ast.AST],
    global_constants: dict[str, str],
    seen: set[str] | None = None,
) -> str | None:
    """Resolve a string expression without executing project code."""
    seen = set() if seen is None else seen

    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value

    if isinstance(node, ast.Name):
        name = node.id
        if name in seen:
            return None
        expression = assignments.get(name)
        if expression is not None:
            value = _resolve_expression(
                expression, assignments, global_constants, seen | {name}
            )
            if value is not None:
                return value
        return global_constants.get(name, FALLBACK_CONSTANTS.get(name))

    if isinstance(node, ast.JoinedStr):
        parts = []
        for value in node.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                parts.append(value.value)
            elif isinstance(value, ast.FormattedValue):
                resolved = _resolve_expression(
                    value.value, assignments, global_constants, seen
                )
                if resolved is None:
                    break
                parts.append(resolved)
            else:
                break
        return "".join(parts)

    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _resolve_expression(
            node.left, assignments, global_constants, seen
        )
        if left is None:
            return None
        right = _resolve_expression(
            node.right, assignments, global_constants, seen
        )
        return left + right if right is not None else left

    return None


def _collect_global_constants(files: list[Path]) -> dict[str, str]:
    """Resolve unambiguous module-level string constants across scanned files."""
    candidates: dict[str, set[str]] = {}
    for path in files:
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (OSError, SyntaxError, UnicodeError) as exc:
            logger.warning(
                "callbacks.scan.failed | file=%s | error=%s", path, exc
            )
            continue

        assignments = _module_string_constants(tree)
        for name in assignments:
            value = _resolve_expression(assignments[name], assignments, {})
            if value is not None:
                candidates.setdefault(name, set()).add(value)

    return {
        name: next(iter(values))
        for name, values in candidates.items()
        if len(values) == 1
    }


def extract_callbacks() -> set[str]:
    """Extract statically known callback values or prefixes from Python ASTs."""
    files = _python_files()
    global_constants = _collect_global_constants(files)
    callbacks: set[str] = set()

    for path in files:
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (OSError, SyntaxError, UnicodeError) as exc:
            logger.warning("callbacks.scan.failed | file=%s | error=%s", path, exc)
            callbacks.add(f"__UNRESOLVED_CALLBACK__:{path.name}")
            continue

        assignments = _module_string_constants(tree)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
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

            value = _resolve_expression(
                callback_node, assignments, global_constants
            )
            if value is None:
                callbacks.add(
                    f"__UNRESOLVED_CALLBACK__:{path.name}:{node.lineno}:"
                    f"{ast.unparse(callback_node)}"
                )
                continue
            callbacks.add(value)

    return callbacks


def normalize_dynamic_callback(value: str) -> str:
    """Return the literal prefix before the first dynamic f-string field."""
    if "{" in value:
        return value.split("{", 1)[0]
    return value


def has_prefix_handler(prefix: str) -> bool:
    """Return whether a registered prefix route accepts this callback prefix."""
    return any(
        route.prefix and prefix.startswith(route.pattern)
        for route in CALLBACK_ROUTES
    )


def check_callbacks() -> bool:
    """Check exact callback payloads and dynamic callback prefixes."""
    callbacks = extract_callbacks()
    errors = []
    real_callbacks = set()
    dynamic_callbacks = set()

    for callback in sorted(callbacks):
        if callback.startswith("__UNRESOLVED_CALLBACK__:"):
            errors.append(callback)
            continue

        # AST extraction already resolves f-strings to their static prefix.
        matching_prefix = any(
            route.prefix and callback.startswith(route.pattern)
            for route in CALLBACK_ROUTES
        )
        if matching_prefix:
            dynamic_callbacks.add(callback)
            continue

        real_callbacks.add(callback)
        if resolve(callback) is None:
            errors.append(callback)

    logger.info(
        "callbacks.check.completed | total=%s | real=%s | dynamic=%s",
        len(callbacks),
        len(real_callbacks),
        len(dynamic_callbacks),
    )

    if errors:
        logger.warning("callbacks.check.failed | count=%s", len(errors))
        for callback in errors:
            logger.warning("callbacks.check.unknown | callback=%s", callback)
        return False

    logger.info("callbacks.check.passed | total=%s", len(callbacks))
    return True


def main() -> None:
    """Run the callback check as a CLI command."""
    raise SystemExit(0 if check_callbacks() else 1)


if __name__ == "__main__":
    main()
