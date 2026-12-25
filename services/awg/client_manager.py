"""Модуль управления клиентами AmneziaWG.
Содержит функции создания и удаления клиентов.
Работает с реестром awg_users.json, running config и awg0.conf.
"""

import shutil
import subprocess

from config.paths import AWG_CONF
from data.storage import load_awg_registry, save_awg_registry
from services.awg.config_manager import (
    add_peer_to_config,
    get_awg_readiness,
    load_awg_config,
    parse_awg_peers,
    remove_peer_from_config,
    save_awg_config,
)
from services.awg.ip_manager import find_free_awg_ip
from utils.client_operation_lock import client_operation_lock
from utils.logger import logger
from utils.validators import (
    is_username_unique_awg,
    is_username_unique_vless,
)


@client_operation_lock
def awg_add_user(username: str) -> tuple[bool, str]:
    """
    Создаёт нового клиента AmneziaWG.

    Процесс:
    1. Проверка уникальности имени (case-insensitive)
    2. Генерация приватного и публичного ключей (awg genkey/pubkey)
    3. Поиск свободного IP (10.66.66.8-99)
    4. Добавление в реестр awg_users.json
    5. Добавление в running config (awg set)
    6. Добавление в awg0.conf (для персистентности)

    Args:
        username: Имя клиента (латиница, цифры, _ -)

    Returns:
        (success, message): Кортеж (True, IP) или (False, ошибка)
    """
    try:
        # Проверка уникальности
        if not is_username_unique_awg(username):
            return False, "❌ Уже существует (без учёта регистра)"

        if not is_username_unique_vless(username):
            return False, "❌ Уже существует (без учёта регистра)"

        if shutil.which("awg") is None:
            return False, "❌ AWG не установлен"

        if not AWG_CONF.is_file():
            return False, f"❌ Путь AWG не найден: {AWG_CONF}"

        config = load_awg_config()
        ready, problems = get_awg_readiness(config)
        if not ready:
            details = "\n".join(f"• {problem}" for problem in problems)
            return (
                False,
                "❌ Конфигурация AWG не готова к созданию клиента.\n\n"
                f"Причина:\n{details}\n\n"
                "⚙️ Настройте awg0.conf и повторите создание клиента.",
            )

        # Генерация ключей
        priv = subprocess.run(
            ["awg", "genkey"], capture_output=True, text=True, check=True
        ).stdout.strip()

        pub = subprocess.run(
            ["awg", "pubkey"], input=priv, capture_output=True, text=True, check=True
        ).stdout.strip()

        # Поиск свободного IP
        ip = find_free_awg_ip()
        if not ip:
            return False, "❌ Нет свободных IP (8-99)"

        # Добавление в реестр
        reg = load_awg_registry()
        reg[username] = {"privkey": priv, "pubkey": pub, "ip": ip}
        save_awg_registry(reg)

        # Добавление в running config (без перезапуска службы)
        result = subprocess.run(
            ["awg", "set", "awg0", "peer", pub, "allowed-ips", f"{ip}/32"],
            capture_output=True,
            text=True,
        )

        if getattr(result, "returncode", 0) != 0:
            logger.error(
                "awg.runtime.add_failed | username=%s | ip=%s | error=%s",
                username,
                ip,
                getattr(result, "stderr", ""),
            )
            del reg[username]
            save_awg_registry(reg)
            return False, f"❌ Ошибка AWG runtime: {getattr(result, 'stderr', '')}"

        # Добавление в awg0.conf (для персистентности после перезагрузки)
        try:
            add_peer_to_config(username, pub, ip)
        except Exception as e:
            logger.error(
                "awg.config.add_failed | username=%s | ip=%s | error=%s",
                username,
                ip,
                e,
            )

            rollback = subprocess.run(
                ["awg", "set", "awg0", "peer", pub, "remove"],
                capture_output=True,
                text=True,
            )

            if getattr(rollback, "returncode", 0) != 0:
                logger.error(
                    "awg.runtime.rollback_failed | username=%s | ip=%s | error=%s",
                    username,
                    ip,
                    getattr(rollback, "stderr", ""),
                )

            reg.pop(username, None)
            save_awg_registry(reg)

            return False, f"❌ Ошибка AWG: {e!s}"

        logger.info(
            "awg.client.created | username=%s | ip=%s",
            username,
            ip,
        )
        return True, ip

    except Exception as e:
        logger.error(
            "awg.client.add_failed | username=%s | error=%s",
            username,
            e,
        )
        return False, f"❌ Ошибка AWG: {e!s}"


