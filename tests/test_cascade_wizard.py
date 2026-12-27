import json
from pathlib import Path

import pytest

from services.cascade import wizard


@pytest.fixture
def cascade_apply_env(tmp_path, monkeypatch):
    from services.cascade import connection_status, repository

    monkeypatch.setattr(
        connection_status,
        "CASCADE_CONNECTION_STATUS",
        tmp_path / "connection_status.json",
    )
    monkeypatch.setattr(
        repository,
        "CASCADE_REGISTRY",
        tmp_path / "registry.json",
    )
    config_path = tmp_path / "config.json"
    config_path.write_text("{}", encoding="utf-8")
    original = {
        "inbounds": [
            {
                "tag": "vless-in",
                "protocol": "vless",
                "port": 443,
                "settings": {
                    "clients": [
                        {
                            "email": "alice",
                            "id": "11111111-1111-4111-8111-111111111111",
                        },
                        {"email": "bob", "id": "22222222-2222-4222-8222-222222222222"},
                    ]
                },
            }
        ],
        "outbounds": [{"tag": "direct", "protocol": "freedom"}],
        "routing": {"rules": []},
    }
    config_path.write_text(json.dumps(original), encoding="utf-8")
    monkeypatch.setattr(wizard.config_manager, "XRAY_CONF", config_path)
    monkeypatch.setattr(
        wizard.config_manager,
        "load_xray_config",
        lambda: json.loads(config_path.read_text(encoding="utf-8")),
    )
    monkeypatch.setattr(
        wizard.config_manager,
        "save_xray_config",
        lambda config: config_path.write_text(json.dumps(config), encoding="utf-8"),
    )
    monkeypatch.setattr(
        wizard.config_manager, "validate_xray_config", lambda config: True
    )
    monkeypatch.setattr(
        wizard.config_transaction, "get_service_state", lambda service: "active"
    )
    monkeypatch.setattr(
        wizard.config_transaction, "restart_service", lambda service: None
    )
    stored_credentials = {}
    monkeypatch.setattr(
        wizard,
        "get_cascade_credentials",
        lambda chain_id: stored_credentials.get(chain_id),
    )
    monkeypatch.setattr(
        wizard,
        "save_cascade_credentials",
        lambda chain_id, connection: stored_credentials.__setitem__(
            chain_id, dict(connection)
        ),
    )
    monkeypatch.setattr(
        wizard,
        "delete_cascade_credentials",
        lambda chain_id: stored_credentials.pop(chain_id, None),
    )
    monkeypatch.setattr(wizard, "delete_connection_check", lambda chain_id: None)
    return config_path, original, stored_credentials


def test_apply_cascade_setup_adds_outbound_and_selected_client_routes(
    cascade_apply_env,
):
    config_path, original, stored_credentials = cascade_apply_env

    result = wizard.apply_cascade_setup(
        "a" * 32,
        {
            "address": "exit.example.net",
            "port": 443,
            "uuid": "33333333-3333-4333-8333-333333333333",
            "flow": "xtls-rprx-vision",
            "server_name": "www.example.net",
            "public_key": "public-key",
            "short_id": "abcd1234",
        },
        ["alice"],
    )

    config = json.loads(config_path.read_text(encoding="utf-8"))
    assert len(config["outbounds"]) == 2
    assert config["outbounds"][-1]["tag"] == result["outbound_tag"]
    rules = config["routing"]["rules"]
    assert any(
        rule.get("user") == ["alice"]
        and rule.get("outboundTag") == result["outbound_tag"]
        for rule in rules
    )
    assert not any(rule.get("user") == ["bob"] for rule in rules)
    assert Path(result["backup"]).is_file()
    assert result["clients"] == ["alice"]
    assert stored_credentials["a" * 32]["address"] == "exit.example.net"
    assert original["outbounds"] == [{"tag": "direct", "protocol": "freedom"}]


