from copy import deepcopy

from services.naiveproxy import client_manager as manager


def sample_config(users=None):
    return {
        "host": "203.0.113.10",
        "port": 8443,
        "certificate": "/etc/hysteria/certs/current/fullchain.pem",
        "private_key": "/etc/hysteria/certs/current/privkey.pem",
        "web_root": "/var/www/naiveproxy",
        "users": dict(users or {}),
    }


def allow_cross_protocol_names(monkeypatch):
    monkeypatch.setattr(manager, "is_username_unique_vless", lambda _name: True)
    monkeypatch.setattr(manager, "is_username_unique_awg", lambda _name: True)
    monkeypatch.setattr(manager, "is_username_unique_hysteria", lambda _name: True)


def test_add_user_persists_generated_password(monkeypatch):
    config = sample_config()
    applied = []
    monkeypatch.setattr(manager, "load_naive_config", lambda: deepcopy(config))
    monkeypatch.setattr(
        manager,
        "_apply",
        lambda new, old, **kwargs: applied.append((new, old, kwargs)),
    )
    monkeypatch.setattr(manager.secrets, "token_urlsafe", lambda _size: "p" * 32)
    allow_cross_protocol_names(monkeypatch)

    native_result = manager.naiveproxy_add_user("alice")

    assert native_result.success is True
    assert native_result.data.credential == "p" * 32
    assert applied[0][0]["users"] == {"alice": "p" * 32}
    assert applied[0][1]["users"] == {}



def test_apply_uses_caddy_reload_without_systemd_restart(monkeypatch, tmp_path):
    caddyfile = tmp_path / "Caddyfile"
    caddyfile.write_text("old-config", encoding="utf-8")
    config_writes = []
    reload_calls = []

    monkeypatch.setattr(manager, "CADDYFILE", caddyfile)
    monkeypatch.setattr(manager, "_service_is_active", lambda: True)
    monkeypatch.setattr(
        manager,
        "save_naive_config",
        lambda config: config_writes.append(deepcopy(config)),
    )
    monkeypatch.setattr(manager, "build_caddyfile", lambda _config: "new-config")

    def atomic_write(path, content):
        path.write_text(content, encoding="utf-8")

    def reload_service():
        reload_calls.append(caddyfile.read_text(encoding="utf-8"))

    monkeypatch.setattr(manager, "atomic_write", atomic_write)
    monkeypatch.setattr(manager, "_reload_service", reload_service)

    old_config = sample_config({"existing": "p" * 32})
    new_config = sample_config({"existing": "p" * 32, "new-user": "q" * 32})

    manager._apply(new_config, old_config)

    assert caddyfile.read_text(encoding="utf-8") == "new-config"
    assert config_writes == [new_config]
    assert reload_calls == ["new-config"]


def test_apply_restores_previous_config_when_caddy_reload_fails(monkeypatch, tmp_path):
    import pytest

    caddyfile = tmp_path / "Caddyfile"
    caddyfile.write_text("old-config", encoding="utf-8")
    config_writes = []
    reload_calls = []

    monkeypatch.setattr(manager, "CADDYFILE", caddyfile)
    monkeypatch.setattr(manager, "_service_is_active", lambda: True)
    monkeypatch.setattr(
        manager,
        "save_naive_config",
        lambda config: config_writes.append(deepcopy(config)),
    )
    monkeypatch.setattr(manager, "build_caddyfile", lambda _config: "new-config")

    def atomic_write(path, content):
        path.write_text(content, encoding="utf-8")

    def reload_service():
        reload_calls.append(caddyfile.read_text(encoding="utf-8"))
        if len(reload_calls) == 1:
            raise RuntimeError("reload failed")

    monkeypatch.setattr(manager, "atomic_write", atomic_write)
    monkeypatch.setattr(manager, "_reload_service", reload_service)

    old_config = sample_config({"existing": "p" * 32})
    new_config = sample_config({"existing": "p" * 32, "new-user": "q" * 32})

    with pytest.raises(RuntimeError, match="reload failed"):
        manager._apply(new_config, old_config)

    assert caddyfile.read_text(encoding="utf-8") == "old-config"
    assert config_writes == [new_config, old_config]
    assert reload_calls == ["new-config", "old-config"]


