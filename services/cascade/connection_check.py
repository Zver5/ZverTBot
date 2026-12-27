"""Isolated live connectivity checks for cascade VLESS Reality connections."""

import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from services.cascade.config_builder import build_cascade_outbound


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _wait_for_socks(process, port: int, timeout: float = 8.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return False
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                return True
        except OSError:
            time.sleep(0.15)
    return False


def _stop_process(process) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=3)


def _redact_xray_diagnostic(output: str, outbound: dict) -> str:
    """Return a short Xray error without leaking connection credentials."""
    if not isinstance(output, str):
        return ""

    sensitive_values = set()

    def collect(value, key=""):
        if isinstance(value, dict):
            for child_key, child_value in value.items():
                collect(child_value, child_key)
        elif isinstance(value, list):
            for child_value in value:
                collect(child_value, key)
        elif key in {"id", "password", "publicKey", "shortId", "spiderX"}:
            if isinstance(value, str) and value:
                sensitive_values.add(value)

    collect(outbound)
    for value in sorted(sensitive_values, key=len, reverse=True):
        output = output.replace(value, "[скрыто]")
    output = re.sub(
        r"/tmp/zvertbot-cascade-check-[^/\\s]+/config\\.json",
        "<временный-конфиг>",
        output,
    )
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    return " ".join(lines[:2])[:240]


def _run_outbound_check(outbound: dict) -> dict:
    xray_path = shutil.which("xray")
    curl_path = shutil.which("curl")
    if not xray_path or not curl_path:
        return {"success": False, "message": "На сервере не найден Xray или curl."}

    try:
        local_port = _find_free_port()
        config = {
            "log": {"loglevel": "none"},
            "inbounds": [
                {
                    "listen": "127.0.0.1",
                    "port": local_port,
                    "protocol": "socks",
                    "settings": {"auth": "noauth", "udp": False},
                    "tag": "cascade-check-in",
                }
            ],
            "outbounds": [outbound],
        }

        with tempfile.TemporaryDirectory(prefix="zvertbot-cascade-check-") as temp_dir:
            config_path = Path(temp_dir) / "config.json"
            config_path.write_text(json.dumps(config), encoding="utf-8")
            os.chmod(config_path, 0o600)

            test_result = subprocess.run(
                [xray_path, "run", "-test", "-config", str(config_path)],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if test_result.returncode != 0:
                diagnostic = _redact_xray_diagnostic(
                    test_result.stderr or test_result.stdout,
                    outbound,
                )
                message = "Xray отклонил параметры проверочного подключения."
                if diagnostic:
                    message = f"{message} Детали: {diagnostic}"
                return {"success": False, "message": message}

            process = subprocess.Popen(
                [xray_path, "run", "-config", str(config_path)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            try:
                if not _wait_for_socks(process, local_port):
                    return {
                        "success": False,
                        "message": "Не удалось запустить временный проверочный Xray.",
                    }

                result = subprocess.run(
                    [
                        curl_path,
                        "--silent",
                        "--show-error",
                        "--fail",
                        "--max-time",
                        "15",
                        "--connect-timeout",
                        "5",
                        "--proxy",
                        f"socks5h://127.0.0.1:{local_port}",
                        "https://www.cloudflare.com/cdn-cgi/trace",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=18,
                    check=False,
                )

                if result.returncode != 0 or "ip=" not in result.stdout:
                    return {
                        "success": False,
                        "message": "VLESS Reality не прошёл проверку HTTPS-трафика.",
                    }

                return {
                    "success": True,
                    "message": (
                        "VLESS Reality работает: HTTPS-запрос через "
                        "выходной узел выполнен."
                    ),
                }
            finally:
                _stop_process(process)

    except subprocess.TimeoutExpired:
        return {
            "success": False,
            "message": "Истекло время проверки подключения.",
        }
    except OSError:
        return {
            "success": False,
            "message": "Не удалось выполнить проверку подключения.",
        }



_outbound_check_lock = threading.Lock()


def _check_outbound(outbound: dict) -> dict:
    """Сериализовать все проверки каскада, включая ручные."""
    with _outbound_check_lock:
        return _run_outbound_check(outbound)


def check_cascade_connection(connection: dict, chain_id: str) -> dict:
    """Test saved connection parameters without touching system Xray."""
    try:
        outbound = build_cascade_outbound(
            tag="zvertbot-cascade-check",
            address=connection["address"],
            port=connection["port"],
            uuid=connection["uuid"],
            flow=connection["flow"],
            server_name=connection["server_name"],
            public_key=connection["public_key"],
            short_id=connection["short_id"],
            spider_x=connection.get("spider_x", ""),
        )
    except (KeyError, TypeError, ValueError):
        return {
            "success": False,
            "message": "Сохранённые параметры подключения некорректны.",
        }

    return _check_outbound(outbound)


def check_cascade_outbound(outbound: dict) -> dict:
    """Test an already-built cascade outbound without rebuilding its parameters."""
    if (
        not isinstance(outbound, dict)
        or not isinstance(outbound.get("tag"), str)
        or not outbound["tag"].startswith("zvertbot-cascade-")
        or outbound.get("protocol") != "vless"
        or not isinstance(outbound.get("settings"), dict)
        or not isinstance(outbound.get("streamSettings"), dict)
        or outbound["streamSettings"].get("network") != "tcp"
        or outbound["streamSettings"].get("security") != "reality"
    ):
        return {
            "success": False,
            "message": "Передан некорректный каскадный outbound.",
        }

    return _check_outbound(outbound)