def test_apply_cascade_setup_rejects_empty_client_selection(cascade_apply_env):
    with pytest.raises(ValueError, match="хотя бы одного"):
        wizard.apply_cascade_setup("a" * 32, {}, [])


def test_apply_cascade_setup_rolls_back_when_restart_fails(
    cascade_apply_env, monkeypatch
):
    config_path, original, stored_credentials = cascade_apply_env
    attempts = {"count": 0}

    def restart(service):
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise RuntimeError("restart failed")

    monkeypatch.setattr(wizard.config_transaction, "restart_service", restart)

    with pytest.raises(RuntimeError, match="исходная конфигурация восстановлена"):
        wizard.apply_cascade_setup(
            "b" * 32,
            {
                "address": "exit.example.net",
                "port": 443,
                "uuid": "33333333-3333-4333-8333-333333333333",
                "flow": "xtls-rprx-vision",
                "server_name": "www.example.net",
                "public_key": "public-key",
                "short_id": "abcd1234",
            },
            ["alice"],
        )

    assert json.loads(config_path.read_text(encoding="utf-8")) == original
    assert stored_credentials == {}
    assert attempts["count"] == 2


def test_apply_cascade_setup_reuses_existing_managed_outbound(cascade_apply_env):
    config_path, original, _ = cascade_apply_env
    chain_id = "c" * 32
    tag = f"zvertbot-cascade-{chain_id}"
    original["outbounds"].append(
        {
            "tag": tag,
            "protocol": "vless",
            "settings": {
                "address": "old-exit.example.net",
                "port": 443,
                "id": "33333333-3333-4333-8333-333333333333",
                "encryption": "none",
                "flow": "xtls-rprx-vision",
            },
            "streamSettings": {
                "network": "tcp",
                "security": "reality",
                "realitySettings": {
                    "serverName": "old.example.net",
                    "fingerprint": "chrome",
                    "password": "old-public-key",
                    "shortId": "abcd1234",
                },
            },
        }
    )
    config_path.write_text(json.dumps(original), encoding="utf-8")

    result = wizard.apply_cascade_setup(
        chain_id,
        {
            "address": "exit.example.net",
            "port": 443,
            "uuid": "33333333-3333-4333-8333-333333333333",
            "flow": "xtls-rprx-vision",
            "server_name": "www.example.net",
            "public_key": "public-key",
            "short_id": "abcd1234",
        },
        ["alice"],
    )

    config = json.loads(config_path.read_text(encoding="utf-8"))
    assert sum(item.get("tag") == tag for item in config["outbounds"]) == 1
    managed = next(item for item in config["outbounds"] if item.get("tag") == tag)
    assert managed["protocol"] == "vless"
    assert managed["settings"]["address"] == "exit.example.net"
    assert any(
        rule.get("user") == ["alice"] and rule.get("outboundTag") == tag
        for rule in config["routing"]["rules"]
    )
    assert result["outbound_tag"] == tag


def test_apply_cascade_setup_rejects_foreign_outbound_with_managed_tag(
    cascade_apply_env,
):
    import pytest

    config_path, original, _ = cascade_apply_env
    chain_id = "c" * 32
    tag = f"zvertbot-cascade-{chain_id}"
    original["outbounds"].append({"tag": tag, "protocol": "blackhole"})
    config_path.write_text(json.dumps(original), encoding="utf-8")
    before = json.loads(config_path.read_text(encoding="utf-8"))

    with pytest.raises(ValueError, match="не соответствует управляемому VLESS Reality"):
        wizard.apply_cascade_setup(
            chain_id,
            {
                "address": "exit.example.net",
                "port": 443,
                "uuid": "33333333-3333-4333-8333-333333333333",
                "flow": "xtls-rprx-vision",
                "server_name": "www.example.net",
                "public_key": "public-key",
                "short_id": "abcd1234",
            },
            ["alice"],
        )

    assert json.loads(config_path.read_text(encoding="utf-8")) == before

