from unittest.mock import Mock, patch

from services.processes import (
    format_processes_text,
    get_process_start_time,
    get_top_processes,
    kill_process_by_pid,
    search_process_by_name,
)


@patch("services.processes.subprocess.run")
def test_get_top_processes_success(mock_run):
    mock_run.return_value = Mock(
        returncode=0,
        stdout=(
            "USER PID %CPU %MEM VSZ RSS TTY STAT START TIME COMMAND\n"
            "root 1234 10.5 5.0 100000 50000 ? S 10:00 00:01 python bot.py\n"
        ),
    )

    result = get_top_processes()

    assert len(result) == 1
    assert result[0]["pid"] == "1234"
    assert result[0]["cpu"] == 10.5
    assert result[0]["mem"] == 5.0
    assert result[0]["command"] == "python bot.py"


@patch("services.processes.subprocess.run")
def test_get_top_processes_ps_error(mock_run):
    mock_run.return_value = Mock(returncode=1, stdout="", stderr="ps error")
    assert get_top_processes() == []


@patch("services.processes.subprocess.run")
def test_get_top_processes_bad_line(mock_run):
    mock_run.return_value = Mock(
        returncode=0,
        stdout=(
            "USER PID %CPU %MEM VSZ RSS TTY STAT START TIME COMMAND\n"
            "this is invalid line\n"
        ),
    )
    assert get_top_processes() == []


@patch("services.processes.get_top_processes")
def test_format_processes_text_empty(mock_get):
    mock_get.return_value = []
    assert "Не удалось получить список процессов" in format_processes_text()


@patch("services.processes.get_top_processes")
def test_format_processes_text_success(mock_get):
    mock_get.return_value = [
        {
            "user": "root",
            "pid": "123",
            "cpu": 12.5,
            "mem": 3.2,
            "rss": 150,
            "command": "python bot.py",
        }
    ]

    text = format_processes_text()

    assert "123" in text
    assert "python bot.py" in text
    assert "Итого" in text


def test_kill_process_invalid_pid():
    ok, msg = kill_process_by_pid("abc")
    assert ok is False
    assert "PID" in msg


@patch("services.processes.os.pidfd_open")
def test_kill_process_not_found(mock_pidfd_open):
    mock_pidfd_open.side_effect = ProcessLookupError

    ok, msg = kill_process_by_pid("123")

    assert ok is False
    assert "не найден" in msg


@patch(
    "services.processes.get_process_cgroup",
    return_value=("/user.slice/session-1.scope",),
)
@patch("services.processes.Path.read_bytes", return_value=b"worker\x00--flag")
@patch("services.processes.Path.read_text", return_value="worker\n")
@patch("services.processes.select.poll")
@patch("services.processes.signal.pidfd_send_signal")
@patch("services.processes.os.close")
@patch("services.processes.os.pidfd_open", return_value=123)
def test_kill_process_sigterm_success(
    mock_pidfd_open,
    mock_close,
    mock_send,
    mock_poll,
    mock_comm,
    mock_cmdline,
    mock_cgroup,
):
    mock_poll.return_value.poll.return_value = [(123, 1)]

    ok, msg = kill_process_by_pid("123")

    assert ok is True
    assert "SIGTERM" in msg
    mock_send.assert_called_once_with(123, __import__("signal").SIGTERM)
    mock_close.assert_called_once_with(123)


@patch(
    "services.processes.get_process_cgroup",
    return_value=("/user.slice/session-1.scope",),
)
@patch("services.processes.Path.read_bytes", return_value=b"worker\x00")
@patch("services.processes.Path.read_text", return_value="worker\n")
@patch("services.processes.select.poll")
@patch("services.processes.signal.pidfd_send_signal")
@patch("services.processes.os.close")
@patch("services.processes.os.pidfd_open", return_value=123)
def test_kill_process_sigkill(
    mock_pidfd_open,
    mock_close,
    mock_send,
    mock_poll,
    mock_comm,
    mock_cmdline,
    mock_cgroup,
):
    mock_poll.return_value.poll.side_effect = [[], [(123, 1)]]

    ok, msg = kill_process_by_pid("123")

    assert ok is True
    assert "SIGKILL" in msg
    assert [call.args[1] for call in mock_send.call_args_list] == [
        __import__("signal").SIGTERM,
        __import__("signal").SIGKILL,
    ]
    mock_close.assert_called_once_with(123)


