"""Regression tests for NaiveProxy client delivery."""

from unittest.mock import Mock, patch

import handlers.client_delivery as client_delivery


def test_send_qr_or_conf_naiveproxy_sends_uri_after_qr(monkeypatch, tmp_path):
    bot = Mock()
    link = "naive+https://alice:secret@203.0.113.10:8443?padding=true#NaiveProxy"
    monkeypatch.setattr(client_delivery, "SERVER_IP", "203.0.113.10")
    monkeypatch.setattr(client_delivery.tempfile, "tempdir", str(tmp_path))

    def fake_qrencode(command, *args, **kwargs):
        output_path = command[command.index("-o") + 1]
        with open(output_path, "wb") as qr_file:
            qr_file.write(b"qr")
        return Mock(returncode=0)

    with (
        patch("handlers.client_delivery.naiveproxy_get_link", return_value=link),
        patch("handlers.client_delivery.subprocess.run", side_effect=fake_qrencode),
    ):
        client_delivery.send_qr_or_conf(bot, 100, "alice", "naiveproxy")

    assert [call[0] for call in bot.method_calls] == ["send_photo", "send_message"]
    assert "NaiveProxy QR" in bot.send_photo.call_args.kwargs["caption"]
    message = bot.send_message.call_args.args[1]
    assert "naive+https://" in message
    assert link in message
    assert bot.send_message.call_args.kwargs["parse_mode"] == "Markdown"
    assert list(tmp_path.iterdir()) == []
