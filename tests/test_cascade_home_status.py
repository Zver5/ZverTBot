from datetime import datetime, timezone

import services.cascade.home_status as home


def _valid_data():
    credentials = {
        "address": "203.0.113.10",
        "port": 443,
        "uuid": "11111111-1111-4111-8111-111111111111",
        "flow": "",
        "server_name": "example.com",
        "public_key": "public-key",
        "short_id": "12345678",
    }

    chain_id = "11111111111111111111111111111111"
    tag = f"zvertbot-cascade-{chain_id}"

    outbound = home.build_cascade_outbound(
        tag=tag,
        **credentials,
    )

    inbound_tags = ["vless-in"]

    config = {
        "outbounds": [outbound],
        "routing": {
            "rules": [{
                "type": "field",
                "inboundTag": inbound_tags,
                "user": ["client@example"],
                "outboundTag": tag,
            }]
        },
    }

    registry = {
        "nodes": {
            "entry": {"name": "F3DE", "location": "DE"},
            "exit": {"name": "TR", "location": "TR"},
        },
        "chains": {
            chain_id: {
                "enabled": True,
                "status": "active",
                "node_ids": ["entry", "exit"],
            }
        },
    }

    check = {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "success": True,
        "message": "OK",
    }

    return chain_id, credentials, config, registry, check


def _patch_valid(monkeypatch):
    chain_id, credentials, config, registry, check = _valid_data()

    monkeypatch.setattr(home, "load_registry", lambda: registry)
    monkeypatch.setattr(
        home.config_manager,
        "load_xray_config",
        lambda: config,
    )
    monkeypatch.setattr(
        home,
        "get_cascade_credentials",
        lambda value: credentials if value == chain_id else None,
    )
    monkeypatch.setattr(
        home,
        "get_connection_check",
        lambda value: check if value == chain_id else None,
    )
    monkeypatch.setattr(
        home,
        "discover_cascade_clients",
        lambda value: [{
            "name": "client@example",
            "inbound_tags": ["vless-in"],
        }],
    )

    return chain_id, credentials, config, registry, check


def test_home_cascade_block_shows_verified_active_chain(monkeypatch):
    _patch_valid(monkeypatch)

    result = home.get_home_cascade_block()

    assert result == (
        "🔀 Каскады · 1 активен\n"
        "🇩🇪 F3DE → 🇹🇷 TR ✅ Работает"
    )

def test_home_cascade_block_accepts_additional_supported_outbound_fields(monkeypatch):
    _, _, config, _, _ = _patch_valid(monkeypatch)
    config["outbounds"][0]["mux"] = {"enabled": False}

    result = home.get_home_cascade_block()

    assert result is not None
    assert result.endswith("✅ Работает")


def test_home_cascade_block_hides_invalid_chain_id(monkeypatch):
    chain_id, credentials, _, registry, check = _patch_valid(monkeypatch)

    chain = registry["chains"].pop(chain_id)
    registry["chains"]["invalid chain"] = chain

    monkeypatch.setattr(
        home,
        "get_cascade_credentials",
        lambda _: credentials,
    )
    monkeypatch.setattr(
        home,
        "get_connection_check",
        lambda _: check,
    )

    assert home.get_home_cascade_block() is None

def test_home_cascade_block_hides_disabled_chain(monkeypatch):
    _, _, _, registry, _ = _patch_valid(monkeypatch)
    registry["chains"]["11111111111111111111111111111111"]["enabled"] = False

    result = home.get_home_cascade_block()
    assert result.endswith("⚪ Не используется")
    assert not result.endswith("⚠️ Требует внимания")


def test_home_cascade_block_hides_non_active_chain(monkeypatch):
    _, _, _, registry, _ = _patch_valid(monkeypatch)
    registry["chains"]["11111111111111111111111111111111"]["status"] = "degraded"

    assert home.get_home_cascade_block().endswith("⚠️ Требует внимания")


def test_home_cascade_block_hides_missing_outbound(monkeypatch):
    _, _, config, _, _ = _patch_valid(monkeypatch)
    config["outbounds"] = []

    assert home.get_home_cascade_block().endswith("⚠️ Требует внимания")


def test_home_cascade_block_hides_outbound_mismatch(monkeypatch):
    _, _, config, _, _ = _patch_valid(monkeypatch)
    config["outbounds"][0]["settings"]["vnext"][0]["address"] = "198.51.100.5"

    assert home.get_home_cascade_block().endswith("⚠️ Требует внимания")


def test_home_cascade_block_requires_real_client_route(monkeypatch):
    _, _, config, _, _ = _patch_valid(monkeypatch)
    config["routing"]["rules"] = []

    assert home.get_home_cascade_block().endswith("⚠️ Требует внимания")


def test_home_cascade_block_hides_route_intercepted_by_earlier_global_rule(
    monkeypatch,
):
    _, _, config, _, _ = _patch_valid(monkeypatch)

    config["routing"]["rules"].insert(
        0,
        {
            "type": "field",
            "outboundTag": "direct",
        },
    )

    assert home.get_home_cascade_block().endswith("⚠️ Требует внимания")


def test_home_cascade_block_allows_earlier_global_policy_rule(monkeypatch):
    _, _, config, _, _ = _patch_valid(monkeypatch)

    config["routing"]["rules"].insert(
        0,
        {
            "type": "field",
            "domain": ["geosite:category-ads-all"],
            "outboundTag": "block",
        },
    )

    assert home.get_home_cascade_block() is not None


