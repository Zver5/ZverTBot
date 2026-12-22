from multiprocessing import Queue, get_context
from pathlib import Path
from unittest.mock import patch

from services.vps_monitor import (
    MonitorCategory,
    MonitorFailure,
    MonitorResult,
    MonitorState,
)
from services.vps_monitor_notifications import load_pending_notifications
from services.vps_monitor_runner import (
    _admin_chats,
    _format_update,
    _queue_reminders,
    acquire_monitor_lock,
    notify_updates,
    run_once,
)
from services.vps_monitor_state import StateUpdate

_MP_CONTEXT = get_context("spawn")


def _try_monitor_lock(lock_path: str, result: Queue) -> None:
    lock_file = acquire_monitor_lock(lock_path)
    result.put(lock_file is not None)
    if lock_file is not None:
        lock_file.close()


def test_monitor_lock_can_be_acquired(tmp_path: Path):
    lock_path = tmp_path / "monitor.lock"

    lock_file = acquire_monitor_lock(str(lock_path))

    assert lock_file is not None
    lock_file.close()


def test_monitor_lock_is_released_for_next_process(tmp_path: Path):
    lock_path = tmp_path / "monitor.lock"
    lock_file = acquire_monitor_lock(str(lock_path))
    assert lock_file is not None
    lock_file.close()

    result = _MP_CONTEXT.Queue()
    process = _MP_CONTEXT.Process(
        target=_try_monitor_lock,
        args=(str(lock_path), result),
    )

    process.start()
    process.join(timeout=5)

    assert process.exitcode == 0
    assert result.get(timeout=2) is True


def test_monitor_lock_blocks_second_process(tmp_path: Path):
    lock_path = tmp_path / "monitor.lock"
    lock_file = acquire_monitor_lock(str(lock_path))
    assert lock_file is not None

    result = _MP_CONTEXT.Queue()
    process = _MP_CONTEXT.Process(
        target=_try_monitor_lock,
        args=(str(lock_path), result),
    )

    try:
        process.start()
        process.join(timeout=5)

        assert process.exitcode == 0
        assert result.get(timeout=2) is False
    finally:
        lock_file.close()
        if process.is_alive():
            process.terminate()
            process.join(timeout=2)


def update(
    name: str,
    previous: MonitorState,
    current: MonitorState,
    notify: bool = True,
    failure: MonitorFailure | None = None,
    details: str = "",
) -> StateUpdate:
    return StateUpdate(
        name=name,
        previous=previous,
        current=current,
        notify=notify,
        failure=failure,
        details=details,
    )


def test_admin_chat_supports_single_chat(monkeypatch):
    monkeypatch.setenv("ADMIN_CHAT", "12345")
    monkeypatch.delenv("ADMIN_CHATS", raising=False)

    assert _admin_chats() == ["12345"]


def test_admin_chats_support_multiple_chats(monkeypatch):
    monkeypatch.setenv("ADMIN_CHATS", "123, 456,789")

    assert _admin_chats() == ["123", "456", "789"]


def test_admin_chats_prefer_admin_chats(monkeypatch):
    monkeypatch.setenv("ADMIN_CHATS", "123,456")
    monkeypatch.setenv("ADMIN_CHAT", "999")

    assert _admin_chats() == ["123", "456"]


def test_down_message_mentions_only_affected_item():
    text = _format_update(
        update("xray", MonitorState.UP, MonitorState.DOWN),
        MonitorCategory.OPTIONAL,
    )

    assert "🚀 <b>Сервис: Xray</b>" in text
    assert "Сервис недоступен" in text
    assert "zvertbot" not in text
    assert "stats-http" not in text


def test_recovery_message_mentions_only_affected_item():
    text = _format_update(
        update("stats-http", MonitorState.DOWN, MonitorState.UP),
        MonitorCategory.CRITICAL,
    )

    assert "📊 <b>Сервис: Stats HTTP HASS</b>" in text
    assert "Работа восстановлена" in text
    assert "zvertbot" not in text


def test_systemd_inactive_message():
    text = _format_update(
        update(
            "zvertbot",
            MonitorState.UP,
            MonitorState.DOWN,
            failure=MonitorFailure.SYSTEMD_INACTIVE,
            details="systemd state: inactive",
        ),
        MonitorCategory.CRITICAL,
    )

    assert "🤖 <b>Сервис: ZverTBot</b>" in text
    assert "🔴 Служба не активна" in text
    assert "systemd: inactive" in text


