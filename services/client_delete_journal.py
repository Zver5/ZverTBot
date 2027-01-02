"""Durable journal and crash recovery for confirmed client deletions."""

from __future__ import annotations

import ipaddress
import json
import os
import shutil
import stat
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path

from config.paths import DATA_DIR
from utils.atomic import atomic_write
from utils.client_operation_lock import client_operation_lock
from utils.logger import logger

JOURNAL_PATH = DATA_DIR / "client_delete_journal.json"
_SCHEMA_VERSION = 1
_PROTOCOLS = {"vless", "awg", "hysteria", "naiveproxy"}
_PHASES = {"prepared", "protocol_applied", "metadata_applied", "committed"}
_MAX_JOURNAL_SIZE = 16 * 1024


def _validate_record(record: object) -> dict:
    if not isinstance(record, dict):
        raise RuntimeError("Журнал удаления имеет некорректный формат")
    if (
        type(record.get("schema_version")) is not int
        or record["schema_version"] != _SCHEMA_VERSION
    ):
        raise RuntimeError("Неизвестная версия журнала удаления")
    if record.get("action") != "delete_client":
        raise RuntimeError("Неизвестная операция в журнале удаления")
    operation_id = record.get("operation_id")
    if not isinstance(operation_id, str) or len(operation_id) != 32:
        raise RuntimeError("В журнале отсутствует корректный идентификатор операции")
    try:
        if uuid.UUID(hex=operation_id).hex != operation_id:
            raise ValueError("Неканонический UUID")
    except (ValueError, AttributeError) as exc:
        raise RuntimeError(
            "В журнале указан некорректный идентификатор операции"
        ) from exc
    protocol = record.get("protocol")
    if not isinstance(protocol, str) or protocol not in _PROTOCOLS:
        raise RuntimeError("В журнале указан неизвестный протокол")
    username = record.get("username")
    if (
        not isinstance(username, str)
        or not username
        or len(username) > 256
        or any(ord(char) < 32 for char in username)
    ):
        raise RuntimeError("В журнале указано некорректное имя клиента")
    phase = record.get("phase")
    if not isinstance(phase, str) or phase not in _PHASES:
        raise RuntimeError("В журнале указана неизвестная фаза операции")
    created_at = record.get("created_at")
    if not isinstance(created_at, str):
        raise RuntimeError("В журнале отсутствует время создания операции")
    try:
        timestamp = datetime.fromisoformat(created_at)
    except ValueError as exc:
        raise RuntimeError(
            "В журнале указано некорректное время создания операции"
        ) from exc
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise RuntimeError("Время создания операции должно содержать часовой пояс")
    allowed_fields = {
        "schema_version",
        "operation_id",
        "action",
        "protocol",
        "username",
        "phase",
        "created_at",
        "public_key",
        "ip",
    }
    if set(record) - allowed_fields:
        raise RuntimeError("В журнале удаления присутствуют неизвестные поля")
    if protocol == "awg":
        public_key = record.get("public_key")
        if (
            not isinstance(public_key, str)
            or not public_key
            or len(public_key) > 256
            or any(ord(char) < 33 or char.isspace() for char in public_key)
        ):
            raise RuntimeError("В журнале AWG отсутствует корректный PublicKey")
        if not isinstance(record.get("ip"), str) or not record["ip"]:
            raise RuntimeError("В журнале AWG отсутствует IP клиента")
        try:
            ipaddress.ip_address(record["ip"])
        except ValueError as exc:
            raise RuntimeError("В журнале AWG указан некорректный IP") from exc
    elif "public_key" in record or "ip" in record:
        raise RuntimeError("В журнале не-AWG операции присутствуют поля AWG")
    return record


