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
