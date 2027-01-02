import subprocess
import sys
import time

import pytest

from utils.client_operation_lock import client_operation_lock


def test_lock_is_released_after_exception():
    calls = []

    @client_operation_lock
    def failing():
        calls.append("inside")
        raise RuntimeError("boom")

    @client_operation_lock
    def succeeding():
        calls.append("after")

    try:
        failing()
    except RuntimeError:
        pass

    succeeding()

    assert calls == ["inside", "after"]


def test_lock_is_reentrant_in_same_thread():
    calls = []

    @client_operation_lock
    def outer():
        calls.append("outer-start")
        inner()
        calls.append("outer-end")

    @client_operation_lock
    def inner():
        calls.append("inner")

    outer()

    assert calls == ["outer-start", "inner", "outer-end"]


def test_lock_blocks_other_process(tmp_path):
    marker = tmp_path / "entered"

    child_code = """
import time
from pathlib import Path
from utils.client_operation_lock import client_operation_lock

marker = Path(__import__("os").environ["LOCK_TEST_MARKER"])

@client_operation_lock
def worker():
    marker.write_text("entered")
    time.sleep(0.3)

worker()
"""

    import os

    env = os.environ.copy()
    env["LOCK_TEST_MARKER"] = str(marker)

    process = None

    @client_operation_lock
    def first():
        nonlocal process

        process = subprocess.Popen(
            [sys.executable, "-c", child_code],
            env=env,
        )

        time.sleep(0.15)

        # Независимый процесс должен ждать освобождения flock.
        assert not marker.exists()

    first()

    process.wait(timeout=3)

    assert process.returncode == 0
    assert marker.read_text() == "entered"


def test_lock_file_is_not_truncated_and_permissions_are_private(tmp_path, monkeypatch):
    import stat

    import utils.client_operation_lock as lock_module

    lock_path = tmp_path / "client.lock"
    lock_path.write_text("existing lock inode", encoding="utf-8")
    monkeypatch.setattr(lock_module, "LOCK_FILE", lock_path)

    @lock_module.client_operation_lock
    def operation():
        return "ok"

    assert operation() == "ok"
    assert lock_path.read_text(encoding="utf-8") == "existing lock inode"
    assert stat.S_IMODE(lock_path.stat().st_mode) == 0o600


def test_lock_file_rejects_symlink(tmp_path, monkeypatch):
    import pytest

    import utils.client_operation_lock as lock_module

    target = tmp_path / "target"
    target.write_text("do not open", encoding="utf-8")
    lock_path = tmp_path / "client.lock"
    lock_path.symlink_to(target)
    monkeypatch.setattr(lock_module, "LOCK_FILE", lock_path)

    @lock_module.client_operation_lock
    def operation():
        return "must not run"

    with pytest.raises(OSError):
        operation()

    assert target.read_text(encoding="utf-8") == "do not open"


def test_lock_blocks_operations_while_delete_recovery_is_pending(
    tmp_path,
    monkeypatch,
):
    import pytest

    from services import client_delete_journal as journal

    monkeypatch.setattr(
        journal,
        "JOURNAL_PATH",
        tmp_path / "client_delete_journal.json",
    )
    journal.prepare_delete("vless", "alice")
    called = []

    @client_operation_lock
    def operation():
        called.append(True)

    with pytest.raises(RuntimeError, match="временно заблокированы"):
        operation()

    assert called == []


def test_recovery_lock_can_run_while_delete_journal_is_pending(
    tmp_path,
    monkeypatch,
):
    from services import client_delete_journal as journal

    monkeypatch.setattr(
        journal,
        "JOURNAL_PATH",
        tmp_path / "client_delete_journal.json",
    )
    journal.prepare_delete("vless", "alice")
    called = []

    @client_operation_lock(allow_pending_delete=True)
    def recovery():
        called.append(True)

    recovery()

    assert called == [True]

