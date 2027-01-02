"""Telegram adapters for VPN client delivery and action history."""

import os
import shutil
import subprocess
import tempfile
from io import BytesIO
from urllib.parse import urlsplit

from telebot import types

from config import SERVER_IP
from core.callback_prefixes import CONF_PREFIX, QR_SELECT_PREFIX
from core.navigation import NAV_BACK_CALLBACK
from data.storage import load_awg_registry, load_history
from services.awg.config_generator import awg_get_config
from services.awg.config_manager import get_awg_listen_port
from services.hysteria.link_generator import hysteria_get_link
from services.naiveproxy.link_generator import naiveproxy_get_link
from services.xray.config_manager import get_vless_inbounds, load_xray_config
from services.xray.link_generator import xray_get_link
from utils.helpers import escape_md
from utils.logger import logger
from utils.perf import profile


def vless_inbound_label(port):
    """Build a human-readable protocol/port/purpose label for one inbound."""
    try:
        inbounds = get_vless_inbounds(load_xray_config())
    except Exception as exc:
        logger.warning("xray.delivery.inbound_label_failed | error=%s", exc)
        inbounds = []
    for inbound in inbounds:
        if inbound.get("port") != port:
            continue
        protocol = str(inbound.get("protocol") or "vless").upper()
        purpose = (
            inbound.get("tag")
            or inbound.get("remark")
            or inbound.get("purpose")
        )
        if not purpose:
            stream = inbound.get("streamSettings")
            stream = stream if isinstance(stream, dict) else {}
            security = str(stream.get("security") or "").strip()
            network = str(stream.get("network") or "").strip()
            purpose = "/".join(part for part in (security, network) if part)
        purpose = str(purpose or "основной").strip()[:28]
        return f"{protocol} · {port} · {purpose}"
    return f"VLESS · {port} · назначение не указано"




