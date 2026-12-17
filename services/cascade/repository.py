"""Atomic persistence for cascade node and chain registry.

This repository stores metadata only. It never stores SSH private keys or
Reality secrets and never changes Xray configuration.
"""

from copy import deepcopy

from config.paths import DATA_DIR
from data.storage import update_json

CASCADE_REGISTRY = DATA_DIR / "vpn_cascade_registry.json"
_DEFAULT = {"schema_version": 1, "nodes": {}, "chains": {}}


def _validate_registry(data: dict) -> dict:
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise ValueError("Неподдерживаемый формат реестра VPN-каскада")
    if not isinstance(data.get("nodes"), dict) or not isinstance(
        data.get("chains"), dict
    ):
        raise ValueError("Повреждена структура реестра VPN-каскада")
    return data


def load_registry() -> dict:
    from data.storage import _load_json

    return deepcopy(_validate_registry(_load_json(str(CASCADE_REGISTRY), _DEFAULT)))


def save_node(node: dict) -> dict:
    from services.cascade.models import CascadeServer

    validated = CascadeServer(
        id=node["id"],
        name=node["name"],
        host=node["host"],
        location=node.get("location", ""),
        roles=tuple(node.get("roles", ("entry", "exit"))),
        ssh_port=node.get("ssh_port", 22),
        ssh_user=node.get("ssh_user", "root"),
        xray_managed=bool(node.get("xray_managed", False)),
    ).to_dict()

    def update(current):
        registry = _validate_registry(current)
        registry["nodes"][validated["id"]] = validated
        return registry

    return update_json(CASCADE_REGISTRY, _DEFAULT, update)


def delete_node(node_id: str) -> dict:
    def update(current):
        registry = _validate_registry(current)
        if any(
            node_id in chain.get("node_ids", [])
            for chain in registry["chains"].values()
        ):
            raise ValueError("Нельзя удалить узел, используемый цепочкой")
        registry["nodes"].pop(node_id, None)
        return registry

    return update_json(CASCADE_REGISTRY, _DEFAULT, update)


def save_chain(chain: dict) -> dict:
    from services.cascade.models import Cascade

    validated = Cascade(
        id=chain["id"],
        name=chain["name"],
        node_ids=tuple(chain["node_ids"]),
        enabled=bool(chain.get("enabled", False)),
        status=chain.get("status", "draft"),
    ).to_dict()

    def update(current):
        registry = _validate_registry(current)
        nodes = registry["nodes"]
        entry = nodes.get(validated["node_ids"][0])
        exit_node = nodes.get(validated["node_ids"][1])
        if not entry or not exit_node:
            raise ValueError("Оба узла цепочки должны быть зарегистрированы")
        if "entry" not in entry.get("roles", []) or "exit" not in exit_node.get(
            "roles", []
        ):
            raise ValueError("Роли узлов не соответствуют направлению вход → выход")
        registry["chains"][validated["id"]] = validated
        return registry

    return update_json(CASCADE_REGISTRY, _DEFAULT, update)


def delete_chain(chain_id: str) -> dict:
    def update(current):
        registry = _validate_registry(current)
        if chain_id not in registry["chains"]:
            raise ValueError("Цепочка не найдена в реестре")
        registry["chains"].pop(chain_id)
        return registry

    return update_json(CASCADE_REGISTRY, _DEFAULT, update)
