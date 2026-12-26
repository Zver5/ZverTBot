import pytest

from handlers.admin.vpn_config import (
    _format_summary,
    _initial_protocol_params,
    _parameter_text,
    parse_custom_parameters,
)
from services.vpn_server_setup import (
    AWG_DEFAULT_PARAMS,
    AWG_DEFAULT_PORT,
    XRAY_DEFAULT_DEST,
    XRAY_DEFAULT_PORT,
    XRAY_DEFAULT_SNI,
)


def test_xray_parameter_text_hides_inbound_selector_for_single_inbound():
    text = _parameter_text(
        "xray",
        {
            "port": 2097,
            "sni": "speed.cloudflare.com",
            "dest": "speed.cloudflare.com:443",
            "flow": "xtls-rprx-vision",
            "inbound_port": 2097,
        },
    )

    assert "port=2097" in text
    assert "inbound_port=" not in text


def test_xray_parameter_text_shows_selector_for_multiple_inbounds():
    text = _parameter_text(
        "xray",
        {
            "port": 2097,
            "sni": "speed.cloudflare.com",
            "dest": "speed.cloudflare.com:443",
            "flow": "xtls-rprx-vision",
            "inbound_port": None,
            "available_inbound_ports": [2096, 2097],
        },
    )

    assert "inbound_port=" in text
    assert "inbound_port=2096" in text
    assert "2096, 2097" in text
    assert "текущий порт входа" in text
    assert "Это не новый порт" in text
    assert "Новый порт задаётся отдельно" in text


def test_xray_parameter_text_explains_supported_flow_values():
    text = _parameter_text(
        "xray",
        {
            "port": 2097,
            "sni": "speed.cloudflare.com",
            "dest": "speed.cloudflare.com:443",
            "flow": "xtls-rprx-vision",
            "inbound_port": 2097,
        },
    )

    assert "xtls-rprx-vision" in text
    assert "vision" in text
    assert "none" in text
    assert "новый порт" in text
    assert "Server Name (SNI)" in text
    assert "адрес назначения Reality" in text
    assert "остальные останутся без изменений" in text
    assert "сохраняются в черновике" in text
    assert "подтвердить их применение" in text


def test_xray_custom_parser_uses_defaults():
    result = parse_custom_parameters("xray", "")
    assert result == {
        "port": XRAY_DEFAULT_PORT,
        "sni": XRAY_DEFAULT_SNI,
        "dest": XRAY_DEFAULT_DEST,
        "flow": "xtls-rprx-vision",
        "inbound_port": None,
    }


def test_xray_custom_parser_accepts_custom_values():
    result = parse_custom_parameters(
        "xray",
        "port=8443\nsni=example.com\ndest=example.com:443\nflow=none",
    )
    assert result == {
        "port": 8443,
        "sni": "example.com",
        "dest": "example.com:443",
        "flow": "",
        "inbound_port": None,
    }


def test_xray_flow_accepts_vision_alias():
    result = parse_custom_parameters("xray", "flow=vision")
    assert result["flow"] == "xtls-rprx-vision"


def test_xray_empty_value_keeps_default():
    result = parse_custom_parameters("xray", "port=")
    assert result["port"] == XRAY_DEFAULT_PORT




def test_xray_installer_template_does_not_supply_the_first_user_port(monkeypatch):
    from handlers.admin import vpn_config

    monkeypatch.setattr(vpn_config, "load_xray_config", lambda: {"inbounds": []})
    monkeypatch.setattr(vpn_config, "is_xray_example_template", lambda _config: True)

    params = _initial_protocol_params("xray", config_exists=True)

    assert params["port"] == XRAY_DEFAULT_PORT
    assert params["inbound_port"] is None


def test_xray_first_setup_summary_explains_automatic_port_selection():
    params = {
        "port": XRAY_DEFAULT_PORT,
        "sni": XRAY_DEFAULT_SNI,
        "dest": XRAY_DEFAULT_DEST,
        "flow": "xtls-rprx-vision",
        "inbound_port": None,
    }

    assert "port=автоматически (свободный 20000–60000)" in _parameter_text(
        "xray", params
    )
    assert "будет выбран автоматически" in _format_summary("xray", params)


def test_xray_existing_inbound_summary_keeps_its_actual_port_visible():
    params = {
        "port": 2096,
        "sni": XRAY_DEFAULT_SNI,
        "dest": XRAY_DEFAULT_DEST,
        "flow": "xtls-rprx-vision",
        "inbound_port": 2096,
    }

    assert "port=2096" in _parameter_text("xray", params)
    assert "Порт после настройки: <code>2096</code>" in _format_summary(
        "xray", params
    )


def test_awg_custom_parser_uses_defaults():
    result = parse_custom_parameters("awg", "")
    assert result == {"port": AWG_DEFAULT_PORT, **AWG_DEFAULT_PARAMS}


def test_awg_custom_parser_accepts_custom_values():
    result = parse_custom_parameters(
        "awg",
        "port=51820\njc=5\njmin=30\njmax=80\ns1=101\nh4=14",
    )
    assert result["port"] == 51820
    assert result["jc"] == 5
    assert result["jmin"] == 30
    assert result["jmax"] == 80
    assert result["s1"] == 101
    assert result["h4"] == 14
    assert result["s2"] == AWG_DEFAULT_PARAMS["s2"]


