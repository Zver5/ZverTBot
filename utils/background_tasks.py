"""Bounded executor for user-triggered background operations."""

from __future__ import annotations

from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from threading import BoundedSemaphore, RLock
from typing import Any, Callable

from utils.logger import logger


class BackgroundTaskManager:
    """Run deduplicated tasks with bounded worker and pending capacity."""

    def __init__(self, max_workers: int = 4, max_pending: int = 8):
        if max_workers < 1 or max_pending < 0:
            raise ValueError("Invalid background task capacity")
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="zvertbot-bg",
        )
        self._capacity = BoundedSemaphore(max_workers + max_pending)
        self._lock = RLock()
        self._tasks: dict[str, Future] = {}
        self._closed = False

    def submit(
        self,
        key: str,
        task_name: str,
        target: Callable[..., Any],
        *args: Any,
        **kwargs: Any,
    ) -> Future | None:
        """Submit a unique task, returning None when duplicate or at capacity."""
        if not isinstance(key, str) or not key:
            raise ValueError("Background task key must be a non-empty string")
        if not isinstance(task_name, str) or not task_name:
            raise ValueError("Background task name must be a non-empty string")
        if not callable(target):
            raise TypeError("Background task target must be callable")

        with self._lock:
            if self._closed or key in self._tasks:
                return None
            if not self._capacity.acquire(blocking=False):
                return None
            try:
                future = self._executor.submit(target, *args, **kwargs)
            except BaseException:
                self._capacity.release()
                raise
            self._tasks[key] = future
            future.add_done_callback(
                lambda completed: self._finish(key, task_name, completed)
            )
            return future

    def _finish(self, key: str, task_name: str, future: Future) -> None:
        with self._lock:
            if self._tasks.get(key) is future:
                self._tasks.pop(key, None)
            self._capacity.release()

        try:
            future.result()
        except CancelledError:
            logger.debug("background_task.cancelled | task=%s", task_name)
        except Exception:
            logger.exception("background_task.failed | task=%s", task_name)

    @property
    def active_count(self) -> int:
        with self._lock:
            return len(self._tasks)

    def shutdown(self, wait: bool = False) -> None:
        """Stop accepting tasks and cancel work that has not started."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self._executor.shutdown(wait=wait, cancel_futures=True)


background_task_manager = BackgroundTaskManager()


def submit_background_task(
    key: str,
    task_name: str,
    target: Callable[..., Any],
    *args: Any,
    **kwargs: Any,
) -> Future | None:
    """Submit work to the process-wide bounded background task manager."""
    return background_task_manager.submit(key, task_name, target, *args, **kwargs)


def shutdown_background_tasks(wait: bool = False) -> None:
    """Stop the shared manager during an orderly bot shutdown."""
    background_task_manager.shutdown(wait=wait)
