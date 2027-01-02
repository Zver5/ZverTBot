from copy import deepcopy

from services.hysteria import client_manager as manager
from services.hysteria import link_generator as links
from services.native_mutation import (
    NativeMutationResult,
    NativeMutationState,
    NativeRollbackError,
)


def sample_config():
    return {
        "listen": "0.0.0.0:26882",
        "tls": {"cert": "/cert.pem", "key": "/key.pem", "sniGuard": "dns-san"},
        "auth": {"type": "userpass", "userpass": {"alice": "secret"}},
        "obfs": {"type": "salamander", "salamander": {"password": "obfs"}},
        "trafficStats": {"listen": "127.0.0.1:9999", "secret": "stats"},
    }


def setup_manager(monkeypatch):
    state = {"config": sample_config(), "restarts": 0, "journal": None}

    def prepare_journal(operation, username, previous_config, *, service_was_active):
        record = {
            "operation_id": f"operation-{operation}-{username}",
            "operation": operation,
            "username": username,
            "snapshot": deepcopy(previous_config),
            "service_was_active": service_was_active,
            "phase": "prepared",
        }
        state["journal"] = record
        return record

    def set_journal_phase(operation_id, phase):
        assert state["journal"]["operation_id"] == operation_id
        state["journal"]["phase"] = phase

    def clear_journal(operation_id):
        assert state["journal"]["operation_id"] == operation_id
        assert state["journal"]["phase"] in {"committed", "rolled_back"}
        state["journal"] = None

    monkeypatch.setattr(manager, "prepare_hysteria_mutation", prepare_journal)
    monkeypatch.setattr(manager, "set_hysteria_mutation_phase", set_journal_phase)
    monkeypatch.setattr(manager, "clear_pending_hysteria_mutation", clear_journal)

    def load():
        return deepcopy(state["config"])

    def save(config):
        state["config"] = deepcopy(config)

    def restart():
        state["restarts"] += 1

    monkeypatch.setattr(manager, "load_hysteria_config", load)
    monkeypatch.setattr(manager, "save_hysteria_config", save)
    monkeypatch.setattr(manager, "_restart_service", restart)
    monkeypatch.setattr(manager, "_service_is_active", lambda: True)
    monkeypatch.setattr(manager, "is_username_unique_vless", lambda _username: True)
    monkeypatch.setattr(manager, "is_username_unique_awg", lambda _username: True)
    monkeypatch.setattr(manager, "is_username_unique_hysteria", lambda _username: True)
    return state


def test_add_user_creates_password_and_restarts(monkeypatch):
    state = setup_manager(monkeypatch)

    native_result = manager.hysteria_add_user("bob")

    assert native_result.success
    assert native_result.data.credential
    assert state["config"]["auth"]["userpass"]["bob"] == native_result.data.credential
    assert state["restarts"] == 1


def test_add_user_rejects_case_insensitive_duplicate(monkeypatch):
    state = setup_manager(monkeypatch)

    native_result = manager.hysteria_add_user("ALICE")

    assert not native_result.success
    assert "уже существует" in native_result.message
    assert state["restarts"] == 0


def test_rotate_credentials_changes_only_selected_user_password(monkeypatch):
    state = setup_manager(monkeypatch)
    original_user_password = state["config"]["auth"]["userpass"]["alice"]
    original_obfs_password = state["config"]["obfs"]["salamander"]["password"]

    native_result = manager.hysteria_rotate_credentials("alice")

    assert native_result.success
    assert isinstance(native_result.data.credential, str)
    assert native_result.data.credential != original_user_password
    assert state["config"]["auth"]["userpass"]["alice"] == native_result.data.credential
    assert state["config"]["auth"]["userpass"]["alice"] != original_user_password
    assert state["config"]["obfs"]["salamander"]["password"] == original_obfs_password
    assert state["restarts"] == 1


def test_rotate_credentials_keeps_inactive_service_stopped(monkeypatch):
    state = setup_manager(monkeypatch)
    service = {"active": False, "starts": 0}
    monkeypatch.setattr(manager, "_service_is_active", lambda: service["active"])

    def start_service():
        service["starts"] += 1
        service["active"] = True

    monkeypatch.setattr(manager, "_start_service", start_service)

    native_result = manager.hysteria_rotate_credentials("alice")

    assert native_result.success
    assert native_result.data.credential == state["config"]["auth"]["userpass"]["alice"]
    assert service == {"active": False, "starts": 0}
    assert state["restarts"] == 0
    assert state["journal"] is None



def test_link_generator_uses_explicit_credential_snapshot(monkeypatch):
    monkeypatch.setattr(links, "load_hysteria_config", sample_config)
    monkeypatch.setattr(links, "SERVER_IP", "203.0.113.10")

    uri = links.hysteria_get_link("alice", password="fresh-password")

    assert "alice%3Afresh-password@" in uri
    assert "alice%3Asecret@" not in uri