def test_add_user_reports_duplicate_naiveproxy_account_before_cross_checks(
    monkeypatch,
):
    config = sample_config({"Alice": "p" * 32})
    monkeypatch.setattr(manager, "load_naive_config", lambda: deepcopy(config))

    def unexpected_cross_check(_name):
        raise AssertionError("cross-check should not run")

    monkeypatch.setattr(
        manager, "is_username_unique_vless", unexpected_cross_check
    )

    native_result = manager.naiveproxy_add_user("alice")

    assert native_result.success is False
    assert "уже существует" in native_result.message


def test_rename_user_preserves_password(monkeypatch):
    config = sample_config({"Alice": "secret" * 4, "bob": "other-secret" * 3})
    applied = []
    monkeypatch.setattr(manager, "load_naive_config", lambda: deepcopy(config))
    monkeypatch.setattr(
        manager,
        "_apply",
        lambda new, old, **kwargs: applied.append((new, old, kwargs)),
    )
    allow_cross_protocol_names(monkeypatch)

    native_result = manager.naiveproxy_rename_user(
        "alice", "carol", operation_id="rename-test"
    )

    assert native_result.success is True
    assert native_result.message == "Клиент переименован"
    assert applied[0][0]["users"] == {
        "carol": "secret" * 4,
        "bob": "other-secret" * 3,
    }
    assert applied[0][2]["start_if_inactive"] is False



def test_rename_user_missing_returns_not_committed(monkeypatch):
    from services.native_mutation import NativeMutationState

    monkeypatch.setattr(manager, "load_naive_config", lambda: sample_config())
    result = manager.naiveproxy_rename_user(
        "missing", "alice", operation_id="rename-operation"
    )

    assert result.success is False
    assert result.state is NativeMutationState.NOT_COMMITTED
    assert "не найден" in result.message


def test_rename_user_rollback_failure_returns_uncertain(monkeypatch):
    from services.native_mutation import NativeMutationState, NativeRollbackError

    config = sample_config({"alice": "secret" * 4})
    monkeypatch.setattr(manager, "load_naive_config", lambda: deepcopy(config))
    monkeypatch.setattr(
        manager,
        "_apply",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            NativeRollbackError(
                "NaiveProxy rename rollback incomplete",
                ("Caddy reload restore failed",),
            )
        ),
    )
    allow_cross_protocol_names(monkeypatch)

    result = manager.naiveproxy_rename_user(
        "alice", "carol", operation_id="rename-operation"
    )

    assert result.success is False
    assert result.state is NativeMutationState.UNCERTAIN
    assert result.operation_id == "rename-operation"


def test_delete_user_uncertain_rollback_returns_application_operation_id(
    monkeypatch,
):
    from services.native_mutation import NativeMutationState, NativeRollbackError

    config = sample_config({"alice": "p" * 32, "bob": "q" * 32})
    monkeypatch.setattr(manager, "load_naive_config", lambda: deepcopy(config))
    monkeypatch.setattr(
        manager,
        "_apply",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            NativeRollbackError(
                "NaiveProxy delete rollback incomplete",
                ("Caddy reload restore failed",),
            )
        ),
    )

    result = manager.naiveproxy_delete_user(
        "alice",
        operation_id="delete-operation",
    )

    assert result.state is NativeMutationState.UNCERTAIN
    assert result.operation_id == "delete-operation"


def test_delete_user_refuses_to_remove_last_account(monkeypatch):
    config = sample_config({"alice": "p" * 32})
    monkeypatch.setattr(manager, "load_naive_config", lambda: deepcopy(config))

    def unexpected_apply(*_args):
        raise AssertionError("must not apply")

    monkeypatch.setattr(manager, "_apply", unexpected_apply)

    native_result = manager.naiveproxy_delete_user("alice")

    assert native_result.success is False
    assert "последнего пользователя" in native_result.message


