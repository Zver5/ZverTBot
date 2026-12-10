"""Persistent, ownership-aware UDP firewall rule for Hysteria 2."""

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

MANAGED_RULE_COMMENT = "ZverTBot-Hysteria"


def _valid_port(port: int) -> None:
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError(f"Invalid UDP port: {port!r}")


def _rule_line(port: int, protocol: str = "udp") -> str:
    module = "udp" if protocol == "udp" else "tcp"
    return (
        f"-A INPUT -p {protocol} -m {module} --dport {port} "
        f"-m comment --comment {MANAGED_RULE_COMMENT} -j ACCEPT"
    )


def _active_rule_exists(port: int, protocol: str = "udp") -> bool:
    module = "udp" if protocol == "udp" else "tcp"
    result = subprocess.run(
        [
            "iptables",
            "-C",
            "INPUT",
            "-p",
            protocol,
            "-m",
            module,
            "--dport",
            str(port),
            "-m",
            "comment",
            "--comment",
            MANAGED_RULE_COMMENT,
            "-j",
            "ACCEPT",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    if result.returncode not in (0, 1):
        raise RuntimeError(
            f"Cannot inspect Hysteria UDP/{port} firewall rule: {result.stderr.strip()}"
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


def _add_active_rule(port: int, protocol: str = "udp") -> None:
    module = "udp" if protocol == "udp" else "tcp"
    _run(
        "iptables",
        "-I",
        "INPUT",
        "1",
        "-p",
        protocol,
        "-m",
        module,
        "--dport",
        str(port),
        "-m",
        "comment",
        "--comment",
        MANAGED_RULE_COMMENT,
        "-j",
        "ACCEPT",
    )


def _delete_active_rule(port: int, protocol: str = "udp") -> None:
    module = "udp" if protocol == "udp" else "tcp"
    _run(
        "iptables",
        "-D",
        "INPUT",
        "-p",
        protocol,
        "-m",
        module,
        "--dport",
        str(port),
        "-m",
        "comment",
        "--comment",
        MANAGED_RULE_COMMENT,
        "-j",
        "ACCEPT",
    )


@dataclass
class HysteriaFirewallTransaction:
    old_port: int | None
    new_port: int
    rules_path: Path
    original_content: str
    expected_content: str
    added_active: bool = False
    added_acme_active: bool = False
    removed_active: bool = False
    finished: bool = False

    def commit(self) -> None:
        if self.finished:
            return
        current = self.rules_path.read_text(encoding="utf-8")
        if current != self.expected_content:
            raise RuntimeError(
                "Persistent firewall changed during Hysteria port transaction"
            )
        if self.old_port is not None and self.old_port != self.new_port:
            if _active_rule_exists(self.old_port, "udp"):
                _delete_active_rule(self.old_port, "udp")
                self.removed_active = True
            updated = (
                "\n".join(
                    line
                    for line in current.splitlines()
                    if line.strip() != _rule_line(self.old_port)
                )
                + "\n"
            )
            if updated != current:
                atomic_write(self.rules_path, updated)
            self.expected_content = updated
        self.finished = True

    def rollback(self) -> None:
        if self.finished:
            return
        errors: list[str] = []
        try:
            if self.added_active and _active_rule_exists(self.new_port, "udp"):
                _delete_active_rule(self.new_port, "udp")
        except Exception as exc:
            errors.append(f"new UDP rule rollback: {exc}")
        try:
            if self.added_acme_active and _active_rule_exists(80, "tcp"):
                _delete_active_rule(80, "tcp")
        except Exception as exc:
            errors.append(f"ACME TCP/80 rule rollback: {exc}")
        try:
            if (
                self.removed_active
                and self.old_port is not None
                and not _active_rule_exists(self.old_port, "udp")
            ):
                _add_active_rule(self.old_port, "udp")
        except Exception as exc:
            errors.append(f"old UDP rule restoration: {exc}")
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


def prepare_hysteria_port(
    old_port: int | None,
    new_port: int,
    rules_path: Path | None = None,
) -> HysteriaFirewallTransaction:
    _valid_port(new_port)
    if old_port is not None:
        _valid_port(old_port)
    path = rules_path or IPTABLES_RULES
    original = _load_persistent_rules(path)
    if not any(line.strip() == "*filter" for line in original.splitlines()):
        raise RuntimeError("Persistent iptables file has no filter table")
    ssh_ports = _ssh_ports()
    _validate_ssh_access(original, ssh_ports)

    transaction = HysteriaFirewallTransaction(
        old_port=old_port,
        new_port=new_port,
        rules_path=path,
        original_content=original,
        expected_content=original,
    )
    try:
        required_rules = ((new_port, "udp"), (80, "tcp"))
        for port, protocol in required_rules:
            rule = _rule_line(port, protocol)
            persistent = any(
                line.strip() == rule
                for line in transaction.expected_content.splitlines()
            )
            if not _active_rule_exists(port, protocol):
                _add_active_rule(port, protocol)
                if protocol == "udp":
                    transaction.added_active = True
                else:
                    transaction.added_acme_active = True
            if not persistent:
                updated_lines = _insert_after_ssh_rules(
                    transaction.expected_content.splitlines(), ssh_ports, rule
                )
                updated = "\n".join(updated_lines) + "\n"
                atomic_write(path, updated)
                transaction.expected_content = updated
        return transaction
    except Exception:
        transaction.rollback()
        raise


def remove_hysteria_port(port: int, rules_path: Path | None = None) -> None:
    _valid_port(port)
    path = rules_path or IPTABLES_RULES
    _load_persistent_rules(path)
    current = path.read_text(encoding="utf-8")
    if _active_rule_exists(port, "udp"):
        _delete_active_rule(port, "udp")
    if _active_rule_exists(80, "tcp"):
        _delete_active_rule(80, "tcp")
    managed = {_rule_line(port, "udp"), _rule_line(80, "tcp")}
    updated = (
        "\n".join(line for line in current.splitlines() if line.strip() not in managed)
        + "\n"
    )
    if updated != current:
        atomic_write(path, updated)
