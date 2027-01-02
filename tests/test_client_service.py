"""
Тесты для services/client_service.py — работа с VPN-клиентами.
"""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

import services.client_service as cs
from handlers import client_delivery as delivery
from services.native_mutation import NativeMutationResult, NativeMutationState
from tests import make_vpn_clients


@pytest.fixture(autouse=True)
def _isolate_durable_rename_journal(monkeypatch, request):
    monkeypatch.setattr(
        cs,
        "prepare_client_rename",
        lambda *_args, **_kwargs: {"operation_id": "test-operation"},
    )
    monkeypatch.setattr(cs, "clear_pending_client_rename", lambda *_args: None)
    monkeypatch.setattr(cs, "recover_pending_client_rename", lambda: False)
    monkeypatch.setattr(cs, "get_service_state", lambda _service: "active")
    if "rename" in request.function.__name__:
        monkeypatch.setattr(cs, "load_usage_strict", lambda: {"clients": {}})
    monkeypatch.setattr(cs, "rename_client_in_usage", lambda *_args: False)
    monkeypatch.setattr(cs, "load_awg_config", lambda: "test-awg-config")
    monkeypatch.setattr(
        cs,
        "parse_awg_peers",
        lambda _config: [
            SimpleNamespace(name=name, public_key=peer["pubkey"])
            for name, peer in cs.load_awg_registry().items()
            if isinstance(peer, dict) and peer.get("pubkey")
        ],
    )

def _configure_qr_tempdir(monkeypatch, tmp_path):
    monkeypatch.setattr(delivery.tempfile, "tempdir", str(tmp_path))



def _fake_qrencode(command, *args, **kwargs):
    output_path = command[command.index("-o") + 1]
    Path(output_path).write_bytes(b"fake_image")
    return SimpleNamespace(returncode=0)


# ==========================================================
# get_users_list
# ==========================================================



# ==========================================================
# list_vpn_clients
# ==========================================================


def test_list_vpn_clients_delegates_to_protocol_adapter(monkeypatch):
    adapter = SimpleNamespace(
        list_clients=lambda: make_vpn_clients(["alice", "bob"], "vless")
    )
    monkeypatch.setattr(
        cs,
        "get_vpn_client_list_service",
        lambda _proto: adapter,
    )

    clients = cs.list_vpn_clients("vless")

    assert [client.username for client in clients] == ["alice", "bob"]
    assert all(isinstance(client, cs.VpnClient) for client in clients)
    assert not hasattr(cs, "get_users_list")


def test_list_vpn_clients_unknown_proto(monkeypatch):
    def unknown(_protocol):
        raise ValueError("unknown protocol")

    monkeypatch.setattr(cs, "get_vpn_client_list_service", unknown)
    with pytest.raises(ValueError, match="unknown protocol"):
        cs.list_vpn_clients("unknown")


# ==========================================================
# rename_client
# ==========================================================


def test_rename_client_success(monkeypatch, tmp_path):
    """Успешное переименование — все шаги пройдены"""
    # Мокаем все зависимости
    monkeypatch.setattr(cs, "rename_client_in_usage", lambda old, new: True)
    monkeypatch.setattr(cs, "load_xray_config", lambda: {"inbounds": []})
    monkeypatch.setattr(cs, "rename_client_in_config", lambda cfg, old, new: False)
    monkeypatch.setattr(
        cs,
        "load_awg_registry",
        lambda: {"old_name": {"ip": "10.0.0.1", "pubkey": "public-key-old"}},
    )
    monkeypatch.setattr(cs, "save_awg_registry", lambda reg: None)
    monkeypatch.setattr(cs, "rename_peer_in_config", lambda old, new: True)
    monkeypatch.setattr(cs, "load_client_bindings", dict)
    monkeypatch.setattr(cs, "save_client_bindings", lambda bindings: None)

    # Мокаем subprocess.run чтобы не вызывать реальный systemctl
    # Пользовательские AWG-конфиги физически на сервере не хранятся.
    errors = cs.rename_client("old_name", "new_name")

    assert errors == []


def test_rename_client_not_in_usage(monkeypatch, tmp_path):
    """Клиент не найден в usage.json — предупреждение"""
    monkeypatch.setattr(cs, "rename_client_in_usage", lambda old, new: False)
    monkeypatch.setattr(cs, "load_xray_config", lambda: {"inbounds": []})
    monkeypatch.setattr(cs, "rename_client_in_config", lambda cfg, old, new: False)
    monkeypatch.setattr(cs, "load_awg_registry", dict)
    monkeypatch.setattr(cs, "save_awg_registry", lambda reg: None)
    monkeypatch.setattr(cs, "load_client_bindings", dict)
    monkeypatch.setattr(cs, "save_client_bindings", lambda bindings: None)
    errors = cs.rename_client("old_name", "new_name")

    assert "Клиент не найден ни в одном хранилище" in errors


def test_rename_client_updates_bindings(monkeypatch, tmp_path):
    """Переименование обновляет привязки клиентов"""
    monkeypatch.setattr(cs, "rename_client_in_usage", lambda old, new: True)
    monkeypatch.setattr(cs, "load_xray_config", lambda: {"inbounds": []})
    monkeypatch.setattr(cs, "rename_client_in_config", lambda cfg, old, new: False)
    monkeypatch.setattr(cs, "load_awg_registry", dict)
    monkeypatch.setattr(cs, "save_awg_registry", lambda reg: None)
    monkeypatch.setattr(cs, "rename_peer_in_config", lambda old, new: None)
    test_bindings = {"123456": ["old_name", "other_user"]}
    saved_bindings = {}
    monkeypatch.setattr(cs, "load_client_bindings", lambda: test_bindings)
    monkeypatch.setattr(
        cs,
        "save_client_bindings",
        lambda bindings: saved_bindings.update({"data": bindings}),
    )

    cs.rename_client("old_name", "new_name")

    assert "new_name" in saved_bindings["data"]["123456"]
    assert "old_name" not in saved_bindings["data"]["123456"]


@pytest.mark.parametrize(
    ("loader_name", "error_text"),
    [
        ("load_xray_config", "xray load failed"),
        ("load_awg_registry", "awg load failed"),
        ("load_client_bindings", "bindings load failed"),
    ],
)
def test_rename_client_aborts_when_critical_storage_load_fails(
    monkeypatch,
    loader_name,
    error_text,
):
    def broken_loader():
        raise RuntimeError(error_text)

    monkeypatch.setattr(cs, "load_xray_config", lambda: {"inbounds": []})
    monkeypatch.setattr(cs, "load_awg_registry", lambda: {})
    monkeypatch.setattr(cs, "load_client_bindings", lambda: {})
    monkeypatch.setattr(cs, loader_name, broken_loader)

    errors = cs.rename_client("old", "new")

    expected_prefix = {
        "load_xray_config": "Xray",
        "load_awg_registry": "AWG",
        "load_client_bindings": "bindings",
    }[loader_name]

    assert errors == [f"{expected_prefix}: {error_text}"]


# ==========================================================
def test_show_history_action_edits_existing_screen(monkeypatch):
    """При mid история редактирует текущий экран, а не создаёт дубликат."""
    from unittest.mock import Mock


    monkeypatch.setattr(delivery, "load_history", lambda: [])

    mock_bot = Mock()

    delivery.show_history_action(mock_bot, 123, mid=456)

    mock_bot.edit_message_text.assert_called_once()
    mock_bot.send_message.assert_not_called()

    call_args = mock_bot.edit_message_text.call_args
    assert call_args.args[0] == "📜 История пуста. Совершите любое действие."
    assert call_args.args[1] == 123
    assert call_args.args[2] == 456