def test_delete_user_removes_selected_account(monkeypatch):
    config = sample_config({"alice": "p" * 32, "bob": "q" * 32})
    applied = []
    monkeypatch.setattr(manager, "load_naive_config", lambda: deepcopy(config))
    monkeypatch.setattr(
        manager,
        "_apply",
        lambda new, old, **kwargs: applied.append((new, old, kwargs)),
    )

    native_result = manager.naiveproxy_delete_user("ALICE")

    assert native_result.success is True
    assert native_result.message == "Клиент удалён"
    assert applied[0][0]["users"] == {"bob": "q" * 32}
    assert applied[0][2] == {
        "on_commit": None,
        "start_if_inactive": False,
    }



def test_add_second_user_migrates_legacy_admin_off_service(
    monkeypatch, tmp_path
):
    caddyfile = tmp_path / "Caddyfile"
    caddyfile.write_text("{\n    admin off\n}\n\nold-config\n", encoding="utf-8")
    old_config = sample_config({"existing": "p" * 32})
    config_writes = []
    restart_calls = []
    reload_calls = []

    monkeypatch.setattr(manager, "CADDYFILE", caddyfile)
    monkeypatch.setattr(manager, "load_naive_config", lambda: deepcopy(old_config))
    monkeypatch.setattr(manager, "_service_is_active", lambda: True)
    monkeypatch.setattr(
        manager,
        "save_naive_config",
        lambda config: config_writes.append(deepcopy(config)),
    )
    monkeypatch.setattr(manager, "build_caddyfile", lambda _config: "new-config")
    monkeypatch.setattr(manager.secrets, "token_urlsafe", lambda _size: "q" * 32)
    allow_cross_protocol_names(monkeypatch)

    def atomic_write(path, content):
        path.write_text(content, encoding="utf-8")

    monkeypatch.setattr(manager, "atomic_write", atomic_write)
    monkeypatch.setattr(
        manager, "_restart_service", lambda: restart_calls.append(True)
    )
    monkeypatch.setattr(
        manager, "_reload_service", lambda: reload_calls.append(True)
    )

    native_result = manager.naiveproxy_add_user("second")

    assert native_result.success is True
    assert native_result.data.credential == "q" * 32
    assert restart_calls == [True]
    assert reload_calls == []
    assert caddyfile.read_text(encoding="utf-8") == "new-config"
    assert config_writes[0]["users"] == {
        "existing": "p" * 32,
        "second": "q" * 32,
    }


def test_apply_does_not_attempt_reload_rollback_after_legacy_restart_failure(
    monkeypatch, tmp_path
):
    import pytest

    caddyfile = tmp_path / "Caddyfile"
    previous_caddyfile = "{\n    admin off\n}\n"
    caddyfile.write_text(previous_caddyfile, encoding="utf-8")
    config_writes = []
    restart_calls = []
    reload_calls = []

    monkeypatch.setattr(manager, "CADDYFILE", caddyfile)
    monkeypatch.setattr(manager, "_service_is_active", lambda: True)
    monkeypatch.setattr(
        manager,
        "save_naive_config",
        lambda config: config_writes.append(deepcopy(config)),
    )
    monkeypatch.setattr(manager, "build_caddyfile", lambda _config: "new-config")

    def atomic_write(path, content):
        path.write_text(content, encoding="utf-8")

    def restart_service():
        restart_calls.append(True)
        raise RuntimeError("restart timed out")

    monkeypatch.setattr(manager, "atomic_write", atomic_write)
    monkeypatch.setattr(manager, "_restart_service", restart_service)
    monkeypatch.setattr(manager, "_reload_service", lambda: reload_calls.append(True))

    old_config = sample_config({"existing": "p" * 32})
    new_config = sample_config({"existing": "p" * 32, "second": "q" * 32})

    with pytest.raises(RuntimeError, match="service state requires inspection"):
        manager._apply(new_config, old_config)

    assert restart_calls == [True]
    assert reload_calls == []
    assert caddyfile.read_text(encoding="utf-8") == previous_caddyfile
    assert config_writes == [new_config, old_config]



