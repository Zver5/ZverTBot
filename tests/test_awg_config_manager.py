import os
import stat

from services.awg import config_manager


def test_save_and_load_awg_config(tmp_path, monkeypatch):
    conf = tmp_path / "awg0.conf"

    monkeypatch.setattr(config_manager, "AWG_CONF", conf)

    content = """
[Interface]
PrivateKey = testkey
Address = 10.66.66.1/24
"""

    config_manager.save_awg_config(content)

    assert conf.exists()
    assert config_manager.load_awg_config() == content


def test_add_peer_to_config(tmp_path, monkeypatch):
    conf = tmp_path / "awg0.conf"

    monkeypatch.setattr(config_manager, "AWG_CONF", conf)

    conf.write_text("[Interface]\nPrivateKey=test\n", encoding="utf-8")

    config_manager.add_peer_to_config("testuser", "PUBLIC_KEY_TEST", "10.66.66.10")

    text = conf.read_text(encoding="utf-8")

    assert "# Name: testuser" in text
    assert "[Peer]" in text
    assert "PublicKey = PUBLIC_KEY_TEST" in text
    assert "AllowedIPs = 10.66.66.10/32" in text


def test_remove_peer_from_config(tmp_path, monkeypatch):
    conf = tmp_path / "awg0.conf"

    monkeypatch.setattr(config_manager, "AWG_CONF", conf)

    conf.write_text(
        """
[Interface]
PrivateKey=test

# Name: user1
[Peer]
PublicKey = PUB123
AllowedIPs = 10.66.66.10/32

# Name: user2
[Peer]
PublicKey = PUB456
AllowedIPs = 10.66.66.11/32
""",
        encoding="utf-8",
    )

    result = config_manager.remove_peer_from_config("PUB123")

    assert result is True

    text = conf.read_text(encoding="utf-8")

    assert "PUB123" not in text
    assert "user1" not in text
    assert "PUB456" in text


def test_remove_missing_peer_returns_false(tmp_path, monkeypatch):
    conf = tmp_path / "awg0.conf"

    monkeypatch.setattr(config_manager, "AWG_CONF", conf)

    conf.write_text("# empty\n", encoding="utf-8")

    result = config_manager.remove_peer_from_config("UNKNOWN")

    assert result is False


def test_rename_peer_in_config(tmp_path, monkeypatch):
    conf = tmp_path / "awg0.conf"

    monkeypatch.setattr(config_manager, "AWG_CONF", conf)

    conf.write_text(
        """
# Name: oldname
[Peer]
PublicKey = PUB
AllowedIPs = 10.66.66.10/32
""",
        encoding="utf-8",
    )

    result = config_manager.rename_peer_in_config("oldname", "newname")

    assert result is True

    text = conf.read_text(encoding="utf-8")

    assert "# Name: newname" in text
    assert "oldname" not in text


def test_rename_peer_does_not_match_name_prefix(tmp_path, monkeypatch):
    conf = tmp_path / "awg0.conf"

    monkeypatch.setattr(config_manager, "AWG_CONF", conf)

    conf.write_text(
        "# Name: old\n"
        "[Peer]\n"
        "PublicKey = PUB1\n"
        "AllowedIPs = 10.66.66.10/32\n"
        "\n"
        "# Name: old2\n"
        "[Peer]\n"
        "PublicKey = PUB2\n"
        "AllowedIPs = 10.66.66.11/32\n",
        encoding="utf-8",
    )

    result = config_manager.rename_peer_in_config("old", "new")

    assert result is True

    text = conf.read_text(encoding="utf-8")

    assert "# Name: new\n" in text
    assert "# Name: old2\n" in text
    assert "# Name: new2" not in text


def test_rename_missing_peer_returns_false(tmp_path, monkeypatch):
    conf = tmp_path / "awg0.conf"

    monkeypatch.setattr(config_manager, "AWG_CONF", conf)

    conf.write_text("# Name: user\n", encoding="utf-8")

    result = config_manager.rename_peer_in_config("unknown", "new")

    assert result is False


