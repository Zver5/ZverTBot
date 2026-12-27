import json
from pathlib import Path
from unittest.mock import Mock

from services.cascade import connection_check

CONNECTION = {
    "address": "exit.example.net",
    "port": 2097,
    "uuid": "123e4567-e89b-42d3-a456-426614174000",
    "flow": "xtls-rprx-vision",
    "server_name": "www.example.com",
    "public_key": "A" * 43,
    "short_id": "a1b2c3d4",
}

OUTBOUND = {
    "tag": "zvertbot-cascade-chain-1",
    "protocol": "vless",
    "settings": {
        "vnext": [
            {
                "address": "exit.example.net",
                "port": 2097,
                "users": [
                    {
                        "id": CONNECTION["uuid"],
                        "encryption": "none",
                        "flow": "xtls-rprx-vision",
                    }
                ],
            }
        ]
    },
    "streamSettings": {
        "network": "tcp",
        "security": "reality",
        "realitySettings": {
            "serverName": "www.example.com",
            "fingerprint": "chrome",
            "password": "A" * 43,
            "shortId": "a1b2c3d4",
        },
    },
}


class FakeProcess:
    def __init__(self):
        self.returncode = None
        self.terminated = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = 0

    def wait(self, timeout=None):
        return 0


def setup_tools(monkeypatch, curl_result=None):
    process = FakeProcess()
    run_results = [Mock(returncode=0, stdout="", stderr="")]
    if curl_result is not None:
        run_results.append(curl_result)

    monkeypatch.setattr(
        connection_check.shutil, "which", lambda name: f"/usr/bin/{name}"
    )
    monkeypatch.setattr(connection_check, "_find_free_port", lambda: 23456)
    monkeypatch.setattr(connection_check, "_wait_for_socks", lambda proc, port: True)
    monkeypatch.setattr(
        connection_check.subprocess,
        "Popen",
        lambda *args, **kwargs: process,
    )
    monkeypatch.setattr(
        connection_check.subprocess,
        "run",
        lambda *args, **kwargs: run_results.pop(0),
    )
    return process


def test_check_connection_success(monkeypatch):
    process = setup_tools(
        monkeypatch,
        Mock(returncode=0, stdout="ip=203.0.113.10\n", stderr=""),
    )

    result = connection_check.check_cascade_connection(CONNECTION, "chain-1")

    assert result["success"] is True
    assert "HTTPS-запрос" in result["message"]
    assert process.terminated is True


def test_check_connection_includes_redacted_xray_validation_error(monkeypatch):
    secret = CONNECTION["public_key"]
    monkeypatch.setattr(
        connection_check.shutil, "which", lambda name: f"/usr/bin/{name}"
    )
    monkeypatch.setattr(connection_check, "_find_free_port", lambda: 23456)
    monkeypatch.setattr(
        connection_check.subprocess,
        "run",
        lambda *args, **kwargs: Mock(
            returncode=1,
            stdout="",
            stderr=f'invalid "password": {secret}',
        ),
    )

    result = connection_check.check_cascade_connection(CONNECTION, "chain-1")

    assert result["success"] is False
    assert "invalid \"password\"" in result["message"]
    assert "[скрыто]" in result["message"]
    assert secret not in result["message"]


def test_check_connection_rejects_failed_https(monkeypatch):
    process = setup_tools(
        monkeypatch,
        Mock(returncode=7, stdout="", stderr="failed"),
    )

    result = connection_check.check_cascade_connection(CONNECTION, "chain-1")

    assert result["success"] is False
    assert "не прошёл проверку HTTPS" in result["message"]
    assert process.terminated is True


def test_check_connection_rejects_invalid_parameters():
    connection = dict(CONNECTION)
    connection["port"] = 0

    result = connection_check.check_cascade_connection(connection, "chain-1")

    assert result["success"] is False
    assert "некорректны" in result["message"]


def test_check_connection_requires_binaries(monkeypatch):
    monkeypatch.setattr(connection_check.shutil, "which", lambda name: None)

    result = connection_check.check_cascade_connection(CONNECTION, "chain-1")

    assert result["success"] is False
    assert "не найден" in result["message"]


def test_check_stored_outbound_uses_exact_object(monkeypatch):
    process = setup_tools(
        monkeypatch,
        Mock(returncode=0, stdout="ip=203.0.113.10\n", stderr=""),
    )
    captured = []

    def capture_process(command, **kwargs):
        config_path = Path(command[3])
        config = json.loads(config_path.read_text(encoding="utf-8"))
        captured.append(config["outbounds"][0])
        return process

    monkeypatch.setattr(
        connection_check.subprocess,
        "Popen",
        capture_process,
    )

    result = connection_check.check_cascade_outbound(OUTBOUND)

    assert result["success"] is True
    assert captured == [OUTBOUND]
    assert process.terminated is True


def test_check_stored_outbound_rejects_non_cascade():
    outbound = dict(OUTBOUND)
    outbound["tag"] = "some-other-outbound"

    result = connection_check.check_cascade_outbound(outbound)

    assert result["success"] is False
    assert "некорректный" in result["message"]


def test_check_stored_outbound_rejects_wrong_protocol():
    outbound = dict(OUTBOUND)
    outbound["protocol"] = "freedom"

    result = connection_check.check_cascade_outbound(outbound)

    assert result["success"] is False
    assert "некорректный" in result["message"]