@profile()
def send_qr_or_conf(
    bot,
    chat_id,
    username,
    proto,
    config_only=False,
    force_all=False,
    *,
    config_snapshot=None,
    assigned_address=None,
):
    """
    Отправляет QR или конфигурацию.

    VLESS:
        - config_only=False — QR;
        - config_only=True — VLESS-ссылки без QR.

    AWG:
        - QR + конфигурация.

    VLESS:
        - если есть несколько ссылок/портов — показывает выбор порта;
        - выбранный QR отправляется через handle_qr_config_callback.

    AWG:
        - сразу отправляет QR + конфигурацию.
    """
    # Keep the pathname inside a private directory while qrencode opens it.
    # A closed NamedTemporaryFile in shared /tmp leaves a symlink-replacement
    # window between close() and the subprocess opening the path.
    qr_dir = tempfile.mkdtemp(prefix="zvertbot-qr-")
    qr_path = os.path.join(qr_dir, "qr.png")
    post_qr_message = None

    try:
        if proto == "vless":
            link = xray_get_link(username)

            if not link:
                raise ValueError("Link not found")

            if config_only:
                links = [item.strip() for item in link.split("\n") if item.strip()]

                if not links:
                    raise ValueError("VLESS links not found")

                if len(links) > 1 and not force_all:
                    keyboard = types.InlineKeyboardMarkup(row_width=2)
                    buttons = []
                    for item in links:
                        try:
                            port = urlsplit(item).port
                        except ValueError:
                            port = None
                        if port is None:
                            continue
                        buttons.append(
                            types.InlineKeyboardButton(
                                vless_inbound_label(port),
                                callback_data=f"{CONF_PREFIX}vless:{username}*{port}",
                            )
                        )
                    buttons.append(
                        types.InlineKeyboardButton(
                            "📄 Все конфигурации",
                            callback_data=f"{CONF_PREFIX}vless:{username}*all",
                        )
                    )
                    buttons.append(
                        types.InlineKeyboardButton(
                            "↩️ Назад",
                            callback_data=NAV_BACK_CALLBACK,
                        )
                    )
                    if len(buttons) % 2:
                        buttons.append(
                            types.InlineKeyboardButton(
                                "❌ Закрыть",
                                callback_data=NAV_BACK_CALLBACK,
                            )
                        )
                    for index in range(0, len(buttons), 2):
                        keyboard.row(*buttons[index : index + 2])
                    bot.send_message(
                        chat_id,
                        (
                            f"📄 *Выберите конфигурацию для {escape_md(username)}:*\n"
                            "Указаны протокол, порт и назначение inbound."
                        ),
                        parse_mode="Markdown",
                        reply_markup=keyboard,
                    )
                    return

                message_parts = [f"🔗 *Конфигурация для {escape_md(username)}*"]
                for item in links:
                    try:
                        port = urlsplit(item).port
                        title = f"📱 VLESS {port}" if port else "🔗 VLESS"
                    except Exception:
                        title = "🔗 VLESS"
                    message_parts.append(
                        f"\n*{escape_md(title)}:*\n```{item}```"
                    )

                message_parts.append(
                    "\n💡 Скопируйте нужную ссылку и добавьте её в Shadowrocket."
                )
                bot.send_message(
                    chat_id,
                    "\n".join(message_parts),
                    parse_mode="Markdown",
                )
                return

        if proto == "vless":
            # У VLESS может быть несколько inbound/link.
            # В этом случае сначала выбираем нужный QR.
            if "\n" in link:
                kb = types.InlineKeyboardMarkup(row_width=2)

                vless_inbounds = get_vless_inbounds(load_xray_config())
                vless_ports = [
                    inbound.get("port")
                    for inbound in vless_inbounds
                    if inbound.get("port")
                ]

                buttons = []

                for index, port in enumerate(vless_ports):
                    if index == 0:
                        title = f"📱 MTS/Мегафон/Tele2:{port}"
                    elif index == 1:
                        title = f"🐝 Билайн:{port}"
                    else:
                        title = f"📱 VLESS:{port}"

                    buttons.append(
                        types.InlineKeyboardButton(
                            title,
                            callback_data=f"{QR_SELECT_PREFIX}{username}*{port}",
                        )
                    )

                if len(buttons) > 1:
                    buttons.append(
                        types.InlineKeyboardButton(
                            "📤 Оба QR-кода",
                            callback_data=f"{QR_SELECT_PREFIX}{username}_both",
                        )
                    )
                if len(buttons) % 2:
                    buttons.append(
                        types.InlineKeyboardButton(
                            "↩️ Назад",
                            callback_data=NAV_BACK_CALLBACK,
                        )
                    )

                kb.add(*buttons, row_width=2)

                bot.send_message(
                    chat_id,
                    f"📱 *Выберите QR-код для {escape_md(username)}:*",
                    parse_mode="Markdown",
                    reply_markup=kb,
                )
                return

            subprocess.run(
                [
                    "qrencode",
                    "-t",
                    "png",
                    "-o",
                    qr_path,
                    "-l",
                    "L",
                    "-s",
                    "3",
                    link,
                ],
                check=True,
            )

            caption = (
                f"📤 *VLESS QR:* `{username}`\n"
                f"🌐 Сервер: `{SERVER_IP}`\n"
                f"🔹 Поток: `xtls-rprx-vision`\n"
                "📱 Shadowrocket: Proxy + Настройки + Туннель + Все сети"
            )

        elif proto == "hysteria":
            link = hysteria_get_link(username)
            if not link:
                raise ValueError("Hysteria 2 link not found")
            if config_only:
                bot.send_message(
                    chat_id,
                    f"🔗 *Конфигурация Hysteria 2 — {escape_md(username)}*\n"
                    f"```{link}```",
                    parse_mode="Markdown",
                )
                return
            subprocess.run(
                ["qrencode", "-t", "png", "-o", qr_path, "-l", "L", "-s", "3", link],
                check=True,
            )
            port = urlsplit(link).port
            caption = (
                f"🌊 *Hysteria 2 QR:* `{escape_md(username)}`\n"
                f"🌐 Сервер: `{SERVER_IP}:{port}`\n"
                "🔌 Транспорт: `UDP`\n"
                f"🔹 SNI: `{SERVER_IP}`"
            )
            post_qr_message = (
                f"🔗 *Конфигурация для: {escape_md(username)}*\n"
                f"*📱 Hysteria 2 · порт: {port}*\n"
                f"```{link}```"
            )

        elif proto == "naiveproxy":
            link = naiveproxy_get_link(username)
            if not link:
                raise ValueError("NaiveProxy link not found")
            if config_only:
                bot.send_message(
                    chat_id,
                    f"🔗 *Конфигурация NaiveProxy — {escape_md(username)}*\n"
                    f"`{link}`",
                    parse_mode="Markdown",
                )
                return
            subprocess.run(
                ["qrencode", "-t", "png", "-o", qr_path, "-l", "L", "-s", "3", link],
                check=True,
            )
            caption = (
                f"🕶 *NaiveProxy QR:* `{escape_md(username)}`\n"
                f"🌐 Сервер: `{SERVER_IP}`\n"
                "🔌 Транспорт: `TCP + TLS + HTTP/2`"
            )
            post_qr_message = (
                f"🔗 *Конфигурация NaiveProxy — {escape_md(username)}*\n"
                f"```{link}```"
            )

        elif proto == "awg":
            conf = (
                config_snapshot
                if config_snapshot is not None
                else awg_get_config(username)
            )

            if not conf:
                raise ValueError("Config not found")

            subprocess.run(
                [
                    "qrencode",
                    "-t",
                    "png",
                    "-o",
                    qr_path,
                    "-l",
                    "L",
                    "-s",
                    "3",
                    conf,
                ],
                check=True,
            )

            endpoint = None
            if config_snapshot is not None:
                endpoint = next(
                    (
                        line.split("=", 1)[1].strip()
                        for line in conf.splitlines()
                        if line.strip().lower().startswith("endpoint")
                        and "=" in line
                    ),
                    None,
                )
            listen_port = (
                endpoint.rsplit(":", 1)[-1]
                if endpoint
                else get_awg_listen_port() or "N/A"
            )
            server_label = (
                endpoint if endpoint else f"{SERVER_IP}:{listen_port}"
            )

            client_ip = (
                assigned_address
                if assigned_address is not None
                else load_awg_registry().get(username, {}).get("ip", "N/A")
            )

            caption = (
                f"📤 *AWG QR + Конфиг:* `{username}`\n"
                f"🔹 Сервер: `{server_label}`\n"
                f"📍 Ваш IP: `{client_ip}`\n"
                "Amnezia VPN: Импорт QR"
            )

        else:
            raise ValueError(f"Unknown protocol: {proto}")

        with open(qr_path, "rb") as photo:
            bot.send_photo(
                chat_id,
                photo,
                caption=caption,
                parse_mode="Markdown",
            )

        if post_qr_message is not None:
            bot.send_message(
                chat_id,
                post_qr_message,
                parse_mode="Markdown",
            )

        # AWG дополнительно отдаёт сам .conf-файл.
        if proto == "awg":
            conf = (
                config_snapshot
                if config_snapshot is not None
                else awg_get_config(username)
            )

            if not conf:
                raise ValueError("AWG config not found")

            document = BytesIO(conf.encode("utf-8"))
            document.name = f"{username}.awg.conf"
            document.seek(0)

            bot.send_document(
                chat_id,
                document,
                caption=f"📄 Конфигурация AWG: `{username}`",
                parse_mode="Markdown",
            )

    finally:
        shutil.rmtree(qr_dir, ignore_errors=True)



