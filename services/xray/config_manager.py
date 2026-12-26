"""Модуль централизованной работы с Xray config.json.
Все операции чтения/записи конфигурации Xray проходят через этот модуль.
Устраняет дублирование json.load/json.dump в различных частях бота.
"""

import json
import subprocess
import tempfile
from pathlib import Path

from config.paths import XRAY_ACCESS_LOG, XRAY_CONF
from utils.atomic import atomic_write
from utils.client_operation_lock import client_operation_lock
from utils.logger import logger
from utils.perf import profile


@profile()
def load_xray_config() -> dict:
    """
    Загружает config.json Xray.

    Returns:
        dict: Конфигурация Xray

    Raises:
        FileNotFoundError: Если config.json не существует
        json.JSONDecodeError: Если файл повреждён
    """
    if not XRAY_CONF.exists():
        raise FileNotFoundError(f"Xray config не найден: {XRAY_CONF}")

    try:
        with open(XRAY_CONF, encoding="utf-8") as f:
            config = json.load(f)

    except json.JSONDecodeError as e:
        raise ValueError(f"Поврежден Xray config: {e}") from e

    if not isinstance(config, dict):
        raise ValueError("Xray config должен быть JSON объектом")

    return config


def normalize_xray_api_config(config: dict) -> dict:
    """Приводит Xray API к штатной схеме, сохраняя остальные настройки."""
    from copy import deepcopy

    if not isinstance(config, dict):
        raise ValueError("Xray config должен быть JSON объектом")

    normalized = deepcopy(config)
    inbounds = normalized.get("inbounds")
    if not isinstance(inbounds, list):
        raise ValueError("Xray config: inbounds должен быть списком")

    # Убираем старые/дублирующиеся API inbound и добавляем канонический.
    normalized["inbounds"] = [
        item
        for item in inbounds
        if not (isinstance(item, dict) and item.get("tag") == "api")
    ]
    normalized["inbounds"].append(
        {
            "listen": "127.0.0.1",
            "port": 10085,
            "protocol": "dokodemo-door",
            "settings": {"address": "127.0.0.1"},
            "tag": "api",
        }
    )

    normalized["api"] = {
        "tag": "api",
        "services": ["HandlerService", "LoggerService", "StatsService"],
    }

    # API outbound должен быть внутренним специальным outbound Xray,
    # а не вручную объявленным freedom.
    outbounds = normalized.get("outbounds")
    if isinstance(outbounds, list):
        normalized["outbounds"] = [
            item
            for item in outbounds
            if not (isinstance(item, dict) and item.get("tag") == "api")
        ]

    routing = normalized.get("routing")
    if not isinstance(routing, dict):
        routing = {}
        normalized["routing"] = routing

    rules = routing.get("rules")
    if not isinstance(rules, list):
        rules = []

    kept_rules = []
    for rule in rules:
        if not isinstance(rule, dict):
            kept_rules.append(rule)
            continue

        inbound_tags = rule.get("inboundTag", [])
        if isinstance(inbound_tags, str):
            inbound_tags = [inbound_tags]

        if "api" in inbound_tags or rule.get("outboundTag") == "api":
            continue

        kept_rules.append(rule)

    kept_rules.append(
        {
            "type": "field",
            "inboundTag": ["api"],
            "outboundTag": "api",
        }
    )
    routing["rules"] = kept_rules

    # Включаем пользовательскую статистику для уровней VLESS-клиентов.
    if not isinstance(normalized.get("stats"), dict):
        normalized["stats"] = {}

    policy = normalized.get("policy")
    if not isinstance(policy, dict):
        policy = {}
        normalized["policy"] = policy

    levels = policy.get("levels")
    if not isinstance(levels, dict):
        levels = {}
        policy["levels"] = levels

    client_levels = set()
    for inbound in normalized["inbounds"]:
        if not isinstance(inbound, dict) or inbound.get("protocol") != "vless":
            continue
        settings = inbound.get("settings")
        if not isinstance(settings, dict):
            continue
        clients = settings.get("clients")
        if not isinstance(clients, list):
            continue
        for client in clients:
            if isinstance(client, dict):
                client_levels.add(str(client.get("level", 0)))

    for level in client_levels or {"0"}:
        level_policy = levels.get(level)
        if not isinstance(level_policy, dict):
            level_policy = {}
            levels[level] = level_policy
        level_policy["statsUserUplink"] = True
        level_policy["statsUserDownlink"] = True

    # Путь совпадает с тем, который используют сборщики ZverTBot.
    log_config = normalized.get("log")
    if not isinstance(log_config, dict):
        log_config = {}
        normalized["log"] = log_config
    log_config["access"] = str(XRAY_ACCESS_LOG)
    log_config.setdefault("loglevel", "warning")

    return normalized


