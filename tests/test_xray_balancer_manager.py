import copy

import pytest

from services.xray import balancer_manager as manager


@pytest.fixture
def env(monkeypatch):
    config = {
        "inbounds": [{"tag": "in", "protocol": "vless"}],
        "outbounds": [
            {"tag": "proxy-a", "protocol": "freedom"},
            {"tag": "proxy-b", "protocol": "freedom"},
            {"tag": "direct", "protocol": "freedom"},
        ],
        "routing": {
            "rules": [{"type": "field", "balancerTag": "pool"}],
            "balancers": [{"tag": "pool", "selector": ["proxy-"]}],
        },
    }
    calls = []
    monkeypatch.setattr(
        manager.config_manager,
        "load_xray_config",
        lambda: copy.deepcopy(config),
    )
    monkeypatch.setattr(
        manager.config_manager, "validate_xray_config", lambda value: True
    )
    monkeypatch.setattr(
        manager, "apply_xray_config",
        lambda candidate, **kwargs: calls.append((candidate, kwargs))
        or {"changed": candidate != config, "backup": "backup.json"},
    )
    return config, calls


def test_add_balancer_appends_without_touching_other_sections(env):
    original, calls = env
    item = {"tag": "pool2", "selector": ["proxy-a"]}
    result = manager.add_balancer(item)
    candidate, kwargs = calls[0]
    assert candidate["routing"]["balancers"] == [
        original["routing"]["balancers"][0],
        item,
    ]
    assert candidate["outbounds"] == original["outbounds"]
    assert kwargs["expected_config"] == original
    assert kwargs["require_active"] is True
    assert result["operation"] == "add"


def test_add_rejects_missing_selector_target_and_duplicate_tag(env):
    _original, calls = env
    with pytest.raises(ValueError, match="не соответствует"):
        manager.add_balancer({"tag": "pool2", "selector": ["missing"]})
    with pytest.raises(ValueError, match="уже существует"):
        manager.add_balancer({"tag": "pool", "selector": ["proxy-"]})
    assert calls == []


def test_update_preserves_balancer_tag_and_checks_stale_config(env):
    original, calls = env
    replacement = {"tag": "pool", "selector": ["proxy-a"], "fallbackTag": "direct"}
    result = manager.update_balancer("pool", replacement, expected_config=original)
    assert calls[0][0]["routing"]["balancers"][0] == replacement
    assert result["operation"] == "update"
    with pytest.raises(ValueError, match="изменилась"):
        manager.update_balancer("pool", replacement, expected_config={})
    assert len(calls) == 1


def test_remove_is_blocked_while_routing_rule_references_balancer(env):
    _original, calls = env
    with pytest.raises(ValueError, match="используется routing rules"):
        manager.remove_balancer("pool")
    assert calls == []


def test_remove_unreferenced_balancer_is_transactional(env):
    original, calls = env
    original["routing"]["rules"] = []
    manager.config_manager.load_xray_config = lambda: copy.deepcopy(original)
    result = manager.remove_balancer("pool", expected_config=original)
    candidate, kwargs = calls[0]
    assert candidate["routing"]["balancers"] == []
    assert kwargs["expected_config"] == original
    assert result["operation"] == "remove"


def test_failed_config_validation_never_applies(env, monkeypatch):
    _original, calls = env
    monkeypatch.setattr(
        manager.config_manager, "validate_xray_config", lambda _value: False
    )
    with pytest.raises(ValueError, match="не прошёл проверку"):
        manager.add_balancer({"tag": "pool2", "selector": ["proxy-a"]})
    assert calls == []