def send_connection_link_snapshot(bot, chat_id, username, connection_link):
    """Send an immutable protocol link snapshot without re-reading mutable config."""
    from urllib.parse import parse_qs

    from services.vpn_contracts import VpnProtocol

    labels = {
        VpnProtocol.VLESS: ("VLESS (Reality)", "TCP"),
        VpnProtocol.HYSTERIA: ("Hysteria 2", "UDP"),
        VpnProtocol.NAIVEPROXY: ("NaiveProxy", "TCP"),
    }
    details = labels.get(connection_link.protocol)
    if details is None:
        raise ValueError("Unsupported protocol for connection-link snapshot delivery")

    link = connection_link.uri.reveal()
    parsed = urlsplit(link)
    port = parsed.port
    if not parsed.hostname or not port:
        raise ValueError("Connection link snapshot has no endpoint host or port")
    default_label, transport = details
    label = connection_link.label or default_label
    sni = parse_qs(parsed.query).get("sni", [parsed.hostname])[0]

    # Keep the pathname inside a private directory while qrencode opens it.
    # A closed NamedTemporaryFile in shared /tmp leaves a symlink-replacement
    # window between close() and the subprocess opening the path.
    qr_dir = tempfile.mkdtemp(prefix="zvertbot-qr-")
    qr_path = os.path.join(qr_dir, "qr.png")
    try:
        subprocess.run(
            ["qrencode", "-t", "png", "-o", qr_path, "-l", "L", "-s", "3", link],
            check=True,
        )
        caption = (
            f"🔐 *{label} QR:* `{escape_md(username)}`\n"
            f"🌐 Сервер: `{parsed.hostname}:{port}`\n"
            f"🔌 Транспорт: `{transport}`\n"
            f"🔹 SNI: `{sni}`"
        )
        with open(qr_path, "rb") as photo:
            bot.send_photo(
                chat_id,
                photo,
                caption=caption,
                parse_mode="Markdown",
            )
        bot.send_message(
            chat_id,
            (
                f"🔗 *Конфигурация для: {escape_md(username)}*\n"
                f"*📱 {label} · порт: {port}*\n"
                f"```{link}```"
            ),
            parse_mode="Markdown",
        )
    finally:
        shutil.rmtree(qr_dir, ignore_errors=True)


