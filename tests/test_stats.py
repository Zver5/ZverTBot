from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from services.stats import get_bot_stats_text


@patch("services.stats.load_stats")
def test_bot_stats_empty(mock_load):
    mock_load.return_value = {
        "commands": {},
        "total_commands": 0,
        "start_date": "2026-07-01 12:00:00",
    }

    text = get_bot_stats_text()

    assert "Статистика пуста" in text
    assert "Используйте бота" in text


@patch("services.stats.load_stats")
def test_bot_stats_success(mock_load):
    mock_load.return_value = {
        "commands": {
            "status": 10,
            "speedtest": 5,
        },
        "total_commands": 15,
        "start_date": "2026-07-01 12:00:00",
    }

    text = get_bot_stats_text()

    assert "Статистика использования бота" in text
    assert "15" in text
    assert "🖥️ Статус VPS" in text
    assert "🚀 Speedtest" in text
    assert "66.7%" in text
    assert "33.3%" in text


@patch("services.stats.load_stats")
def test_bot_stats_unknown_command(mock_load):
    mock_load.return_value = {
        "commands": {
            "my_super_command": 1,
        },
        "total_commands": 1,
        "start_date": "2026-07-01",
    }

    text = get_bot_stats_text()

    assert "⚙️ Другое действие" in text
    assert "my_super_command" not in text


@patch("services.stats.load_stats")
def test_bot_stats_exception(mock_load):
    mock_load.side_effect = Exception("boom")

    text = get_bot_stats_text()

    assert "Ошибка чтения статистики" in text
    assert "boom" in text


@patch("services.stats.load_stats")
def test_bot_stats_localizes_legacy_and_navigation_actions(mock_load):
    mock_load.return_value = {
        "commands": {
            "Nav:Analytics": 1,
            "Nav:System": 1,
            "Nav:Clients": 1,
            "/Start": 1,
            "Test:": 1,
        },
        "total_commands": 5,
        "start_date": "2026-11-15",
    }

    text = get_bot_stats_text()

    assert "📊 Аналитика" in text
    assert "⚙️ Система" in text
    assert "👥 Клиенты" in text
    assert "🚀 Запуск бота" in text
    assert "🧪 Тестовое действие" in text
    assert "Nav:" not in text
    assert "Test:" not in text
    assert "/Start" not in text


@patch("services.stats.load_stats")
def test_bot_stats_localizes_new_service_restart_actions(mock_load):
    mock_load.return_value = {
        "commands": {
            "restart_stats_http": 2,
            "restart_vps_monitor": 1,
        },
        "total_commands": 3,
        "start_date": "2026-12-11 12:00:00",
    }
    text = get_bot_stats_text()
    assert "🔁 Перезапуск статистики HTTP" in text
    assert "🔁 Перезапуск мониторинга VPS" in text


@patch("services.stats.load_stats")
def test_bot_stats_localizes_cascade_navigation_and_dynamic_actions(mock_load):
    mock_load.return_value = {
        "commands": {
            "nav:cascade": 1,
            "cascade:advanced": 1,
            "cascade:chains": 1,
            "cascade:chain:view:chain-123": 1,
            "cascade:route:on:alice": 1,
            "cascade:wizard:client:alice": 1,
            "cascade:policy:toggle:block_ads": 1,
            "system_service:naiveproxy": 1,
        },
        "total_commands": 8,
        "start_date": "2026-12-22",
    }

    text = get_bot_stats_text()

    assert "🧭 VPN-каскады" in text
    assert "⚙️ Cascade: дополнительное управление" in text
    assert "🔗 Cascade: цепочки" in text
    assert "🔎 Cascade: просмотр цепочки" in text
    assert "🟢 Cascade: включение маршрута" in text
    assert "👥 Cascade: выбор клиента" in text
    assert "⚖️ Cascade: переключение правила маршрутизации" in text
    assert "🧭 NaiveProxy" in text
    assert "chain-123" not in text
    assert "block_ads" not in text



@patch("services.stats.get_vpn_client_status_service")
@patch("services.stats.get_client_traffic")
@patch("services.stats.load_awg_registry")
def test_awg_client_stats_uses_typed_status_contract(
    mock_registry,
    mock_traffic,
    mock_status_service,
):
    mock_registry.return_value = {"alice": {"ip": "10.66.66.2"}}
    mock_traffic.return_value = {"uplink": 100, "downlink": 200, "total": 300}
    observed = datetime(2026, 12, 31, 12, 30, tzinfo=timezone.utc)
    service = Mock()
    service.get_client_status.return_value = SimpleNamespace(
        online=True,
        last_activity_at=observed,
    )
    mock_status_service.return_value = service

    from services.stats import get_client_stats_text

    result = get_client_stats_text("alice", "awg")

    service.get_client_status.assert_called_once_with("alice")
    assert "✅ Активен" in result
    assert "2026-12-31 12:30:00 UTC" in result
    assert "10.66.66.2" in result


@patch("services.stats.load_usage")
def test_naiveproxy_client_stats_displays_lifetime_traffic_without_live_status(
    mock_usage,
):
    mock_usage.return_value = {
        "clients": {
            "alice": {
                "uplink": 1024,
                "downlink": 2048,
                "total": 3072,
            }
        }
    }

    from services.stats import get_client_stats_text

    result = get_client_stats_text("alice", "naiveproxy")

    assert "📊 *Статистика: alice*" in result
    assert "⬆️ Отправлено:" in result
    assert "⬇️ Получено:" in result
    assert "🔹 Итого:" in result
    assert "Активен" not in result
    assert "Оффлайн" not in result


@patch("services.stats.get_vpn_client_status_service")
@patch("services.stats.load_usage")
def test_hysteria_client_stats_uses_typed_status_contract(
    mock_usage,
    mock_status_service,
):
    mock_usage.return_value = {
        "clients": {"alice": {"uplink": 100, "downlink": 200, "total": 300}}
    }
    service = Mock()
    service.get_client_status.return_value = SimpleNamespace(
        online=True,
        active_devices=3,
    )
    mock_status_service.return_value = service

    from services.stats import get_client_stats_text

    result = get_client_stats_text("alice", "hysteria")

    service.get_client_status.assert_called_once_with("alice")
    assert "✅ Активен · устройств: 3" in result


@patch("services.stats.get_vpn_client_status_service")
@patch("services.stats.load_usage")
def test_hysteria_client_stats_keeps_unknown_status_when_source_unavailable(
    mock_usage,
    mock_status_service,
):
    mock_usage.return_value = {
        "clients": {"alice": {"uplink": 100, "downlink": 200, "total": 300}}
    }
    service = Mock()
    service.get_client_status.return_value = SimpleNamespace(
        online=None,
        active_devices=None,
    )
    mock_status_service.return_value = service

    from services.stats import get_client_stats_text

    result = get_client_stats_text("alice", "hysteria")

    assert "⚪ Статус подключения недоступен" in result
    assert "⚫ Оффлайн" not in result
