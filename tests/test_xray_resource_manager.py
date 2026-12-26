import copy

import pytest

from services.xray import resource_manager


def _config():
    return {
        "inbounds": [
            {"tag": "vless-main", "protocol": "vless", "settings": {"clients": []}},
            {"tag": "vless-backup", "protocol": "vless", "settings": {"clients": []}},
        ],
        "outbounds": [
            {"tag": "direct", "protocol": "freedom"},
            {"tag": "proxy-main", "protocol": "freedom"},
            {"tag": "proxy-backup", "protocol": "freedom"},
        ],
        "routing": {
            "rules": [
                {
                    "type": "field",
                    "inboundTag": ["vless-main", "vless-backup"],
                    "outboundTag": "direct",
                },
                {"type": "field", "outboundTag": "proxy-main"},
                {"type": "field", "outboundTag": "proxy-backup"},
            ]
        },
    }


@pytest.fixture
def manager_env(monkeypatch):
    original = _config()
    applied = []

    # Resource-manager tests must not read or modify the host firewall.
    # Dedicated firewall tests below install their own transaction doubles.
    monkeypatch.setattr(
        resource_manager.firewall,
        "prepare_xray_ports_change",
        lambda old_ports, new_ports: _FakeFirewallTransaction(),
    )

    monkeypatch.setattr(
        resource_manager.config_manager,
        "load_xray_config",
        lambda: copy.deepcopy(original),
    )
    monkeypatch.setattr(
        resource_manager.config_manager,
        "validate_xray_config",
        lambda candidate: isinstance(candidate, dict),
    )

    def apply(
        candidate, *, expected_config, require_active, on_commit=None
    ):
        applied.append(
            {
                "candidate": copy.deepcopy(candidate),
                "expected_config": copy.deepcopy(expected_config),
                "require_active": require_active,
            }
        )
        if on_commit is not None:
            on_commit()
        return {"changed": candidate != expected_config, "backup": "/backup/config"}

    monkeypatch.setattr(resource_manager, "apply_xray_config", apply)
    return original, applied


def test_add_inbound_is_server_wide_and_preserves_existing_resources(manager_env):
    original, applied = manager_env
    inbound = {
        "tag": "vless-extra",
        "protocol": "vless",
        "settings": {"clients": []},
    }

    result = resource_manager.add_inbound(inbound)

    candidate = applied[0]["candidate"]
    assert [item["tag"] for item in candidate["inbounds"]] == [
        "vless-main",
        "vless-backup",
        "vless-extra",
    ]
    assert candidate["outbounds"] == original["outbounds"]
    assert candidate["routing"] == original["routing"]
    assert original["inbounds"][-1]["tag"] == "vless-backup"
    assert result["resource_type"] == "inbound"
    assert result["tag"] == "vless-extra"
    assert applied[0]["expected_config"] == original
    assert applied[0]["require_active"] is True




def test_add_inbound_rejects_api_reserved_tag(manager_env):
    original, applied = manager_env
    original["api"] = {"tag": "api-future", "services": ["HandlerService"]}

    with pytest.raises(ValueError, match="зарезервирован служебным API"):
        resource_manager.add_inbound({
            "tag": "api-future", "protocol": "dokodemo-door"
        })

    assert applied == []


def test_add_outbound_rejects_cascade_managed_tag(manager_env):
    _original, applied = manager_env

    with pytest.raises(
        ValueError,
        match="зарезервирован системным ресурсом или каскадом",
    ):
        resource_manager.add_outbound({
            "tag": "zvertbot-cascade-newchain", "protocol": "vless"
        })

    assert applied == []

def test_inbound_add_fails_closed_on_noncanonical_existing_tag(
    manager_env,
):
    original, applied = manager_env
    original["inbounds"].append(
        {"tag": " vless-existing ", "protocol": "vless"}
    )

    with pytest.raises(ValueError, match="пробелы по краям"):
        resource_manager.add_inbound(
            {"tag": "vless-extra", "protocol": "vless"}
        )

    assert applied == []