def test_awg_save_config_preserves_permissions(tmp_path, monkeypatch):
    conf = tmp_path / "awg0.conf"

    conf.write_text("[Interface]\nPrivateKey=test\n", encoding="utf-8")

    os.chmod(conf, 0o600)

    monkeypatch.setattr(config_manager, "AWG_CONF", conf)

    config_manager.save_awg_config("[Interface]\nPrivateKey=new\n")

    assert conf.read_text(encoding="utf-8") == "[Interface]\nPrivateKey=new\n"

    mode = stat.S_IMODE(conf.stat().st_mode)

    assert mode == 0o600


def test_awg_add_peer_preserves_permissions(tmp_path, monkeypatch):
    conf = tmp_path / "awg0.conf"

    conf.write_text("[Interface]\nPrivateKey=test\n", encoding="utf-8")

    os.chmod(conf, 0o600)

    monkeypatch.setattr(config_manager, "AWG_CONF", conf)

    config_manager.add_peer_to_config("user1", "PUBLICKEY123", "10.66.66.10")

    text = conf.read_text(encoding="utf-8")

    assert "# Name: user1" in text
    assert "PublicKey = PUBLICKEY123" in text

    mode = stat.S_IMODE(conf.stat().st_mode)

    assert mode == 0o600


from unittest.mock import patch


def test_remove_peer_from_config_exception(monkeypatch, tmp_path):
    conf = tmp_path / "awg0.conf"
    monkeypatch.setattr(config_manager, "AWG_CONF", conf)

    with patch("builtins.open", side_effect=PermissionError("Mocked error")):
        result = config_manager.remove_peer_from_config("PUB")
        assert result is False


def test_rename_peer_in_config_exception(monkeypatch, tmp_path):
    conf = tmp_path / "awg0.conf"
    monkeypatch.setattr(config_manager, "AWG_CONF", conf)

    with patch("builtins.open", side_effect=PermissionError("Mocked error")):
        result = config_manager.rename_peer_in_config("old", "new")
        assert result is False


def test_get_awg_readiness_ready():
    content = """[Interface]
PrivateKey = REAL_PRIVATE_KEY
Address = 10.66.66.1/24
ListenPort = 58352
"""

    ready, problems = config_manager.get_awg_readiness(content)

    assert ready is True
    assert problems == []


def test_get_awg_readiness_empty_config():
    ready, problems = config_manager.get_awg_readiness("")

    assert ready is False
    assert problems == ["Конфигурация AWG пустая"]


def test_get_awg_readiness_missing_interface():
    content = """[Peer]
PublicKey = TEST
AllowedIPs = 10.66.66.10/32
"""

    ready, problems = config_manager.get_awg_readiness(content)

    assert ready is False
    assert problems == ["[Interface] не найден"]


def test_get_awg_readiness_detects_missing_and_template_fields():
    content = """[Interface]
PrivateKey = REPLACE_WITH_AWG_SERVER_PRIVATE_KEY
"""

    ready, problems = config_manager.get_awg_readiness(content)

    assert ready is False
    assert problems == [
        "PrivateKey содержит шаблонное значение",
        "не указан Address",
        "не указан ListenPort",
    ]


def test_parse_awg_interface():
    content = """
[Interface]
PrivateKey = SERVER_KEY
ListenPort = 51820
Jc = 8

[Peer]
PublicKey = PUB1
AllowedIPs = 10.66.66.10/32
"""

    assert config_manager.parse_awg_interface(content) == {
        "privatekey": "SERVER_KEY",
        "listenport": "51820",
        "jc": "8",
    }


def test_parse_awg_peers():
    content = """
[Interface]
PrivateKey = SERVER_KEY

# Name: user1
[Peer]
PublicKey = PUB1
AllowedIPs = 10.66.66.10/32

# Name: user2
[Peer]
PublicKey = PUB2
AllowedIPs = 10.66.66.11/32
"""

    assert config_manager.parse_awg_peers(content) == [
        config_manager.AwgConfigPeer("user1", "PUB1", "10.66.66.10"),
        config_manager.AwgConfigPeer("user2", "PUB2", "10.66.66.11"),
    ]


