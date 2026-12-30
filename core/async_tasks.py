"""Lifecycle management for long-running asyncio background tasks.

The supervisor owns only application-level coroutine tasks. It does not wrap
blocking functions; those must be moved to async APIs or bounded executors.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from logging import Logger
from typing import Any

from utils.logger import logger as default_logger


TaskFactory = Callable[[], Awaitable[Any]]


class AsyncTaskSupervisor:
    """Own named background tasks and provide bounded, observable shutdown."""

    def __init__(self, task_logger: Logger | None = None) -> None:
        self._logger = task_logger or default_logger
        self._tasks: dict[str, asyncio.Task[Any]] = {}
        self._closing = False

    @property
    def active_tasks(self) -> tuple[str, ...]:
        """Return a stable snapshot of currently owned, unfinished tasks."""
        return tuple(
            sorted(name for name, task in self._tasks.items() if not task.done())
        )

    def start(self, name: str, factory: TaskFactory) -> asyncio.Task[Any]:
        """Start one named coroutine, rejecting duplicates and late submissions."""
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Task name must be a non-empty string")
        if not callable(factory):
            raise TypeError("Task factory must be callable")
        if self._closing:
            raise RuntimeError("Async task supervisor is shutting down")

        existing = self._tasks.get(name)
        if existing is not None and not existing.done():
            raise ValueError(f"Background task {name!r} is already running")

        coroutine = factory()
        if not asyncio.iscoroutine(coroutine) and not isinstance(
            coroutine, Awaitable
        ):
            raise TypeError("Task factory must return an awaitable")

        task = asyncio.create_task(coroutine, name=name)
        self._tasks[name] = task
        task.add_done_callback(lambda completed: self._on_done(name, completed))
        return task

    def _on_done(self, name: str, task: asyncio.Task[Any]) -> None:
        if self._tasks.get(name) is task:
            self._tasks.pop(name, None)

        if task.cancelled():
            self._logger.debug("async_task.cancelled | task=%s", name)
            return

        exception = task.exception()
        if exception is not None:
            self._logger.error(
                "async_task.failed | task=%s",
                name,
                exc_info=(
                    type(exception),
                    exception,
                    exception.__traceback__,
                ),
            )

    async def shutdown(self, timeout: float = 10.0) -> tuple[str, ...]:
        """Cancel owned tasks and return names that ignored cancellation.

        The timeout bounds application shutdown. A coroutine that suppresses
        cancellation is reported to the caller instead of blocking forever.
        """
        if timeout < 0:
            raise ValueError("Shutdown timeout must not be negative")

        self._closing = True
        tasks = tuple(task for task in self._tasks.values() if not task.done())
        for task in tasks:
            task.cancel()

        if not tasks:
            return ()

        _, pending = await asyncio.wait(tasks, timeout=timeout)
        return tuple(sorted(task.get_name() for task in pending))
