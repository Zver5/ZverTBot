"""Regression tests for the pytest host-side-effect guard."""

import subprocess

import pytest


@pytest.mark.parametrize(
    "command",
    [
        ["/usr/bin/systemctl", "restart", "awg-quick@awg0"],
        ["sudo", "systemctl", "stop", "xray"],
        ["sudo", "-n", "systemctl", "restart", "xray"],
        ["sudo", "-u", "root", "/usr/bin/systemctl", "restart", "xray"],
        ["env", "MODE=test", "sudo", "systemctl", "stop", "awg-quick@awg0"],
        ["bash", "-c", "/usr/bin/systemctl restart xray"],
        ["iptables", "-F"],
        ["/usr/sbin/iptables-restore"],
        ["nft", "flush", "ruleset"],
        ["ip", "route", "replace", "default", "via", "192.0.2.1"],
        ["ip", "link", "set", "awg0", "down"],
        ["awg-quick", "down", "awg0"],
        ["wg-quick", "down", "wg0"],
        ["apt-get", "clean"],
        ["journalctl", "--vacuum-size=50M"],
        ["netplan", "apply"],
        ["nmcli", "connection", "down", "awg0"],
        ["sysctl", "-w", "net.ipv4.ip_forward=0"],
        ["pkill", "-f", "xray"],
    ],
)
def test_host_mutations_are_blocked_before_execution(command):
    with pytest.raises(RuntimeError, match="Blocked host service/network mutation"):
        subprocess.run(command, check=False)


def test_mutation_inside_compound_shell_command_is_blocked():
    with pytest.raises(RuntimeError, match="Blocked host service/network mutation"):
        subprocess.run(
            "echo harmless; /usr/bin/systemctl restart xray",
            shell=True,
            check=False,
        )


def test_absolute_iptables_is_blocked_before_execution():
    with pytest.raises(RuntimeError, match="Blocked host service/network mutation"):
        subprocess.Popen(["/usr/sbin/iptables", "-F"])
