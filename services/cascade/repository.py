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
    if (
        not isinstance(data, dict)
        or type(data.get("schema_version")) is not int
        or data["schema_version"] != 1
    ):
        raise ValueError("Неподдерживаемый формат реестра VPN-каскада")
    nodes = data.get("nodes")
    chains = data.get("chains")
    if not isinstance(nodes, dict) or not isinstance(chains, dict):
        raise ValueError("Повреждена структура реестра VPN-каскада")

    from services.cascade.models import Cascade, CascadeServer

    validated_nodes = {}
    for node_id, record in nodes.items():
        if not isinstance(record, dict) or node_id != record.get("id"):
            raise ValueError("Повреждена запись узла VPN-каскада")
        try:
            validated = CascadeServer(**record).to_dict()
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Повреждена запись узла VPN-каскада") from exc
        if validated["id"] != node_id:
            raise ValueError("ID узла не совпадает с ключом реестра")
        validated_nodes[node_id] = validated

    for chain_id, record in chains.items():
        if not isinstance(record, dict) or chain_id != record.get("id"):
            raise ValueError("Повреждена запись цепочки VPN-каскада")
        try:
            chain = Cascade(**record)
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Повреждена запись цепочки VPN-каскада") from exc
        if chain.id != chain_id:
            raise ValueError("ID цепочки не совпадает с ключом реестра")
        entry = validated_nodes.get(chain.entry_node_id)
        exit_node = validated_nodes.get(chain.exit_node_id)
        if (
            entry is None
            or exit_node is None
            or "entry" not in entry["roles"]
            or "exit" not in exit_node["roles"]
        ):
            raise ValueError("Цепочка ссылается на отсутствующие или неподходящие узлы")
    return data


def load_registry() -> dict:
    from data.storage import _load_json

    return deepcopy(_validate_registry(_load_json(str(CASCADE_REGISTRY), _DEFAULT)))


def save_node(node: dict) -> dict:
    from services.cascade.models import CascadeServer

    if not isinstance(node, dict):
        raise ValueError("Данные узла должны быть объектом")
    roles = node.get("roles", ("entry", "exit"))
    if not isinstance(roles, (list, tuple)):
        raise ValueError("Роли узла должны быть списком или кортежем")
    xray_managed = node.get("xray_managed", False)
    if not isinstance(xray_managed, bool):
        raise ValueError("xray_managed должен иметь логический тип")

    validated = CascadeServer(
        id=node["id"],
        name=node["name"],
        host=node["host"],
        location=node.get("location", ""),
        roles=tuple(roles),
        ssh_port=node.get("ssh_port", 22),
        ssh_user=node.get("ssh_user", "root"),
        xray_managed=xray_managed,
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

    if not isinstance(chain, dict):
        raise ValueError("Данные цепочки должны быть объектом")
    enabled = chain.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ValueError("enabled должен иметь логический тип")

    node_ids = chain.get("node_ids")
    if not isinstance(node_ids, (list, tuple)):
        raise ValueError("Состав цепочки должен быть списком или кортежем")

    validated = Cascade(
        id=chain["id"],
        name=chain["name"],
        node_ids=tuple(node_ids),
        enabled=enabled,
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


def create_node(node: dict) -> dict:
    """Создаёт узел, не перезаписывая существующую запись."""
    from services.cascade.models import CascadeServer

    if not isinstance(node, dict):
        raise ValueError("Данные узла должны быть объектом")

    roles = node.get("roles", ("entry", "exit"))
    if not isinstance(roles, (list, tuple)):
        raise ValueError("Роли узла должны быть списком или кортежем")

    xray_managed = node.get("xray_managed", False)
    if not isinstance(xray_managed, bool):
        raise ValueError("xray_managed должен иметь логический тип")

    validated = CascadeServer(
        id=node["id"],
        name=node["name"],
        host=node["host"],
        location=node.get("location", ""),
        roles=tuple(roles),
        ssh_port=node.get("ssh_port", 22),
        ssh_user=node.get("ssh_user", "root"),
        xray_managed=xray_managed,
    ).to_dict()

    def update(current):
        registry = _validate_registry(current)
        if validated["id"] in registry["nodes"]:
            raise ValueError(f"Узел с ID {validated['id']} уже существует")
        registry["nodes"][validated["id"]] = validated
        return registry

    return update_json(CASCADE_REGISTRY, _DEFAULT, update)


def create_chain(chain: dict) -> dict:
    """Создаёт цепочку, не перезаписывая существующую запись."""
    from services.cascade.models import Cascade

    if not isinstance(chain, dict):
        raise ValueError("Данные цепочки должны быть объектом")

    node_ids = chain.get("node_ids")
    if not isinstance(node_ids, (list, tuple)):
        raise ValueError("Состав цепочки должен быть списком или кортежем")

    enabled = chain.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ValueError("enabled должен иметь логический тип")

    validated = Cascade(
        id=chain["id"],
        name=chain["name"],
        node_ids=tuple(node_ids),
        enabled=enabled,
        status=chain.get("status", "draft"),
    ).to_dict()

    def update(current):
        registry = _validate_registry(current)

        if validated["id"] in registry["chains"]:
            raise ValueError(f"Цепочка с ID {validated['id']} уже существует")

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


def update_chain_status(chain_id: str, expected_node_ids: list[str]) -> dict:
    """Атомарно обновляет статус цепочки, не перезаписывая остальные поля."""
    from services.cascade.models import _ID_RE

    if not isinstance(chain_id, str) or not _ID_RE.fullmatch(chain_id):
        raise ValueError("Некорректный ID цепочки")
    if (
        not isinstance(expected_node_ids, (list, tuple))
        or len(expected_node_ids) != 2
        or not all(
            isinstance(node_id, str) and node_id.strip()
            for node_id in expected_node_ids
        )
        or expected_node_ids[0] == expected_node_ids[1]
    ):
        raise ValueError("Ожидается состав цепочки из двух разных узлов")

    expected_node_ids = list(expected_node_ids)

    def update(current):
        registry = _validate_registry(current)
        chain = registry["chains"].get(chain_id)
        if not chain:
            raise ValueError("Цепочка не найдена в реестре")
        if chain.get("node_ids") != expected_node_ids:
            raise ValueError("Состав цепочки изменился")
        chain["enabled"] = True
        chain["status"] = "active"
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
