"""Transactional application of server-wide Xray routing policy."""

import os

from config.paths import DATA_DIR
from data.storage import _load_json, _save_json
from services.xray import config_manager
from services.xray.config_transaction import apply_xray_config
from services.xray.routing_manager import (
    build_policy_rules,
    build_routing_policy_candidate,
    load_routing_policy,
    mark_policy_applied,
    restore_routing_policy,
)
from services.xray.routing_rule_registry import (
    load_rule_registry,
    restore_rule_registry,
    sync_owner_rules,
)
from utils.client_operation_lock import client_operation_lock

_GLOBAL_POLICY_OWNER = "global_policy"
_GLOBAL_POLICY_PRIORITY = 20
_POLICY_COMMIT_JOURNAL = DATA_DIR / "xray_routing_policy_commit.json"
_JOURNAL_SCHEMA_VERSION = 1


def _remove_journal():
    """Remove the journal and durably persist its directory entry."""
    _POLICY_COMMIT_JOURNAL.unlink(missing_ok=True)
    directory_fd = os.open(_POLICY_COMMIT_JOURNAL.parent, os.O_RDONLY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def _read_commit_journal():
    if _POLICY_COMMIT_JOURNAL.is_symlink():
        raise RuntimeError(
            "Журнал фиксации маршрутизации не может быть символьной ссылкой"
        )
    if not _POLICY_COMMIT_JOURNAL.exists():
        return None
    journal = _load_json(str(_POLICY_COMMIT_JOURNAL), {})
    if (
        not isinstance(journal, dict)
        or set(journal)
        != {
            "schema_version",
            "decision",
            "desired",
            "registry_before",
            "policy_before",
        }
        or type(journal.get("schema_version")) is not int
        or journal["schema_version"] != _JOURNAL_SCHEMA_VERSION
        or not isinstance(journal.get("decision"), str)
        or journal["decision"] not in {"commit", "rollback"}
        or not isinstance(journal.get("desired"), dict)
        or not isinstance(journal.get("registry_before"), dict)
        or not isinstance(journal.get("policy_before"), dict)
    ):
        raise RuntimeError(
            "Журнал фиксации маршрутизации повреждён; операции заблокированы"
        )
    return journal


@client_operation_lock
def recover_pending_policy_metadata():
    """Replay or roll back an interrupted metadata commit before new policy work."""
    journal = _read_commit_journal()
    if journal is None:
        return False

    # A commit intent is written from the Xray transaction callback, after
    # config.json has been installed and Xray has passed its health checks.
    # If that callback then fails, config_transaction restores the old config.
    # Comparing the live config with the desired candidate lets recovery
    # distinguish a completed config transaction from a rolled-back one.
    decision = journal["decision"]
    if decision == "commit":
        current_config = config_manager.load_xray_config()
        expected_config = build_routing_policy_candidate(
            current_config,
            journal["desired"],
        )
        decision = "commit" if expected_config == current_config else "rollback"

    if decision == "commit":
        active_rules = [
            rule for _key, rule in build_policy_rules(journal["desired"])
        ]
        sync_owner_rules(
            active_rules,
            _GLOBAL_POLICY_OWNER,
            priority_start=_GLOBAL_POLICY_PRIORITY,
        )
        mark_policy_applied(journal["desired"])
    else:
        restore_rule_registry(journal["registry_before"])
        restore_routing_policy(journal["policy_before"])

    _remove_journal()
    return True


def _commit_policy_metadata(desired, registry_snapshot):
    """Persist commit intent before updating either metadata store."""
    policy_snapshot = load_routing_policy()
    journal = {
        "schema_version": _JOURNAL_SCHEMA_VERSION,
        "decision": "commit",
        "desired": dict(desired),
        "registry_before": registry_snapshot,
        "policy_before": policy_snapshot,
    }
    _save_json(str(_POLICY_COMMIT_JOURNAL), journal)

    try:
        active_policy_rules = [
            rule for _key, rule in build_policy_rules(desired)
        ]
        sync_owner_rules(
            active_policy_rules,
            _GLOBAL_POLICY_OWNER,
            priority_start=_GLOBAL_POLICY_PRIORITY,
        )
        mark_policy_applied(desired)
        _remove_journal()
    except Exception as error:
        rollback_errors = []
        try:
            journal["decision"] = "rollback"
            _save_json(str(_POLICY_COMMIT_JOURNAL), journal)
        except Exception as journal_error:
            # Keep the durable commit intent and both metadata stores intact.
            # Once config_transaction restores config.json, recovery will
            # detect that the desired candidate is no longer active and roll
            # the metadata back. Never roll metadata back without a durable
            # rollback decision: a crash could otherwise replay "commit".
            raise RuntimeError(
                "Не удалось сохранить решение rollback; "
                "метаданные оставлены для восстановления: "
                f"{journal_error}"
            ) from error
        try:
            restore_rule_registry(registry_snapshot)
        except Exception as rollback_error:
            rollback_errors.append(f"реестр: {rollback_error}")
        try:
            restore_routing_policy(policy_snapshot)
        except Exception as rollback_error:
            rollback_errors.append(f"политика: {rollback_error}")
        if not rollback_errors:
            try:
                _remove_journal()
            except Exception as cleanup_error:
                rollback_errors.append(f"удаление журнала: {cleanup_error}")
        if rollback_errors:
            raise RuntimeError(
                "Ошибка фиксации метаданных маршрутизации: "
                f"{error}; ошибки отката: {'; '.join(rollback_errors)}"
            ) from error
        raise


@client_operation_lock
def apply_routing_policy():
    """Apply desired global rules and commit owner metadata after Xray is healthy."""
    policy = load_routing_policy()
    desired = dict(policy["desired"])
    original = config_manager.load_xray_config()
    candidate = build_routing_policy_candidate(original, desired)
    registry_snapshot = load_rule_registry()

    if candidate == original:
        _commit_policy_metadata(desired, registry_snapshot)
        return {
            "changed": False,
            "backup": None,
            "message": "Политика уже применена.",
        }

    if not config_manager.validate_xray_config(candidate):
        raise ValueError("Политика маршрутизации не прошла проверку Xray")

    result = apply_xray_config(
        candidate,
        expected_config=original,
        require_active=True,
        on_commit=lambda: _commit_policy_metadata(
            desired,
            registry_snapshot,
        ),
    )

    return {
        "changed": result["changed"],
        "backup": result["backup"],
        "message": "Политика маршрутизации применена. Xray перезапущен.",
    }
