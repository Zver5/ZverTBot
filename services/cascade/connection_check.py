"""Isolated live connectivity checks for cascade VLESS Reality connections."""

import json
import logging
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

logger = logging.getLogger(__name__)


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


def _safe_diagnostic(output: str, outbound: dict) -> str:
    """Keep useful Xray/curl errors while removing credentials from diagnostics."""
    if not output:
        return ""
    settings = outbound.get("settings", {})
    reality = outbound.get("streamSettings", {}).get("realitySettings", {})
    secrets = [
        reality.get("publicKey"),
        reality.get("password"),
        reality.get("shortId"),
    ]
    # Replace UUIDs before generic secret replacement so their diagnostic
    # marker remains explicit and useful when investigating Xray errors.
    sanitized = re.sub(
        r"(?i)([0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-"
        r"[89ab][0-9a-f]{3}-[0-9a-f]{12})",
        "[REDACTED_UUID]",
        output.strip(),
    )
    client_id = settings.get("id")
    if isinstance(client_id, str) and client_id:
        sanitized = sanitized.replace(client_id, "[REDACTED_UUID]")
    for secret in secrets:
        if isinstance(secret, str) and secret:
            sanitized = sanitized.replace(secret, "[REDACTED]")
    return sanitized[-1800:]


def _run_outbound_check(outbound: dict) -> dict:
    xray_path = shutil.which("xray")
    curl_path = shutil.which("curl")
    if not xray_path or not curl_path:
        return {"success": False, "message": "На сервере не найден Xray или curl."}

    process = None
    try:
        local_port = _find_free_port()
        config = {
            # Debug is enabled only for this short-lived, isolated checker.
            # Its output is sanitized before it reaches application logs or Telegram.
            "log": {"loglevel": "debug"},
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
            log_path = Path(temp_dir) / "xray.log"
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
                diagnostic = _safe_diagnostic(
                    test_result.stderr or test_result.stdout, outbound
                )
                logger.error(
                    "cascade.xray_config_rejected returncode=%s diagnostic=%s",
                    test_result.returncode,
                    diagnostic or "no diagnostic output",
                )
                suffix = f" Причина: {diagnostic}" if diagnostic else ""
                return {
                    "success": False,
                    "message": (
                        "Xray отклонил параметры проверочного подключения." + suffix
                    ),
                }

            with log_path.open("w", encoding="utf-8") as xray_log:
                process = subprocess.Popen(
                    [xray_path, "run", "-config", str(config_path)],
                    stdin=subprocess.DEVNULL,
                    stdout=xray_log,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
                try:
                    if not _wait_for_socks(process, local_port):
                        _stop_process(process)
                        xray_log.flush()
                        diagnostic = _safe_diagnostic(
                            log_path.read_text(encoding="utf-8", errors="replace"),
                            outbound,
                        )
                        logger.error(
                            "cascade.xray_start_failed diagnostic=%s",
                            diagnostic or "no diagnostic output",
                        )
                        suffix = f" Причина: {diagnostic}" if diagnostic else ""
                        return {
                            "success": False,
                            "message": (
                                "Не удалось запустить временный проверочный Xray."
                            )
                            + suffix,
                        }

                    result = subprocess.run(
                        [
                            curl_path,
                            "--verbose",
                            "--show-error",
                            "--fail",
                            "--max-time",
                            "15",
                            "--connect-timeout",
                            "5",
                            "--write-out",
                            (
                                "\\n[HTTP_DIAGNOSTICS] "
                                "http_code=%{http_code} "
                                "time_namelookup=%{time_namelookup} "
                                "time_connect=%{time_connect} "
                                "time_appconnect=%{time_appconnect} "
                                "time_total=%{time_total}"
                            ),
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
                        # Stop the checker before reading its file so the final
                        # buffered Xray lines are included in the diagnostic.
                        _stop_process(process)
                        xray_log.flush()
                        xray_output = log_path.read_text(
                            encoding="utf-8", errors="replace"
                        )
                        combined_output = "\\n".join(
                            part
                            for part in (
                                "Temporary Xray log:\\n" + xray_output,
                                "curl diagnostics:\\n" + (result.stderr or ""),
                                "curl summary:\\n" + (result.stdout or ""),
                                f"curl return code: {result.returncode}",
                            )
                            if part
                        )
                        diagnostic = _safe_diagnostic(combined_output, outbound)
                        logger.warning(
                            "cascade.https_check_failed returncode=%s diagnostic=%s",
                            result.returncode,
                            diagnostic or "no diagnostic output",
                        )
                        suffix = f" Причина: {diagnostic}" if diagnostic else ""
                        return {
                            "success": False,
                            "message": "VLESS Reality не прошёл проверку HTTPS-трафика."
                            + suffix,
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
        logger.exception("cascade.connection_check_timeout")
        return {
            "success": False,
            "message": "Истекло время проверки подключения.",
        }
    except OSError:
        logger.exception("cascade.connection_check_os_error")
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
