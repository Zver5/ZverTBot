def test_awg_add_and_delete_isolated(monkeypatch, tmp_path):
    """Exercise a real add/remove lifecycle using only temporary state."""
    import data.storage as storage
    import services.awg.client_manager as cm
    import services.awg.config_manager as cfg
    import services.awg_mutation_journal as mutation_journal

    fake_conf = tmp_path / "awg0.conf"
    fake_registry = tmp_path / "awg_users.json"
    fake_conf.write_text(
        "[Interface]\n"
        "PrivateKey = SERVER_KEY\n"
        "Address = 10.66.66.1/24\n"
        "ListenPort = 58352\n\n",
        encoding="utf-8",
    )
    fake_registry.write_text("{}", encoding="utf-8")
    fake_journal = tmp_path / "awg_mutation_journal.json"
    fake_snapshots = tmp_path / "awg_mutation_snapshots"
    monkeypatch.setattr(mutation_journal, "JOURNAL_PATH", fake_journal)
    monkeypatch.setattr(mutation_journal, "SNAPSHOT_DIR", fake_snapshots)


    monkeypatch.setattr(cm, "AWG_CONF", fake_conf)
    monkeypatch.setattr(cfg, "AWG_CONF", fake_conf)
    monkeypatch.setattr(storage, "AWG_USERS_JSON", fake_registry)
    monkeypatch.setattr(cm, "is_username_unique_awg", lambda username: True)
    monkeypatch.setattr(cm, "is_username_unique_vless", lambda username: True)
    monkeypatch.setattr(cm, "find_free_awg_ip", lambda: "10.66.66.8")
    monkeypatch.setattr(
        cm.shutil,
        "which",
        lambda name: "/usr/bin/awg" if name == "awg" else None,
    )
    monkeypatch.setattr(cm, "get_awg_readiness", lambda config: (True, []))
    monkeypatch.setattr(
        cm,
        "awg_get_config",
        lambda username: (
            "[Interface]\n"
            "PrivateKey = CLIENT_PRIVATE_KEY\n"
            "Address = 10.66.66.8/24\n"
            "Jc = 5\nJmin = 10\nJmax = 50\n"
            "S1 = 1\nS2 = 2\nS3 = 3\nS4 = 4\n"
            "H1 = 5\nH2 = 6\nH3 = 7\nH4 = 8\n"
            "[Peer]\n"
            "PublicKey = SERVER_PUBLIC_KEY\n"
            "Endpoint = vpn.example:58352\n"
            "AllowedIPs = 0.0.0.0/0, ::/0\n"
        ),
    )

    class FakeResult:
        def __init__(self, stdout="", returncode=0, stderr=""):
            self.stdout = stdout
            self.returncode = returncode
            self.stderr = stderr

    subprocess_calls = []

    def fake_run(command, *args, **kwargs):
        subprocess_calls.append(command)
        if command == ["awg", "genkey"]:
            return FakeResult("PRIVATE_KEY\n")
        if command == ["awg", "pubkey"]:
            return FakeResult("PUBLIC_KEY\n")
        if command in (
            [
                "awg", "set", "awg0", "peer", "PUBLIC_KEY",
                "allowed-ips", "10.66.66.8/32",
            ],
            ["awg", "set", "awg0", "peer", "PUBLIC_KEY", "remove"],
        ):
            return FakeResult()
        raise AssertionError(f"Unexpected subprocess command in AWG test: {command!r}")

    monkeypatch.setattr(cm.subprocess, "run", fake_run)

    add_result = cm.awg_add_user("test_user")
    assert add_result.success is True, add_result.message
    assert add_result.data.assigned_address == "10.66.66.8"
    assert cm.load_awg_registry() == {
        "test_user": {
            "privkey": "PRIVATE_KEY",
            "pubkey": "PUBLIC_KEY",
            "ip": "10.66.66.8",
        }
    }

    config_after_add = fake_conf.read_text(encoding="utf-8")
    assert "# Name: test_user" in config_after_add
    assert "PublicKey = PUBLIC_KEY" in config_after_add
    assert "AllowedIPs = 10.66.66.8/32" in config_after_add

    delete_result = cm.awg_del_user("test_user")
    assert delete_result.success is True, delete_result.message
    assert delete_result.message == "Удалён"
    assert cm.load_awg_registry() == {}
    config_after_delete = fake_conf.read_text(encoding="utf-8")
    assert "PublicKey = PUBLIC_KEY" not in config_after_delete
    assert "# Name: test_user" not in config_after_delete
    assert not fake_journal.exists()
    assert list(fake_snapshots.iterdir()) == []
    assert subprocess_calls == [
        ["awg", "genkey"],
        ["awg", "pubkey"],
        [
            "awg", "set", "awg0", "peer", "PUBLIC_KEY",
            "allowed-ips", "10.66.66.8/32",
        ],
        ["awg", "set", "awg0", "peer", "PUBLIC_KEY", "remove"],
    ]


def test_awg_remove_peer_isolated(monkeypatch, tmp_path):
    """Removing a peer only modifies the temporary AWG config."""
    import services.awg.config_manager as cfg

    fake_conf = tmp_path / "awg0.conf"
    fake_conf.write_text(
        "[Interface]\nPrivateKey = SERVER_KEY\n\n"
        "# Name: user1\n[Peer]\nPublicKey = PUBLIC_KEY\n"
        "AllowedIPs = 10.66.66.8/32\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(cfg, "AWG_CONF", fake_conf)

    assert cfg.remove_peer_from_config("PUBLIC_KEY") is True
    result = fake_conf.read_text(encoding="utf-8")
    assert "PUBLIC_KEY" not in result
    assert "user1" not in result
