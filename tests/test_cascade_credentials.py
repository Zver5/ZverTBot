import os
import stat

import pytest

from services.cascade import credentials


@pytest.fixture
def credentials_file(tmp_path, monkeypatch):
    path = tmp_path / "vpn_cascade_credentials.json"
    monkeypatch.setattr(credentials, "CASCADE_CREDENTIALS", path)
    return path


@pytest.fixture
def connection():
    return {
        "address": "192.0.2.10",
        "port": 2097,
        "uuid": "22166bf3-bcc1-4b2f-bb47-d1b131921334",
        "flow": "xtls-rprx-vision",
        "server_name": "speed.cloudflare.com",
        "public_key": "A" * 43,
        "short_id": "e7d2a3e7a69d4cf0",
    }


def test_save_and_load_credentials(credentials_file, connection):
    credentials.save_cascade_credentials("chain-1", connection)

    assert credentials.get_cascade_credentials("chain-1") == connection
    assert credentials.load_cascade_credentials() == {"chain-1": connection}
    assert stat.S_IMODE(os.stat(credentials_file).st_mode) == 0o600


def test_update_credentials(credentials_file, connection):
    credentials.save_cascade_credentials("chain-1", connection)

    updated = {**connection, "port": 2098}
    credentials.save_cascade_credentials("chain-1", updated)

    assert credentials.get_cascade_credentials("chain-1") == updated
    assert len(credentials.load_cascade_credentials()) == 1


def test_delete_credentials(credentials_file, connection):
    credentials.save_cascade_credentials("chain-1", connection)

    credentials.delete_cascade_credentials("chain-1")

    assert credentials.get_cascade_credentials("chain-1") is None
    assert credentials.load_cascade_credentials() == {}


def test_delete_missing_credentials_is_safe(credentials_file):
    credentials.delete_cascade_credentials("missing")

    assert credentials.load_cascade_credentials() == {}


def test_rejects_extra_fields(credentials_file, connection):
    invalid = {**connection, "raw_link": "vless://secret"}

    with pytest.raises(ValueError):
        credentials.save_cascade_credentials("chain-1", invalid)

    assert credentials.load_cascade_credentials() == {}


@pytest.mark.parametrize(
    "field,value",
    [
        ("address", ""),
        ("uuid", ""),
        ("port", 0),
        ("port", 65536),
        ("port", "2097"),
        ("public_key", None),
    ],
)
def test_rejects_invalid_connection_fields(credentials_file, connection, field, value):
    invalid = {**connection, field: value}

    with pytest.raises(ValueError):
        credentials.save_cascade_credentials("chain-1", invalid)

    assert credentials.load_cascade_credentials() == {}

def test_save_credentials_with_spiderx(credentials_file, connection):
    updated = {**connection, "spider_x": "/604954327a96c6b"}

    credentials.save_cascade_credentials("chain-1", updated)

    assert credentials.get_cascade_credentials("chain-1") == updated


@pytest.mark.parametrize("schema_version", [True, 1.0, "1"])
def test_load_rejects_non_integer_schema_version(
    credentials_file, connection, schema_version
):
    import json

    credentials_file.write_text(
        json.dumps(
            {
                "schema_version": schema_version,
                "connections": {"chain-1": connection},
            }
        )
    )
    with pytest.raises(ValueError, match="Повреждено хранилище"):
        credentials.load_cascade_credentials()


def test_load_rejects_boolean_port_in_persisted_credentials(
    credentials_file, connection
):
    import json

    credentials_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "connections": {"chain-1": {**connection, "port": True}},
            }
        )
    )
    with pytest.raises(ValueError, match="Повреждено хранилище"):
        credentials.load_cascade_credentials()


def test_save_rejects_boolean_port(credentials_file, connection):
    with pytest.raises(ValueError, match="порт"):
        credentials.save_cascade_credentials("chain-1", {**connection, "port": True})


@pytest.mark.parametrize(
    "field,value",
    [
        ("address", "not a host"),
        ("uuid", "not-a-uuid"),
        ("flow", "unsupported-flow"),
        ("server_name", "bad server name"),
        ("short_id", "not-hex"),
        ("spider_x", "relative/path"),
    ],
)
def test_rejects_invalid_reality_parameters(credentials_file, connection, field, value):
    with pytest.raises(ValueError, match="Некорректные параметры подключения"):
        credentials.save_cascade_credentials(
            "chain-1", {**connection, field: value}
        )

    assert credentials.load_cascade_credentials() == {}


def test_save_refuses_to_modify_store_with_corrupt_existing_connection(
    credentials_file, connection
):
    import json

    credentials_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "connections": {"broken": {"address": "invalid"}},
            }
        ),
        encoding="utf-8",
    )
    before = credentials_file.read_text(encoding="utf-8")

    with pytest.raises(ValueError, match="Повреждено хранилище"):
        credentials.save_cascade_credentials("chain-1", connection)

    assert credentials_file.read_text(encoding="utf-8") == before


def test_delete_refuses_to_modify_store_with_corrupt_existing_connection(
    credentials_file
):
    import json

    credentials_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "connections": {"broken": {"address": "invalid"}},
            }
        ),
        encoding="utf-8",
    )
    before = credentials_file.read_text(encoding="utf-8")

    with pytest.raises(ValueError, match="Повреждено хранилище"):
        credentials.delete_cascade_credentials("broken")

    assert credentials_file.read_text(encoding="utf-8") == before
