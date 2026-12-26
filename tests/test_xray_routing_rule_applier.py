import copy

import pytest

from services.xray import routing_rule_applier as applier
from services.xray import routing_rule_registry as registry


def _rule(tag):
    return {"type": "field", "domain": [f"domain:{tag}"], "outboundTag": tag}


@pytest.fixture
def applier_env(tmp_path, monkeypatch):
    monkeypatch.setattr(
        registry,
        "ROUTING_RULE_REGISTRY_PATH",
        tmp_path / "xray_routing_rules.json",
    )
    original = {
        "inbounds": [{"tag": "in", "protocol": "vless"}],
        "outbounds": [
            {"tag": "direct", "protocol": "freedom"},
            {"tag": "proxy", "protocol": "freedom"},
            {"tag": "new", "protocol": "freedom"},
        ],
        "routing": {"rules": [_rule("direct"), _rule("proxy")]},
        "dns": {"servers": ["1.1.1.1"]},
    }
    active = copy.deepcopy(original)
    monkeypatch.setattr(
        applier.config_manager,
        "load_xray_config",
        lambda: copy.deepcopy(active),
    )
    monkeypatch.setattr(
        applier.config_manager,
        "validate_xray_config",
        lambda candidate: isinstance(candidate, dict),
    )
    calls = []

    def apply(candidate, **kwargs):
        calls.append((copy.deepcopy(candidate), kwargs))
        if kwargs.get("on_commit") is not None:
            kwargs["on_commit"]()
        return {"changed": candidate != original, "backup": "backup.json"}

    monkeypatch.setattr(applier, "apply_xray_config", apply)
    return original, calls


def test_update_owned_rule_applies_only_replacement_and_commits_metadata(
    applier_env,
):
    original, calls = applier_env
    old_rule = _rule("direct")
    new_rule = _rule("new")
    registry.register_rule(old_rule, "global_policy", rule_id="policy-rule")

    result = applier.update_owned_routing_rule(
        "policy-rule",
        new_rule,
        requester="global_policy",
    )

    candidate, kwargs = calls[0]
    assert candidate["routing"]["rules"] == [new_rule, _rule("proxy")]
    assert candidate["dns"] == original["dns"]
    assert kwargs["expected_config"] == original
    assert kwargs["require_active"] is True
    assert registry.load_rule_registry()["rules"][0]["fingerprint"] == (
        registry.rule_fingerprint(new_rule)
    )
    assert result["operation"] == "update"
    assert result["index"] == 0
    assert result["changed"] is True


def test_remove_owned_rule_preserves_unrelated_rules_and_unregisters(
    applier_env,
):
    _original, calls = applier_env
    owned = _rule("direct")
    registry.register_rule(owned, "manual", rule_id="manual-rule")

    result = applier.remove_owned_routing_rule(
        "manual-rule",
        requester="manual",
    )

    candidate, _kwargs = calls[0]
    assert candidate["routing"]["rules"] == [_rule("proxy")]
    assert registry.load_rule_registry()["rules"] == []
    assert result["operation"] == "remove"
    assert result["index"] == 0


def test_owned_rule_applier_rejects_wrong_owner_before_config_apply(applier_env):
    _original, calls = applier_env
    rule = _rule("direct")
    registry.register_rule(rule, "cascade", rule_id="cascade-rule")

    with pytest.raises(PermissionError, match="принадлежит компоненту"):
        applier.remove_owned_routing_rule(
            "cascade-rule",
            requester="global_policy",
        )

    assert calls == []


def test_owned_rule_applier_does_not_commit_metadata_when_config_apply_fails(
    applier_env, monkeypatch
):
    _original, calls = applier_env
    old_rule = _rule("direct")
    registry.register_rule(old_rule, "manual", rule_id="manual-rule")

    def fail_apply(candidate, **kwargs):
        calls.append((candidate, kwargs))
        raise RuntimeError("Xray transaction failed")

    monkeypatch.setattr(applier, "apply_xray_config", fail_apply)

    with pytest.raises(RuntimeError, match="transaction failed"):
        applier.update_owned_routing_rule(
            "manual-rule",
            _rule("new"),
            requester="manual",
        )

    assert registry.load_rule_registry()["rules"][0]["fingerprint"] == (
        registry.rule_fingerprint(old_rule)
    )


