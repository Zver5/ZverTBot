"""Тесты TTLDict."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from utils.ttl_dict import TTLDict


class TestTTLDict:
    def test_value_is_available_before_ttl(self):
        now = [100.0]
        data = TTLDict(ttl=30, clock=lambda: now[0])

        data["key"] = "value"
        now[0] = 129.9

        assert data["key"] == "value"
        assert data.get("key") == "value"
        assert "key" in data

    def test_value_expires_after_ttl(self):
        now = [100.0]
        data = TTLDict(ttl=30, clock=lambda: now[0])

        data["key"] = "value"
        now[0] = 130.0

        assert data.get("key") is None
        assert "key" not in data
        assert len(data) == 0

    def test_expired_value_is_removed_from_mapping(self):
        now = [100.0]
        data = TTLDict(ttl=30, clock=lambda: now[0])

        data["key"] = "value"
        now[0] = 131.0

        assert list(data.keys()) == []

    def test_pop_removes_value_and_timestamp(self):
        now = [100.0]
        data = TTLDict(ttl=30, clock=lambda: now[0])

        data["key"] = "value"

        assert data.pop("key") == "value"
        assert "key" not in data
        assert data.get("key") is None

    def test_clear_removes_values_and_timestamps(self):
        now = [100.0]
        data = TTLDict(ttl=30, clock=lambda: now[0])

        data["one"] = 1
        data["two"] = 2
        data.clear()

        assert len(data) == 0
        assert data.get("one") is None
        assert data.get("two") is None

    def test_setting_existing_key_refreshes_ttl(self):
        now = [100.0]
        data = TTLDict(ttl=30, clock=lambda: now[0])

        data["key"] = "old"
        now[0] = 120.0
        data["key"] = "new"
        now[0] = 149.9

        assert data["key"] == "new"


def test_values_returns_only_unexpired_values():
    now = [100.0]
    data = TTLDict(ttl=30, clock=lambda: now[0])

    data["one"] = 1
    data["two"] = 2

    now[0] = 130.0

    assert list(data.values()) == []


def test_values_returns_unexpired_values():
    now = [100.0]
    data = TTLDict(ttl=30, clock=lambda: now[0])

    data["one"] = 1
    data["two"] = 2

    now[0] = 120.0

    assert list(data.values()) == [1, 2]


def test_delitem_removes_value_and_timestamp():
    now = [100.0]
    data = TTLDict(ttl=30, clock=lambda: now[0])

    data["key"] = "value"
    del data["key"]

    assert "key" not in data
    assert data.get("key") is None
    assert "key" not in data._timestamps


def test_delitem_raises_key_error_for_missing_key():
    now = [100.0]
    data = TTLDict(ttl=30, clock=lambda: now[0])

    with pytest.raises(KeyError):
        del data["missing"]


def test_items_returns_unexpired_items():
    now = [100.0]
    data = TTLDict(ttl=30, clock=lambda: now[0])

    data["one"] = 1
    data["two"] = 2
    now[0] = 120.0

    assert list(data.items()) == [("one", 1), ("two", 2)]


def test_update_and_setdefault_register_ttl_timestamps():
    now = [100.0]
    data = TTLDict(ttl=30, clock=lambda: now[0])

    data.update({"one": 1}, two=2)
    assert data.setdefault("three", 3) == 3
    assert data.setdefault("one", 99) == 1
    assert set(data._timestamps) == {"one", "two", "three"}

    now[0] = 130.0
    assert len(data) == 0


def test_invalid_pop_call_does_not_remove_ttl_metadata():
    data = TTLDict()
    data["key"] = "value"
    timestamp = data._timestamps["key"]

    with pytest.raises(TypeError):
        data.pop("key", None, "extra")

    assert data["key"] == "value"
    assert data._timestamps["key"] == timestamp


def test_popitem_removes_matching_timestamp():
    data = TTLDict()
    data["key"] = "value"

    assert data.popitem() == ("key", "value")
    assert "key" not in data._timestamps


def test_mapping_views_are_stable_snapshots():
    data = TTLDict()
    data["one"] = 1
    keys = data.keys()
    items = data.items()
    values = data.values()
    iterator = iter(data)
    reverse_iterator = reversed(data)

    data["two"] = 2

    assert list(iterator) == ["one"]
    assert list(reverse_iterator) == ["one"]
    assert list(keys) == ["one"]
    assert list(items) == [("one", 1)]
    assert list(values) == [1]


def test_in_place_union_uses_ttl_assignment():
    now = [100.0]
    data = TTLDict(ttl=30, clock=lambda: now[0])

    data |= {"one": 1, "two": 2}
    assert data["one"] == 1
    assert data["two"] == 2

    now[0] = 130.0
    assert len(data) == 0


def test_fromkeys_creates_ttl_tracked_entries():
    data = TTLDict.fromkeys(("one", "two"), "value")

    assert data == {"one": "value", "two": "value"}
    assert set(data._timestamps) == {"one", "two"}


def test_ttl_must_be_positive_and_finite():
    for ttl in (0, -1, float("inf"), float("nan"), True):
        with pytest.raises(ValueError):
            TTLDict(ttl=ttl)


def test_concurrent_mapping_operations_keep_values_and_timestamps_consistent():
    data = TTLDict(ttl=3600)

    def worker(worker_id):
        for index in range(300):
            key = f"{worker_id}:{index % 16}"
            data[key] = index
            data.get(key)
            if index % 3 == 0:
                data.pop(key, None)
            if index % 5 == 0:
                tuple(data.items())
            if index % 7 == 0:
                tuple(data.keys())
            if index % 11 == 0:
                data.setdefault(key, index)

    with ThreadPoolExecutor(max_workers=8) as executor:
        list(executor.map(worker, range(8)))

    assert set(data.keys()) == set(data._timestamps)
