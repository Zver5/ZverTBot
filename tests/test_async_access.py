"""Regression tests for asynchronous administrator actor checks."""

import asyncio
from types import SimpleNamespace


import core.async_access as access


class FakeBot:
    def __init__(self, status="administrator", *, delay=0):
        self.status = status
        self.delay = delay
        self.calls = 0

    async def get_chat_member(self, chat_id, user_id):
        self.calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        if isinstance(self.status, Exception):
            raise self.status
        return SimpleNamespace(status=self.status)


def test_private_admin_chat_does_not_call_telegram():
    async def scenario():
        access.ADMIN_CHATS[:] = ["100"]
        bot = FakeBot()
        assert await access.is_admin_actor(100, 100, bot) is True
        assert bot.calls == 0

    asyncio.run(scenario())


def test_non_allowlisted_chat_and_missing_actor_fail_closed():
    async def scenario():
        access.ADMIN_CHATS[:] = ["100"]
        bot = FakeBot()
        assert await access.is_admin_actor(200, 200, bot) is False
        assert await access.is_admin_actor(100, None, bot) is False
        assert bot.calls == 0

    asyncio.run(scenario())


def test_group_admin_is_checked_and_positive_result_cached():
    async def scenario():
        access.ADMIN_CHATS[:] = ["-100"]
        await access.clear_admin_actor_cache()
        bot = FakeBot("administrator")

        assert await access.is_admin_actor(-100, 42, bot) is True
        bot.status = "member"
        assert await access.is_admin_actor(-100, 42, bot) is True
        assert bot.calls == 1

    asyncio.run(scenario())


def test_non_admin_and_api_errors_are_not_cached():
    async def scenario():
        access.ADMIN_CHATS[:] = ["-200"]
        await access.clear_admin_actor_cache()
        bot = FakeBot("member")

        assert await access.is_admin_actor(-200, 42, bot) is False
        bot.status = "creator"
        assert await access.is_admin_actor(-200, 42, bot) is True
        assert bot.calls == 2

        await access.clear_admin_actor_cache()
        failed_bot = FakeBot(RuntimeError("Telegram unavailable"))
        assert await access.is_admin_actor(-200, 43, failed_bot) is False
        failed_bot.status = "administrator"
        assert await access.is_admin_actor(-200, 43, failed_bot) is True
        assert failed_bot.calls == 2

    asyncio.run(scenario())


def test_concurrent_cache_misses_share_one_telegram_request():
    async def scenario():
        access.ADMIN_CHATS[:] = ["-300"]
        await access.clear_admin_actor_cache()
        bot = FakeBot("administrator", delay=0.02)

        results = await asyncio.gather(
            *(access.is_admin_actor(-300, 77, bot) for _ in range(12))
        )

        assert results == [True] * 12
        assert bot.calls == 1

    asyncio.run(scenario())


def test_inflight_limit_fails_closed(monkeypatch):
    async def scenario():
        access.ADMIN_CHATS[:] = ["-400"]
        await access.clear_admin_actor_cache()
        monkeypatch.setattr(access, "_ADMIN_ACTOR_MAX_INFLIGHT", 0)
        bot = FakeBot()

        assert await access.is_admin_actor(-400, 88, bot) is False
        assert bot.calls == 0

    asyncio.run(scenario())


def test_follower_timeout_fails_closed(monkeypatch):
    async def scenario():
        access.ADMIN_CHATS[:] = ["-500"]
        await access.clear_admin_actor_cache()
        monkeypatch.setattr(access, "_ADMIN_ACTOR_SINGLE_FLIGHT_WAIT_SECONDS", 0.001)
        bot = FakeBot("administrator", delay=0.05)

        results = await asyncio.gather(
            access.is_admin_actor(-500, 99, bot),
            access.is_admin_actor(-500, 99, bot),
        )

        assert results.count(True) == 1
        assert results.count(False) == 1
        assert bot.calls == 1

    asyncio.run(scenario())


def test_cache_clear_invalidates_an_inflight_positive_result():
    async def scenario():
        access.ADMIN_CHATS[:] = ["-600"]
        await access.clear_admin_actor_cache()
        started = asyncio.Event()
        release = asyncio.Event()

        class DelayedBot(FakeBot):
            async def get_chat_member(self, chat_id, user_id):
                self.calls += 1
                started.set()
                await release.wait()
                return SimpleNamespace(status="administrator")

        bot = DelayedBot()
        check = asyncio.create_task(access.is_admin_actor(-600, 101, bot))
        await started.wait()
        await access.clear_admin_actor_cache()
        release.set()

        assert await check is False
        assert await access.is_admin_actor(-600, 101, bot) is True
        assert bot.calls == 2

    asyncio.run(scenario())