def test_add_owned_rule_applies_config_then_registers_owner(applier_env):
    original, calls = applier_env
    new_rule = _rule("new")

    result = applier.add_owned_routing_rule(
        new_rule,
        requester="manual",
        priority=35,
        index=1,
    )

    candidate, kwargs = calls[0]
    assert candidate["routing"]["rules"] == [
        _rule("direct"),
        new_rule,
        _rule("proxy"),
    ]
    assert candidate["dns"] == original["dns"]
    assert kwargs["expected_config"] == original
    assert kwargs["require_active"] is True
    assert result["operation"] == "add"
    assert result["owner"] == "manual"
    assert result["priority"] == 35
    assert result["index"] == 1
    entry = registry.load_rule_registry()["rules"][0]
    assert entry["id"] == result["rule_id"]
    assert entry["owner"] == "manual"
    assert entry["priority"] == 35
    assert entry["fingerprint"] == registry.rule_fingerprint(new_rule)


def test_add_owned_rule_rejects_duplicate_active_rule_before_apply(applier_env):
    _original, calls = applier_env

    with pytest.raises(ValueError, match="уже присутствует"):
        applier.add_owned_routing_rule(
            _rule("direct"),
            requester="manual",
        )

    assert calls == []
    assert registry.load_rule_registry()["rules"] == []


def test_add_owned_rule_rejects_invalid_position_and_owner(applier_env):
    _original, calls = applier_env

    with pytest.raises(ValueError, match="Позиция правила"):
        applier.add_owned_routing_rule(
            _rule("new"),
            requester="manual",
            index=True,
        )
    with pytest.raises(ValueError, match="Инициатор"):
        applier.add_owned_routing_rule(
            _rule("new"),
            requester=" manual ",
        )

    assert calls == []


def test_add_owned_rule_does_not_register_when_config_apply_fails(
    applier_env, monkeypatch
):
    _original, calls = applier_env

    def fail_apply(candidate, **kwargs):
        calls.append((candidate, kwargs))
        raise RuntimeError("Xray transaction failed")

    monkeypatch.setattr(applier, "apply_xray_config", fail_apply)

    with pytest.raises(RuntimeError, match="transaction failed"):
        applier.add_owned_routing_rule(
            _rule("new"),
            requester="manual",
        )

    assert registry.load_rule_registry()["rules"] == []



@pytest.mark.parametrize(
    ("rule", "message"),
    [
        (_rule("missing-outbound"), "отсутствующий outbound"),
        (
            {"type": "field", "balancerTag": "missing-balancer"},
            "отсутствующий balancer",
        ),
        (
            {
                "type": "field",
                "inboundTag": ["missing-inbound"],
                "outboundTag": "direct",
            },
            "отсутствующие inbound",
        ),
        (
            {"type": "field", "outboundTag": " direct "},
            "outboundTag не должен содержать пробелы",
        ),
        (
            {"type": "field", "balancerTag": " pool "},
            "balancerTag не должен содержать пробелы",
        ),
        (
            {
                "type": "field",
                "inboundTag": [" in "],
                "outboundTag": "direct",
            },
            "inboundTag не должны содержать пробелы",
        ),
        (
            {
                "type": "field",
                "inboundTag": ["in", ["not-a-tag"]],
                "outboundTag": "direct",
            },
            "inboundTag должен быть строкой",
        ),
        (
            {
                "type": "field",
                "inboundTag": ["in", "in"],
                "outboundTag": "direct",
            },
            "повторяющиеся теги",
        ),
        (
            {"type": "field", "outboundTag": "direct", "balancerTag": "bal"},
            "ровно один",
        ),
    ],
)
def test_add_owned_rule_rejects_dangling_or_invalid_references(
    applier_env, rule, message
):
    _original, calls = applier_env

    with pytest.raises(ValueError, match=message):
        applier.add_owned_routing_rule(rule, requester="manual")

    assert calls == []
    assert registry.load_rule_registry()["rules"] == []