def validate_xray_config_structure(config: dict) -> bool:
    """Проверяет базовую структуру Xray, не ограничивая число inbound."""
    if not isinstance(config, dict):
        return False

    inbounds = config.get("inbounds")
    if not isinstance(inbounds, list) or not inbounds:
        return False

    # Tags are routing identifiers. Duplicate tags make inbound/outbound
    # references ambiguous even when Xray accepts the candidate syntactically.
    for section in ("inbounds", "outbounds"):
        entries = config.get(section, [])
        if not isinstance(entries, list):
            return False
        seen_tags = set()
        for item in entries:
            if not isinstance(item, dict):
                continue
            tag = item.get("tag")
            if tag is None:
                continue
            if not isinstance(tag, str) or not tag.strip() or tag in seen_tags:
                return False
            seen_tags.add(tag)

    vless_found = False
    for inbound in inbounds:
        if not isinstance(inbound, dict):
            return False

        protocol = inbound.get("protocol")
        if not isinstance(protocol, str) or not protocol:
            return False
        if protocol != "vless":
            continue

        vless_found = True
        settings = inbound.get("settings")
        if not isinstance(settings, dict):
            return False

        clients = settings.get("clients")
        if not isinstance(clients, list):
            return False

        for client in clients:
            if not isinstance(client, dict):
                return False
            if not isinstance(client.get("id"), str) or not client["id"].strip():
                return False
            if not isinstance(client.get("email"), str) or not client["email"].strip():
                return False

    return vless_found


def is_xray_example_template(config: dict) -> bool:
    """Распознаёт только штатный шаблон установщика с двумя placeholder VLESS."""
    if not isinstance(config, dict) or set(config) != {"inbounds"}:
        return False

    inbounds = config.get("inbounds")
    if not isinstance(inbounds, list) or len(inbounds) != 3:
        return False

    api_inbounds = [
        item for item in inbounds if isinstance(item, dict) and item.get("tag") == "api"
    ]
    vless_inbounds = [
        item
        for item in inbounds
        if isinstance(item, dict) and item.get("protocol") == "vless"
    ]
    if len(api_inbounds) != 1 or len(vless_inbounds) != 2:
        return False

    api = api_inbounds[0]
    if api != {
        "tag": "api",
        "listen": "127.0.0.1",
        "port": 10085,
        "protocol": "dokodemo-door",
        "settings": {"address": "127.0.0.1"},
    }:
        return False

    ports = [item.get("port") for item in vless_inbounds]
    if (
        any(type(port) is not int or not 1 <= port <= 65535 for port in ports)
        or len(set(ports)) != 2
        or 443 not in ports
    ):
        return False

    for inbound in vless_inbounds:
        if set(inbound) != {"port", "protocol", "settings", "streamSettings"}:
            return False
        settings = inbound.get("settings")
        if not isinstance(settings, dict) or set(settings) != {"clients", "decryption"}:
            return False
        clients = settings.get("clients")
        if not isinstance(clients, list) or len(clients) != 1:
            return False
        if clients[0] != {
            "id": "00000000-0000-0000-0000-000000000000",
            "flow": "xtls-rprx-vision",
            "email": "example",
            "level": 0,
        }:
            return False
        stream = inbound.get("streamSettings")
        if not isinstance(stream, dict) or set(stream) != {
            "network",
            "security",
            "realitySettings",
        }:
            return False
        if stream.get("network") != "tcp" or stream.get("security") != "reality":
            return False
        reality = stream.get("realitySettings")
        if not isinstance(reality, dict) or reality != {
            "dest": "speed.cloudflare.com:443",
            "serverNames": ["speed.cloudflare.com"],
            "privateKey": "REPLACE_WITH_XRAY_REALITY_PRIVATE_KEY",
            "shortIds": ["REPLACE_WITH_REALITY_SHORT_ID"],
        }:
            return False

    return True


