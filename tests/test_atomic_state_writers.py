import json
from pathlib import Path

import pytest

from services import (
    cheburcheck_monitor,
    update_checker,
    vps_monitor_incidents,
    vps_monitor_state,
)
from services.vps_monitor import MonitorState


@pytest.mark.parametrize(
    ("module", "save", "payload"),
    [
        (
            vps_monitor_state,
            lambda path: vps_monitor_state.save_states(
                {"zvertbot": MonitorState.UP}, path
            ),
            {
                "version": 2,
                "states": {"zvertbot": "up"},
                "checks": {},
            },
        ),
        (
            vps_monitor_incidents,
            lambda path: vps_monitor_incidents.save_incident_data(
                {"version": 1, "active": {}, "history": []}, path
            ),
            {"version": 1, "active": {}, "history": []},
        ),
        (
            cheburcheck_monitor,
            lambda path: cheburcheck_monitor._save({"blocked": True}, path),
            {"blocked": True},
        ),
    ],
)
def test_persistent_json_writer_delegates_to_shared_atomic_write(
    monkeypatch, tmp_path, module, save, payload
):
    calls = []

    def fake_atomic_write(path, content):
        calls.append((Path(path), content))

    monkeypatch.setattr(module, "atomic_write", fake_atomic_write)
    target = tmp_path / "state.json"

    save(target)

    assert calls == [
        (
            target,
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        )
    ]


def test_update_checker_uses_shared_atomic_writer(monkeypatch, tmp_path):
    calls = []
    target = tmp_path / "update_state.json"
    monkeypatch.setattr(update_checker, "STATE_FILE", target)
    monkeypatch.setattr(
        update_checker,
        "atomic_write",
        lambda path, content: calls.append((Path(path), content)),
    )
    state = {"installed_version": "2.2.9", "available_version": None}

    update_checker._save_state(state)

    assert calls == [
        (
            target,
            json.dumps(state, ensure_ascii=False, indent=2),
        )
    ]