def _empty_rename_targets():
    return {
        "usage": False,
        "usage_new_exists": False,
        "xray": False,
        "awg": False,
        "hysteria": False,
        "naiveproxy": False,
        "naiveproxy_traffic": False,
        "bindings_before": {},
        "service_states": {},
    }


def test_lock_blocks_operations_while_rename_recovery_is_pending(
    tmp_path,
    monkeypatch,
):
    import pytest

    from services import client_rename_journal as journal

    monkeypatch.setattr(
        journal,
        "JOURNAL_PATH",
        tmp_path / "client_rename_journal.json",
    )
    journal.prepare_client_rename("alice", "bob", _empty_rename_targets())
    called = []

    @client_operation_lock
    def operation():
        called.append(True)

    with pytest.raises(RuntimeError, match="временно заблокированы"):
        operation()

    assert called == []


def test_delete_recovery_lock_does_not_bypass_pending_rename(
    tmp_path,
    monkeypatch,
):
    import pytest

    from services import client_rename_journal as journal

    monkeypatch.setattr(
        journal,
        "JOURNAL_PATH",
        tmp_path / "client_rename_journal.json",
    )
    journal.prepare_client_rename("alice", "bob", _empty_rename_targets())

    @client_operation_lock(allow_pending_delete=True)
    def delete_recovery():
        return True

    with pytest.raises(RuntimeError, match="переименования"):
        delete_recovery()


def test_rename_recovery_lock_can_run_while_rename_journal_is_pending(
    tmp_path,
    monkeypatch,
):
    from services import client_rename_journal as journal

    monkeypatch.setattr(
        journal,
        "JOURNAL_PATH",
        tmp_path / "client_rename_journal.json",
    )
    journal.prepare_client_rename("alice", "bob", _empty_rename_targets())
    called = []

    @client_operation_lock(allow_pending_rename=True)
    def recovery():
        called.append(True)

    recovery()

    assert called == [True]



def test_lock_blocks_operations_while_hysteria_mutation_is_pending(
    tmp_path,
    monkeypatch,
):
    import pytest

    from services import hysteria_mutation_journal as journal

    monkeypatch.setattr(journal, "JOURNAL_PATH", tmp_path / "hysteria_mutation.json")
    monkeypatch.setattr(journal, "SNAPSHOT_DIR", tmp_path / "snapshots")
    journal.prepare_hysteria_mutation(
        "create",
        "alice",
        {
            "listen": "0.0.0.0:26882",
            "tls": {"cert": "/cert.pem", "key": "/key.pem", "sniGuard": "dns-san"},
            "auth": {"type": "userpass", "userpass": {"alice": "secret"}},
            "obfs": {"type": "salamander", "salamander": {"password": "obfs"}},
            "trafficStats": {"listen": "127.0.0.1:9999", "secret": "stats"},
        },
        service_was_active=True,
    )
    called = []

    @client_operation_lock
    def operation():
        called.append(True)

    with pytest.raises(RuntimeError, match="Hysteria 2"):
        operation()

    assert called == []


def test_hysteria_recovery_lock_bypasses_only_its_own_journal(
    tmp_path,
    monkeypatch,
):
    from services import hysteria_mutation_journal as journal

    monkeypatch.setattr(journal, "JOURNAL_PATH", tmp_path / "hysteria_mutation.json")
    monkeypatch.setattr(journal, "SNAPSHOT_DIR", tmp_path / "snapshots")
    journal.prepare_hysteria_mutation(
        "create",
        "alice",
        {
            "listen": "0.0.0.0:26882",
            "tls": {"cert": "/cert.pem", "key": "/key.pem", "sniGuard": "dns-san"},
            "auth": {"type": "userpass", "userpass": {"alice": "secret"}},
            "obfs": {"type": "salamander", "salamander": {"password": "obfs"}},
            "trafficStats": {"listen": "127.0.0.1:9999", "secret": "stats"},
        },
        service_was_active=True,
    )
    called = []

    @client_operation_lock(allow_pending_mutation=True)
    def recovery():
        called.append(True)

    recovery()

    assert called == [True]



