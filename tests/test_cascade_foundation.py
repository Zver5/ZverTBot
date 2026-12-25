from copy import deepcopy

import pytest

from services.cascade.config_builder import (
    build_cascade_outbound,
    build_cascade_routing_rule,
    merge_cascade_config,
)
from services.cascade.models import Cascade, CascadeServer


def test_server_validation_rejects_invalid_host_and_role():
    with pytest.raises(ValueError):
        CascadeServer(id="node", name="Node", host="bad host")
    with pytest.raises(ValueError):
        CascadeServer(
            id="node", name="Node", host="node.example.net", roles=("unknown",)
        )


def test_cascade_requires_distinct_servers_and_two_hops():
    with pytest.raises(ValueError):
        Cascade(id="bad", name="chain", node_ids=("node", "node"))
    with pytest.raises(ValueError):
        Cascade(id="bad", name="chain", node_ids=("node-a", "node-b", "node-c"))


def _outbound():
    return build_cascade_outbound(
        tag="zvertbot-cascade-de",
        address="de.example.net",
        port=443,
        uuid="11111111-1111-4111-8111-111111111111",
        flow="xtls-rprx-vision",
        server_name="www.example.org",
        public_key="public-key",
        short_id="0123456789abcdef",
    )


def test_build_reality_outbound():
    outbound = _outbound()
    assert outbound["tag"] == "zvertbot-cascade-de"
    assert outbound["protocol"] == "vless"
    assert outbound["streamSettings"]["security"] == "reality"
    assert outbound["settings"]["vnext"][0]["users"][0]["id"].startswith("1111")


def test_merge_adds_managed_outbound_and_rule_without_dropping_existing():
    config = {
        "inbounds": [{"tag": "vless-in", "protocol": "vless"}],
        "outbounds": [{"tag": "direct", "protocol": "freedom"}],
        "routing": {"rules": [{"type": "field", "outboundTag": "direct"}]},
    }
    original = deepcopy(config)
    outbound = _outbound()
    rule = build_cascade_routing_rule(
        inbound_tags=["vless-in"], outbound_tag="zvertbot-cascade-de"
    )
    merged = merge_cascade_config(config, outbound, rule)
    assert config == original
    assert merged["outbounds"][0] == original["outbounds"][0]
    assert merged["outbounds"][1] == outbound
    assert merged["routing"]["rules"][0] == rule


def test_merge_refuses_to_overwrite_unmanaged_tag():
    config = {
        "inbounds": [{"tag": "in"}],
        "outbounds": [{"tag": "zvertbot-cascade-de"}],
        "routing": {"rules": []},
    }
    rule = build_cascade_routing_rule(
        inbound_tags=["in"], outbound_tag="zvertbot-cascade-de"
    )
    with pytest.raises(ValueError, match="already exists"):
        merge_cascade_config(config, {"tag": "zvertbot-cascade-de"}, rule)


def test_build_cascade_outbound_rejects_whitespace_around_host():
    from services.cascade.config_builder import build_cascade_outbound

    with pytest.raises(ValueError, match="пробелы по краям"):
        build_cascade_outbound(
            tag="zvertbot-cascade-test",
            address=" 192.0.2.10 ",
            port=2097,
            uuid="11111111-1111-4111-8111-111111111111",
            flow="xtls-rprx-vision",
            server_name="speed.cloudflare.com",
            public_key="A" * 43,
            short_id="e7d2a3e7a69d4cf0",
        )


@pytest.mark.parametrize(
    "inbound_tags,outbound_tag",
    [
        ("vless-in", "zvertbot-cascade-test"),
        ([""], "zvertbot-cascade-test"),
        (["vless-in"], None),
    ],
)
def test_build_routing_rule_rejects_invalid_arguments(inbound_tags, outbound_tag):
    with pytest.raises(ValueError):
        build_cascade_routing_rule(
            inbound_tags=inbound_tags,
            outbound_tag=outbound_tag,
        )


def test_merge_cascade_config_rejects_malformed_inbounds():
    config = {
        "inbounds": [None],
        "outbounds": [],
        "routing": {"rules": []},
    }
    rule = build_cascade_routing_rule(
        inbound_tags=["vless-in"],
        outbound_tag="zvertbot-cascade-test",
    )
    with pytest.raises(ValueError, match="inbounds"):
        merge_cascade_config(config, {"tag": "zvertbot-cascade-test"}, rule)


@pytest.mark.parametrize(
    "field,value",
    [
        ("uuid", None),
        ("server_name", 123),
        ("public_key", 123),
        ("flow", []),
        ("short_id", "a" * 17),
        ("tag", None),
    ],
)
def test_build_cascade_outbound_rejects_invalid_parameter_types(field, value):
    values = {
        "tag": "zvertbot-cascade-test",
        "address": "192.0.2.10",
        "port": 2097,
        "uuid": "11111111-1111-4111-8111-111111111111",
        "flow": "xtls-rprx-vision",
        "server_name": "speed.cloudflare.com",
        "public_key": "A" * 43,
        "short_id": "e7d2a3e7a69d4cf0",
    }
    values[field] = value

    with pytest.raises(ValueError):
        build_cascade_outbound(**values)


@pytest.mark.parametrize("tag", ["zvertbot-cascade-", "zvertbot-cascade-_bad"])
def test_build_cascade_outbound_rejects_noncanonical_tags(tag):
    with pytest.raises(ValueError, match="Тег outbound"):
        build_cascade_outbound(
            tag=tag,
            address="192.0.2.10",
            port=2097,
            uuid="11111111-1111-4111-8111-111111111111",
            flow="xtls-rprx-vision",
            server_name="speed.cloudflare.com",
            public_key="A" * 43,
            short_id="e7d2a3e7a69d4cf0",
        )


@pytest.mark.parametrize("address", ["example.com..", "example.com..."])
def test_build_cascade_outbound_rejects_multiple_trailing_host_dots(address):
    with pytest.raises(ValueError, match="адрес выходного сервера"):
        build_cascade_outbound(
            tag="zvertbot-cascade-test",
            address=address,
            port=2097,
            uuid="11111111-1111-4111-8111-111111111111",
            flow="xtls-rprx-vision",
            server_name="speed.cloudflare.com",
            public_key="A" * 43,
            short_id="e7d2a3e7a69d4cf0",
        )
