import stat

from services.native_mutation import NativeJournalPublicationError
from services import awg_mutation_journal as journal


def sample_config():
    return (
        "[Interface]\n"
        "PrivateKey = server-private-key\n"
        "Address = 10.66.66.1/24\n"
        "ListenPort = 58352\n"
    )


def sample_registry():
    return {
        "alice": {
            "privkey": "client-private",
            "pubkey": "PUB-ALICE",
            "ip": "10.66.66.8",
        }
    }


def setup_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(journal, "JOURNAL_PATH", tmp_path / "awg_mutation.json")
    monkeypatch.setattr(journal, "SNAPSHOT_DIR", tmp_path / "snapshots")


def test_prepare_writes_private_awg_snapshot_and_metadata_journal(
    tmp_path,
    monkeypatch,
):
    setup_paths(tmp_path, monkeypatch)
    record = journal.prepare_awg_mutation(
        "bob",
        "PUB-BOB",
        "10.66.66.10",
        sample_config(),
        sample_registry(),
    )

    snapshot_path = journal.SNAPSHOT_DIR / record["snapshot_file"]
    assert stat.S_IMODE(journal.JOURNAL_PATH.stat().st_mode) == 0o600
    assert stat.S_IMODE(snapshot_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(journal.SNAPSHOT_DIR.stat().st_mode) == 0o700
    assert journal.load_awg_snapshot(record) == {
        "config": sample_config(),
        "registry": sample_registry(),
    }
    assert journal.has_pending_awg_mutation()


def test_committed_awg_journal_is_safe_to_clear(tmp_path, monkeypatch):
    setup_paths(tmp_path, monkeypatch)
    record = journal.prepare_awg_mutation(
        "bob",
        "PUB-BOB",
        "10.66.66.10",
        sample_config(),
        sample_registry(),
    )

    journal.set_awg_mutation_phase(record["operation_id"], "committed")
    assert journal.has_pending_awg_mutation() is False
    journal.clear_pending_awg_mutation(record["operation_id"])
    assert journal.load_pending_awg_mutation() is None


def test_snapshot_is_removed_before_terminal_journal(tmp_path, monkeypatch):
    setup_paths(tmp_path, monkeypatch)
    record = journal.prepare_awg_mutation(
        "bob", "PUB-BOB", "10.66.66.10", sample_config(), sample_registry()
    )
    journal.set_awg_mutation_phase(record["operation_id"], "committed")
    snapshot_path = journal.SNAPSHOT_DIR / record["snapshot_file"]
    journal_path = journal.JOURNAL_PATH
    fsync_states = []
    original_fsync = journal.os.fsync

    def observe_fsync(fd):
        fsync_states.append((snapshot_path.exists(), journal_path.exists()))
        original_fsync(fd)

    monkeypatch.setattr(journal.os, "fsync", observe_fsync)
    journal.clear_pending_awg_mutation(record["operation_id"])

    assert fsync_states == [(False, True), (False, False)]


def test_recovery_restores_registry_config_and_removes_runtime_peer(
    tmp_path,
    monkeypatch,
):
    setup_paths(tmp_path, monkeypatch)
    original_config = sample_config()
    original_registry = sample_registry()
    record = journal.prepare_awg_mutation(
        "bob",
        "PUB-BOB",
        "10.66.66.10",
        original_config,
        original_registry,
    )
    state = {
        "config": (
            original_config
            + "\n# Name: bob\n[Peer]\nPublicKey = PUB-BOB\n"
            "AllowedIPs = 10.66.66.10/32\n"
        ),
        "registry": {
            **original_registry,
            "bob": {"privkey": "bob-private", "pubkey": "PUB-BOB", "ip": "10.66.66.10"},
        },
        "runtime_has_peer": True,
    }

    from data import storage
    from services.awg import config_manager

    monkeypatch.setattr(storage, "load_awg_registry", lambda: dict(state["registry"]))
    monkeypatch.setattr(
        storage,
        "save_awg_registry",
        lambda value: state.update(registry=dict(value)),
    )
    monkeypatch.setattr(config_manager, "load_awg_config", lambda: state["config"])
    monkeypatch.setattr(
        config_manager,
        "save_awg_config",
        lambda value: state.update(config=value),
    )
    monkeypatch.setattr(journal.shutil, "which", lambda _name: "/usr/bin/awg")

    def run(command, **_kwargs):
        class Result:
            returncode = 0
            stderr = ""

            def __init__(self, stdout=""):
                self.stdout = stdout

        if command == ["/usr/bin/awg", "show", "awg0"]:
            peer = (
                "peer: PUB-BOB\n"
                " allowed ips: 10.66.66.10/32\n"
                " transfer: 0 B received, 0 B sent\n"
                if state["runtime_has_peer"]
                else ""
            )
            return Result(
                "interface: awg0\n public key: SERVER\n"
                " listening port: 58352\n" + peer
            )
        if command == ["/usr/bin/awg", "set", "awg0", "peer", "PUB-BOB", "remove"]:
            state["runtime_has_peer"] = False
            return Result()
        raise AssertionError(f"Unexpected command: {command}")

    monkeypatch.setattr(journal.subprocess, "run", run)

    assert journal.recover_pending_awg_mutation() is True
    assert state["config"] == original_config
    assert state["registry"] == original_registry
    assert state["runtime_has_peer"] is False
    assert journal.load_pending_awg_mutation() is None
    assert not (journal.SNAPSHOT_DIR / record["snapshot_file"]).exists()


def test_recovery_keeps_awg_journal_when_runtime_peer_cannot_be_removed(
    tmp_path,
    monkeypatch,
):
    setup_paths(tmp_path, monkeypatch)
    record = journal.prepare_awg_mutation(
        "bob",
        "PUB-BOB",
        "10.66.66.10",
        sample_config(),
        sample_registry(),
    )
    from data import storage
    from services.awg import config_manager

    monkeypatch.setattr(storage, "load_awg_registry", sample_registry)
    monkeypatch.setattr(storage, "save_awg_registry", lambda _value: None)
    monkeypatch.setattr(config_manager, "load_awg_config", sample_config)
    monkeypatch.setattr(config_manager, "save_awg_config", lambda _value: None)
    monkeypatch.setattr(journal.shutil, "which", lambda _name: "/usr/bin/awg")

    def run(command, **_kwargs):
        class Result:
            returncode = 1 if command[1:3] == ["set", "awg0"] else 0
            stderr = "runtime remove failed"
            stdout = (
                "interface: awg0\n"
                " public key: SERVER\n"
                " listening port: 58352\n"
                "peer: PUB-BOB\n"
                " allowed ips: 10.66.66.10/32\n"
                " transfer: 0 B received, 0 B sent\n"
            )

        return Result()

    monkeypatch.setattr(journal.subprocess, "run", run)

    import pytest

    with pytest.raises(RuntimeError, match="runtime remove failed"):
        journal.recover_pending_awg_mutation()

    pending = journal.load_pending_awg_mutation()
    assert pending is not None
    assert pending["operation_id"] == record["operation_id"]
    assert pending["phase"] == "prepared"

def test_runtime_peer_rollback_removes_existing_peer(monkeypatch):
    commands = []
    monkeypatch.setattr(journal.shutil, "which", lambda _name: "/usr/bin/awg")
    monkeypatch.setattr(
        "services.awg.runtime._parse_show_output",
        lambda _output: {"PUB-BOB": object()},
    )

    def run(command, **_kwargs):
        commands.append(command)
        return type(
            "Result",
            (),
            {"returncode": 0, "stdout": "Peer: PUB-BOB", "stderr": ""},
        )()

    monkeypatch.setattr(journal.subprocess, "run", run)

    journal.remove_awg_runtime_peer("PUB-BOB")

    assert commands == [
        ["/usr/bin/awg", "show", "awg0"],
        ["/usr/bin/awg", "set", "awg0", "peer", "PUB-BOB", "remove"],
    ]


def test_runtime_peer_rollback_is_idempotent_when_peer_is_absent(monkeypatch):
    commands = []
    monkeypatch.setattr(journal.shutil, "which", lambda _name: "/usr/bin/awg")
    monkeypatch.setattr(
        "services.awg.runtime._parse_show_output",
        lambda _output: {},
    )
    monkeypatch.setattr(
        journal.subprocess,
        "run",
        lambda command, **_kwargs: (
            commands.append(command)
            or type("Result", (), {"returncode": 0, "stdout": "", "stderr": ""})()
        ),
    )

    journal.remove_awg_runtime_peer("PUB-BOB")

    assert commands == [["/usr/bin/awg", "show", "awg0"]]


def test_prepare_preserves_snapshot_if_journal_write_fails_after_publish(
    tmp_path, monkeypatch
):
    import pytest

    setup_paths(tmp_path, monkeypatch)
    original_write = journal.atomic_write

    def fail_after_journal_publish(path, content, *, mode=None):
        original_write(path, content, mode=mode)
        if path == journal.JOURNAL_PATH:
            raise OSError("directory fsync failed after journal replacement")

    monkeypatch.setattr(journal, "atomic_write", fail_after_journal_publish)

    with pytest.raises(NativeJournalPublicationError) as error:
        journal.prepare_awg_mutation(
            "bob", "PUB-BOB", "10.66.66.10", sample_config(), sample_registry()
        )

    assert error.value.operation_id
    pending = journal.load_pending_awg_mutation()
    assert pending is not None
    assert journal.load_awg_snapshot(pending) == {
        "config": sample_config(),
        "registry": sample_registry(),
    }

