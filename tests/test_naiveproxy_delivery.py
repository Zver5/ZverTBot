"""Regression tests for NaiveProxy client delivery."""

from unittest.mock import Mock, mock_open, patch

import handlers.client_delivery as client_delivery


def test_send_qr_or_conf_naiveproxy_sends_uri_after_qr(monkeypatch):
    bot = Mock()
    link = "naive+https://alice:secret@203.0.113.10:8443?padding=true#NaiveProxy"
    qr_file = Mock()
    qr_file.name = "/tmp/qr_naiveproxy_test.png"
    monkeypatch.setattr(client_delivery, "SERVER_IP", "203.0.113.10")

    with (
        patch("services.client_delivery.naiveproxy_get_link", return_value=link),
        patch(
            "services.client_delivery.tempfile.NamedTemporaryFile",
            return_value=qr_file,
        ),
        patch("services.client_delivery.subprocess.run"),
        patch("services.client_delivery.open", mock_open(read_data=b"qr")),
        patch("services.client_delivery.os.path.exists", return_value=False),
    ):
        client_delivery.send_qr_or_conf(bot, 100, "alice", "naiveproxy")

    assert [call[0] for call in bot.method_calls] == ["send_photo", "send_message"]
    assert "NaiveProxy QR" in bot.send_photo.call_args.kwargs["caption"]
    message = bot.send_message.call_args.args[1]
    assert "naive+https://" in message
    assert link in message
    assert bot.send_message.call_args.kwargs["parse_mode"] == "Markdown"
