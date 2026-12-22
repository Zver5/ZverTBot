import json

from services.naiveproxy.traffic import collect_access_log_traffic


def _event(user, upload, download):
    return json.dumps(
        {"user_id": user, "bytes_read": upload, "size": download, "status": 200}
    )


def test_collect_access_log_traffic_is_incremental_and_cumulative(tmp_path):
    log = tmp_path / "access.log"
    state = tmp_path / "traffic-state.json"
    log.write_text(_event("alice", 100, 250) + "\n", encoding="utf-8")

    first = collect_access_log_traffic(log, state)
    assert first["alice"] == {"uplink": 100, "downlink": 250}

    with log.open("a", encoding="utf-8") as stream:
        stream.write(_event("alice", 30, 70) + "\n")
        stream.write(_event("bob", 10, 20) + "\n")

    second = collect_access_log_traffic(log, state)
    assert second["alice"] == {"uplink": 130, "downlink": 320}
    assert second["bob"] == {"uplink": 10, "downlink": 20}


def test_collect_access_log_traffic_keeps_totals_after_log_truncation(tmp_path):
    log = tmp_path / "access.log"
    state = tmp_path / "traffic-state.json"
    log.write_text(_event("alice", 100, 200) + "\n", encoding="utf-8")
    collect_access_log_traffic(log, state)

    log.write_text(_event("alice", 5, 15) + "\n", encoding="utf-8")
    result = collect_access_log_traffic(log, state)

    assert result["alice"] == {"uplink": 105, "downlink": 215}


def test_collect_access_log_traffic_ignores_events_without_user_and_bad_lines(tmp_path):
    log = tmp_path / "access.log"
    state = tmp_path / "traffic-state.json"
    log.write_text(
        "not-json\n" + json.dumps({"size": 999}) + "\n",
        encoding="utf-8",
    )

    assert collect_access_log_traffic(log, state) == {}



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