def _write_record(record: dict) -> None:
    path = Path(JOURNAL_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(
        path,
        json.dumps(record, indent=2, ensure_ascii=False),
        mode=0o600,
    )

def load_pending_delete() -> dict | None:
    """Load and strictly validate the single in-flight deletion record."""
    path = Path(JOURNAL_PATH)
    if path.is_symlink():
        raise RuntimeError(f"Журнал удаления не может быть символьной ссылкой: {path}")
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise RuntimeError(
            f"Не удалось безопасно открыть журнал удаления: {path}"
        ) from exc

    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise RuntimeError(f"Журнал удаления должен быть обычным файлом: {path}")
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise RuntimeError(
                f"Небезопасный владелец или права журнала удаления: {path}"
            )
        if info.st_size > _MAX_JOURNAL_SIZE:
            raise RuntimeError(f"Журнал удаления слишком велик: {path}")
        with os.fdopen(fd, "r", encoding="utf-8") as file:
            fd = -1
            record = json.load(file)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Не удалось прочитать журнал удаления: {path}") from exc
    finally:
        if fd >= 0:
            os.close(fd)
    return _validate_record(record)


def has_pending_delete() -> bool:
    """Return whether a deletion is pending; corruption is deliberately fatal."""
    return load_pending_delete() is not None


def prepare_delete(
    protocol: str,
    username: str,
    *,
    public_key: str | None = None,
    ip: str | None = None,
) -> dict:
    """Durably record administrator intent before changing protocol state."""
    if not isinstance(protocol, str) or protocol not in _PROTOCOLS:
        raise ValueError(f"Неизвестный протокол: {protocol}")
    if (
        not isinstance(username, str)
        or not username
        or len(username) > 256
        or any(ord(char) < 32 for char in username)
    ):
        raise ValueError("Некорректное имя клиента")
    if protocol == "awg":
        if (
            not isinstance(public_key, str)
            or not public_key
            or len(public_key) > 256
            or any(ord(char) < 33 or char.isspace() for char in public_key)
            or not isinstance(ip, str)
            or not ip
        ):
            raise ValueError("Для журналирования AWG нужны корректные PublicKey и IP")
        try:
            ipaddress.ip_address(ip)
        except ValueError as exc:
            raise ValueError("Для журналирования AWG указан некорректный IP") from exc
    elif public_key is not None or ip is not None:
        raise ValueError("Поля PublicKey и IP допустимы только для AWG")

    pending = load_pending_delete()
    if pending is not None:
        raise RuntimeError(
            "Есть незавершённое удаление клиента "
            f"{pending['username']!r} ({pending['protocol']}). "
            "Сначала выполните восстановление."
        )

    record = {
        "schema_version": _SCHEMA_VERSION,
        "operation_id": uuid.uuid4().hex,
        "action": "delete_client",
        "protocol": protocol,
        "username": username,
        "phase": "prepared",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    if protocol == "awg":
        record["public_key"] = public_key
        record["ip"] = ip

    _validate_record(record)
    _write_record(record)
    return record


def set_delete_phase(operation_id: str, phase: str) -> None:
    if phase not in _PHASES:
        raise ValueError(f"Неизвестная фаза удаления: {phase}")
    record = load_pending_delete()
    if record is None or record["operation_id"] != operation_id:
        raise RuntimeError("Журнал удаления изменился во время операции")
    phase_order = {
        "prepared": 0,
        "protocol_applied": 1,
        "metadata_applied": 2,
        "committed": 3,
    }
    current_order = phase_order[record["phase"]]
    next_order = phase_order[phase]
    if next_order < current_order:
        raise RuntimeError("Запрещён обратный переход фазы удаления")
    if next_order > current_order + 1:
        raise RuntimeError("Запрещён пропуск фазы удаления")
    if next_order == current_order:
        return
    record["phase"] = phase
    _write_record(record)


def clear_pending_delete(operation_id: str) -> None:
    record = load_pending_delete()
    if record is None:
        return
    if record["operation_id"] != operation_id:
        raise RuntimeError("Отказ от удаления чужой записи журнала")
    if record["phase"] != "committed":
        raise RuntimeError("Нельзя очистить журнал до фиксации удаления")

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


def _recover_awg(record: dict) -> None:
    from data.storage import load_awg_registry, save_awg_registry
    from services.awg.config_manager import (
        load_awg_config,
        parse_awg_peers,
        remove_peer_from_config,
    )
    from services.awg.runtime import _parse_show_output

    public_key = record["public_key"]
    username = record["username"]
    registry = load_awg_registry()
    if not isinstance(registry, dict):
        raise RuntimeError("Некорректный реестр AWG при восстановлении удаления")
    name_matches = [
        name for name in registry
        if isinstance(name, str) and name.casefold() == username.casefold()
    ]
    key_matches = [
        name for name, peer in registry.items()
        if isinstance(peer, dict) and peer.get("pubkey") == public_key
    ]
    if len(name_matches) > 1 or len(key_matches) > 1:
        raise RuntimeError("В реестре AWG обнаружены неоднозначные записи клиента")
    if name_matches:
        named_peer = registry[name_matches[0]]
        if not isinstance(named_peer, dict) or named_peer.get("pubkey") != public_key:
            raise RuntimeError("Имя клиента AWG теперь принадлежит другому PublicKey")

    config = load_awg_config()
    configured = [
        peer for peer in parse_awg_peers(config)
        if peer.public_key == public_key
    ]
    if len(configured) > 1:
        raise RuntimeError("В awg0.conf найдено несколько peer с этим PublicKey")

    awg_binary = shutil.which("awg")
    if awg_binary is None:
        raise RuntimeError("Команда awg недоступна для восстановления удаления")

    show = subprocess.run(
        [awg_binary, "show", "awg0"],
        capture_output=True,
        text=True,
        check=False,
        timeout=5,
    )
    if show.returncode == 0:
        runtime_peers = _parse_show_output(show.stdout)
        if public_key in runtime_peers:
            removed = subprocess.run(
                [awg_binary, "set", "awg0", "peer", public_key, "remove"],
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )
            if removed.returncode:
                raise RuntimeError(
                    removed.stderr.strip() or "Не удалось удалить AWG peer из runtime"
                )
            verification = subprocess.run(
                [awg_binary, "show", "awg0"],
                capture_output=True,
                text=True,
                check=False,
                timeout=5,
            )
            if verification.returncode != 0:
                raise RuntimeError(
                    "Не удалось проверить AWG runtime после удаления peer"
                )
            if public_key in _parse_show_output(verification.stdout):
                raise RuntimeError(
                    "AWG peer остался в runtime после команды удаления"
                )
    else:
        service = subprocess.run(
            ["systemctl", "is-active", "--quiet", "awg-quick@awg0.service"],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        if service.returncode != 3:
            raise RuntimeError(
                "Не удалось достоверно определить состояние AWG runtime; "
                "автоматическое восстановление остановлено"
            )

    if configured and not remove_peer_from_config(public_key):
        raise RuntimeError("Не удалось удалить AWG peer из awg0.conf")

    remove_names = set(name_matches + key_matches)
    if remove_names:
        updated_registry = {
            name: peer for name, peer in registry.items()
            if name not in remove_names
        }
        save_awg_registry(updated_registry)

    # A successful write call is not proof of durable state. Read both stores
    # back before allowing the delete journal to advance and be cleared.
    verified_registry = load_awg_registry()
    if not isinstance(verified_registry, dict):
        raise RuntimeError("Некорректный реестр AWG после восстановления удаления")
    if any(
        isinstance(name, str) and name.casefold() == username.casefold()
        for name in verified_registry
    ) or any(
        isinstance(peer, dict) and peer.get("pubkey") == public_key
        for peer in verified_registry.values()
    ):
        raise RuntimeError("AWG registry still contains the deleted client")

    verified_config = [
        peer for peer in parse_awg_peers(load_awg_config())
        if peer.public_key == public_key
    ]
    if verified_config:
        raise RuntimeError("AWG config still contains the deleted peer")


def _recover_protocol(record: dict) -> None:
    protocol = record["protocol"]
    username = record["username"]

    if protocol == "vless":
        from services.xray.config_manager import (
            _sync_vless_client_routes,
            load_xray_config,
            remove_client_from_all_inbounds,
        )
        from services.xray.config_transaction import apply_xray_config
        from utils.service_control import get_service_state, restart_service

        original = load_xray_config()
        candidate = json.loads(json.dumps(original))
        remove_client_from_all_inbounds(candidate, username)
        _sync_vless_client_routes(candidate, username)
        if candidate != original:
            apply_xray_config(
                candidate,
                expected_config=original,
                service_policy="preserve",
            )
        elif record["phase"] in {"prepared", "protocol_applied"}:
            service_state = get_service_state("xray")
            if service_state == "active":
                restart_service("xray")
                if get_service_state("xray") != "active":
                    raise RuntimeError("Xray не активен после восстановления удаления")
            elif service_state not in {"inactive", "failed", "dead"}:
                raise RuntimeError(
                    "Не удалось определить состояние Xray при восстановлении удаления"
                )
        return

    if protocol == "awg":
        _recover_awg(record)
        return

    if protocol == "hysteria":
        from services.hysteria.client_manager import (
            _restart_service,
            _service_is_active,
        )
        from services.hysteria.config_manager import (
            get_hysteria_users,
            load_hysteria_config,
            save_hysteria_config,
        )

        config = load_hysteria_config()
        auth = config.get("auth")
        if not isinstance(auth, dict) or not isinstance(auth.get("userpass"), dict):
            raise RuntimeError("Некорректный раздел auth.userpass в Hysteria 2")
        users = get_hysteria_users(config)
        matches = [
            name for name in users if name.casefold() == username.casefold()
        ]
        if len(matches) > 1:
            raise RuntimeError("В Hysteria 2 найдено несколько одноимённых клиентов")
        if matches:
            del auth["userpass"][matches[0]]

        # Recovery is roll-forward: persist the desired config and reapply it
        # without starting a service that was intentionally stopped.
        save_hysteria_config(config)
        if _service_is_active():
            _restart_service()
            if not _service_is_active():
                raise RuntimeError("Hysteria 2 не активна после восстановления")
        return

    if protocol == "naiveproxy":
        from services.naiveproxy.client_manager import (
            CADDYFILE,
            _reload_service,
            _restart_service,
            _service_is_active,
        )
        from services.naiveproxy.config_manager import (
            build_caddyfile,
            load_naive_config,
            save_naive_config,
        )
        from utils.atomic import atomic_write

        config = load_naive_config()
        users = config.get("users")
        if not isinstance(users, dict) or not users:
            raise RuntimeError("Некорректный список пользователей NaiveProxy")
        matches = [
            name for name in users
            if isinstance(name, str) and name.casefold() == username.casefold()
        ]
        if len(matches) > 1:
            raise RuntimeError("В NaiveProxy найдено несколько одноимённых клиентов")
        if matches:
            if len(users) <= 1:
                raise RuntimeError(
                    "В NaiveProxy остался последний пользователь; "
                    "автоматическое удаление небезопасно"
                )
            del users[matches[0]]

        save_naive_config(config)
        atomic_write(CADDYFILE, build_caddyfile(config))
        if _service_is_active():
            try:
                _reload_service()
            except Exception:
                # A legacy running Caddy process may still have its Admin API
                # disabled even though the persisted Caddyfile enables it.
                _restart_service()
            if not _service_is_active():
                raise RuntimeError("NaiveProxy не активен после восстановления")
        return

    raise RuntimeError(f"Неизвестный протокол восстановления: {protocol}")


@client_operation_lock(allow_pending_delete=True, allow_pending_rename=True)
def recover_pending_client_delete() -> bool:
    """Finish an administrator-confirmed deletion before the bot starts."""
    record = load_pending_delete()
    if record is None:
        return False

    from services.client_rename_journal import has_pending_client_rename

    if has_pending_client_rename():
        raise RuntimeError(
            "Одновременно обнаружены журналы rename и delete; "
            "автоматическое восстановление остановлено"
        )


    operation_id = record["operation_id"]
    if record["phase"] in {"metadata_applied", "committed"}:
        if record["phase"] == "metadata_applied":
            set_delete_phase(operation_id, "committed")
        clear_pending_delete(operation_id)
        logger.warning(
            "client.delete.recovery.cleaned | protocol=%s | username=%s",
            record["protocol"],
            record["username"],
        )
        return True

    _recover_protocol(record)
    if record["phase"] == "prepared":
        set_delete_phase(operation_id, "protocol_applied")

    from services.client_service import _remove_client_metadata

    _remove_client_metadata(record["username"], proto=record["protocol"])
    set_delete_phase(operation_id, "metadata_applied")
    set_delete_phase(operation_id, "committed")
    clear_pending_delete(operation_id)

    logger.warning(
        "client.delete.recovery.completed | protocol=%s | username=%s",
        record["protocol"],
        record["username"],
    )
    return True
