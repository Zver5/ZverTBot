import pytest

from services.cascade.models import Cascade, CascadeServer


def test_node_is_geography_independent_and_has_capability_roles():
    node = CascadeServer(
        id="node-a",
        name="Any location",
        host="node.example.net",
        roles=("entry",),
    )
    assert node.to_dict()["location"] == ""
    assert node.to_dict()["roles"] == ["entry"]


def test_chain_uses_ordered_node_ids_and_only_two_nodes_in_v1():
    chain = Cascade(id="chain-a", name="Primary path", node_ids=("a", "b"))
    assert chain.entry_node_id == "a"
    assert chain.exit_node_id == "b"
    assert chain.to_dict()["node_ids"] == ["a", "b"]


def test_chain_rejects_same_or_more_than_two_nodes():
    import pytest

    with pytest.raises(ValueError):
        Cascade(id="bad", name="bad", node_ids=("a", "a"))
    with pytest.raises(ValueError):
        Cascade(id="bad", name="bad", node_ids=("a", "b", "c"))


def test_repository_validates_references_and_prevents_deleting_used_node(
    tmp_path, monkeypatch
):
    import pytest

    from services.cascade import repository

    monkeypatch.setattr(repository, "CASCADE_REGISTRY", tmp_path / "registry.json")
    repository.save_node(
        {
            "id": "entry-a",
            "name": "Entry",
            "host": "entry.example.net",
            "roles": ["entry"],
        }
    )
    repository.save_node(
        {"id": "exit-a", "name": "Exit", "host": "exit.example.net", "roles": ["exit"]}
    )
    repository.save_chain(
        {"id": "chain-a", "name": "Path", "node_ids": ["entry-a", "exit-a"]}
    )
    with pytest.raises(ValueError, match="Нельзя удалить"):
        repository.delete_node("entry-a")
    assert len(repository.load_registry()["chains"]) == 1


def test_repository_saves_both_roles_and_ssh_defaults(tmp_path, monkeypatch):
    from services.cascade import repository

    monkeypatch.setattr(repository, "CASCADE_REGISTRY", tmp_path / "registry.json")

    repository.save_node(
        {
            "id": "node-both",
            "name": "Dual role",
            "host": "dual.example.net",
            "roles": ["entry", "exit"],
        }
    )

    node = repository.load_registry()["nodes"]["node-both"]
    assert node["roles"] == ["entry", "exit"]
    assert node["ssh_port"] == 22
    assert node["ssh_user"] == "root"
    assert node["xray_managed"] is False


def test_registry_rejects_boolean_schema_version_and_malformed_nested_records(
    tmp_path, monkeypatch
):
    import json
    import pytest

    from services.cascade import repository

    path = tmp_path / "registry.json"
    monkeypatch.setattr(repository, "CASCADE_REGISTRY", path)

    for payload in (
        {"schema_version": True, "nodes": {}, "chains": {}},
        {"schema_version": 1, "nodes": {"node": {"id": "node"}}, "chains": {}},
        {
            "schema_version": 1,
            "nodes": {},
            "chains": {
                "chain": {
                    "id": "chain",
                    "name": "Broken",
                    "node_ids": ["missing-a", "missing-b"],
                    "enabled": False,
                    "status": "draft",
                }
            },
        },
    ):
        path.write_text(json.dumps(payload))
        with pytest.raises(ValueError):
            repository.load_registry()


def test_registry_rejects_mismatched_record_keys(tmp_path, monkeypatch):
    import json
    import pytest

    from services.cascade import repository

    path = tmp_path / "registry.json"
    monkeypatch.setattr(repository, "CASCADE_REGISTRY", path)
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "nodes": {
                    "different-key": {
                        "id": "node-a",
                        "name": "Node",
                        "host": "node.example.net",
                        "location": "",
                        "roles": ["entry"],
                        "ssh_port": 22,
                        "ssh_user": "root",
                        "xray_managed": False,
                    }
                },
                "chains": {},
            }
        )
    )
    with pytest.raises(ValueError, match="запись узла"):
        repository.load_registry()


@pytest.mark.parametrize("node_ids", [("bad id", "exit-a"), ("entry-a", "exit!a")])
def test_cascade_model_rejects_invalid_node_ids(node_ids):
    import pytest

    with pytest.raises(ValueError, match="ровно два узла"):
        Cascade(id="chain-a", name="Chain", node_ids=node_ids)


def test_cascade_server_rejects_invalid_location_type():
    import pytest

    with pytest.raises(ValueError, match="Местоположение"):
        CascadeServer(
            id="node-a",
            name="Node",
            host="node.example.net",
            location=None,
        )


@pytest.mark.parametrize("roles", ["entry", None, 123])
def test_save_node_rejects_invalid_roles_collection(tmp_path, monkeypatch, roles):
    from services.cascade import repository

    monkeypatch.setattr(repository, "CASCADE_REGISTRY", tmp_path / "registry.json")
    with pytest.raises(ValueError, match="Роли узла"):
        repository.save_node(
            {
                "id": "node-a",
                "name": "Node",
                "host": "node.example.net",
                "roles": roles,
            }
        )
    assert repository.load_registry()["nodes"] == {}
