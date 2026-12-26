import subprocess

import pytest

from services.xray import firewall


def make_rules():
    return (
        "*filter\n"
        ":INPUT DROP [0:0]\n"
        "-A INPUT -i lo -j ACCEPT\n"
        "-A INPUT -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT\n"
        "-A INPUT -p tcp -m tcp --dport 22 -j ACCEPT\n"
        "-A INPUT -p tcp -m tcp --dport 2096 -j ACCEPT\n"
        "-A INPUT -p udp -m udp --dport 58352 -j ACCEPT\n"
        "COMMIT\n"
    )


def mock_firewall(monkeypatch, active):
    managed_active = set()

    def run(*args):
        port = int(args[args.index("--dport") + 1])
        if args[1] == "-I":
            active.add(port)
            if firewall.MANAGED_RULE_COMMENT in args:
                managed_active.add(port)
        elif args[1] == "-D":
            active.discard(port)
            managed_active.discard(port)
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(firewall, "_active_rule_exists", lambda port: port in active)
    monkeypatch.setattr(
        firewall, "_managed_active_rule_exists", lambda port: port in managed_active
    )
    monkeypatch.setattr(firewall, "_ssh_ports", lambda: {22})
    monkeypatch.setattr(firewall, "_active_input_policy", lambda: "DROP")
    monkeypatch.setattr(firewall, "_run", run)


def test_port_change_commit(tmp_path, monkeypatch):
    path = tmp_path / "rules.v4"
    original = make_rules()
    path.write_text(original)
    active = {22, 2096}
    mock_firewall(monkeypatch, active)

    transaction = firewall.prepare_xray_port_change(2096, 2097, path)

    assert active == {22, 2096, 2097}
    assert "--dport 2096" in path.read_text()
    assert "--dport 2097" in path.read_text()

    transaction.commit()

    assert active == {22, 2097}
    assert "--dport 2096" not in path.read_text()
    assert "--dport 2097" in path.read_text()


def test_port_change_rollback(tmp_path, monkeypatch):
    path = tmp_path / "rules.v4"
    original = make_rules()
    path.write_text(original)
    active = {22, 2096}
    mock_firewall(monkeypatch, active)

    transaction = firewall.prepare_xray_port_change(2096, 2097, path)
    transaction.rollback()

    assert active == {22, 2096}
    assert path.read_text() == original


def test_missing_ssh_rule_refuses_change(tmp_path, monkeypatch):
    path = tmp_path / "rules.v4"
    original = make_rules()
    path.write_text(original)
    active = {2096}
    mock_firewall(monkeypatch, active)

    with pytest.raises(RuntimeError, match="SSH"):
        firewall.prepare_xray_port_change(2096, 2097, path)

    assert active == {2096}
    assert path.read_text() == original


def test_missing_old_rule_refuses_change(tmp_path, monkeypatch):
    path = tmp_path / "rules.v4"
    original = make_rules()
    path.write_text(original)
    active = {22}
    mock_firewall(monkeypatch, active)

    with pytest.raises(RuntimeError, match="2096"):
        firewall.prepare_xray_port_change(2096, 2097, path)

    assert active == {22}
    assert path.read_text() == original


def test_arbitrary_vless_ports(tmp_path, monkeypatch):
    path = tmp_path / "rules.v4"
    original = make_rules().replace("2096", "45678")
    path.write_text(original)
    active = {22, 45678}
    mock_firewall(monkeypatch, active)

    transaction = firewall.prepare_xray_port_change(45678, 54321, path)

    assert active == {22, 45678, 54321}
    assert "--dport 54321" in path.read_text()
    assert "--dport 45678" in path.read_text()

    transaction.commit()

    assert active == {22, 54321}
    assert "--dport 45678" not in path.read_text()
    assert "--dport 54321" in path.read_text()


def test_same_port_keeps_existing_rule(tmp_path, monkeypatch):
    path = tmp_path / "rules.v4"
    original = make_rules()
    path.write_text(original)
    active = {22, 2096}
    mock_firewall(monkeypatch, active)

    transaction = firewall.prepare_xray_port_change(2096, 2096, path)
    transaction.commit()

    assert active == {22, 2096}
    assert path.read_text() == original