def test_inbound_update_fails_closed_on_noncanonical_existing_tag(
    manager_env,
):
    original, applied = manager_env
    original["inbounds"].append(
        {"tag": " vless-existing ", "protocol": "vless"}
    )

    with pytest.raises(ValueError, match="пробелы по краям"):
        resource_manager.update_inbound(
            "vless-main",
            {"tag": "vless-main", "protocol": "vless"},
        )

    assert applied == []


def test_outbound_add_fails_closed_when_existing_tags_are_ambiguous(
    manager_env,
):
    original, applied = manager_env
    original["outbounds"].append(
        {"tag": "proxy-backup", "protocol": "freedom"}
    )
    original["outbounds"].append(
        {"tag": "proxy-backup", "protocol": "freedom"}
    )

    with pytest.raises(ValueError, match="Дублирующийся тег outbound"):
        resource_manager.add_outbound(
            {"tag": "proxy-extra", "protocol": "freedom"}
        )

    assert applied == []


def test_add_rejects_duplicate_tag_without_applying(manager_env):
    _original, applied = manager_env

    with pytest.raises(ValueError, match="уже существует"):
        resource_manager.add_outbound(
            {"tag": "proxy-main", "protocol": "freedom"}
        )

    assert applied == []


def test_add_inbound_rejects_activation_of_dormant_inbound_route(manager_env):
    original, applied = manager_env
    original["routing"]["rules"].append(
        {
            "type": "field",
            "inboundTag": ["vless-future"],
            "outboundTag": "direct",
        }
    )

    with pytest.raises(ValueError, match="активирует существующие routing rules"):
        resource_manager.add_inbound(
            {"tag": "vless-future", "protocol": "vless"}
        )

    assert applied == []


@pytest.mark.parametrize(
    "dependency",
    [
        "direct_rule",
        "balancer_selector",
        "balancer_rule",
        "balancer_fallback",
        "proxy_settings",
        "observatory",
        "burst_observatory",
    ],
)
def test_add_outbound_rejects_activation_of_dormant_dependency(
    manager_env, dependency
):
    original, applied = manager_env
    if dependency == "direct_rule":
        original["routing"]["rules"].append(
            {"type": "field", "outboundTag": "proxy-future"}
        )
    elif dependency in {"balancer_selector", "balancer_rule"}:
        original["routing"]["balancers"] = [
            {"tag": "pool-future", "selector": ["proxy-future"]}
        ]
        if dependency == "balancer_rule":
            original["routing"]["rules"].append(
                {"type": "field", "balancerTag": "pool-future"}
            )
    elif dependency == "balancer_fallback":
        original["routing"]["balancers"] = [
            {
                "tag": "pool-future",
                "selector": ["proxy-backup"],
                "fallbackTag": "proxy-future",
            }
        ]
    elif dependency == "proxy_settings":
        original["outbounds"][2]["proxySettings"] = {"tag": "proxy-future"}
    elif dependency == "observatory":
        original["observatory"] = {"subjectSelector": ["proxy-future"]}
    else:
        original["burstObservatory"] = {
            "subjectSelector": ["proxy-future"]
        }

    with pytest.raises(ValueError, match="активирует существующие"):
        resource_manager.add_outbound(
            {"tag": "proxy-future", "protocol": "freedom"}
        )

    assert applied == []


def test_update_inbound_preserves_tag_and_unrelated_routes(manager_env):
    original, applied = manager_env
    replacement = {
        "tag": "vless-main",
        "protocol": "vless",
        "listen": "127.0.0.1",
        "port": 9443,
        "settings": {"clients": []},
    }

    result = resource_manager.update_inbound("vless-main", replacement)

    candidate = applied[0]["candidate"]
    assert candidate["inbounds"][0] == replacement
    assert candidate["inbounds"][1] == original["inbounds"][1]
    assert candidate["routing"] == original["routing"]
    assert result["operation"] == "update"


