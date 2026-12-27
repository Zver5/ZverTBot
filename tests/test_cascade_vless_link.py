import pytest

from services.cascade.config_builder import (
    build_cascade_outbound,
    parse_vless_reality_link,
)

VALID_LINK = (
    "vless://11111111-1111-4111-8111-111111111111"
    "@exit.example.net:2097"
    "?encryption=none&security=reality&type=tcp"
    "&flow=xtls-rprx-vision"
    "&sni=speed.cloudflare.com&fp=chrome"
    "&pbk=Xm3kOItCRU6rvXVyMJnNW62NULnT1XFpJtYw7b8pzhc"
    "&sid=e7d2a3e7a69d4cf0#Test"
)


def test_parse_valid_vless_reality_link():
    result = parse_vless_reality_link(VALID_LINK)

    assert result == {
        "address": "exit.example.net",
        "port": 2097,
        "uuid": "11111111-1111-4111-8111-111111111111",
        "flow": "xtls-rprx-vision",
        "server_name": "speed.cloudflare.com",
        "public_key": "Xm3kOItCRU6rvXVyMJnNW62NULnT1XFpJtYw7b8pzhc",
        "short_id": "e7d2a3e7a69d4cf0",
    }


def test_parsed_link_builds_xray_outbound():
    params = parse_vless_reality_link(VALID_LINK)
    outbound = build_cascade_outbound(
        tag="zvertbot-cascade-test",
        **params,
    )

    assert outbound["protocol"] == "vless"
    assert outbound["settings"]["address"] == "exit.example.net"
    assert outbound["settings"]["port"] == 2097
    assert outbound["settings"]["id"] == params["uuid"]
    assert outbound["settings"]["encryption"] == "none"
    assert outbound["settings"]["flow"] == "xtls-rprx-vision"
    assert "vnext" not in outbound["settings"]
    assert outbound["streamSettings"]["security"] == "reality"
    assert (
        outbound["streamSettings"]["realitySettings"]["password"]
        == params["public_key"]
    )
    assert "publicKey" not in outbound["streamSettings"]["realitySettings"]


@pytest.mark.parametrize(
    "link",
    [
        "",
        "https://example.com",
        "vless://invalid@exit.example.net:443?security=reality",
        VALID_LINK.replace("security=reality", "security=tls"),
        VALID_LINK.replace("type=tcp", "type=ws"),
        VALID_LINK.replace("encryption=none", "encryption=aes"),
        VALID_LINK.replace("fp=chrome", "fp=firefox"),
        VALID_LINK.replace("flow=xtls-rprx-vision", "flow=unknown"),
        VALID_LINK.replace("&sid=e7d2a3e7a69d4cf0", ""),
        VALID_LINK.replace("&sid=e7d2a3e7a69d4cf0", "&sid=xyz"),
        VALID_LINK.replace(":2097", ":99999"),
        VALID_LINK.replace("exit.example.net:2097", "bad host:2097"),
        VALID_LINK.replace("#Test", "&sid=another#Test"),
    ],
)
def test_parse_rejects_invalid_links(link):
    with pytest.raises(ValueError):
        parse_vless_reality_link(link)


def test_parse_rejects_duplicate_parameters():
    link = VALID_LINK.replace("#Test", "&fp=chrome#Test")

    with pytest.raises(ValueError, match="повторяющиеся"):
        parse_vless_reality_link(link)


def test_parse_supports_empty_flow():
    link = VALID_LINK.replace("&flow=xtls-rprx-vision", "")

    result = parse_vless_reality_link(link)

    assert result["flow"] == ""


def test_parse_supports_optional_spx_root():
    link = VALID_LINK.replace("#Test", "&spx=%2F#Test")

    result = parse_vless_reality_link(link)

    assert result["address"] == "exit.example.net"

THREEX_UI_LINK = (
    "vless://9c168d8c-0d26-44a1-8e84-a39ee0cf4f9d"
    "@48.102.6.124:39755?encryption=none&flow=xtls-rprx-vision"
    "&fp=chrome&pbk=oG8D61PaycV2QSxASPq6Fxi49tKhs8bptedVi3xP-iw"
    "&security=reality&sid=6f6213&sni=www.cloudflare.com"
    "&spx=%2F604954327a96c6b&type=tcp"
    "&support-x25519mlkem768=true#Finland-Fi-RU"
)


def test_parse_3xui_reality_link_with_spiderx_and_mlkem_hint():
    result = parse_vless_reality_link(THREEX_UI_LINK)

    assert result["address"] == "48.102.6.124"
    assert result["port"] == 39755
    assert result["spider_x"] == "/604954327a96c6b"

    outbound = build_cascade_outbound(
        tag="zvertbot-cascade-3xui",
        **result,
    )

    reality = outbound["streamSettings"]["realitySettings"]
    assert reality["spiderX"] == "/604954327a96c6b"
    assert "supportX25519MLKEM768" not in reality


@pytest.mark.parametrize("value", ["true", "false"])
def test_parse_accepts_boolean_mlkem_hint(value):
    link = VALID_LINK.replace(
        "#Test",
        f"&support-x25519mlkem768={value}#Test",
    )

    assert parse_vless_reality_link(link)["uuid"] == (
        "11111111-1111-4111-8111-111111111111"
    )


def test_parse_rejects_invalid_mlkem_hint():
    link = VALID_LINK.replace("#Test", "&support-x25519mlkem768=yes#Test")

    with pytest.raises(ValueError, match="support-x25519mlkem768"):
        parse_vless_reality_link(link)
