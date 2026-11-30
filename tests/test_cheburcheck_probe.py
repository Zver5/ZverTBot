import json
from datetime import datetime, timedelta, timezone

from services.cheburcheck_probe import (
    RETRY_INTERVAL,
    _probe_message,
    clear_pending_probe_notifications,
    probe_due,
)

NOW = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)


class FakeResponse:
    def __init__(self, events):
        self.lines = [
            line
            for name, data in events
            for line in (
                f"event: {name}\n".encode(),
                b"data: " + json.dumps(data).encode() + b"\n",
                b"\n",
            )
        ]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def readline(self):
        return self.lines.pop(0) if self.lines else b""


def seed_state(path, **extra):
    state = {
        "target": "203.0.113.10",
        "blocked": False,
        "api_status": "available",
        "last_result": {"id": "probe-id", "blocked": False},
    }
    state.update(extra)
    path.write_text(json.dumps(state), encoding="utf-8")


def test_probe_is_skipped_without_optional_token(tmp_path):
    path = tmp_path / "state.json"
    seed_state(path)

    def unexpected(*args, **kwargs):
        raise AssertionError("Probe must not run without a token")

    before = json.loads(path.read_text(encoding="utf-8"))
    state = probe_due(path=path, token="", now=NOW, opener=unexpected)

    assert state == before
    assert json.loads(path.read_text(encoding="utf-8")) == before


def test_probe_sends_bearer_token_parses_sse_and_queues_alert(tmp_path):
    path = tmp_path / "state.json"
    seed_state(path)
    captured = {}

    response = FakeResponse(
        [
            ("started", {"id": "probe-id", "online_probes": 2}),
            (
                "result",
                {
                    "verdicts": ["sni_block", "ok"],
                    "region": "DE",
                    "provider": "Example ISP",
                },
            ),
            ("done", {"status": "completed", "response_count": 1}),
        ]
    )

    def opener(request, timeout):
        captured["request"] = request
        captured["timeout"] = timeout
        return response

    state = probe_due(
        path=path,
        token="test-secret",
        now=NOW,
        opener=opener,
    )

    headers = {key.lower(): value for key, value in captured["request"].header_items()}
    assert headers["authorization"] == "Bearer test-secret"
    assert headers["accept"] == "text/event-stream"
    assert captured["timeout"] == 60
    assert captured["request"].full_url.endswith("/probe/probe-id")
    assert state["api_status"] == "available"
    assert state["blocked"] is False
    assert state["probe_verdicts"] == ["ok", "sni_block"]
    assert state["last_probe_error"] is None
    assert len(state["probe_events"]) == 3
    assert len(state["pending_probe_notifications"]) == 1
    assert (
        "Другие проблемные verdict: 1"
        in state["pending_probe_notifications"][0]["message"]
    )
    assert state["next_probe_at"] == (NOW + timedelta(hours=6)).isoformat()


def test_probe_ok_verdict_does_not_create_telegram_alert(tmp_path):
    path = tmp_path / "state.json"
    seed_state(path)

    response = FakeResponse(
        [
            ("result", {"verdicts": ["ok"]}),
            ("done", {"status": "completed", "response_count": 1}),
        ]
    )

    state = probe_due(
        path=path,
        token="test-secret",
        now=NOW,
        opener=lambda *args, **kwargs: response,
    )

    assert state["probe_verdicts"] == ["ok"]
    assert "pending_probe_notifications" not in state


def test_probe_failure_preserves_regular_check_state(tmp_path):
    path = tmp_path / "state.json"
    previous_result = {"id": "probe-id", "blocked": True, "details": "known"}
    seed_state(path, blocked=True, last_result=previous_result)

    def fail(*args, **kwargs):
        raise TimeoutError("probe timeout")

    state = probe_due(
        path=path,
        token="test-secret",
        now=NOW,
        opener=fail,
    )

    assert state["api_status"] == "available"
    assert state["blocked"] is True
    assert state["last_result"] == previous_result
    assert state["last_probe_error"] == "TimeoutError: probe timeout"
    assert state["next_probe_at"] == (NOW + RETRY_INTERVAL).isoformat()
    assert "pending_notification" not in state