def test_update_rejects_tag_change_instead_of_orphaning_references(manager_env):
    _original, applied = manager_env

    with pytest.raises(ValueError, match="Изменение tag"):
        resource_manager.update_outbound(
            "proxy-main",
            {"tag": "proxy-renamed", "protocol": "freedom"},
        )

    assert applied == []


def test_remove_inbound_preserves_shared_route_for_other_inbound(manager_env):
    original, applied = manager_env

    result = resource_manager.remove_inbound("vless-main")

    candidate = applied[0]["candidate"]
    assert [item["tag"] for item in candidate["inbounds"]] == ["vless-backup"]
    assert candidate["routing"]["rules"] == [
        {
            "type": "field",
            "inboundTag": ["vless-backup"],
            "outboundTag": "direct",
        },
        {"type": "field", "outboundTag": "proxy-main"},
        {"type": "field", "outboundTag": "proxy-backup"},
    ]
    assert original["inbounds"][0]["tag"] == "vless-main"
    assert result["dependencies"]["routing_rules"][0]["index"] == 0


def test_primary_vpn_inbound_can_be_updated_by_tag(manager_env):
    original, applied = manager_env
    primary = original["inbounds"][0]
    primary.update(
        {
            "tag": "zvertbot-vless-in-2097",
            "protocol": "vless",
            "port": 2097,
        }
    )

    result = resource_manager.update_inbound(
        primary["tag"],
        {
            **primary,
            "settings": {"clients": [{"id": "replacement"}]},
        },
    )

    assert len(applied) == 1
    updated = applied[0]["candidate"]["inbounds"][0]
    assert updated["tag"] == "zvertbot-vless-in-2097"
    assert updated["settings"]["clients"] == [{"id": "replacement"}]
    assert result["tag"] == "zvertbot-vless-in-2097"


def test_primary_vpn_inbound_can_be_removed_transactionally(manager_env):
    original, applied = manager_env
    primary = original["inbounds"][0]
    primary.update(
        {
            "tag": "zvertbot-vless-in-2097",
            "protocol": "vless",
            "port": 2097,
        }
    )
    original["routing"]["rules"][0]["inboundTag"] = [
        "zvertbot-vless-in-2097",
        "vless-backup",
    ]

    result = resource_manager.remove_inbound(primary["tag"])

    candidate = applied[0]["candidate"]
    assert [item["tag"] for item in candidate["inbounds"]] == ["vless-backup"]
    assert candidate["routing"]["rules"][0]["inboundTag"] == ["vless-backup"]
    assert result["operation"] == "remove"
    assert result["tag"] == "zvertbot-vless-in-2097"


def test_remove_inbound_refuses_api_inbound(manager_env):
    original, applied = manager_env
    original["inbounds"].append({
        "tag": "api", "protocol": "dokodemo-door", "listen": "127.0.0.1",
        "port": 10085, "settings": {"address": "127.0.0.1"},
    })
    original["api"] = {"tag": "api", "services": ["HandlerService"]}

    with pytest.raises(ValueError, match="Служебный API"):
        resource_manager.remove_inbound("api")

    assert applied == []


def test_add_outbound_rejects_generated_api_tag(manager_env):
    original, applied = manager_env
    original["api"] = {"tag": "proxy-api", "services": ["StatsService"]}

    with pytest.raises(ValueError, match="зарезервирован секцией api"):
        resource_manager.add_outbound(
            {"tag": "proxy-api", "protocol": "freedom"}
        )

    assert applied == []


def test_update_outbound_rejects_generated_api_tag(manager_env):
    original, applied = manager_env
    original["api"] = {"tag": "proxy-main", "services": ["StatsService"]}

    with pytest.raises(ValueError, match="зарезервирован секцией api"):
        resource_manager.update_outbound(
            "proxy-main",
            {"tag": "proxy-main", "protocol": "freedom"},
        )

    assert applied == []




