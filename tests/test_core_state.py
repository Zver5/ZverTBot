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


def test_replace_message_id_updates_nested_and_flat_state_atomically(monkeypatch):
    monkeypatch.setitem(LAST_MAIN_MENU_MSGS, 100, 500)
    monkeypatch.setitem(LAST_MY_ID_ADMIN_MSGS, 100, {200: 500})

    replace_message_id(500, 600)

    assert LAST_MAIN_MENU_MSGS[100] == 600
    assert LAST_MY_ID_ADMIN_MSGS[100][200] == 600