def test_probe_does_not_run_without_check_id(tmp_path):
    path = tmp_path / "state.json"
    seed_state(path, last_result={"blocked": False})

    def unexpected(*args, **kwargs):
        raise AssertionError("Probe must not run without a check id")

    state = probe_due(
        path=path,
        token="test-secret",
        now=NOW,
        opener=unexpected,
    )

    assert "last_probe_at" not in state


def test_probe_respects_its_own_schedule(tmp_path):
    path = tmp_path / "state.json"
    seed_state(path, next_probe_at=(NOW + timedelta(hours=1)).isoformat())

    def unexpected(*args, **kwargs):
        raise AssertionError("Probe is not due yet")

    state = probe_due(
        path=path,
        token="test-secret",
        now=NOW,
        opener=unexpected,
    )

    assert "last_probe_at" not in state


def test_clear_pending_probe_notifications_preserves_other_state(tmp_path):
    path = tmp_path / "state.json"
    seed_state(
        path,
        pending_probe_notifications=[{"kind": "event", "message": "probe alert"}],
        pending_notification={"state": "down", "message": "IP blocked"},
    )

    clear_pending_probe_notifications(path)
    state = json.loads(path.read_text(encoding="utf-8"))

    assert "pending_probe_notifications" not in state
    assert state["pending_notification"]["state"] == "down"
    assert state["blocked"] is False


def test_probe_message_respects_limit_without_truncating_html():
    results = [
        {
            "region": f"Region {i}",
            "provider": "Very long provider name " * 20,
            "verdicts": ["tspu_block"],
            "asn": f"AS{i}",
        }
        for i in range(100)
    ]

    message = _probe_message(
        "203.0.113.10",
        {"tspu_block"},
        results,
    )

    assert len(message) <= 3500
    assert message.count("<b>") == message.count("</b>")
    assert message.count("<code>") == message.count("</code>")
    assert message.startswith("🔎 <b>")
    assert "TSPU block: 100" in message


def test_probe_message_summarizes_points_regions_and_providers():
    results = [
        {"verdicts": ["ok"], "region": "Регион А", "provider": "Провайдер 1"},
        {"verdicts": ["tspu_block"], "region": "Регион Б", "provider": "Провайдер 2"},
        {"verdicts": ["uncertain"], "region": "Регион Б", "provider": "Провайдер 2"},
        {"verdicts": ["tspu_block"], "region": "Регион Б", "provider": "Провайдер 2"},
        {"verdicts": ["cdn_block"], "region": "Регион В", "provider": "Провайдер 3"},
    ]

    message = _probe_message(
        "203.0.113.10",
        {"ok", "uncertain", "tspu_block", "cdn_block"},
        results,
    )

    assert "Точек проверено: <b>5</b>" in message
    assert "OK: 1" in message
    assert "Неопределённо: 1" in message
    assert "TSPU block: 2" in message
    assert "Другие проблемные verdict: 1" in message
    assert "Проблемных точек: <b>3 из 5</b>" in message
    assert "Провайдер 2 — 2" in message
    assert "Регион Б — 2" in message
    assert "AS" not in message


def test_probe_message_respects_limit_with_many_problem_results():
    results = [
        {
            "verdicts": ["tspu_block"],
            "region": f"Region {i} " + "R" * 100,
            "provider": f"Provider {i} " + "P" * 100,
        }
        for i in range(100)
    ]

    message = _probe_message("203.0.113.10", {"tspu_block"}, results)

    assert len(message) <= 3500
    assert message.count("<b>") == message.count("</b>")
    assert message.count("<code>") == message.count("</code>")
    assert "TSPU block: 100" in message
    assert "Проблемных точек: <b>100 из 100</b>" in message
