"""
Тесты для core/access.py — проверка прав доступа.
"""

from unittest.mock import Mock

from core import access

# Тестовые chat_id администраторов
ADMIN_TEST_CHAT = "ADMIN_TEST_CHAT"
ADMIN_TEST_CHAT_2 = "ADMIN_TEST_CHAT_2"


# ==========================================================
# is_admin
# ==========================================================


def test_is_admin_true(monkeypatch):
    """Админский chat_id должен возвращать True"""
    monkeypatch.setattr(access, "ADMIN_CHATS", [ADMIN_TEST_CHAT, ADMIN_TEST_CHAT_2])

    assert access.is_admin(ADMIN_TEST_CHAT) is True


def test_is_admin_second_admin(monkeypatch):
    """Второй админ тоже должен иметь доступ"""
    monkeypatch.setattr(access, "ADMIN_CHATS", [ADMIN_TEST_CHAT, ADMIN_TEST_CHAT_2])

    assert access.is_admin(ADMIN_TEST_CHAT_2) is True


def test_is_admin_false(monkeypatch):
    """Обычный chat_id должен возвращать False"""
    monkeypatch.setattr(access, "ADMIN_CHATS", [ADMIN_TEST_CHAT, ADMIN_TEST_CHAT_2])

    assert access.is_admin(999999) is False


def test_is_admin_string_comparison(monkeypatch):
    """ADMIN_CHATS сравнивается как строки"""
    monkeypatch.setattr(access, "ADMIN_CHATS", [ADMIN_TEST_CHAT])

    assert access.is_admin("ADMIN_TEST_CHAT") is True


# ==========================================================
# is_client
# ==========================================================


def test_is_client_true(monkeypatch):
    """Привязанный клиент должен возвращать True"""
    fake_bindings = {"123456": ["user1"]}
    monkeypatch.setattr(access, "load_client_bindings", lambda: fake_bindings)
    assert access.is_client(123456) is True


def test_is_client_false(monkeypatch):
    """Непривязанный клиент должен возвращать False"""
    fake_bindings = {"123456": ["user1"]}
    monkeypatch.setattr(access, "load_client_bindings", lambda: fake_bindings)
    assert access.is_client(999999) is False


def test_is_client_empty_bindings(monkeypatch):
    """Пустые bindings должны возвращать False"""
    monkeypatch.setattr(access, "load_client_bindings", dict)
    assert access.is_client(123456) is False


def test_is_client_string_key(monkeypatch):
    """Ключ в bindings — строка (chat_id как строка)"""
    fake_bindings = {"123456": ["user1"]}
    monkeypatch.setattr(access, "load_client_bindings", lambda: fake_bindings)
    assert access.is_client("123456") is True


def test_get_client_accounts_single_account(monkeypatch):
    """Одиночный аккаунт должен быть преобразован в список."""
    monkeypatch.setattr(
        access,
        "load_client_bindings",
        lambda: {"123456": "user1"},
    )

    assert access.get_client_accounts(123456) == ["user1"]


def test_is_admin_actor_allows_configured_private_admin_chat(monkeypatch):
    monkeypatch.setattr(access, "ADMIN_CHATS", ["12345"])
    bot = Mock()

    assert access.is_admin_actor(12345, 12345, bot) is True
    bot.get_chat_member.assert_not_called()


def test_is_admin_actor_requires_actual_group_admin_role(monkeypatch):
    monkeypatch.setattr(access, "ADMIN_CHATS", ["-100123"])
    bot = Mock()
    bot.get_chat_member.return_value.status = "administrator"

    assert access.is_admin_actor(-100123, 456, bot) is True
    bot.get_chat_member.assert_called_once_with(-100123, 456)


def test_is_admin_actor_allows_group_creator(monkeypatch):
    monkeypatch.setattr(access, "ADMIN_CHATS", ["-100123"])
    bot = Mock()
    bot.get_chat_member.return_value.status = "creator"

    assert access.is_admin_actor(-100123, 456, bot) is True


def test_is_admin_actor_denies_regular_group_member(monkeypatch):
    monkeypatch.setattr(access, "ADMIN_CHATS", ["-100123"])
    bot = Mock()
    bot.get_chat_member.return_value.status = "member"

    assert access.is_admin_actor(-100123, 456, bot) is False


def test_is_admin_actor_fails_closed_when_telegram_check_errors(monkeypatch):
    monkeypatch.setattr(access, "ADMIN_CHATS", ["-100123"])
    bot = Mock()
    bot.get_chat_member.side_effect = RuntimeError("Telegram unavailable")

    assert access.is_admin_actor(-100123, 456, bot) is False


