from unittest.mock import Mock

from handlers import client_delivery
from services.vpn_contracts import (
    VpnConnectionLink,
    VpnProtocol,
    VpnSecret,
)


def test_hysteria_rotation_delivery_uses_exact_link_snapshot(monkeypatch):
    bot = Mock()
    calls = []

    link_uri = (
        "hysteria2://alice%3Anew-password@example.invalid:443/"
        "?obfs=salamander&obfs-password=shared-secret"
        "&sni=example.invalid&insecure=0"
    )

    def fake_run(command, **_kwargs):
        calls.append(command)
        qr_path = command[command.index("-o") + 1]
        with open(qr_path, "wb") as file:
            file.write(b"qr")

    monkeypatch.setattr(client_delivery.subprocess, "run", fake_run)
    link = VpnConnectionLink(
        VpnSecret(link_uri),
        VpnProtocol.HYSTERIA,
        "alice",
        endpoint_port=443,
    )

    client_delivery.send_connection_link_snapshot(bot, 123, "alice", link)

    assert calls[0][-1] == link_uri
    assert bot.send_photo.call_count == 1
    assert link_uri in bot.send_message.call_args.args[1]
    assert "new-password" not in repr(link)
