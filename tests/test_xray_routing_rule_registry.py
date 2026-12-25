import copy

import pytest

from services.xray import routing_rule_registry as registry


def _rule(tag="direct"):
    return {"type": "field", "domain": [f"domain:{tag}"], "outboundTag": tag}


@pytest.fixture
def registry_env(tmp_path, monkeypatch):
    monkeypatch.setattr(
        registry,
        "ROUTING_RULE_REGISTRY_PATH",
        tmp_path / "xray_routing_rules.json",
    )
    return registry.ROUTING_RULE_REGISTRY_PATH


def test_rule_fingerprint_is_stable_across_object_key_order():
    first = {"type": "field", "outboundTag": "direct"}
    second = {"outboundTag": "direct", "type": "field"}

    assert registry.rule_fingerprint(first) == registry.rule_fingerprint(second)


@pytest.mark.parametrize("rule", [{}, [], None])
def test_rule_fingerprint_rejects_invalid_rules(rule):
    with pytest.raises(ValueError, match="непустым объектом"):
        registry.rule_fingerprint(rule)


def test_register_rule_persists_id_owner_priority_and_fingerprint(registry_env):
    rule = _rule()
    original = copy.deepcopy(rule)

    entry = registry.register_rule(
        rule,
        "global_policy",
        priority=20,
        rule_id="rule-ru-direct",
    )

    assert entry == {
        "id": "rule-ru-direct",
        "owner": "global_policy",
        "priority": 20,
        "fingerprint": registry.rule_fingerprint(rule),
    }
    assert registry.load_rule_registry()["rules"] == [entry]
    assert rule == original


def test_register_rejects_duplicate_id_and_duplicate_rule(registry_env):
    rule = _rule()
    registry.register_rule(rule, "manual", rule_id="rule-1")

    with pytest.raises(ValueError, match="ID правила уже зарегистрирован"):
        registry.register_rule(_rule("block"), "manual", rule_id="rule-1")

    with pytest.raises(ValueError, match="уже зарегистрировано"):
        registry.register_rule(rule, "another_owner", rule_id="rule-2")


def test_update_metadata_keeps_stable_id(registry_env):
    registry.register_rule(_rule(), "cascade", rule_id="stable-rule")

    updated = registry.update_rule_metadata(
        "stable-rule",
        _rule("proxy"),
        owner="server",
        priority=5,
    )

    assert updated["id"] == "stable-rule"
    assert updated["owner"] == "server"
    assert updated["priority"] == 5
    assert updated["fingerprint"] == registry.rule_fingerprint(_rule("proxy"))


def test_update_and_unregister_reject_unknown_id(registry_env):
    with pytest.raises(KeyError, match="не найдено"):
        registry.update_rule_metadata("missing", _rule())

    with pytest.raises(KeyError, match="не найдено"):
        registry.unregister_rule("missing")


def test_unregister_removes_only_registry_metadata(registry_env):
    entry = registry.register_rule(_rule(), "manual", rule_id="rule-1")

    result = registry.unregister_rule(entry["id"])

    assert result["rules"] == []
    assert registry.ROUTING_RULE_REGISTRY_PATH.exists()


def test_reconcile_reports_matches_missing_ambiguous_and_unregistered(
    registry_env,
):
    matched_rule = _rule("direct")
    missing_rule = _rule("missing")
    ambiguous_rule = _rule("ambiguous")
    registry.register_rule(matched_rule, "global", rule_id="matched")
    registry.register_rule(missing_rule, "manual", rule_id="missing")
    registry.register_rule(ambiguous_rule, "cascade", rule_id="ambiguous")

    result = registry.reconcile_rule_registry(
        [
            matched_rule,
            ambiguous_rule,
            copy.deepcopy(ambiguous_rule),
            _rule("unregistered"),
        ]
    )

    assert [item["id"] for item in result["matched"]] == ["matched"]
    assert [item["id"] for item in result["missing"]] == ["missing"]
    assert result["ambiguous"][0]["id"] == "ambiguous"
    assert result["ambiguous"][0]["active_indexes"] == [1, 2]
    assert result["unregistered_indexes"] == [3]


