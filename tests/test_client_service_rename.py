from unittest.mock import Mock, patch

import pytest

from services import client_service
from services.native_mutation import NativeMutationResult, NativeMutationState
from tests import make_vpn_clients


@pytest.fixture(autouse=True)
def _isolate_durable_rename_journal(monkeypatch):
    monkeypatch.setattr(
        client_service,
        "prepare_client_rename",
        lambda *_args, **_kwargs: {"operation_id": "test-operation"},
    )
    monkeypatch.setattr(
        client_service, "clear_pending_client_rename", lambda *_args: None
    )
    monkeypatch.setattr(
        client_service, "recover_pending_client_rename", lambda: False
    )
    monkeypatch.setattr(
        client_service, "get_service_state", lambda _service: "active"
    )
    monkeypatch.setattr(
        client_service, "load_usage_strict", lambda: {"clients": {}}
    )
    monkeypatch.setattr(client_service, "load_naiveproxy_traffic_state", lambda: {})


def _patch_hysteria_only_client():
    return (
        patch(
            "services.client_service.list_vpn_clients",
            side_effect=lambda protocol: (
                make_vpn_clients(["alice"], protocol) if protocol == "hysteria" else ()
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


def test_rename_hysteria_client_uses_typed_result_contract():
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
            return_value=NativeMutationResult(
                True, "renamed", NativeMutationState.COMMITTED
            ),
        ) as rename,
    ):
        errors = client_service.rename_client("alice", "bob")

    assert errors == []
    rename.assert_called_once_with("alice", "bob", operation_id="test-operation")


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
            return_value=NativeMutationResult(
                False, "rename failed", NativeMutationState.NOT_COMMITTED
            ),
        ) as rename,
    ):
        errors = client_service.rename_client("alice", "bob")

    assert errors
    assert any("Hysteria" in error for error in errors)
    rename.assert_called_once_with("alice", "bob", operation_id="test-operation")


def test_rename_naiveproxy_client_uses_typed_result_and_journal_id(monkeypatch):
    monkeypatch.setattr(
        client_service,
        "list_vpn_clients",
        lambda protocol: (
            make_vpn_clients(["alice"], protocol) if protocol == "naiveproxy" else ()
        ),
    )
    monkeypatch.setattr(client_service, "load_awg_registry", lambda: {})
    monkeypatch.setattr(
        client_service,
        "load_xray_config",
        lambda: (_ for _ in ()).throw(FileNotFoundError("Xray config not found")),
    )
    monkeypatch.setattr(client_service, "load_client_bindings", lambda: {})
    monkeypatch.setattr(
        client_service,
        "load_usage_strict",
        lambda: {"clients": {}},
    )
    monkeypatch.setattr(client_service, "rename_client_in_usage", lambda *_args: False)
    monkeypatch.setattr(client_service, "load_naiveproxy_traffic_state", lambda: {})
    calls = []

    def rename_naiveproxy(old_name, new_name, *, operation_id):
        calls.append((old_name, new_name, operation_id))
        return NativeMutationResult(
            True, "renamed", NativeMutationState.COMMITTED
        )

    monkeypatch.setattr(
        client_service,
        "naiveproxy_rename_user",
        rename_naiveproxy,
    )
    for name in (
        "is_username_unique_vless",
        "is_username_unique_awg",
        "is_username_unique_hysteria",
        "is_username_unique_naiveproxy",
    ):
        monkeypatch.setattr(f"utils.validators.{name}", lambda _name: True)

    assert client_service.rename_client("alice", "bob") == []
    assert calls == [("alice", "bob", "test-operation")]