def test_apply_cascade_connection_update_replaces_xray_and_credentials(
    cascade_apply_env,
):
    config_path, _original, stored_credentials = cascade_apply_env
    from services.cascade.config_builder import build_cascade_outbound

    chain_id = "d" * 32
    original = {
        "inbounds": [{"tag": "in", "protocol": "vless", "settings": {"clients": []}}],
        "outbounds": [
            {"tag": "direct", "protocol": "freedom"},
            build_cascade_outbound(
                tag=f"zvertbot-cascade-{chain_id}",
                address="old.example.net",
                port=443,
                uuid="44444444-4444-4444-8444-444444444444",
                flow="xtls-rprx-vision",
                server_name="old.example.net",
                public_key="old-public-key",
                short_id="abcd1234",
            ),
        ],
        "routing": {"rules": []},
    }
    config_path.write_text(json.dumps(original), encoding="utf-8")
    connection = {
        "address": "new.example.net",
        "port": 8443,
        "uuid": "55555555-5555-4555-8555-555555555555",
        "flow": "xtls-rprx-vision",
        "server_name": "new.example.net",
        "public_key": "new-public-key",
        "short_id": "1234abcd",
    }

    result = wizard.apply_cascade_connection_update(chain_id, connection)

    saved = json.loads(config_path.read_text(encoding="utf-8"))
    outbound = next(
        item
        for item in saved["outbounds"]
        if item.get("tag") == result["outbound_tag"]
    )
    assert outbound["settings"]["address"] == connection["address"]
    assert outbound["settings"]["id"] == connection["uuid"]
    assert stored_credentials[chain_id] == connection
    assert saved["routing"] == original["routing"]
    assert Path(result["backup"]).is_file()


def test_apply_cascade_connection_update_recreates_removed_outbound(
    cascade_apply_env,
):
    config_path, original, stored_credentials = cascade_apply_env
    chain_id = "9" * 32
    connection = {
        "address": "exit.example.net",
        "port": 443,
        "uuid": "55555555-5555-4555-8555-555555555555",
        "flow": "xtls-rprx-vision",
        "server_name": "speed.cloudflare.com",
        "public_key": "new-public-key",
        "short_id": "1234abcd",
    }

    result = wizard.apply_cascade_connection_update(chain_id, connection)

    saved = json.loads(config_path.read_text(encoding="utf-8"))
    matching = [
        item for item in saved["outbounds"]
        if item.get("tag") == f"zvertbot-cascade-{chain_id}"
    ]
    assert len(matching) == 1
    assert matching[0]["settings"]["address"] == connection["address"]
    assert matching[0]["settings"]["port"] == connection["port"]
    assert stored_credentials[chain_id] == connection
    assert result["outbound_tag"] == f"zvertbot-cascade-{chain_id}"
    assert len(saved["outbounds"]) == len(original["outbounds"]) + 1


def test_apply_cascade_connection_update_rolls_back_on_restart_failure(
    cascade_apply_env, monkeypatch
):
    config_path, _original, stored_credentials = cascade_apply_env
    from services.cascade.config_builder import build_cascade_outbound

    chain_id = "e" * 32
    original = {
        "inbounds": [{"tag": "in", "protocol": "vless", "settings": {"clients": []}}],
        "outbounds": [
            {"tag": "direct", "protocol": "freedom"},
            build_cascade_outbound(
                tag=f"zvertbot-cascade-{chain_id}",
                address="old.example.net",
                port=443,
                uuid="44444444-4444-4444-8444-444444444444",
                flow="xtls-rprx-vision",
                server_name="old.example.net",
                public_key="old-public-key",
                short_id="abcd1234",
            ),
        ],
        "routing": {"rules": []},
    }
    config_path.write_text(json.dumps(original), encoding="utf-8")
    old_credentials = {
        "address": "old.example.net",
        "port": 443,
        "uuid": "44444444-4444-4444-8444-444444444444",
        "flow": "xtls-rprx-vision",
        "server_name": "old.example.net",
        "public_key": "old-public-key",
        "short_id": "abcd1234",
    }
    stored_credentials[chain_id] = dict(old_credentials)
    calls = {"count": 0}

    def restart(_service):
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("restart failed")

    monkeypatch.setattr(wizard.config_transaction, "restart_service", restart)
    connection = {
        "address": "new.example.net",
        "port": 8443,
        "uuid": "55555555-5555-4555-8555-555555555555",
        "flow": "xtls-rprx-vision",
        "server_name": "new.example.net",
        "public_key": "new-public-key",
        "short_id": "1234abcd",
    }

    with pytest.raises(RuntimeError, match="исходная конфигурация восстановлена"):
        wizard.apply_cascade_connection_update(chain_id, connection)

    assert json.loads(config_path.read_text(encoding="utf-8")) == original
    assert stored_credentials[chain_id] == old_credentials
    assert calls["count"] == 2