def test_port_change_preserves_nat_table(tmp_path, monkeypatch):
    path = tmp_path / "rules.v4"
    nat = (
        "*nat\n"
        ":PREROUTING ACCEPT [0:0]\n"
        ":INPUT ACCEPT [0:0]\n"
        ":OUTPUT ACCEPT [0:0]\n"
        ":POSTROUTING ACCEPT [0:0]\n"
        "-A POSTROUTING -s 10.66.66.0/24 -o ens3 -j MASQUERADE\n"
        "COMMIT\n"
    )
    original = make_rules() + nat
    path.write_text(original)
    active = {22, 2096}
    mock_firewall(monkeypatch, active)

    transaction = firewall.prepare_xray_port_change(2096, 2097, path)
    transaction.commit()

    content = path.read_text()
    assert content.split("*nat", 1)[1].rstrip("\n") == nat.split("*nat", 1)[1].rstrip(
        "\n"
    )
    assert "-A INPUT -p tcp -m tcp --dport 2097 -j ACCEPT" in content
    assert "-A INPUT -p tcp -m tcp --dport 2096 -j ACCEPT" not in content


def test_commit_failure_can_be_rolled_back(tmp_path, monkeypatch):
    path = tmp_path / "rules.v4"
    original = make_rules()
    path.write_text(original)
    active = {22, 2096}
    mock_firewall(monkeypatch, active)

    transaction = firewall.prepare_xray_port_change(2096, 2097, path)
    real_write = firewall.atomic_write
    calls = 0

    def fail_once(target, content):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError("simulated persistent write failure")
        real_write(target, content)

    monkeypatch.setattr(firewall, "atomic_write", fail_once)

    with pytest.raises(OSError, match="simulated"):
        transaction.commit()

    transaction.rollback()

    assert active == {22, 2096}
    assert path.read_text() == original
    assert transaction.finished is True


def test_rollback_keeps_preexisting_new_port_rule(tmp_path, monkeypatch):
    path = tmp_path / "rules.v4"
    original = make_rules() + "-A INPUT -p tcp -m tcp --dport 2097 -j ACCEPT\n"
    path.write_text(original)
    active = {22, 2096, 2097}
    mock_firewall(monkeypatch, active)

    transaction = firewall.prepare_xray_port_change(2096, 2097, path)
    transaction.rollback()

    assert active == {22, 2096, 2097}
    assert path.read_text() == original


@pytest.mark.parametrize(("old_port", "new_port"), [(22, 2097), (2096, 22)])
def test_ssh_port_conflict_refuses_change(tmp_path, monkeypatch, old_port, new_port):
    path = tmp_path / "rules.v4"
    original = make_rules()
    path.write_text(original)
    active = {22, 2096}
    mock_firewall(monkeypatch, active)

    with pytest.raises(ValueError, match="conflicts with an SSH port"):
        firewall.prepare_xray_port_change(old_port, new_port, path)

    assert active == {22, 2096}
    assert path.read_text() == original


def test_rollback_refuses_to_overwrite_external_rules_change(tmp_path, monkeypatch):
    path = tmp_path / "rules.v4"
    path.write_text(make_rules())
    active = {22, 2096}
    mock_firewall(monkeypatch, active)

    transaction = firewall.prepare_xray_port_change(2096, 2097, path)
    external_content = path.read_text() + "# external firewall change\\n"
    path.write_text(external_content)

    with pytest.raises(RuntimeError, match="changed externally"):
        transaction.rollback()

    assert active == {22, 2096}
    assert path.read_text() == external_content
    assert transaction.finished is False


def test_commit_refuses_to_overwrite_external_rules_change(tmp_path, monkeypatch):
    path = tmp_path / "rules.v4"
    path.write_text(make_rules())
    active = {22, 2096}
    mock_firewall(monkeypatch, active)

    transaction = firewall.prepare_xray_port_change(2096, 2097, path)
    external_content = path.read_text() + "# external firewall change\\n"
    path.write_text(external_content)

    with pytest.raises(RuntimeError, match="changed during"):
        transaction.commit()

    assert active == {22, 2096, 2097}
    assert path.read_text() == external_content
    assert transaction.finished is False