def test_add_owned_rule_accepts_existing_balancer_and_inbound_references(
    applier_env, monkeypatch
):
    original, calls = applier_env
    original["inbounds"].append({"tag": "second-in"})
    original["routing"]["balancers"] = [{"tag": "pool", "selector": ["direct"]}]
    monkeypatch.setattr(
        applier.config_manager,
        "load_xray_config",
        lambda: copy.deepcopy(original),
    )
    rule = {
        "type": "field",
        "inboundTag": ["in", "second-in"],
        "balancerTag": "pool",
    }

    result = applier.add_owned_routing_rule(rule, requester="manual")

    assert result["operation"] == "add"
    assert calls[0][0]["routing"]["rules"][-1] == rule


def test_update_owned_rule_rejects_missing_target_without_applying(applier_env):
    _original, calls = applier_env
    existing = _rule("direct")
    registry.register_rule(existing, "manual", rule_id="manual-rule")

    with pytest.raises(ValueError, match="отсутствующий outbound"):
        applier.update_owned_routing_rule(
            "manual-rule",
            _rule("missing"),
            requester="manual",
        )

    assert calls == []
    assert registry.load_rule_registry()["rules"][0]["fingerprint"] == (
        registry.rule_fingerprint(existing)
    )


def test_update_owned_rule_rejects_duplicate_active_target(applier_env):
    _original, calls = applier_env
    existing = _rule("direct")
    duplicate_target = _rule("proxy")
    registry.register_rule(existing, "manual", rule_id="manual-rule")

    with pytest.raises(ValueError, match="уже присутствует"):
        applier.update_owned_routing_rule(
            "manual-rule",
            duplicate_target,
            requester="manual",
        )

    assert calls == []


def test_move_owned_rule_changes_absolute_order_transactionally(applier_env):
    original, calls = applier_env
    owned = _rule("direct")
    registry.register_rule(owned, "manual", rule_id="manual-rule")

    result = applier.move_owned_routing_rule(
        "manual-rule", 1, requester="manual", expected_config=original
    )

    candidate, kwargs = calls[0]
    assert candidate["routing"]["rules"] == [_rule("proxy"), owned]
    assert kwargs["expected_config"] == original
    assert kwargs["require_active"] is True
    assert result["operation"] == "move"
    assert result["index"] == 1
    assert registry.load_rule_registry()["rules"][0]["id"] == "manual-rule"


def test_move_owned_rule_rejects_wrong_owner_and_invalid_position(applier_env):
    _original, calls = applier_env
    registry.register_rule(_rule("direct"), "other", rule_id="other-rule")

    with pytest.raises(PermissionError):
        applier.move_owned_routing_rule(
            "other-rule", 1, requester="manual"
        )
    with pytest.raises(ValueError, match="Новая позиция"):
        applier.move_owned_routing_rule(
            "other-rule", 99, requester="other"
        )
    assert calls == []


def test_owned_rule_operations_reject_stale_preview(applier_env):
    _original, calls = applier_env
    registry.register_rule(_rule("direct"), "manual", rule_id="manual-rule")

    with pytest.raises(ValueError, match="изменилась"):
        applier.update_owned_routing_rule(
            "manual-rule", _rule("new"), requester="manual",
            expected_config={},
        )
    with pytest.raises(ValueError, match="изменилась"):
        applier.remove_owned_routing_rule(
            "manual-rule", requester="manual", expected_config={},
        )
    with pytest.raises(ValueError, match="изменилась"):
        applier.move_owned_routing_rule(
            "manual-rule", 1, requester="manual", expected_config={},
        )
    with pytest.raises(ValueError, match="изменилась"):
        applier.add_owned_routing_rule(
            _rule("new"), requester="manual", expected_config={},
        )
    assert calls == []