def test_is_admin_actor_denies_unconfigured_chat_without_api_call(monkeypatch):
    monkeypatch.setattr(access, "ADMIN_CHATS", ["12345"])
    bot = Mock()

    assert access.is_admin_actor(-100123, 456, bot) is False
    bot.get_chat_member.assert_not_called()


def test_is_admin_actor_caches_positive_group_membership(monkeypatch):
    monkeypatch.setattr(access, "ADMIN_CHATS", ["-100123"])
    access.clear_admin_actor_cache()
    bot = Mock()
    bot.get_chat_member.return_value.status = "administrator"

    assert access.is_admin_actor(-100123, 456, bot) is True
    assert access.is_admin_actor(-100123, 456, bot) is True
    bot.get_chat_member.assert_called_once_with(-100123, 456)


def test_is_admin_actor_cache_expires_after_short_ttl(monkeypatch):
    monkeypatch.setattr(access, "ADMIN_CHATS", ["-100123"])
    access.clear_admin_actor_cache()
    now = [100.0]
    monkeypatch.setattr(access.time, "monotonic", lambda: now[0])
    bot = Mock()
    bot.get_chat_member.return_value.status = "administrator"

    assert access.is_admin_actor(-100123, 456, bot) is True
    now[0] += access._ADMIN_ACTOR_CACHE_TTL_SECONDS + 0.1
    assert access.is_admin_actor(-100123, 456, bot) is True
    assert bot.get_chat_member.call_count == 2


def test_is_admin_actor_does_not_cache_regular_members(monkeypatch):
    monkeypatch.setattr(access, "ADMIN_CHATS", ["-100123"])
    access.clear_admin_actor_cache()
    bot = Mock()
    bot.get_chat_member.return_value.status = "member"

    assert access.is_admin_actor(-100123, 456, bot) is False
    assert access.is_admin_actor(-100123, 456, bot) is False
    assert bot.get_chat_member.call_count == 2


def test_is_admin_actor_does_not_cache_telegram_errors(monkeypatch):
    monkeypatch.setattr(access, "ADMIN_CHATS", ["-100123"])
    access.clear_admin_actor_cache()
    bot = Mock()
    bot.get_chat_member.side_effect = RuntimeError("Telegram unavailable")

    assert access.is_admin_actor(-100123, 456, bot) is False
    assert access.is_admin_actor(-100123, 456, bot) is False
    assert bot.get_chat_member.call_count == 2


def test_admin_actor_cache_is_bounded(monkeypatch):
    monkeypatch.setattr(access, "ADMIN_CHATS", ["-100123"])
    monkeypatch.setattr(access, "_ADMIN_ACTOR_CACHE_MAX_ENTRIES", 2)
    access.clear_admin_actor_cache()
    bot = Mock()
    bot.get_chat_member.return_value.status = "administrator"

    for user_id in (1, 2, 3):
        assert access.is_admin_actor(-100123, user_id, bot) is True

    assert len(access._admin_actor_cache) == 2



def test_admin_actor_deduplicates_concurrent_telegram_api_checks():
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from types import SimpleNamespace
    from unittest.mock import Mock, patch

    from core.access import clear_admin_actor_cache, is_admin_actor

    clear_admin_actor_cache()
    entered = threading.Event()
    release = threading.Event()
    bot = Mock()

    def get_member(chat_id, user_id):
        entered.set()
        assert release.wait(timeout=2)
        return SimpleNamespace(status="administrator")

    bot.get_chat_member.side_effect = get_member

    with patch("core.access.is_admin", return_value=True):
        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(is_admin_actor, "-100123", "456", bot)
            assert entered.wait(timeout=1)
            second = executor.submit(is_admin_actor, "-100123", "456", bot)
            release.set()
            assert first.result(timeout=2) is True
            assert second.result(timeout=2) is True

    assert bot.get_chat_member.call_count == 1
    clear_admin_actor_cache()


def test_admin_actor_singleflight_waiter_fails_closed_after_timeout(monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from types import SimpleNamespace
    from unittest.mock import Mock, patch

    from core import access

    access.clear_admin_actor_cache()
    monkeypatch.setattr(access, "_ADMIN_ACTOR_SINGLE_FLIGHT_WAIT_SECONDS", 0.01)
    entered = threading.Event()
    release = threading.Event()
    bot = Mock()

    def get_member(chat_id, user_id):
        entered.set()
        assert release.wait(timeout=2)
        return SimpleNamespace(status="administrator")

    bot.get_chat_member.side_effect = get_member

    with patch("core.access.is_admin", return_value=True):
        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(access.is_admin_actor, "-100456", "789", bot)
            assert entered.wait(timeout=1)
            second = executor.submit(access.is_admin_actor, "-100456", "789", bot)
            assert second.result(timeout=1) is False
            release.set()
            assert first.result(timeout=2) is True

    assert bot.get_chat_member.call_count == 1
    access.clear_admin_actor_cache()
