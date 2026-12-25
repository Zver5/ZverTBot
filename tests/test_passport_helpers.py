from services.passport_helpers import traffic_timer_status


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
