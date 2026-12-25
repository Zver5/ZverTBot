"""Ownership-aware transactional TCP firewall rules for NaiveProxy."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

from services.xray.firewall import (
    IPTABLES_RULES,
    _insert_after_ssh_rules,
    _load_persistent_rules,
    _ssh_ports,
    _validate_ssh_access,
)
from utils.atomic import atomic_write

MANAGED_RULE_COMMENT = "ZverTBot-NaiveProxy"


def _valid_port(port: int) -> None:
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError(f"Invalid TCP port: {port!r}")


def _rule_line(port: int) -> str:
    return (
        f"-A INPUT -p tcp -m tcp --dport {port} "
        f"-m comment --comment {MANAGED_RULE_COMMENT} -j ACCEPT"
    )


def _active_rule_exists(port: int) -> bool:
    result = subprocess.run(
        [
            "iptables", "-C", "INPUT", "-p", "tcp", "-m", "tcp",
            "--dport", str(port), "-m", "comment", "--comment",
            MANAGED_RULE_COMMENT, "-j", "ACCEPT",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    if result.returncode not in (0, 1):
        raise RuntimeError(
            f"Cannot inspect NaiveProxy TCP/{port} firewall rule: "
            f"{result.stderr.strip()}"
        )
    return result.returncode == 0


def _run(*args: str) -> None:
    result = subprocess.run(
        args, capture_output=True, text=True, check=False, timeout=10
    )
    if result.returncode:
        raise RuntimeError(
            result.stderr.strip() or result.stdout.strip() or "iptables failed"
        )


def _add_active_rule(port: int) -> None:
    _run(
        "iptables", "-I", "INPUT", "1", "-p", "tcp", "-m", "tcp",
        "--dport", str(port), "-m", "comment", "--comment",
        MANAGED_RULE_COMMENT, "-j", "ACCEPT",
    )


def _delete_active_rule(port: int) -> None:
    _run(
        "iptables", "-D", "INPUT", "-p", "tcp", "-m", "tcp",
        "--dport", str(port), "-m", "comment", "--comment",
        MANAGED_RULE_COMMENT, "-j", "ACCEPT",
    )


@dataclass
class NaiveProxyFirewallTransaction:
    old_port: int | None
    new_port: int
    rules_path: Path
    original_content: str
    expected_content: str
    added_active: bool = False
    removed_old_active: bool = False
    finished: bool = False

    def commit(self) -> None:
        if self.finished:
            return
        current = self.rules_path.read_text(encoding="utf-8")
        if current != self.expected_content:
            raise RuntimeError(
                "Persistent firewall changed during NaiveProxy port transaction"
            )
        if self.old_port is not None and self.old_port != self.new_port:
            if _active_rule_exists(self.old_port):
                _delete_active_rule(self.old_port)
                self.removed_old_active = True
            updated = "\n".join(
                line for line in current.splitlines()
                if line.strip() != _rule_line(self.old_port)
            ) + "\n"
            if updated != current:
                atomic_write(self.rules_path, updated)
            self.expected_content = updated
        self.finished = True

    def rollback(self) -> None:
        if self.finished:
            return
        errors = []
        try:
            if self.added_active and _active_rule_exists(self.new_port):
                _delete_active_rule(self.new_port)
        except Exception as exc:
            errors.append(f"new TCP rule rollback: {exc}")
        try:
            if (
                self.removed_old_active
                and self.old_port is not None
                and not _active_rule_exists(self.old_port)
            ):
                _add_active_rule(self.old_port)
        except Exception as exc:
            errors.append(f"old TCP rule restoration: {exc}")
        try:
            current = self.rules_path.read_text(encoding="utf-8")
            if current != self.expected_content:
                raise RuntimeError(
                    "Persistent firewall changed externally; refusing rollback"
                )
            if current != self.original_content:
                atomic_write(self.rules_path, self.original_content)
        except Exception as exc:
            errors.append(f"persistent rules restoration: {exc}")
        if errors:
            raise RuntimeError("; ".join(errors))
        self.finished = True


def prepare_naiveproxy_port(
    old_port: int | None,
    new_port: int,
    rules_path: Path | None = None,
) -> NaiveProxyFirewallTransaction:
    _valid_port(new_port)
    if old_port is not None:
        _valid_port(old_port)
    path = rules_path or IPTABLES_RULES
    original = _load_persistent_rules(path)
    ssh_ports = _ssh_ports()
    if new_port in ssh_ports or old_port in ssh_ports:
        raise ValueError("NaiveProxy TCP port conflicts with an SSH port")
    _validate_ssh_access(original, ssh_ports)

    if old_port is not None and old_port != new_port:
        if not _active_rule_exists(old_port):
            raise RuntimeError(
                f"Active firewall has no managed NaiveProxy TCP/{old_port} rule"
            )
        if not any(
            line.strip() == _rule_line(old_port)
            for line in original.splitlines()
        ):
            raise RuntimeError(
                f"Persistent firewall has no managed NaiveProxy TCP/{old_port} rule"
            )

    new_active = _active_rule_exists(new_port)
    transaction = NaiveProxyFirewallTransaction(
        old_port=old_port,
        new_port=new_port,
        rules_path=path,
        original_content=original,
        expected_content=original,
    )
    try:
        if not new_active:
            _add_active_rule(new_port)
            transaction.added_active = True
        if not any(
            line.strip() == _rule_line(new_port)
            for line in transaction.expected_content.splitlines()
        ):
            updated = "\n".join(
                _insert_after_ssh_rules(
                    transaction.expected_content.splitlines(),
                    ssh_ports,
                    _rule_line(new_port),
                )
            ) + "\n"
            atomic_write(path, updated)
            transaction.expected_content = updated
        return transaction
    except Exception as original_error:
        try:
            transaction.rollback()
        except Exception as rollback_error:
            raise RuntimeError(
                f"{original_error}; firewall rollback failed: {rollback_error}"
            ) from original_error
        raise


def remove_naiveproxy_port(port: int, rules_path: Path | None = None) -> None:
    _valid_port(port)
    path = rules_path or IPTABLES_RULES
    current = _load_persistent_rules(path)
    if _active_rule_exists(port):
        _delete_active_rule(port)
    updated = "\n".join(
        line for line in current.splitlines() if line.strip() != _rule_line(port)
    ) + "\n"
    if updated != current:
        atomic_write(path, updated)
