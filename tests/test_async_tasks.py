"""Tests for asyncio background-task ownership and shutdown."""

import asyncio

import pytest

from core.async_tasks import AsyncTaskSupervisor


def test_supervisor_tracks_and_releases_completed_task():
    async def scenario():
        supervisor = AsyncTaskSupervisor()
        task = supervisor.start("quick-task", lambda: asyncio.sleep(0))
        assert supervisor.active_tasks == ("quick-task",)

        await task
        await asyncio.sleep(0)

        assert supervisor.active_tasks == ()

    asyncio.run(scenario())


def test_supervisor_rejects_duplicate_running_task():
    async def scenario():
        supervisor = AsyncTaskSupervisor()
        started = asyncio.Event()

        async def worker():
            started.set()
            await asyncio.Event().wait()

        task = supervisor.start("worker", worker)
        await started.wait()

        with pytest.raises(ValueError, match="already running"):
            supervisor.start("worker", worker)

        await supervisor.shutdown()
        assert task.cancelled()

    asyncio.run(scenario())


def test_shutdown_cancels_tasks_and_prevents_new_submissions():
    async def scenario():
        supervisor = AsyncTaskSupervisor()
        started = asyncio.Event()
        stopped = asyncio.Event()

        async def worker():
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        task = supervisor.start("worker", worker)
        await started.wait()

        assert await supervisor.shutdown(timeout=1) == ()
        assert task.cancelled()
        assert stopped.is_set()
        assert supervisor.active_tasks == ()

        with pytest.raises(RuntimeError, match="shutting down"):
            supervisor.start("late-task", lambda: asyncio.sleep(0))

    asyncio.run(scenario())


def test_shutdown_reports_task_that_suppresses_cancellation():
    async def scenario():
        supervisor = AsyncTaskSupervisor()
        started = asyncio.Event()
        release = asyncio.Event()

        async def stubborn_worker():
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                await release.wait()

        task = supervisor.start("stubborn", stubborn_worker)
        await started.wait()

        assert await supervisor.shutdown(timeout=0) == ("stubborn",)
        release.set()
        await task

    asyncio.run(scenario())


def test_shutdown_rejects_negative_timeout():
    async def scenario():
        supervisor = AsyncTaskSupervisor()
        with pytest.raises(ValueError, match="must not be negative"):
            await supervisor.shutdown(timeout=-1)

    asyncio.run(scenario())


def test_supervisor_validates_task_name_and_factory():
    async def scenario():
        supervisor = AsyncTaskSupervisor()

        with pytest.raises(ValueError, match="non-empty string"):
            supervisor.start(" ", lambda: asyncio.sleep(0))

        with pytest.raises(TypeError, match="factory must be callable"):
            supervisor.start("invalid-factory", None)

        with pytest.raises(TypeError, match="must return an awaitable"):
            supervisor.start("invalid-awaitable", lambda: None)

        assert supervisor.active_tasks == ()

    asyncio.run(scenario())
