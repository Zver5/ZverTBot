"""Tests for the isolated aiogram runtime foundation."""

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from aiogram import Bot, Dispatcher

from core.async_app import create_bot, create_dispatcher, start_polling


def test_create_bot_uses_injected_token_without_network_io():
    bot = create_bot("123456:TEST_TOKEN")

    try:
        assert isinstance(bot, Bot)
        assert bot.token == "123456:TEST_TOKEN"
    finally:
        asyncio.run(bot.session.close())


@pytest.mark.parametrize("token", ["", " ", None])
def test_create_bot_rejects_empty_token(token):
    if token is None:
        with pytest.raises((RuntimeError, ValueError)):
            create_bot(token)
        return

    with pytest.raises(ValueError, match="non-empty"):
        create_bot(token)


def test_create_dispatcher_returns_isolated_dispatcher():
    dispatcher = create_dispatcher()

    assert isinstance(dispatcher, Dispatcher)
    assert dispatcher.sub_routers == []


def test_start_polling_uses_registered_update_types_and_closes_session():
    async def scenario():
        bot = Mock(spec=Bot)
        dispatcher = Dispatcher()
        dispatcher.resolve_used_update_types = Mock(return_value=["message"])
        dispatcher.start_polling = AsyncMock()

        await start_polling(bot, dispatcher)

        dispatcher.start_polling.assert_awaited_once_with(
            bot,
            allowed_updates=["message"],
            close_bot_session=True,
        )

    asyncio.run(scenario())
