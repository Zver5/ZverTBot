import threading
from unittest.mock import Mock

import pytest

from utils.background_tasks import BackgroundTaskManager


def test_manager_deduplicates_and_bounds_running_and_pending_tasks():
    manager = BackgroundTaskManager(max_workers=1, max_pending=1)
    started = threading.Event()
    release = threading.Event()

    def blocked_task():
        started.set()
        assert release.wait(timeout=3)

    first = manager.submit("same", "test.blocked", blocked_task)
    assert first is not None
    assert started.wait(timeout=2)

    assert manager.submit("same", "test.duplicate", lambda: None) is None
    queued = manager.submit("queued", "test.queued", lambda: "done")
    assert queued is not None
    assert manager.submit("overflow", "test.overflow", lambda: None) is None

    release.set()
    first.result(timeout=3)
    assert queued.result(timeout=3) == "done"

    next_task = manager.submit("same", "test.reused", lambda: "reused")
    assert next_task is not None
    assert next_task.result(timeout=3) == "reused"
    manager.shutdown(wait=True)


def test_manager_logs_task_exception_and_releases_capacity(monkeypatch):
    from utils import background_tasks

    logged = threading.Event()
    logger_exception = Mock(side_effect=lambda *args, **kwargs: logged.set())
    monkeypatch.setattr(background_tasks.logger, "exception", logger_exception)
    manager = BackgroundTaskManager(max_workers=1, max_pending=0)

    def fail():
        raise RuntimeError("expected task failure")

    failed = manager.submit("failure", "test.failure", fail)
    assert failed is not None
    with pytest.raises(RuntimeError, match="expected task failure"):
        failed.result(timeout=3)
    assert logged.wait(timeout=2)

    replacement = manager.submit("replacement", "test.replacement", lambda: 42)
    assert replacement is not None
    assert replacement.result(timeout=3) == 42
    logger_exception.assert_called_once()
    assert "background_task.failed" in logger_exception.call_args.args[0]
    manager.shutdown(wait=True)


def test_manager_rejects_invalid_task_arguments():
    manager = BackgroundTaskManager()
    with pytest.raises(ValueError):
        manager.submit("", "test.invalid", lambda: None)
    with pytest.raises(ValueError):
        manager.submit("key", "", lambda: None)
    with pytest.raises(TypeError):
        manager.submit("key", "test.invalid", None)
    manager.shutdown(wait=True)


def test_manager_shutdown_rejects_new_tasks():
    manager = BackgroundTaskManager()
    manager.shutdown(wait=True)

    assert manager.submit("key", "test.closed", lambda: None) is None