def test_move_owned_rule_cannot_cross_api_or_global_policy(applier_env, monkeypatch):
    original, calls = applier_env
    api_rule = {
        "type": "field",
        "inboundTag": ["api"],
        "outboundTag": "api",
    }
    policy_rule = {
        "type": "field",
        "domain": ["geosite:category-ads-all"],
        "outboundTag": "block",
    }
    original["inbounds"].append({"tag": "api", "protocol": "dokodemo-door"})
    original["outbounds"].append({"tag": "api", "protocol": "freedom"})
    original["outbounds"].append({"tag": "block", "protocol": "blackhole"})
    original["routing"]["rules"] = [
        api_rule,
        policy_rule,
        _rule("direct"),
        _rule("proxy"),
    ]
    monkeypatch.setattr(
        applier.config_manager,
        "load_xray_config",
        lambda: copy.deepcopy(original),
    )
    registry.register_rule(_rule("direct"), "manual", rule_id="manual-rule")

    with pytest.raises(ValueError, match="выше служебного API"):
        applier.move_owned_routing_rule(
            "manual-rule", 0, requester="manual", expected_config=original
        )
    with pytest.raises(ValueError, match="выше служебного API"):
        applier.move_owned_routing_rule(
            "manual-rule", 1, requester="manual", expected_config=original
        )

    assert calls == []


def test_move_owned_rule_keeps_api_and_policy_ahead(applier_env, monkeypatch):
    original, calls = applier_env
    api_rule = {
        "type": "field",
        "inboundTag": ["api"],
        "outboundTag": "api",
    }
    policy_rule = {
        "type": "field",
        "domain": ["geosite:category-ads-all"],
        "outboundTag": "block",
    }
    original["inbounds"].append({"tag": "api", "protocol": "dokodemo-door"})
    original["outbounds"].append({"tag": "api", "protocol": "freedom"})
    original["outbounds"].append({"tag": "block", "protocol": "blackhole"})
    original["routing"]["rules"] = [
        api_rule,
        policy_rule,
        _rule("direct"),
        _rule("proxy"),
    ]
    monkeypatch.setattr(
        applier.config_manager,
        "load_xray_config",
        lambda: copy.deepcopy(original),
    )
    registry.register_rule(_rule("direct"), "manual", rule_id="manual-rule")

    result = applier.move_owned_routing_rule(
        "manual-rule", 3, requester="manual", expected_config=original
    )

    candidate, _kwargs = calls[0]
    assert candidate["routing"]["rules"] == [
        api_rule, policy_rule, _rule("proxy"), _rule("direct")
    ]
    assert result["index"] == 3


def test_global_policy_rule_cannot_be_moved(applier_env):
    original, calls = applier_env
    policy_rule = {
        "type": "field",
        "domain": ["geosite:category-ads-all"],
        "outboundTag": "block",
    }
    registry.register_rule(
        policy_rule, "global_policy", rule_id="policy-rule"
    )

    with pytest.raises(ValueError, match="глобальной политики нельзя перемещать"):
        applier.move_owned_routing_rule(
            "policy-rule", 1, requester="global_policy", expected_config=original
        )

    assert calls == []


@pytest.mark.parametrize("operation", ["add", "update", "remove"])
def test_partial_registry_commit_failure_restores_metadata_snapshot(
    applier_env, monkeypatch, operation
):
    _original, _calls = applier_env
    old_rule = _rule("direct")
    registry.register_rule(old_rule, "manual", rule_id="stable-rule")
    before = registry.load_rule_registry()

    if operation == "add":
        real_commit = registry.register_rule

        def partially_commit(*args, **kwargs):
            real_commit(*args, **kwargs)
            raise OSError("simulated post-write failure")

        monkeypatch.setattr(registry, "register_rule", partially_commit)
        def action():
            return applier.add_owned_routing_rule(
                _rule("new"), requester="manual"
            )
    elif operation == "update":
        real_commit = applier.update_rule_metadata

        def partially_commit(*args, **kwargs):
            real_commit(*args, **kwargs)
            raise OSError("simulated post-write failure")

        monkeypatch.setattr(applier, "update_rule_metadata", partially_commit)
        def action():
            return applier.update_owned_routing_rule(
                "stable-rule", _rule("new"), requester="manual"
            )
    else:
        real_commit = applier.unregister_rule

        def partially_commit(*args, **kwargs):
            real_commit(*args, **kwargs)
            raise OSError("simulated post-write failure")

        monkeypatch.setattr(applier, "unregister_rule", partially_commit)
        def action():
            return applier.remove_owned_routing_rule(
                "stable-rule", requester="manual"
            )

    with pytest.raises(OSError, match="post-write failure"):
        action()

    assert registry.load_rule_registry() == before