@client_operation_lock
def awg_del_user(
    username: str,
    *,
    on_commit=None,
) -> tuple[bool, str]:
    """Delete an AWG peer and compensate every completed step on failure."""
    try:
        original_registry = load_awg_registry()
        matching_names = [
            name
            for name in original_registry
            if isinstance(name, str) and name.casefold() == username.casefold()
        ]
        if len(matching_names) > 1:
            return False, "❌ В реестре AWG найдено несколько клиентов с таким именем"
        if not matching_names:
            return False, "❌ Не найден"
        actual_username = matching_names[0]

        peer = original_registry[actual_username]
        pub = peer.get("pubkey")
        if not pub:
            return False, "❌ Нет PublicKey"

        original_config = load_awg_config()
        configured_peers = [
            item for item in parse_awg_peers(original_config) if item.public_key == pub
        ]
        if len(configured_peers) > 1:
            return False, "❌ В awg0.conf найдено несколько peer с этим PublicKey"

        # Prefer the persistent config as the source of truth. Older registry
        # entries may not contain an IP, but the peer block does.
        configured_peer = configured_peers[0] if configured_peers else None
        ip = (
            configured_peer.allowed_ip
            if configured_peer and configured_peer.allowed_ip
            else peer.get("ip")
        )
        if not ip:
            return False, "❌ Нет IP клиента для безопасного отката"
        ip = str(ip).split("/", 1)[0]

        updated_registry = dict(original_registry)
        del updated_registry[actual_username]

        runtime_removed = False
        config_may_have_changed = False
        registry_may_have_changed = False

        def rollback() -> list[str]:
            errors = []
            if registry_may_have_changed:
                try:
                    save_awg_registry(original_registry)
                except Exception as exc:
                    errors.append(f"реестр: {exc}")
            if config_may_have_changed:
                try:
                    save_awg_config(original_config)
                except Exception as exc:
                    errors.append(f"awg0.conf: {exc}")
            if runtime_removed:
                try:
                    result = subprocess.run(
                        [
                            "awg", "set", "awg0", "peer", pub,
                            "allowed-ips", f"{ip}/32",
                        ],
                        capture_output=True,
                        text=True,
                    )
                    if getattr(result, "returncode", 0) != 0:
                        error = (
                            getattr(result, "stderr", "")
                            or "команда завершилась с ошибкой"
                        )
                        logger.error(
                            "awg.runtime.rollback_failed | username=%s | error=%s",
                            actual_username,
                            error,
                        )
                        errors.append(f"runtime: {error}")
                except Exception as exc:
                    errors.append(f"runtime: {exc}")
            return errors

        result = subprocess.run(
            ["awg", "set", "awg0", "peer", pub, "remove"],
            capture_output=True,
            text=True,
        )
        if getattr(result, "returncode", 0) != 0:
            return False, (
                f"❌ Ошибка AWG runtime: {getattr(result, 'stderr', '')}"
            )
        runtime_removed = True

        config_may_have_changed = True
        if not remove_peer_from_config(pub):
            logger.error(
                "awg.config.delete_failed | username=%s | reason=%s",
                actual_username,
                "peer_not_removed",
            )
            rollback_errors = rollback()
            details = (
                f"; ошибки отката: {'; '.join(rollback_errors)}"
                if rollback_errors else ""
            )
            return False, f"❌ Ошибка удаления из awg0.conf{details}"

        registry_may_have_changed = True
        save_awg_registry(updated_registry)

        if on_commit is not None:
            on_commit()

        logger.info("awg.client.deleted | username=%s", actual_username)
        return True, "Удалён"

    except Exception as e:
        rollback_errors = rollback() if "rollback" in locals() else []
        logger.error(
            "awg.client.delete_failed | username=%s | error=%s",
            actual_username if "actual_username" in locals() else username,
            e,
        )
        details = (
            f"; ошибки отката: {'; '.join(rollback_errors)}"
            if rollback_errors else ""
        )
        return False, f"❌ Ошибка AWG: {e!s}{details}"