def test_multi_inbound_ports_are_all_opened_without_removing_existing_rules(
    tmp_path, monkeypatch
):
    path = tmp_path / "rules.v4"
    original = make_rules()
    path.write_text(original)
    active = {22, 2096}
    mock_firewall(monkeypatch, active)

    transaction = firewall.prepare_xray_ports_change({2096}, {443, 2096, 8443}, path)

    assert active == {22, 2096, 443, 8443}
    content = path.read_text()
    assert "--dport 443" in content
    assert "--dport 2096" in content
    assert "--dport 8443" in content
    transaction.commit()
    assert active == {22, 2096, 443, 8443}


def test_multi_inbound_firewall_rolls_back_only_rules_it_added(tmp_path, monkeypatch):
    path = tmp_path / "rules.v4"
    original = make_rules()
    path.write_text(original)
    active = {22, 2096}
    mock_firewall(monkeypatch, active)

    transaction = firewall.prepare_xray_ports_change({2096}, {443, 2096}, path)
    transaction.rollback()

    assert active == {22, 2096}
    assert path.read_text() == original


def test_multi_inbound_commit_removes_only_managed_old_rules(tmp_path, monkeypatch):
    path = tmp_path / "rules.v4"
    legacy_rule = "-A INPUT -p tcp -m tcp --dport 443 -j ACCEPT"
    managed_rule = firewall._managed_rule_line(443)
    original = make_rules() + f"{legacy_rule}\n{managed_rule}\n"
    path.write_text(original)

    generic_active = {22, 443, 2096}
    managed_active = {443}

    def run(*args):
        port = int(args[args.index("--dport") + 1])
        if args[1] == "-D":
            managed_active.discard(port)
        elif args[1] == "-I" and firewall.MANAGED_RULE_COMMENT in args:
            managed_active.add(port)
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(
        firewall,
        "_active_rule_exists",
        lambda port: port in generic_active,
    )
    monkeypatch.setattr(
        firewall,
        "_managed_active_rule_exists",
        lambda port: port in managed_active,
    )
    monkeypatch.setattr(firewall, "_ssh_ports", lambda: {22})
    monkeypatch.setattr(firewall, "_active_input_policy", lambda: "DROP")
    monkeypatch.setattr(firewall, "_run", run)

    transaction = firewall.prepare_xray_ports_change({443, 2096}, {2096}, path)
    transaction.commit()

    content = path.read_text()
    assert legacy_rule in content
    assert managed_rule not in content
    assert generic_active == {22, 443, 2096}
    assert managed_active == set()


def test_iptables_save_collects_all_tables_explicitly(monkeypatch):
    tables = ("filter", "nat", "mangle", "raw", "security")
    calls = []

    def run(*args):
        calls.append(args)
        table = args[-1]
        output = f"# generated\n*{table}\nCOMMIT\n"
        return subprocess.CompletedProcess(args, 0, output, "")

    monkeypatch.setattr(firewall, "_run", run)

    snapshot = firewall._iptables_save()

    assert calls == [("iptables-save", "-t", table) for table in tables]
    for table in tables:
        assert f"*{table}\n" in snapshot
    assert snapshot.count("COMMIT\n") == len(tables)


def test_iptables_save_rejects_empty_table(monkeypatch):
    monkeypatch.setattr(
        firewall,
        "_run",
        lambda *args: subprocess.CompletedProcess(args, 0, "", ""),
    )

    with pytest.raises(RuntimeError, match="empty filter table snapshot"):
        firewall._iptables_save()