def test_rename_preserves_naiveproxy_traffic_failure_and_runs_recovery(monkeypatch):
    from unittest.mock import Mock

    monkeypatch.setattr(client_service, "list_vpn_clients", lambda _protocol: ())
    monkeypatch.setattr(client_service, "load_awg_registry", lambda: {})
    monkeypatch.setattr(client_service, "load_xray_config", lambda: {"inbounds": []})
    monkeypatch.setattr(client_service, "load_client_bindings", lambda: {})
    monkeypatch.setattr(
        client_service,
        "load_usage_strict",
        lambda: {"clients": {}},
    )
    monkeypatch.setattr(
        client_service,
        "load_naiveproxy_traffic_state",
        lambda: {
            "clients": {
                "alice": {"uplink": 10, "downlink": 20},
            }
        },
    )
    monkeypatch.setattr(client_service, "rename_client_in_usage", lambda *_args: False)
    monkeypatch.setattr(
        client_service,
        "rename_naiveproxy_traffic_user",
        lambda *_args: False,
    )
    recovery = Mock(return_value=True)
    monkeypatch.setattr(
        client_service,
        "recover_pending_client_rename",
        recovery,
    )
    for name in (
        "is_username_unique_vless",
        "is_username_unique_awg",
        "is_username_unique_hysteria",
        "is_username_unique_naiveproxy",
    ):
        monkeypatch.setattr(f"utils.validators.{name}", lambda _name: True)

    errors = client_service.rename_client("alice", "bob")

    assert any(
        "Не удалось перенести накопленный трафик NaiveProxy" in error
        for error in errors
    )
    assert not any("Клиент не найден" in error for error in errors)
    recovery.assert_called_once_with()


def test_rename_moves_naiveproxy_traffic_state(monkeypatch):
    traffic_state = {
        "files": {"inode": 1024},
        "clients": {"alice": {"uplink": 100, "downlink": 200}},
    }

    monkeypatch.setattr(client_service, "list_vpn_clients", lambda _protocol: [])
    monkeypatch.setattr(client_service, "load_awg_registry", lambda: {})
    monkeypatch.setattr(client_service, "load_xray_config", lambda: {"inbounds": []})
    monkeypatch.setattr(client_service, "get_all_vless_clients", lambda _config: [])
    monkeypatch.setattr(client_service, "load_client_bindings", lambda: {})
    monkeypatch.setattr(
        client_service,
        "load_usage_strict",
        lambda: {"clients": {}},
    )
    monkeypatch.setattr(client_service, "rename_client_in_usage", lambda *_args: False)
    monkeypatch.setattr(
        client_service,
        "load_naiveproxy_traffic_state",
        lambda: traffic_state,
    )
    moved = []

    def rename_traffic(old_name, new_name):
        moved.append((old_name, new_name))
        traffic_state["clients"][new_name] = traffic_state["clients"].pop(old_name)
        return True

    monkeypatch.setattr(
        client_service,
        "rename_naiveproxy_traffic_user",
        rename_traffic,
    )
    for name in (
        "is_username_unique_vless",
        "is_username_unique_awg",
        "is_username_unique_hysteria",
    ):
        monkeypatch.setattr(f"utils.validators.{name}", lambda _name: True)

    assert client_service.rename_client("alice", "bob") == []
    assert moved == [("alice", "bob")]
    assert traffic_state == {
        "files": {"inode": 1024},
        "clients": {"bob": {"uplink": 100, "downlink": 200}},
    }


def test_rename_rejects_ambiguous_naiveproxy_traffic_target(monkeypatch):
    from unittest.mock import Mock

    monkeypatch.setattr(client_service, "list_vpn_clients", lambda _protocol: [])
    monkeypatch.setattr(client_service, "load_awg_registry", lambda: {})
    monkeypatch.setattr(client_service, "load_xray_config", lambda: {"inbounds": []})
    monkeypatch.setattr(client_service, "get_all_vless_clients", lambda _config: [])
    monkeypatch.setattr(client_service, "load_client_bindings", lambda: {})
    monkeypatch.setattr(
        client_service,
        "load_usage_strict",
        lambda: {"clients": {}},
    )
    monkeypatch.setattr(
        client_service,
        "load_naiveproxy_traffic_state",
        lambda: {
            "files": {},
            "clients": {
                "alice": {"uplink": 100, "downlink": 200},
                "bob": {"uplink": 10, "downlink": 20},
            },
        },
    )
    prepare = Mock()
    monkeypatch.setattr(client_service, "prepare_client_rename", prepare)
    for name in (
        "is_username_unique_vless",
        "is_username_unique_awg",
        "is_username_unique_hysteria",
    ):
        monkeypatch.setattr(f"utils.validators.{name}", lambda _name: True)

    errors = client_service.rename_client("alice", "BOB")

    assert errors and "NaiveProxy traffic" in errors[0]
    prepare.assert_not_called()