def show_history_action(bot, cid, mid=None):
    """Показать последние действия бота."""
    import html

    try:
        history = load_history()

        if not history:
            text = "📜 История пуста. Совершите любое действие."
        else:
            text = "📜 <b>ИСТОРИЯ ДЕЙСТВИЙ БОТА</b> (Последние 5)\n"
            text += "━━━━━━━━━━━━━━━━━━━━\n"

            for entry in history[-5:]:
                icon = "✅" if entry["status"] == "SUCCESS" else "❌"
                act = entry["action"].upper()

                if act == "СОЗДАНИЕ":
                    act = "СОЗДАН КЛИЕНТ"
                elif act == "УДАЛЕНИЕ":
                    act = "УДАЛЁН КЛИЕНТ"
                elif act == "ПЕРЕИМЕНОВАНИЕ":
                    act = "ПЕРЕИМЕНОВАН КЛИЕНТ"
                elif act == "СОЗДАНИЕ БЭКАПА":
                    act = "СОЗДАН БЭКАП"
                elif act == "УДАЛЕНИЕ SSH-КЛЮЧА":
                    act = "УДАЛЁН SSH-КЛЮЧ"
                elif act == "ЗАВЕРШЕНИЕ ПРОЦЕССА":
                    act = "ЗАВЕРШЁН ПРОЦЕСС"
                elif act == "РАЗБАН IP":
                    act = "РАЗБАНЕН IP"
                elif act == "ПРИВЯЗКА":
                    act = "ПРИВЯЗАН КЛИЕНТ"
                elif act == "ОТВЯЗКА":
                    act = "ОТВЯЗАН КЛИЕНТ"

                text += f"\n🕐 {html.escape(str(entry.get('time', '')))}\n"
                target_value = str(entry.get("target", ""))
                target_names = {
                    "Stats HTTP": "Служба статистики HTTP",
                    "VPS Monitor": "Мониторинг VPS",
                }
                target = html.escape(target_names.get(target_value, target_value))
                text += f"🎯 Цель: <code>{target}</code>\n"
                text += f"{icon} <b>Действие:</b> {html.escape(str(act))}\n"

                if entry["details"]:
                    text += f"📝 {html.escape(str(entry.get('details', '')))}\n"

                text += "━━━━━━━━━━━━━━━━━━━━"

        kb = types.InlineKeyboardMarkup(row_width=2)
        kb.add(
            types.InlineKeyboardButton(
                "↩️ Назад",
                callback_data=NAV_BACK_CALLBACK,
            )
        )

        if mid is not None:
            from utils.helpers import safe_edit_message

            safe_edit_message(
                bot,
                text,
                cid,
                mid,
                parse_mode="HTML",
                reply_markup=kb,
            )
        else:
            bot.send_message(
                cid,
                text,
                parse_mode="HTML",
                reply_markup=kb,
            )

    except Exception as e:
        logger.exception("client.history.failed | error=%s", e)

        try:
            if mid is not None:
                from utils.helpers import safe_edit_message

                safe_edit_message(
                    bot,
                    f"❌ Ошибка: {e}",
                    cid,
                    mid,
                )
            else:
                bot.send_message(cid, f"❌ Ошибка: {e}")
        except Exception as send_error:
            logger.exception("client.history.send_failed | error=%s", send_error)