def test_show_history_action_empty(monkeypatch):
    """Пустая история — сообщение 'История пуста'."""

    monkeypatch.setattr(delivery, "load_history", lambda: [])

    mock_bot = Mock()
    delivery.show_history_action(mock_bot, 123)

    mock_bot.send_message.assert_called_once()
    call_args = mock_bot.send_message.call_args
    assert "История пуста" in call_args[0][1]


def test_show_history_action_with_entries(monkeypatch):
    """История с записями — форматированный вывод."""

    history = [
        {
            "time": "2026-07-07 10:00",
            "action": "СОЗДАНИЕ",
            "target": "user1",
            "status": "SUCCESS",
            "details": "VLESS",
        },
        {
            "time": "2026-07-07 11:00",
            "action": "УДАЛЕНИЕ",
            "target": "user2",
            "status": "SUCCESS",
            "details": "",
        },
    ]

    monkeypatch.setattr(delivery, "load_history", lambda: history)

    mock_bot = Mock()
    delivery.show_history_action(mock_bot, 123)

    mock_bot.send_message.assert_called_once()
    call_args = mock_bot.send_message.call_args
    text = call_args[0][1]
    assert "user1" in text
    assert "user2" in text
    assert "СОЗДАН" in text
    assert "УДАЛЁН" in text


def test_rename_client_usage_exception():
    """
    Ошибка usage.json добавляется в errors
    """
    with (
        patch("services.client_service.get_all_vless_clients", return_value=[]),
        patch("services.client_service.load_xray_config", return_value={}),
        patch("services.client_service.load_awg_registry", return_value={}),
        patch(
            "services.client_service.rename_client_in_usage",
            side_effect=Exception("usage fail"),
        ),
    ):
        result = cs.rename_client("old", "new")

        assert any("usage" in x for x in result)


def test_rename_client_updates_binding_string():
    """
    Проверка если binding хранится строкой, а не списком
    """
    with (
        patch("services.client_service.get_all_vless_clients", return_value=[]),
        patch("services.client_service.load_xray_config", return_value={}),
        patch("services.client_service.load_awg_registry", return_value={}),
        patch("services.client_service.rename_client_in_usage", return_value=False),
        patch(
            "services.client_service.load_client_bindings", return_value={"100": "old"}
        ),
        patch("services.client_service.save_client_bindings") as save,
    ):
        cs.rename_client("old", "new")

        save.assert_called_once()

        saved = save.call_args.args[0]

        assert saved["100"] == ["new"]


def test_send_qr_or_conf_vless_success(monkeypatch, tmp_path):
    bot = Mock()
    _configure_qr_tempdir(monkeypatch, tmp_path)

    with (
        patch("handlers.client_delivery.xray_get_link", return_value="vless://test"),
        patch(
            "handlers.client_delivery.subprocess.run",
            side_effect=_fake_qrencode,
        ),
    ):
        delivery.send_qr_or_conf(bot, 100, "client1", "vless")

    bot.send_photo.assert_called_once()
    assert list(tmp_path.iterdir()) == []

def test_send_qr_or_conf_hysteria_sends_qr_before_link(monkeypatch, tmp_path):
    bot = Mock()
    link = (
        "hysteria2://user:pass@1.2.3.4:53743/"
        "?obfs=salamander&obfs-password=secret&sni=1.2.3.4&insecure=0#user"
    )
    monkeypatch.setattr(delivery, "SERVER_IP", "1.2.3.4")
    _configure_qr_tempdir(monkeypatch, tmp_path)

    with (
        patch("handlers.client_delivery.hysteria_get_link", return_value=link),
        patch(
            "handlers.client_delivery.subprocess.run",
            side_effect=_fake_qrencode,
        ),
    ):
        delivery.send_qr_or_conf(bot, 100, "user", "hysteria")

    assert [item[0] for item in bot.method_calls] == [
        "send_photo",
        "send_message",
    ]
    caption = bot.send_photo.call_args.kwargs["caption"]
    assert "Сервер: `1.2.3.4:53743`" in caption
    assert "Транспорт: `UDP`" in caption
    assert "SNI: `1.2.3.4`" in caption
    assert "Поток:" not in caption
    link_message = bot.send_message.call_args.args[1]
    assert "hysteria2://" in link_message
    assert list(tmp_path.iterdir()) == []

def test_send_qr_or_conf_vless_no_link():
    bot = Mock()

    with patch("handlers.client_delivery.xray_get_link", return_value=None):
        import pytest

        with pytest.raises(ValueError, match="Link not found"):
            delivery.send_qr_or_conf(bot, 100, "client1", "vless")


def test_send_qr_or_conf_vless_escapes_username_in_markdown(
    monkeypatch, tmp_path
):
    bot = Mock()
    _configure_qr_tempdir(monkeypatch, tmp_path)

    with (
        patch("handlers.client_delivery.xray_get_link", return_value="vless://test"),
        patch(
            "handlers.client_delivery.subprocess.run",
            side_effect=_fake_qrencode,
        ),
    ):
        delivery.send_qr_or_conf(bot, 100, "user_test", "vless")

    caption = bot.send_photo.call_args.kwargs["caption"]
    assert "*VLESS QR:* `user_test`" in caption
    assert list(tmp_path.iterdir()) == []

def test_send_qr_or_conf_awg_no_config():
    bot = Mock()

    with patch("handlers.client_delivery.awg_get_config", return_value=None):
        import pytest

        with pytest.raises(ValueError, match="Config not found"):
            delivery.send_qr_or_conf(bot, 100, "client1", "awg")


def test_show_history_action_html_escapes_dynamic_fields(monkeypatch):
    """Спецсимволы в истории безопасны для Telegram HTML."""
    history = [
        {
            "time": "15.11 <16:25> & test",
            "action": "СОЗДАНИЕ",
            "target": "Zver_2 [test] <client>",
            "status": "SUCCESS",
            "details": "name_*_[x]_`tag` <broken> & value",
        }
    ]
    monkeypatch.setattr(delivery, "load_history", lambda: history)
    bot = Mock()

    delivery.show_history_action(bot, 123)

    args, kwargs = bot.send_message.call_args
    text = args[1]
    assert kwargs["parse_mode"] == "HTML"
    assert "15.11 &lt;16:25&gt; &amp; test" in text
    assert "Zver_2 [test] &lt;client&gt;" in text
    assert "name_*_[x]_`tag` &lt;broken&gt; &amp; value" in text
    assert "<b>Действие:</b> СОЗДАН КЛИЕНТ" in text


def test_show_history_action_missing_file(monkeypatch):
    """
    История отсутствует -> пустая история.
    Проверяем поведение через публичную зависимость load_history().
    """
    bot = Mock()

    monkeypatch.setattr(delivery, "load_history", lambda: [])

    delivery.show_history_action(bot, 100)

    bot.send_message.assert_called_once()
    assert "История пуста" in bot.send_message.call_args.args[1]


def test_show_history_action_bad_json(monkeypatch):
    """Ошибка чтения повреждённой истории обрабатывается без падения handler."""
    monkeypatch.setattr(
        delivery,
        "load_history",
        Mock(side_effect=ValueError("broken json")),
    )
    bot = Mock()

    delivery.show_history_action(bot, 100)

    bot.send_message.assert_called_once()
    assert "Ошибка" in bot.send_message.call_args.args[1]


def test_show_history_action_send_error(monkeypatch):
    """Ошибка Telegram при первом ответе не ломает обработчик."""
    monkeypatch.setattr(delivery, "load_history", lambda: [])
    bot = Mock()
    bot.send_message.side_effect = [Exception("telegram fail"), None]

    delivery.show_history_action(bot, 100)

    assert bot.send_message.call_count == 2


def test_send_qr_or_conf_vless_multiple_links():
    bot = Mock()

    with (
        patch("handlers.client_delivery.xray_get_link", return_value="link1\nlink2"),
        patch(
            "handlers.client_delivery.load_xray_config",
            return_value={
                "inbounds": [
                    {"protocol": "vless", "port": 443},
                    {"protocol": "vless", "port": 2096},
                ]
            },
        ),
    ):
        delivery.send_qr_or_conf(bot, 100, "client1", "vless")

    bot.send_message.assert_called_once()


