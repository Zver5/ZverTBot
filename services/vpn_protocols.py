"""Единое отображение VPN-протоколов в интерфейсе бота."""

VPN_PROTOCOL_DISPLAY = {
    "xray": {"icon": "⚡", "name": "VLESS Reality", "short_name": "VLESS"},
    "awg": {"icon": "🛡️", "name": "AmneziaWG", "short_name": "AmneziaWG"},
    "hysteria": {"icon": "🌊", "name": "Hysteria 2", "short_name": "Hysteria 2"},
    "naiveproxy": {"icon": "🕶️", "name": "NaiveProxy", "short_name": "NaiveProxy"},
}


def protocol_label(protocol: str, *, short: bool = False) -> str:
    """Return a protocol name with its canonical icon."""
    display = VPN_PROTOCOL_DISPLAY.get(protocol)
    if display is None:
        return protocol
    name = display["short_name"] if short else display["name"]
    return f'{display["icon"]} {name}'
