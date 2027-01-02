"""Durable intent journal and rollback recovery for cross-store client renames."""

from __future__ import annotations

import json
import os
import stat
import uuid
from datetime import datetime, timezone
from pathlib import Path

from config.paths import DATA_DIR
from utils.atomic import atomic_write
from utils.client_operation_lock import client_operation_lock
from utils.logger import logger

JOURNAL_PATH = Path(
    os.getenv(
        "ZVERTBOT_CLIENT_RENAME_JOURNAL",
        str(DATA_DIR / "client_rename_journal.json"),
    )
)
_SCHEMA_VERSION = 2
_MAX_JOURNAL_SIZE = 1024 * 1024


def _validate_name(value: object, field: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 256
        or any(ord(char) < 32 for char in value)
    ):
        raise RuntimeError(f"В журнале переименования некорректное поле {field}")
    return value


def _validate_record(record: object) -> dict:
    if not isinstance(record, dict):
        raise RuntimeError("Журнал переименования имеет некорректный формат")
    if (
        type(record.get("schema_version")) is not int
        or record["schema_version"] not in {1, _SCHEMA_VERSION}
    ):
        raise RuntimeError("Неизвестная версия журнала переименования")
    if record.get("action") != "rename_client":
        raise RuntimeError("Неизвестная операция в журнале переименования")

    operation_id = record.get("operation_id")
    if not isinstance(operation_id, str) or len(operation_id) != 32:
        raise RuntimeError("В журнале отсутствует корректный идентификатор операции")
    try:
        if uuid.UUID(hex=operation_id).hex != operation_id:
            raise ValueError("Неканонический UUID")
    except (ValueError, AttributeError) as exc:
        raise RuntimeError("Некорректный идентификатор операции") from exc

    old_name = _validate_name(record.get("old_name"), "old_name")
    new_name = _validate_name(record.get("new_name"), "new_name")
    if old_name == new_name:
        raise RuntimeError("Имена клиента в журнале совпадают")

    created_at = record.get("created_at")
    if not isinstance(created_at, str):
        raise RuntimeError("В журнале отсутствует время создания операции")
    try:
        timestamp = datetime.fromisoformat(created_at)
    except ValueError as exc:
        raise RuntimeError("Некорректное время создания операции") from exc
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise RuntimeError("Время создания операции должно содержать часовой пояс")

    targets = record.get("targets")
    if not isinstance(targets, dict):
        raise RuntimeError("В журнале отсутствует карта затрагиваемых хранилищ")
    required = {
        "usage",
        "usage_new_exists",
        "xray",
        "awg",
        "hysteria",
        "naiveproxy",
        "naiveproxy_traffic",
        "bindings_before",
        "service_states",
    }
    optional = {"usage_new_value", "awg_public_key"}
    if record["schema_version"] >= 2:
        optional.add("naiveproxy_traffic_before")
    if required - set(targets) or set(targets) - required - optional:
        raise RuntimeError("В журнале переименования неизвестные поля хранилищ")
    for key in (
        "usage",
        "usage_new_exists",
        "xray",
        "awg",
        "hysteria",
        "naiveproxy",
        "naiveproxy_traffic",
    ):
        if type(targets.get(key)) is not bool:
            raise RuntimeError(f"Некорректный флаг хранилища {key}")
    if targets["usage"] and targets["usage_new_exists"] != (
        "usage_new_value" in targets
    ):
        raise RuntimeError("В журнале отсутствует снимок usage для нового имени")
    if not targets["usage"] and (
        targets["usage_new_exists"] or "usage_new_value" in targets
    ):
        raise RuntimeError("В журнале есть лишний снимок usage")
    if targets["awg"]:
        public_key = targets.get("awg_public_key")
        if (
            not isinstance(public_key, str)
            or not public_key
            or len(public_key) > 256
            or any(ord(char) < 33 or char.isspace() for char in public_key)
        ):
            raise RuntimeError("В журнале AWG отсутствует корректный PublicKey")
    elif "awg_public_key" in targets:
        raise RuntimeError("В журнале не-AWG операции присутствует PublicKey")
    if targets["naiveproxy_traffic"] and record["schema_version"] >= 2:
        before = targets.get("naiveproxy_traffic_before")
        if (
            not isinstance(before, dict)
            or set(before) != {"old", "new_exists", "new"}
            or type(before.get("new_exists")) is not bool
        ):
            raise RuntimeError("В журнале отсутствует снимок NaiveProxy traffic")

        def validate_counters(value: object, field: str) -> None:
            if not isinstance(value, dict) or set(value) != {"uplink", "downlink"}:
                raise RuntimeError(f"Некорректный снимок NaiveProxy traffic: {field}")
            if any(type(value[key]) is not int or value[key] < 0 for key in value):
                raise RuntimeError(f"Некорректные счётчики NaiveProxy traffic: {field}")

        validate_counters(before["old"], "old")
        if before["new_exists"]:
            validate_counters(before["new"], "new")
        elif before["new"] is not None:
            raise RuntimeError("Лишний снимок нового имени NaiveProxy traffic")
    elif not targets["naiveproxy_traffic"] and "naiveproxy_traffic_before" in targets:
        raise RuntimeError("Лишний снимок NaiveProxy traffic для rename без счётчиков")
    if not isinstance(targets["bindings_before"], dict) or not all(
        isinstance(chat_id, str) for chat_id in targets["bindings_before"]
    ):
        raise RuntimeError("Некорректный снимок Telegram bindings")
    if any(
        not isinstance(value, str)
        and not (
            isinstance(value, list)
            and all(isinstance(client, str) for client in value)
        )
        for value in targets["bindings_before"].values()
    ):
        raise RuntimeError("Некорректное значение в снимке Telegram bindings")
    service_states = targets["service_states"]
    expected_services = {
        name
        for name, enabled in (
            ("xray", targets["xray"]),
            ("hysteria", targets["hysteria"]),
            ("naiveproxy", targets["naiveproxy"]),
        )
        if enabled
    }
    if (
        not isinstance(service_states, dict)
        or set(service_states) != expected_services
        or any(type(value) is not bool for value in service_states.values())
    ):
        raise RuntimeError("Некорректный снимок состояния VPN-служб")

    allowed_fields = {
        "schema_version",
        "operation_id",
        "action",
        "old_name",
        "new_name",
        "created_at",
        "targets",
    }
    if set(record) != allowed_fields:
        raise RuntimeError("В журнале переименования присутствуют неизвестные поля")
    return record