def test_home_cascade_block_allows_rule_for_another_inbound(monkeypatch):
    _, _, config, _, _ = _patch_valid(monkeypatch)

    config["routing"]["rules"].insert(
        0,
        {
            "type": "field",
            "inboundTag": ["another-inbound"],
            "outboundTag": "direct",
        },
    )

    assert home.get_home_cascade_block() is not None


def test_home_cascade_block_allows_rule_for_another_client(monkeypatch):
    _, _, config, _, _ = _patch_valid(monkeypatch)

    config["routing"]["rules"].insert(
        0,
        {
            "type": "field",
            "inboundTag": ["vless-in"],
            "user": ["another@example"],
            "outboundTag": "direct",
        },
    )

    assert home.get_home_cascade_block() is not None


def test_home_cascade_block_hides_route_after_broad_inbound_rule(monkeypatch):
    _, _, config, _, _ = _patch_valid(monkeypatch)

    config["routing"]["rules"].insert(
        0,
        {
            "type": "field",
            "inboundTag": ["vless-in"],
            "outboundTag": "direct",
        },
    )

    assert home.get_home_cascade_block().endswith("⚠️ Требует внимания")


def test_home_cascade_block_hides_failed_connection_check(monkeypatch):
    _patch_valid(monkeypatch)
    monkeypatch.setattr(
        home,
        "get_connection_check",
        lambda _: {
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "success": False,
        },
    )

    assert home.get_home_cascade_block().endswith("⚠️ Требует внимания")


def test_home_cascade_block_hides_old_connection_check(monkeypatch):
    _patch_valid(monkeypatch)
    old = datetime.now(timezone.utc).replace(microsecond=0)
    from datetime import timedelta

    old -= timedelta(minutes=61)

    monkeypatch.setattr(
        home,
        "get_connection_check",
        lambda _: {
            "checked_at": old.isoformat(),
            "success": True,
        },
    )

    assert home.get_home_cascade_block().endswith("⚠️ Требует внимания")


def test_home_cascade_block_hides_timezone_naive_check(monkeypatch):
    _patch_valid(monkeypatch)
    monkeypatch.setattr(
        home,
        "get_connection_check",
        lambda _: {
            "checked_at": datetime.now().isoformat(),
            "success": True,
        },
    )

    assert home.get_home_cascade_block().endswith("⚠️ Требует внимания")


def test_home_cascade_block_does_not_run_network_check(monkeypatch):
    _patch_valid(monkeypatch)

    assert home.get_home_cascade_block() is not None

def test_home_cascade_block_displays_multiple_verified_chains(monkeypatch):
    _, credentials, config, registry, check = _patch_valid(monkeypatch)
    second_id = "22222222222222222222222222222222"
    second_tag = f"zvertbot-cascade-{second_id}"
    second_outbound = home.build_cascade_outbound(
        tag=second_tag,
        **credentials,
    )
    config["outbounds"].append(second_outbound)
    config["routing"]["rules"].append({
        "type": "field",
        "inboundTag": ["vless-in"],
        "user": ["bob@example"],
        "outboundTag": second_tag,
    })
    registry["chains"][second_id] = {
        "enabled": True,
        "status": "active",
        "node_ids": ["entry", "exit"],
    }
    monkeypatch.setattr(home, "get_cascade_credentials", lambda _: credentials)
    monkeypatch.setattr(home, "get_connection_check", lambda _: check)
    monkeypatch.setattr(
        home,
        "discover_cascade_clients",
        lambda _: [
            {"name": "client@example", "inbound_tags": ["vless-in"]},
            {"name": "bob@example", "inbound_tags": ["vless-in"]},
        ],
    )

    result = home.get_home_cascade_block()

    assert result is not None
    assert "🔀 Каскады · 2 активны" in result
    assert "🔴 Требуют внимания:" not in result
    assert "Не активированы:" not in result
    assert result.count("🇩🇪 F3DE → 🇹🇷 TR ✅ Работает") == 2
    assert result.count(" ✅ Работает") == 2


def test_home_cascade_block_distinguishes_disabled_chain(monkeypatch):
    _patch_valid(monkeypatch)
    registry = home.load_registry()
    registry["chains"]["11111111111111111111111111111111"]["enabled"] = False
    monkeypatch.setattr(home, "load_registry", lambda: registry)
    result = home.get_home_cascade_block()
    assert result.endswith("⚪ Не используется")


def test_home_cascade_block_accepts_registry_model_chain_ids(monkeypatch):
    chain_id, credentials, config, registry, check = _patch_valid(monkeypatch)
    chain = registry["chains"].pop(chain_id)
    registry["chains"]["chain-1"] = chain
    config["outbounds"][0]["tag"] = "zvertbot-cascade-chain-1"
    config["routing"]["rules"][0]["outboundTag"] = "zvertbot-cascade-chain-1"
    monkeypatch.setattr(home, "load_registry", lambda: registry)
    monkeypatch.setattr(home, "get_cascade_credentials", lambda _: credentials)
    monkeypatch.setattr(home, "get_connection_check", lambda _: check)

    result = home.get_home_cascade_block()

    assert result is not None
    assert result.endswith("✅ Работает")
