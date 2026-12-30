import json

import pytest

from data import storage

# ==========================================================
# pending_bindings
# ==========================================================


def test_load_pending_bindings_creates_file(tmp_path, monkeypatch):
    test_file = tmp_path / "pending.json"

    monkeypatch.setattr(storage, "PENDING_BINDINGS", str(test_file))

    result = storage.load_pending_bindings()

    assert result == {}
    assert test_file.exists()

    with open(test_file) as f:
        assert json.load(f) == {}


def test_save_pending_bindings(tmp_path, monkeypatch):
    test_file = tmp_path / "pending.json"

    monkeypatch.setattr(storage, "PENDING_BINDINGS", str(test_file))

    data = {"123456": {"username": "ivan", "time": "2026-07-03 19:00"}}

    storage.save_pending_bindings(data)

    with open(test_file) as f:
        assert json.load(f) == data


def test_load_pending_bindings_existing_file(tmp_path, monkeypatch):
    test_file = tmp_path / "pending.json"

    expected = {"999": {"username": "alex"}}

    with open(test_file, "w") as f:
        json.dump(expected, f)

    monkeypatch.setattr(storage, "PENDING_BINDINGS", str(test_file))

    result = storage.load_pending_bindings()

    assert result == expected


# ==========================================================
# client_bindings
# ==========================================================


def test_load_client_bindings_creates_file(tmp_path, monkeypatch):
    test_file = tmp_path / "client_bindings.json"

    monkeypatch.setattr(storage, "CLIENT_BINDINGS", str(test_file))

    result = storage.load_client_bindings()

    assert result == {}
    assert test_file.exists()

    with open(test_file) as f:
        assert json.load(f) == {}


def test_save_client_bindings(tmp_path, monkeypatch):
    test_file = tmp_path / "client_bindings.json"

    monkeypatch.setattr(storage, "CLIENT_BINDINGS", str(test_file))

    data = {"123456": ["ivan", "alex"]}

    storage.save_client_bindings(data)

    with open(test_file) as f:
        assert json.load(f) == data


def test_load_client_bindings_existing_file(tmp_path, monkeypatch):
    test_file = tmp_path / "client_bindings.json"

    expected = {"999999": ["client1", "client2"]}

    with open(test_file, "w") as f:
        json.dump(expected, f)

    monkeypatch.setattr(storage, "CLIENT_BINDINGS", str(test_file))

    result = storage.load_client_bindings()

    assert result == expected


def test_load_json_preserves_corrupt_file_and_raises(tmp_path):
    test_file = tmp_path / "broken.json"
    original = "{invalid"
    test_file.write_text(original)

    with pytest.raises(storage.StorageCorruptionError, match="corrupted"):
        storage._load_json(str(test_file), {"fallback": True})

    preserved = list(tmp_path.glob("broken.json.corrupt-*"))
    assert len(preserved) == 1
    assert preserved[0].read_text() == original
    assert test_file.read_text() == original


def test_load_json_preserves_valid_json_with_wrong_root_type_and_raises(tmp_path):
    test_file = tmp_path / "wrong-root.json"
    original = '[{"unexpected": "list"}]'
    test_file.write_text(original, encoding="utf-8")

    with pytest.raises(
        storage.StorageCorruptionError,
        match="Unexpected JSON root type.*original preserved at",
    ):
        storage._load_json(str(test_file), {})

    preserved = list(tmp_path.glob("wrong-root.json.corrupt-*"))
    assert len(preserved) == 1
    assert preserved[0].read_text(encoding="utf-8") == original
    assert test_file.read_text(encoding="utf-8") == original


def test_load_json_reports_preservation_failure_for_wrong_root_type(
    tmp_path, monkeypatch
):
    test_file = tmp_path / "wrong-root.json"
    test_file.write_text("[]", encoding="utf-8")

    monkeypatch.setattr(
        storage,
        "_preserve_corrupt_file",
        lambda path: None,
    )

    with pytest.raises(
        storage.StorageCorruptionError,
        match="failed to preserve original file",
    ):
        storage._load_json(str(test_file), {})

    assert test_file.read_text(encoding="utf-8") == "[]"


def test_write_json_unlocked_delegates_to_shared_atomic_writer(
    monkeypatch, tmp_path
):
    test_file = tmp_path / "data.json"
    calls = []

    def fake_atomic_write(path, content, *, mode=None):
        calls.append((Path(path), content, mode))

    monkeypatch.setattr(storage, "atomic_write", fake_atomic_write)

    storage._write_json_unlocked(test_file, {"value": 1})

    assert calls == [
        (test_file, json.dumps({"value": 1}, indent=2, ensure_ascii=False), 0o600)
    ]


def test_save_json_propagates_shared_atomic_writer_failure(monkeypatch, tmp_path):
    test_file = tmp_path / "data.json"

    def fail_atomic_write(*_args, **_kwargs):
        raise OSError("atomic replace failed")

    monkeypatch.setattr(storage, "atomic_write", fail_atomic_write)

    with pytest.raises(OSError, match="atomic replace failed"):
        storage._save_json(str(test_file), {"value": 1})


def test_save_tickets_delegates_to_save_json(monkeypatch):
    calls = []

    def mock_save(path, data):
        calls.append((path, data))

    monkeypatch.setattr(storage, "_save_json", mock_save)

    data = {"ticket": "value"}
    storage.save_tickets(data)

    assert calls == [(storage.TICKETS_JSON, data)]


def test_save_awg_registry_delegates_to_save_json(monkeypatch):
    calls = []

    def mock_save(path, data):
        calls.append((path, data))

    monkeypatch.setattr(storage, "_save_json", mock_save)

    data = {"client": "value"}
    storage.save_awg_registry(data)

    assert calls == [(storage.AWG_USERS_JSON, data)]


def test_load_stats_rejects_unexpected_root_type(monkeypatch):
    monkeypatch.setattr(storage, "_load_json", lambda path, default: [])

    with pytest.raises(storage.StorageCorruptionError):
        storage.load_stats()


def test_save_history_limits_to_last_100_entries(monkeypatch):
    calls = []

    monkeypatch.setattr(
        storage,
        "_save_json",
        lambda path, data: calls.append((path, data)),
    )

    history = list(range(150))

    storage.save_history(history)

    assert calls == [(storage.BOT_HISTORY, list(range(50, 150)))]


def test_load_history_passes_custom_path_to_load_json(monkeypatch):
    calls = []

    monkeypatch.setattr(
        storage,
        "_load_json",
        lambda path, default: calls.append((path, default)) or ["event"],
    )

    result = storage.load_history("/tmp/custom-history.json")

    assert result == ["event"]
    assert calls == [("/tmp/custom-history.json", [])]


def test_save_json_uses_stable_sidecar_lock(tmp_path):
    test_file = tmp_path / "data.json"
    storage._save_json(str(test_file), {"value": 1})

    lock_file = tmp_path / ".data.json.lock"
    assert lock_file.exists()
    assert json.loads(test_file.read_text()) == {"value": 1}


def test_update_json_prevents_lost_updates_between_threads(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    test_file = tmp_path / "counter.json"

    def increment_many(_):
        for _ in range(10):
            storage.update_json(
                test_file,
                {"count": 0},
                lambda current: {"count": current["count"] + 1},
            )

    with ThreadPoolExecutor(max_workers=6) as executor:
        list(executor.map(increment_many, range(6)))

    assert json.loads(test_file.read_text()) == {"count": 60}
