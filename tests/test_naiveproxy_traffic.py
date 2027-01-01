import json

import pytest

from services.naiveproxy.traffic import collect_access_log_traffic


def _event(user, upload, download):
    return json.dumps(
        {"user_id": user, "bytes_read": upload, "size": download, "status": 200}
    )


def test_rename_naiveproxy_traffic_user_preserves_offsets_and_counters(monkeypatch):
    from services.naiveproxy import traffic

    state = {
        "files": {"123": 456},
        "clients": {"alice": {"uplink": 100, "downlink": 250}},
    }
    saved = []
    monkeypatch.setattr(traffic, "collect_access_log_traffic", lambda *_args: None)
    monkeypatch.setattr(traffic, "load_naiveproxy_traffic_state", lambda: state)
    monkeypatch.setattr(
        traffic,
        "save_naiveproxy_traffic_state",
        lambda current: saved.append(current.copy()),
    )

    assert traffic.rename_naiveproxy_traffic_user("alice", "bob") is True

    assert state == {
        "files": {"123": 456},
        "clients": {"bob": {"uplink": 100, "downlink": 250}},
    }
    assert saved == [state]


def test_rename_naiveproxy_traffic_user_merges_events_written_during_reload(
    monkeypatch,
):
    from services.naiveproxy import traffic

    state = {
        "files": {"123": 789},
        "clients": {
            "alice": {"uplink": 100, "downlink": 250},
            "bob": {"uplink": 5, "downlink": 10},
        },
    }
    saved = []
    monkeypatch.setattr(traffic, "collect_access_log_traffic", lambda *_args: None)
    monkeypatch.setattr(traffic, "load_naiveproxy_traffic_state", lambda: state)
    monkeypatch.setattr(
        traffic,
        "save_naiveproxy_traffic_state",
        lambda current: saved.append(current.copy()),
    )

    assert traffic.rename_naiveproxy_traffic_user("alice", "bob") is True

    assert state == {
        "files": {"123": 789},
        "clients": {"bob": {"uplink": 105, "downlink": 260}},
    }
    assert saved == [state]


def test_collect_access_log_traffic_is_incremental_and_cumulative(tmp_path):
    log = tmp_path / "access.log"
    state = tmp_path / "traffic-state.json"
    log.write_text(_event("alice", 100, 250) + "\n", encoding="utf-8")

    first = collect_access_log_traffic(log, state)
    assert first["alice"] == {"uplink": 100, "downlink": 250}
    stored = json.loads(state.read_text(encoding="utf-8"))
    assert stored["observed_at"].endswith("+00:00")
    first_generation = stored["generation_id"]
    assert len(first_generation) == 32

    with log.open("a", encoding="utf-8") as stream:
        stream.write(_event("alice", 30, 70) + "\n")
        stream.write(_event("bob", 10, 20) + "\n")

    second = collect_access_log_traffic(log, state)
    assert second["alice"] == {"uplink": 130, "downlink": 320}
    assert second["bob"] == {"uplink": 10, "downlink": 20}
    assert (
        json.loads(state.read_text(encoding="utf-8"))["generation_id"]
        == first_generation
    )


def test_collect_access_log_traffic_creates_new_generation_after_sidecar_rebuild(
    tmp_path,
):
    log = tmp_path / "access.log"
    state = tmp_path / "traffic-state.json"
    log.write_text(_event("alice", 100, 250) + "\n", encoding="utf-8")
    collect_access_log_traffic(log, state)
    first_generation = json.loads(state.read_text(encoding="utf-8"))["generation_id"]

    state.unlink()
    collect_access_log_traffic(log, state)
    second_generation = json.loads(state.read_text(encoding="utf-8"))["generation_id"]

    assert second_generation != first_generation


def test_collect_access_log_traffic_rejects_malformed_generation_id(tmp_path):
    log = tmp_path / "access.log"
    state = tmp_path / "traffic-state.json"
    log.write_text(_event("alice", 100, 250) + "\n", encoding="utf-8")
    payload = {"generation_id": "not-a-generation", "clients": {}, "files": {}}
    state.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ValueError, match="generation_id"):
        collect_access_log_traffic(log, state)
    assert json.loads(state.read_text(encoding="utf-8")) == payload


