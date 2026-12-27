"""Regression tests for the pytest host-side-effect guard."""

import subprocess

import pytest

from conftest import _is_host_mutation


@pytest.mark.parametrize(
    "command",
    [
        ["/usr/bin/systemctl", "restart", "awg-quick@awg0"],
        ["sudo", "systemctl", "stop", "xray"],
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
    ],
)
def test_host_mutations_are_recognized(command):
    assert _is_host_mutation(command)


@pytest.mark.parametrize(
    "command",
    [
        ["systemctl", "is-active", "awg-quick@awg0"],
        ["systemctl", "list-units"],
        ["ip", "route", "show", "default"],
        ["ip", "link", "show", "awg0"],
        ["awg", "show", "awg0"],
        ["wg", "show", "wg0"],
        ["awg", "genkey"],
    ],
)
def test_read_only_diagnostics_remain_allowed(command):
    assert not _is_host_mutation(command)


def test_absolute_systemctl_restart_is_blocked_before_execution():
    with pytest.raises(RuntimeError, match="Blocked host service/network mutation"):
        subprocess.run(
            ["/usr/bin/systemctl", "restart", "awg-quick@awg0"],
            check=False,
        )


def test_absolute_iptables_is_blocked_before_execution():
    with pytest.raises(RuntimeError, match="Blocked host service/network mutation"):
        subprocess.Popen(["/usr/sbin/iptables", "-F"])