def get_xray_readiness(config: dict) -> tuple[bool, list[str]]:
    """Проверяет, готов ли Xray VLESS Reality к созданию клиентов."""
    problems: list[str] = []

    if not isinstance(config, dict):
        return False, ["Конфигурация должна быть JSON объектом"]

    vless_inbounds = get_vless_inbounds(config)
    if not vless_inbounds:
        return False, ["VLESS inbound не найден"]

    for index, inbound in enumerate(vless_inbounds, start=1):
        settings = inbound.get("settings")
        if not isinstance(settings, dict):
            problems.append(f"VLESS inbound #{index}: отсутствует settings")
            continue

        if not isinstance(settings.get("clients"), list):
            problems.append(f"VLESS inbound #{index}: отсутствует clients")

        stream = inbound.get("streamSettings")
        if not isinstance(stream, dict):
            problems.append(f"VLESS inbound #{index}: отсутствует streamSettings")
            continue

        if stream.get("network") != "tcp":
            problems.append(f"VLESS inbound #{index}: network должен быть tcp")

        if stream.get("security") != "reality":
            problems.append(f"VLESS inbound #{index}: security должен быть reality")

        reality = stream.get("realitySettings")
        if not isinstance(reality, dict):
            problems.append(f"VLESS inbound #{index}: отсутствует realitySettings")
            continue

        private_key = reality.get("privateKey")
        if not private_key:
            problems.append(f"VLESS inbound #{index}: не указан privateKey")
        elif str(private_key).startswith("REPLACE_WITH_"):
            problems.append(
                f"VLESS inbound #{index}: privateKey содержит шаблонное значение"
            )

        server_names = reality.get("serverNames")
        if not isinstance(server_names, list) or not any(server_names):
            problems.append(f"VLESS inbound #{index}: не указан serverNames")

        short_ids = reality.get("shortIds")
        if not isinstance(short_ids, list) or not any(short_ids):
            problems.append(f"VLESS inbound #{index}: не указан shortIds")

    return not problems, problems