def test_lock_blocks_operations_while_xray_mutation_is_pending(
    tmp_path,
    monkeypatch,
):
    import pytest

    from services import xray_mutation_journal as journal

    monkeypatch.setattr(journal, "JOURNAL_PATH", tmp_path / "xray_mutation.json")
    monkeypatch.setattr(journal, "SNAPSHOT_DIR", tmp_path / "snapshots")
    journal.prepare_xray_mutation(
        "alice",
        {
            "inbounds": [
                {
                    "protocol": "vless",
                    "settings": {
                        "clients": [
                            {
                                "id": "123e4567-e89b-12d3-a456-426614174000",
                                "email": "alice",
                            }
                        ]
                    },
                }
            ],
            "outbounds": [],
        },
        service_was_active=True,
    )
    called = []

    @client_operation_lock
    def operation():
        called.append(True)

    with pytest.raises(RuntimeError, match="Xray"):
        operation()

    assert called == []


def test_xray_recovery_lock_bypasses_its_own_journal_only(
    tmp_path,
    monkeypatch,
):
    from services import xray_mutation_journal as journal

    monkeypatch.setattr(journal, "JOURNAL_PATH", tmp_path / "xray_mutation.json")
    monkeypatch.setattr(journal, "SNAPSHOT_DIR", tmp_path / "snapshots")
    journal.prepare_xray_mutation(
        "alice",
        {
            "inbounds": [
                {
                    "protocol": "vless",
                    "settings": {
                        "clients": [
                            {
                                "id": "123e4567-e89b-12d3-a456-426614174000",
                                "email": "alice",
                            }
                        ]
                    },
                }
            ],
            "outbounds": [],
        },
        service_was_active=True,
    )
    called = []

    @client_operation_lock(allow_pending_mutation=True)
    def recovery():
        called.append(True)

    recovery()

    assert called == [True]



def test_lock_blocks_operations_while_awg_mutation_is_pending(
    tmp_path,
    monkeypatch,
):
    import pytest

    from services import awg_mutation_journal as journal

    monkeypatch.setattr(journal, "JOURNAL_PATH", tmp_path / "awg_mutation.json")
    monkeypatch.setattr(journal, "SNAPSHOT_DIR", tmp_path / "snapshots")
    journal.prepare_awg_mutation(
        "alice",
        "PUB-ALICE",
        "10.66.66.8",
        (
            "[Interface]\n"
            "PrivateKey = server-key\n"
            "Address = 10.66.66.1/24\n"
            "ListenPort = 58352\n"
        ),
        {"alice": {"privkey": "client-key", "pubkey": "PUB-ALICE", "ip": "10.66.66.8"}},
    )
    called = []

    @client_operation_lock
    def operation():
        called.append(True)

    with pytest.raises(RuntimeError, match="AWG"):
        operation()

    assert called == []


def test_awg_recovery_lock_bypasses_its_own_journal_only(
    tmp_path,
    monkeypatch,
):
    from services import awg_mutation_journal as journal

    monkeypatch.setattr(journal, "JOURNAL_PATH", tmp_path / "awg_mutation.json")
    monkeypatch.setattr(journal, "SNAPSHOT_DIR", tmp_path / "snapshots")
    journal.prepare_awg_mutation(
        "alice",
        "PUB-ALICE",
        "10.66.66.8",
        (
            "[Interface]\n"
            "PrivateKey = server-key\n"
            "Address = 10.66.66.1/24\n"
            "ListenPort = 58352\n"
        ),
        {"alice": {"privkey": "client-key", "pubkey": "PUB-ALICE", "ip": "10.66.66.8"}},
    )
    called = []

    @client_operation_lock(allow_pending_mutation=True)
    def recovery():
        called.append(True)

    recovery()

    assert called == [True]