def test_reconcile_rejects_invalid_active_rules(registry_env):
    with pytest.raises(ValueError, match="некорректный формат"):
        registry.reconcile_rule_registry([_rule(), "not-a-rule"])


def test_load_rejects_corrupted_registry_schema(registry_env):
    registry.ROUTING_RULE_REGISTRY_PATH.write_text(
        '{"schema_version": 99, "rules": []}',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Повреждён реестр"):
        registry.load_rule_registry()



def test_plan_rule_removal_only_removes_owned_rule(registry_env):
    first = _rule("direct")
    unrelated = _rule("proxy")
    registry.register_rule(first, "global_policy", rule_id="owned-rule")

    plan = registry.plan_rule_removal(
        [first, unrelated],
        "owned-rule",
        requester="global_policy",
    )

    assert plan["rules"] == [unrelated]
    assert plan["index"] == 0
    assert plan["id"] == "owned-rule"
    assert plan["owner"] == "global_policy"
    assert plan["priority"] == 100
    assert [first, unrelated] == [first, unrelated]


def test_plan_rule_removal_rejects_another_owner(registry_env):
    rule = _rule()
    registry.register_rule(rule, "cascade", rule_id="cascade-rule")

    with pytest.raises(PermissionError, match="принадлежит компоненту"):
        registry.plan_rule_removal(
            [rule],
            "cascade-rule",
            requester="global_policy",
        )


def test_plan_rule_removal_fails_closed_for_missing_or_ambiguous_rule(
    registry_env,
):
    rule = _rule()
    registry.register_rule(rule, "manual", rule_id="manual-rule")

    with pytest.raises(ValueError, match="отсутствует"):
        registry.plan_rule_removal(
            [],
            "manual-rule",
            requester="manual",
        )

    with pytest.raises(ValueError, match="неоднозначно"):
        registry.plan_rule_removal(
            [rule, copy.deepcopy(rule)],
            "manual-rule",
            requester="manual",
        )


def test_plan_rule_update_preserves_position_and_checks_owner(registry_env):
    original = _rule("direct")
    replacement = _rule("proxy")
    unrelated = _rule("block")
    registry.register_rule(original, "global_policy", rule_id="policy-rule")

    plan = registry.plan_rule_update(
        [unrelated, original],
        "policy-rule",
        replacement,
        requester="global_policy",
    )

    assert plan["rules"] == [unrelated, replacement]
    assert plan["index"] == 1
    assert plan["id"] == "policy-rule"
    assert plan["owner"] == "global_policy"


def test_plan_rule_update_rejects_duplicate_registered_target(registry_env):
    original = _rule("direct")
    target = _rule("proxy")
    registry.register_rule(original, "manual", rule_id="first")
    registry.register_rule(target, "manual", rule_id="second")

    with pytest.raises(ValueError, match="уже зарегистрировано"):
        registry.plan_rule_update(
            [original],
            "first",
            target,
            requester="manual",
        )



def test_sync_owner_rules_preserves_ids_and_removes_disabled_metadata(registry_env):
    first = _rule("direct")
    second = _rule("proxy")
    obsolete = _rule("block")
    first_entry = registry.register_rule(
        first, "global_policy", rule_id="stable-direct"
    )
    registry.register_rule(second, "global_policy", rule_id="stable-proxy")
    registry.register_rule(obsolete, "global_policy", rule_id="obsolete")
    foreign = registry.register_rule(
        _rule("foreign"), "manual", rule_id="foreign-rule"
    )

    synced = registry.sync_owner_rules(
        [first, _rule("new")],
        "global_policy",
        priority_start=20,
    )

    assert [entry["id"] for entry in synced][0] == first_entry["id"]
    assert [entry["priority"] for entry in synced] == [20, 21]
    assert all(entry["id"] != "obsolete" for entry in synced)
    all_entries = registry.load_rule_registry()["rules"]
    assert foreign in all_entries
    assert {entry["id"] for entry in all_entries} == {
        "stable-direct",
        "foreign-rule",
        synced[1]["id"],
    }


def test_sync_owner_rules_rejects_rule_owned_by_another_component(registry_env):
    rule = _rule("direct")
    registry.register_rule(rule, "manual", rule_id="manual-rule")

    with pytest.raises(ValueError, match="принадлежит другому компоненту"):
        registry.sync_owner_rules([rule], "global_policy")

    assert registry.load_rule_registry()["rules"][0]["owner"] == "manual"


def test_sync_owner_rules_rejects_duplicate_rules_and_invalid_priority(
    registry_env,
):
    rule = _rule("direct")

    with pytest.raises(ValueError, match="повторяющиеся"):
        registry.sync_owner_rules([rule, copy.deepcopy(rule)], "global_policy")

    with pytest.raises(ValueError, match="целым числом"):
        registry.sync_owner_rules([rule], "global_policy", priority_start=True)



@pytest.mark.parametrize(
    "operation",
    ["register", "sync", "update"],
)
def test_owner_identifiers_reject_surrounding_whitespace(
    registry_env, operation
):
    rule = _rule()
    if operation == "register":
        with pytest.raises(ValueError, match="пробелы по краям"):
            registry.register_rule(rule, " manual ")
    elif operation == "sync":
        with pytest.raises(ValueError, match="пробелы по краям"):
            registry.sync_owner_rules([rule], " manual ")
    else:
        registry.register_rule(rule, "manual", rule_id="stable")
        with pytest.raises(ValueError, match="пробелы по краям"):
            registry.update_rule_metadata(
                "stable", _rule("proxy"), owner=" manual "
            )

    if operation == "update":
        assert registry.load_rule_registry()["rules"][0]["owner"] == "manual"
    else:
        assert registry.load_rule_registry()["rules"] == []


def test_registry_rejects_noncanonical_stored_owner(registry_env):
    registry.ROUTING_RULE_REGISTRY_PATH.write_text(
        (
            '{"schema_version":1,"rules":[{"id":"stable","owner":" manual ",'
            '"priority":10,"fingerprint":"'
            + registry.rule_fingerprint(_rule())
            + '"}]}'
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="пробелы по краям"):
        registry.load_rule_registry()


def test_owned_rule_plans_reject_noncanonical_requester(registry_env):
    rule = _rule()
    registry.register_rule(rule, "manual", rule_id="stable")

    with pytest.raises(ValueError, match="пробелы по краям"):
        registry.plan_rule_removal(
            [rule], "stable", requester=" manual "
        )


def test_registry_rejects_duplicate_fingerprints(registry_env):
    fingerprint = registry.rule_fingerprint(_rule())
    registry.ROUTING_RULE_REGISTRY_PATH.write_text(
        (
            '{"schema_version":1,"rules":['
            '{"id":"first","owner":"manual","priority":10,"fingerprint":"'
            + fingerprint
            + '"},'
            '{"id":"second","owner":"cascade","priority":20,"fingerprint":"'
            + fingerprint
            + '"}]}'
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Повторяющийся fingerprint"):
        registry.load_rule_registry()


def test_registry_rejects_noncanonical_rule_ids(registry_env):
    fingerprint = registry.rule_fingerprint(_rule())
    registry.ROUTING_RULE_REGISTRY_PATH.write_text(
        (
            '{"schema_version":1,"rules":[{"id":" stable ","owner":"manual",'
            '"priority":10,"fingerprint":"'
            + fingerprint
            + '"}]}'
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="ID правила"):
        registry.load_rule_registry()


def test_register_rule_rejects_noncanonical_explicit_id(registry_env):
    with pytest.raises(ValueError, match="пробелы по краям"):
        registry.register_rule(_rule(), "manual", rule_id=" stable ")

    assert registry.load_rule_registry()["rules"] == []



def test_registry_rejects_boolean_schema_version(registry_env):
    registry.ROUTING_RULE_REGISTRY_PATH.write_text(
        '{"schema_version": true, "rules": []}',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Повреждён реестр"):
        registry.load_rule_registry()