def _write_record(record: dict) -> None:
    path = Path(JOURNAL_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(record, indent=2, ensure_ascii=False)
    if len(content.encode("utf-8")) > _MAX_JOURNAL_SIZE:
        raise ValueError("Журнал переименования превышает допустимый размер")
    # Set restrictive permissions on the temporary file before atomic replace.
    # chmod after replace leaves a crash window with the previous file mode.
    atomic_write(path, content, mode=0o600)


def load_pending_client_rename() -> dict | None:
    path = Path(JOURNAL_PATH)
    if path.is_symlink():
        raise RuntimeError(f"Журнал переименования не может быть ссылкой: {path}")
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise RuntimeError(f"Не удалось безопасно открыть журнал: {path}") from exc

    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise RuntimeError("Журнал переименования должен быть обычным файлом")
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise RuntimeError("Небезопасный владелец или права журнала переименования")
        if info.st_size > _MAX_JOURNAL_SIZE:
            raise RuntimeError("Журнал переименования слишком велик")
        with os.fdopen(fd, "r", encoding="utf-8") as file:
            fd = -1
            record = json.load(file)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(
            f"Не удалось прочитать журнал переименования: {path}"
        ) from exc
    finally:
        if fd >= 0:
            os.close(fd)
    return _validate_record(record)


def has_pending_client_rename() -> bool:
    return load_pending_client_rename() is not None


def prepare_client_rename(old_name: str, new_name: str, targets: dict) -> dict:
    from services.client_delete_journal import has_pending_delete

    if has_pending_delete():
        raise RuntimeError("Есть незавершённое удаление клиента; rename запрещён")
    if load_pending_client_rename() is not None:
        raise RuntimeError("Есть незавершённое переименование клиента")

    record = {
        "schema_version": _SCHEMA_VERSION,
        "operation_id": uuid.uuid4().hex,
        "action": "rename_client",
        "old_name": old_name,
        "new_name": new_name,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "targets": targets,
    }
    _validate_record(record)
    _write_record(record)
    return record


def clear_pending_client_rename(operation_id: str) -> None:
    record = load_pending_client_rename()
    if record is None:
        return
    if record["operation_id"] != operation_id:
        raise RuntimeError("Отказ от очистки чужого журнала переименования")

    path = Path(JOURNAL_PATH)
    directory_fd = os.open(
        path.parent,
        os.O_RDONLY | getattr(os, "O_DIRECTORY", 0),
    )
    try:
        path.unlink()
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def _restore_bindings(record: dict) -> None:
    from data.storage import load_client_bindings, save_client_bindings

    before = record["targets"]["bindings_before"]
    if not before:
        return
    current = load_client_bindings()
    changed = False
    for chat_id, original_value in before.items():
        if current.get(chat_id) != original_value:
            current[chat_id] = original_value
            changed = True
    if changed:
        save_client_bindings(current)


def _restore_naiveproxy_traffic(record: dict) -> None:
    if not record["targets"]["naiveproxy_traffic"]:
        return
    from config.paths import NAIVEPROXY_ACCESS_LOG
    from services.naiveproxy.traffic import (
        NAIVEPROXY_TRAFFIC_STATE,
        _counter,
        collect_access_log_traffic,
        load_naiveproxy_traffic_state,
        save_naiveproxy_traffic_state,
    )

    old_name, new_name = record["old_name"], record["new_name"]

    # Schema 1 journals predate the before-image for the NaiveProxy sidecar.
    # Preserve their original recovery semantics so an interrupted rename from
    # an older release remains recoverable after upgrading to schema 2.
    if record.get("schema_version", _SCHEMA_VERSION) == 1:
        collect_access_log_traffic(NAIVEPROXY_ACCESS_LOG, NAIVEPROXY_TRAFFIC_STATE)
        state = load_naiveproxy_traffic_state()
        clients = state.get("clients", {})
        if not isinstance(clients, dict):
            raise RuntimeError("Некорректный clients в NaiveProxy traffic")
        old_exists, new_exists = old_name in clients, new_name in clients
        if old_exists and not new_exists:
            return
        if new_exists and not old_exists:
            clients[old_name] = clients.pop(new_name)
            save_naiveproxy_traffic_state(state)
            return
        if old_exists and new_exists:
            old_counters = clients[old_name]
            new_counters = clients.pop(new_name)
            if not isinstance(old_counters, dict) or not isinstance(new_counters, dict):
                raise RuntimeError(
                    "Некорректные счётчики NaiveProxy traffic при откате"
                )
            for key in ("uplink", "downlink"):
                old_counters[key] = _counter(old_counters.get(key)) + _counter(
                    new_counters.get(key)
                )
            save_naiveproxy_traffic_state(state)
            return
        raise RuntimeError(
            "Неоднозначное состояние NaiveProxy traffic при откате rename"
        )

    before = record["targets"].get("naiveproxy_traffic_before")
    if not isinstance(before, dict):
        raise RuntimeError("В журнале отсутствует снимок NaiveProxy traffic")
    old_before = before["old"]
    new_before_exists = before["new_exists"]
    new_before = before["new"]

    # Consume events written during Caddy reload before restoring identity keys.
    collect_access_log_traffic(NAIVEPROXY_ACCESS_LOG, NAIVEPROXY_TRAFFIC_STATE)
    state = load_naiveproxy_traffic_state()
    clients = state.get("clients", {})
    if not isinstance(clients, dict):
        raise RuntimeError("Некорректный clients в NaiveProxy traffic")

    old_current = clients.get(old_name)
    new_current = clients.get(new_name)
    old_exists = old_name in clients
    new_exists = new_name in clients

    def counters(value: object, field: str) -> dict[str, int]:
        if not isinstance(value, dict):
            raise RuntimeError(f"Некорректные счётчики NaiveProxy traffic: {field}")
        return {
            "uplink": _counter(value.get("uplink")),
            "downlink": _counter(value.get("downlink")),
        }

    def delta(current: dict[str, int], baseline: dict[str, int], field: str):
        result = {}
        for direction in ("uplink", "downlink"):
            difference = current[direction] - baseline[direction]
            if difference < 0:
                raise RuntimeError(
                    f"Счётчик NaiveProxy traffic уменьшился при recovery: {field}"
                )
            result[direction] = difference
        return result

    if old_exists:
        old_now = counters(old_current, "old current")
        old_delta = delta(old_now, old_before, "old current")
        if new_exists:
            if not new_before_exists:
                raise RuntimeError(
                    "Неоднозначное состояние NaiveProxy traffic при откате rename"
                )
            new_now = counters(new_current, "new current")
            new_delta = delta(new_now, new_before, "new current")
            clients[new_name] = {
                direction: new_before[direction] + new_delta[direction]
                for direction in ("uplink", "downlink")
            }
        elif new_before_exists:
            raise RuntimeError(
                "Исходная запись нового имени NaiveProxy traffic исчезла"
            )
        clients[old_name] = {
            direction: old_before[direction] + old_delta[direction]
            for direction in ("uplink", "downlink")
        }
    else:
        if not new_exists:
            raise RuntimeError(
                "Неоднозначное состояние NaiveProxy traffic при откате rename"
            )
        new_now = counters(new_current, "renamed current")
        baseline = {
            direction: old_before[direction]
            + (new_before[direction] if new_before_exists else 0)
            for direction in ("uplink", "downlink")
        }
        event_delta = delta(new_now, baseline, "renamed current")
        clients[old_name] = {
            direction: old_before[direction] + event_delta[direction]
            for direction in ("uplink", "downlink")
        }
        if new_before_exists:
            clients[new_name] = new_before
        else:
            del clients[new_name]

    save_naiveproxy_traffic_state(state)


def _restore_naiveproxy(record: dict) -> None:
    if not record["targets"]["naiveproxy"]:
        return
    from services.naiveproxy.client_manager import (
        restore_naiveproxy_service_state,
        restore_naiveproxy_user_name,
    )

    was_active = record["targets"]["service_states"]["naiveproxy"]
    if not restore_naiveproxy_user_name(
        record["new_name"],
        record["old_name"],
        service_was_active=was_active,
    ):
        raise RuntimeError("Не удалось восстановить имя клиента NaiveProxy")
    restore_naiveproxy_service_state(was_active)


def _restore_hysteria(record: dict) -> None:
    if not record["targets"]["hysteria"]:
        return
    from services.hysteria.client_manager import (
        restore_hysteria_service_state,
        restore_hysteria_user_name,
    )

    was_active = record["targets"]["service_states"]["hysteria"]
    if not restore_hysteria_user_name(
        record["new_name"],
        record["old_name"],
        service_was_active=was_active,
    ):
        raise RuntimeError("Не удалось восстановить имя клиента Hysteria 2")
    restore_hysteria_service_state(was_active)


def _restore_awg(record: dict) -> None:
    if not record["targets"]["awg"]:
        return
    from data.storage import load_awg_registry, save_awg_registry
    from services.awg.config_manager import (
        load_awg_config,
        parse_awg_peers,
        rename_peer_in_config,
    )

    old_name, new_name = record["old_name"], record["new_name"]
    public_key = record["targets"]["awg_public_key"]

    registry = load_awg_registry()
    old_entry, new_entry = registry.get(old_name), registry.get(new_name)
    key_matches = [
        name
        for name, entry in registry.items()
        if isinstance(entry, dict) and entry.get("pubkey") == public_key
    ]
    if old_entry is not None and new_entry is None:
        if (
            not isinstance(old_entry, dict)
            or old_entry.get("pubkey") != public_key
            or key_matches != [old_name]
        ):
            raise RuntimeError("AWG registry old-name entry has a different PublicKey")
    elif new_entry is not None and old_entry is None:
        if (
            not isinstance(new_entry, dict)
            or new_entry.get("pubkey") != public_key
            or key_matches != [new_name]
        ):
            raise RuntimeError("AWG registry new-name entry has a different PublicKey")
        registry[old_name] = registry.pop(new_name)
        save_awg_registry(registry)
    else:
        raise RuntimeError("Неоднозначное состояние AWG registry при откате rename")

    all_peers = parse_awg_peers(load_awg_config())
    peers = [peer for peer in all_peers if peer.public_key == public_key]
    if len(peers) != 1:
        raise RuntimeError("AWG config does not contain exactly one journaled peer")
    if peers[0].name == old_name:
        if sum(peer.name == old_name for peer in all_peers) != 1:
            raise RuntimeError("AWG config contains duplicate old-name peers")
        return
    if (
        peers[0].name != new_name
        or sum(peer.name == new_name for peer in all_peers) != 1
        or not rename_peer_in_config(new_name, old_name)
    ):
        raise RuntimeError("Не удалось восстановить имя AWG peer в awg0.conf")


def _restore_xray(record: dict) -> None:
    if not record["targets"]["xray"]:
        return
    from copy import deepcopy

    from services.xray.config_manager import (
        get_all_vless_clients,
        load_xray_config,
        rename_client_in_config,
    )
    from services.xray.config_transaction import apply_xray_config

    old_name, new_name = record["old_name"], record["new_name"]
    current = load_xray_config()
    names = get_all_vless_clients(current)
    old_exists, new_exists = old_name in names, new_name in names
    needs_restart = old_exists and not new_exists
    if old_exists and not new_exists:
        pass
    elif new_exists and not old_exists:
        candidate = deepcopy(current)
        if not rename_client_in_config(candidate, new_name, old_name):
            raise RuntimeError("Не удалось восстановить имя VLESS-клиента")
        apply_xray_config(
            candidate,
            expected_config=current,
            service_policy="preserve",
        )
    else:
        raise RuntimeError("Неоднозначное состояние Xray при откате rename")

    from utils.service_control import get_service_state, restart_service, run_systemctl

    was_active = record["targets"]["service_states"]["xray"]
    state = get_service_state("xray")
    if was_active and (needs_restart or state != "active"):
        restart_service("xray")
        state = get_service_state("xray")
    elif not was_active and state == "active":
        run_systemctl("stop", "xray", timeout=15, check=True)
        state = get_service_state("xray")
    if was_active and state != "active":
        raise RuntimeError("Не удалось восстановить активное состояние Xray")
    if not was_active and state not in {"inactive", "failed", "dead"}:
        raise RuntimeError("Не удалось восстановить остановленное состояние Xray")


def _restore_usage(record: dict) -> None:
    if not record["targets"]["usage"]:
        return
    from data.traffic import load_usage_strict, save_usage_strict

    old_name, new_name = record["old_name"], record["new_name"]
    data = load_usage_strict()
    clients = data.get("clients")
    if not isinstance(clients, dict):
        raise RuntimeError("Некорректный clients section в usage.json")
    old_exists, new_exists = old_name in clients, new_name in clients
    if old_exists and new_exists:
        if not record["targets"]["usage_new_exists"]:
            raise RuntimeError("Неожиданная запись нового имени в usage.json")
        return
    if old_exists and not new_exists:
        if record["targets"]["usage_new_exists"]:
            clients[new_name] = record["targets"]["usage_new_value"]
            save_usage_strict(data)
        return
    if new_exists and not old_exists:
        clients[old_name] = clients.pop(new_name)
        if record["targets"]["usage_new_exists"]:
            clients[new_name] = record["targets"]["usage_new_value"]
        save_usage_strict(data)
        return
    raise RuntimeError("Неоднозначное состояние usage.json при откате rename")


@client_operation_lock(allow_pending_delete=True, allow_pending_rename=True)
def recover_pending_client_rename() -> bool:
    """Roll back an interrupted rename before handlers and collectors start."""
    record = load_pending_client_rename()
    if record is None:
        return False

    from services.client_delete_journal import has_pending_delete

    if has_pending_delete():
        raise RuntimeError(
            "Одновременно обнаружены журналы rename и delete; "
            "автоматическое восстановление остановлено"
        )


    # Restore local metadata first, then protocol managers. Each step is
    # idempotent, so an interrupted recovery can safely be retried at startup.
    _restore_bindings(record)
    _restore_usage(record)
    _restore_naiveproxy(record)
    _restore_naiveproxy_traffic(record)
    _restore_hysteria(record)
    _restore_awg(record)
    _restore_xray(record)

    clear_pending_client_rename(record["operation_id"])
    logger.warning(
        "client.rename.recovery.completed | old_name=%s | new_name=%s",
        record["old_name"],
        record["new_name"],
    )
    return True
