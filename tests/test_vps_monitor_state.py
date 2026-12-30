from pathlib import Path

from services.vps_monitor import (
    MonitorCategory,
    MonitorResult,
    MonitorState,
)
from services.vps_monitor_state import (
    MonitorStateMap,
    load_states,
    process_results,
    save_states,
    update_state,
)


def result(name: str, healthy: bool) -> MonitorResult:
    return MonitorResult(
        name=name,
        category=MonitorCategory.CRITICAL,
        healthy=healthy,
    )


def test_missing_state_file_returns_empty(tmp_path: Path):
    assert load_states(tmp_path / "state.json") == {}


def test_save_and_load_states(tmp_path: Path):
    path = tmp_path / "state.json"

    states = {
        "zvertbot": MonitorState.UP,
        "stats-http": MonitorState.DOWN,
    }

    save_states(states, path)

    assert load_states(path) == states


def test_invalid_json_is_quarantined_and_rejected(tmp_path: Path):
    import pytest

    path = tmp_path / "state.json"
    original = "{broken"
    path.write_text(original, encoding="utf-8")

    with pytest.raises(RuntimeError, match="Corrupt monitor state file"):
        load_states(path)

    preserved = list(tmp_path.glob("state.json.corrupt-*"))
    assert len(preserved) == 1
    assert preserved[0].read_text(encoding="utf-8") == original
    assert path.read_text(encoding="utf-8") == original


def test_wrong_json_root_type_is_quarantined_and_rejected(tmp_path: Path):
    import pytest

    path = tmp_path / "state.json"
    original = '["not", "an", "object"]'
    path.write_text(original, encoding="utf-8")

    with pytest.raises(RuntimeError, match="Invalid monitor state root"):
        load_states(path)

    preserved = list(tmp_path.glob("state.json.corrupt-*"))
    assert len(preserved) == 1
    assert preserved[0].read_text(encoding="utf-8") == original
    assert path.read_text(encoding="utf-8") == original


def test_process_results_does_not_overwrite_corrupt_state(tmp_path: Path):
    import pytest

    path = tmp_path / "state.json"
    original = "{broken"
    path.write_text(original, encoding="utf-8")

    with pytest.raises(RuntimeError, match="Corrupt monitor state file"):
        process_results([result("zvertbot", True)], path)

    assert path.read_text(encoding="utf-8") == original
    assert len(list(tmp_path.glob("state.json.corrupt-*"))) == 1


def test_invalid_state_values_are_quarantined_and_rejected(tmp_path: Path):
    import pytest

    path = tmp_path / "state.json"
    original = '{"zvertbot":"up","broken":"something"}'
    path.write_text(original, encoding="utf-8")

    with pytest.raises(RuntimeError, match="Invalid monitor state value"):
        load_states(path)

    preserved = list(tmp_path.glob("state.json.corrupt-*"))
    assert len(preserved) == 1
    assert preserved[0].read_text(encoding="utf-8") == original


def test_update_state_rejects_plain_dict():
    import pytest

    with pytest.raises(TypeError, match="MonitorStateMap"):
        update_state(result("zvertbot", False), {})


def test_first_up_observation_is_silent():
    states = MonitorStateMap()

    update = update_state(result("zvertbot", True), states)

    assert update.previous is None
    assert update.current == MonitorState.UP
    assert update.notify is False
    assert states["zvertbot"] == MonitorState.UP


def test_first_down_observation_is_unconfirmed_and_silent():
    states = MonitorStateMap()

    update = update_state(result("zvertbot", False), states)

    assert update.previous is None
    assert update.current == MonitorState.UP
    assert update.confirmed is False
    assert update.notify is False


def test_up_to_down_notifies_after_three_failures():
    states = MonitorStateMap({"zvertbot": MonitorState.UP})

    for _ in range(2):
        update = update_state(result("zvertbot", False), states)
        assert update.current == MonitorState.UP
        assert update.notify is False

    update = update_state(result("zvertbot", False), states)

    assert update.previous == MonitorState.UP
    assert update.current == MonitorState.DOWN
    assert update.confirmed is True
    assert update.notify is True


def test_down_to_down_is_silent():
    states = MonitorStateMap({"zvertbot": MonitorState.DOWN})

    update = update_state(result("zvertbot", False), states)

    assert update.previous == MonitorState.DOWN
    assert update.current == MonitorState.DOWN
    assert update.notify is False