def test_collect_access_log_traffic_keeps_totals_after_log_truncation(tmp_path):
    log = tmp_path / "access.log"
    state = tmp_path / "traffic-state.json"
    log.write_text(_event("alice", 100, 200) + "\n", encoding="utf-8")
    collect_access_log_traffic(log, state)

    log.write_text(_event("alice", 5, 15) + "\n", encoding="utf-8")
    result = collect_access_log_traffic(log, state)

    assert result["alice"] == {"uplink": 105, "downlink": 215}


def test_collect_access_log_traffic_does_not_advance_past_unattributable_events(
    tmp_path,
):
    log = tmp_path / "access.log"
    state = tmp_path / "traffic-state.json"
    log.write_text(
        "not-json\n" + json.dumps({"size": 999}) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Некорректная запись Caddy access log"):
        collect_access_log_traffic(log, state)
    assert not state.exists()



def test_collect_access_log_traffic_reads_caddy_rotated_files(tmp_path):
    log = tmp_path / "access.log"
    rotated = tmp_path / "access-2026-12-22T19-00-00.log"
    state = tmp_path / "traffic-state.json"
    log.write_text(_event("alice", 100, 200) + "\n", encoding="utf-8")
    collect_access_log_traffic(log, state)

    log.rename(rotated)
    log.write_text(_event("alice", 5, 15) + "\n", encoding="utf-8")
    result = collect_access_log_traffic(log, state)

    assert result["alice"] == {"uplink": 105, "downlink": 215}



def test_sync_and_archive_keeps_naiveproxy_clients_active(monkeypatch, tmp_path):
    import importlib.util
    from pathlib import Path

    path = (
        Path(__file__).resolve().parents[1]
        / "hass/traffic/xray-traffic-collect.py"
    )
    spec = importlib.util.spec_from_file_location("naiveproxy_archive_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    from unittest.mock import Mock

    from config import paths as config_paths
    from services.naiveproxy import config_manager

    naive_conf = tmp_path / "naiveproxy.json"
    naive_conf.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(config_paths, "NAIVEPROXY_CONF", naive_conf)
    monkeypatch.setattr(
        config_manager,
        "load_naive_config",
        lambda _path: {"users": {"alice": "secret"}},
    )
    monkeypatch.setattr(
        module,
        "load_xray_config",
        Mock(side_effect=FileNotFoundError("Xray is not installed")),
    )
    monkeypatch.setattr(module, "XRAY_CONF", tmp_path / "missing-xray.json")
    monkeypatch.setattr(module, "AWG_USERS_JSON", tmp_path / "missing-awg.json")
    monkeypatch.setattr(module, "HYSTERIA_CONF", tmp_path / "missing-hysteria.json")
    monkeypatch.setattr(module, "ARCHIVE_JSON", tmp_path / "archive.json")

    data = {"clients": {"alice": {"proto": "naiveproxy", "total": 123}}}
    module.sync_and_archive(data)

    assert "alice" in data["clients"]
    assert not (tmp_path / "archive.json").exists()


def test_collect_access_log_traffic_rejects_corrupt_state_without_overwriting(
    tmp_path,
):
    log = tmp_path / "access.log"
    state = tmp_path / "traffic-state.json"
    log.write_text(_event("alice", 100, 200) + "\n", encoding="utf-8")
    corrupt_content = "{broken json"
    state.write_text(corrupt_content, encoding="utf-8")

    with pytest.raises(ValueError, match="состояние NaiveProxy traffic"):
        collect_access_log_traffic(log, state)

    assert state.read_text(encoding="utf-8") == corrupt_content


@pytest.mark.parametrize(
    "payload",
    [
        "[]",
        '{"clients": []}',
        '{"files": []}',
        '{"files": {"123": "invalid"}}',
        '{"clients": {"alice": "invalid"}}',
    ],
)
def test_collect_access_log_traffic_rejects_invalid_state_shapes(
    tmp_path,
    payload,
):
    import pytest

    log = tmp_path / "access.log"
    state = tmp_path / "traffic-state.json"
    log.write_text(_event("alice", 100, 200) + "\n", encoding="utf-8")
    state.write_text(payload, encoding="utf-8")

    with pytest.raises(ValueError):
        collect_access_log_traffic(log, state)

    assert state.read_text(encoding="utf-8") == payload


@pytest.mark.parametrize(
    "counter",
    [None, "100", -1, True, 1.5],
)
def test_collect_access_log_traffic_rejects_invalid_persisted_counters(
    tmp_path,
    counter,
):
    log = tmp_path / "access.log"
    state = tmp_path / "traffic-state.json"
    log.write_text(_event("alice", 1, 2) + "\n", encoding="utf-8")
    payload = {
        "files": {},
        "clients": {"alice": {"uplink": counter, "downlink": 2}},
    }
    state.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ValueError, match="счётчика NaiveProxy traffic"):
        collect_access_log_traffic(log, state)

    assert json.loads(state.read_text(encoding="utf-8")) == payload


def test_collect_access_log_traffic_skips_successful_connect_without_identity(
    tmp_path,
):
    log = tmp_path / "access.log"
    state = tmp_path / "traffic-state.json"
    event = {
        "request": {"method": "CONNECT"},
        "status": 200,
        "bytes_read": 100,
        "size": 200,
    }
    log.write_text(json.dumps(event) + "\n")

    clients = collect_access_log_traffic(log, state)

    assert clients == {}
    saved = json.loads(state.read_text(encoding="utf-8"))
    assert saved["files"]


def test_collect_access_log_traffic_skips_probe_events_without_identity(tmp_path):
    log = tmp_path / "access.log"
    state = tmp_path / "traffic-state.json"
    probe = {
        "request": {"method": "GET"},
        "status": 200,
        "bytes_read": 0,
        "size": 128,
    }
    rejected_auth = {
        "request": {"method": "CONNECT"},
        "status": 407,
        "bytes_read": 0,
        "size": 64,
    }
    unattributed_connect = {
        "request": {"method": "CONNECT"},
        "status": 200,
        "bytes_read": 50,
        "size": 75,
    }
    log.write_text(
        json.dumps(probe)
        + "\n"
        + json.dumps(rejected_auth)
        + "\n"
        + json.dumps(unattributed_connect)
        + "\n"
        + _event("alice", 100, 200)
        + "\n",
        encoding="utf-8",
    )

    clients = collect_access_log_traffic(log, state)

    assert clients == {"alice": {"uplink": 100, "downlink": 200}}
    saved = json.loads(state.read_text(encoding="utf-8"))
    assert saved["files"]

 
@pytest.mark.parametrize(
    "event",
    [
        {"user_id": "alice", "size": 20},
        {"user_id": "alice", "bytes_read": "10", "size": 20},
        {"user_id": "alice", "bytes_read": 10, "size": -1},
    ],
)
def test_collect_access_log_traffic_rejects_invalid_event_counters(
    tmp_path,
    event,
):
    log = tmp_path / "access.log"
    state = tmp_path / "traffic-state.json"
    log.write_text(json.dumps(event) + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match="счётчика NaiveProxy traffic"):
        collect_access_log_traffic(log, state)

    assert not state.exists()


def test_rename_naiveproxy_traffic_user_rejects_corrupt_counters_without_mutation(
    monkeypatch,
):
    from services.naiveproxy import traffic

    state = {
        "files": {"123": 789},
        "clients": {
            "alice": {"uplink": "100", "downlink": 250},
            "bob": {"uplink": 5, "downlink": 10},
        },
    }
    original = {
        "files": {"123": 789},
        "clients": {
            "alice": {"uplink": "100", "downlink": 250},
            "bob": {"uplink": 5, "downlink": 10},
        },
    }
    monkeypatch.setattr(traffic, "collect_access_log_traffic", lambda *_args: None)
    monkeypatch.setattr(traffic, "load_naiveproxy_traffic_state", lambda: state)
    saved = []
    monkeypatch.setattr(
        traffic,
        "save_naiveproxy_traffic_state",
        lambda current: saved.append(current.copy()),
    )

    with pytest.raises(ValueError, match="счётчика NaiveProxy traffic"):
        traffic.rename_naiveproxy_traffic_user("alice", "bob")

    assert state == original
    assert saved == []


def test_traffic_export_marks_naiveproxy_collection_failure_unavailable(
    monkeypatch,
):
    import importlib.util
    from pathlib import Path

    from services.naiveproxy import traffic

    script_path = (
        Path(__file__).resolve().parents[1]
        / "hass/traffic/xray-traffic-collect.py"
    )
    spec = importlib.util.spec_from_file_location(
        "naiveproxy_traffic_unavailable_test",
        script_path,
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(
        traffic,
        "collect_access_log_traffic",
        lambda *_args: (_ for _ in ()).throw(RuntimeError("corrupt access log")),
    )

    assert module.get_naiveproxy_raw_stats() is None