@pytest.mark.parametrize("tag", ["direct", "block", "zvertbot-cascade-chain123"])
def test_remove_system_or_cascade_outbound_is_refused(manager_env, tag):
    original, applied = manager_env
    if tag == "block":
        original["outbounds"].append({"tag": "block", "protocol": "blackhole"})
    elif tag.startswith("zvertbot-cascade-"):
        original["outbounds"].append({
            "tag": "zvertbot-cascade-chain123", "protocol": "vless"
        })

    with pytest.raises(ValueError, match="Системный выход|Каскадным подключением"):
        resource_manager.remove_outbound(tag)

    assert applied == []


def test_update_api_inbound_is_refused(manager_env):
    original, applied = manager_env
    original["inbounds"].append({
        "tag": "api", "protocol": "dokodemo-door", "listen": "127.0.0.1",
        "port": 10085, "settings": {"address": "127.0.0.1"},
    })
    original["api"] = {"tag": "api", "services": ["HandlerService"]}

    with pytest.raises(ValueError, match="Служебный API"):
        resource_manager.update_inbound("api", original["inbounds"][-1])

    assert applied == []

def test_remove_outbound_cleans_references_and_preserves_other_outbound(manager_env):
    original, applied = manager_env

    result = resource_manager.remove_outbound("proxy-main")

    candidate = applied[0]["candidate"]
    assert [item["tag"] for item in candidate["outbounds"]] == [
        "direct",
        "proxy-backup",
    ]
    assert candidate["routing"]["rules"] == [
        original["routing"]["rules"][0],
        original["routing"]["rules"][2],
    ]
    assert original["outbounds"][1]["tag"] == "proxy-main"
    assert result["dependencies"]["direct_rules"][0]["index"] == 1


def test_remove_outbound_refuses_proxy_settings_dependents(manager_env):
    original, applied = manager_env
    original["outbounds"][2]["proxySettings"] = {"tag": "proxy-main"}

    with pytest.raises(ValueError, match="proxySettings"):
        resource_manager.remove_outbound("proxy-main")

    assert applied == []


def test_remove_outbound_refuses_balancer_fallback_dependency(manager_env):
    original, applied = manager_env
    original["routing"]["balancers"] = [
        {
            "tag": "pool-main",
            "selector": ["proxy-backup"],
            "fallbackTag": "proxy-main",
        }
    ]

    with pytest.raises(ValueError, match="fallbackTag"):
        resource_manager.remove_outbound("proxy-main")

    assert applied == []


def test_update_outbound_preserves_tag_and_routes(manager_env):
    original, applied = manager_env
    replacement = {
        "tag": "proxy-main",
        "protocol": "socks",
        "settings": {"servers": [{"address": "192.0.2.10", "port": 1080}]},
    }

    result = resource_manager.update_outbound("proxy-main", replacement)

    candidate = applied[0]["candidate"]
    assert candidate["outbounds"][1] == replacement
    assert candidate["routing"] == original["routing"]
    assert candidate["outbounds"][2] == original["outbounds"][2]
    assert result["operation"] == "update"


def test_remove_rejects_config_changed_after_preview(manager_env, monkeypatch):
    original, applied = manager_env
    preview = copy.deepcopy(original)
    changed = copy.deepcopy(original)
    changed["routing"]["rules"].append(
        {"type": "field", "outboundTag": "proxy-backup"}
    )
    monkeypatch.setattr(
        resource_manager.config_manager,
        "load_xray_config",
        lambda: changed,
    )

    with pytest.raises(ValueError, match="изменилась после предпросмотра"):
        resource_manager.remove_outbound(
            "proxy-main",
            expected_config=preview,
        )

    assert applied == []


