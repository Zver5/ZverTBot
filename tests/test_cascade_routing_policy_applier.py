import json

import pytest

from services.xray import config_transaction
from services.xray import routing_applier as routing_policy_applier
from services.xray import routing_manager as routing_policy
from services.xray import routing_rule_registry as rule_registry


def _config():
    return {
        "inbounds": [
            {
                "tag": "vless-in",
                "protocol": "vless",
                "settings": {"clients": [{"id": "uuid-1", "email": "alice"}]},
            },
            {"tag": "api", "protocol": "dokodemo-door"},
        ],
        "outbounds": [
            {"tag": "direct", "protocol": "freedom"},
            {"tag": "block", "protocol": "blackhole"},
        ],
        "routing": {
            "rules": [{"type": "field", "inboundTag": ["api"], "outboundTag": "api"}]
        },
    }


@pytest.fixture
def apply_environment(tmp_path, monkeypatch):
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(_config()), encoding="utf-8")
    policy_path = tmp_path / "policy.json"
    monkeypatch.setattr(routing_policy, "ROUTING_POLICY_PATH", policy_path)
    monkeypatch.setattr(
        rule_registry,
        "ROUTING_RULE_REGISTRY_PATH",
        tmp_path / "routing-rules.json",
    )
    monkeypatch.setattr(
        routing_policy_applier,
        "_POLICY_COMMIT_JOURNAL",
        tmp_path / "policy-commit-journal.json",
    )
    monkeypatch.setattr(routing_policy_applier.config_manager, "XRAY_CONF", config_path)

    state = {"config": _config(), "restarts": 0}
    monkeypatch.setattr(
        routing_policy_applier.config_manager,
        "load_xray_config",
        lambda: json.loads(json.dumps(state["config"])),
    )
    monkeypatch.setattr(
        routing_policy_applier.config_manager,
        "validate_xray_config",
        lambda candidate: True,
    )

    def save(candidate):
        if not routing_policy_applier.config_manager.validate_xray_config(candidate):
            raise ValueError("Новая политика не прошла проверку Xray")
        state["config"] = json.loads(json.dumps(candidate))
        config_path.write_text(json.dumps(candidate), encoding="utf-8")

    monkeypatch.setattr(
        routing_policy_applier.config_manager,
        "save_xray_config",
        save,
    )
    monkeypatch.setattr(
        config_transaction,
        "get_service_state",
        lambda service: "active",
    )

    def restart(service):
        state["restarts"] += 1

    monkeypatch.setattr(config_transaction, "restart_service", restart)
    return state, config_path


def test_apply_routing_policy_rebuilds_rules_and_persists_applied_state(
    apply_environment,
):
    state, config_path = apply_environment
    result = routing_policy_applier.apply_routing_policy()

    assert result["changed"] is True
    assert state["restarts"] == 1
    rules = state["config"]["routing"]["rules"]
    assert rules[0]["outboundTag"] == "api"
    assert rules[1]["domain"] == ["geosite:category-ads-all"]
    assert rules[2]["protocol"] == ["bittorrent"]
    assert rules[3]["ip"] == ["geoip:ru"]
    assert rules[4]["domain"] == [
        r"regexp:.*\.ru$",
        r"regexp:.*\.su$",
        r"regexp:.*\.xn--p1ai$",
    ]
    applied = routing_policy.load_routing_policy()["applied"]
    assert applied == routing_policy.RULE_DEFAULTS
    assert config_path.exists()


def test_apply_routing_policy_refuses_inactive_xray(apply_environment, monkeypatch):
    monkeypatch.setattr(
        config_transaction,
        "get_service_state",
        lambda service: "inactive",
    )
    with pytest.raises(RuntimeError, match="не активен"):
        routing_policy_applier.apply_routing_policy()


