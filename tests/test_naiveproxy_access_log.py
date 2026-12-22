import json

from services.naiveproxy.access_log import get_last_client_activity


def test_access_log_returns_latest_user_ip_and_timestamp(tmp_path):
    path = tmp_path / "access.log"
    events = [
        {"ts": 1000, "user_id": "alice", "request": {"remote_ip": "192.0.2.10"}},
        {"ts": 1010, "user_id": "alice", "request": {"remote_ip": "192.0.2.11"}},
        {"ts": 1005, "user_id": "bob", "request": {"remote_ip": "[2001:db8::5]:443"}},
        {"ts": 1020, "user_id": "invalid", "request": {"remote_ip": "not-an-ip"}},
        {"ts": 1030, "request": {"remote_ip": "192.0.2.20"}},
    ]
    path.write_text(
        "\n".join(json.dumps(event) for event in events) + "\n",
        encoding="utf-8",
    )

    result = get_last_client_activity(path)

    assert result["alice"]["last_ip"] == "192.0.2.11"
    assert result["alice"]["timestamp"] == 1010
    assert result["bob"]["last_ip"] == "2001:db8::5"
    assert "invalid" not in result
    assert "missing-user" not in result


def test_access_log_ignores_invalid_json_and_missing_file(tmp_path):
    path = tmp_path / "access.log"
    path.write_text("not-json\n{}\n", encoding="utf-8")
    assert get_last_client_activity(path) == {}
    assert get_last_client_activity(tmp_path / "missing.log") == {}
