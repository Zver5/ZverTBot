import json
import stat

import pytest

from services.vps_monitor import MonitorState
from services.vps_monitor_notifications import (
    NotificationQueueCorruptionError,
    PendingNotification,
    enqueue_pending_notifications,
    load_pending_notifications,
    save_pending_notifications,
)


def test_corrupt_json_queue_is_quarantined_and_never_treated_as_empty(tmp_path):
    path = tmp_path / "notifications.json"
    original = b'{"incomplete": '
    path.write_bytes(original)

    with pytest.raises(NotificationQueueCorruptionError, match="preserved at"):
        load_pending_notifications(path)

    assert not path.exists()
    quarantined = list(tmp_path.glob("notifications.json.corrupt-*"))
    assert len(quarantined) == 1
    assert quarantined[0].read_bytes() == original


@pytest.mark.parametrize(
    "payload",
    [
        '{"not": "a list"}',
        '[{"chat_id": "", "service": "xray", "state": "down", "message": "alert"}]',
        '[null]',
    ],
)
def test_invalid_queue_schema_is_quarantined(tmp_path, payload):
    path = tmp_path / "notifications.json"
    path.write_text(payload, encoding="utf-8")

    with pytest.raises(NotificationQueueCorruptionError):
        load_pending_notifications(path)

    assert not path.exists()
    assert len(list(tmp_path.glob("notifications.json.corrupt-*"))) == 1


def test_enqueue_does_not_overwrite_corrupt_queue(tmp_path):
    path = tmp_path / "notifications.json"
    original = "{broken"
    path.write_text(original, encoding="utf-8")
    notification = PendingNotification(
        "123",
        "zvertbot",
        MonitorState.DOWN,
        "service down",
    )

    with pytest.raises(NotificationQueueCorruptionError):
        enqueue_pending_notifications([notification], path)

    assert not path.exists()
    quarantined = list(tmp_path.glob("notifications.json.corrupt-*"))
    assert len(quarantined) == 1
    assert quarantined[0].read_text(encoding="utf-8") == original


def test_notification_queue_delegates_to_shared_atomic_writer(monkeypatch, tmp_path):
    from services import vps_monitor_notifications as queue

    path = tmp_path / "notifications.json"
    pending = [
        PendingNotification("123", "zvertbot", MonitorState.DOWN, "service down")
    ]
    calls = []

    monkeypatch.setattr(
        queue,
        "atomic_write",
        lambda target, content, *, mode=None: calls.append(
            (target, content, mode)
        ),
    )

    save_pending_notifications(pending, path)

    assert calls == [
        (
            path,
            json.dumps(
                [
                    {
                        "chat_id": "123",
                        "service": "zvertbot",
                        "state": MonitorState.DOWN,
                        "message": "service down",
                        "kind": "transition",
                    }
                ],
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            0o600,
        )
    ]


def test_saved_notification_queue_has_private_mode_and_round_trips(tmp_path):
    path = tmp_path / "notifications.json"
    pending = [
        PendingNotification(
            "123",
            "zvertbot",
            MonitorState.DOWN,
            "service down",
        )
    ]

    save_pending_notifications(pending, path)

    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert load_pending_notifications(path) == pending
