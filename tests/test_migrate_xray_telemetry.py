import scripts.migrate_xray_telemetry as migration


def _setup_migration(monkeypatch, tmp_path, current, normalized):
    config_path = tmp_path / "config.json"
    config_path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(migration, "XRAY_CONF", config_path)
    monkeypatch.setattr(migration.shutil, "which", lambda _: "/usr/local/bin/xray")
    monkeypatch.setattr(migration, "load_xray_config", lambda: current)
    monkeypatch.setattr(migration, "get_xray_readiness", lambda _: (True, []))
    monkeypatch.setattr(migration, "normalize_xray_api_config", lambda _: normalized)
    return config_path


def test_migrate_updates_config_through_shared_transaction(monkeypatch, tmp_path):
    current = {"old": True}
    normalized = {"new": True}
    _setup_migration(monkeypatch, tmp_path, current, normalized)
    calls = []

    def apply(candidate, **kwargs):
        calls.append((candidate, kwargs))
        return {"changed": True, "backup": "backup.json"}

    monkeypatch.setattr(
        migration.config_transaction,
        "apply_xray_config",
        apply,
    )
    monkeypatch.setattr(
        migration,
        "get_service_state",
        lambda _service: "active",
    )

    assert migration.migrate() is True
    assert calls == [
        (
            normalized,
            {
                "expected_config": current,
                "service_policy": "preserve",
            },
        )
    ]


def test_migrate_skips_template_and_defers_restart(monkeypatch, tmp_path):
    config_path = tmp_path / "config.json"
    config_path.write_text("{}", encoding="utf-8")

    monkeypatch.setattr(migration, "XRAY_CONF", config_path)
    monkeypatch.setattr(migration.shutil, "which", lambda _: "/usr/local/bin/xray")
    monkeypatch.setattr(migration, "load_xray_config", lambda: {})
    monkeypatch.setattr(
        migration,
        "get_xray_readiness",
        lambda _: (False, ["privateKey is missing"]),
    )
    monkeypatch.setattr(
        migration.config_transaction,
        "apply_xray_config",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("invalid template must not be applied")
        ),
    )
    monkeypatch.setattr(
        migration,
        "restart_xray",
        lambda: (_ for _ in ()).throw(
            AssertionError("invalid template must not be restarted")
        ),
    )

    assert migration.migrate(restart_requested=True) is False


def test_migrate_propagates_transaction_failure(monkeypatch, tmp_path):
    current = {"old": True}
    normalized = {"new": True}
    _setup_migration(monkeypatch, tmp_path, current, normalized)
    monkeypatch.setattr(
        migration,
        "get_service_state",
        lambda _service: "active",
    )
    monkeypatch.setattr(
        migration.config_transaction,
        "apply_xray_config",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            ValueError("validation failed")
        ),
    )

    try:
        migration.migrate()
    except ValueError as exc:
        assert "validation failed" in str(exc)
    else:
        raise AssertionError("Expected transaction failure")


def test_migrate_is_idempotent(monkeypatch, tmp_path):
    config = {"already": "normalized"}
    _setup_migration(monkeypatch, tmp_path, config, config)
    monkeypatch.setattr(
        migration.config_transaction,
        "apply_xray_config",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("unchanged config must not be applied")
        ),
    )

    assert migration.migrate() is False


def test_restart_requested_restarts_active_xray_when_config_is_unchanged(
    monkeypatch, tmp_path
):
    config = {"already": "normalized"}
    _setup_migration(monkeypatch, tmp_path, config, config)
    calls = []
    monkeypatch.setattr(
        migration,
        "get_service_state",
        lambda _service: "active",
    )
    monkeypatch.setattr(
        migration,
        "restart_service",
        lambda service: calls.append(service),
    )

    assert migration.migrate(restart_requested=True) is False
    assert calls == ["xray"]


def test_migrate_skips_when_xray_binary_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(migration, "XRAY_CONF", tmp_path / "missing.json")
    monkeypatch.setattr(migration.shutil, "which", lambda _: None)

    assert migration.migrate(restart_requested=True) is False