def test_kill_process_rejects_protected_system_pid():
    ok, msg = kill_process_by_pid("1")
    assert ok is False
    assert "Защищённый" in msg


@patch("services.processes.os.getpid", return_value=123)
@patch("services.processes.os.pidfd_open")
def test_kill_process_rejects_current_process(mock_pidfd_open, mock_getpid):
    ok, msg = kill_process_by_pid("123")
    assert ok is False
    assert "текущий процесс" in msg
    mock_pidfd_open.assert_not_called()


@patch("services.processes.Path.read_bytes", return_value=b"/usr/sbin/sshd\x00")
@patch("services.processes.Path.read_text", return_value="sshd\n")
@patch("services.processes.signal.pidfd_send_signal")
@patch("services.processes.os.close")
@patch("services.processes.os.pidfd_open", return_value=123)
def test_kill_process_rejects_protected_service(
    mock_pidfd_open,
    mock_close,
    mock_send,
    mock_comm,
    mock_cmdline,
):
    ok, msg = kill_process_by_pid("123")
    assert ok is False
    assert "Защищённый системный процесс" in msg
    mock_send.assert_not_called()
    mock_close.assert_called_once_with(123)


@patch(
    "services.processes.get_process_cgroup",
    return_value=("/user.slice/session-1.scope",),
)
@patch("services.processes.Path.read_bytes", return_value=b"worker\x00")
@patch("services.processes.Path.read_text", return_value="worker\n")
@patch(
    "services.processes.signal.pidfd_send_signal",
    side_effect=PermissionError("denied"),
)
@patch("services.processes.os.close")
@patch("services.processes.os.pidfd_open", return_value=123)
def test_kill_process_signal_error_is_reported(
    mock_pidfd_open,
    mock_close,
    mock_send,
    mock_comm,
    mock_cmdline,
    mock_cgroup,
):
    ok, msg = kill_process_by_pid("123")
    assert ok is False
    assert "Ошибка" in msg
    mock_close.assert_called_once_with(123)


@patch("services.processes.os.pidfd_open", side_effect=RuntimeError("pidfd failed"))
def test_kill_process_exception(mock_pidfd_open):
    ok, msg = kill_process_by_pid("123")
    assert ok is False
    assert "Ошибка" in msg


def test_search_process_short_name():
    text = search_process_by_name("a")

    assert "минимум 2 символа" in text


@patch("services.processes.subprocess.run")
def test_search_process_not_found(mock_run):
    mock_run.return_value = Mock(returncode=1, stdout="")

    text = search_process_by_name("python")

    assert "не найдены" in text


@patch("services.processes.subprocess.run")
def test_search_process_found(mock_run):
    mock_run.return_value = Mock(
        returncode=0, stdout="1234 python bot.py\n5678 python worker.py\n"
    )

    text = search_process_by_name("python")

    assert "1234" in text
    assert "5678" in text
    assert "Найдено: 2" in text


@patch("services.processes.subprocess.run")
def test_search_process_escapes_markdown_once(mock_run):
    mock_run.return_value = Mock(returncode=0, stdout="1234 worker*prod `test`\n")

    text = search_process_by_name("worker")

    assert "`1234` worker\\*prod \\`test\\`" in text
    assert "worker\\\\*prod" not in text


@patch("services.processes.subprocess.run")
def test_get_top_processes_grep_filtered(mock_run):
    mock_run.return_value = Mock(
        returncode=0,
        stdout=(
            "USER PID %CPU %MEM VSZ RSS TTY STAT START TIME COMMAND\n"
            "grep python\n"
            "root 5678 20.0 10.0 200000 100000 ? S 10:00 00:02 python bot.py\n"
        ),
    )
    result = get_top_processes()
    assert len(result) == 1
    assert result[0]["pid"] == "5678"