def test_send_qr_or_conf_awg_escapes_username_in_markdown(
    monkeypatch, tmp_path
):
    bot = Mock()
    monkeypatch.setattr(delivery, "get_awg_listen_port", lambda: "58352")
    _configure_qr_tempdir(monkeypatch, tmp_path)

    with (
        patch("handlers.client_delivery.awg_get_config", return_value="awg-config"),
        patch(
            "handlers.client_delivery.load_awg_registry",
            return_value={"user_test": {"ip": "10.66.66.10"}},
        ),
        patch(
            "handlers.client_delivery.subprocess.run",
            side_effect=_fake_qrencode,
        ),
    ):
        delivery.send_qr_or_conf(bot, 100, "user_test", "awg")

    caption = bot.send_photo.call_args.kwargs["caption"]
    assert "*AWG QR + Конфиг:* `user_test`" in caption
    assert list(tmp_path.iterdir()) == []

def test_send_qr_or_conf_awg_success(monkeypatch, tmp_path):
    bot = Mock()
    monkeypatch.setattr(delivery, "get_awg_listen_port", lambda: "58352")
    _configure_qr_tempdir(monkeypatch, tmp_path)

    with (
        patch("handlers.client_delivery.awg_get_config", return_value="awg-config"),
        patch(
            "handlers.client_delivery.load_awg_registry",
            return_value={"client1": {"ip": "10.66.66.10"}},
        ),
        patch(
            "handlers.client_delivery.subprocess.run",
            side_effect=_fake_qrencode,
        ),
    ):
        delivery.send_qr_or_conf(bot, 100, "client1", "awg")

    bot.send_photo.assert_called_once()
    bot.send_document.assert_called_once()
    assert list(tmp_path.iterdir()) == []

def test_send_qr_or_conf_send_vless_links(monkeypatch, tmp_path):
    bot = Mock()
    _configure_qr_tempdir(monkeypatch, tmp_path)

    with (
        patch("handlers.client_delivery.xray_get_link", return_value="vless://test"),
        patch(
            "handlers.client_delivery.subprocess.run",
            side_effect=_fake_qrencode,
        ),
    ):
        delivery.send_qr_or_conf(bot, 100, "client1", "vless")

    bot.send_photo.assert_called_once()
    bot.send_message.assert_not_called()
    assert list(tmp_path.iterdir()) == []

def test_rename_client_xray_exception():
    """
    Ошибка Xray добавляется в errors
    """
    with (
        patch("services.client_service.get_all_vless_clients", return_value=[]),
        patch("services.client_service.load_xray_config", return_value={}),
        patch("services.client_service.rename_client_in_config", return_value=True),
        patch(
            "services.client_service.apply_xray_config",
            side_effect=Exception("xray fail"),
        ),
    ):
        result = cs.rename_client("old", "new")
        print("DEBUG RESULT:", result)

    assert any("Xray" in x for x in result)


def test_rename_client_xray_reload_exception_path():
    """
    Реальный проход Xray ветки до reload_xray()
    """
    with (
        patch("services.client_service.get_all_vless_clients", return_value=["old"]),
        patch("services.client_service.load_xray_config", return_value={}),
        patch("services.client_service.rename_client_in_config", return_value=True),
        patch(
            "services.client_service.apply_xray_config",
            side_effect=Exception("reload fail"),
        ),
        patch("services.client_service.load_awg_registry", return_value={}),
        patch("services.client_service.rename_client_in_usage", return_value=False),
    ):
        result = cs.rename_client("old", "new")
        print("DEBUG RESULT:", result)

    assert any("Xray" in x for x in result)


def test_rename_client_xray_reload_success():
    """
    Успешное переименование через Xray + reload
    """
    with (
        patch("services.client_service.get_all_vless_clients", return_value=["old"]),
        patch("services.client_service.load_xray_config", return_value={}),
        patch("services.client_service.rename_client_in_config", return_value=True),
        patch("services.client_service.apply_xray_config") as apply_mock,
        patch("services.client_service.load_awg_registry", return_value={}),
        patch("services.client_service.rename_client_in_usage", return_value=False),
    ):
        cs.rename_client("old", "new")

    apply_mock.assert_called_once()
    assert apply_mock.call_args.kwargs["service_policy"] == "preserve"


def test_rename_client_awg_config_returns_false_rolls_back_registry():
    """
    Если AWG registry уже изменён, но awg0.conf не удалось переименовать,
    операция должна завершиться ошибкой и registry должен быть восстановлен.
    """
    registry = {"old": {"pubkey": "key"}}

    with (
        patch("services.client_service.get_all_vless_clients", return_value=[]),
        patch("services.client_service.load_xray_config", return_value={}),
        patch(
            "services.client_service.load_awg_registry",
            return_value=registry.copy(),
        ),
        patch("services.client_service.save_awg_registry") as save_registry,
        patch("services.client_service.rename_client_in_usage", return_value=False),
        patch("services.client_service.rename_peer_in_config", return_value=False),
    ):
        result = cs.rename_client("old", "new")

    assert result
    assert any("AWG" in error for error in result)

    # Первый save — новое состояние, второй — rollback исходного.
    assert save_registry.call_count == 2
    assert save_registry.call_args_list[0].args[0] == {"new": {"pubkey": "key"}}
    assert save_registry.call_args_list[1].args[0] == {"old": {"pubkey": "key"}}


def test_rename_client_awg_config_rolls_back_after_bindings_failure():
    """
    Если AWG registry и awg0.conf уже изменены, а следующий этап падает,
    оба изменения должны быть откатаны.
    """
    registry = {"old": {"pubkey": "key"}}

    with (
        patch("services.client_service.get_all_vless_clients", return_value=[]),
        patch("services.client_service.load_xray_config", return_value={}),
        patch(
            "services.client_service.load_awg_registry",
            return_value=registry.copy(),
        ),
        patch("services.client_service.save_awg_registry") as save_registry,
        patch("services.client_service.rename_client_in_usage", return_value=False),
        patch(
            "services.client_service.rename_peer_in_config",
            side_effect=[True, True],
        ) as rename_peer,
        patch(
            "services.client_service.load_client_bindings",
            return_value={"100": ["old"]},
        ),
        patch(
            "services.client_service.save_client_bindings",
            side_effect=Exception("bindings fail"),
        ),
    ):
        result = cs.rename_client("old", "new")

    assert any("bindings" in error for error in result)

    # AWG registry: новое состояние + rollback.
    assert save_registry.call_count == 2
    assert save_registry.call_args_list[0].args[0] == {"new": {"pubkey": "key"}}
    assert save_registry.call_args_list[1].args[0] == {"old": {"pubkey": "key"}}

    # awg0.conf: rename old -> new + rollback new -> old.
    assert rename_peer.call_args_list[0].args == ("old", "new")
    assert rename_peer.call_args_list[1].args == ("new", "old")


def test_rename_client_awg_rollback_config_failure_is_reported():
    """
    Если основной AWG rename прошёл, но rollback awg0.conf не удался,
    ошибка rollback должна попасть в результат.
    """
    registry = {"old": {"pubkey": "key"}}

    with (
        patch("services.client_service.get_all_vless_clients", return_value=[]),
        patch("services.client_service.load_xray_config", return_value={}),
        patch(
            "services.client_service.load_awg_registry",
            return_value=registry.copy(),
        ),
        patch("services.client_service.save_awg_registry"),
        patch("services.client_service.rename_client_in_usage", return_value=False),
        patch(
            "services.client_service.rename_peer_in_config",
            side_effect=[
                True,
                False,
            ],
        ) as rename_peer,
        patch(
            "services.client_service.load_client_bindings",
            return_value={"100": ["old"]},
        ),
        patch(
            "services.client_service.save_client_bindings",
            side_effect=Exception("bindings fail"),
        ),
    ):
        result = cs.rename_client("old", "new")

    assert any("bindings" in error for error in result)
    assert any("rollback AWG" in error for error in result)
    assert rename_peer.call_args_list[0].args == ("old", "new")
    assert rename_peer.call_args_list[1].args == ("new", "old")