def test_add_inbound_rejects_reverse_bridge_tag_collision(manager_env):
    original, applied = manager_env
    original["reverse"] = {
        "bridges": [{"tag": "vless-extra", "domain": "reverse.example"}]
    }

    with pytest.raises(ValueError, match="reverse bridge"):
        resource_manager.add_inbound(
            {"tag": "vless-extra", "protocol": "vless"}
        )

    assert applied == []


def test_add_outbound_rejects_reverse_portal_tag_collision(manager_env):
    original, applied = manager_env
    original["reverse"] = {
        "portals": [{"tag": "proxy-extra", "domain": "reverse.example"}]
    }

    with pytest.raises(ValueError, match="reverse portal"):
        resource_manager.add_outbound(
            {"tag": "proxy-extra", "protocol": "freedom"}
        )

    assert applied == []

@pytest.mark.parametrize(
    ("operation", "resource", "expected_error"),
    [
        (
            "add_inbound",
            {"tag": " vless-extra ", "protocol": "vless"},
            "пробелы по краям",
        ),
        (
            "add_outbound",
            {"tag": "proxy-extra ", "protocol": "freedom"},
            "пробелы по краям",
        ),
    ],
)
def test_add_rejects_whitespace_padded_resource_tags(
    manager_env, operation, resource, expected_error
):
    _original, applied = manager_env

    with pytest.raises(ValueError, match=expected_error):
        getattr(resource_manager, operation)(resource)

    assert applied == []


@pytest.mark.parametrize(
    ("operation", "tag", "replacement"),
    [
        (
            "update_inbound",
            "vless-main",
            {"tag": " vless-main", "protocol": "vless"},
        ),
        (
            "update_outbound",
            " proxy-main",
            {"tag": "proxy-main", "protocol": "freedom"},
        ),
    ],
)
def test_update_rejects_whitespace_padded_resource_tags(
    manager_env, operation, tag, replacement
):
    _original, applied = manager_env

    with pytest.raises(ValueError, match="пробелы по краям"):
        getattr(resource_manager, operation)(tag, replacement)

    assert applied == []



@pytest.mark.parametrize(
    ("section", "operation", "tag", "replacement", "reverse_key", "reverse_item"),
    [
        (
            "inbounds",
            "update_inbound",
            "vless-main",
            {
                "tag": "vless-main",
                "protocol": "vless",
                "listen": "127.0.0.1",
                "port": 9443,
                "settings": {"clients": []},
            },
            "bridges",
            {"tag": "vless-main", "domain": "reverse.example"},
        ),
        (
            "outbounds",
            "update_outbound",
            "proxy-main",
            {
                "tag": "proxy-main",
                "protocol": "freedom",
                "settings": {"domainStrategy": "UseIP"},
            },
            "portals",
            {"tag": "proxy-main", "domain": "reverse.example"},
        ),
    ],
)
def test_update_preserves_existing_reverse_identity_reference(
    manager_env,
    section,
    operation,
    tag,
    replacement,
    reverse_key,
    reverse_item,
):
    original, applied = manager_env
    original["reverse"] = {reverse_key: [reverse_item]}

    result = getattr(resource_manager, operation)(tag, replacement)

    candidate = applied[0]["candidate"]
    assert candidate[section][0 if section == "inbounds" else 1] == replacement
    assert candidate["reverse"][reverse_key] == [reverse_item]
    assert result["operation"] == "update"


def test_update_outbound_rejects_duplicate_existing_tags(manager_env):
    original, applied = manager_env
    original["outbounds"].append(
        {"tag": "proxy-backup", "protocol": "freedom"}
    )

    with pytest.raises(ValueError, match="Дублирующийся тег ресурса"):
        resource_manager.update_outbound(
            "proxy-main",
            {"tag": "proxy-main", "protocol": "freedom"},
        )

    assert applied == []