def test_restart_service_timeout_covers_graceful_stop_and_start(monkeypatch):
    from types import SimpleNamespace

    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    monkeypatch.setattr(manager.subprocess, "run", fake_run)

    manager._restart_service()

    assert calls == [
        (
            ["systemctl", "restart", manager.SERVICE_NAME],
            {
                "capture_output": True,
                "text": True,
                "check": False,
                "timeout": 150,
            },
        )
    ]



def test_delete_user_rolls_back_when_metadata_commit_fails(monkeypatch, tmp_path):
    config = sample_config({"alice": "p" * 32, "bob": "q" * 32})
    state = {"config": deepcopy(config)}
    caddyfile = tmp_path / "Caddyfile"
    caddyfile.write_text("old-config", encoding="utf-8")
    reload_calls = []

    monkeypatch.setattr(manager, "CADDYFILE", caddyfile)
    monkeypatch.setattr(manager, "load_naive_config", lambda: deepcopy(state["config"]))
    monkeypatch.setattr(
        manager,
        "save_naive_config",
        lambda new: state.update(config=deepcopy(new)),
    )
    monkeypatch.setattr(manager, "build_caddyfile", lambda new: "new-config")
    monkeypatch.setattr(manager, "_service_is_active", lambda: True)

    def atomic_write(path, content):
        path.write_text(content, encoding="utf-8")

    def reload_service():
        reload_calls.append(caddyfile.read_text(encoding="utf-8"))

    monkeypatch.setattr(manager, "atomic_write", atomic_write)
    monkeypatch.setattr(manager, "_reload_service", reload_service)

    native_result = manager.naiveproxy_delete_user(
        "alice",
        on_commit=lambda: (_ for _ in ()).throw(RuntimeError("metadata failed")),
    )

    assert native_result.success is False
    assert "metadata failed" in native_result.message
    assert state["config"] == config
    assert caddyfile.read_text(encoding="utf-8") == "old-config"
    assert reload_calls == ["new-config", "old-config"]



def test_delete_user_keeps_inactive_service_stopped_after_metadata_failure(
    monkeypatch,
    tmp_path,
):
    config = sample_config({"alice": "p" * 32, "bob": "q" * 32})
    state = {"config": deepcopy(config), "active": False, "stops": 0}
    caddyfile = tmp_path / "Caddyfile"
    caddyfile.write_text("old-config", encoding="utf-8")

    monkeypatch.setattr(manager, "CADDYFILE", caddyfile)
    monkeypatch.setattr(manager, "load_naive_config", lambda: deepcopy(state["config"]))
    monkeypatch.setattr(
        manager,
        "save_naive_config",
        lambda new: state.update(config=deepcopy(new)),
    )
    monkeypatch.setattr(manager, "build_caddyfile", lambda new: "new-config")
    monkeypatch.setattr(manager, "_service_is_active", lambda: state["active"])

    def atomic_write(path, content):
        path.write_text(content, encoding="utf-8")

    def start_service():
        state["active"] = True

    def stop_service():
        state["stops"] += 1
        state["active"] = False

    monkeypatch.setattr(manager, "atomic_write", atomic_write)
    monkeypatch.setattr(manager, "_start_service", start_service)
    monkeypatch.setattr(manager, "_stop_service", stop_service)

    native_result = manager.naiveproxy_delete_user(
        "alice",
        on_commit=lambda: (_ for _ in ()).throw(RuntimeError("metadata failed")),
    )

    assert native_result.success is False
    assert "metadata failed" in native_result.message
    assert state["config"] == config
    assert state["active"] is False
    assert state["stops"] == 0
    assert caddyfile.read_text(encoding="utf-8") == "old-config"



