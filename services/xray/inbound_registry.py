"""Persistent human-readable names for Xray inbound resources.

Xray tags remain stable technical identifiers. Display names live in this
bot-owned registry and never alter routing references in config.json.
"""

import re
from copy import deepcopy

from config.paths import DATA_DIR
from data.storage import _load_json, update_json

INBOUND_REGISTRY = DATA_DIR / "xray_inbound_registry.json"
_DEFAULT = {"schema_version": 1, "names": {}}
_NAME_RE = re.compile(r"[^\\s].{0,47}", re.DOTALL)


def _validate_registry(data):
    if (
        not isinstance(data, dict)
        or type(data.get("schema_version")) is not int
        or data["schema_version"] != 1
        or not isinstance(data.get("names"), dict)
    ):
        raise ValueError("Повреждён реестр названий inbound")
    for tag, name in data["names"].items():
        if (
            not isinstance(tag, str)
            or not tag.strip()
            or tag != tag.strip()
            or not isinstance(name, str)
            or not name.strip()
            or len(name.strip()) > 48
        ):
            raise ValueError("Некорректная запись названия inbound")
    return data


def load_registry():
    return deepcopy(_validate_registry(_load_json(str(INBOUND_REGISTRY), _DEFAULT)))


def get_inbound_name(tag):
    if not isinstance(tag, str) or not tag:
        return ""
    return load_registry()["names"].get(tag, tag)


def save_inbound_name(tag, name):
    if not isinstance(tag, str) or not tag.strip() or tag != tag.strip():
        raise ValueError("Некорректный tag inbound")
    if not isinstance(name, str):
        raise ValueError("Название inbound должно быть строкой")
    name = name.strip()
    if not name or len(name) > 48 or not _NAME_RE.fullmatch(name):
        raise ValueError("Название должно содержать от 1 до 48 символов")

    def update(current):
        registry = _validate_registry(current)
        registry["names"][tag] = name
        return registry

    return update_json(INBOUND_REGISTRY, _DEFAULT, update)


def delete_inbound_name(tag):
    def update(current):
        registry = _validate_registry(current)
        registry["names"].pop(tag, None)
        return registry

    return update_json(INBOUND_REGISTRY, _DEFAULT, update)
