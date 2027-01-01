"""
Тесты services/xray/client_manager.py
"""

from unittest.mock import Mock

import pytest

import services.xray.client_manager as cm
from services.native_mutation import (
    NativeMutationResult,
    NativeMutationState,
    NativeRollbackError,
)


@pytest.fixture(autouse=True)
def allow_awg_username(monkeypatch):
    monkeypatch.setattr(
        cm,
        "is_username_unique_awg",
        lambda username: True,
    )
    monkeypatch.setattr(
        cm,
        "get_xray_readiness",
        lambda config: (True, []),
    )

    monkeypatch.setattr(cm.shutil, "which", lambda name: "/usr/bin/xray")

    class ExistingConfig:
        def is_file(self):
            return True

        def __str__(self):
            return "/usr/local/etc/xray/config.json"

    monkeypatch.setattr(cm, "XRAY_CONF", ExistingConfig())


def test_xray_add_user_not_ready(monkeypatch):
    config = {"inbounds": []}
    uuid_called = []

    monkeypatch.setattr(cm.shutil, "which", lambda name: "/usr/bin/xray")
    monkeypatch.setattr(cm, "load_xray_config", lambda: config)
    monkeypatch.setattr(
        cm,
        "get_xray_readiness",
        lambda cfg: (
            False,
            [
                "VLESS inbound #1: не указан privateKey",
                "VLESS inbound #1: не указан shortIds",
            ],
        ),
    )
    monkeypatch.setattr(
        cm.subprocess,
        "run",
        lambda *args, **kwargs: uuid_called.append((args, kwargs)),
    )

    native_result = cm.xray_add_user("user")

    assert native_result.success is False
    assert "Конфигурация Xray не готова" in native_result.message
    assert "не указан privateKey" in native_result.message
    assert "не указан shortIds" in native_result.message
    assert "Настройте config.json" in native_result.message
    assert uuid_called == []


def test_xray_add_user_invalid_name(monkeypatch):
    monkeypatch.setattr(cm, "validate_username", lambda x: False)

    native_result = cm.xray_add_user("bad name")

    assert native_result.success is False
    assert "Только латиница" in native_result.message


def test_xray_add_user_duplicate(monkeypatch):
    monkeypatch.setattr(cm, "validate_username", lambda x: True)

    monkeypatch.setattr(cm, "load_xray_config", dict)

    monkeypatch.setattr(cm, "is_username_unique_vless", lambda x: False)

    native_result = cm.xray_add_user("user")

    assert native_result.success is False
    assert "Уже существует" in native_result.message


def test_xray_add_user_no_inbound(monkeypatch):
    monkeypatch.setattr(cm, "validate_username", lambda x: True)

    monkeypatch.setattr(cm, "load_xray_config", dict)

    monkeypatch.setattr(cm, "is_username_unique_vless", lambda x: True)

    monkeypatch.setattr(
        cm.subprocess, "run", lambda *args, **kwargs: Mock(stdout="uuid-test")
    )

    monkeypatch.setattr(cm, "add_client_to_all_inbounds", lambda *args: 0)

    native_result = cm.xray_add_user("user")

    assert native_result.success is False
    assert "VLESS inbound" in native_result.message


def test_xray_add_user_success(monkeypatch):
    config = {"inbounds": []}

    saved = []

    monkeypatch.setattr(cm, "validate_username", lambda x: True)

    monkeypatch.setattr(cm, "load_xray_config", lambda: config)

    monkeypatch.setattr(cm, "is_username_unique_vless", lambda x: True)

    monkeypatch.setattr(
        cm.subprocess, "run", lambda *args, **kwargs: Mock(stdout="uuid-test")
    )

    monkeypatch.setattr(cm, "add_client_to_all_inbounds", lambda *args: 1)

    monkeypatch.setattr(
        cm,
        "apply_xray_config",
        lambda cfg, **kwargs: saved.append((cfg, kwargs)),
    )

    native_result = cm.xray_add_user("user")

    assert native_result.success is True
    assert native_result.data.credential == "uuid-test"
    assert saved