def test_apply_routing_policy_rolls_back_if_restart_fails(
    apply_environment, monkeypatch
):
    state, config_path = apply_environment
    original = config_path.read_text(encoding="utf-8")

    def fail_once(service):
        state["restarts"] += 1
        if state["restarts"] == 1:
            raise RuntimeError("restart failed")

    monkeypatch.setattr(config_transaction, "restart_service", fail_once)
    with pytest.raises(RuntimeError, match="исходная конфигурация восстановлена"):
        routing_policy_applier.apply_routing_policy()

    assert config_path.read_text(encoding="utf-8") == original
    applied = routing_policy.load_routing_policy()["applied"]
    assert applied != routing_policy.RULE_DEFAULTS


def test_apply_routing_policy_rejects_invalid_candidate(apply_environment, monkeypatch):
    monkeypatch.setattr(
        routing_policy_applier.config_manager,
        "validate_xray_config",
        lambda candidate: False,
    )
    with pytest.raises(ValueError, match="не прошла проверку"):
        routing_policy_applier.apply_routing_policy()



def test_apply_routing_policy_registers_only_its_active_rules(apply_environment):
    state, _config_path = apply_environment

    routing_policy_applier.apply_routing_policy()

    registry = rule_registry.load_rule_registry()
    entries = registry["rules"]
    expected_rules = [
        rule for _key, rule in routing_policy.build_policy_rules(
            routing_policy.RULE_DEFAULTS
        )
    ]
    assert [entry["owner"] for entry in entries] == [
        "global_policy"
    ] * len(expected_rules)
    assert [entry["fingerprint"] for entry in entries] == [
        rule_registry.rule_fingerprint(rule) for rule in expected_rules
    ]
    assert state["restarts"] == 1


def test_policy_metadata_failure_restores_registry_and_xray_config(
    apply_environment, monkeypatch
):
    state, config_path = apply_environment
    before_config = config_path.read_text(encoding="utf-8")
    before_registry = rule_registry.load_rule_registry()

    def fail_commit(_desired):
        raise RuntimeError("policy metadata write failed")

    monkeypatch.setattr(routing_policy_applier, "mark_policy_applied", fail_commit)

    with pytest.raises(RuntimeError, match="policy metadata write failed"):
        routing_policy_applier.apply_routing_policy()

    assert config_path.read_text(encoding="utf-8") == before_config
    assert rule_registry.load_rule_registry() == before_registry
    assert state["restarts"] == 2


def test_apply_unchanged_config_still_reconciles_registry(apply_environment):
    state, _config_path = apply_environment
    routing_policy_applier.apply_routing_policy()
    state["restarts"] = 0

    result = routing_policy_applier.apply_routing_policy()

    assert result["changed"] is False
    assert state["restarts"] == 0
    assert len(rule_registry.load_rule_registry()["rules"]) == len(
        routing_policy.build_policy_rules(routing_policy.RULE_DEFAULTS)
    )



def test_pending_commit_journal_replays_metadata_on_next_policy_read(
    apply_environment, monkeypatch, tmp_path
):
    state, _config_path = apply_environment
    from data.storage import _save_json

    journal_path = tmp_path / "policy-commit-journal.json"
    monkeypatch.setattr(
        routing_policy_applier, "_POLICY_COMMIT_JOURNAL", journal_path
    )
    policy_before = routing_policy.load_routing_policy()
    registry_before = rule_registry.load_rule_registry()
    desired = dict(routing_policy.RULE_DEFAULTS)
    # A pending commit is recoverable only when the corresponding Xray
    # candidate is already the live config (the transaction passed health).
    committed_config = routing_policy.build_routing_policy_candidate(
        state["config"],
        desired,
    )
    state["config"] = committed_config
    _config_path.write_text(json.dumps(committed_config), encoding="utf-8")
    _save_json(
        str(journal_path),
        {
            "schema_version": routing_policy_applier._JOURNAL_SCHEMA_VERSION,
            "decision": "commit",
            "desired": desired,
            "registry_before": registry_before,
            "policy_before": policy_before,
        },
    )

    recovered = routing_policy.load_routing_policy()

    assert recovered["applied"] == desired
    assert all(
        entry["owner"] == "global_policy"
        for entry in rule_registry.load_rule_registry()["rules"]
    )
    assert not journal_path.exists()
    assert state["restarts"] == 0