def test_add_inbound_rejects_config_changed_after_preview(manager_env, monkeypatch):
    original, applied = manager_env
    preview = copy.deepcopy(original)
    changed = copy.deepcopy(original)
    changed["routing"]["rules"].append(
        {"type": "field", "outboundTag": "proxy-backup"}
    )
    monkeypatch.setattr(
        resource_manager.config_manager,
        "load_xray_config",
        lambda: changed,
    )

    with pytest.raises(ValueError, match="изменилась после предпросмотра"):
        resource_manager.add_inbound(
            {"tag": "vless-extra", "protocol": "vless"},
            expected_config=preview,
        )

    assert applied == []


@pytest.mark.parametrize(
    ("operation", "tag", "replacement"),
    [
        (
            "update_inbound",
            "vless-main",
            {"tag": "vless-main", "protocol": "vless", "settings": {"clients": []}},
        ),
        (
            "update_outbound",
            "proxy-main",
            {"tag": "proxy-main", "protocol": "freedom", "settings": {}},
        ),
    ],
)
def test_update_rejects_config_changed_after_preview(
    manager_env, monkeypatch, operation, tag, replacement
):
    original, applied = manager_env
    preview = copy.deepcopy(original)
    changed = copy.deepcopy(original)
    changed["routing"]["rules"].append(
        {"type": "field", "outboundTag": "proxy-backup"}
    )
    monkeypatch.setattr(
        resource_manager.config_manager,
        "load_xray_config",
        lambda: changed,
    )

    with pytest.raises(ValueError, match="изменилась после предпросмотра"):
        getattr(resource_manager, operation)(
            tag, replacement, expected_config=preview
        )

    assert applied == []



@pytest.mark.parametrize(
    ("existing_listen", "new_listen", "conflicts"),
    [
        ("0.0.0.0", "127.0.0.1", True),
        ("127.0.0.1", "0.0.0.0", True),
        ("127.0.0.1", "127.0.0.1", True),
        ("127.0.0.1", "192.0.2.10", False),
        ("::", "192.0.2.10", True),
        ("::1", "127.0.0.1", False),
        ("", "0.0.0.0", True),
    ],
)
def test_inbound_add_detects_overlapping_listen_addresses(
    manager_env, existing_listen, new_listen, conflicts
):
    original, applied = manager_env
    original["inbounds"][0].update({"listen": existing_listen, "port": 8443})
    candidate = {
        "tag": "vless-extra",
        "protocol": "vless",
        "listen": new_listen,
        "port": 8443,
    }

    if conflicts:
        with pytest.raises(ValueError, match="Порт 8443 уже занят"):
            resource_manager.add_inbound(candidate)
        assert applied == []
    else:
        resource_manager.add_inbound(candidate)
        assert len(applied) == 1


def test_inbound_update_rejects_port_collision_with_another_inbound(manager_env):
    original, applied = manager_env
    original["inbounds"][0].update({"listen": "0.0.0.0", "port": 8443})
    original["inbounds"][1].update({"listen": "127.0.0.1", "port": 9443})

    with pytest.raises(ValueError, match="Порт 8443 уже занят"):
        resource_manager.update_inbound(
            "vless-backup",
            {
                "tag": "vless-backup",
                "protocol": "vless",
                "listen": "127.0.0.1",
                "port": 8443,
            },
        )

    assert applied == []


def test_inbound_update_can_keep_its_own_port(manager_env):
    original, applied = manager_env
    original["inbounds"][0].update({"listen": "0.0.0.0", "port": 8443})

    resource_manager.update_inbound(
        "vless-main",
        {
            "tag": "vless-main",
            "protocol": "vless",
            "listen": "127.0.0.1",
            "port": 8443,
        },
    )

    assert len(applied) == 1


@pytest.mark.parametrize("port", [True, 0, 65536, "8443"])
def test_inbound_add_rejects_invalid_explicit_port(manager_env, port):
    _original, applied = manager_env

    with pytest.raises(ValueError, match="Порт inbound"):
        resource_manager.add_inbound(
            {
                "tag": "vless-extra",
                "protocol": "vless",
                "listen": "127.0.0.1",
                "port": port,
            }
        )

    assert applied == []