def validate_xray_config(config: dict) -> bool:
    """
    Проверяет candidate-конфигурацию Xray ДО замены рабочего config.json.

    Candidate записывается во временный файл рядом с рабочим конфигом,
    после чего Xray проверяет именно этот файл.
    """
    if not validate_xray_config_structure(config):
        return False

    temp_path = None

    try:
        XRAY_CONF.parent.mkdir(parents=True, exist_ok=True)

        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(XRAY_CONF.parent),
            prefix=f".{XRAY_CONF.name}.validate.",
            suffix=".json",
            delete=False,
        ) as f:
            temp_path = f.name
            json.dump(config, f, indent=2, ensure_ascii=False)
            f.flush()

        result = subprocess.run(
            [
                "xray",
                "run",
                "-test",
                "-config",
                temp_path,
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )

        if result.returncode != 0:
            logger.error(
                "xray.config.candidate_validation_failed | "
                "returncode=%s | stdout=%s | stderr=%s",
                result.returncode,
                result.stdout.strip(),
                result.stderr.strip(),
            )
            return False

        return True

    except Exception as e:
        logger.error(
            "xray.config.candidate_validation_error | error=%s",
            e,
        )
        return False

    finally:
        if temp_path is not None:
            try:
                Path(temp_path).unlink(missing_ok=True)
            except OSError as e:
                logger.error(
                    "xray.config.cleanup_failed | error=%s",
                    e,
                )


@profile()
@client_operation_lock
def save_xray_config(config: dict) -> None:
    """
    Сохраняет config.json Xray.

    Candidate сначала проходит проверку Xray.
    Рабочий config.json заменяется только после успешной проверки.
    """
    if not validate_xray_config_structure(config):
        raise ValueError("Некорректная структура Xray config")

    # Сохранение — нейтральная операция: не менять API, routing, policy,
    # stats, log и пользовательские inbound/outbound без явного запроса.
    if not validate_xray_config(config):
        raise ValueError("Конфиг Xray не прошёл проверку")

    content = json.dumps(config, indent=2, ensure_ascii=False)
    atomic_write(XRAY_CONF, content)


def get_vless_inbounds(config: dict) -> list:
    """
    Возвращает все VLESS inbound'ы из конфига.

    Args:
        config: Конфигурация Xray

    Returns:
        list: Список VLESS inbound'ов
    """
    if not isinstance(config, dict):
        return []
    inbounds = config.get("inbounds")
    if not isinstance(inbounds, list):
        return []
    return [
        inbound
        for inbound in inbounds
        if isinstance(inbound, dict) and inbound.get("protocol") == "vless"
    ]


@profile()
def get_all_vless_clients(config: dict) -> list:
    """Возвращает уникальные имена всех VLESS-клиентов."""
    users = []
    for inb in get_vless_inbounds(config):
        settings = inb.get("settings")
        clients = settings.get("clients", []) if isinstance(settings, dict) else []
        if not isinstance(clients, list):
            continue
        users.extend(
            client["email"]
            for client in clients
            if isinstance(client, dict) and client.get("email")
        )
    return list(set(users))


def get_vless_clients(config: dict) -> list[dict]:
    """Возвращает уникальных VLESS-клиентов с их inbound-портами."""
    clients: dict[str, dict] = {}

    for inbound in get_vless_inbounds(config):
        port = inbound.get("port")
        settings = inbound.get("settings")
        inbound_clients = (
            settings.get("clients", []) if isinstance(settings, dict) else []
        )
        if not isinstance(inbound_clients, list):
            continue
        for client in inbound_clients:
            if not isinstance(client, dict):
                continue

            name = client.get("email")
            client_id = client.get("id")
            if not name or not client_id:
                continue

            entry = clients.setdefault(
                client_id,
                {
                    "id": client_id,
                    "name": name,
                    "inbounds": [],
                },
            )
            if port not in entry["inbounds"]:
                entry["inbounds"].append(port)

    return list(clients.values())


def get_vless_client_names(config: dict) -> set[str]:
    """Возвращает множество имён активных VLESS-клиентов."""
    return {client["name"] for client in get_vless_clients(config)}


def get_all_clients(config: dict) -> list[dict]:
    """Возвращает уникальных клиентов из поддерживаемых Xray inbound."""
    supported_protocols = {"vmess", "vless", "shadowsocks", "trojan"}
    result: dict[tuple[str, str], dict] = {}

    inbounds = config.get("inbounds", []) if isinstance(config, dict) else []
    if not isinstance(inbounds, list):
        return []

    for inbound in inbounds:
        if not isinstance(inbound, dict):
            continue
        protocol = inbound.get("protocol")
        if protocol not in supported_protocols:
            continue

        settings = inbound.get("settings")
        inbound_clients = (
            settings.get("clients", []) if isinstance(settings, dict) else []
        )
        if not isinstance(inbound_clients, list):
            continue
        port = inbound.get("port")
        for client in inbound_clients:
            if not isinstance(client, dict):
                continue

            name = client.get("email") or "Unknown"
            client_id = client.get("id")
            identity = (protocol, client_id or name)

            if identity in result:
                continue

            result[identity] = {
                "name": name,
                "id": client_id,
                "protocol": protocol,
                "port": port,
            }

    return list(result.values())


def add_client_to_all_inbounds(config: dict, username: str, uuid: str) -> int:
    """
    Добавляет клиента во ВСЕ VLESS inbound'ы.

    Args:
        config: Конфигурация Xray
        username: Имя клиента
        uuid: UUID клиента

    Returns:
        int: Количество inbound'ов, куда был добавлен клиент
    """
    vless_inbounds = get_vless_inbounds(config)
    valid_targets = []
    existing_flows = set()
    for inbound in vless_inbounds:
        settings = inbound.get("settings")
        if not isinstance(settings, dict):
            continue
        clients = settings.get("clients")
        if not isinstance(clients, list):
            continue
        valid_targets.append(clients)
        existing_flows.update(
            client.get("flow") or ""
            for client in clients
            if isinstance(client, dict)
        )

    # Flow должен быть одинаковым для одного UUID во всех VLESS inbound.
    # Если клиентов ещё нет — используем стандартный Reality Flow. Если
    # они есть, сохраняем их однозначный Flow, включая явно пустой.
    if not existing_flows:
        flow = "xtls-rprx-vision"
    elif len(existing_flows) == 1:
        flow = next(iter(existing_flows))
    else:
        raise ValueError(
            "Нельзя автоматически добавить клиента: в VLESS inbound "
            "обнаружены разные значения Flow. Сначала приведите Flow "
            "существующих клиентов к одному значению."
        )

    new_client = {"id": uuid, "email": username, "level": 0}
    if flow:
        new_client["flow"] = flow
    for clients in valid_targets:
        clients.append(new_client.copy())
    return len(valid_targets)


def _sync_vless_client_routes(
    config: dict,
    old_name: str,
    new_name: str | None = None,
) -> int:
    """Synchronize Xray user-routing selectors with a VLESS client lifecycle.

    Rules explicitly scoped to non-VLESS inbounds are left untouched. A rule
    that loses its final user selector is removed rather than silently widened
    to match every user.
    """
    routing = config.get("routing")
    if not isinstance(routing, dict):
        return 0

    rules = routing.get("rules")
    if not isinstance(rules, list):
        return 0

    vless_inbounds = get_vless_inbounds(config)
    vless_tags = {
        inbound.get("tag")
        for inbound in vless_inbounds
        if isinstance(inbound.get("tag"), str) and inbound.get("tag")
    }
    all_inbounds = config.get("inbounds")
    if not isinstance(all_inbounds, list):
        all_inbounds = []
    other_protocol_uses_name = any(
        isinstance(inbound, dict)
        and inbound.get("protocol") != "vless"
        and isinstance(inbound.get("settings"), dict)
        and isinstance(inbound["settings"].get("clients"), list)
        and any(
            isinstance(client, dict) and client.get("email") == old_name
            for client in inbound["settings"]["clients"]
        )
        for inbound in all_inbounds
    )
    synchronized = 0
    kept_rules = []

    for rule in rules:
        if not isinstance(rule, dict):
            kept_rules.append(rule)
            continue

        inbound_tags = rule.get("inboundTag")
        if inbound_tags is not None:
            scoped_tags = (
                [inbound_tags] if isinstance(inbound_tags, str) else inbound_tags
            )
            if (
                not isinstance(scoped_tags, list)
                or not all(isinstance(tag, str) for tag in scoped_tags)
                or not vless_tags.intersection(scoped_tags)
                or not set(scoped_tags).issubset(vless_tags)
            ):
                kept_rules.append(rule)
                continue
        elif other_protocol_uses_name:
            # An unscoped Xray user selector can match the same email on
            # another protocol. Do not silently change that client's route.
            kept_rules.append(rule)
            continue

        users = rule.get("user")
        scalar_user = isinstance(users, str)
        if scalar_user:
            user_list = [users]
        elif isinstance(users, list):
            user_list = users
        else:
            kept_rules.append(rule)
            continue

        if old_name not in user_list:
            kept_rules.append(rule)
            continue

        synchronized += 1
        if new_name is None:
            updated_users = [user for user in user_list if user != old_name]
        else:
            updated_users = [
                new_name if user == old_name else user for user in user_list
            ]

        if not updated_users:
            # Keeping the rule without "user" would broaden its scope.
            continue

        updated_rule = dict(rule)
        updated_rule["user"] = (
            updated_users[0]
            if scalar_user and len(updated_users) == 1
            else updated_users
        )
        kept_rules.append(updated_rule)

    routing["rules"] = kept_rules
    return synchronized


def remove_client_from_all_inbounds(config: dict, username: str) -> int:
    """
    Удаляет клиента из ВСЕХ VLESS inbound'ов.

    Args:
        config: Конфигурация Xray
        username: Имя клиента для удаления

    Returns:
        int: Количество удалений
    """
    removed = 0
    for inb in get_vless_inbounds(config):
        settings = inb.get("settings")
        clients = settings.get("clients") if isinstance(settings, dict) else None
        if not isinstance(clients, list):
            continue
        before = len(clients)
        settings["clients"] = [
            client
            for client in clients
            if not isinstance(client, dict) or client.get("email") != username
        ]
        removed += before - len(settings["clients"])

    if removed:
        _sync_vless_client_routes(config, username)

    return removed


@profile()
def rename_client_in_config(config: dict, old_name: str, new_name: str) -> bool:
    """
    Переименовывает клиента во всех VLESS inbound'ах.

    Args:
        config: Конфигурация Xray
        old_name: Старое имя клиента
        new_name: Новое имя клиента

    Returns:
        bool: True если клиент найден и переименован, False иначе
    """
    found = False
    for inb in get_vless_inbounds(config):
        settings = inb.get("settings")
        clients = settings.get("clients") if isinstance(settings, dict) else None
        if not isinstance(clients, list):
            continue
        for client in clients:
            if isinstance(client, dict) and client.get("email") == old_name:
                client["email"] = new_name
                found = True

    if found:
        _sync_vless_client_routes(config, old_name, new_name)

    return found
