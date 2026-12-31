import ast
from pathlib import Path


def test_client_operation_recovery_runs_before_handlers_and_background_tasks():
    tree = ast.parse(Path("main.py").read_text(encoding="utf-8"))
    calls = [
        node.value.func.id
        for node in tree.body
        if isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Name)
    ]

    assert calls.index("recover_pending_client_rename") < calls.index(
        "recover_pending_client_delete"
    )
    assert calls.index("recover_pending_client_delete") < calls.index(
        "load_handler_modules"
    )