class _FakeFirewallTransaction:
    def __init__(self):
        self.finished = False
        self.committed = False
        self.rolled_back = False

    def commit(self):
        self.committed = True
        self.finished = True

    def rollback(self):
        self.rolled_back = True
        self.finished = True


def test_add_inbound_prepares_and_commits_firewall_with_config(
    manager_env, monkeypatch
):
    original, _applied = manager_env
    original["inbounds"][0]["port"] = 2097
    inbound = {
        "tag": "vless-extra",
        "protocol": "vless",
        "port": 443,
        "settings": {"clients": []},
    }
    transaction = _FakeFirewallTransaction()
    prepared = []

    def prepare(old_ports, new_ports):
        prepared.append((old_ports, new_ports))
        return transaction

    monkeypatch.setattr(
        resource_manager.firewall, "prepare_xray_ports_change", prepare
    )

    resource_manager.add_inbound(inbound)

    assert prepared == [({2097}, {2097, 443})]
    assert transaction.committed is True
    assert transaction.rolled_back is False


def test_update_inbound_changes_firewall_port_transactionally(
    manager_env, monkeypatch
):
    original, _applied = manager_env
    original["inbounds"][0]["port"] = 2097
    transaction = _FakeFirewallTransaction()
    prepared = []

    def prepare(old_ports, new_ports):
        prepared.append((old_ports, new_ports))
        return transaction

    monkeypatch.setattr(
        resource_manager.firewall, "prepare_xray_ports_change", prepare
    )

    resource_manager.update_inbound(
        "vless-main",
        {
            "tag": "vless-main",
            "protocol": "vless",
            "port": 8443,
            "settings": {"clients": []},
        },
    )

    assert prepared == [({2097}, {8443})]
    assert transaction.committed is True


def test_remove_last_vless_inbound_is_rejected_before_firewall_change(
    manager_env, monkeypatch
):
    original, applied = manager_env
    original["inbounds"] = [
        {"tag": "vless-main", "protocol": "vless", "port": 2097}
    ]
    prepared = []
    monkeypatch.setattr(
        resource_manager.firewall,
        "prepare_xray_ports_change",
        lambda *args: prepared.append(args),
    )

    with pytest.raises(
        ValueError,
        match="Нельзя удалить последнее входящее подключение VLESS",
    ):
        resource_manager.remove_inbound("vless-main")

    assert applied == []
    assert prepared == []


def test_inbound_firewall_rolls_back_when_xray_apply_fails(
    manager_env, monkeypatch
):
    original, _applied = manager_env
    original["inbounds"][0]["port"] = 2097
    transaction = _FakeFirewallTransaction()
    monkeypatch.setattr(
        resource_manager.firewall,
        "prepare_xray_ports_change",
        lambda old_ports, new_ports: transaction,
    )

    def fail_apply(*args, **kwargs):
        raise RuntimeError("simulated Xray apply failure")

    monkeypatch.setattr(resource_manager, "apply_xray_config", fail_apply)

    with pytest.raises(RuntimeError, match="simulated Xray apply failure"):
        resource_manager.add_inbound(
            {
                "tag": "vless-extra",
                "protocol": "vless",
                "port": 443,
                "settings": {"clients": []},
            }
        )

    assert transaction.committed is False
    assert transaction.rolled_back is True


def test_outbound_changes_do_not_touch_firewall(manager_env, monkeypatch):
    called = []
    monkeypatch.setattr(
        resource_manager.firewall,
        "prepare_xray_ports_change",
        lambda *args: called.append(args),
    )

    resource_manager.add_outbound(
        {"tag": "proxy-extra", "protocol": "freedom"}
    )

    assert called == []