def test_lock_blocks_operations_while_naiveproxy_mutation_is_pending(
    tmp_path,
    monkeypatch,
):
    import pytest

    from services import naiveproxy_mutation_journal as journal

    monkeypatch.setattr(
        journal,
        "JOURNAL_PATH",
        tmp_path / "naiveproxy_mutation.json",
    )
    monkeypatch.setattr(journal, "SNAPSHOT_DIR", tmp_path / "snapshots")
    journal.prepare_naiveproxy_mutation(
        "alice",
        {
            "host": "203.0.113.10",
            "port": 8443,
            "certificate": "/etc/hysteria/certs/current/fullchain.pem",
            "private_key": "/etc/hysteria/certs/current/privkey.pem",
            "web_root": "/var/www/naiveproxy",
            "users": {"alice": "p" * 32},
        },
        "old-caddyfile",
        service_was_active=True,
    )
    called = []

    @client_operation_lock
    def operation():
        called.append(True)

    with pytest.raises(RuntimeError, match="NaiveProxy"):
        operation()

    assert called == []


def test_naiveproxy_recovery_lock_bypasses_its_own_journal_only(
    tmp_path,
    monkeypatch,
):
    from services import naiveproxy_mutation_journal as journal

    monkeypatch.setattr(
        journal,
        "JOURNAL_PATH",
        tmp_path / "naiveproxy_mutation.json",
    )
    monkeypatch.setattr(journal, "SNAPSHOT_DIR", tmp_path / "snapshots")
    journal.prepare_naiveproxy_mutation(
        "alice",
        {
            "host": "203.0.113.10",
            "port": 8443,
            "certificate": "/etc/hysteria/certs/current/fullchain.pem",
            "private_key": "/etc/hysteria/certs/current/privkey.pem",
            "web_root": "/var/www/naiveproxy",
            "users": {"alice": "p" * 32},
        },
        "old-caddyfile",
        service_was_active=True,
    )
    called = []

    @client_operation_lock(allow_pending_mutation=True)
    def recovery():
        called.append(True)

    recovery()

    assert called == [True]

def test_mutation_recovery_dispatch_is_not_blocked_by_other_journal_types(
    monkeypatch,
    tmp_path,
):
    import utils.client_operation_lock as lock_module
    from services import (
        awg_mutation_journal,
        client_delete_journal,
        client_rename_journal,
        hysteria_mutation_journal,
        naiveproxy_mutation_journal,
        xray_mutation_journal,
    )

    monkeypatch.setattr(lock_module, "LOCK_FILE", tmp_path / "client.lock")
    monkeypatch.setattr(client_delete_journal, "has_pending_delete", lambda: True)
    monkeypatch.setattr(
        client_rename_journal,
        "has_pending_client_rename",
        lambda: True,
    )

    recoveries = (
        (
            hysteria_mutation_journal,
            "load_pending_hysteria_mutation",
            "recover_pending_hysteria_mutation",
        ),
        (
            xray_mutation_journal,
            "load_pending_xray_mutation",
            "recover_pending_xray_mutation",
        ),
        (
            awg_mutation_journal,
            "load_pending_awg_mutation",
            "recover_pending_awg_mutation",
        ),
        (
            naiveproxy_mutation_journal,
            "load_pending_naiveproxy_mutation",
            "recover_pending_naiveproxy_mutation",
        ),
    )
    for module, load_name, recover_name in recoveries:
        monkeypatch.setattr(module, load_name, lambda: None)
        assert getattr(module, recover_name)() is False