@patch("services.processes.subprocess.run")
def test_get_top_processes_parse_error(mock_run):
    mock_run.return_value = Mock(
        returncode=0,
        stdout=(
            "USER PID %CPU %MEM VSZ RSS TTY STAT START TIME COMMAND\n"
            "root 1234 invalid_cpu 5.0 100000 50000 ? S 10:00 00:01 python\n"
        ),
    )
    result = get_top_processes()
    assert result == []


@patch("services.processes.subprocess.run")
def test_get_top_processes_exception(mock_run):
    mock_run.side_effect = Exception("ps failed")
    result = get_top_processes()
    assert result == []


@patch("services.processes.get_top_processes")
def test_format_processes_text_exception(mock_get):
    mock_get.side_effect = Exception("format failed")
    text = format_processes_text()
    assert "Ошибка" in text


@patch("services.processes.get_top_processes")
def test_format_processes_text_long_command(mock_get):
    long_cmd = "a" * 60
    mock_get.return_value = [
        {
            "user": "root",
            "pid": "123",
            "cpu": 1.0,
            "mem": 1.0,
            "rss": 10,
            "command": long_cmd,
        }
    ]
    text = format_processes_text()
    assert "..." in text


@patch("services.processes.subprocess.run")
def test_search_process_by_name_exception(mock_run):
    mock_run.side_effect = Exception("pgrep failed")
    text = search_process_by_name("python")
    assert "Ошибка" in text


@patch("services.processes.subprocess.run")
def test_get_top_processes_limit_break(mock_run):
    lines = ["USER PID %CPU %MEM VSZ RSS TTY STAT START TIME COMMAND"]
    for i in range(15):
        lines.append(f"root {1000 + i} 1.0 1.0 1000 500 ? S 10:00 00:01 cmd{i}")
    mock_run.return_value = Mock(returncode=0, stdout="\n".join(lines))
    result = get_top_processes(limit=5)
    assert len(result) == 5


@patch("services.processes.subprocess.run")
def test_get_top_processes_ps_aux_filtered(mock_run):
    mock_run.return_value = Mock(
        returncode=0,
        stdout=(
            "USER PID %CPU %MEM VSZ RSS TTY STAT START TIME COMMAND\n"
            "root 1111 1.0 1.0 1000 500 ? S 10:00 00:01 ps aux --sort=-%cpu\n"
            "root 5678 20.0 10.0 200000 100000 ? S 10:00 00:02 python bot.py\n"
        ),
    )
    result = get_top_processes()
    assert len(result) == 1
    assert result[0]["pid"] == "5678"



def test_get_process_start_time_parses_field_22(monkeypatch):
    fields = ["S"] + [str(index) for index in range(1, 19)] + ["987654"]
    stat_text = f"123 (worker with spaces) {' '.join(fields)}"
    monkeypatch.setattr(
        "services.processes.Path.read_text",
        lambda self, encoding="utf-8": stat_text,
    )

    assert get_process_start_time("123") == "987654"


def test_get_process_start_time_rejects_malformed_stat(monkeypatch):
    monkeypatch.setattr(
        "services.processes.Path.read_text",
        lambda self, encoding="utf-8": "123 worker",
    )

    assert get_process_start_time("123") is None


@patch("services.processes.os.close")
@patch("services.processes.os.pidfd_open", return_value=123)
@patch("services.processes.get_process_start_time", return_value="new-start")
def test_kill_process_rejects_reused_pid(
    mock_start_time,
    mock_pidfd_open,
    mock_close,
):
    with patch("services.processes.signal.pidfd_send_signal") as send_signal:
        ok, message = kill_process_by_pid("123", expected_start_time="old-start")

    assert ok is False
    assert "другому процессу" in message
    mock_pidfd_open.assert_called_once_with(123, 0)
    mock_close.assert_called_once_with(123)
    send_signal.assert_not_called()