def test_down_to_up_notifies_after_two_successes():
    states = MonitorStateMap({"zvertbot": MonitorState.DOWN})

    update = update_state(result("zvertbot", True), states)
    assert update.current == MonitorState.DOWN
    assert update.notify is False

    update = update_state(result("zvertbot", True), states)

    assert update.previous == MonitorState.DOWN
    assert update.current == MonitorState.UP
    assert update.confirmed is True
    assert update.notify is True


def test_up_to_up_is_silent():
    states = MonitorStateMap({"zvertbot": MonitorState.UP})

    update = update_state(result("zvertbot", True), states)

    assert update.previous == MonitorState.UP
    assert update.current == MonitorState.UP
    assert update.notify is False


def test_process_results_persists_all_states(tmp_path: Path):
    path = tmp_path / "state.json"

    updates = process_results(
        [
            result("zvertbot", True),
            result("stats-http", False),
        ],
        path,
    )

    assert [update.notify for update in updates] == [False, False]
    loaded = load_states(path)
    assert loaded == {"zvertbot": MonitorState.UP}
    assert loaded.checks["stats-http"]["down"] == 1


def test_process_results_detects_transitions(tmp_path: Path):
    path = tmp_path / "state.json"

    process_results(
        [
            result("zvertbot", True),
            result("stats-http", True),
        ],
        path,
    )

    for _ in range(2):
        updates = process_results(
            [result("zvertbot", False), result("stats-http", True)],
            path,
        )
        assert updates[0].notify is False
        assert updates[0].current == MonitorState.UP

    updates = process_results(
        [result("zvertbot", False), result("stats-http", True)],
        path,
    )
    assert updates[0].notify is True
    assert updates[0].previous == MonitorState.UP
    assert updates[0].current == MonitorState.DOWN
    assert updates[1].notify is False


def test_state_survives_monitor_restart(tmp_path: Path):
    path = tmp_path / "state.json"

    process_results([result("zvertbot", False)], path)
    process_results([result("zvertbot", False)], path)

    # The third failure confirms DOWN after reloading persisted counters.
    updates = process_results([result("zvertbot", False)], path)
    assert updates[0].previous is None
    assert updates[0].current == MonitorState.DOWN
    assert updates[0].notify is True

    updates = process_results([result("zvertbot", False)], path)
    assert updates[0].previous == MonitorState.DOWN
    assert updates[0].notify is False


def test_recovery_after_persisted_down_state(tmp_path: Path):
    path = tmp_path / "state.json"

    for _ in range(3):
        process_results([result("zvertbot", False)], path)

    updates = process_results([result("zvertbot", True)], path)
    assert updates[0].previous == MonitorState.DOWN
    assert updates[0].current == MonitorState.DOWN
    assert updates[0].notify is False

    updates = process_results([result("zvertbot", True)], path)
    assert updates[0].previous == MonitorState.DOWN
    assert updates[0].current == MonitorState.UP
    assert updates[0].notify is True


def test_skipped_service_preserves_existing_state_and_checks(tmp_path: Path):
    from services.vps_monitor_state import prepare_results

    path = tmp_path / "state.json"
    save_states({"xray": MonitorState.DOWN}, path)
    states_before = load_states(path)
    states_before.checks["xray"] = {"up": 1, "down": 2}
    save_states(states_before, path)

    updates, states = prepare_results(
        [
            MonitorResult(
                name="xray",
                category=MonitorCategory.OPTIONAL,
                healthy=False,
                skipped=True,
            )
        ],
        path,
    )

    assert updates == []
    assert states["xray"] == MonitorState.DOWN
    assert states.checks["xray"] == {"up": 1, "down": 2}


def test_skipped_service_without_previous_state_stays_uninitialized(tmp_path: Path):
    from services.vps_monitor_state import prepare_results

    path = tmp_path / "state.json"

    updates, states = prepare_results(
        [
            MonitorResult(
                name="backup",
                category=MonitorCategory.OPTIONAL,
                healthy=True,
                details="waiting for first backup",
                skipped=True,
            )
        ],
        path,
    )

    assert updates == []
    assert "backup" not in states
    assert "backup" not in states.checks