def test_xray_add_user_bad_config(monkeypatch):
    monkeypatch.setattr(cm, "validate_username", lambda x: True)

    monkeypatch.setattr(cm, "load_xray_config", dict)

    monkeypatch.setattr(cm, "is_username_unique_vless", lambda x: True)

    monkeypatch.setattr(
        cm.subprocess, "run", lambda *args, **kwargs: Mock(stdout="uuid-test")
    )

    monkeypatch.setattr(cm, "add_client_to_all_inbounds", lambda *args: 1)

    monkeypatch.setattr(
        cm,
        "apply_xray_config",
        lambda cfg, **kwargs: (_ for _ in ()).throw(
            ValueError("Конфиг Xray не прошёл проверку")
        ),
    )

    native_result = cm.xray_add_user("user")

    assert native_result.success is False
    assert "не прошёл проверку" in native_result.message


def test_xray_add_user_xray_not_installed(monkeypatch):
    monkeypatch.setattr(cm.shutil, "which", lambda name: None)

    native_result = cm.xray_add_user("user")

    assert native_result.success is False
    assert native_result.message == "❌ Xray не установлен"


def test_xray_add_user_config_missing(monkeypatch):
    monkeypatch.setattr(cm.shutil, "which", lambda name: "/usr/bin/xray")

    class MissingConfig:
        def is_file(self):
            return False

        def __str__(self):
            return "/etc/xray/config.json"

    monkeypatch.setattr(cm, "XRAY_CONF", MissingConfig())

    native_result = cm.xray_add_user("user")

    assert native_result.success is False
    assert native_result.message == "❌ Путь Xray не найден: /etc/xray/config.json"


def test_xray_add_user_uuid_command(monkeypatch):
    config = {"inbounds": []}
    calls = []
    saved = []

    monkeypatch.setattr(cm.shutil, "which", lambda name: "/usr/bin/xray")

    class ExistingConfig:
        def is_file(self):
            return True

        def __str__(self):
            return "/etc/xray/config.json"

    monkeypatch.setattr(cm, "XRAY_CONF", ExistingConfig())

    monkeypatch.setattr(cm, "validate_username", lambda username: True)
    monkeypatch.setattr(cm, "load_xray_config", lambda: config)
    monkeypatch.setattr(
        cm,
        "is_username_unique_vless",
        lambda username: True,
    )

    def fake_run(args, **kwargs):
        calls.append((args, kwargs))
        return Mock(stdout="uuid-test\n")

    monkeypatch.setattr(cm.subprocess, "run", fake_run)
    monkeypatch.setattr(
        cm,
        "add_client_to_all_inbounds",
        lambda cfg, username, uuid: 1,
    )
    monkeypatch.setattr(
        cm,
        "apply_xray_config",
        lambda cfg, **kwargs: saved.append((cfg, kwargs)),
    )

    native_result = cm.xray_add_user("user")

    assert native_result.success is True
    assert native_result.data.credential == "uuid-test"
    assert calls == [
        (
            ["xray", "uuid"],
            {
                "capture_output": True,
                "text": True,
                "check": True,
            },
        )
    ]
    assert len(saved) == 1
    assert saved[0][0] == config
    assert saved[0][1]["expected_config"] is not config


def test_xray_add_user_exception_returns_error(monkeypatch):
    monkeypatch.setattr(cm.shutil, "which", lambda name: "/usr/bin/xray")

    class ExistingConfig:
        def is_file(self):
            return True

        def __str__(self):
            return "/etc/xray/config.json"

    monkeypatch.setattr(cm, "XRAY_CONF", ExistingConfig())

    monkeypatch.setattr(
        cm,
        "validate_username",
        lambda username: True,
    )
    monkeypatch.setattr(
        cm,
        "load_xray_config",
        lambda: (_ for _ in ()).throw(RuntimeError("load failed")),
    )

    logged = []
    monkeypatch.setattr(
        cm.logger,
        "error",
        lambda message, *args: logged.append((message, args)),
    )

    native_result = cm.xray_add_user("user")

    assert native_result.success is False
    assert native_result.message == "❌ Ошибка Xray: load failed"
    assert len(logged) == 1
    assert logged[0][0] == "xray.client.add_failed | username=%s | error=%s"
    assert logged[0][1][0] == "user"
    assert str(logged[0][1][1]) == "load failed"