def test_systemd_failed_message():
    text = _format_update(
        update(
            "zvertbot",
            MonitorState.UP,
            MonitorState.DOWN,
            failure=MonitorFailure.SYSTEMD_FAILED,
            details="systemd state: failed",
        ),
        MonitorCategory.CRITICAL,
    )

    assert "🤖 <b>Сервис: ZverTBot</b>" in text
    assert "🔴 Служба завершилась с ошибкой" in text
    assert "systemd: failed" in text


def test_http_failed_message():
    text = _format_update(
        update(
            "stats-http",
            MonitorState.UP,
            MonitorState.DOWN,
            failure=MonitorFailure.HTTP_FAILED,
            details="HTTP request failed",
        ),
        MonitorCategory.CRITICAL,
    )

    assert "📊 <b>Сервис: Stats HTTP HASS</b>" in text
    assert "🔴 HTTP-проверка не пройдена" in text
    assert "systemd: active · HTTP: failed" in text


def test_tcp_failed_message():
    text = _format_update(
        update(
            "ssh",
            MonitorState.UP,
            MonitorState.DOWN,
            failure=MonitorFailure.TCP_FAILED,
            details="active; TCP 22 unreachable",
        ),
        MonitorCategory.OPTIONAL,
    )

    assert "🔑 <b>Сервис: SSH</b>" in text
    assert "🔴 TCP-порт недоступен" in text
    assert "systemd: active · TCP: failed" in text


def test_udp_failed_message():
    text = _format_update(
        update(
            "awg",
            MonitorState.UP,
            MonitorState.DOWN,
            failure=MonitorFailure.UDP_FAILED,
            details="AWG listening port unavailable",
        ),
        MonitorCategory.OPTIONAL,
    )

    assert "🛡️ <b>Сервис: AWG</b>" in text
    assert "🔴 UDP-проверка не пройдена" in text
    assert "systemd: active · UDP: failed" in text


def test_backup_failed_message():
    text = _format_update(
        update(
            "backup",
            MonitorState.UP,
            MonitorState.DOWN,
            failure=MonitorFailure.BACKUP_FAILED,
            details="backup status: failed",
        ),
        MonitorCategory.OPTIONAL,
    )

    assert "💾 <b>Сервис: Backup</b>" in text
    assert "🔴 Ошибка резервного копирования" in text


def test_backup_stale_message():
    text = _format_update(
        update(
            "backup",
            MonitorState.UP,
            MonitorState.DOWN,
            failure=MonitorFailure.BACKUP_STALE,
            details="last backup is 36000 seconds old",
        ),
        MonitorCategory.OPTIONAL,
    )

    assert "💾 <b>Сервис: Backup</b>" in text
    assert "🔴 Нет свежей резервной копии" in text
    assert "последний: 10 ч 0 мин назад" in text


def test_details_are_html_escaped():
    text = _format_update(
        update(
            "zvertbot",
            MonitorState.UP,
            MonitorState.DOWN,
            details="<danger> & broken",
        ),
        MonitorCategory.CRITICAL,
    )

    assert "&lt;danger&gt; &amp; broken" in text
    assert "<danger>" not in text


def test_external_connection_refused_is_explained():
    text = _format_update(
        update(
            "home_assistant",
            MonitorState.UP,
            MonitorState.DOWN,
            failure=MonitorFailure.HTTP_FAILED,
            details="<urlopen error [Errno 111] Connection refused>",
        ),
        MonitorCategory.OPTIONAL,
    )

    assert "🏠 <b>Сервис: Home Assistant</b>" in text
    assert "🔴 Подключение отклонено" in text
    assert "Удалённый узел отклонил соединение" in text
    assert "Проверьте адрес, порт" in text
    assert "Connection refused" in text
    assert "&lt;urlopen error" in text
    assert "<urlopen error" not in text
    assert "Время события:" in text


def test_external_timeout_has_specific_recommendation():
    text = _format_update(
        update(
            "qnap",
            MonitorState.UP,
            MonitorState.DOWN,
            failure=MonitorFailure.HTTP_FAILED,
            details="timed out",
        ),
        MonitorCategory.OPTIONAL,
    )

    assert "🗄️ <b>Сервис: QNAP</b>" in text
    assert "🔴 Превышено время ожидания" in text
    assert "перегрузка узла" in text
    assert "Проверьте сеть" in text


