from services.cascade import routing_policy, routing_policy_applier
from services.xray import routing_applier, routing_manager


def test_cascade_routing_policy_adapter_exports_only_public_api():
    expected = {
        "ROUTING_POLICY_PATH",
        "RULE_DEFAULTS",
        "RULE_LABELS",
        "build_policy_rules",
        "build_routing_policy_candidate",
        "client_route_insert_index",
        "ensure_vless_inbound_tags",
        "is_api_route",
        "is_local_fallback_rule",
        "load_routing_policy",
        "mark_policy_applied",
        "restore_routing_policy",
        "set_desired_rule",
    }

    assert set(routing_policy.__all__) == expected
    for name in expected:
        assert getattr(routing_policy, name) is getattr(routing_manager, name)

    assert not hasattr(routing_policy, "deepcopy")
    assert not hasattr(routing_policy, "client_operation_lock")


def test_cascade_routing_policy_applier_adapter_exports_only_public_api():
    expected = {
        "apply_routing_policy",
        "recover_pending_policy_metadata",
    }

    assert set(routing_policy_applier.__all__) == expected
    for name in expected:
        assert getattr(routing_policy_applier, name) is getattr(
            routing_applier,
            name,
        )

    assert not hasattr(routing_policy_applier, "os")
    assert not hasattr(routing_policy_applier, "client_operation_lock")
