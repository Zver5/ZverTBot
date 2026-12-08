"""Transactional management of the Xray VLESS TCP firewall rule."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

from utils.atomic import atomic_write

IPTABLES_RULES = Path("/etc/iptables/rules.v4")


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        args,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    if result.returncode:
        raise RuntimeError(
            f"Command {' '.join(args)} failed: "
            f"{result.stderr.strip() or result.stdout.strip()}"
        )
    return result


def _valid_port(port: int) -> None:
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError(f"Invalid TCP port: {port!r}")


def _ssh_ports() -> set[int]:
    result = subprocess.run(
        ["sshd", "-T"],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    if result.returncode:
        raise RuntimeError(f"Cannot determine SSH ports: {result.stderr.strip()}")

    ports = {
        int(line.split()[1])
        for line in result.stdout.splitlines()
        if line.startswith("port ") and len(line.split()) == 2
    }
    if not ports or any(not 1 <= port <= 65535 for port in ports):
        raise RuntimeError("No valid SSH listening ports found in sshd configuration")
    return ports


def _active_input_policy() -> str:
    result = subprocess.run(
        ["iptables", "-S", "INPUT"],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    if result.returncode:
        raise RuntimeError(
            f"Cannot determine active INPUT policy: {result.stderr.strip()}"
        )

    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[:2] == ["-P", "INPUT"]:
            return parts[2].upper()

    raise RuntimeError("Cannot determine active INPUT policy")


def _persistent_input_policy(content: str) -> str:
    for line in content.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] == ":INPUT":
            return parts[1].upper()

    raise RuntimeError("Persistent firewall has no INPUT chain")


def _iptables_save() -> str:
    tables = ("filter", "nat", "mangle", "raw", "security")
    snapshots = []

    for table in tables:
        output = _run("iptables-save", "-t", table).stdout
        lines = output.splitlines()
        if not output.strip():
            raise RuntimeError(
                f"iptables-save returned an empty {table} table snapshot"
            )
        if not any(line.strip() == f"*{table}" for line in lines):
            raise RuntimeError(f"iptables-save snapshot has no {table} table")
        if not any(line.strip() == "COMMIT" for line in lines):
            raise RuntimeError(
                f"iptables-save snapshot has no COMMIT for {table} table"
            )
        snapshots.append(output.rstrip())

    return "\n".join(snapshots) + "\n"


def _load_persistent_rules(path: Path) -> str:
    content = path.read_text(encoding="utf-8")

    if content.strip():
        return content

    snapshot = _iptables_save()
    if not snapshot.strip():
        raise RuntimeError("iptables-save returned an empty firewall snapshot")

    lines = snapshot.splitlines()
    if not any(line.strip() == "*filter" for line in lines):
        raise RuntimeError("Active iptables snapshot has no filter table")

    if not any(line.startswith(":INPUT ") for line in lines):
        raise RuntimeError("Active iptables snapshot has no INPUT chain")

    if not snapshot.endswith("\n"):
        snapshot += "\n"

    # Сохраняем полный активный снимок, включая NAT и сторонние правила.
    atomic_write(path, snapshot)
    return snapshot


def _validate_ssh_access(content: str, ssh_ports: set[int]) -> None:
    active_policy = _active_input_policy()
    persistent_policy = _persistent_input_policy(content)

    if active_policy != "ACCEPT":
        for ssh_port in ssh_ports:
            if not _active_rule_exists(ssh_port):
                raise RuntimeError(f"Active firewall has no SSH TCP/{ssh_port} rule")

    if persistent_policy != "ACCEPT":
        for ssh_port in ssh_ports:
            if not _has_persistent_rule(content, ssh_port):
                raise RuntimeError(
                    f"Persistent firewall has no SSH TCP/{ssh_port} rule"
                )


def _insert_after_ssh_rules(
    lines: list[str],
    ssh_ports: set[int],
    rule_line: str,
) -> list[str]:
    ssh_indices = [
        index
        for index, line in enumerate(lines)
        if any(line.strip() == _rule_line(port) for port in ssh_ports)
    ]

    if ssh_indices:
        insert_at = max(ssh_indices) + 1
    else:
        input_indices = [
            index for index, line in enumerate(lines) if line.startswith(":INPUT ")
        ]
        if not input_indices:
            raise RuntimeError("Persistent firewall has no INPUT chain")
        insert_at = input_indices[0] + 1

    lines.insert(insert_at, rule_line)
    return lines


def _active_rule_exists(port: int) -> bool:
    result = subprocess.run(
        [
            "iptables",
            "-C",
            "INPUT",
            "-p",
            "tcp",
            "-m",
            "tcp",
            "--dport",
            str(port),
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
            f"Cannot inspect iptables rule for TCP/{port}: {result.stderr.strip()}"
        )
    return result.returncode == 0


def _rule_line(port: int) -> str:
    return f"-A INPUT -p tcp -m tcp --dport {port} -j ACCEPT"


def _has_persistent_rule(content: str, port: int) -> bool:
    return any(line.strip() == _rule_line(port) for line in content.splitlines())


def _replace_persistent_rule(
    content: str,
    old_port: int | None,
    new_port: int,
    ssh_ports: set[int],
) -> str:
    lines = content.splitlines()
    if not any(line.strip() == "*filter" for line in lines):
        raise RuntimeError("Persistent iptables file has no filter table")

    if _persistent_input_policy(content) != "ACCEPT":
        for ssh_port in ssh_ports:
            if not _has_persistent_rule(content, ssh_port):
                raise RuntimeError(
                    f"Persistent firewall has no SSH TCP/{ssh_port} rule"
                )

    if old_port is not None and old_port != new_port:
        if not _has_persistent_rule(content, old_port):
            raise RuntimeError(f"Persistent firewall has no Xray TCP/{old_port} rule")

    if not _has_persistent_rule("\n".join(lines), new_port):
        lines = _insert_after_ssh_rules(lines, ssh_ports, _rule_line(new_port))

    return "\n".join(lines) + "\n"


@dataclass
class XrayFirewallTransaction:
    old_port: int | None
    new_port: int
    rules_path: Path
    original_content: str
    old_was_active: bool
    new_was_active: bool
    expected_content: str | None = None
    finished: bool = False

    def commit(self) -> None:
        if self.finished:
            return

        if self.old_port is not None and self.old_port != self.new_port:
            content = self.rules_path.read_text(encoding="utf-8")
            if content != self.expected_content:
                raise RuntimeError(
                    "Persistent firewall rules changed during Xray port transaction"
                )
            if self.old_was_active:
                _run(
                    "iptables",
                    "-D",
                    "INPUT",
                    "-p",
                    "tcp",
                    "-m",
                    "tcp",
                    "--dport",
                    str(self.old_port),
                    "-j",
                    "ACCEPT",
                )

            lines = [
                line
                for line in content.splitlines()
                if line.strip() != _rule_line(self.old_port)
            ]
            updated_content = "\n".join(lines) + "\n"
            atomic_write(self.rules_path, updated_content)
            self.expected_content = updated_content

        self.finished = True

    def rollback(self) -> None:
        if self.finished:
            return

        errors: list[str] = []

        try:
            if not self.new_was_active and _active_rule_exists(self.new_port):
                _run(
                    "iptables",
                    "-D",
                    "INPUT",
                    "-p",
                    "tcp",
                    "-m",
                    "tcp",
                    "--dport",
                    str(self.new_port),
                    "-j",
                    "ACCEPT",
                )
        except Exception as exc:
            errors.append(f"new rule rollback: {exc}")

        try:
            if self.old_port is not None and self.old_was_active:
                if not _active_rule_exists(self.old_port):
                    _run(
                        "iptables",
                        "-I",
                        "INPUT",
                        "1",
                        "-p",
                        "tcp",
                        "-m",
                        "tcp",
                        "--dport",
                        str(self.old_port),
                        "-j",
                        "ACCEPT",
                    )
        except Exception as exc:
            errors.append(f"old rule restoration: {exc}")

        try:
            current_content = self.rules_path.read_text(encoding="utf-8")
            if current_content != self.expected_content:
                raise RuntimeError(
                    "Persistent firewall rules changed externally; "
                    "refusing to overwrite them during rollback"
                )
            if current_content != self.original_content:
                atomic_write(self.rules_path, self.original_content)
        except Exception as exc:
            errors.append(f"persistent rules restoration: {exc}")

        if errors:
            raise RuntimeError("; ".join(errors))

        self.finished = True


def prepare_xray_port_change(
    old_port: int | None,
    new_port: int,
    rules_path: Path | None = None,
) -> XrayFirewallTransaction:
    _valid_port(new_port)
    if old_port is not None:
        _valid_port(old_port)

    path = rules_path or IPTABLES_RULES
    original_content = _load_persistent_rules(path)

    ssh_ports = _ssh_ports()
    if new_port in ssh_ports:
        raise ValueError(f"VLESS TCP/{new_port} conflicts with an SSH port")
    if old_port in ssh_ports:
        raise ValueError(f"Existing VLESS TCP/{old_port} conflicts with an SSH port")
    _validate_ssh_access(original_content, ssh_ports)

    old_active = False
    if old_port is not None and old_port != new_port:
        old_active = _active_rule_exists(old_port)
        if not old_active:
            raise RuntimeError(f"Active firewall has no Xray TCP/{old_port} rule")
        if not _has_persistent_rule(original_content, old_port):
            raise RuntimeError(f"Persistent firewall has no Xray TCP/{old_port} rule")

    new_active = _active_rule_exists(new_port)
    transaction = XrayFirewallTransaction(
        old_port=old_port,
        new_port=new_port,
        rules_path=path,
        original_content=original_content,
        old_was_active=old_active,
        new_was_active=new_active,
        expected_content=original_content,
    )

    try:
        if not new_active:
            _run(
                "iptables",
                "-I",
                "INPUT",
                "1",
                "-p",
                "tcp",
                "-m",
                "tcp",
                "--dport",
                str(new_port),
                "-j",
                "ACCEPT",
            )

        updated = _replace_persistent_rule(
            original_content, old_port, new_port, ssh_ports
        )
        if updated != original_content:
            atomic_write(path, updated)
            transaction.expected_content = updated

        return transaction
    except Exception as exc:
        try:
            transaction.rollback()
        except Exception as rollback_exc:
            raise RuntimeError(
                f"{exc}; firewall rollback failed: {rollback_exc}"
            ) from exc
        raise


MANAGED_RULE_COMMENT = "ZverTBot-Xray"


def _managed_rule_line(port: int) -> str:
    return (
        f"-A INPUT -p tcp -m tcp --dport {port} "
        f"-m comment --comment {MANAGED_RULE_COMMENT} -j ACCEPT"
    )


def _has_managed_persistent_rule(content: str, port: int) -> bool:
    return any(
        line.strip() == _managed_rule_line(port) for line in content.splitlines()
    )


def _managed_active_rule_exists(port: int) -> bool:
    args = [
        "iptables",
        "-C",
        "INPUT",
        "-p",
        "tcp",
        "-m",
        "tcp",
        "--dport",
        str(port),
        "-m",
        "comment",
        "--comment",
        MANAGED_RULE_COMMENT,
        "-j",
        "ACCEPT",
    ]
    result = subprocess.run(
        args, capture_output=True, text=True, check=False, timeout=10
    )
    if result.returncode not in (0, 1):
        raise RuntimeError(
            f"Cannot inspect managed Xray firewall rule for TCP/{port}: "
            f"{result.stderr.strip()}"
        )
    return result.returncode == 0


def _add_managed_active_rule(port: int) -> None:
    _run(
        "iptables",
        "-I",
        "INPUT",
        "1",
        "-p",
        "tcp",
        "-m",
        "tcp",
        "--dport",
        str(port),
        "-m",
        "comment",
        "--comment",
        MANAGED_RULE_COMMENT,
        "-j",
        "ACCEPT",
    )


def _delete_managed_active_rule(port: int) -> None:
    _run(
        "iptables",
        "-D",
        "INPUT",
        "-p",
        "tcp",
        "-m",
        "tcp",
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
class XrayFirewallPortSetTransaction:
    """Транзакция правил для набора VLESS inbound с контролем ownership."""

    old_ports: set[int]
    new_ports: set[int]
    rules_path: Path
    original_content: str
    expected_content: str
    added_active_ports: set[int]
    removed_active_ports: set[int]
    finished: bool = False

    def commit(self) -> None:
        if self.finished:
            return

        current = self.rules_path.read_text(encoding="utf-8")
        if current != self.expected_content:
            raise RuntimeError(
                "Persistent firewall rules changed during Xray port transaction"
            )

        removed_ports = self.old_ports - self.new_ports
        for port in sorted(removed_ports):
            if _managed_active_rule_exists(port):
                _delete_managed_active_rule(port)
                self.removed_active_ports.add(port)

        lines = [
            line
            for line in current.splitlines()
            if not any(
                line.strip() == _managed_rule_line(port) for port in removed_ports
            )
        ]
        updated = "\n".join(lines) + "\n"
        if updated != current:
            atomic_write(self.rules_path, updated)
        self.expected_content = updated
        self.finished = True

    def rollback(self) -> None:
        if self.finished:
            return

        errors: list[str] = []
        for port in sorted(self.added_active_ports):
            try:
                if _managed_active_rule_exists(port):
                    _delete_managed_active_rule(port)
            except Exception as exc:
                errors.append(f"new TCP/{port} rule rollback: {exc}")

        for port in sorted(self.removed_active_ports):
            try:
                if not _managed_active_rule_exists(port):
                    _add_managed_active_rule(port)
            except Exception as exc:
                errors.append(f"old TCP/{port} rule restoration: {exc}")

        try:
            current = self.rules_path.read_text(encoding="utf-8")
            if current != self.expected_content:
                raise RuntimeError(
                    "Persistent firewall rules changed externally; "
                    "refusing to overwrite them during rollback"
                )
            if current != self.original_content:
                atomic_write(self.rules_path, self.original_content)
        except Exception as exc:
            errors.append(f"persistent rules restoration: {exc}")

        if errors:
            raise RuntimeError("; ".join(errors))
        self.finished = True


def prepare_xray_ports_change(
    old_ports: set[int] | list[int] | tuple[int, ...],
    new_ports: set[int] | list[int] | tuple[int, ...],
    rules_path: Path | None = None,
) -> XrayFirewallPortSetTransaction:
    """Обеспечивает доступ для новых inbound и удаляет только свои старые правила.

    Существующие правила без маркера ZverTBot-Xray считаются сторонними или
    legacy-правилами и никогда не удаляются этой транзакцией: iptables-save не
    содержит достоверного владельца таких правил.
    """
    old_set = set(old_ports)
    new_set = set(new_ports)
    if not new_set:
        raise ValueError("Xray config must contain at least one VLESS inbound")
    for port in old_set | new_set:
        _valid_port(port)

    path = rules_path or IPTABLES_RULES
    original_content = _load_persistent_rules(path)
    lines = original_content.splitlines()
    if not any(line.strip() == "*filter" for line in lines):
        raise RuntimeError("Persistent iptables file has no filter table")

    ssh_ports = _ssh_ports()
    if old_set & ssh_ports or new_set & ssh_ports:
        conflicts = sorted((old_set | new_set) & ssh_ports)
        raise ValueError(f"VLESS TCP port conflicts with SSH port(s): {conflicts}")

    _validate_ssh_access(original_content, ssh_ports)

    transaction = XrayFirewallPortSetTransaction(
        old_ports=old_set,
        new_ports=new_set,
        rules_path=path,
        original_content=original_content,
        expected_content=original_content,
        added_active_ports=set(),
        removed_active_ports=set(),
    )

    try:
        for port in sorted(new_set):
            active_exists = _active_rule_exists(port) or _managed_active_rule_exists(
                port
            )
            persistent_exists = _has_persistent_rule(
                original_content, port
            ) or _has_managed_persistent_rule(original_content, port)

            if not active_exists:
                _add_managed_active_rule(port)
                transaction.added_active_ports.add(port)

            if not persistent_exists:
                lines = transaction.expected_content.splitlines()
                lines = _insert_after_ssh_rules(
                    lines, ssh_ports, _managed_rule_line(port)
                )
                updated = "\n".join(lines) + "\n"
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