@pytest.mark.parametrize(
    ("module_name", "loader_name", "recovery_name"),
    [
        (
            "services.hysteria_mutation_journal",
            "load_pending_hysteria_mutation",
            "recover_pending_hysteria_mutation",
        ),
        (
            "services.xray_mutation_journal",
            "load_pending_xray_mutation",
            "recover_pending_xray_mutation",
        ),
        (
            "services.awg_mutation_journal",
            "load_pending_awg_mutation",
            "recover_pending_awg_mutation",
        ),
        (
            "services.naiveproxy_mutation_journal",
            "load_pending_naiveproxy_mutation",
            "recover_pending_naiveproxy_mutation",
        ),
    ],
)
def test_mutation_recovery_fails_closed_when_delete_journal_is_pending(
    monkeypatch,
    tmp_path,
    module_name,
    loader_name,
    recovery_name,
):
    import importlib

    import utils.client_operation_lock as lock_module
    from services import client_delete_journal, client_rename_journal

    monkeypatch.setattr(lock_module, "LOCK_FILE", tmp_path / "client.lock")
    monkeypatch.setattr(client_delete_journal, "has_pending_delete", lambda: True)
    monkeypatch.setattr(
        client_rename_journal,
        "has_pending_client_rename",
        lambda: False,
    )

    mutation_modules = (
        "services.hysteria_mutation_journal",
        "services.xray_mutation_journal",
        "services.awg_mutation_journal",
        "services.naiveproxy_mutation_journal",
    )
    for name in mutation_modules:
        module = importlib.import_module(name)
        if name != module_name:
            pending_names = {
                "services.hysteria_mutation_journal": (
                    "has_pending_hysteria_mutation"
                ),
                "services.xray_mutation_journal": "has_pending_xray_mutation",
                "services.awg_mutation_journal": "has_pending_awg_mutation",
                "services.naiveproxy_mutation_journal": (
                    "has_pending_naiveproxy_mutation"
                ),
            }
            pending_name = pending_names[name]
            monkeypatch.setattr(module, pending_name, lambda: False)

    target = importlib.import_module(module_name)
    monkeypatch.setattr(
        target,
        loader_name,
        lambda: {"phase": "prepared"},
    )

    with pytest.raises(RuntimeError, match="Одновременно обнаружены журналы"):
        getattr(target, recovery_name)()


@pytest.mark.parametrize(
    "recovery_name",
    [
        "recover_pending_client_delete",
        "recover_pending_client_rename",
    ],
)
def test_delete_and_rename_recovery_fail_closed_when_mutation_is_pending(
    monkeypatch,
    tmp_path,
    recovery_name,
):
    import utils.client_operation_lock as lock_module
    from services import (
        awg_mutation_journal,
        client_delete_journal,
        client_rename_journal,
        hysteria_mutation_journal,
        naiveproxy_mutation_journal,
        xray_mutation_journal,
    )

    monkeypatch.setattr(lock_module, "LOCK_FILE", tmp_path / "client.lock")
    monkeypatch.setattr(
        client_delete_journal,
        "load_pending_delete",
        lambda: {"operation_id": "delete"},
    )
    monkeypatch.setattr(
        client_rename_journal,
        "load_pending_client_rename",
        lambda: {"operation_id": "rename"},
    )
    monkeypatch.setattr(
        client_delete_journal,
        "has_pending_delete",
        lambda: False,
    )
    monkeypatch.setattr(
        client_rename_journal,
        "has_pending_client_rename",
        lambda: False,
    )

    monkeypatch.setattr(
        hysteria_mutation_journal,
        "has_pending_hysteria_mutation",
        lambda: True,
    )
    monkeypatch.setattr(
        xray_mutation_journal,
        "has_pending_xray_mutation",
        lambda: False,
    )
    monkeypatch.setattr(
        awg_mutation_journal,
        "has_pending_awg_mutation",
        lambda: False,
    )
    monkeypatch.setattr(
        naiveproxy_mutation_journal,
        "has_pending_naiveproxy_mutation",
        lambda: False,
    )

    target = (
        client_delete_journal
        if recovery_name == "recover_pending_client_delete"
        else client_rename_journal
    )
    with pytest.raises(RuntimeError, match="Hysteria 2"):
        getattr(target, recovery_name)()