def test_external_dns_error_has_specific_recommendation():
    text = _format_update(
        update(
            "home_assistant",
            MonitorState.UP,
            MonitorState.DOWN,
            failure=MonitorFailure.HTTP_FAILED,
            details="Temporary failure in name resolution",
        ),
        MonitorCategory.OPTIONAL,
    )

    assert "🔴 Не удалось определить адрес сервера" in text
    assert "DNS" in text


def test_external_http_500_is_explained():
    text = _format_update(
        update(
            "qnap",
            MonitorState.UP,
            MonitorState.DOWN,
            failure=MonitorFailure.HTTP_FAILED,
            details="HTTP 500",
        ),
        MonitorCategory.OPTIONAL,
    )

    assert "🔴 Ошибка сервера HTTP 500" in text
    assert "На удалённом веб-сервисе произошла ошибка" in text


def test_not_installed_is_explained():
    text = _format_update(
        update(
            "awg",
            MonitorState.UP,
            MonitorState.DOWN,
            failure=MonitorFailure.NOT_INSTALLED,
            details="AWG service not installed",
        ),
        MonitorCategory.OPTIONAL,
    )

    assert "🔴 Служба не установлена" in text
    assert "Проверьте установку и имя службы" in text


def test_backup_timestamp_failure_is_explained():
    text = _format_update(
        update(
            "backup",
            MonitorState.UP,
            MonitorState.DOWN,
            failure=MonitorFailure.BACKUP_TIMESTAMP,
            details="last backup timestamp unavailable",
        ),
        MonitorCategory.OPTIONAL,
    )

    assert "🔴 Не удалось определить время последнего бэкапа" in text
    assert "метку времени и часы сервера" in text


def test_config_failure_is_explained():
    text = _format_update(
        update(
            "xray",
            MonitorState.UP,
            MonitorState.DOWN,
            failure=MonitorFailure.CONFIG_FAILED,
            details="active; VLESS listen port unavailable",
        ),
        MonitorCategory.OPTIONAL,
    )

    assert "🔴 Ошибка конфигурации" in text
    assert "конфигурационный файл" in text
    assert "VLESS listen port unavailable" in text


def test_recovery_timestamp_uses_human_readable_format(monkeypatch):
    from datetime import datetime

    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 10, 13, 11, 0, tzinfo=tz)

    monkeypatch.setattr(
        "services.vps_monitor_runner.datetime",
        FixedDatetime,
    )

    text = _format_update(
        update("home_assistant", MonitorState.DOWN, MonitorState.UP),
        MonitorCategory.OPTIONAL,
    )

    assert "13.10.2026, 11:00 MSK" in text