def test_xray_add_user_duplicate_in_awg(monkeypatch):
    monkeypatch.setattr(
        cm,
        "validate_username",
        lambda username: True,
    )
    monkeypatch.setattr(
        cm,
        "load_xray_config",
        dict,
    )
    monkeypatch.setattr(
        cm,
        "is_username_unique_vless",
        lambda username: True,
    )
    monkeypatch.setattr(
        cm,
        "is_username_unique_awg",
        lambda username: False,
    )

    native_result = cm.xray_add_user("user")

    assert native_result.success is False
    assert "Уже существует" in native_result.message



def test_xray_add_user_exposes_uncertain_rollback_state(monkeypatch):
    config = {"inbounds": []}
    monkeypatch.setattr(cm, "validate_username", lambda _username: True)
    monkeypatch.setattr(cm, "load_xray_config", lambda: config)
    monkeypatch.setattr(cm, "is_username_unique_vless", lambda _username: True)
    monkeypatch.setattr(
        cm.subprocess,
        "run",
        lambda *_args, **_kwargs: Mock(stdout="uuid-test"),
    )
    monkeypatch.setattr(cm, "add_client_to_all_inbounds", lambda *_args: 1)
    monkeypatch.setattr(
        cm,
        "apply_xray_config",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            NativeRollbackError(
                "Xray rollback incomplete",
                ("config restore failed",),
            )
        ),
    )

    result = cm.xray_add_user("user")

    assert isinstance(result, NativeMutationResult)
    assert result.success is False
    assert "rollback incomplete" in result.message
    assert result.state is NativeMutationState.UNCERTAIN


def test_xray_add_user_success_exposes_committed_state(monkeypatch):
    config = {"inbounds": []}
    monkeypatch.setattr(cm, "validate_username", lambda _username: True)
    monkeypatch.setattr(cm, "load_xray_config", lambda: config)
    monkeypatch.setattr(cm, "is_username_unique_vless", lambda _username: True)
    monkeypatch.setattr(
        cm.subprocess,
        "run",
        lambda *_args, **_kwargs: Mock(stdout="uuid-test"),
    )
    monkeypatch.setattr(cm, "add_client_to_all_inbounds", lambda *_args: 1)
    monkeypatch.setattr(cm, "apply_xray_config", lambda *_args, **_kwargs: None)

    result = cm.xray_add_user("user")

    assert isinstance(result, NativeMutationResult)
    assert result.data.credential == "uuid-test"
    assert result.state is NativeMutationState.COMMITTED



