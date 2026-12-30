from concurrent.futures import ThreadPoolExecutor

from core.state import (
    LAST_MAIN_MENU_MSGS,
    LAST_MY_ID_ADMIN_MSGS,
    ThreadSafeDict,
    replace_message_id,
)


def test_thread_safe_dict_wraps_nested_mappings():
    state = ThreadSafeDict()
    state[1] = {"100": 200}

    assert isinstance(state[1], ThreadSafeDict)
    assert state[1]["100"] == 200


def test_thread_safe_dict_snapshot_iteration_survives_concurrent_writes():
    state = ThreadSafeDict()

    def write_values(worker):
        for index in range(100):
            state[(worker, index)] = index
            tuple(state.items())

    with ThreadPoolExecutor(max_workers=8) as executor:
        list(executor.map(write_values, range(8)))

    assert len(state) == 800
    assert len(tuple(state.items())) == 800


def test_replace_message_id_is_scoped_to_target_chat(monkeypatch):
    monkeypatch.setitem(LAST_MAIN_MENU_MSGS, 100, 500)
    monkeypatch.setitem(LAST_MAIN_MENU_MSGS, 200, 500)
    monkeypatch.setitem(LAST_MY_ID_ADMIN_MSGS, 100, {200: 500, 300: 500})
    monkeypatch.setitem(LAST_MY_ID_ADMIN_MSGS, 200, {200: 500})

    replace_message_id(200, 500, 600)

    # A message with the same numeric ID in another chat must not be changed.
    assert LAST_MAIN_MENU_MSGS[100] == 500
    assert LAST_MY_ID_ADMIN_MSGS[100][300] == 500
    assert LAST_MY_ID_ADMIN_MSGS[200][200] == 600

    # The target chat is updated in flat state and in nested admin state.
    assert LAST_MAIN_MENU_MSGS[200] == 600
    assert LAST_MY_ID_ADMIN_MSGS[100][200] == 600