def test_notification_requires_admin_chat(monkeypatch, tmp_path: Path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ADMIN_CHAT", raising=False)
    monkeypatch.delenv("ADMIN_CHATS", raising=False)

    with patch("services.vps_monitor_runner._telegram_send") as send:
        try:
            notify_updates(
                [
                    update(
                        "zvertbot",
                        MonitorState.UP,
                        MonitorState.DOWN,
                    )
                ],
                {"zvertbot": MonitorCategory.CRITICAL},
            )
        except RuntimeError as exc:
            assert str(exc) == "Neither ADMIN_CHATS nor ADMIN_CHAT is configured"
        else:
            raise AssertionError("notify_updates() must require an admin chat")

    send.assert_not_called()


def test_non_transition_is_not_sent(monkeypatch, tmp_path: Path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ADMIN_CHAT", "123")

    with patch("services.vps_monitor_runner._telegram_send") as send:
        notify_updates(
            [
                update(
                    "zvertbot",
                    MonitorState.UP,
                    MonitorState.UP,
                    notify=False,
                )
            ],
            {"zvertbot": MonitorCategory.CRITICAL},
        )

    send.assert_not_called()


def test_down_transition_is_sent(monkeypatch, tmp_path: Path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ADMIN_CHAT", "123")

    with patch("services.vps_monitor_runner._telegram_send") as send:
        notify_updates(
            [
                update(
                    "zvertbot",
                    MonitorState.UP,
                    MonitorState.DOWN,
                )
            ],
            {"zvertbot": MonitorCategory.CRITICAL},
        )

    send.assert_called_once()
    assert send.call_args.args[0] == "123"
    assert "🤖 <b>Сервис: ZverTBot</b>" in send.call_args.args[1]


def test_recovery_transition_is_sent(monkeypatch, tmp_path: Path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ADMIN_CHAT", "123")

    with patch("services.vps_monitor_runner._telegram_send") as send:
        notify_updates(
            [
                update(
                    "backup",
                    MonitorState.DOWN,
                    MonitorState.UP,
                )
            ],
            {"backup": MonitorCategory.OPTIONAL},
        )

    send.assert_called_once()
    assert "💾 <b>Сервис: Backup</b>" in send.call_args.args[1]
    assert "🟢 Резервное копирование восстановлено" in send.call_args.args[1]


def test_multiple_admin_chats_receive_same_event(monkeypatch, tmp_path: Path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ADMIN_CHATS", "111,222")

    with patch("services.vps_monitor_runner._telegram_send") as send:
        notify_updates(
            [
                update(
                    "xray",
                    MonitorState.UP,
                    MonitorState.DOWN,
                )
            ],
            {"xray": MonitorCategory.OPTIONAL},
        )

    assert send.call_count == 2
    assert {call.args[0] for call in send.call_args_list} == {
        "111",
        "222",
    }


def test_data_collectors_are_not_alarm_sources(monkeypatch, tmp_path: Path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ADMIN_CHAT", "123")

    with patch("services.vps_monitor_runner._telegram_send") as send:
        notify_updates(
            [
                update(
                    "xray-traffic-collect",
                    MonitorState.UP,
                    MonitorState.DOWN,
                )
            ],
            {"xray-traffic-collect": MonitorCategory.DATA_COLLECTOR},
        )

    send.assert_not_called()


def test_run_once_logs_state_transition():
    results = [
        MonitorResult(
            name="stats-http",
            category=MonitorCategory.CRITICAL,
            healthy=False,
        )
    ]

    updates = [
        update(
            "stats-http",
            MonitorState.UP,
            MonitorState.DOWN,
            failure=MonitorFailure.HTTP_FAILED,
            details="HTTP request failed",
        )
    ]

    with patch(
        "services.vps_monitor_runner.check_all",
        return_value=results,
    ):
        with patch(
            "services.vps_monitor_runner.prepare_results",
            return_value=(updates, {"stats-http": MonitorState.DOWN}),
        ):
            with patch("services.vps_monitor_runner._queue_notifications"):
                with patch(
                    "services.vps_monitor_runner._deliver_pending_notifications"
                ):
                    with patch("services.vps_monitor_runner.save_states"):
                        with patch(
                            "services.vps_monitor_runner.logger.info"
                        ) as log_info:
                            run_once()

    log_info.assert_called_once_with(
        "vps_monitor.state_changed | service=%s | %s -> %s | details=%s",
        "stats-http",
        "up",
        "down",
        "HTTP request failed",
    )


def test_run_once_checks_processes_and_notifies(monkeypatch, tmp_path: Path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "services.vps_monitor_runner._process_cheburcheck",
        lambda: None,
    )

    results = [
        MonitorResult(
            name="zvertbot",
            category=MonitorCategory.CRITICAL,
            healthy=False,
        )
    ]

    updates = [
        update(
            "zvertbot",
            MonitorState.UP,
            MonitorState.DOWN,
        )
    ]

    with patch(
        "services.vps_monitor_runner.check_all",
        return_value=results,
    ) as check:
        with patch(
            "services.vps_monitor_runner.prepare_results",
            return_value=(updates, {"zvertbot": MonitorState.DOWN}),
        ) as process:
            with patch("services.vps_monitor_runner._queue_notifications") as queue:
                with patch(
                    "services.vps_monitor_runner._deliver_pending_notifications"
                ) as deliver:
                    with patch("services.vps_monitor_runner.save_states") as save:
                        run_once()

    check.assert_called_once()
    process.assert_called_once_with(results)
    queue.assert_called_once_with(
        updates,
        {"zvertbot": MonitorCategory.CRITICAL},
    )
    save.assert_called_once_with({"zvertbot": MonitorState.DOWN})
    deliver.assert_called_once()


def test_run_once_queues_before_state_and_delivery(monkeypatch, tmp_path: Path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "services.vps_monitor_runner._process_cheburcheck",
        lambda: None,
    )

    results = [
        MonitorResult(
            name="zvertbot",
            category=MonitorCategory.CRITICAL,
            healthy=False,
        )
    ]

    updates = [
        update(
            "zvertbot",
            MonitorState.UP,
            MonitorState.DOWN,
        )
    ]

    events = []

    def queue_side_effect(updates, categories):
        events.append(("queue", updates, categories))

    def save_states_side_effect(states):
        events.append(("save", states))

    def deliver_side_effect():
        events.append(("deliver",))

    with patch(
        "services.vps_monitor_runner.check_all",
        return_value=results,
    ):
        with patch(
            "services.vps_monitor_runner.prepare_results",
            return_value=(updates, {"zvertbot": MonitorState.DOWN}),
        ):
            with patch(
                "services.vps_monitor_runner._queue_notifications",
                side_effect=queue_side_effect,
            ):
                with patch(
                    "services.vps_monitor_runner.save_states",
                    side_effect=save_states_side_effect,
                ):
                    with patch(
                        "services.vps_monitor_runner._deliver_pending_notifications",
                        side_effect=deliver_side_effect,
                    ):
                        run_once()

    assert [event[0] for event in events] == [
        "queue",
        "save",
        "deliver",
    ]


def test_failed_chat_remains_pending_and_is_retried(
    monkeypatch,
    tmp_path: Path,
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ADMIN_CHATS", "111,222")

    with patch(
        "services.vps_monitor_runner._telegram_send",
        side_effect=[None, RuntimeError("Telegram unavailable")],
    ):
        notify_updates(
            [
                update(
                    "zvertbot",
                    MonitorState.UP,
                    MonitorState.DOWN,
                )
            ],
            {"zvertbot": MonitorCategory.CRITICAL},
        )

    pending = load_pending_notifications()

    assert len(pending) == 1
    assert pending[0].chat_id == "222"
    assert pending[0].service == "zvertbot"
    assert pending[0].state == MonitorState.DOWN

    with patch("services.vps_monitor_runner._telegram_send") as send:
        notify_updates([], {})

    send.assert_called_once_with("222", pending[0].message)
    assert load_pending_notifications() == []


def test_recovery_notification_is_independent_from_down_delivery(
    monkeypatch,
    tmp_path: Path,
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ADMIN_CHAT", "111")

    with patch(
        "services.vps_monitor_runner._telegram_send",
        side_effect=RuntimeError("Telegram unavailable"),
    ):
        notify_updates(
            [
                update(
                    "zvertbot",
                    MonitorState.UP,
                    MonitorState.DOWN,
                )
            ],
            {"zvertbot": MonitorCategory.CRITICAL},
        )

    with patch("services.vps_monitor_runner._telegram_send") as send:
        notify_updates(
            [
                update(
                    "zvertbot",
                    MonitorState.DOWN,
                    MonitorState.UP,
                )
            ],
            {"zvertbot": MonitorCategory.CRITICAL},
        )

    # The DOWN alert was never delivered; recovery makes it stale.
    assert send.call_count == 0


def test_telegram_failure_does_not_change_state_logic(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "services.vps_monitor_runner._process_cheburcheck",
        lambda: None,
    )

    results = [
        MonitorResult(
            name="zvertbot",
            category=MonitorCategory.CRITICAL,
            healthy=False,
        )
    ]

    updates = [
        update(
            "zvertbot",
            MonitorState.UP,
            MonitorState.DOWN,
        )
    ]

    events = []

    def queue_side_effect(updates, categories):
        events.append(("queue", updates, categories))

    def save_states_side_effect(states):
        events.append(("save", states))

    def deliver_side_effect():
        events.append(("deliver",))
        raise RuntimeError("Telegram unavailable")

    with patch(
        "services.vps_monitor_runner.check_all",
        return_value=results,
    ):
        with patch(
            "services.vps_monitor_runner.prepare_results",
            return_value=(updates, {"zvertbot": MonitorState.DOWN}),
        ):
            with patch(
                "services.vps_monitor_runner._queue_notifications",
                side_effect=queue_side_effect,
            ):
                with patch(
                    "services.vps_monitor_runner.save_states",
                    side_effect=save_states_side_effect,
                ):
                    with patch(
                        "services.vps_monitor_runner._deliver_pending_notifications",
                        side_effect=deliver_side_effect,
                    ):
                        try:
                            run_once()
                        except RuntimeError:
                            pass

    assert [event[0] for event in events] == [
        "queue",
        "save",
        "deliver",
    ]
    assert events[1] == (
        "save",
        {"zvertbot": MonitorState.DOWN},
    )


def test_data_collector_reminders_are_ignored_without_admin_chat(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ADMIN_CHAT", raising=False)
    monkeypatch.delenv("ADMIN_CHATS", raising=False)
    _queue_reminders(
        [
            {
                "service": "xray-traffic-collect",
                "started_at": "2026-11-27T12:00:00+00:00",
            }
        ],
        {"xray-traffic-collect": MonitorCategory.DATA_COLLECTOR},
    )
    assert load_pending_notifications() == []


def test_reminders_are_deduplicated_per_chat(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ADMIN_CHAT", "123")
    incident = {"service": "zvertbot", "started_at": "2026-11-27T12:00:00+00:00"}
    categories = {"zvertbot": MonitorCategory.CRITICAL}
    _queue_reminders([incident], categories)
    _queue_reminders([incident], categories)
    pending = load_pending_notifications()
    assert len(pending) == 1
    assert pending[0].kind == "reminder"
    assert pending[0].state is None


def test_recovery_cancels_pending_reminder(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ADMIN_CHAT", "123")
    _queue_reminders(
        [{"service": "zvertbot", "started_at": "2026-11-27T12:00:00+00:00"}],
        {"zvertbot": MonitorCategory.CRITICAL},
    )
    with patch("services.vps_monitor_runner._telegram_send") as send:
        notify_updates(
            [update("zvertbot", MonitorState.DOWN, MonitorState.UP)],
            {"zvertbot": MonitorCategory.CRITICAL},
        )
    send.assert_called_once()
    assert "Работа восстановлена" in send.call_args.args[1]
    assert load_pending_notifications() == []


def test_failed_reminder_delivery_is_retried(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ADMIN_CHAT", "123")
    _queue_reminders(
        [{"service": "zvertbot", "started_at": "2026-11-27T12:00:00+00:00"}],
        {"zvertbot": MonitorCategory.CRITICAL},
    )

    with patch(
        "services.vps_monitor_runner._telegram_send",
        side_effect=RuntimeError("Telegram unavailable"),
    ):
        notify_updates([], {})

    pending = load_pending_notifications()
    assert len(pending) == 1
    assert pending[0].kind == "reminder"
    assert pending[0].state is None

    with patch("services.vps_monitor_runner._telegram_send") as send:
        notify_updates([], {})

    send.assert_called_once_with("123", pending[0].message)
    assert load_pending_notifications() == []


def test_process_cheburcheck_queues_and_clears_pending(monkeypatch):
    from services.vps_monitor_runner import _process_cheburcheck

    pending = {"state": "down", "message": "blocked"}
    queued = []
    cleared = []

    monkeypatch.setattr(
        "services.cheburcheck_monitor.check_due",
        lambda: {"pending_notification": pending},
    )
    monkeypatch.setattr(
        "services.cheburcheck_monitor.clear_pending_notification",
        lambda: cleared.append(True),
    )
    monkeypatch.setattr(
        "services.vps_monitor_runner._admin_chats",
        lambda: ["111", "222"],
    )
    monkeypatch.setattr(
        "services.vps_monitor_runner.enqueue_pending_notifications",
        lambda items, path: queued.extend(items),
    )

    _process_cheburcheck()

    assert [item.chat_id for item in queued] == ["111", "222"]
    assert all(item.service == "cheburcheck-ip" for item in queued)
    assert all(item.state == MonitorState.DOWN for item in queued)
    assert all(item.message == "blocked" for item in queued)
    assert cleared == [True]


def test_process_cheburcheck_keeps_pending_without_admin_chats(monkeypatch):
    from services.vps_monitor_runner import _process_cheburcheck

    cleared = []
    monkeypatch.setattr(
        "services.cheburcheck_monitor.check_due",
        lambda: {"pending_notification": {"state": "down", "message": "blocked"}},
    )
    monkeypatch.setattr(
        "services.cheburcheck_monitor.clear_pending_notification",
        lambda: cleared.append(True),
    )
    monkeypatch.setattr(
        "services.vps_monitor_runner._admin_chats",
        lambda: [],
    )

    _process_cheburcheck()

    assert cleared == []


def test_notification_queue_preserves_api_events_separately(tmp_path):
    from services.vps_monitor_notifications import (
        PendingNotification,
        enqueue_pending_notifications,
        load_pending_notifications,
    )

    queue_file = tmp_path / "notifications.json"
    items = [
        PendingNotification(
            chat_id="123",
            service="cheburcheck-ip",
            state=None,
            message="API unavailable",
            kind="event",
        ),
        PendingNotification(
            chat_id="123",
            service="cheburcheck-ip",
            state=None,
            message="API recovered",
            kind="event",
        ),
        PendingNotification(
            chat_id="123",
            service="cheburcheck-ip",
            state=MonitorState.DOWN,
            message="IP blocked",
            kind="transition",
        ),
    ]

    enqueue_pending_notifications(items, queue_file)
    pending = load_pending_notifications(queue_file)

    assert len(pending) == 3
    assert [(item.kind, item.state, item.message) for item in pending] == [
        ("event", None, "API unavailable"),
        ("event", None, "API recovered"),
        ("transition", MonitorState.DOWN, "IP blocked"),
    ]


def test_process_cheburcheck_queues_api_events_without_vps_state(monkeypatch):
    from services.vps_monitor_runner import _process_cheburcheck

    api_events = [
        {"message": "API unavailable"},
        {"message": "API recovered"},
    ]
    queued = []
    cleared = []

    monkeypatch.setattr(
        "services.cheburcheck_monitor.check_due",
        lambda: {"pending_api_notifications": api_events},
    )
    monkeypatch.setattr(
        "services.cheburcheck_monitor.clear_pending_api_notifications",
        lambda: cleared.append(True),
    )
    monkeypatch.setattr(
        "services.vps_monitor_runner._admin_chats",
        lambda: ["123"],
    )
    monkeypatch.setattr(
        "services.vps_monitor_runner.enqueue_pending_notifications",
        lambda items, path: queued.extend(items),
    )

    _process_cheburcheck()

    assert len(queued) == 2
    assert all(item.chat_id == "123" for item in queued)
    assert all(item.service == "cheburcheck-ip" for item in queued)
    assert all(item.kind == "event" for item in queued)
    assert all(item.state is None for item in queued)
    assert [item.message for item in queued] == [
        "API unavailable",
        "API recovered",
    ]
    assert cleared == [True]


def test_skipped_services_discard_their_pending_notifications(tmp_path):
    from services.vps_monitor import MonitorState
    from services.vps_monitor_notifications import (
        PendingNotification,
        discard_pending_notifications,
        load_pending_notifications,
        save_pending_notifications,
    )

    path = tmp_path / "queue.json"
    save_pending_notifications(
        [
            PendingNotification("1", "xray", MonitorState.DOWN, "old DOWN"),
            PendingNotification("1", "xray", None, "old reminder", "reminder"),
            PendingNotification("1", "awg", None, "old event", "event"),
            PendingNotification("1", "zvertbot", MonitorState.DOWN, "bot DOWN"),
            PendingNotification("1", "cheburcheck-ip", None, "IP event", "event"),
        ],
        path,
    )

    discard_pending_notifications({"xray", "awg"}, path)

    remaining = load_pending_notifications(path)
    assert {(item.service, item.message) for item in remaining} == {
        ("zvertbot", "bot DOWN"),
        ("cheburcheck-ip", "IP event"),
    }


def test_monitor_alert_uses_friendly_naiveproxy_name():
    message = _format_update(
        update("naiveproxy", MonitorState.UP, MonitorState.DOWN),
        MonitorCategory.OPTIONAL,
    )

    assert "Сервис: NaiveProxy" in message
    assert "Сервис: naiveproxy" not in message


def test_monitor_alert_uses_friendly_hysteria_name():
    message = _format_update(
        update("hysteria", MonitorState.UP, MonitorState.DOWN),
        MonitorCategory.OPTIONAL,
    )

    assert "Сервис: Hysteria 2" in message
    assert "Сервис: hysteria" not in message