def test_get_awg_listen_port(tmp_path, monkeypatch):
    conf = tmp_path / "awg0.conf"
    conf.write_text("[Interface]\nListenPort = 51820\n", encoding="utf-8")
    monkeypatch.setattr(config_manager, "AWG_CONF", conf)

    assert config_manager.get_awg_listen_port() == "51820"


def test_remove_peer_from_config_normalizes_key_and_removes_full_peer_block(
    tmp_path,
    monkeypatch,
):
    conf = tmp_path / "awg0.conf"
    monkeypatch.setattr(config_manager, "AWG_CONF", conf)
    conf.write_text(
        "[Interface]\n"
        "PrivateKey = server\n"
        "# Name: alice\n"
        "[Peer]\n"
        "PublicKey\t= PUBLIC_KEY_1 \n"
        "AllowedIPs = 10.66.66.10/32\n"
        "PresharedKey = CLIENT_SECRET\n"
        "# Name: bob\n"
        "[Peer]\n"
        "PublicKey = PUBLIC_KEY_2\n"
        "AllowedIPs = 10.66.66.11/32\n",
        encoding="utf-8",
    )

    assert config_manager.remove_peer_from_config("PUBLIC_KEY_1") is True

    updated = conf.read_text(encoding="utf-8")
    assert "PUBLIC_KEY_1" not in updated
    assert "CLIENT_SECRET" not in updated
    assert "# Name: alice" not in updated
    assert "# Name: bob" in updated
    assert "PUBLIC_KEY_2" in updated


def test_remove_peer_from_config_rejects_duplicate_public_keys(
    tmp_path,
    monkeypatch,
):
    conf = tmp_path / "awg0.conf"
    monkeypatch.setattr(config_manager, "AWG_CONF", conf)
    original = (
        "[Peer]\nPublicKey = DUPLICATE\nAllowedIPs = 10.0.0.1/32\n"
        "[Peer]\nPublicKey = DUPLICATE\nAllowedIPs = 10.0.0.2/32\n"
    )
    conf.write_text(original, encoding="utf-8")

    assert config_manager.remove_peer_from_config("DUPLICATE") is False
    assert conf.read_text(encoding="utf-8") == original

def test_ensure_peer_name_in_config_is_idempotent_by_public_key(
    tmp_path,
    monkeypatch,
):
    conf = tmp_path / "awg0.conf"
    monkeypatch.setattr(config_manager, "AWG_CONF", conf)
    original = (
        "[Interface]\nPrivateKey = server\n"
        "# Name: alice\n\n[Peer]\nPublicKey = PUB_A\nAllowedIPs = 10.66.66.10/32\n"
        "# Name: other\n[Peer]\nPublicKey = PUB_B\nAllowedIPs = 10.66.66.11/32\n"
    )
    conf.write_text(original, encoding="utf-8")

    assert config_manager.ensure_peer_name_in_config("PUB_A", "alice", "bob") is True
    updated = conf.read_text(encoding="utf-8")
    assert "# Name: bob\n" in updated
    assert "# Name: other\n" in updated
    assert config_manager.ensure_peer_name_in_config("PUB_A", "alice", "bob") is True
    assert conf.read_text(encoding="utf-8") == updated


def test_ensure_peer_name_in_config_fails_closed_on_wrong_identity(
    tmp_path,
    monkeypatch,
):
    conf = tmp_path / "awg0.conf"
    monkeypatch.setattr(config_manager, "AWG_CONF", conf)
    original = "# Name: carol\n[Peer]\nPublicKey = PUB_A\nAllowedIPs = 10.66.66.10/32\n"
    conf.write_text(original, encoding="utf-8")

    assert config_manager.ensure_peer_name_in_config("PUB_A", "alice", "bob") is False
    assert conf.read_text(encoding="utf-8") == original