def test_rename_client_awg_exception():
    """
    Ошибка AWG ветки добавляется в errors
    """
    with (
        patch("services.client_service.get_all_vless_clients", return_value=[]),
        patch("services.client_service.load_xray_config", return_value={}),
        patch("services.client_service.rename_client_in_usage", return_value=False),
        patch("services.client_service.load_awg_registry", return_value={"old": {}}),
        patch("services.client_service.save_awg_registry"),
        patch(
            "services.client_service.rename_peer_in_config",
            side_effect=Exception("awg fail"),
        ),
    ):
        result = cs.rename_client("old", "new")

    assert any("AWG" in x for x in result)


def test_rename_client_bindings_exception():
    """
    Ошибка обновления bindings добавляется в errors
    """
    with (
        patch("services.client_service.get_all_vless_clients", return_value=[]),
        patch("services.client_service.load_xray_config", return_value={}),
        patch("services.client_service.load_awg_registry", return_value={}),
        patch("services.client_service.rename_client_in_usage", return_value=False),
        patch(
            "services.client_service.load_client_bindings",
            return_value={"100": ["old"]},
        ),
        patch(
            "services.client_service.save_client_bindings",
            side_effect=Exception("bindings fail"),
        ),
    ):
        result = cs.rename_client("old", "new")

    assert any("bindings" in x for x in result)


def test_rename_client_vless_validator_duplicate():
    """
    Валидатор Xray запрещает новое имя
    """
    with (
        patch("services.client_service.get_all_vless_clients", return_value=[]),
        patch("services.client_service.load_xray_config", return_value={}),
        patch("services.client_service.load_awg_registry", return_value={}),
        patch("utils.validators.is_username_unique_vless", return_value=False),
    ):
        result = cs.rename_client("old", "new")

    assert any("Xray" in x for x in result)


def test_rename_client_awg_validator_duplicate():
    """
    Валидатор AWG запрещает новое имя
    """
    with (
        patch("services.client_service.get_all_vless_clients", return_value=[]),
        patch("services.client_service.load_xray_config", return_value={}),
        patch("services.client_service.load_awg_registry", return_value={}),
        patch("utils.validators.is_username_unique_vless", return_value=True),
        patch("utils.validators.is_username_unique_awg", return_value=False),
    ):
        result = cs.rename_client("old", "new")

    assert any("AWG" in x for x in result)


def test_rename_client_name_validation_exception():
    """
    Ошибка проверки уникальности имени
    """
    with (
        patch("services.client_service.get_all_vless_clients", return_value=[]),
        patch("services.client_service.load_xray_config", return_value={}),
        patch("services.client_service.load_awg_registry", return_value={}),
        patch(
            "utils.validators.is_username_unique_vless",
            side_effect=Exception("validator fail"),
        ),
    ):
        result = cs.rename_client("old", "new")

    assert any("Ошибка проверки имени" in x for x in result)


def test_rename_client_xray_check_exception():
    """
    Ошибка проверки Xray не ломает переименование
    """
    with (
        patch("services.client_service.get_all_vless_clients", return_value=[]),
        patch("services.client_service.load_xray_config", return_value={}),
        patch(
            "services.client_service.rename_client_in_config",
            side_effect=Exception("xray check fail"),
        ),
        patch("services.client_service.load_awg_registry", return_value={}),
        patch("services.client_service.rename_client_in_usage", return_value=False),
    ):
        result = cs.rename_client("old", "new")

    assert any("не найден" in x or "Xray" in x for x in result)


def test_delete_client_vless_commits_metadata_inside_xray_transaction(
    monkeypatch,
):
    calls = []
    record = {"operation_id": "operation-1"}

    monkeypatch.setattr(cs, "load_xray_config", lambda: {"inbounds": []})
    monkeypatch.setattr(
        cs,
        "remove_client_from_all_inbounds",
        lambda config, username: calls.append(("xray", username)) or 1,
    )
    monkeypatch.setattr(
        cs,
        "prepare_delete",
        lambda proto, username, **kwargs: (
            calls.append(("prepare", proto, username)) or record
        ),
    )
    monkeypatch.setattr(
        cs,
        "set_delete_phase",
        lambda operation_id, phase: calls.append(("phase", phase)),
    )
    monkeypatch.setattr(
        cs,
        "clear_pending_delete",
        lambda operation_id: calls.append(("clear", operation_id)),
    )
    monkeypatch.setattr(
        cs,
        "_remove_client_metadata",
        lambda username, proto=None: calls.append(("metadata", username, proto)),
    )

    def fake_apply(config, **kwargs):
        calls.append(("apply", kwargs["expected_config"]))
        calls.append(("service_policy", kwargs["service_policy"]))
        kwargs["on_commit"]()

    monkeypatch.setattr(cs, "apply_xray_config", fake_apply)

    cs.delete_client("client1", "vless")

    assert calls == [
        ("xray", "client1"),
        ("prepare", "vless", "client1"),
        ("apply", {"inbounds": []}),
        ("service_policy", "preserve"),
        ("phase", "protocol_applied"),
        ("metadata", "client1", "vless"),
        ("phase", "metadata_applied"),
        ("phase", "committed"),
        ("clear", "operation-1"),
    ]


def _mock_awg_delete_preflight(monkeypatch):
    from services.awg import config_manager

    monkeypatch.setattr(
        cs,
        "load_awg_registry",
        lambda: {"client1": {"pubkey": "PUBLIC_KEY", "ip": "10.66.66.10"}},
    )
    monkeypatch.setattr(config_manager, "load_awg_config", lambda: "[Interface]")
    monkeypatch.setattr(config_manager, "parse_awg_peers", lambda _config: [])


def test_delete_client_awg_commits_metadata_inside_awg_transaction(monkeypatch):
    calls = []
    record = {"operation_id": "operation-2"}
    _mock_awg_delete_preflight(monkeypatch)
    monkeypatch.setattr(
        cs,
        "prepare_delete",
        lambda proto, username, **kwargs: (
            calls.append(("prepare", proto, username, kwargs)) or record
        ),
    )
    monkeypatch.setattr(
        cs,
        "set_delete_phase",
        lambda operation_id, phase: calls.append(("phase", phase)),
    )
    monkeypatch.setattr(
        cs,
        "clear_pending_delete",
        lambda operation_id: calls.append(("clear", operation_id)),
    )
    monkeypatch.setattr(
        cs,
        "_remove_client_metadata",
        lambda username, proto=None: calls.append(("metadata", username, proto)),
    )

    def fake_delete(username, *, on_commit=None, operation_id=None):
        calls.append(("awg", username))
        on_commit()
        return NativeMutationResult(
            True, "Удалён", NativeMutationState.COMMITTED
        )

    monkeypatch.setattr(cs, "awg_del_user", fake_delete)

    cs.delete_client("client1", "awg")

    assert calls == [
        (
            "prepare",
            "awg",
            "client1",
            {"public_key": "PUBLIC_KEY", "ip": "10.66.66.10"},
        ),
        ("awg", "client1"),
        ("phase", "protocol_applied"),
        ("metadata", "client1", "awg"),
        ("phase", "metadata_applied"),
        ("phase", "committed"),
        ("clear", "operation-2"),
    ]


