import pytest

from services.cascade import repository
from services.cascade.models import Cascade, CascadeServer


def _node(node_id, role):
    return {
        "id": node_id,
        "name": node_id,
        "host": f"{node_id}.example.net",
        "roles": [role],
    }


def _setup_registry(tmp_path, monkeypatch):
    monkeypatch.setattr(repository, "CASCADE_REGISTRY", tmp_path / "registry.json")
    repository.create_node(_node("entry-a", "entry"))
    repository.create_node(_node("exit-a", "exit"))


def test_create_node_creates_record_without_overwriting(tmp_path, monkeypatch):
    _setup_registry(tmp_path, monkeypatch)

    with pytest.raises(ValueError, match="уже существует"):
        repository.create_node(
            {
                "id": "entry-a",
                "name": "Changed",
                "host": "changed.example.net",
                "roles": ["entry"],
            }
        )

    saved = repository.load_registry()["nodes"]["entry-a"]
    assert saved["name"] == "entry-a"
    assert saved["host"] == "entry-a.example.net"


def test_create_node_rejects_string_boolean(tmp_path, monkeypatch):
    _setup_registry(tmp_path, monkeypatch)

    with pytest.raises(ValueError, match="логический тип"):
        repository.create_node(
            {
                "id": "node-b",
                "name": "Node B",
                "host": "node-b.example.net",
                "xray_managed": "false",
            }
        )

    assert "node-b" not in repository.load_registry()["nodes"]


def test_create_node_rejects_string_roles(tmp_path, monkeypatch):
    _setup_registry(tmp_path, monkeypatch)

    with pytest.raises(ValueError, match="Роли узла"):
        repository.create_node(
            {
                "id": "node-b",
                "name": "Node B",
                "host": "node-b.example.net",
                "roles": "entry",
            }
        )

    assert "node-b" not in repository.load_registry()["nodes"]


def test_create_chain_creates_record_without_overwriting(tmp_path, monkeypatch):
    _setup_registry(tmp_path, monkeypatch)

    chain = {
        "id": "chain-a",
        "name": "Primary",
        "node_ids": ["entry-a", "exit-a"],
    }
    repository.create_chain(chain)

    with pytest.raises(ValueError, match="уже существует"):
        repository.create_chain(
            {
                **chain,
                "name": "Changed",
            }
        )

    saved = repository.load_registry()["chains"]["chain-a"]
    assert saved["name"] == "Primary"
    assert saved["node_ids"] == ["entry-a", "exit-a"]


def test_create_chain_rejects_string_node_ids(tmp_path, monkeypatch):
    _setup_registry(tmp_path, monkeypatch)

    with pytest.raises(ValueError, match="списком или кортежем"):
        repository.create_chain(
            {
                "id": "chain-b",
                "name": "Bad",
                "node_ids": "ab",
            }
        )

    assert "chain-b" not in repository.load_registry()["chains"]


def test_create_chain_rejects_string_boolean(tmp_path, monkeypatch):
    _setup_registry(tmp_path, monkeypatch)

    with pytest.raises(ValueError, match="логический тип"):
        repository.create_chain(
            {
                "id": "chain-b",
                "name": "Bad",
                "node_ids": ["entry-a", "exit-a"],
                "enabled": "false",
            }
        )

    assert "chain-b" not in repository.load_registry()["chains"]


def test_create_chain_rejects_missing_nodes(tmp_path, monkeypatch):
    _setup_registry(tmp_path, monkeypatch)

    with pytest.raises(ValueError, match="зарегистрированы"):
        repository.create_chain(
            {
                "id": "chain-b",
                "name": "Bad",
                "node_ids": ["entry-a", "missing"],
            }
        )

    assert "chain-b" not in repository.load_registry()["chains"]


def test_create_chain_rejects_wrong_roles(tmp_path, monkeypatch):
    _setup_registry(tmp_path, monkeypatch)

    with pytest.raises(ValueError, match="Роли узлов"):
        repository.create_chain(
            {
                "id": "chain-b",
                "name": "Bad",
                "node_ids": ["exit-a", "entry-a"],
            }
        )

    assert "chain-b" not in repository.load_registry()["chains"]


def test_update_chain_status_checks_expected_composition(tmp_path, monkeypatch):
    _setup_registry(tmp_path, monkeypatch)
    repository.create_chain(
        {
            "id": "chain-a",
            "name": "Primary",
            "node_ids": ["entry-a", "exit-a"],
        }
    )

    with pytest.raises(ValueError, match="Состав цепочки изменился"):
        repository.update_chain_status("chain-a", ["entry-a", "different-exit"])

    saved = repository.load_registry()["chains"]["chain-a"]
    assert saved["enabled"] is False
    assert saved["status"] == "draft"


@pytest.mark.parametrize(
    "chain_id,node_ids",
    [
        ("", ["entry-a", "exit-a"]),
        ("chain-a", "ab"),
        ("chain-a", ["entry-a"]),
        ("chain-a", ["entry-a", "entry-a"]),
        ("chain-a", ["entry-a", 123]),
    ],
)
def test_update_chain_status_rejects_invalid_arguments(
    tmp_path, monkeypatch, chain_id, node_ids
):
    _setup_registry(tmp_path, monkeypatch)
    repository.create_chain(
        {
            "id": "chain-a",
            "name": "Primary",
            "node_ids": ["entry-a", "exit-a"],
        }
    )

    with pytest.raises(ValueError):
        repository.update_chain_status(chain_id, node_ids)


def test_models_reject_invalid_boolean_and_collection_types():
    with pytest.raises(ValueError, match="логический тип"):
        CascadeServer(
            id="node-a",
            name="Node",
            host="node.example.net",
            xray_managed="false",
        )

    with pytest.raises(ValueError, match="логический тип"):
        Cascade(
            id="chain-a",
            name="Chain",
            node_ids=("entry-a", "exit-a"),
            enabled="false",
        )

    with pytest.raises(ValueError, match="списком или кортежем"):
        Cascade(
            id="chain-a",
            name="Chain",
            node_ids="ab",
        )


@pytest.mark.parametrize(
    "save_method,payload",
    [
        (
            repository.save_node,
            {
                "id": "node-b",
                "name": "Node B",
                "host": "node-b.example.net",
                "xray_managed": "false",
            },
        ),
        (
            repository.save_chain,
            {
                "id": "chain-b",
                "name": "Chain B",
                "node_ids": ["entry-a", "exit-a"],
                "enabled": "false",
            },
        ),
    ],
)
def test_update_save_methods_reject_string_booleans_without_writing(
    tmp_path, monkeypatch, save_method, payload
):
    _setup_registry(tmp_path, monkeypatch)

    with pytest.raises(ValueError, match="логический тип"):
        save_method(payload)

    registry = repository.load_registry()
    assert payload["id"] not in registry["nodes"]
    assert payload["id"] not in registry["chains"]


@pytest.mark.parametrize("save_method", [repository.save_node, repository.save_chain])
def test_save_methods_reject_non_object_payload(tmp_path, monkeypatch, save_method):
    _setup_registry(tmp_path, monkeypatch)

    with pytest.raises(ValueError, match="объектом"):
        save_method(None)


def test_save_chain_rejects_string_node_ids(tmp_path, monkeypatch):
    _setup_registry(tmp_path, monkeypatch)

    with pytest.raises(ValueError, match="списком или кортежем"):
        repository.save_chain(
            {
                "id": "chain-b",
                "name": "Bad",
                "node_ids": "ab",
            }
        )

    assert "chain-b" not in repository.load_registry()["chains"]
