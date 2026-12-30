from unittest.mock import patch

import pytest

from services import client_service


@pytest.fixture(autouse=True)
def isolate_client_rename_journal(tmp_path, monkeypatch):
    from services import client_rename_journal

    monkeypatch.setattr(
        client_rename_journal,
        "JOURNAL_PATH",
        tmp_path / "client_rename_journal.json",
    )


def _patch_hysteria_only_client():
    return (
        patch(
            "services.client_service.get_users_list",
            side_effect=lambda protocol: (
                ["alice"] if protocol == "hysteria" else []
            ),
        ),
        patch("services.client_service.load_awg_registry", return_value={}),
        patch(
            "services.client_service.load_usage_strict",
            return_value={"clients": {}},
        ),
        patch(
            "services.client_service.rename_client_in_usage",
            return_value=False,
        ),
        patch("services.client_service.load_client_bindings", return_value={}),
        patch("services.client_service.save_client_bindings"),
    )


def test_rename_hysteria_client_uses_boolean_result_contract():
    patches = _patch_hysteria_only_client()
    with (
        patches[0],
        patches[1],
        patches[2],
        patches[3],
        patches[4],
        patches[5],
        patch(
            "services.client_service.hysteria_rename_user",
            return_value=True,
        ) as rename,
    ):
        errors = client_service.rename_client("alice", "bob")

    assert errors == []
    rename.assert_called_once_with("alice", "bob")


def test_failed_hysteria_rename_is_reported_without_unpacking_error():
    patches = _patch_hysteria_only_client()
    with (
        patches[0],
        patches[1],
        patches[2],
        patches[3],
        patches[4],
        patches[5],
        patch(
            "services.client_service.hysteria_rename_user",
            return_value=False,
        ) as rename,
    ):
        errors = client_service.rename_client("alice", "bob")

    assert errors
    assert any("Hysteria" in error for error in errors)
    rename.assert_called_once_with("alice", "bob")

def test_rename_recovers_when_usage_write_reaches_disk_before_raising(
    monkeypatch,
):
    from services import client_rename_journal

    usage = {"clients": {"alice": {"total": 123}}}
    monkeypatch.setattr(
        client_service,
        "get_users_list",
        lambda _protocol: [],
    )
    monkeypatch.setattr(client_service, "load_awg_registry", lambda: {})
    monkeypatch.setattr(
        client_service,
        "load_xray_config",
        lambda: {"inbounds": []},
    )
    monkeypatch.setattr(client_service, "get_all_vless_clients", lambda _config: [])
    monkeypatch.setattr(client_service, "load_client_bindings", lambda: {})
    monkeypatch.setattr(client_service, "load_usage_strict", lambda: usage)
    monkeypatch.setattr(
        "utils.validators.is_username_unique_vless",
        lambda _name: True,
    )
    monkeypatch.setattr(
        "utils.validators.is_username_unique_awg",
        lambda _name: True,
    )
    monkeypatch.setattr(
        "utils.validators.is_username_unique_hysteria",
        lambda _name: True,
    )

    def write_then_raise(old_name, new_name):
        usage["clients"][new_name] = usage["clients"].pop(old_name)
        raise OSError("directory fsync failed after replace")

    monkeypatch.setattr(client_service, "rename_client_in_usage", write_then_raise)

    assert client_service.rename_client("alice", "bob") == []
    assert usage == {"clients": {"bob": {"total": 123}}}
    assert client_rename_journal.load_pending_rename() is None


def test_recovery_reapplies_hysteria_when_new_name_is_already_persisted(
    monkeypatch,
):
    from services.hysteria import client_manager, config_manager

    config = {"auth": {"userpass": {"bob": "password"}}}
    applied = []
    monkeypatch.setattr(config_manager, "load_hysteria_config", lambda: config)
    monkeypatch.setattr(
        config_manager,
        "get_hysteria_users",
        lambda _config: {"bob": "password"},
    )
    monkeypatch.setattr(
        client_manager,
        "_apply",
        lambda current, previous: applied.append((current, previous)),
    )
    monkeypatch.setattr(client_service, "load_usage_strict", lambda: {"clients": {}})
    monkeypatch.setattr(client_service, "load_client_bindings", lambda: {})

    client_service._recover_client_rename(
        {
            "old_name": "alice",
            "new_name": "bob",
            "protocols": ["hysteria"],
            "usage_present": False,
            "bindings_present": False,
            "bindings_target_present": False,
        }
    )

    assert applied == [(config, config)]



