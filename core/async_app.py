"""Factories for the new aiogram runtime.

This module deliberately has no import-time Bot or Dispatcher instances.
The legacy runtime remains the production entry point until handler migration
and the complete regression gate are finished.
"""

from __future__ import annotations

from aiogram import Bot, Dispatcher


MAX_CONCURRENT_UPDATES = 16
TASKS_SHUTDOWN_TIMEOUT = 30


def create_bot(token: str | None = None) -> Bot:
    """Create an aiogram Bot without performing network I/O."""
    if token is None:
        from config.secrets import BOT_TOKEN

        token = BOT_TOKEN

    if not isinstance(token, str) or not token.strip():
        raise ValueError("A non-empty Telegram bot token is required")

    return Bot(token=token.strip())


def create_dispatcher() -> Dispatcher:
    """Create an isolated Dispatcher; routers are attached by the app factory."""
    return Dispatcher()


async def start_polling(bot: Bot, dispatcher: Dispatcher) -> None:
    """Run polling and let Dispatcher close the Bot session on shutdown."""
    await dispatcher.start_polling(
        bot,
        allowed_updates=dispatcher.resolve_used_update_types(),
        close_bot_session=True,
        tasks_concurrency_limit=MAX_CONCURRENT_UPDATES,
        tasks_shutdown_timeout=TASKS_SHUTDOWN_TIMEOUT,
    )