def test_delete_user_rolls_back_after_successful_legacy_admin_migration(
    monkeypatch,
    tmp_path,
):
    config = sample_config({"alice": "p" * 32, "bob": "q" * 32})
    state = {"config": deepcopy(config), "restarts": 0}
    caddyfile = tmp_path / "Caddyfile"
    old_caddyfile = "{\n    admin off\n}\n"
    caddyfile.write_text(old_caddyfile, encoding="utf-8")

    monkeypatch.setattr(manager, "CADDYFILE", caddyfile)
    monkeypatch.setattr(manager, "load_naive_config", lambda: deepcopy(state["config"]))
    monkeypatch.setattr(
        manager,
        "save_naive_config",
        lambda new: state.update(config=deepcopy(new)),
    )
    monkeypatch.setattr(manager, "build_caddyfile", lambda new: "new-config")
    monkeypatch.setattr(manager, "_service_is_active", lambda: True)

    def atomic_write(path, content):
        path.write_text(content, encoding="utf-8")

    def restart_service():
        state["restarts"] += 1

    monkeypatch.setattr(manager, "atomic_write", atomic_write)
    monkeypatch.setattr(manager, "_restart_service", restart_service)

    native_result = manager.naiveproxy_delete_user(
        "alice",
        on_commit=lambda: (_ for _ in ()).throw(RuntimeError("metadata failed")),
    )

    assert native_result.success is False
    assert "metadata failed" in native_result.message
    assert state["config"] == config
    assert caddyfile.read_text(encoding="utf-8") == old_caddyfile
    assert state["restarts"] == 2



def test_delete_user_rejects_case_insensitive_duplicate_names(monkeypatch):
    config = sample_config({"Alice": "p" * 32, "alice": "q" * 32})
    monkeypatch.setattr(manager, "load_naive_config", lambda: deepcopy(config))

    def unexpected_apply(*_args, **_kwargs):
        raise AssertionError("ambiguous client identity must not be applied")

    monkeypatch.setattr(manager, "_apply", unexpected_apply)

    native_result = manager.naiveproxy_delete_user("ALICE")

    assert native_result.success is False
    assert "Несколько клиентов" in native_result.message


def test_delete_user_does_not_start_inactive_naiveproxy_service(
    monkeypatch,
    tmp_path,
):
    config = sample_config({"alice": "p" * 32, "bob": "q" * 32})
    state = {"config": deepcopy(config), "active": False, "starts": 0}
    caddyfile = tmp_path / "Caddyfile"
    caddyfile.write_text("old-config", encoding="utf-8")

    monkeypatch.setattr(manager, "CADDYFILE", caddyfile)
    monkeypatch.setattr(manager, "load_naive_config", lambda: deepcopy(state["config"]))
    monkeypatch.setattr(
        manager,
        "save_naive_config",
        lambda new: state.update(config=deepcopy(new)),
    )
    monkeypatch.setattr(manager, "build_caddyfile", lambda _new: "new-config")
    monkeypatch.setattr(manager, "_service_is_active", lambda: state["active"])

    def atomic_write(path, content):
        path.write_text(content, encoding="utf-8")

    def start_service():
        state["starts"] += 1
        state["active"] = True

    monkeypatch.setattr(manager, "atomic_write", atomic_write)
    monkeypatch.setattr(manager, "_start_service", start_service)

    native_result = manager.naiveproxy_delete_user("alice")

    assert native_result.success is True
    assert native_result.message == "Клиент удалён"
    assert state["config"]["users"] == {"bob": "q" * 32}
    assert state["active"] is False
    assert state["starts"] == 0

