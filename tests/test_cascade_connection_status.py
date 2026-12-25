import json

import pytest

from services.cascade import connection_status


def test_save_and_get_connection_check(tmp_path, monkeypatch):
    path = tmp_path / "connection_status.json"
    monkeypatch.setattr(connection_status, "CASCADE_CONNECTION_STATUS", path)
    result = {
        "checked_at": "2026-12-14T00:00:00+00:00",
        "success": True,
        "message": "Соединение успешно",
    }

    connection_status.save_connection_check("chain-1", result)

    assert connection_status.get_connection_check("chain-1") == result
    assert path.exists()
    assert path.stat().st_mode & 0o777 == 0o600


def test_connection_checks_are_isolated_by_chain(tmp_path, monkeypatch):
    monkeypatch.setattr(
        connection_status,
        "CASCADE_CONNECTION_STATUS",
        tmp_path / "connection_status.json",
    )
    first = {
        "checked_at": "2026-12-14T00:00:00+00:00",
        "success": True,
        "message": "OK",
    }
    second = {
        "checked_at": "2026-12-14T00:01:00+00:00",
        "success": False,
        "message": "Ошибка",
    }

    connection_status.save_connection_check("chain-1", first)
    connection_status.save_connection_check("chain-2", second)

    assert connection_status.get_connection_check("chain-1") == first
    assert connection_status.get_connection_check("chain-2") == second


def test_delete_connection_check(tmp_path, monkeypatch):
    monkeypatch.setattr(
        connection_status,
        "CASCADE_CONNECTION_STATUS",
        tmp_path / "connection_status.json",
    )
    result = {
        "checked_at": "2026-12-14T00:00:00+00:00",
        "success": True,
        "message": "OK",
    }
    connection_status.save_connection_check("chain-1", result)

    connection_status.delete_connection_check("chain-1")

    assert connection_status.get_connection_check("chain-1") is None


@pytest.mark.parametrize(
    "result",
    [
        {},
        {"checked_at": "now", "success": 1, "message": "OK"},
        {"checked_at": "now", "success": True, "message": None},
    ],
)
def test_save_rejects_invalid_result(tmp_path, monkeypatch, result):
    monkeypatch.setattr(
        connection_status,
        "CASCADE_CONNECTION_STATUS",
        tmp_path / "connection_status.json",
    )

    with pytest.raises(ValueError):
        connection_status.save_connection_check("chain-1", result)


def test_load_rejects_corrupted_storage(tmp_path, monkeypatch):
    path = tmp_path / "connection_status.json"
    path.write_text(json.dumps({"schema_version": 99, "checks": {}}))
    monkeypatch.setattr(connection_status, "CASCADE_CONNECTION_STATUS", path)

    with pytest.raises(ValueError, match="Повреждено хранилище"):
        connection_status.load_connection_checks()


@pytest.mark.parametrize("schema_version", [True, 1.0, "1"])
def test_load_rejects_non_integer_schema_version(tmp_path, monkeypatch, schema_version):
    path = tmp_path / "connection_status.json"
    path.write_text(json.dumps({"schema_version": schema_version, "checks": {}}))
    monkeypatch.setattr(connection_status, "CASCADE_CONNECTION_STATUS", path)

    with pytest.raises(ValueError, match="Повреждено хранилище"):
        connection_status.load_connection_checks()


def test_load_rejects_malformed_nested_check(tmp_path, monkeypatch):
    path = tmp_path / "connection_status.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "checks": {
                    "chain-1": {
                        "checked_at": "now",
                        "success": 1,
                        "message": "OK",
                    }
                },
            }
        )
    )
    monkeypatch.setattr(connection_status, "CASCADE_CONNECTION_STATUS", path)

    with pytest.raises(ValueError, match="Повреждена запись"):
        connection_status.load_connection_checks()


@pytest.mark.parametrize(
    "record",
    [
        {
            "checked_at": "not-a-date",
            "success": True,
            "message": "OK",
        },
        {
            "checked_at": "2026-12-25T12:00:00",
            "success": True,
            "message": "OK",
        },
        {
            "checked_at": "2026-12-25T12:00:00+00:00",
            "success": True,
            "message": "x" * 2049,
        },
    ],
)
def test_save_rejects_invalid_check_timestamp_or_message(
    tmp_path, monkeypatch, record
):
    monkeypatch.setattr(
        connection_status,
        "CASCADE_CONNECTION_STATUS",
        tmp_path / "connection_status.json",
    )

    with pytest.raises(ValueError):
        connection_status.save_connection_check("chain-1", record)


def test_save_refuses_to_modify_store_with_corrupt_existing_check(
    tmp_path, monkeypatch
):
    path = tmp_path / "connection_status.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "checks": {
                    "broken": {
                        "checked_at": "not-a-date",
                        "success": True,
                        "message": "OK",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(connection_status, "CASCADE_CONNECTION_STATUS", path)
    before = path.read_text(encoding="utf-8")

    with pytest.raises(ValueError, match="Повреждена запись"):
        connection_status.save_connection_check(
            "chain-1",
            {
                "checked_at": "2026-12-25T12:00:00+00:00",
                "success": True,
                "message": "OK",
            },
        )

    assert path.read_text(encoding="utf-8") == before