def test_xray_create_prepares_journal_before_config_apply(monkeypatch):
    config = {
        "inbounds": [
            {
                "protocol": "vless",
                "settings": {"clients": [{"id": "uuid", "email": "alice"}]},
            }
        ]
    }
    events = []
    record = {"operation_id": "c" * 32}
    monkeypatch.setattr(cm, "validate_username", lambda _username: True)
    monkeypatch.setattr(cm, "load_xray_config", lambda: config)
    monkeypatch.setattr(cm, "get_xray_readiness", lambda _config: (True, []))
    monkeypatch.setattr(cm, "is_username_unique_vless", lambda _username: True)
    monkeypatch.setattr(cm, "is_username_unique_awg", lambda _username: True)
    monkeypatch.setattr(
        cm.subprocess,
        "run",
        lambda *_args, **_kwargs: Mock(stdout="uuid-test"),
    )
    monkeypatch.setattr(cm, "add_client_to_all_inbounds", lambda *_args: 1)
    monkeypatch.setattr(
        cm,
        "prepare_xray_mutation",
        lambda username, previous, *, service_was_active: (
            events.append(("prepared", username, service_was_active)) or record
        ),
    )
    monkeypatch.setattr(
        cm,
        "set_xray_mutation_phase",
        lambda _operation_id, phase: events.append((phase,)),
    )
    monkeypatch.setattr(
        cm,
        "clear_pending_xray_mutation",
        lambda _operation_id: events.append(("cleared",)),
    )

    def apply(_candidate, **kwargs):
        kwargs["before_apply"](config, "active")
        events.append(("native_apply",))

    monkeypatch.setattr(cm, "apply_xray_config", apply)

    result = cm.xray_add_user("bob")

    assert result.state is NativeMutationState.COMMITTED
    assert events == [
        ("prepared", "bob", True),
        ("native_apply",),
        ("committed",),
        ("cleared",),
    ]


def test_xray_uncertain_create_returns_real_journal_operation_id(monkeypatch):
    config = {
        "inbounds": [
            {
                "protocol": "vless",
                "settings": {"clients": [{"id": "uuid", "email": "alice"}]},
            }
        ]
    }
    record = {"operation_id": "d" * 32}
    monkeypatch.setattr(cm, "validate_username", lambda _username: True)
    monkeypatch.setattr(cm, "load_xray_config", lambda: config)
    monkeypatch.setattr(cm, "get_xray_readiness", lambda _config: (True, []))
    monkeypatch.setattr(cm, "is_username_unique_vless", lambda _username: True)
    monkeypatch.setattr(cm, "is_username_unique_awg", lambda _username: True)
    monkeypatch.setattr(
        cm.subprocess,
        "run",
        lambda *_args, **_kwargs: Mock(stdout="uuid-test"),
    )
    monkeypatch.setattr(cm, "add_client_to_all_inbounds", lambda *_args: 1)
    monkeypatch.setattr(cm, "prepare_xray_mutation", lambda *_args, **_kwargs: record)

    def fail_apply(_candidate, **kwargs):
        kwargs["before_apply"](config, "active")
        raise NativeRollbackError(
            "Xray rollback incomplete",
            ("config restore failed",),
        )

    monkeypatch.setattr(cm, "apply_xray_config", fail_apply)

    result = cm.xray_add_user("bob")

    assert result.state is NativeMutationState.UNCERTAIN
    assert result.operation_id == record["operation_id"]

def test_xray_add_returns_uncertain_when_journal_publication_is_uncertain(
    monkeypatch,
):
    from services.native_mutation import NativeJournalPublicationError

    config = {
        "inbounds": [
            {
                "protocol": "vless",
                "settings": {"clients": [{"id": "uuid", "email": "alice"}]},
            }
        ]
    }
    monkeypatch.setattr(cm, "validate_username", lambda _username: True)
    monkeypatch.setattr(cm, "load_xray_config", lambda: config)
    monkeypatch.setattr(cm, "get_xray_readiness", lambda _config: (True, []))
    monkeypatch.setattr(cm, "is_username_unique_vless", lambda _username: True)
    monkeypatch.setattr(cm, "is_username_unique_awg", lambda _username: True)
    monkeypatch.setattr(
        cm.subprocess, "run", lambda *_args, **_kwargs: Mock(stdout="uuid-test")
    )
    monkeypatch.setattr(cm, "add_client_to_all_inbounds", lambda *_args: 1)
    monkeypatch.setattr(
        cm,
        "apply_xray_config",
        lambda _candidate, **kwargs: kwargs["before_apply"](config, "active"),
    )
    monkeypatch.setattr(
        cm,
        "prepare_xray_mutation",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            NativeJournalPublicationError("d" * 32)
        ),
    )

    result = cm.xray_add_user("bob")

    assert result.state is NativeMutationState.UNCERTAIN
    assert result.operation_id == "d" * 32