def test_pending_rollback_journal_restores_both_metadata_stores(
    apply_environment, monkeypatch, tmp_path
):
    from data.storage import _save_json

    journal_path = tmp_path / "policy-commit-journal.json"
    monkeypatch.setattr(
        routing_policy_applier, "_POLICY_COMMIT_JOURNAL", journal_path
    )
    policy_before = routing_policy.load_routing_policy()
    registry_before = rule_registry.load_rule_registry()
    _save_json(
        str(journal_path),
        {
            "schema_version": routing_policy_applier._JOURNAL_SCHEMA_VERSION,
            "decision": "rollback",
            "desired": dict(routing_policy.RULE_DEFAULTS),
            "registry_before": registry_before,
            "policy_before": policy_before,
        },
    )
    rule_registry.sync_owner_rules(
        [{"type": "field", "domain": ["example.org"], "outboundTag": "direct"}],
        "global_policy",
    )
    routing_policy.mark_policy_applied(dict(routing_policy.RULE_DEFAULTS))

    restored = routing_policy.load_routing_policy()

    assert restored == policy_before
    assert rule_registry.load_rule_registry() == registry_before
    assert not journal_path.exists()

def test_failed_rollback_journal_write_recovers_after_config_rollback(
    apply_environment, monkeypatch
):
    state, config_path = apply_environment
    before_config = config_path.read_text(encoding="utf-8")
    before_registry = rule_registry.load_rule_registry()
    before_policy = routing_policy.load_routing_policy()

    from data import storage

    real_save_json = storage._save_json

    def fail_rollback_decision(path, data):
        if (
            path == str(routing_policy_applier._POLICY_COMMIT_JOURNAL)
            and data.get("decision") == "rollback"
        ):
            raise OSError("simulated journal write failure")
        return real_save_json(path, data)

    monkeypatch.setattr(routing_policy_applier, "_save_json", fail_rollback_decision)
    monkeypatch.setattr(
        routing_policy_applier,
        "mark_policy_applied",
        lambda _desired: (_ for _ in ()).throw(
            RuntimeError("simulated policy metadata failure")
        ),
    )

    with pytest.raises(RuntimeError, match="исходная конфигурация восстановлена"):
        routing_policy_applier.apply_routing_policy()

    assert config_path.read_text(encoding="utf-8") == before_config
    assert routing_policy_applier._POLICY_COMMIT_JOURNAL.exists()

    # config_transaction restores the file; keep the mocked config reader in
    # sync with that restored on-disk state before exercising recovery.
    state["config"] = json.loads(before_config)

    # The durable commit intent must not replay against the restored config.
    monkeypatch.setattr(
        routing_policy_applier,
        "mark_policy_applied",
        routing_policy.mark_policy_applied,
    )
    recovered = routing_policy.load_routing_policy()

    assert recovered == before_policy
    assert rule_registry.load_rule_registry() == before_registry
    assert not routing_policy_applier._POLICY_COMMIT_JOURNAL.exists()
    assert state["restarts"] == 2



@pytest.mark.parametrize("schema_version", [True, 1.0, "1"])
def test_policy_commit_journal_rejects_non_integer_schema_version(
    apply_environment, monkeypatch, tmp_path, schema_version
):
    journal_path = tmp_path / "policy-commit-journal.json"
    monkeypatch.setattr(
        routing_policy_applier, "_POLICY_COMMIT_JOURNAL", journal_path
    )
    journal_path.write_text(
        json.dumps(
            {
                "schema_version": schema_version,
                "decision": "rollback",
                "desired": {},
                "registry_before": {},
                "policy_before": {},
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(RuntimeError, match="повреждён"):
        routing_policy_applier._read_commit_journal()


def test_policy_commit_journal_rejects_symlink(
    apply_environment, monkeypatch, tmp_path
):
    journal_path = tmp_path / "policy-commit-journal.json"
    target = tmp_path / "target.json"
    target.write_text("{}", encoding="utf-8")
    journal_path.symlink_to(target)
    monkeypatch.setattr(
        routing_policy_applier, "_POLICY_COMMIT_JOURNAL", journal_path
    )

    with pytest.raises(RuntimeError, match="символьной ссылкой"):
        routing_policy_applier._read_commit_journal()
