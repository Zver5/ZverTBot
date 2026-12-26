import pytest

from services.passport_helpers import (
    detect_input_policy,
    nft_input_port_accept,
    nft_input_port_drop,
    traffic_timer_status,
)


def test_traffic_timer_required_for_hysteria_only():
    assert traffic_timer_status(False, False, True, True, True) == "ok"
    assert traffic_timer_status(False, False, False, False, True) == "warn"
    assert traffic_timer_status(False, False, False, False) == "skip"


def test_hysteria_clients_nested_schema():
    status = {"hysteria": {"clients": [{"name": "client1"}]}}
    hysteria = status.get("hysteria")
    clients = hysteria.get("clients") if isinstance(hysteria, dict) else None
    assert clients == [{"name": "client1"}]


def test_hysteria_clients_legacy_schema():
    status = {"hysteria_clients": [{"name": "client1"}]}
    hysteria = status.get("hysteria")
    clients = hysteria.get("clients") if isinstance(hysteria, dict) else None
    if not isinstance(clients, list):
        clients = status.get("hysteria_clients")
    assert clients == [{"name": "client1"}]


@pytest.mark.parametrize(
    ("iptables_rules", "nft_rules", "expected"),
    [
        (":INPUT DROP [0:0]", "", "DROP"),
        (":INPUT ACCEPT [0:0]", "", "ACCEPT"),
        (
            "",
            """table inet filter {
 chain input {
  type filter hook input priority filter; policy drop;
 }
}""",
            "DROP",
        ),
        (
            "",
            """table inet filter {
 chain input {
  type filter hook input priority filter; policy accept;
 }
}""",
            "ACCEPT",
        ),
        (
            "",
            """table inet filter {
 chain forward {
  type filter hook forward priority filter; policy drop;
 }
}""",
            "UNKNOWN",
        ),
        (
            ":INPUT ACCEPT [0:0]",
            "table inet filter {\n chain input {\n  type filter hook input priority filter; policy drop;\n }\n}",
            "MIXED",
        ),
    ],
)
def test_detect_input_policy(iptables_rules, nft_rules, expected):
    assert detect_input_policy(iptables_rules, nft_rules) == expected


def test_nft_input_port_accept_is_scoped_to_input_chain():
    rules = """table inet filter {
 chain forward {
  tcp dport 2097 accept
 }
 chain input {
  type filter hook input priority filter; policy drop;
  tcp dport 2097 accept
 }
}"""
    assert nft_input_port_accept(rules, "tcp", "2097") is True


def test_nft_port_accept_in_forward_chain_does_not_count():
    rules = """table inet filter {
 chain forward {
  tcp dport 2097 accept
 }
 chain input {
  type filter hook input priority filter; policy drop;
 }
}"""
    assert nft_input_port_accept(rules, "tcp", "2097") is False


def test_nft_input_port_drop_is_scoped_to_input_chain():
    rules = """table inet filter {
 chain forward {
  tcp dport 2097 drop
 }
 chain input {
  type filter hook input priority filter; policy accept;
  tcp dport 2097 drop
 }
}"""
    assert nft_input_port_drop(rules, "tcp", "2097") is True