def test_rotate_credentials_preserves_other_users_password_and_link(monkeypatch):
    state = setup_manager(monkeypatch)
    state["config"]["auth"]["userpass"]["bob"] = "bob-secret"
    monkeypatch.setattr(
        links,
        "load_hysteria_config",
        lambda: deepcopy(state["config"]),
    )
    monkeypatch.setattr(links, "SERVER_IP", "203.0.113.10")

    bob_password = state["config"]["auth"]["userpass"]["bob"]
    bob_link_before = links.hysteria_get_link("bob")
    shared_obfs_password = state["config"]["obfs"]["salamander"]["password"]

    native_result = manager.hysteria_rotate_credentials("alice")

    assert native_result.success
    assert state["config"]["auth"]["userpass"]["bob"] == bob_password
    assert state["config"]["obfs"]["salamander"]["password"] == shared_obfs_password
    assert links.hysteria_get_link("bob") == bob_link_before
    assert state["restarts"] == 1


def test_rotate_credentials_rolls_back_after_restart_failure(monkeypatch):
    state = setup_manager(monkeypatch)
    original = deepcopy(state["config"])
    calls = {"count": 0}

    def restart():
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("restart failed")

    monkeypatch.setattr(manager, "_restart_service", restart)

    native_result = manager.hysteria_rotate_credentials("alice")

    assert not native_result.success
    assert "restart failed" in native_result.message
    assert state["config"] == original
    assert calls["count"] == 2


def test_delete_user_removes_password(monkeypatch):
    state = setup_manager(monkeypatch)

    native_result = manager.hysteria_delete_user("alice")

    assert native_result.success
    assert native_result.message == "Клиент удалён"
    assert state["config"]["auth"]["userpass"] == {}
    assert state["restarts"] == 1


def test_rename_user_preserves_password(monkeypatch):
    state = setup_manager(monkeypatch)

    result = manager.hysteria_rename_user(
        "alice", "alice_new", operation_id="rename-test"
    )
    assert result.success

    assert state["config"]["auth"]["userpass"] == {"alice_new": "secret"}
    assert state["restarts"] == 1


def test_rename_user_does_not_start_stopped_service(monkeypatch):
    state = setup_manager(monkeypatch)
    started = []
    monkeypatch.setattr(manager, "_service_is_active", lambda: False)
    monkeypatch.setattr(manager, "_start_service", lambda: started.append(True))

    result = manager.hysteria_rename_user(
        "alice", "alice_new", operation_id="rename-test"
    )
    assert result.success

    assert state["config"]["auth"]["userpass"] == {"alice_new": "secret"}
    assert state["restarts"] == 0
    assert started == []



def test_rename_user_missing_returns_not_committed(monkeypatch):
    from services.native_mutation import NativeMutationState

    setup_manager(monkeypatch)
    result = manager.hysteria_rename_user(
        "missing", "alice_new", operation_id="rename-operation"
    )

    assert result.success is False
    assert result.state is NativeMutationState.NOT_COMMITTED
    assert "не найден" in result.message


def test_rename_user_rollback_failure_returns_uncertain(monkeypatch):
    from services.native_mutation import NativeMutationState

    setup_manager(monkeypatch)
    monkeypatch.setattr(
        manager,
        "_apply",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            NativeRollbackError(
                "Hysteria rename rollback incomplete",
                ("config restore failed",),
            )
        ),
    )

    result = manager.hysteria_rename_user(
        "alice", "alice_new", operation_id="rename-operation"
    )

    assert result.success is False
    assert result.state is NativeMutationState.UNCERTAIN
    assert result.operation_id == "rename-operation"


def test_failed_restart_restores_previous_config(monkeypatch):
    state = setup_manager(monkeypatch)
    original = deepcopy(state["config"])
    calls = {"count": 0}

    def restart():
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("restart failed")

    monkeypatch.setattr(manager, "_restart_service", restart)

    native_result = manager.hysteria_add_user("bob")

    assert not native_result.success
    assert "restart failed" in native_result.message
    assert state["config"] == original
    assert calls["count"] == 2


def test_add_user_rejects_name_used_by_another_protocol(monkeypatch):
    state = setup_manager(monkeypatch)
    monkeypatch.setattr(manager, "is_username_unique_vless", lambda _username: False)

    native_result = manager.hysteria_add_user("bob")

    assert not native_result.success
    assert "занято в VLESS" in native_result.message
    assert "bob" not in state["config"]["auth"]["userpass"]