def test_empty_persistent_file_is_initialized_from_active_snapshot_and_rollback(
    tmp_path, monkeypatch
):
    path = tmp_path / "rules.v4"
    path.write_text("")

    nat = (
        "*nat\n"
        ":PREROUTING ACCEPT [0:0]\n"
        ":INPUT ACCEPT [0:0]\n"
        ":OUTPUT ACCEPT [0:0]\n"
        ":POSTROUTING ACCEPT [0:0]\n"
        "-A POSTROUTING -s 10.66.66.0/24 -o ens3 "
        "-m comment --comment ZverTBot-AWG -j MASQUERADE\n"
        "COMMIT\n"
    )
    snapshot = make_rules() + nat

    active = {22, 2096}
    mock_firewall(monkeypatch, active)
    monkeypatch.setattr(firewall, "_iptables_save", lambda: snapshot)

    transaction = firewall.prepare_xray_port_change(2096, 2097, path)

    prepared = path.read_text()
    assert "*filter" in prepared
    assert "*nat" in prepared
    assert "ZverTBot-AWG" in prepared
    assert "--dport 2097" in prepared

    transaction.rollback()

    assert path.read_text() == snapshot
    assert active == {22, 2096}
    assert "--dport 2097" not in path.read_text()
    assert "ZverTBot-AWG" in path.read_text()


def test_input_accept_policy_allows_single_port_change_without_ssh_rules(
    tmp_path, monkeypatch
):
    original = make_rules().replace(":INPUT DROP", ":INPUT ACCEPT")
    original = original.replace("-A INPUT -p tcp -m tcp --dport 22 -j ACCEPT\n", "")

    path = tmp_path / "rules.v4"
    path.write_text(original)

    active = {2096}
    mock_firewall(monkeypatch, active)
    monkeypatch.setattr(firewall, "_active_input_policy", lambda: "ACCEPT")

    transaction = firewall.prepare_xray_port_change(2096, 2097, path)

    assert active == {2096, 2097}
    assert "--dport 2097" in path.read_text()
    assert "--dport 22" not in path.read_text()

    transaction.rollback()

    assert active == {2096}
    assert path.read_text() == original


def test_input_accept_policy_allows_multiple_ports_without_ssh_rules(
    tmp_path, monkeypatch
):
    original = make_rules().replace(":INPUT DROP", ":INPUT ACCEPT")
    original = original.replace("-A INPUT -p tcp -m tcp --dport 22 -j ACCEPT\n", "")

    path = tmp_path / "rules.v4"
    path.write_text(original)

    active = {2096}
    mock_firewall(monkeypatch, active)
    monkeypatch.setattr(firewall, "_active_input_policy", lambda: "ACCEPT")

    transaction = firewall.prepare_xray_ports_change({2096}, {2096, 8443}, path)

    assert active == {2096, 8443}
    assert firewall._managed_rule_line(8443) in path.read_text()
    assert "--dport 22" not in path.read_text()

    transaction.rollback()

    assert active == {2096}
    assert path.read_text() == original


def test_empty_new_vless_port_set_is_allowed_for_last_inbound_removal(
    tmp_path, monkeypatch
):
    path = tmp_path / "rules.v4"
    managed = firewall._managed_rule_line(2096)
    original = make_rules().replace("COMMIT\n", managed + "\nCOMMIT\n")
    path.write_text(original)

    active = {22, 2096}
    managed_active = {2096}
    mock_firewall(monkeypatch, active)
    monkeypatch.setattr(
        firewall,
        "_managed_active_rule_exists",
        lambda port: port in managed_active,
    )
    monkeypatch.setattr(
        firewall,
        "_delete_managed_active_rule",
        lambda port: (active.discard(port), managed_active.discard(port)),
    )

    transaction = firewall.prepare_xray_ports_change({2096}, set(), path)
    transaction.commit()

    assert active == {22}
    assert managed_active == set()
    assert managed not in path.read_text()


def test_empty_vless_port_set_is_a_valid_noop(tmp_path, monkeypatch):
    path = tmp_path / "rules.v4"
    original = make_rules()
    path.write_text(original)
    active = {22}
    mock_firewall(monkeypatch, active)

    transaction = firewall.prepare_xray_ports_change(set(), set(), path)
    transaction.commit()

    assert active == {22}
    assert path.read_text() == original