def test_get_process_cgroup_reads_unified_cgroup_paths(monkeypatch):
    from services import processes

    monkeypatch.setattr(
        processes.Path,
        "read_text",
        lambda self, encoding=None: (
            "0::/system.slice/docker.service\n"
            "1:name=systemd:/system.slice/worker.service\n"
        ),
    )

    assert processes.get_process_cgroup("123") == (
        "/system.slice/docker.service",
        "/system.slice/worker.service",
    )


@patch("services.processes.Path.read_bytes", return_value=b"postgres\x00")
@patch("services.processes.Path.read_text", return_value="postgres\n")
@patch(
    "services.processes.get_process_cgroup",
    return_value=("/system.slice/postgresql@15-main.service",),
)
@patch("services.processes.signal.pidfd_send_signal")
@patch("services.processes.os.close")
@patch("services.processes.os.pidfd_open", return_value=123)
def test_kill_process_rejects_protected_systemd_service_cgroup(
    mock_pidfd_open,
    mock_close,
    mock_send,
    mock_cgroup,
    mock_comm,
    mock_cmdline,
):
    ok, message = kill_process_by_pid("123")

    assert ok is False
    assert "postgresql@15-main.service" in message
    mock_send.assert_not_called()
    mock_close.assert_called_once_with(123)


@patch("services.processes.Path.read_bytes", return_value=b"worker\x00")
@patch("services.processes.Path.read_text", return_value="worker\n")
@patch(
    "services.processes.get_process_cgroup",
    return_value=("/system.slice/docker-0123456789.scope",),
)
@patch("services.processes.signal.pidfd_send_signal")
@patch("services.processes.os.close")
@patch("services.processes.os.pidfd_open", return_value=123)
def test_kill_process_rejects_container_scope(
    mock_pidfd_open,
    mock_close,
    mock_send,
    mock_cgroup,
    mock_comm,
    mock_cmdline,
):
    ok, message = kill_process_by_pid("123")

    assert ok is False
    assert "docker-0123456789.scope" in message
    mock_send.assert_not_called()
    mock_close.assert_called_once_with(123)



def test_get_process_cgroup_rejects_empty_or_malformed_data(monkeypatch):
    from services import processes

    monkeypatch.setattr(
        processes.Path,
        "read_text",
        lambda self, encoding=None: "not-a-cgroup-record\n",
    )

    assert processes.get_process_cgroup("123") is None


@patch("services.processes.get_process_cgroup", return_value=None)
@patch("services.processes.Path.read_bytes", return_value=b"worker\x00")
@patch("services.processes.Path.read_text", return_value="worker\n")
@patch("services.processes.signal.pidfd_send_signal")
@patch("services.processes.os.close")
@patch("services.processes.os.pidfd_open", return_value=123)
def test_kill_process_fails_closed_when_cgroup_is_unavailable(
    mock_pidfd_open,
    mock_close,
    mock_send,
    mock_comm,
    mock_cmdline,
    mock_cgroup,
):
    ok, message = kill_process_by_pid("123")

    assert ok is False
    assert "принадлежность процесса" in message
    mock_send.assert_not_called()
    mock_close.assert_called_once_with(123)



@patch(
    "services.processes.get_process_cgroup",
    return_value=("/user.slice/session-1.scope",),
)
@patch("services.processes.Path.read_bytes")
@patch("services.processes.Path.read_text", return_value="python\n")
@patch("services.processes.select.poll")
@patch("services.processes.signal.pidfd_send_signal")
@patch("services.processes.os.close")
@patch("services.processes.os.pidfd_open", return_value=123)
def test_kill_process_rejects_process_from_configured_project_root(
    mock_pidfd_open,
    mock_close,
    mock_send,
    mock_poll,
    mock_comm,
    mock_cmdline,
    mock_cgroup,
):
    from config.paths import PROJECT_ROOT

    mock_cmdline.return_value = f"{PROJECT_ROOT}/.venv/bin/python".encode()
    ok, msg = kill_process_by_pid("123")
    assert ok is False
    assert "самого ZverTBot" in msg
    mock_send.assert_not_called()
    mock_close.assert_called_once_with(123)