def test_delete_client_awg_failure_keeps_journal_when_recovery_fails(monkeypatch):
    _mock_awg_delete_preflight(monkeypatch)
    record = {"operation_id": "operation-3"}
    monkeypatch.setattr(cs, "prepare_delete", lambda *args, **kwargs: record)
    monkeypatch.setattr(
        cs,
        "awg_del_user",
        lambda username, **kwargs: NativeMutationResult(
            False, "AWG runtime delete failed", NativeMutationState.NOT_COMMITTED
        ),
    )
    monkeypatch.setattr(
        cs,
        "recover_pending_client_delete",
        lambda: (_ for _ in ()).throw(RuntimeError("recovery failed")),
    )

    with pytest.raises(RuntimeError, match="recovery failed"):
        cs.delete_client("client1", "awg")


def test_get_client_protocol_in_both(monkeypatch):
    monkeypatch.setattr(
        cs,
        "list_vpn_clients",
        lambda proto: (
            make_vpn_clients(["user1"], proto)
            if proto in ("vless", "awg")
            else ()
        ),
    )
    import pytest

    with pytest.raises(ValueError, match="одновременно присутствует"):
        cs.get_client_protocol("user1")


def test_get_client_protocol_in_neither(monkeypatch):
    monkeypatch.setattr(cs, "list_vpn_clients", lambda proto: [])
    assert cs.get_client_protocol("user1") is None


def test_remove_client_metadata_updates_both_stores(monkeypatch):
    usage = {
        "clients": {"Alice": {"total": 100}, "other": {"total": 200}},
        "updated": "keep",
    }
    bindings = {"1": ["Alice", "other"], "2": "alice", "3": ["other"]}
    saved_usage = []
    saved_bindings = []

    monkeypatch.setattr(cs, "load_usage_strict", lambda: usage.copy() | {
        "clients": usage["clients"].copy()
    })
    monkeypatch.setattr(cs, "load_client_bindings", lambda: bindings.copy())
    monkeypatch.setattr(
        cs,
        "save_usage_strict",
        lambda data: (saved_usage.append(data), usage.update(data)),
    )
    def save_bindings(data):
        saved_bindings.append(data)
        bindings.clear()
        bindings.update(data)

    monkeypatch.setattr(cs, "save_client_bindings", save_bindings)

    cs._remove_client_metadata("alice")

    assert "alice" not in usage["clients"]
    assert usage["clients"]["other"] == {"total": 200}
    assert bindings == {"1": ["other"], "3": ["other"]}
    assert len(saved_usage) == 1
    assert len(saved_bindings) == 1


def test_remove_client_metadata_restores_usage_if_bindings_save_fails(monkeypatch):
    original_usage = {"clients": {"alice": {"total": 100}, "other": {}}}
    usage = {"clients": original_usage["clients"].copy()}
    original_bindings = {"1": ["alice", "other"]}
    bindings = {"1": ["alice", "other"]}
    binding_calls = 0

    monkeypatch.setattr(
        cs,
        "load_usage_strict",
        lambda: {"clients": usage["clients"].copy()},
    )
    monkeypatch.setattr(cs, "load_client_bindings", lambda: bindings.copy())

    def save_usage(data):
        usage.clear()
        usage.update({"clients": data["clients"].copy()})

    def save_bindings(data):
        nonlocal binding_calls
        binding_calls += 1
        if binding_calls == 1:
            raise OSError("bindings disk full")
        bindings.clear()
        bindings.update(data)

    monkeypatch.setattr(cs, "save_usage_strict", save_usage)
    monkeypatch.setattr(cs, "save_client_bindings", save_bindings)

    with pytest.raises(OSError, match="bindings disk full"):
        cs._remove_client_metadata("alice")

    assert usage == original_usage
    assert bindings == original_bindings
    assert binding_calls == 2



def test_remove_client_metadata_cleans_naiveproxy_counters_and_keeps_offsets(
    monkeypatch,
):
    usage = {"clients": {}}
    bindings = {}
    state = {
        "files": {"12345": 9876},
        "clients": {
            "Alice": {"uplink": 100, "downlink": 200},
            "other": {"uplink": 300, "downlink": 400},
        },
    }
    saved_state = []

    monkeypatch.setattr(cs, "load_usage_strict", lambda: usage.copy())
    monkeypatch.setattr(cs, "load_client_bindings", lambda: bindings.copy())
    monkeypatch.setattr(cs, "load_naiveproxy_traffic_state", lambda: {
        "files": state["files"].copy(),
        "clients": state["clients"].copy(),
    })

    def save_state(data):
        saved_state.append(data)
        state.clear()
        state.update(data)

    monkeypatch.setattr(cs, "save_naiveproxy_traffic_state", save_state)

    cs._remove_client_metadata("alice", proto="naiveproxy")

    assert state["files"] == {"12345": 9876}
    assert state["clients"] == {"other": {"uplink": 300, "downlink": 400}}
    assert len(saved_state) == 1


def test_remove_client_metadata_restores_naiveproxy_state_if_write_fails(
    monkeypatch,
):
    original = {
        "files": {"12345": 9876},
        "clients": {"alice": {"uplink": 100, "downlink": 200}},
    }
    state = {
        "files": original["files"].copy(),
        "clients": original["clients"].copy(),
    }
    writes = 0

    monkeypatch.setattr(cs, "load_usage_strict", lambda: {})
    monkeypatch.setattr(cs, "load_client_bindings", lambda: {})
    monkeypatch.setattr(
        cs,
        "load_naiveproxy_traffic_state",
        lambda: {
            "files": state["files"].copy(),
            "clients": state["clients"].copy(),
        },
    )

    def save_state(data):
        nonlocal writes
        writes += 1
        state.clear()
        state.update(data)
        if writes == 1:
            raise OSError("traffic state disk full")

    monkeypatch.setattr(cs, "save_naiveproxy_traffic_state", save_state)

    with pytest.raises(OSError, match="traffic state disk full"):
        cs._remove_client_metadata("alice", proto="naiveproxy")

    assert state == original
    assert writes == 2



def test_remove_client_metadata_fails_closed_on_naive_state_read_error(monkeypatch):
    monkeypatch.setattr(cs, "load_usage_strict", lambda: {})
    monkeypatch.setattr(cs, "load_client_bindings", lambda: {})
    monkeypatch.setattr(
        cs,
        "load_naiveproxy_traffic_state",
        lambda: (_ for _ in ()).throw(ValueError("corrupt NaiveProxy state")),
    )
    monkeypatch.setattr(
        cs,
        "save_naiveproxy_traffic_state",
        lambda _state: pytest.fail("corrupt state must not be overwritten"),
    )

    with pytest.raises(ValueError, match="corrupt NaiveProxy state"):
        cs._remove_client_metadata("alice", proto="naiveproxy")

def test_remove_client_metadata_fails_closed_on_usage_read_error(monkeypatch):
    monkeypatch.setattr(
        cs,
        "load_usage_strict",
        lambda: (_ for _ in ()).throw(ValueError("corrupt usage")),
    )
    monkeypatch.setattr(
        cs,
        "load_client_bindings",
        lambda: pytest.fail("bindings must not be changed after usage read fails"),
    )

    with pytest.raises(ValueError, match="corrupt usage"):
        cs._remove_client_metadata("alice")

def test_delete_client_unknown_proto():
    import pytest

    with pytest.raises(ValueError, match="Unknown protocol"):
        cs.delete_client("user1", "unknown")


def test_send_qr_or_conf_vless_config_only_empty():
    bot = Mock()
    with patch("handlers.client_delivery.xray_get_link", return_value="\n  \n"):
        import pytest

        with pytest.raises(ValueError, match="VLESS links not found"):
            delivery.send_qr_or_conf(bot, 100, "client1", "vless", config_only=True)