def test_delete_user_rolls_back_when_metadata_commit_fails(monkeypatch):
    state = setup_manager(monkeypatch)
    original = deepcopy(state["config"])

    native_result = manager.hysteria_delete_user(
        "alice",
        on_commit=lambda: (_ for _ in ()).throw(RuntimeError("metadata failed")),
    )

    assert native_result.success is False
    assert "metadata failed" in native_result.message
    assert state["config"] == original
    assert state["restarts"] == 2



def test_delete_user_keeps_inactive_service_stopped_after_metadata_failure(
    monkeypatch,
):
    state = setup_manager(monkeypatch)
    original = deepcopy(state["config"])
    service = {"active": False, "starts": 0, "stops": 0}

    monkeypatch.setattr(
        manager,
        "_service_is_active",
        lambda: service["active"],
    )

    def start():
        service["starts"] += 1
        service["active"] = True

    def stop():
        service["stops"] += 1
        service["active"] = False

    monkeypatch.setattr(manager, "_start_service", start)
    monkeypatch.setattr(manager, "_stop_service", stop)

    native_result = manager.hysteria_delete_user(
        "alice",
        on_commit=lambda: (_ for _ in ()).throw(RuntimeError("metadata failed")),
    )

    assert native_result.success is False
    assert "metadata failed" in native_result.message
    assert state["config"] == original
    assert service == {"active": False, "starts": 0, "stops": 0}



def test_delete_user_rejects_case_insensitive_duplicate_names(monkeypatch):
    state = setup_manager(monkeypatch)
    state["config"]["auth"]["userpass"]["ALICE"] = "another-secret"

    native_result = manager.hysteria_delete_user("alice")

    assert native_result.success is False
    assert "Несколько клиентов" in native_result.message
    assert state["restarts"] == 0


def test_delete_user_uncertain_rollback_returns_application_operation_id(
    monkeypatch,
):
    state = setup_manager(monkeypatch)
    monkeypatch.setattr(
        manager,
        "_apply",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            NativeRollbackError(
                "Hysteria delete rollback incomplete",
                ("config restore failed",),
            )
        ),
    )

    result = manager.hysteria_delete_user(
        "alice",
        operation_id="delete-operation",
    )

    assert result.state is NativeMutationState.UNCERTAIN
    assert result.operation_id == "delete-operation"
    assert state["config"]["auth"]["userpass"]["alice"] == "secret"


def test_delete_user_does_not_start_inactive_hysteria_service(monkeypatch):
    state = setup_manager(monkeypatch)
    service = {"active": False, "starts": 0}

    monkeypatch.setattr(manager, "_service_is_active", lambda: service["active"])

    def start():
        service["starts"] += 1
        service["active"] = True

    monkeypatch.setattr(manager, "_start_service", start)

    native_result = manager.hysteria_delete_user("alice")

    assert native_result.success is True
    assert native_result.message == "Клиент удалён"
    assert state["config"]["auth"]["userpass"] == {}
    assert service == {"active": False, "starts": 0}

def test_restore_hysteria_service_state_matches_pre_operation_state(monkeypatch):
    state = {"active": True}
    monkeypatch.setattr(manager, "_service_is_active", lambda: state["active"])
    monkeypatch.setattr(
        manager,
        "_start_service",
        lambda: state.update(active=True),
    )
    monkeypatch.setattr(
        manager,
        "_stop_service",
        lambda: state.update(active=False),
    )

    manager.restore_hysteria_service_state(False)
    assert state["active"] is False

    manager.restore_hysteria_service_state(True)
    assert state["active"] is True

def test_restore_username_reapplies_config_even_when_name_is_already_restored(
    monkeypatch,
):
    config = sample_config()
    config["auth"]["userpass"] = {"alice": "secret"}
    saved = []
    restarts = []
    monkeypatch.setattr(manager, "load_hysteria_config", lambda: deepcopy(config))
    monkeypatch.setattr(
        manager, "save_hysteria_config", lambda value: saved.append(value)
    )
    monkeypatch.setattr(manager, "_service_is_active", lambda: True)
    monkeypatch.setattr(manager, "_restart_service", lambda: restarts.append(True))

    assert manager.restore_hysteria_user_name(
        "bob", "alice", service_was_active=True
    ) is True

    assert saved[0]["auth"]["userpass"] == {"alice": "secret"}
    assert restarts == [True]


def test_restore_username_moves_partial_rename_and_preserves_service_policy(
    monkeypatch,
):
    config = sample_config()
    config["auth"]["userpass"] = {"bob": "secret"}
    saved = []
    starts = []
    monkeypatch.setattr(manager, "load_hysteria_config", lambda: deepcopy(config))
    monkeypatch.setattr(
        manager, "save_hysteria_config", lambda value: saved.append(value)
    )
    monkeypatch.setattr(manager, "_service_is_active", lambda: False)
    monkeypatch.setattr(manager, "_start_service", lambda: starts.append(True))

    assert manager.restore_hysteria_user_name(
        "bob", "alice", service_was_active=False
    ) is True

    assert saved[0]["auth"]["userpass"] == {"alice": "secret"}
    assert starts == []



