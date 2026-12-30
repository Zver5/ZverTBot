import ast
from pathlib import Path


def test_client_service_has_no_telegram_or_handler_dependencies():
    tree = ast.parse(
        Path("services/client_service.py").read_text(encoding="utf-8")
    )
    imported_modules = {
        node.module
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
    }
    imported_modules.update(
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    )

    assert "telebot" not in imported_modules
    assert "core.callback_prefixes" not in imported_modules
    assert "core.navigation" not in imported_modules
    assert not any(
        module and module.startswith("handlers.") for module in imported_modules
    )


def test_telegram_delivery_functions_live_outside_client_domain_service():
    service_tree = ast.parse(
        Path("services/client_service.py").read_text(encoding="utf-8")
    )
    delivery_tree = ast.parse(
        Path("handlers/client_delivery.py").read_text(encoding="utf-8")
    )

    service_functions = {
        node.name for node in service_tree.body if isinstance(node, ast.FunctionDef)
    }
    delivery_functions = {
        node.name for node in delivery_tree.body if isinstance(node, ast.FunctionDef)
    }

    assert "send_qr_or_conf" not in service_functions
    assert "show_history_action" not in service_functions
    assert {"send_qr_or_conf", "show_history_action"} <= delivery_functions
