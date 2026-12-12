import ipaddress
import json
import subprocess


def _parse_remote_ip(value):
    if not isinstance(value, str):
        return ""

    value = value.strip()

    if value.startswith("["):
        closing = value.find("]")
        if closing < 0 or not value[closing + 1 :].startswith(":"):
            return ""
        host = value[1:closing]
        port = value[closing + 2 :]
    else:
        host, separator, port = value.rpartition(":")
        if not separator:
            return ""

    if not port.isdigit():
        return ""

    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        return ""


def get_last_client_ips(max_lines=500):
    """Возвращает последний известный IP каждого пользователя Hysteria."""
    try:
        result = subprocess.run(
            [
                "journalctl",
                "-u",
                "hysteria-server.service",
                "-n",
                str(max_lines),
                "--no-pager",
                "-o",
                "cat",
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except Exception:
        return {}

    if result.returncode != 0 or not result.stdout:
        return {}

    clients = {}
    for line in result.stdout.splitlines():
        json_start = line.find("{")
        if json_start < 0:
            continue
        try:
            event = json.loads(line[json_start:])
        except (json.JSONDecodeError, TypeError):
            continue

        username = event.get("id")
        remote_ip = _parse_remote_ip(event.get("addr"))
        if isinstance(username, str) and username and remote_ip:
            clients[username] = remote_ip

    return clients