@pytest.mark.parametrize(
    "raw",
    [
        "port=0",
        "port=65536",
        "port=abc",
        "flow=invalid",
        "dest=invalid",
        "unknown=1",
        "port=8443\nport=8444",
    ],
)
def test_xray_parser_rejects_invalid_values(raw):
    with pytest.raises(ValueError):
        parse_custom_parameters("xray", raw)


@pytest.mark.parametrize(
    "raw",
    [
        "port=0",
        "jc=-1",
        "jmin=90\njmax=20",
        "s1=abc",
        "unknown=1",
    ],
)
def test_awg_parser_rejects_invalid_values(raw):
    with pytest.raises(ValueError):
        parse_custom_parameters("awg", raw)


def test_parser_rejects_unknown_protocol():
    with pytest.raises(ValueError):
        parse_custom_parameters("unknown", "")


def test_xray_parser_preserves_previous_custom_values():
    result = parse_custom_parameters(
        "xray",
        "port=8443",
        base_params={
            "port": XRAY_DEFAULT_PORT,
            "sni": "custom.example.com",
            "dest": "custom.example.com:443",
            "flow": "",
        },
    )

    assert result == {
        "port": 8443,
        "sni": "custom.example.com",
        "dest": "custom.example.com:443",
        "flow": "",
        "inbound_port": None,
    }


def test_xray_parser_accepts_explicit_inbound_selector():
    result = parse_custom_parameters("xray", "inbound_port=443")
    assert result["inbound_port"] == 443


def test_xray_parser_rejects_invalid_inbound_selector():
    with pytest.raises(ValueError, match="inbound_port"):
        parse_custom_parameters("xray", "inbound_port=bad")


def test_awg_parser_preserves_previous_custom_values():
    result = parse_custom_parameters(
        "awg",
        "jc=5",
        base_params={
            "port": 51820,
            **AWG_DEFAULT_PARAMS,
            "jmin": 30,
            "jmax": 80,
        },
    )

    assert result["port"] == 51820
    assert result["jc"] == 5
    assert result["jmin"] == 30
    assert result["jmax"] == 80



def test_xray_review_summary_shows_selected_inbound_and_all_reality_values():
    summary = _format_summary(
        "xray",
        {
            "port": 2097,
            "inbound_port": 55327,
            "available_inbound_ports": [2097, 55327],
            "sni": "speed.cloudflare.com",
            "dest": "speed.cloudflare.com:443",
            "flow": "xtls-rprx-vision",
        },
    )

    assert "Текущий inbound для перенастройки: <code>55327</code>" in summary
    assert "Доступные входы: <code>2097, 55327</code>" in summary
    assert "Порт после настройки: <code>2097</code>" in summary
    assert "SNI: <code>speed.cloudflare.com</code>" in summary
    assert "Reality dest: <code>speed.cloudflare.com:443</code>" in summary
    assert "Flow: <code>xtls-rprx-vision</code>" in summary


def test_xray_review_summary_marks_missing_inbound_selection():
    summary = _format_summary(
        "xray",
        {
            "port": 2097,
            "inbound_port": None,
            "available_inbound_ports": [2097, 55327],
            "sni": "speed.cloudflare.com",
            "dest": "speed.cloudflare.com:443",
            "flow": "xtls-rprx-vision",
        },
    )

    assert "Текущий inbound для перенастройки: <b>не выбран</b>" in summary
    assert "Доступные входы: <code>2097, 55327</code>" in summary


def test_naiveproxy_summary_distinguishes_first_setup_from_reconfiguration():
    initial = _format_summary("naiveproxy", {})
    existing = _format_summary("naiveproxy", {"port": 8443})

    assert "8443, если свободен; иначе свободный 20000–60000" in initial
    assert "TCP-порт: <code>8443 (сохраняется при перенастройке)</code>" in existing
    assert "Probe resistance: <code>включена</code>" in existing



def test_awg_parameter_text_explains_all_parameter_groups():
    params = {"port": AWG_DEFAULT_PORT, **AWG_DEFAULT_PARAMS}
    text = _parameter_text("awg", params)

    assert "UDP-порт WireGuard-интерфейса" in text
    assert "количество маскирующих junk-пакетов" in text
    assert "минимальный и максимальный размер junk-пакетов" in text
    assert "размеры специальных handshake-пакетов" in text
    assert "значения масок (magic) заголовков пакетов" in text


def test_hysteria_parameter_text_describes_actual_automatic_setup():
    text = _parameter_text("hysteria", {})

    assert "публичный IPv4 сервера" in text
    assert "доступность TCP/80" in text
    assert "UDP-порт и секреты генерируются автоматически" in text
    assert "Salamander включена" in text
    assert "автоматически" in text
    assert "Автопродление сертификата=включено" in text



def test_naiveproxy_parameter_text_includes_probe_resistance():
    text = _parameter_text("naiveproxy", {})

    assert "Probe resistance=включена" in text
    assert "HTTP/2 + Naive padding" in text
    assert "индивидуальные логин и пароль" in text