def test_send_qr_or_conf_vless_config_only_urlsplit_exception(monkeypatch):
    bot = Mock()

    def fake_urlsplit(*args, **kwargs):
        raise ValueError("bad url")

    monkeypatch.setattr(delivery, "urlsplit", fake_urlsplit)

    with patch("handlers.client_delivery.xray_get_link", return_value="bad_link"):
        delivery.send_qr_or_conf(bot, 100, "client1", "vless", config_only=True)

    call_args = bot.send_message.call_args
    assert "🔗 VLESS" in call_args[0][1]


def test_send_qr_or_conf_awg_missing_listen_port(monkeypatch, tmp_path):
    bot = Mock()
    monkeypatch.setattr(delivery, "get_awg_listen_port", lambda: "N/A")
    monkeypatch.setattr(delivery, "awg_get_config", lambda username: "awg-config")
    monkeypatch.setattr(
        delivery,
        "load_awg_registry",
        lambda: {"client1": {"ip": "10.66.66.10"}},
    )
    _configure_qr_tempdir(monkeypatch, tmp_path)
    monkeypatch.setattr(delivery.subprocess, "run", _fake_qrencode)

    delivery.send_qr_or_conf(bot, 100, "client1", "awg")

    bot.send_photo.assert_called_once()
    bot.send_document.assert_called_once()
    assert "N/A" in bot.send_photo.call_args.kwargs["caption"]
    assert list(tmp_path.iterdir()) == []

def test_send_qr_or_conf_unknown_proto():
    bot = Mock()
    import pytest

    with pytest.raises(ValueError, match="Unknown protocol"):
        delivery.send_qr_or_conf(bot, 100, "client1", "unknown")


def test_show_history_action_send_exception(monkeypatch):
    monkeypatch.setattr(delivery, "load_history", lambda: 1 / 0)
    bot = Mock()
    bot.send_message.side_effect = Exception("send fail")

    # Должно перехватить внешнее исключение, попытаться отправить ошибку,
    # перехватить внутреннее исключение и залогировать его, не упав.
    delivery.show_history_action(bot, 123)


def test_show_history_action_all_action_types(monkeypatch):
    history = [
        {
            "time": "1",
            "action": "ПЕРЕИМЕНОВАНИЕ",
            "target": "t",
            "status": "SUCCESS",
            "details": "",
        },
        {
            "time": "2",
            "action": "СОЗДАНИЕ БЭКАПА",
            "target": "t",
            "status": "SUCCESS",
            "details": "",
        },
        {
            "time": "3",
            "action": "УДАЛЕНИЕ SSH-КЛЮЧА",
            "target": "t",
            "status": "SUCCESS",
            "details": "",
        },
        {
            "time": "4",
            "action": "ЗАВЕРШЕНИЕ ПРОЦЕССА",
            "target": "t",
            "status": "SUCCESS",
            "details": "",
        },
        {
            "time": "5",
            "action": "РАЗБАН IP",
            "target": "t",
            "status": "SUCCESS",
            "details": "",
        },
    ]
    monkeypatch.setattr(delivery, "load_history", lambda: history)
    bot = Mock()
    delivery.show_history_action(bot, 123)
    text = bot.send_message.call_args[0][1]
    assert "ПЕРЕИМЕНОВАН" in text
    assert "СОЗДАН БЭКАП" in text
    assert "УДАЛЁН SSH" in text
    assert "ЗАВЕРШЁН ПРОЦЕСС" in text
    assert "РАЗБАНЕН IP" in text


def test_show_history_action_remaining_action_types(monkeypatch):
    history = [
        {
            "time": "1",
            "action": "ПРИВЯЗКА",
            "target": "t",
            "status": "SUCCESS",
            "details": "",
        },
        {
            "time": "2",
            "action": "ОТВЯЗКА",
            "target": "t",
            "status": "SUCCESS",
            "details": "",
        },
    ]
    monkeypatch.setattr(delivery, "load_history", lambda: history)
    bot = Mock()
    delivery.show_history_action(bot, 123)
    text = bot.send_message.call_args[0][1]
    assert "ПРИВЯЗАН" in text
    assert "ОТВЯЗАН" in text


def test_get_client_protocol_vless_success(monkeypatch):
    monkeypatch.setattr(
        cs,
        "list_vpn_clients",
        lambda proto: (
            make_vpn_clients(["user1"], proto) if proto == "vless" else ()
        )
    )
    assert cs.get_client_protocol("user1") == "vless"



def test_list_vpn_clients_naiveproxy(monkeypatch):
    adapter = SimpleNamespace(
        list_clients=lambda: (SimpleNamespace(username="naive_user"),)
    )
    monkeypatch.setattr(
        cs,
        "get_vpn_client_list_service",
        lambda _proto: adapter,
    )

    assert [
        client.username for client in cs.list_vpn_clients("naiveproxy")
    ] == ["naive_user"]


def test_get_client_protocol_naiveproxy_success(monkeypatch):
    monkeypatch.setattr(
        cs,
        "list_vpn_clients",
        lambda proto: (
            make_vpn_clients(["Naive_User"], proto)
            if proto == "naiveproxy"
            else ()
        ),
    )

    assert cs.get_client_protocol("naive_user") == "naiveproxy"



def test_get_client_protocol_awg_success(monkeypatch):
    monkeypatch.setattr(
        cs,
        "list_vpn_clients",
        lambda proto: (
            make_vpn_clients(["user1"], proto) if proto == "awg" else ()
        )
    )
    assert cs.get_client_protocol("user1") == "awg"


def test_send_qr_or_conf_vless_config_only_ports(monkeypatch):
    bot = Mock()
    links = (
        "vless://test@1.2.3.4:443\nvless://test@1.2.3.4:2096\nvless://test@1.2.3.4:8443"
    )
    monkeypatch.setattr(delivery, "xray_get_link", lambda u: links)

    delivery.send_qr_or_conf(bot, 100, "client1", "vless", config_only=True)

    keyboard = bot.send_message.call_args.kwargs["reply_markup"]
    assert keyboard.row_width == 2
    callback_data = [
        button.callback_data
        for row in keyboard.keyboard
        for button in row
    ]
    assert "conf:vless:client1*443" in callback_data
    assert "conf:vless:client1*2096" in callback_data
    assert "conf:vless:client1*8443" in callback_data
    assert "conf:vless:client1*all" in callback_data


def test_send_qr_or_conf_awg_listen_port_success(monkeypatch, tmp_path):
    bot = Mock()
    monkeypatch.setattr(delivery, "get_awg_listen_port", lambda: "12345")
    monkeypatch.setattr(delivery, "awg_get_config", lambda username: "awg-config")
    monkeypatch.setattr(
        delivery,
        "load_awg_registry",
        lambda: {"client1": {"ip": "10.66.66.10"}},
    )
    _configure_qr_tempdir(monkeypatch, tmp_path)
    monkeypatch.setattr(delivery.subprocess, "run", _fake_qrencode)

    delivery.send_qr_or_conf(bot, 100, "client1", "awg")

    assert "12345" in bot.send_photo.call_args.kwargs["caption"]
    assert list(tmp_path.iterdir()) == []

def test_show_history_action_send_exception_with_mid(monkeypatch):
    monkeypatch.setattr(delivery, "load_history", lambda: 1 / 0)
    bot = Mock()
    bot.edit_message_text.side_effect = Exception("send fail")

    delivery.show_history_action(bot, 123, mid=456)

    bot.edit_message_text.assert_called()


def test_send_qr_or_conf_vless_qr_third_port(monkeypatch):
    bot = Mock()
    cfg = {
        "inbounds": [
            {"protocol": "vless", "port": 443},
            {"protocol": "vless", "port": 2096},
            {"protocol": "vless", "port": 8443},
        ]
    }
    monkeypatch.setattr(delivery, "xray_get_link", lambda u: "link1\nlink2\nlink3")
    monkeypatch.setattr(delivery, "load_xray_config", lambda: cfg)
    monkeypatch.setattr(delivery, "get_vless_inbounds", lambda c: c["inbounds"])

    delivery.send_qr_or_conf(bot, 100, "client1", "vless")

    reply_markup = bot.send_message.call_args[1]["reply_markup"]
    button_texts = [btn.text for row in reply_markup.keyboard for btn in row]
    assert "📱 VLESS:8443" in button_texts