def test_restore_username_bypasses_cross_protocol_uniqueness(monkeypatch):
    config = sample_config({"bob": "secret", "other": "other-secret"})
    applied = []
    monkeypatch.setattr(manager, "load_naive_config", lambda: deepcopy(config))
    monkeypatch.setattr(
        manager,
        "_apply",
        lambda new, old, **kwargs: applied.append((new, old, kwargs)),
    )
    monkeypatch.setattr(
        manager,
        "is_username_unique_vless",
        lambda _name: (_ for _ in ()).throw(AssertionError("must not query VLESS")),
    )
    monkeypatch.setattr(
        manager,
        "is_username_unique_awg",
        lambda _name: (_ for _ in ()).throw(AssertionError("must not query AWG")),
    )
    monkeypatch.setattr(
        manager,
        "is_username_unique_hysteria",
        lambda _name: (_ for _ in ()).throw(
            AssertionError("must not query Hysteria")
        ),
    )

    assert manager.restore_naiveproxy_user_name(
        "bob", "alice", service_was_active=True
    ) is True

    assert applied[0][0]["users"] == {"alice": "secret", "other": "other-secret"}
    assert applied[0][2]["start_if_inactive"] is True


def test_restore_username_is_idempotent_when_original_name_is_present(monkeypatch):
    config = sample_config({"alice": "secret"})
    applied = []
    monkeypatch.setattr(manager, "load_naive_config", lambda: deepcopy(config))
    monkeypatch.setattr(
        manager,
        "_apply",
        lambda new, old, **kwargs: applied.append((new, old, kwargs)),
    )

    assert manager.restore_naiveproxy_user_name(
        "bob", "alice", service_was_active=False
    ) is True
    assert applied[0][0]["users"] == {"alice": "secret"}
    assert applied[0][2]["start_if_inactive"] is False


def test_restore_naiveproxy_service_state_matches_pre_operation_state(monkeypatch):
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

    manager.restore_naiveproxy_service_state(False)
    assert state["active"] is False

    manager.restore_naiveproxy_service_state(True)
    assert state["active"] is True



def test_add_user_preserves_uncertain_rollback_as_typed_result(monkeypatch):
    import pytest

    from services.native_mutation import (
        NativeMutationResult,
        NativeMutationState,
        NativeRollbackError,
    )

    config = sample_config()
    monkeypatch.setattr(manager, "load_naive_config", lambda: deepcopy(config))
    monkeypatch.setattr(
        manager,
        "_apply",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            NativeRollbackError(
                "NaiveProxy rollback incomplete",
                ("config restore failed",),
            )
        ),
    )
    allow_cross_protocol_names(monkeypatch)

    result = manager.naiveproxy_add_user("alice")

    assert isinstance(result, NativeMutationResult)
    assert result.success is False
    assert result.message == "NaiveProxy rollback incomplete"
    assert result.state is NativeMutationState.UNCERTAIN
    assert result.uncertain is True
    with pytest.raises(AttributeError, match="cannot assign to field|immutable"):
        result.state = NativeMutationState.COMMITTED


def test_native_mutation_result_rejects_inconsistent_state():
    import pytest

    from services.native_mutation import (
        NativeMutationResult,
        NativeMutationState,
    )

    with pytest.raises(ValueError, match="inconsistent"):
        NativeMutationResult(
            False,
            "failed",
            state=NativeMutationState.COMMITTED,
        )



