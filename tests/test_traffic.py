import json
from unittest.mock import Mock, patch

from data import traffic


def test_load_usage_missing_file(tmp_path):
    test_file = tmp_path / "usage.json"

    result = traffic.load_usage(str(test_file))

    assert result == {}


def test_save_and_load_usage(tmp_path):
    test_file = tmp_path / "usage.json"

    expected = {"clients": {"ivan": {"uplink": 100, "downlink": 200, "total": 300}}}

    traffic.save_usage(expected, str(test_file))

    loaded = traffic.load_usage(str(test_file))

    assert loaded == expected


def test_get_client_traffic_exists(tmp_path):
    test_file = tmp_path / "usage.json"

    data = {"clients": {"ivan": {"uplink": 10, "downlink": 20, "total": 30}}}

    with open(test_file, "w") as f:
        json.dump(data, f)

    result = traffic.get_client_traffic("ivan", str(test_file))

    assert result == {"uplink": 10, "downlink": 20, "total": 30}


def test_get_client_traffic_missing_client(tmp_path):
    test_file = tmp_path / "usage.json"

    with open(test_file, "w") as f:
        json.dump({"clients": {}}, f)

    result = traffic.get_client_traffic("nobody", str(test_file))

    assert result == {"uplink": 0, "downlink": 0, "total": 0}


def test_rename_client_success(tmp_path):
    test_file = tmp_path / "usage.json"

    data = {"clients": {"old": {"uplink": 1, "downlink": 2, "total": 3}}}

    with open(test_file, "w") as f:
        json.dump(data, f)

    assert traffic.rename_client_in_usage("old", "new", str(test_file)) is True

    loaded = traffic.load_usage(str(test_file))

    assert "old" not in loaded["clients"]
    assert "new" in loaded["clients"]
    assert loaded["clients"]["new"]["total"] == 3


def test_rename_client_missing(tmp_path):
    test_file = tmp_path / "usage.json"

    with open(test_file, "w") as f:
        json.dump({"clients": {}}, f)

    assert traffic.rename_client_in_usage("old", "new", str(test_file)) is False


def test_remove_client_from_usage(tmp_path):
    test_file = tmp_path / "usage.json"

    data = {
        "clients": {
            "client1": {
                "uplink": 100,
                "downlink": 200,
                "total": 300,
            },
            "client2": {
                "uplink": 400,
                "downlink": 500,
                "total": 900,
            },
        }
    }

    with open(test_file, "w") as f:
        json.dump(data, f)

    assert traffic.remove_client_from_usage("client1", str(test_file)) is True

    loaded = traffic.load_usage(str(test_file))

    assert "client1" not in loaded["clients"]
    assert "client2" in loaded["clients"]
    assert loaded["clients"]["client2"]["total"] == 900


def test_remove_client_from_usage_missing(tmp_path):
    test_file = tmp_path / "usage.json"

    with open(test_file, "w") as f:
        json.dump({"clients": {"client1": {}}}, f)

    assert traffic.remove_client_from_usage("missing", str(test_file)) is False

    loaded = traffic.load_usage(str(test_file))

    assert "client1" in loaded["clients"]


def test_load_usage_invalid_json(tmp_path):
    test_file = tmp_path / "usage.json"
    test_file.write_text("{invalid json")

    result = traffic.load_usage(str(test_file))

    assert result == {}


def test_save_usage_error(tmp_path):
    bad_path = tmp_path / "dir_as_file"
    bad_path.mkdir()

    traffic.save_usage({"test": "data"}, str(bad_path))


def test_get_client_traffic_invalid_json(tmp_path):
    test_file = tmp_path / "usage.json"
    test_file.write_text("not a json")

    result = traffic.get_client_traffic("ivan", str(test_file))

    assert result == {"uplink": 0, "downlink": 0, "total": 0}


def test_get_client_traffic_not_dict(tmp_path):
    test_file = tmp_path / "usage.json"
    test_file.write_text("[]")

    result = traffic.get_client_traffic("ivan", str(test_file))

    assert result == {"uplink": 0, "downlink": 0, "total": 0}


def test_remove_client_from_usage_invalid_json_is_preserved(tmp_path):
    import pytest

    test_file = tmp_path / "usage.json"
    original = "{broken"
    test_file.write_text(original)

    with pytest.raises(RuntimeError, match="Corrupt usage store"):
        traffic.remove_client_from_usage("client1", str(test_file))

    preserved = list(tmp_path.glob("usage.json.corrupt-*"))
    assert len(preserved) == 1
    assert preserved[0].read_text() == original
    assert test_file.read_text() == original


def test_remove_client_from_usage_not_dict_is_preserved(tmp_path):
    import pytest

    test_file = tmp_path / "usage.json"
    original = "[]"
    test_file.write_text(original)

    with pytest.raises(ValueError, match="Invalid usage root"):
        traffic.remove_client_from_usage("client1", str(test_file))

    preserved = list(tmp_path.glob("usage.json.corrupt-*"))
    assert len(preserved) == 1
    assert preserved[0].read_text() == original


def test_rename_client_in_usage_invalid_json_is_preserved(tmp_path):
    import pytest

    test_file = tmp_path / "usage.json"
    original = "{broken"
    test_file.write_text(original)

    with pytest.raises(RuntimeError, match="Corrupt usage store"):
        traffic.rename_client_in_usage("old", "new", str(test_file))

    preserved = list(tmp_path.glob("usage.json.corrupt-*"))
    assert len(preserved) == 1
    assert preserved[0].read_text() == original


