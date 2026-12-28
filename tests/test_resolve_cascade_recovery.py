from types import SimpleNamespace
from unittest.mock import Mock

import scripts.resolve_cascade_recovery as resolver


def test_resolver_refuses_to_clear_journal_while_bot_service_is_active(monkeypatch):
    monkeypatch.setattr(
        resolver.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(stdout="active\n"),
    )
    load = Mock(return_value={"chain_id": "chain-123"})
    clear = Mock()
    monkeypatch.setattr(resolver, "load_pending_cascade_recovery", load)
    monkeypatch.setattr(resolver, "clear_pending_cascade_recovery", clear)

    assert resolver.main() == 1
    load.assert_called_once()
    clear.assert_not_called()


def test_resolver_requires_stopped_service_before_manual_acknowledgement(
    monkeypatch,
):
    record = {
        "operation_id": "a" * 32,
        "chain_id": "chain-123",
        "status": "in_progress",
    }
    monkeypatch.setattr(
        resolver.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(stdout="inactive\n"),
    )
    monkeypatch.setattr(resolver, "load_pending_cascade_recovery", lambda: record)
    clear = Mock()
    monkeypatch.setattr(resolver, "clear_pending_cascade_recovery", clear)
    monkeypatch.setattr("builtins.input", lambda prompt: "RESOLVE chain-123")

    assert resolver.main() == 0
    clear.assert_called_once_with("a" * 32, "chain-123")


def test_resolver_returns_when_no_journal_exists_without_stopping_service(
    monkeypatch,
):
    load = Mock(return_value=None)
    run = Mock()
    monkeypatch.setattr(resolver, "load_pending_cascade_recovery", load)
    monkeypatch.setattr(resolver.subprocess, "run", run)

    assert resolver.main() == 0
    load.assert_called_once()
    run.assert_not_called()