def test_add_user_success_exposes_committed_state(
    monkeypatch,
):
    from services.native_mutation import (
        NativeMutationResult,
        NativeMutationState,
    )

    config = sample_config()
    monkeypatch.setattr(manager, "load_naive_config", lambda: deepcopy(config))
    monkeypatch.setattr(manager, "_apply", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(manager.secrets, "token_urlsafe", lambda _size: "p" * 32)
    allow_cross_protocol_names(monkeypatch)

    result = manager.naiveproxy_add_user("alice")

    assert isinstance(result, NativeMutationResult)
    assert result.state is NativeMutationState.COMMITTED
    assert result.data.credential == "p" * 32
    assert result.success is True



def test_add_user_persists_journal_before_config_and_caddy_mutation(
    monkeypatch,
    tmp_path,
):
    from services.native_mutation import NativeMutationState

    config = sample_config()
    caddyfile = tmp_path / "Caddyfile"
    caddyfile.write_text("old-caddyfile", encoding="utf-8")
    events = []
    record = {"operation_id": "e" * 32}

    monkeypatch.setattr(manager, "CADDYFILE", caddyfile)
    monkeypatch.setattr(manager, "load_naive_config", lambda: deepcopy(config))
    monkeypatch.setattr(manager, "_service_is_active", lambda: True)
    monkeypatch.setattr(
        manager,
        "save_naive_config",
        lambda _config: events.append("config"),
    )
    monkeypatch.setattr(manager, "build_caddyfile", lambda _config: "new-caddyfile")
    monkeypatch.setattr(
        manager,
        "atomic_write",
        lambda path, value: (events.append("caddyfile"), path.write_text(value)),
    )
    monkeypatch.setattr(manager, "_reload_service", lambda: events.append("reload"))
    monkeypatch.setattr(manager.secrets, "token_urlsafe", lambda _size: "p" * 32)
    monkeypatch.setattr(
        manager,
        "prepare_naiveproxy_mutation",
        lambda username, previous, old_caddyfile, *, service_was_active: (
            events.append(("prepared", username, old_caddyfile, service_was_active))
            or record
        ),
    )
    monkeypatch.setattr(
        manager,
        "set_naiveproxy_mutation_phase",
        lambda _operation_id, phase: events.append(phase),
    )
    monkeypatch.setattr(
        manager,
        "clear_pending_naiveproxy_mutation",
        lambda _operation_id: events.append("cleared"),
    )
    allow_cross_protocol_names(monkeypatch)

    result = manager.naiveproxy_add_user("alice")

    assert result.state is NativeMutationState.COMMITTED
    assert events == [
        ("prepared", "alice", "old-caddyfile", True),
        "config",
        "caddyfile",
        "reload",
        "committed",
        "cleared",
    ]


def test_add_user_uncertain_rollback_returns_real_journal_operation_id(
    monkeypatch,
    tmp_path,
):
    from services.native_mutation import NativeMutationState, NativeRollbackError

    config = sample_config()
    record = {"operation_id": "a" * 32}
    caddyfile = tmp_path / "Caddyfile"
    caddyfile.write_text("old-caddyfile", encoding="utf-8")
    monkeypatch.setattr(manager, "CADDYFILE", caddyfile)
    monkeypatch.setattr(manager, "_service_is_active", lambda: True)
    monkeypatch.setattr(manager, "load_naive_config", lambda: deepcopy(config))
    monkeypatch.setattr(
        manager,
        "prepare_naiveproxy_mutation",
        lambda *_args, **_kwargs: record,
    )

    def fail_apply(_new, _old, **kwargs):
        kwargs["before_apply"]("old-caddyfile", True)
        raise NativeRollbackError(
            "NaiveProxy rollback incomplete",
            ("Caddy reload failed",),
        )

    monkeypatch.setattr(manager, "_apply", fail_apply)
    allow_cross_protocol_names(monkeypatch)

    result = manager.naiveproxy_add_user("alice")

    assert result.state is NativeMutationState.UNCERTAIN
    assert result.operation_id == record["operation_id"]

def test_add_user_returns_uncertain_when_journal_publication_is_uncertain(
    monkeypatch,
):
    from services.native_mutation import (
        NativeJournalPublicationError,
        NativeMutationState,
    )

    config = sample_config()
    monkeypatch.setattr(manager, "load_naive_config", lambda: deepcopy(config))
    allow_cross_protocol_names(monkeypatch)

    def invoke_before_apply(_new, _old, **kwargs):
        kwargs["before_apply"]("old Caddyfile", True)

    monkeypatch.setattr(manager, "_apply", invoke_before_apply)
    monkeypatch.setattr(
        manager,
        "prepare_naiveproxy_mutation",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            NativeJournalPublicationError("c" * 32)
        ),
    )

    result = manager.naiveproxy_add_user("bob")

    assert result.state is NativeMutationState.UNCERTAIN
    assert result.operation_id == "c" * 32