def test_rename_client_in_usage_not_dict_is_preserved(tmp_path):
    import pytest

    test_file = tmp_path / "usage.json"
    original = "[]"
    test_file.write_text(original)

    with pytest.raises(ValueError, match="Invalid usage root"):
        traffic.rename_client_in_usage("old", "new", str(test_file))

    preserved = list(tmp_path.glob("usage.json.corrupt-*"))
    assert len(preserved) == 1
    assert preserved[0].read_text() == original


def test_load_usage_strict_quarantines_invalid_clients_section(tmp_path):
    import pytest

    test_file = tmp_path / "usage.json"
    original = '{"clients": []}'
    test_file.write_text(original)

    with pytest.raises(ValueError, match="Invalid clients section"):
        traffic.load_usage_strict(str(test_file))

    preserved = list(tmp_path.glob("usage.json.corrupt-*"))
    assert len(preserved) == 1
    assert preserved[0].read_text() == original
    assert test_file.read_text() == original


def test_collect_does_not_overwrite_corrupt_usage_store(monkeypatch, tmp_path):
    import importlib.util
    from pathlib import Path

    import pytest

    path = Path(__file__).resolve().parents[1] / "hass/traffic/xray-traffic-collect.py"
    spec = importlib.util.spec_from_file_location("xray_traffic_collect_corrupt", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    usage_file = tmp_path / "usage.json"
    original = "{broken"
    usage_file.write_text(original, encoding="utf-8")
    monkeypatch.setattr(module, "OUT", usage_file)

    with pytest.raises(RuntimeError, match="Corrupt usage store"):
        module.collect()

    assert usage_file.read_text(encoding="utf-8") == original
    preserved = list(tmp_path.glob("usage.json.corrupt-*"))
    assert len(preserved) == 1
    assert preserved[0].read_text(encoding="utf-8") == original


def test_load_usage_logs_standardized_error(tmp_path):
    test_file = tmp_path / "usage.json"
    test_file.write_text("{invalid json")

    with patch("data.traffic.logger.error") as mock_error:
        assert traffic.load_usage(str(test_file)) == {}

    mock_error.assert_called_once()
    args = mock_error.call_args.args
    assert args[0] == "traffic.load.failed | error=%s"
    assert isinstance(args[1], json.JSONDecodeError)


def test_save_usage_logs_standardized_error(tmp_path):
    bad_path = tmp_path / "dir_as_file"
    bad_path.mkdir()

    with patch("data.traffic.logger.error") as mock_error:
        traffic.save_usage({"test": "data"}, str(bad_path))

    mock_error.assert_called_once()
    args = mock_error.call_args.args
    assert args[0] == "traffic.save.failed | error=%s"
    assert isinstance(args[1], Exception)


def test_get_client_traffic_logs_missing_client():
    with patch("data.traffic.load_usage", return_value={"clients": {}}):
        with patch("data.traffic.logger.warning") as mock_warning:
            result = traffic.get_client_traffic("nobody")

    assert result == {"uplink": 0, "downlink": 0, "total": 0}
    mock_warning.assert_called_once_with(
        "traffic.client.not_found | username=%s",
        "nobody",
    )


def test_get_client_traffic_logs_standardized_error(monkeypatch):
    error = RuntimeError("traffic read failed")
    monkeypatch.setattr(
        traffic,
        "load_usage",
        Mock(side_effect=error),
    )

    with patch("data.traffic.logger.error") as mock_error:
        result = traffic.get_client_traffic("ivan")

    assert result == {"uplink": 0, "downlink": 0, "total": 0}
    mock_error.assert_called_once_with(
        "traffic.client.get_failed | username=%s | error=%s",
        "ivan",
        error,
    )


def test_remove_client_from_usage_propagates_storage_error(monkeypatch, tmp_path):
    import pytest

    error = RuntimeError("remove failed")
    monkeypatch.setattr(
        traffic,
        "load_usage_strict",
        Mock(side_effect=error),
    )

    with pytest.raises(RuntimeError, match="remove failed"):
        traffic.remove_client_from_usage("client1", str(tmp_path / "usage.json"))


def test_rename_client_in_usage_propagates_storage_error(monkeypatch, tmp_path):
    import pytest

    error = RuntimeError("rename failed")
    monkeypatch.setattr(
        traffic,
        "load_usage_strict",
        Mock(side_effect=error),
    )

    with pytest.raises(RuntimeError, match="rename failed"):
        traffic.rename_client_in_usage("old", "new", str(tmp_path / "usage.json"))


def test_get_xray_clients_from_config_deduplicates_same_uuid():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "hass/traffic/xray-traffic-collect.py"
    spec = importlib.util.spec_from_file_location("xray_traffic_collect", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    client_uuid = "7910ef31-fe3b-4b35-8a8b-b869e61efce8"

    cfg = {
        "inbounds": [
            {
                "port": 443,
                "protocol": "vless",
                "settings": {
                    "clients": [
                        {"email": "ZverX", "id": client_uuid},
                    ]
                },
            },
            {
                "port": 2096,
                "protocol": "vless",
                "settings": {
                    "clients": [
                        {"email": "ZverX", "id": client_uuid},
                    ]
                },
            },
        ]
    }

    clients = module.get_xray_clients_from_config(cfg)

    assert clients == [
        {
            "id": client_uuid,
            "name": "ZverX",
            "inbounds": [443, 2096],
        }
    ]


def test_sync_and_archive_preserves_vless_when_xray_config_unavailable(
    monkeypatch, tmp_path
):
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "hass/traffic/xray-traffic-collect.py"
    spec = importlib.util.spec_from_file_location("xray_traffic_collect", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    archive_file = tmp_path / "archive.json"
    awg_users_file = tmp_path / "awg-users.json"

    monkeypatch.setattr(module, "ARCHIVE_JSON", archive_file)
    monkeypatch.setattr(module, "AWG_USERS_JSON", awg_users_file)
    monkeypatch.setattr(
        module,
        "load_xray_config",
        Mock(side_effect=ValueError("invalid Xray config")),
    )

    client_data = {
        "uplink": 100,
        "downlink": 200,
        "total": 300,
        "proto": "vless",
    }
    data = {"clients": {"ZverX": client_data.copy()}}

    module.sync_and_archive(data)

    assert data["clients"]["ZverX"] == client_data
    assert not archive_file.exists()



def test_sync_and_archive_does_not_archive_when_hysteria_auth_is_invalid(
    monkeypatch,
    tmp_path,
):
    module = _load_traffic_collector_module("invalid_hysteria_archive_test")
    hysteria_file = tmp_path / "hysteria.json"
    hysteria_file.write_text(json.dumps({"auth": {}}), encoding="utf-8")
    archive_file = tmp_path / "archive.json"

    monkeypatch.setattr(module, "HYSTERIA_CONF", hysteria_file)
    monkeypatch.setattr(module, "XRAY_CONF", tmp_path / "missing-xray.json")
    monkeypatch.setattr(
        "services.xray.config_manager.load_xray_config",
        Mock(side_effect=FileNotFoundError("Xray is not installed")),
    )
    monkeypatch.setattr(
        "services.naiveproxy.config_manager.load_naive_config",
        Mock(side_effect=FileNotFoundError("NaiveProxy is not installed")),
    )
    monkeypatch.setattr(module, "AWG_USERS_JSON", tmp_path / "missing-awg.json")
    monkeypatch.setattr(module, "ARCHIVE_JSON", archive_file)
    monkeypatch.setattr(
        module,
        "NAIVEPROXY_CONF",
        tmp_path / "missing-naiveproxy.json",
    )
    monkeypatch.setattr(module, "AWG_CONF", tmp_path / "missing-awg.conf")
    monkeypatch.setattr(module, "service_exists", lambda _service: False)

    client = {"uplink": 100, "downlink": 200, "total": 300}
    data = {"clients": {"alice": client.copy()}}

    module.sync_and_archive(data)

    assert data["clients"] == {"alice": client}
    assert not archive_file.exists()



def test_sync_and_archive_does_not_archive_when_unit_exists_but_config_is_missing(
    monkeypatch,
    tmp_path,
):
    module = _load_traffic_collector_module("missing_config_active_unit_test")
    archive_file = tmp_path / "archive.json"

    monkeypatch.setattr(module, "XRAY_CONF", tmp_path / "missing-xray.json")
    monkeypatch.setattr(module, "AWG_USERS_JSON", tmp_path / "missing-awg.json")
    monkeypatch.setattr(module, "AWG_CONF", tmp_path / "missing-awg.conf")
    monkeypatch.setattr(module, "HYSTERIA_CONF", tmp_path / "missing-hysteria.json")
    monkeypatch.setattr(
        module,
        "NAIVEPROXY_CONF",
        tmp_path / "missing-naiveproxy.json",
    )
    monkeypatch.setattr(
        "services.xray.config_manager.load_xray_config",
        Mock(side_effect=FileNotFoundError("Xray config is missing")),
    )
    monkeypatch.setattr(
        "services.naiveproxy.config_manager.load_naive_config",
        Mock(side_effect=FileNotFoundError("NaiveProxy config is missing")),
    )
    monkeypatch.setattr(
        module,
        "service_exists",
        lambda service: service == "hysteria-server.service",
    )
    monkeypatch.setattr(module, "ARCHIVE_JSON", archive_file)

    client = {"uplink": 100, "downlink": 200, "total": 300}
    data = {"clients": {"alice": client.copy()}}

    module.sync_and_archive(data)

    assert data["clients"] == {"alice": client}
    assert not archive_file.exists()



def test_sync_and_archive_blocks_when_awg_registry_has_no_server_config(
    monkeypatch,
    tmp_path,
):
    module = _load_traffic_collector_module("awg_registry_without_config_test")
    archive_file = tmp_path / "archive.json"
    registry = tmp_path / "awg-users.json"
    registry.write_text(
        json.dumps({"alice": {"pubkey": "ALICE_PUBLIC_KEY"}}),
        encoding="utf-8",
    )

    monkeypatch.setattr(module, "XRAY_CONF", tmp_path / "missing-xray.json")
    monkeypatch.setattr(module, "AWG_USERS_JSON", registry)
    monkeypatch.setattr(module, "AWG_CONF", tmp_path / "missing-awg.conf")
    monkeypatch.setattr(module, "HYSTERIA_CONF", tmp_path / "missing-hysteria.json")
    monkeypatch.setattr(
        module,
        "NAIVEPROXY_CONF",
        tmp_path / "missing-naiveproxy.json",
    )
    monkeypatch.setattr(module, "service_exists", lambda _service: False)
    monkeypatch.setattr(module, "ARCHIVE_JSON", archive_file)
    monkeypatch.setattr(
        "services.xray.config_manager.load_xray_config",
        Mock(side_effect=FileNotFoundError("Xray config is missing")),
    )

    client = {"uplink": 100, "downlink": 200, "total": 300}
    data = {"clients": {"alice": client.copy()}}

    module.sync_and_archive(data)

    assert data["clients"] == {"alice": client}
    assert not archive_file.exists()


def test_sync_and_archive_blocks_when_awg_registry_and_config_disagree(
    monkeypatch,
    tmp_path,
):
    module = _load_traffic_collector_module("awg_registry_config_mismatch_test")
    archive_file = tmp_path / "archive.json"
    registry = tmp_path / "awg-users.json"
    config = tmp_path / "awg0.conf"
    registry.write_text(
        json.dumps({"alice": {"pubkey": "REGISTRY_PUBLIC_KEY"}}),
        encoding="utf-8",
    )
    config.write_text(
        "[Interface]\\n"
        "PrivateKey = SERVER_PRIVATE_KEY\\n"
        "Address = 10.66.66.1/24\\n"
        "ListenPort = 51820\\n"
        "\\n"
        "# Name: alice\\n"
        "[Peer]\\n"
        "PublicKey = CONFIG_PUBLIC_KEY\\n"
        "AllowedIPs = 10.66.66.8/32\\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(module, "XRAY_CONF", tmp_path / "missing-xray.json")
    monkeypatch.setattr(module, "AWG_USERS_JSON", registry)
    monkeypatch.setattr(module, "AWG_CONF", config)
    monkeypatch.setattr(module, "HYSTERIA_CONF", tmp_path / "missing-hysteria.json")
    monkeypatch.setattr(
        module,
        "NAIVEPROXY_CONF",
        tmp_path / "missing-naiveproxy.json",
    )
    monkeypatch.setattr(module, "service_exists", lambda _service: False)
    monkeypatch.setattr(module, "ARCHIVE_JSON", archive_file)
    monkeypatch.setattr(
        "services.xray.config_manager.load_xray_config",
        Mock(side_effect=FileNotFoundError("Xray config is missing")),
    )

    client = {"uplink": 100, "downlink": 200, "total": 300}
    data = {"clients": {"alice": client.copy()}}

    module.sync_and_archive(data)

    assert data["clients"] == {"alice": client}
    assert not archive_file.exists()


def test_sync_and_archive_preserves_usage_when_archive_write_fails(
    monkeypatch,
    tmp_path,
):
    module = _load_traffic_collector_module("archive_write_failure_test")
    archive_file = tmp_path / "archive.json"

    monkeypatch.setattr(module, "XRAY_CONF", tmp_path / "missing-xray.json")
    monkeypatch.setattr(
        "services.xray.config_manager.load_xray_config",
        Mock(side_effect=FileNotFoundError("Xray is not installed")),
    )
    monkeypatch.setattr(
        "services.naiveproxy.config_manager.load_naive_config",
        Mock(side_effect=FileNotFoundError("NaiveProxy is not installed")),
    )
    monkeypatch.setattr(module, "AWG_USERS_JSON", tmp_path / "missing-awg.json")
    monkeypatch.setattr(module, "HYSTERIA_CONF", tmp_path / "missing-hysteria.json")
    monkeypatch.setattr(module, "ARCHIVE_JSON", archive_file)
    monkeypatch.setattr(
        module,
        "NAIVEPROXY_CONF",
        tmp_path / "missing-naiveproxy.json",
    )
    monkeypatch.setattr(module, "AWG_CONF", tmp_path / "missing-awg.conf")
    monkeypatch.setattr(module, "service_exists", lambda _service: False)
    monkeypatch.setattr(
        module,
        "atomic_write",
        Mock(side_effect=OSError("disk full")),
    )

    client = {"uplink": 100, "downlink": 200, "total": 300}
    data = {"clients": {"alice": client.copy()}}

    module.sync_and_archive(data)

    assert data["clients"] == {"alice": client}
    assert not archive_file.exists()

def test_collect_deduplicates_xray_client_across_inbounds(monkeypatch, tmp_path):
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "hass/traffic/xray-traffic-collect.py"
    spec = importlib.util.spec_from_file_location("xray_traffic_collect", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    uuid = "7910ef31-fe3b-4b35-8a8b-b869e61efce8"
    usage_file = tmp_path / "usage.json"
    config_file = tmp_path / "config.json"

    usage_file.write_text(
        json.dumps(
            {
                "clients": {
                    "ZverX": {
                        "uplink": 500,
                        "downlink": 500,
                        "total": 1000,
                        "_snap_up": 1000,
                        "_snap_down": 2000,
                        "_source_observed_at": "2026-12-30T10:00:00+00:00",
                        "proto": "vless",
                    }
                }
            }
        )
    )

    config_file.write_text(
        json.dumps(
            {
                "inbounds": [
                    {
                        "port": 443,
                        "protocol": "vless",
                        "settings": {
                            "clients": [
                                {"email": "ZverX", "id": uuid},
                            ]
                        },
                    },
                    {
                        "port": 2096,
                        "protocol": "vless",
                        "settings": {
                            "clients": [
                                {"email": "ZverX", "id": uuid},
                            ]
                        },
                    },
                ]
            }
        )
    )

    monkeypatch.setattr(module, "OUT", str(usage_file))
    monkeypatch.setattr(
        module, "load_xray_config", lambda: json.loads(config_file.read_text())
    )
    monkeypatch.setattr(module, "AWG_USERS_JSON", tmp_path / "awg.json")

    calls = []

    def fake_query(name):
        calls.append(name)
        if name.endswith("uplink"):
            return 1100
        if name.endswith("downlink"):
            return 2200
        raise AssertionError(name)

    monkeypatch.setattr(module, "query_xray_stat", fake_query)
    monkeypatch.setattr(module, "get_xray_last_ips", lambda: {})
    monkeypatch.setattr(module, "sync_and_archive", lambda data: None)

    module.collect()

    result = json.loads(usage_file.read_text())
    client = result["clients"]["ZverX"]

    assert calls == [
        "user>>>ZverX>>>traffic>>>uplink",
        "user>>>ZverX>>>traffic>>>downlink",
    ]
    assert client["uplink"] == 600
    assert client["downlink"] == 700
    assert client["total"] == 1300
    assert client["_source_observed_at"].endswith("+00:00")


def test_collect_preserves_xray_snapshot_on_query_failure(monkeypatch, tmp_path):
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "hass/traffic/xray-traffic-collect.py"
    spec = importlib.util.spec_from_file_location("xray_traffic_collect", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    uuid = "7910ef31-fe3b-4b35-8a8b-b869e61efce8"
    usage_file = tmp_path / "usage.json"
    config_file = tmp_path / "config.json"

    usage_file.write_text(
        json.dumps(
            {
                "clients": {
                    "ZverX": {
                        "uplink": 500,
                        "downlink": 700,
                        "total": 1200,
                        "_snap_up": 1000,
                        "_snap_down": 2000,
                        "_source_observed_at": "2026-12-30T10:00:00+00:00",
                        "proto": "vless",
                    }
                }
            }
        )
    )

    config_file.write_text(
        json.dumps(
            {
                "inbounds": [
                    {
                        "port": 443,
                        "protocol": "vless",
                        "settings": {
                            "clients": [
                                {"email": "ZverX", "id": uuid},
                            ]
                        },
                    }
                ]
            }
        )
    )

    monkeypatch.setattr(module, "OUT", str(usage_file))
    monkeypatch.setattr(
        module,
        "load_xray_config",
        lambda: json.loads(config_file.read_text()),
    )
    monkeypatch.setattr(module, "AWG_USERS_JSON", tmp_path / "awg.json")
    monkeypatch.setattr(module, "get_xray_last_ips", lambda: {})
    monkeypatch.setattr(module, "sync_and_archive", lambda data: None)

    def fake_query(name):
        if name.endswith("uplink"):
            return 1100
        if name.endswith("downlink"):
            return None
        raise AssertionError(name)

    monkeypatch.setattr(module, "query_xray_stat", fake_query)

    module.collect()

    client = json.loads(usage_file.read_text())["clients"]["ZverX"]

    assert client["uplink"] == 600
    assert client["downlink"] == 700
    assert client["total"] == 1300
    assert client["_snap_up"] == 1100
    assert client["_snap_down"] == 2000
    assert client["_delta"] == 100
    assert client["_source_observed_at"] == "2026-12-30T10:00:00+00:00"


def test_collect_awg_only_creates_and_updates_usage_without_xray(
    tmp_path,
    monkeypatch,
):
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "hass/traffic/xray-traffic-collect.py"
    spec = importlib.util.spec_from_file_location(
        "xray_traffic_collect_awg_only",
        path,
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    usage_file = tmp_path / "usage.json"
    awg_users_file = tmp_path / "awg.json"
    archive_file = tmp_path / "archive.json"

    awg_users_file.write_text(
        json.dumps({"awg_user": {"ip": "10.0.0.2"}}),
        encoding="utf-8",
    )

    monkeypatch.setattr(module, "OUT", str(usage_file))
    monkeypatch.setattr(module, "AWG_USERS_JSON", awg_users_file)
    monkeypatch.setattr(module, "ARCHIVE_JSON", archive_file)
    monkeypatch.setattr(
        module,
        "load_xray_config",
        Mock(side_effect=FileNotFoundError("Xray is not installed")),
    )
    monkeypatch.setattr(module, "get_xray_last_ips", lambda: {})
    monkeypatch.setattr(module, "log", lambda message: None)

    samples = iter(
        [
            {"awg_user": {"up": 120, "down": 240}},
            {"awg_user": {"up": 160, "down": 300}},
        ]
    )
    monkeypatch.setattr(
        module,
        "get_awg_raw_stats",
        lambda: next(samples),
    )

    assert not usage_file.exists()

    module.collect()

    first = json.loads(usage_file.read_text(encoding="utf-8"))
    first_client = first["clients"]["awg_user"]

    assert first_client["proto"] == "awg"
    assert first_client["uplink"] == 0
    assert first_client["downlink"] == 0
    assert first_client["_snap_up"] == 120
    assert first_client["_snap_down"] == 240

    module.collect()

    second = json.loads(usage_file.read_text(encoding="utf-8"))
    client = second["clients"]["awg_user"]

    assert client["proto"] == "awg"
    assert client["uplink"] == 40
    assert client["downlink"] == 60
    assert client["total"] == 100
    assert client["_snap_up"] == 160
    assert client["_snap_down"] == 300


def test_xray_stats_protobuf_request_and_response_serialization():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "hass/traffic/xray-traffic-collect.py"
    spec = importlib.util.spec_from_file_location(
        "xray_traffic_collect_proto_test", path
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    request = module._serialize_get_stats_request(
        {"name": "user>>>alice>>>traffic>>>uplink", "reset": False}
    )
    assert request.startswith(b"\x0a")
    assert b"user>>>alice>>>traffic>>>uplink" in request

    stat_name = b"user>>>alice>>>traffic>>>uplink"
    stat = b"\x0a" + module._encode_varint(len(stat_name)) + stat_name
    stat += b"\x10" + module._encode_varint(123456)
    response = b"\x0a" + module._encode_varint(len(stat)) + stat

    assert module._deserialize_get_stats_response(response) == 123456


def test_query_xray_stat_treats_missing_counter_as_zero(monkeypatch):
    import importlib.util
    from pathlib import Path

    import grpc

    path = Path(__file__).resolve().parents[1] / "hass/traffic/xray-traffic-collect.py"
    spec = importlib.util.spec_from_file_location("xray_traffic_collect_missing", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    class MissingCounter(grpc.RpcError):
        def code(self):
            return grpc.StatusCode.NOT_FOUND

        def details(self):
            return "counter not found"

    channel = Mock()
    channel.unary_unary.return_value = Mock(side_effect=MissingCounter())
    monkeypatch.setattr(module, "_XRAY_CHANNEL", channel)

    with patch.object(module.logger, "warning") as warning:
        assert module.query_xray_stat("user>>>alice>>>traffic>>>uplink") == 0

    warning.assert_not_called()


def test_query_xray_stat_keeps_real_grpc_errors_visible(monkeypatch):
    import importlib.util
    from pathlib import Path

    import grpc

    path = Path(__file__).resolve().parents[1] / "hass/traffic/xray-traffic-collect.py"
    spec = importlib.util.spec_from_file_location(
        "xray_traffic_collect_grpc_error",
        path,
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    class Unavailable(grpc.RpcError):
        def code(self):
            return grpc.StatusCode.UNAVAILABLE

        def details(self):
            return "StatsService unavailable"

    channel = Mock()
    channel.unary_unary.return_value = Mock(side_effect=Unavailable())
    monkeypatch.setattr(module, "_XRAY_CHANNEL", channel)

    with patch.object(module.logger, "warning") as warning:
        assert module.query_xray_stat("user>>>alice>>>traffic>>>uplink") is None

    warning.assert_called_once()

def test_naiveproxy_sidecar_reset_does_not_double_count_retained_logs(
    monkeypatch, tmp_path
):
    import importlib.util
    from pathlib import Path

    collector_path = (
        Path(__file__).resolve().parents[1]
        / "hass/traffic/xray-traffic-collect.py"
    )
    spec = importlib.util.spec_from_file_location(
        "naiveproxy_counter_reset_collector",
        collector_path,
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    old_usage = {
        "clients": {
            "alice": {
                "uplink": 1200,
                "downlink": 2400,
                "total": 3600,
                "_snap_up": 1000,
                "_snap_down": 2000,
                "proto": "naiveproxy",
            }
        }
    }
    writes = {}
    monkeypatch.setattr(module, "OUT", tmp_path / "usage.json")
    monkeypatch.setattr(module, "load_usage_strict", lambda _path: old_usage)
    monkeypatch.setattr(module, "get_xray_last_ips", lambda: {})
    monkeypatch.setattr(module, "load_xray_config", lambda: {"inbounds": []})
    monkeypatch.setattr(module, "get_vless_clients", lambda _config: [])
    monkeypatch.setattr(module, "get_awg_raw_stats", lambda: {})
    monkeypatch.setattr(module, "get_hysteria_raw_stats", lambda: None)
    monkeypatch.setattr(
        module,
        "get_naiveproxy_raw_stats",
        lambda: {"alice": {"uplink": 50, "downlink": 25}},
    )
    monkeypatch.setattr(module, "sync_and_archive", lambda _data: None)
    monkeypatch.setattr(
        module,
        "atomic_write",
        lambda _path, content: writes.update(content=content),
    )

    module.collect()

    client = json.loads(writes["content"])["clients"]["alice"]
    assert client["uplink"] == 1200
    assert client["downlink"] == 2400
    assert client["total"] == 3600
    assert client["_snap_up"] == 1000
    assert client["_snap_down"] == 2000
    assert client["_delta"] == 0


def _load_traffic_collector_module(name):
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "hass/traffic/xray-traffic-collect.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_awg_raw_stats_preserves_unavailable_runtime_as_none(monkeypatch, tmp_path):
    from services.awg import runtime

    module = _load_traffic_collector_module("awg_runtime_unavailable_collector")
    registry_path = tmp_path / "awg.json"
    registry_path.write_text(
        json.dumps({"alice": {"pubkey": "public-key", "ip": "10.66.66.8"}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(module, "AWG_USERS_JSON", registry_path)
    monkeypatch.setattr(runtime, "get_runtime_peers_snapshot", lambda: None)

    assert module.get_awg_raw_stats() is None


def test_hysteria_raw_stats_does_not_fabricate_missing_client_counters(
    monkeypatch,
    tmp_path,
):
    from services.hysteria import stats as hysteria_stats

    module = _load_traffic_collector_module("hysteria_missing_client_collector")
    config_path = tmp_path / "hysteria.json"
    config_path.write_text(
        json.dumps({"auth": {"userpass": {"alice": "secret"}}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(module, "HYSTERIA_CONF", config_path)
    monkeypatch.setattr(hysteria_stats, "get_hysteria_traffic", lambda: {})

    assert module.get_hysteria_raw_stats() == {}


def test_collect_preserves_awg_snapshots_when_runtime_is_unavailable(
    monkeypatch,
    tmp_path,
):
    module = _load_traffic_collector_module("awg_unavailable_usage_collector")
    old_usage = {
        "clients": {
            "alice": {
                "uplink": 1000,
                "downlink": 2000,
                "total": 3000,
                "_snap_up": 900,
                "_snap_down": 1800,
                "proto": "awg",
            }
        }
    }
    writes = {}
    monkeypatch.setattr(module, "OUT", tmp_path / "usage.json")
    monkeypatch.setattr(module, "load_usage_strict", lambda _path: old_usage)
    monkeypatch.setattr(module, "get_xray_last_ips", lambda: {})
    monkeypatch.setattr(module, "load_xray_config", lambda: {"inbounds": []})
    monkeypatch.setattr(module, "get_vless_clients", lambda _config: [])
    monkeypatch.setattr(module, "get_awg_raw_stats", lambda: None)
    monkeypatch.setattr(module, "get_hysteria_raw_stats", lambda: None)
    monkeypatch.setattr(module, "get_naiveproxy_raw_stats", lambda: None)
    monkeypatch.setattr(module, "sync_and_archive", lambda _data: None)
    monkeypatch.setattr(
        module,
        "atomic_write",
        lambda _path, content: writes.update(content=content),
    )

    module.collect()

    client = json.loads(writes["content"])["clients"]["alice"]
    assert client["uplink"] == 1000
    assert client["downlink"] == 2000
    assert client["_snap_up"] == 900
    assert client["_snap_down"] == 1800



def _run_epoch_reset_collector(monkeypatch, tmp_path, protocol, raw, epoch):
    module = _load_traffic_collector_module(f"{protocol}_epoch_reset_collector")
    old_usage = {
        "clients": {
            "alice": {
                "uplink": 1000,
                "downlink": 2000,
                "total": 3000,
                "_snap_up": 100,
                "_snap_down": 200,
                "_counter_epoch": "old-generation:alice",
                "proto": protocol,
            }
        }
    }
    writes = {}
    monkeypatch.setattr(module, "OUT", tmp_path / f"{protocol}-usage.json")
    monkeypatch.setattr(module, "load_usage_strict", lambda _path: old_usage)
    monkeypatch.setattr(module, "get_xray_last_ips", lambda: {})
    monkeypatch.setattr(module, "load_xray_config", lambda: {"inbounds": []})
    monkeypatch.setattr(module, "get_vless_clients", lambda _config: [])
    monkeypatch.setattr(module, "get_awg_raw_stats", lambda: {})
    monkeypatch.setattr(module, "get_hysteria_raw_stats", lambda: None)
    monkeypatch.setattr(module, "get_naiveproxy_raw_stats", lambda: None)
    monkeypatch.setattr(module, "sync_and_archive", lambda _data: None)
    monkeypatch.setattr(
        module,
        "atomic_write",
        lambda _path, content: writes.update(content=content),
    )

    if protocol == "awg":
        monkeypatch.setattr(module, "get_awg_raw_stats", lambda: {"alice": raw})
    elif protocol == "hysteria":
        monkeypatch.setattr(module, "get_hysteria_raw_stats", lambda: {"alice": raw})
        monkeypatch.setattr(
            module,
            "get_service_invocation_id",
            lambda _service: epoch.split(":", 1)[0],
        )
    module.collect()
    return json.loads(writes["content"])["clients"]["alice"]




def test_awg_counter_epoch_detects_reset_that_overtakes_previous_snapshot(
    monkeypatch,
    tmp_path,
):
    client = _run_epoch_reset_collector(
        monkeypatch,
        tmp_path,
        "awg",
        {"up": 500, "down": 600, "epoch": "new-generation:alice"},
        "new-generation:alice",
    )

    assert client["uplink"] == 1500
    assert client["downlink"] == 2600
    assert client["_counter_epoch"] == "new-generation:alice"


def test_hysteria_counter_epoch_detects_reset_that_overtakes_previous_snapshot(
    monkeypatch,
    tmp_path,
):
    client = _run_epoch_reset_collector(
        monkeypatch,
        tmp_path,
        "hysteria",
        {"tx": 500, "rx": 600},
        "new-generation:alice",
    )

    assert client["uplink"] == 1500
    assert client["downlink"] == 2600
    assert client["_counter_epoch"] == "new-generation:alice"


def test_naiveproxy_sidecar_rebuild_overtake_uses_monotonic_difference(
    monkeypatch,
    tmp_path,
):
    module = _load_traffic_collector_module("naiveproxy_rebuild_overtake_collector")
    old_usage = {
        "clients": {
            "alice": {
                "uplink": 1000,
                "downlink": 2000,
                "total": 3000,
                "_snap_up": 100,
                "_snap_down": 200,
                "proto": "naiveproxy",
            }
        }
    }
    writes = {}
    monkeypatch.setattr(module, "OUT", tmp_path / "naiveproxy-rebuild.json")
    monkeypatch.setattr(module, "load_usage_strict", lambda _path: old_usage)
    monkeypatch.setattr(module, "get_xray_last_ips", lambda: {})
    monkeypatch.setattr(module, "load_xray_config", lambda: {"inbounds": []})
    monkeypatch.setattr(module, "get_vless_clients", lambda _config: [])
    monkeypatch.setattr(module, "get_awg_raw_stats", lambda: {})
    monkeypatch.setattr(module, "get_hysteria_raw_stats", lambda: None)
    monkeypatch.setattr(
        module,
        "get_naiveproxy_raw_stats",
        lambda: {"alice": {"uplink": 500, "downlink": 600}},
    )
    monkeypatch.setattr(module, "sync_and_archive", lambda _data: None)
    monkeypatch.setattr(
        module,
        "atomic_write",
        lambda _path, content: writes.update(content=content),
    )

    module.collect()

    client = json.loads(writes["content"])["clients"]["alice"]
    assert client["uplink"] == 1400
    assert client["downlink"] == 2400
    assert "_counter_epoch" not in client



def test_xray_counter_epoch_detects_reset_that_overtakes_previous_snapshot(
    monkeypatch,
    tmp_path,
):
    module = _load_traffic_collector_module("xray_epoch_reset_collector")
    old_usage = {
        "clients": {
            "alice": {
                "uplink": 1000,
                "downlink": 2000,
                "total": 3000,
                "_snap_up": 100,
                "_snap_down": 200,
                "_counter_epoch": "old-generation:old-uuid",
                "proto": "vless",
            }
        }
    }
    writes = {}
    channel = Mock()
    monkeypatch.setattr(module, "OUT", tmp_path / "xray-usage.json")
    monkeypatch.setattr(module, "load_usage_strict", lambda _path: old_usage)
    monkeypatch.setattr(module, "get_xray_last_ips", lambda: {})
    monkeypatch.setattr(module, "load_xray_config", lambda: {"inbounds": []})
    monkeypatch.setattr(
        module,
        "get_vless_clients",
        lambda _config: [{"name": "alice", "id": "new-uuid"}],
    )
    monkeypatch.setattr(
        module,
        "get_service_invocation_id",
        lambda _service: "new-generation",
    )
    monkeypatch.setattr(module.grpc, "insecure_channel", lambda *_args: channel)
    raw = iter([500, 600])
    monkeypatch.setattr(module, "query_xray_stat", lambda _name: next(raw))
    monkeypatch.setattr(module, "get_awg_raw_stats", lambda: {})
    monkeypatch.setattr(module, "get_hysteria_raw_stats", lambda: None)
    monkeypatch.setattr(module, "get_naiveproxy_raw_stats", lambda: None)
    monkeypatch.setattr(module, "sync_and_archive", lambda _data: None)
    monkeypatch.setattr(
        module,
        "atomic_write",
        lambda _path, content: writes.update(content=content),
    )

    module.collect()

    client = json.loads(writes["content"])["clients"]["alice"]
    assert client["uplink"] == 1500
    assert client["downlink"] == 2600
    assert client["_counter_epoch"] == "new-generation:new-uuid"


def test_xray_counter_epoch_waits_for_both_directions_before_advancing(
    monkeypatch,
    tmp_path,
):
    module = _load_traffic_collector_module("xray_partial_epoch_reset_collector")
    state = {
        "clients": {
            "alice": {
                "uplink": 1000,
                "downlink": 2000,
                "total": 3000,
                "_snap_up": 100,
                "_snap_down": 200,
                "_counter_epoch": "old-generation:old-uuid",
                "proto": "vless",
            }
        }
    }
    writes = {}
    channel = Mock()
    monkeypatch.setattr(module, "OUT", tmp_path / "xray-partial-usage.json")
    monkeypatch.setattr(module, "load_usage_strict", lambda _path: state)
    monkeypatch.setattr(module, "get_xray_last_ips", lambda: {})
    monkeypatch.setattr(module, "load_xray_config", lambda: {"inbounds": []})
    monkeypatch.setattr(
        module,
        "get_vless_clients",
        lambda _config: [{"name": "alice", "id": "new-uuid"}],
    )
    monkeypatch.setattr(
        module, "get_service_invocation_id", lambda _service: "new-generation"
    )
    monkeypatch.setattr(module.grpc, "insecure_channel", lambda *_args: channel)
    raw = iter([500, None, 700, 600])
    monkeypatch.setattr(module, "query_xray_stat", lambda _name: next(raw))
    monkeypatch.setattr(module, "get_awg_raw_stats", lambda: {})
    monkeypatch.setattr(module, "get_hysteria_raw_stats", lambda: None)
    monkeypatch.setattr(module, "get_naiveproxy_raw_stats", lambda: None)

    def save(_path, content):
        state.clear()
        state.update(json.loads(content))
        writes["content"] = content

    monkeypatch.setattr(module, "atomic_write", save)
    monkeypatch.setattr(module, "sync_and_archive", lambda _data: None)

    module.collect()
    assert state["clients"]["alice"]["uplink"] == 1000
    assert state["clients"]["alice"]["downlink"] == 2000
    assert state["clients"]["alice"]["_counter_epoch"] == "old-generation:old-uuid"

    module.collect()
    client = state["clients"]["alice"]
    assert client["uplink"] == 1700
    assert client["downlink"] == 2600
    assert client["_counter_epoch"] == "new-generation:new-uuid"