def test_rename_writes_durable_intent_before_first_store_mutation(
    monkeypatch, tmp_path
):
    from services import client_rename_journal as journal

    monkeypatch.setattr(journal, "JOURNAL_PATH", tmp_path / "rename.json")
    monkeypatch.setattr(
        client_service, "prepare_client_rename", journal.prepare_client_rename
    )
    monkeypatch.setattr(
        client_service,
        "clear_pending_client_rename",
        journal.clear_pending_client_rename,
    )
    monkeypatch.setattr(
        client_service,
        "list_vpn_clients",
        lambda protocol: (
            make_vpn_clients(["alice"], protocol)
            if protocol == "hysteria"
            else ()
        ),
    )
    monkeypatch.setattr(
        client_service,
        "load_xray_config",
        lambda: (_ for _ in ()).throw(FileNotFoundError("no Xray config")),
    )
    monkeypatch.setattr(client_service, "load_awg_registry", lambda: {})
    monkeypatch.setattr(client_service, "load_client_bindings", lambda: {})
    monkeypatch.setattr(
        client_service,
        "load_usage_strict",
        lambda: {"clients": {"alice": {"up": 10, "down": 20}}},
    )
    events = []

    def rename_usage(old, new):
        assert journal.has_pending_client_rename()
        events.append(("usage", old, new))
        return True

    def rename_hysteria(old, new, *, operation_id):
        assert journal.has_pending_client_rename()
        assert operation_id
        events.append(("hysteria", old, new))
        return NativeMutationResult(
            True, "renamed", NativeMutationState.COMMITTED
        )

    monkeypatch.setattr(client_service, "rename_client_in_usage", rename_usage)
    monkeypatch.setattr(client_service, "hysteria_rename_user", rename_hysteria)

    assert client_service.rename_client("alice", "bob") == []
    assert events == [("usage", "alice", "bob"), ("hysteria", "alice", "bob")]
    assert journal.load_pending_client_rename() is None


def test_rename_does_not_mutate_stores_when_intent_cannot_be_persisted(
    monkeypatch,
):
    monkeypatch.setattr(
        client_service,
        "list_vpn_clients",
        lambda protocol: (
            make_vpn_clients(["alice"], protocol)
            if protocol == "hysteria"
            else ()
        ),
    )
    monkeypatch.setattr(
        client_service,
        "load_xray_config",
        lambda: (_ for _ in ()).throw(FileNotFoundError("no Xray config")),
    )
    monkeypatch.setattr(client_service, "load_awg_registry", lambda: {})
    monkeypatch.setattr(client_service, "load_client_bindings", lambda: {})
    monkeypatch.setattr(
        client_service,
        "load_usage_strict",
        lambda: {"clients": {"alice": {"up": 10, "down": 20}}},
    )
    monkeypatch.setattr(
        client_service,
        "prepare_client_rename",
        Mock(side_effect=OSError("disk full")),
    )
    usage_rename = Mock()
    hysteria_rename = Mock()
    monkeypatch.setattr(client_service, "rename_client_in_usage", usage_rename)
    monkeypatch.setattr(client_service, "hysteria_rename_user", hysteria_rename)

    errors = client_service.rename_client("alice", "bob")

    assert errors and "журнал" in errors[0].lower()
    usage_rename.assert_not_called()
    hysteria_rename.assert_not_called()

def test_rename_rejects_name_already_used_by_naiveproxy(monkeypatch):
    for name in (
        "is_username_unique_vless",
        "is_username_unique_awg",
        "is_username_unique_hysteria",
    ):
        monkeypatch.setattr(f"utils.validators.{name}", lambda _username: True)
    monkeypatch.setattr(
        "utils.validators.is_username_unique_naiveproxy",
        lambda _username: False,
    )

    errors = client_service.rename_client("alice", "bob")

    assert errors == [
        "❌ Имя bob уже занято в NaiveProxy (без учёта регистра)"
    ]