def test_send_qr_or_conf_awg_document_not_found(monkeypatch):
    bot = Mock()
    monkeypatch.setattr(delivery, "get_awg_listen_port", lambda: "N/A")

    monkeypatch.setattr(
        delivery, "awg_get_config", Mock(side_effect=["awg-config", None])
    )
    monkeypatch.setattr(
        delivery, "load_awg_registry", lambda: {"client1": {"ip": "10.66.66.10"}}
    )
    def fake_qrencode(*args, **kwargs):
        command = args[0]
        qr_path = command[command.index("-o") + 1]
        with open(qr_path, "wb") as qr_file:
            qr_file.write(b"fake qr")

    monkeypatch.setattr(delivery.subprocess, "run", fake_qrencode)

    import pytest

    with pytest.raises(ValueError, match="AWG config not found"):
        delivery.send_qr_or_conf(bot, 100, "client1", "awg")


def test_rename_client_rolls_back_previous_changes_on_failure(monkeypatch):
    """При сбое одного из этапов уже выполненные изменения откатываются."""
    usage = []
    xray = {"inbounds": [{"clients": [{"email": "old"}]}]}
    awg = {}
    bindings = {"100": ["old"]}

    monkeypatch.setattr(
        cs,
        "rename_client_in_usage",
        lambda old, new: usage.append((old, new)) or True,
    )

    monkeypatch.setattr(cs, "load_xray_config", lambda: xray)
    monkeypatch.setattr(
        cs,
        "rename_client_in_config",
        lambda config, old, new: True,
    )
    monkeypatch.setattr(
        cs,
        "apply_xray_config",
        lambda config, **kwargs: (_ for _ in ()).throw(
            RuntimeError("xray reload failed")
        ),
    )

    monkeypatch.setattr(cs, "load_awg_registry", lambda: awg)
    monkeypatch.setattr(cs, "load_client_bindings", lambda: bindings)

    result = cs.rename_client("old", "new")

    assert any("xray reload failed" in error for error in result)
    assert usage == [("old", "new"), ("new", "old")]


def test_rename_client_reports_usage_rollback_failure():
    with (
        patch("services.client_service.get_all_vless_clients", return_value=[]),
        patch("services.client_service.load_xray_config", return_value={}),
        patch("services.client_service.load_awg_registry", return_value={}),
        patch("services.client_service.load_client_bindings", return_value={}),
        patch(
            "services.client_service.rename_client_in_usage",
            side_effect=[True, Exception("usage rollback failed")],
        ),
        patch(
            "services.client_service.rename_client_in_config",
            side_effect=Exception("xray failed"),
        ),
    ):
        result = cs.rename_client("old", "new")

    assert any("Xray: xray failed" in error for error in result)
    assert any("rollback usage: usage rollback failed" in error for error in result)


def test_rename_client_logs_started_event(monkeypatch):
    monkeypatch.setattr(cs, "load_xray_config", lambda: {"inbounds": []})
    monkeypatch.setattr(cs, "load_awg_registry", lambda: {})
    monkeypatch.setattr(cs, "load_client_bindings", lambda: {})
    monkeypatch.setattr(cs, "rename_client_in_usage", lambda old, new: False)
    monkeypatch.setattr(cs, "rename_client_in_config", lambda cfg, old, new: False)

    with patch("services.client_service.logger.info") as mock_info:
        cs.rename_client("old", "new")

    first_call = mock_info.call_args_list[0]
    assert first_call.args == (
        "client.rename.started | old_name=%s | new_name=%s",
        "old",
        "new",
    )


def test_rename_client_logs_completed_event(monkeypatch):
    monkeypatch.setattr(cs, "load_xray_config", lambda: {"inbounds": []})
    monkeypatch.setattr(cs, "load_awg_registry", lambda: {})
    monkeypatch.setattr(cs, "load_client_bindings", lambda: {})
    monkeypatch.setattr(cs, "rename_client_in_usage", lambda old, new: True)
    monkeypatch.setattr(cs, "rename_client_in_config", lambda cfg, old, new: False)

    with patch("services.client_service.logger.info") as mock_info:
        cs.rename_client("old", "new")

    completed_calls = [
        call
        for call in mock_info.call_args_list
        if call.args
        and call.args[0]
        == (
            "client.rename.completed | old_name=%s | new_name=%s | "
            "success=%s | errors=%s"
        )
    ]

    assert len(completed_calls) == 1
    assert completed_calls[0].args == (
        "client.rename.completed | old_name=%s | new_name=%s | success=%s | errors=%s",
        "old",
        "new",
        True,
        0,
    )


def test_rename_client_logs_completed_failure_event(monkeypatch):
    def broken_loader():
        raise RuntimeError("load failed")

    monkeypatch.setattr(cs, "load_xray_config", broken_loader)
    monkeypatch.setattr(cs, "load_awg_registry", lambda: {})
    monkeypatch.setattr(cs, "load_client_bindings", lambda: {})

    with patch("services.client_service.logger.info") as mock_info:
        result = cs.rename_client("old", "new")

    assert result == ["Xray: load failed"]

    completed_calls = [
        call
        for call in mock_info.call_args_list
        if call.args
        and call.args[0]
        == (
            "client.rename.completed | old_name=%s | new_name=%s | "
            "success=%s | errors=%s"
        )
    ]

    assert len(completed_calls) == 1
    assert completed_calls[0].args == (
        "client.rename.completed | old_name=%s | new_name=%s | success=%s | errors=%s",
        "old",
        "new",
        False,
        1,
    )


def test_show_history_action_logs_history_failure(monkeypatch):
    error = RuntimeError("history failed")
    monkeypatch.setattr(delivery, "load_history", Mock(side_effect=error))
    bot = Mock()

    with patch("handlers.client_delivery.logger.exception") as mock_exception:
        delivery.show_history_action(bot, 123)

    mock_exception.assert_called_once()
    args = mock_exception.call_args.args
    assert args[0] == "client.history.failed | error=%s"
    assert args[1] is error


def test_show_history_action_logs_send_failure(monkeypatch):
    history_error = RuntimeError("history failed")
    send_error = RuntimeError("send failed")

    monkeypatch.setattr(delivery, "load_history", Mock(side_effect=history_error))
    bot = Mock()
    bot.send_message.side_effect = send_error

    with patch("handlers.client_delivery.logger.exception") as mock_exception:
        delivery.show_history_action(bot, 123)

    assert mock_exception.call_count == 2

    first_args = mock_exception.call_args_list[0].args
    second_args = mock_exception.call_args_list[1].args

    assert first_args[0] == "client.history.failed | error=%s"
    assert first_args[1] is history_error

    assert second_args[0] == "client.history.send_failed | error=%s"
    assert second_args[1] is send_error


def test_rename_awg_client_without_xray_config(monkeypatch):
    """AWG-клиент можно переименовать без установленного Xray."""
    registry = {"old": {"pubkey": "test-key"}}
    saved_registry = []

    def missing_xray():
        raise FileNotFoundError("Xray config not found")

    monkeypatch.setattr(cs, "load_xray_config", missing_xray)
    monkeypatch.setattr(cs, "load_awg_registry", lambda: registry.copy())
    monkeypatch.setattr(cs, "save_awg_registry", saved_registry.append)
    monkeypatch.setattr(cs, "load_client_bindings", dict)
    monkeypatch.setattr(cs, "save_client_bindings", lambda bindings: None)
    monkeypatch.setattr(cs, "rename_client_in_usage", lambda old, new: False)
    monkeypatch.setattr(cs, "rename_peer_in_config", lambda old, new: True)

    monkeypatch.setattr(
        "utils.validators.is_username_unique_vless",
        lambda username: True,
    )
    monkeypatch.setattr(
        "utils.validators.is_username_unique_awg",
        lambda username: True,
    )

    result = cs.rename_client("old", "new")

    assert result == []
    assert saved_registry == [{"new": {"pubkey": "test-key"}}]


