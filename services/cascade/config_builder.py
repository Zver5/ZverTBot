"""Pure Xray configuration builders; no files are modified here."""

import ipaddress
import re
from copy import deepcopy
from urllib.parse import parse_qs, urlsplit

_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-8][0-9a-fA-F]{3}-"
    r"[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}$"
)


def _validate_host(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Адрес выходного сервера не задан")
    host = value.strip()
    if host != value:
        raise ValueError("Адрес выходного сервера не должен содержать пробелы по краям")
    try:
        ipaddress.ip_address(host)
        return host
    except ValueError:
        pass
    hostname = host[:-1] if host.endswith(".") else host
    labels = hostname.split(".")
    if len(host) > 253 or any(
        not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
        for label in labels
    ):
        raise ValueError("Некорректный адрес выходного сервера")
    return host


def build_cascade_outbound(
    *,
    tag: str,
    address: str,
    port: int,
    uuid: str,
    flow: str,
    server_name: str,
    public_key: str,
    short_id: str,
    spider_x: str = "",
) -> dict:
    """Build a VLESS Reality outbound to the cascade exit node."""
    if not isinstance(tag, str) or not re.fullmatch(
        r"zvertbot-cascade-[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}", tag
    ):
        raise ValueError("Тег outbound должен иметь префикс zvertbot-cascade-")
    _validate_host(address)
    if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
        raise ValueError("Некорректный порт выходного сервера")
    if not isinstance(uuid, str) or not _UUID_RE.fullmatch(uuid):
        raise ValueError("Некорректный UUID служебного подключения")
    if (
        not isinstance(server_name, str)
        or not server_name
        or any(char.isspace() for char in server_name)
    ):
        raise ValueError("Некорректный SNI")
    if (
        not isinstance(public_key, str)
        or not public_key
        or any(char.isspace() for char in public_key)
    ):
        raise ValueError("Не задан публичный ключ Reality")
    if not isinstance(short_id, str) or not re.fullmatch(
        r"[0-9a-fA-F]{1,16}", short_id
    ):
        raise ValueError("Некорректный Short ID Reality")
    if not isinstance(flow, str) or flow not in {"", "xtls-rprx-vision"}:
        raise ValueError("Неподдерживаемый flow для первой версии")
    if not isinstance(spider_x, str) or (
        spider_x
        and (
            not spider_x.startswith("/")
            or len(spider_x) > 256
            or any(ord(char) < 32 or char.isspace() for char in spider_x)
        )
    ):
        raise ValueError("Некорректный Reality SpiderX")

    user = {"id": uuid, "encryption": "none"}
    if flow:
        user["flow"] = flow
    return {
        "tag": tag,
        "protocol": "vless",
        "settings": {
            "address": address,
            "port": port,
            "id": uuid,
            "encryption": "none",
            **({"flow": flow} if flow else {}),
        },
        "streamSettings": {
            "network": "tcp",
            "security": "reality",
            "realitySettings": {
                "serverName": server_name,
                "fingerprint": "chrome",
                "publicKey": public_key,
                "shortId": short_id,
                **({"spiderX": spider_x} if spider_x else {}),
            },
        },
    }


def build_cascade_routing_rule(*, inbound_tags: list[str], outbound_tag: str) -> dict:
    """Route only explicitly selected inbound tags to the cascade."""
    if not isinstance(inbound_tags, list) or not inbound_tags or any(
        not isinstance(tag, str) or not tag.strip() for tag in inbound_tags
    ):
        raise ValueError("Нужно указать хотя бы один корректный inboundTag")
    if (
        not isinstance(outbound_tag, str)
        or not re.fullmatch(
            r"zvertbot-cascade-[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}",
            outbound_tag,
        )
    ):
        raise ValueError("Недопустимый тег каскадного outbound")
    return {
        "type": "field",
        "inboundTag": list(dict.fromkeys(inbound_tags)),
        "outboundTag": outbound_tag,
    }


def merge_cascade_config(config: dict, outbound: dict, rule: dict) -> dict:
    """Return a copy with one managed outbound and rule, preserving other entries."""
    if not isinstance(config, dict):
        raise ValueError("Конфигурация Xray должна быть объектом")
    if not isinstance(outbound, dict):
        raise ValueError("Outbound должен быть объектом")
    if not isinstance(rule, dict):
        raise ValueError("Routing rule должен быть объектом")

    result = deepcopy(config)
    outbounds = result.setdefault("outbounds", [])
    routing = result.setdefault("routing", {})
    if not isinstance(outbounds, list) or not isinstance(routing, dict):
        raise ValueError("Некорректная структура outbounds/routing")
    rules = routing.setdefault("rules", [])
    if not isinstance(rules, list):
        raise ValueError("routing.rules должен быть списком")
    tag = outbound.get("tag")
    if not isinstance(tag, str) or not re.fullmatch(
        r"zvertbot-cascade-[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}",
        tag,
    ):
        raise ValueError("Можно добавлять только управляемый каскадный outbound")
    if not isinstance(rule, dict) or rule.get("outboundTag") != tag:
        raise ValueError(
            "Правило маршрутизации должно ссылаться на добавляемый outbound"
        )
    inbound_tags = rule.get("inboundTag")
    if not isinstance(inbound_tags, list) or not inbound_tags:
        raise ValueError("Каскадное правило должно ограничиваться inboundTag")
    inbounds = result.get("inbounds", [])
    if not isinstance(inbounds, list) or any(
        not isinstance(item, dict) for item in inbounds
    ):
        raise ValueError("Секция inbounds должна быть списком объектов")
    existing_inbound_tags = {
        item.get("tag") for item in inbounds
    }
    if any(inbound_tag not in existing_inbound_tags for inbound_tag in inbound_tags):
        raise ValueError("Каскадное правило ссылается на отсутствующий inbound")
    if any(isinstance(item, dict) and item.get("tag") == tag for item in outbounds):
        raise ValueError(f"Outbound tag already exists: {tag}")
    if any(isinstance(item, dict) and item.get("outboundTag") == tag for item in rules):
        raise ValueError(f"Routing rule already exists for: {tag}")
    outbounds.append(deepcopy(outbound))
    rules.insert(0, deepcopy(rule))
    return result


def parse_vless_reality_link(link: str) -> dict:
    """Parse and validate a VLESS Reality TCP connection URI."""
    if not isinstance(link, str) or not link.strip():
        raise ValueError("VLESS-ссылка не задана")

    try:
        parsed = urlsplit(link.strip())
    except ValueError as error:
        raise ValueError("Некорректная VLESS-ссылка") from error

    if parsed.scheme != "vless":
        raise ValueError("Поддерживаются только VLESS-ссылки")

    if parsed.path or parsed.password is not None:
        raise ValueError("Некорректный формат VLESS-ссылки")

    if not parsed.username or not parsed.hostname:
        raise ValueError("В ссылке отсутствует UUID или адрес сервера")

    uuid = parsed.username
    if not _UUID_RE.fullmatch(uuid):
        raise ValueError("Некорректный UUID в VLESS-ссылке")

    try:
        port = parsed.port
    except ValueError as error:
        raise ValueError("Некорректный порт в VLESS-ссылке") from error

    if port is None or not 1 <= port <= 65535:
        raise ValueError("Некорректный порт в VLESS-ссылке")

    address = _validate_host(parsed.hostname)

    try:
        params = parse_qs(
            parsed.query,
            keep_blank_values=True,
            strict_parsing=True,
        )
    except ValueError as error:
        raise ValueError("Некорректные параметры VLESS-ссылки") from error

    allowed = {
        "encryption",
        "security",
        "type",
        "flow",
        "sni",
        "fp",
        "pbk",
        "sid",
        "spx",
        "support-x25519mlkem768",
    }
    unknown = set(params) - allowed
    if unknown:
        raise ValueError("В ссылке присутствуют неподдерживаемые параметры")

    if any(len(values) != 1 for values in params.values()):
        raise ValueError("В ссылке обнаружены повторяющиеся параметры")

    required = {
        "encryption",
        "security",
        "type",
        "sni",
        "fp",
        "pbk",
        "sid",
    }
    missing = required - set(params)
    if missing:
        raise ValueError("В ссылке отсутствуют обязательные параметры Reality")

    values = {key: items[0] for key, items in params.items()}

    if values["encryption"] != "none":
        raise ValueError("Поддерживается только encryption=none")

    if values["security"] != "reality":
        raise ValueError("Поддерживается только Reality")

    if values["type"] != "tcp":
        raise ValueError("В первой версии поддерживается только TCP")

    flow = values.get("flow", "")
    if flow not in {"", "xtls-rprx-vision"}:
        raise ValueError("Неподдерживаемый flow")

    server_name = _validate_host(values["sni"])

    if values["fp"] != "chrome":
        raise ValueError("В первой версии поддерживается fingerprint chrome")

    public_key = values["pbk"]
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", public_key):
        raise ValueError("Некорректный публичный ключ Reality")

    short_id = values["sid"]
    if not re.fullmatch(r"[0-9a-fA-F]{1,16}", short_id):
        raise ValueError("Некорректный Short ID Reality")

    spider_x = values.get("spx", "")
    if spider_x and (
        not spider_x.startswith("/")
        or len(spider_x) > 256
        or any(ord(char) < 32 or char.isspace() for char in spider_x)
    ):
        raise ValueError("Некорректный параметр Reality spx")

    mlkem_hint = values.get("support-x25519mlkem768")
    if mlkem_hint not in {None, "true", "false"}:
        raise ValueError("Некорректный параметр support-x25519mlkem768")

    result = {
        "address": address,
        "port": port,
        "uuid": uuid,
        "flow": flow,
        "server_name": server_name,
        "public_key": public_key,
        "short_id": short_id,
    }
    if spider_x:
        result["spider_x"] = spider_x
    return result
