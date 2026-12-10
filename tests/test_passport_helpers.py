from services.passport_helpers import traffic_timer_status


def test_traffic_timer_required_for_hysteria_only():
    assert traffic_timer_status(False, False, True, True, True) == "ok"
    assert traffic_timer_status(False, False, False, False, True) == "warn"
    assert traffic_timer_status(False, False, False, False) == "skip"