def test_apply_cascade_connection_update_rolls_back_when_credentials_save_fails(
    cascade_apply_env, monkeypatch
):
    config_path, _original, stored_credentials = cascade_apply_env
    from services.cascade.config_builder import build_cascade_outbound

    chain_id = "f" * 32
    original = {
        "inbounds": [{"tag": "in", "protocol": "vless", "settings": {"clients": []}}],
        "outbounds": [
            {"tag": "direct", "protocol": "freedom"},
            build_cascade_outbound(
                tag=f"zvertbot-cascade-{chain_id}",
                address="old.example.net",
                port=443,
                uuid="44444444-4444-4444-8444-444444444444",
                flow="xtls-rprx-vision",
                server_name="old.example.net",
                public_key="old-public-key",
                short_id="abcd1234",
            ),
        ],
        "routing": {"rules": []},
    }
    config_path.write_text(json.dumps(original), encoding="utf-8")
    old_credentials = {
        "address": "old.example.net",
        "port": 443,
        "uuid": "44444444-4444-4444-8444-444444444444",
        "flow": "xtls-rprx-vision",
        "server_name": "old.example.net",
        "public_key": "old-public-key",
        "short_id": "abcd1234",
    }
    stored_credentials[chain_id] = dict(old_credentials)
    original_save = wizard.save_cascade_credentials

    def fail_new_credentials(saved_chain_id, connection):
        if connection["uuid"] == "55555555-5555-4555-8555-555555555555":
            raise OSError("credentials storage unavailable")
        original_save(saved_chain_id, connection)

    monkeypatch.setattr(wizard, "save_cascade_credentials", fail_new_credentials)
    connection = {
        "address": "new.example.net",
        "port": 8443,
        "uuid": "55555555-5555-4555-8555-555555555555",
        "flow": "xtls-rprx-vision",
        "server_name": "new.example.net",
        "public_key": "new-public-key",
        "short_id": "1234abcd",
    }

    with pytest.raises(RuntimeError, match="исходная конфигурация восстановлена"):
        wizard.apply_cascade_connection_update(chain_id, connection)

    assert json.loads(config_path.read_text(encoding="utf-8")) == original
    assert stored_credentials[chain_id] == old_credentials

def test_apply_cascade_setup_rolls_back_when_chain_activation_fails(
    cascade_apply_env, monkeypatch
):
    config_path, original, stored_credentials = cascade_apply_env
    attempts = {"count": 0}

    def restart(service):
        attempts["count"] += 1

    def fail_activation(chain_id, expected_node_ids):
        raise OSError("registry is read-only")

    monkeypatch.setattr(wizard.config_transaction, "restart_service", restart)
    monkeypatch.setattr(wizard, "update_chain_status", fail_activation)

    with pytest.raises(RuntimeError, match="исходная конфигурация восстановлена"):
        wizard.apply_cascade_setup(
            "d" * 32,
            {
                "address": "exit.example.net",
                "port": 443,
                "uuid": "33333333-3333-4333-8333-333333333333",
                "flow": "xtls-rprx-vision",
                "server_name": "www.example.net",
                "public_key": "public-key",
                "short_id": "abcd1234",
            },
            ["alice"],
            expected_node_ids=["entry-node", "exit-node"],
        )

    assert json.loads(config_path.read_text(encoding="utf-8")) == original
    assert stored_credentials == {}
    assert attempts["count"] == 2


