"""Persistent ownership metadata for server-wide Xray routing rules.

Xray's native JSON schema remains untouched. Stable IDs, owners and UI priority
live in a validated sidecar registry and are matched to rules by content hash.
"""

import hashlib
import json
import uuid
from copy import deepcopy

from config.paths import DATA_DIR
from data.storage import _load_json, _save_json, update_json

ROUTING_RULE_REGISTRY_PATH = DATA_DIR / "xray_routing_rules.json"
_REGISTRY_SCHEMA_VERSION = 1
_DEFAULT_REGISTRY = {"schema_version": _REGISTRY_SCHEMA_VERSION, "rules": []}


def rule_fingerprint(rule):
    """Return a deterministic fingerprint for a JSON-compatible Xray rule."""
    if not isinstance(rule, dict) or not rule:
        raise ValueError("Правило маршрутизации должно быть непустым объектом")
    try:
        payload = json.dumps(
            rule,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as error:
        raise ValueError(
            "Правило маршрутизации должно содержать только JSON-данные"
        ) from error
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _validate_registry(registry):
    if (
        not isinstance(registry, dict)
        or type(registry.get("schema_version")) is not int
        or registry.get("schema_version") != _REGISTRY_SCHEMA_VERSION
        or not isinstance(registry.get("rules"), list)
    ):
        raise ValueError("Повреждён реестр правил маршрутизации Xray")

    seen_ids = set()
    seen_fingerprints = set()
    for entry in registry["rules"]:
        if not isinstance(entry, dict):
            raise ValueError("Запись реестра маршрутизации должна быть объектом")
        rule_id = entry.get("id")
        owner = entry.get("owner")
        fingerprint = entry.get("fingerprint")
        priority = entry.get("priority")
        if not isinstance(rule_id, str) or not rule_id.strip():
            raise ValueError("У правила отсутствует стабильный ID")
        if rule_id in seen_ids:
            raise ValueError(f"Повторяющийся ID правила: {rule_id}")
        if rule_id != rule_id.strip():
            raise ValueError(f"ID правила {rule_id!r} содержит пробелы по краям")
        seen_ids.add(rule_id)
        if not isinstance(owner, str) or not owner.strip():
            raise ValueError(f"У правила {rule_id} отсутствует владелец")
        if owner != owner.strip():
            raise ValueError(
                f"Владелец правила {rule_id} содержит пробелы по краям"
            )
        if (
            not isinstance(fingerprint, str)
            or len(fingerprint) != 64
            or any(char not in "0123456789abcdef" for char in fingerprint)
        ):
            raise ValueError(f"Некорректный fingerprint правила {rule_id}")
        if fingerprint in seen_fingerprints:
            raise ValueError(
                f"Повторяющийся fingerprint правила {rule_id}"
            )
        seen_fingerprints.add(fingerprint)
        if type(priority) is not int:
            raise ValueError(f"Некорректный приоритет правила {rule_id}")
    return registry


def load_rule_registry():
    """Load a validated copy of the sidecar registry."""
    stored = _load_json(str(ROUTING_RULE_REGISTRY_PATH), _DEFAULT_REGISTRY)
    return deepcopy(_validate_registry(stored))


def restore_rule_registry(snapshot):
    """Restore a previously captured, validated registry snapshot."""
    validated = _validate_registry(deepcopy(snapshot))
    _save_json(str(ROUTING_RULE_REGISTRY_PATH), validated)
    return deepcopy(validated)


def register_rule(rule, owner, *, priority=100, rule_id=None):
    """Register ownership metadata without modifying the active Xray config."""
    fingerprint = rule_fingerprint(rule)
    if not isinstance(owner, str) or not owner.strip():
        raise ValueError("Владелец правила должен быть непустой строкой")
    if owner != owner.strip():
        raise ValueError("Владелец правила не должен содержать пробелы по краям")
    if type(priority) is not int:
        raise ValueError("Приоритет правила должен быть целым числом")
    stable_id = rule_id or str(uuid.uuid4())
    if not isinstance(stable_id, str) or not stable_id.strip():
        raise ValueError("ID правила должен быть непустой строкой")
    if stable_id != stable_id.strip():
        raise ValueError("ID правила не должен содержать пробелы по краям")

    def update(current):
        registry = _validate_registry(current)
        if any(entry["id"] == stable_id for entry in registry["rules"]):
            raise ValueError(f"ID правила уже зарегистрирован: {stable_id}")
        if any(
            entry["fingerprint"] == fingerprint for entry in registry["rules"]
        ):
            raise ValueError("Такое правило уже зарегистрировано в реестре")
        registry["rules"].append(
            {
                "id": stable_id,
                "owner": owner.strip(),
                "priority": priority,
                "fingerprint": fingerprint,
            }
        )
        return registry

    updated = update_json(ROUTING_RULE_REGISTRY_PATH, _DEFAULT_REGISTRY, update)
    return deepcopy(next(item for item in updated["rules"] if item["id"] == stable_id))


def update_rule_metadata(rule_id, rule, *, owner=None, priority=None):
    """Update a registered rule fingerprint while preserving its stable ID."""
    fingerprint = rule_fingerprint(rule)
    if owner is not None and (
        not isinstance(owner, str) or not owner.strip()
    ):
        raise ValueError("Владелец правила должен быть непустой строкой")
    if owner is not None and owner != owner.strip():
        raise ValueError("Владелец правила не должен содержать пробелы по краям")
    if priority is not None and type(priority) is not int:
        raise ValueError("Приоритет правила должен быть целым числом")

    def update(current):
        registry = _validate_registry(current)
        entry = next(
            (item for item in registry["rules"] if item["id"] == rule_id),
            None,
        )
        if entry is None:
            raise KeyError(f"Правило не найдено в реестре: {rule_id}")
        if any(
            item["id"] != rule_id and item["fingerprint"] == fingerprint
            for item in registry["rules"]
        ):
            raise ValueError("Такое правило уже зарегистрировано в реестре")
        entry["fingerprint"] = fingerprint
        if owner is not None:
            entry["owner"] = owner.strip()
        if priority is not None:
            entry["priority"] = priority
        return registry

    updated = update_json(ROUTING_RULE_REGISTRY_PATH, _DEFAULT_REGISTRY, update)
    return deepcopy(next(item for item in updated["rules"] if item["id"] == rule_id))


def unregister_rule(rule_id):
    """Remove metadata only; this function never edits Xray routing rules."""
    def update(current):
        registry = _validate_registry(current)
        remaining = [item for item in registry["rules"] if item["id"] != rule_id]
        if len(remaining) == len(registry["rules"]):
            raise KeyError(f"Правило не найдено в реестре: {rule_id}")
        registry["rules"] = remaining
        return registry

    updated = update_json(ROUTING_RULE_REGISTRY_PATH, _DEFAULT_REGISTRY, update)
    return deepcopy(updated)


def reconcile_rule_registry(rules):
    """Report registered rules present or absent in the active Xray config."""
    if not isinstance(rules, list) or any(not isinstance(rule, dict) for rule in rules):
        raise ValueError("Список правил Xray имеет некорректный формат")
    registry = load_rule_registry()
    active_fingerprints = {}
    for index, rule in enumerate(rules):
        fingerprint = rule_fingerprint(rule)
        active_fingerprints.setdefault(fingerprint, []).append(index)

    matched = []
    missing = []
    ambiguous = []
    for entry in registry["rules"]:
        indexes = active_fingerprints.get(entry["fingerprint"], [])
        result = {**entry, "active_indexes": list(indexes)}
        if not indexes:
            missing.append(result)
        elif len(indexes) > 1:
            ambiguous.append(result)
        else:
            matched.append(result)
    return {
        "matched": matched,
        "missing": missing,
        "ambiguous": ambiguous,
        "unregistered_indexes": [
            index
            for index, rule in enumerate(rules)
            if not any(
                entry["fingerprint"] == rule_fingerprint(rule)
                for entry in registry["rules"]
            )
        ],
    }



def sync_owner_rules(rules, owner, *, priority_start=100):
    """Synchronize one owner's metadata to its complete active rule set.

    Existing IDs are preserved by fingerprint. Rules owned by other components
    are never modified. This changes sidecar metadata only, not Xray config.
    """
    if not isinstance(rules, list) or any(
        not isinstance(rule, dict) for rule in rules
    ):
        raise ValueError("Список правил Xray имеет некорректный формат")
    if not isinstance(owner, str) or not owner.strip():
        raise ValueError("Владелец правил должен быть непустой строкой")
    if owner != owner.strip():
        raise ValueError("Владелец правил не должен содержать пробелы по краям")
    if type(priority_start) is not int:
        raise ValueError("Начальный приоритет должен быть целым числом")

    desired = []
    fingerprints = set()
    for offset, rule in enumerate(rules):
        fingerprint = rule_fingerprint(rule)
        if fingerprint in fingerprints:
            raise ValueError("Набор владельца содержит повторяющиеся правила")
        fingerprints.add(fingerprint)
        desired.append((fingerprint, priority_start + offset))

    def update(current):
        registry = _validate_registry(current)
        other_entries = [
            entry for entry in registry["rules"] if entry["owner"] != owner
        ]
        other_fingerprints = {entry["fingerprint"] for entry in other_entries}
        if fingerprints.intersection(other_fingerprints):
            raise ValueError("Целевое правило уже принадлежит другому компоненту")

        previous = {
            entry["fingerprint"]: entry
            for entry in registry["rules"]
            if entry["owner"] == owner
        }
        synchronized = []
        for fingerprint, priority in desired:
            existing = previous.get(fingerprint)
            synchronized.append(
                {
                    "id": existing["id"] if existing else str(uuid.uuid4()),
                    "owner": owner.strip(),
                    "priority": priority,
                    "fingerprint": fingerprint,
                }
            )
        registry["rules"] = other_entries + synchronized
        return registry

    updated = update_json(ROUTING_RULE_REGISTRY_PATH, _DEFAULT_REGISTRY, update)
    return deepcopy(
        [entry for entry in updated["rules"] if entry["owner"] == owner.strip()]
    )


def _locate_owned_rule(rules, rule_id, requester):
    """Resolve one unambiguous active rule and enforce its registered owner."""
    if not isinstance(rules, list) or any(
        not isinstance(rule, dict) for rule in rules
    ):
        raise ValueError("Список правил Xray имеет некорректный формат")
    if not isinstance(requester, str) or not requester.strip():
        raise ValueError("Инициатор операции должен быть указан")
    if requester != requester.strip():
        raise ValueError("Инициатор операции не должен содержать пробелы по краям")
    registry = load_rule_registry()
    entry = next(
        (item for item in registry["rules"] if item["id"] == rule_id),
        None,
    )
    if entry is None:
        raise KeyError(f"Правило не найдено в реестре: {rule_id}")
    if entry["owner"] != requester:
        raise PermissionError(
            f"Правило {rule_id} принадлежит компоненту {entry['owner']!r}"
        )
    indexes = [
        index
        for index, rule in enumerate(rules)
        if rule_fingerprint(rule) == entry["fingerprint"]
    ]
    if len(indexes) != 1:
        reason = "отсутствует" if not indexes else "неоднозначно"
        raise ValueError(
            f"Активное правило {rule_id} {reason}; изменение запрещено"
        )
    return registry, entry, indexes[0]


def plan_rule_update(rules, rule_id, replacement, *, requester):
    """Build an owner-checked rule replacement without persisting any changes."""
    replacement_fingerprint = rule_fingerprint(replacement)
    registry, entry, index = _locate_owned_rule(rules, rule_id, requester)
    if any(
        item["id"] != rule_id
        and item["fingerprint"] == replacement_fingerprint
        for item in registry["rules"]
    ):
        raise ValueError("Целевое правило уже зарегистрировано под другим ID")
    candidate = deepcopy(rules)
    candidate[index] = deepcopy(replacement)
    return {
        "rules": candidate,
        "index": index,
        "id": entry["id"],
        "owner": entry["owner"],
        "priority": entry["priority"],
    }


def plan_rule_removal(rules, rule_id, *, requester):
    """Build an owner-checked rule removal without touching other rules."""
    _registry, entry, index = _locate_owned_rule(rules, rule_id, requester)
    candidate = deepcopy(rules)
    del candidate[index]
    return {
        "rules": candidate,
        "index": index,
        "id": entry["id"],
        "owner": entry["owner"],
        "priority": entry["priority"],
    }