def test_rotate_credentials_returns_the_new_password_for_delivery(monkeypatch):
    state = setup_manager(monkeypatch)

    result = manager.hysteria_rotate_credentials("alice")

    assert isinstance(result, NativeMutationResult)
    assert result.state is NativeMutationState.COMMITTED
    password = result.data.credential
    assert result.success is True
    assert password == state["config"]["auth"]["userpass"]["alice"]
    assert password != "secret"


def test_hysteria_create_reports_uncertain_when_rollback_fails(monkeypatch):
    state = setup_manager(monkeypatch)
    original_save = manager.save_hysteria_config
    calls = {"save": 0, "restart": 0}

    def save(config):
        calls["save"] += 1
        if calls["save"] == 2:
            raise OSError("restore config failed")
        original_save(config)

    def restart():
        calls["restart"] += 1
        if calls["restart"] == 1:
            raise RuntimeError("initial restart failed")

    monkeypatch.setattr(manager, "save_hysteria_config", save)
    monkeypatch.setattr(manager, "_restart_service", restart)

    result = manager.hysteria_add_user("bob")

    assert isinstance(result, NativeMutationResult)
    assert result.state is NativeMutationState.UNCERTAIN
    assert "restore config failed" in result.message
    assert "bob" in state["config"]["auth"]["userpass"]


def test_hysteria_rotation_uncertain_result_is_typed(monkeypatch):
    state = setup_manager(monkeypatch)
    monkeypatch.setattr(
        manager,
        "_apply",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            NativeRollbackError(
                "Hysteria rollback incomplete",
                ("config restore failed",),
            )
        ),
    )

    result = manager.hysteria_rotate_credentials("alice")

    assert isinstance(result, NativeMutationResult)
    assert result.success is False
    assert "rollback incomplete" in result.message
    assert result.state is NativeMutationState.UNCERTAIN
    assert state["config"]["auth"]["userpass"]["alice"] == "secret"



def test_hysteria_create_writes_prepare_journal_before_config_mutation(monkeypatch):
    state = setup_manager(monkeypatch)
    phases_seen_by_save = []
    original_save = manager.save_hysteria_config

    def save(config):
        if state["journal"] is not None:
            phases_seen_by_save.append(state["journal"]["phase"])
        original_save(config)

    monkeypatch.setattr(manager, "save_hysteria_config", save)

    result = manager.hysteria_add_user("bob")

    assert result.state is NativeMutationState.COMMITTED
    assert phases_seen_by_save == ["prepared"]
    assert state["journal"] is None


def test_hysteria_rotation_leaves_prepared_journal_when_rollback_is_uncertain(
    monkeypatch,
):
    state = setup_manager(monkeypatch)

    def fail_apply(*_args, **kwargs):
        kwargs["before_apply"](True)
        raise NativeRollbackError(
            "rollback incomplete",
            ("config restore failed",),
        )

    monkeypatch.setattr(manager, "_apply", fail_apply)

    result = manager.hysteria_rotate_credentials("alice")

    assert result.state is NativeMutationState.UNCERTAIN
    assert state["journal"]["phase"] == "prepared"
    assert state["journal"]["operation"] == "rotate"
    assert result.operation_id == state["journal"]["operation_id"]

def test_hysteria_add_returns_uncertain_when_journal_publication_is_uncertain(
    monkeypatch,
):
    from services.native_mutation import (
        NativeJournalPublicationError,
        NativeMutationState,
    )

    setup_manager(monkeypatch)

    def fail_prepare(*_args, **_kwargs):
        raise NativeJournalPublicationError("b" * 32)

    monkeypatch.setattr(manager, "prepare_hysteria_mutation", fail_prepare)

    result = manager.hysteria_add_user("bob")

    assert result.state is NativeMutationState.UNCERTAIN
    assert result.operation_id == "b" * 32

def test_rotate_credentials_returns_uncertain_when_journal_publication_is_uncertain(
    monkeypatch,
):
    from services.native_mutation import NativeJournalPublicationError

    state = setup_manager(monkeypatch)

    def fail_prepare(*_args, **_kwargs):
        raise NativeJournalPublicationError("e" * 32)

    monkeypatch.setattr(manager, "prepare_hysteria_mutation", fail_prepare)

    result = manager.hysteria_rotate_credentials("alice")

    assert result.state is NativeMutationState.UNCERTAIN
    assert result.operation_id == "e" * 32
    assert state["config"]["auth"]["userpass"]["alice"] == "secret"
    assert state["restarts"] == 0