def test_apply_cascade_setup_restores_connection_check_after_partial_delete(
    cascade_apply_env, monkeypatch, tmp_path
):
    from services.cascade import connection_status

    config_path, original, stored_credentials = cascade_apply_env
    status_path = tmp_path / "connection_status.json"
    monkeypatch.setattr(connection_status, "CASCADE_CONNECTION_STATUS", status_path)
    previous_check = {
        "checked_at": "2026-12-25T12:00:00+00:00",
        "success": True,
        "message": "OK",
    }
    connection_status.save_connection_check("a" * 32, previous_check)
    real_delete = wizard.delete_connection_check

    def delete_then_fail(chain_id):
        real_delete(chain_id)
        raise OSError("directory fsync failed")

    monkeypatch.setattr(wizard, "delete_connection_check", delete_then_fail)

    with pytest.raises(RuntimeError, match="исходная конфигурация восстановлена"):
        wizard.apply_cascade_setup(
            "a" * 32,
            {
                "address": "exit.example.net",
                "port": 443,
                "uuid": "33333333-3333-4333-8333-333333333333",
                "flow": "xtls-rprx-vision",
                "server_name": "www.example.net",
                "public_key": "public-key",
                "short_id": "abcd1234",
            },
            ["alice"],
        )

    assert connection_status.get_connection_check("a" * 32) == previous_check
    assert json.loads(config_path.read_text(encoding="utf-8")) == original
    assert stored_credentials == {}


def test_apply_cascade_setup_restores_chain_after_post_write_status_failure(
    cascade_apply_env, monkeypatch, tmp_path
):
    from services.cascade import connection_status, repository

    config_path, original, stored_credentials = cascade_apply_env
    monkeypatch.setattr(repository, "CASCADE_REGISTRY", tmp_path / "registry.json")
    monkeypatch.setattr(
        connection_status,
        "CASCADE_CONNECTION_STATUS",
        tmp_path / "connection_status.json",
    )
    repository.create_node(
        {
            "id": "entry-node",
            "name": "Entry",
            "host": "entry.example.net",
            "roles": ["entry"],
        }
    )
    repository.create_node(
        {
            "id": "exit-node",
            "name": "Exit",
            "host": "exit.example.net",
            "roles": ["exit"],
        }
    )
    repository.create_chain(
        {
            "id": "a" * 32,
            "name": "Path",
            "node_ids": ["entry-node", "exit-node"],
        }
    )
    real_update = wizard.update_chain_status

    def update_then_fail(chain_id, expected_node_ids):
        real_update(chain_id, expected_node_ids)
        raise OSError("directory fsync failed after replace")

    monkeypatch.setattr(wizard, "update_chain_status", update_then_fail)

    with pytest.raises(RuntimeError, match="исходная конфигурация восстановлена"):
        wizard.apply_cascade_setup(
            "a" * 32,
            {
                "address": "exit.example.net",
                "port": 443,
                "uuid": "33333333-3333-4333-8333-333333333333",
                "flow": "xtls-rprx-vision",
                "server_name": "www.example.net",
                "public_key": "public-key",
                "short_id": "abcd1234",
            },
            ["alice"],
            expected_node_ids=["entry-node", "exit-node"],
        )

    restored = repository.load_registry()["chains"]["a" * 32]
    assert restored["enabled"] is False
    assert restored["status"] == "draft"
    assert json.loads(config_path.read_text(encoding="utf-8")) == original
    assert stored_credentials == {}