def test_send_qr_or_conf_vless_config_caption_escapes_username(monkeypatch):
    """Имя Zver_2 экранируется ровно один раз в заголовке."""
    bot = Mock()
    monkeypatch.setattr(
        delivery,
        "xray_get_link",
        lambda username: "vless://test@1.2.3.4:443",
    )

    delivery.send_qr_or_conf(bot, 100, "Zver_2", "vless", config_only=True)

    args, kwargs = bot.send_message.call_args
    assert "Конфигурация для Zver\\_2" in args[1]
    assert kwargs["parse_mode"] == "Markdown"
    print("Передано в Telegram:", repr(args[1].splitlines()[0]))


def test_send_qr_or_conf_naiveproxy_caption_uses_real_line_breaks(
    monkeypatch, tmp_path
):
    bot = Mock()
    link = "naive+https://user:password@1.2.3.4:8443?padding=true#NaiveProxy"
    monkeypatch.setattr(delivery, "SERVER_IP", "1.2.3.4")
    _configure_qr_tempdir(monkeypatch, tmp_path)

    with (
        patch("handlers.client_delivery.naiveproxy_get_link", return_value=link),
        patch(
            "handlers.client_delivery.subprocess.run",
            side_effect=_fake_qrencode,
        ),
    ):
        delivery.send_qr_or_conf(bot, 100, "user", "naiveproxy")

    caption = bot.send_photo.call_args.kwargs["caption"]
    assert "NaiveProxy QR:* `user`\n" in caption
    assert "Сервер: `1.2.3.4`\n" in caption
    assert r"\n" not in caption
    assert list(tmp_path.iterdir()) == []


def test_delete_client_hysteria_commits_metadata_inside_protocol_transaction(
    monkeypatch,
):
    from services.hysteria import config_manager

    calls = []
    record = {"operation_id": "operation-hysteria"}
    monkeypatch.setattr(
        config_manager,
        "load_hysteria_config",
        lambda: {"auth": {"userpass": {"client1": "password"}}},
    )
    monkeypatch.setattr(
        config_manager,
        "get_hysteria_users",
        lambda _config: {"client1": "password"},
    )
    monkeypatch.setattr(
        cs,
        "prepare_delete",
        lambda proto, username, **kwargs: (
            calls.append(("prepare", proto, username, kwargs)) or record
        ),
    )
    monkeypatch.setattr(
        cs,
        "set_delete_phase",
        lambda operation_id, phase: calls.append(("phase", phase)),
    )
    monkeypatch.setattr(
        cs,
        "clear_pending_delete",
        lambda operation_id: calls.append(("clear", operation_id)),
    )
    monkeypatch.setattr(
        cs,
        "_remove_client_metadata",
        lambda username, proto=None: calls.append(("metadata", username, proto)),
    )

    def fake_delete(username, *, on_commit=None, operation_id=None):
        calls.append(("hysteria", username))
        on_commit()
        return NativeMutationResult(True, "Удалён", NativeMutationState.COMMITTED)

    monkeypatch.setattr(cs, "hysteria_delete_user", fake_delete)

    cs.delete_client("client1", "hysteria")

    assert calls == [
        ("prepare", "hysteria", "client1", {}),
        ("hysteria", "client1"),
        ("phase", "protocol_applied"),
        ("metadata", "client1", "hysteria"),
        ("phase", "metadata_applied"),
        ("phase", "committed"),
        ("clear", "operation-hysteria"),
    ]


def test_delete_client_naiveproxy_commits_metadata_inside_protocol_transaction(
    monkeypatch,
):
    from services.naiveproxy import config_manager

    calls = []
    record = {"operation_id": "operation-naiveproxy"}
    monkeypatch.setattr(
        config_manager,
        "load_naive_config",
        lambda: {"users": {"client1": "password", "client2": "password2"}},
    )
    monkeypatch.setattr(
        cs,
        "prepare_delete",
        lambda proto, username, **kwargs: (
            calls.append(("prepare", proto, username, kwargs)) or record
        ),
    )
    monkeypatch.setattr(
        cs,
        "set_delete_phase",
        lambda operation_id, phase: calls.append(("phase", phase)),
    )
    monkeypatch.setattr(
        cs,
        "clear_pending_delete",
        lambda operation_id: calls.append(("clear", operation_id)),
    )
    monkeypatch.setattr(
        cs,
        "_remove_client_metadata",
        lambda username, proto=None: calls.append(("metadata", username, proto)),
    )

    def fake_delete(username, *, on_commit=None, operation_id=None):
        calls.append(("naiveproxy", username))
        on_commit()
        return NativeMutationResult(True, "Удалён", NativeMutationState.COMMITTED)

    monkeypatch.setattr(cs, "naiveproxy_delete_user", fake_delete)

    cs.delete_client("client1", "naiveproxy")

    assert calls == [
        ("prepare", "naiveproxy", "client1", {}),
        ("naiveproxy", "client1"),
        ("phase", "protocol_applied"),
        ("metadata", "client1", "naiveproxy"),
        ("phase", "metadata_applied"),
        ("phase", "committed"),
        ("clear", "operation-naiveproxy"),
    ]


def test_rename_client_xray_rollback_preserves_inactive_service(monkeypatch):
    from types import SimpleNamespace

    from utils import validators

    original_xray = {"inbounds": [{"clients": [{"email": "old"}]}]}
    original_awg = {"old": {"pubkey": "public-key", "ip": "10.0.0.2"}}
    apply_calls = []

    for validator_name in (
        "is_username_unique_awg",
        "is_username_unique_hysteria",
        "is_username_unique_naiveproxy",
        "is_username_unique_vless",
    ):
        monkeypatch.setattr(validators, validator_name, lambda _name: True)

    monkeypatch.setattr(cs, "list_vpn_clients", lambda _proto: [])
    monkeypatch.setattr(cs, "load_naiveproxy_traffic_state", lambda: {"clients": {}})
    monkeypatch.setattr(cs, "load_usage_strict", lambda: {"clients": {}})
    monkeypatch.setattr(cs, "load_xray_config", lambda: original_xray)
    monkeypatch.setattr(cs, "get_all_vless_clients", lambda _config: ["old"])
    monkeypatch.setattr(cs, "rename_client_in_config", lambda *_args: True)
    monkeypatch.setattr(
        cs,
        "apply_xray_config",
        lambda _config, **kwargs: apply_calls.append(kwargs),
    )
    monkeypatch.setattr(cs, "get_service_state", lambda _service: "inactive")
    monkeypatch.setattr(cs, "load_awg_registry", lambda: original_awg)
    monkeypatch.setattr(cs, "save_awg_registry", lambda _registry: None)
    monkeypatch.setattr(cs, "load_awg_config", lambda: "awg-config")
    monkeypatch.setattr(
        cs,
        "parse_awg_peers",
        lambda _config: [
            SimpleNamespace(name="old", public_key="public-key")
        ],
    )
    monkeypatch.setattr(cs, "rename_peer_in_config", lambda *_args: False)
    monkeypatch.setattr(cs, "load_client_bindings", lambda: {})
    monkeypatch.setattr(
        cs,
        "prepare_client_rename",
        lambda *_args: {"operation_id": "rename-test"},
    )
    monkeypatch.setattr(cs, "recover_pending_client_rename", lambda: True)

    errors = cs.rename_client("old", "new")

    assert any("AWG" in error for error in errors)
    assert len(apply_calls) == 2
    assert all(call["service_policy"] == "preserve" for call in apply_calls)