def test_recovery_restarts_xray_when_new_config_was_saved_before_crash(
    monkeypatch,
):
    from utils import service_control

    restarts = []
    monkeypatch.setattr(
        client_service,
        "load_xray_config",
        lambda: {"inbounds": []},
    )
    monkeypatch.setattr(
        client_service,
        "get_all_vless_clients",
        lambda _config: ["bob"],
    )
    monkeypatch.setattr(service_control, "get_service_state", lambda _name: "active")
    monkeypatch.setattr(
        service_control,
        "restart_service",
        lambda name: restarts.append(name),
    )
    monkeypatch.setattr(client_service, "load_usage_strict", lambda: {"clients": {}})
    monkeypatch.setattr(client_service, "load_client_bindings", lambda: {})

    client_service._recover_client_rename(
        {
            "old_name": "alice",
            "new_name": "bob",
            "protocols": ["vless"],
            "usage_present": False,
            "bindings_present": False,
            "bindings_target_present": False,
        }
    )

    assert restarts == ["xray"]


def test_recovery_fails_closed_when_usage_contains_both_names(monkeypatch):
    monkeypatch.setattr(
        client_service,
        "load_usage_strict",
        lambda: {"clients": {"alice": {"total": 10}, "bob": {"total": 20}}},
    )
    monkeypatch.setattr(client_service, "load_client_bindings", lambda: {})

    with pytest.raises(RuntimeError, match="usage.json"):
        client_service._recover_client_rename(
            {
                "old_name": "alice",
                "new_name": "bob",
                "protocols": [],
                "usage_present": True,
                "bindings_present": False,
                "bindings_target_present": False,
            }
        )


def test_recovery_updates_awg_config_after_registry_was_already_renamed(
    monkeypatch,
):
    from services.awg import config_manager

    registry = {"bob": {"pubkey": "PUB_A"}}
    ensured = []
    monkeypatch.setattr(client_service, "load_awg_registry", lambda: registry)
    monkeypatch.setattr(client_service, "save_awg_registry", lambda _value: None)
    monkeypatch.setattr(
        config_manager,
        "ensure_peer_name_in_config",
        lambda key, old, new: ensured.append((key, old, new)) or True,
    )
    monkeypatch.setattr(client_service, "load_usage_strict", lambda: {"clients": {}})
    monkeypatch.setattr(client_service, "load_client_bindings", lambda: {})

    client_service._recover_client_rename(
        {
            "old_name": "alice",
            "new_name": "bob",
            "protocols": ["awg"],
            "awg_public_key": "PUB_A",
            "usage_present": False,
            "bindings_present": False,
            "bindings_target_present": False,
        }
    )

    assert ensured == [("PUB_A", "alice", "bob")]

def test_recovery_updates_only_metadata_stores_recorded_as_present(monkeypatch):
    usage = {"clients": {"alice": {"total": 123}}}
    bindings = {"100": ["alice"], "200": ["bob"]}
    saved_bindings = []

    def rename_usage(old_name, new_name):
        usage["clients"][new_name] = usage["clients"].pop(old_name)
        return True

    monkeypatch.setattr(client_service, "load_usage_strict", lambda: usage)
    monkeypatch.setattr(client_service, "rename_client_in_usage", rename_usage)
    monkeypatch.setattr(client_service, "load_client_bindings", lambda: bindings)
    monkeypatch.setattr(
        client_service,
        "save_client_bindings",
        lambda current: saved_bindings.append(current.copy()),
    )

    client_service._recover_client_rename(
        {
            "old_name": "alice",
            "new_name": "bob",
            "protocols": [],
            "usage_present": True,
            "bindings_present": True,
            "bindings_target_present": True,
        }
    )

    assert usage == {"clients": {"bob": {"total": 123}}}
    assert saved_bindings == [{"100": ["bob"], "200": ["bob"]}]


def test_recovery_fails_if_expected_usage_source_is_missing(monkeypatch):
    monkeypatch.setattr(
        client_service,
        "load_usage_strict",
        lambda: {"clients": {}},
    )
    monkeypatch.setattr(client_service, "load_client_bindings", lambda: {})

    with pytest.raises(RuntimeError, match="usage.json"):
        client_service._recover_client_rename(
            {
                "old_name": "alice",
                "new_name": "bob",
                "protocols": [],
                "usage_present": True,
                "bindings_present": False,
                "bindings_target_present": False,
            }
        )
