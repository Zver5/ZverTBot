"""Обработчики создания серверных VPN-конфигураций."""

from __future__ import annotations

from html import escape

from config.paths import AWG_CONF
from core.access import is_admin, is_admin_actor
from core.bot import bot as telegram_bot
from core.navigation import navigation
from data.storage import load_awg_registry
from handlers.admin.menu_keyboards import build_vpn_config_menu_keyboard
from handlers.client_delivery import send_qr_or_conf
from services.awg.config_manager import (
    get_awg_interface_params,
    get_awg_peers,
    load_awg_config,
    parse_awg_interface,
)
from services.vpn_adapters import get_vpn_client_provision_service
from services.vpn_config_status import (
    get_configurable_protocols,
    protocol_config_exists,
)
from services.vpn_contracts import VpnOperationStatus
from services.vpn_protocols import protocol_label
from services.vpn_server_setup import (
    AWG_DEFAULT_ADDRESS,
    AWG_DEFAULT_PARAMS,
    AWG_DEFAULT_PORT,
    XRAY_DEFAULT_DEST,
    XRAY_DEFAULT_PORT,
    XRAY_DEFAULT_SNI,
    setup_awg_server,
    setup_xray_server,
)
from services.xray.config_manager import (
    get_vless_inbounds,
    is_xray_example_template,
    load_xray_config,
)
from ui.keyboards import (
    vpn_config_confirm_kb,
    vpn_config_params_kb,
    vpn_config_result_kb,
)
from ui.screens import (
    ADMIN_VPN_CONFIG,
    ADMIN_VPN_CONFIG_CONFIRM,
    ADMIN_VPN_CONFIG_PARAMS,
    ADMIN_VPN_CONFIG_RESULT,
)
from utils.helpers import safe_delete
from utils.ttl_dict import TTLDict

_DRAFTS = TTLDict(ttl=1800)


def _protocol_name(protocol: str) -> str:
    return protocol_label(protocol)


def parse_custom_parameters(protocol: str, raw: str, base_params=None) -> dict:
    """Разбирает пользовательские параметры, оставляя пропущенные defaults."""
    if protocol == "xray":
        defaults = {
            "port": XRAY_DEFAULT_PORT,
            "sni": XRAY_DEFAULT_SNI,
            "dest": XRAY_DEFAULT_DEST,
            "flow": "xtls-rprx-vision",
            "inbound_port": None,
        }
    elif protocol == "awg":
        defaults = {"port": AWG_DEFAULT_PORT, **AWG_DEFAULT_PARAMS}
    elif protocol == "hysteria":
        if raw.strip():
            raise ValueError(
                f"Параметры {_protocol_name(protocol)} генерируются автоматически"
            )
        return {}
    else:
        raise ValueError("Неизвестный протокол")

    values = {**defaults, **(base_params or {})}
    seen = set()

    for line_number, line in enumerate(raw.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        if "=" not in line:
            raise ValueError(
                f"Строка {line_number}: ожидается формат параметр=значение"
            )

        key, value = (part.strip().lower() for part in line.split("=", 1))
        if key not in defaults:
            raise ValueError(f"Неизвестный параметр: {key}")
        if key in seen:
            raise ValueError(f"Параметр {key} указан несколько раз")
        seen.add(key)

        if not value:
            continue

        if key == "flow":
            flow = value.lower()
            if flow in ("vision", "xtls-rprx-vision"):
                values[key] = "xtls-rprx-vision"
            elif flow in ("none", "без flow", "off"):
                values[key] = ""
            else:
                raise ValueError("Flow должен быть vision или none")
        elif key in ("sni", "dest"):
            values[key] = value
        elif key == "inbound_port":
            try:
                values[key] = int(value, 10)
            except ValueError as exc:
                raise ValueError(
                    "inbound_port должен быть текущим портом VLESS"
                ) from exc
        else:
            try:
                values[key] = int(value, 10)
            except ValueError as exc:
                raise ValueError(f"Параметр {key} должен быть целым числом") from exc

    port = values["port"]
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Порт должен быть в диапазоне 1–65535")

    if protocol == "xray":
        inbound_port = values.get("inbound_port")
        if inbound_port is not None and (
            type(inbound_port) is not int or not 1 <= inbound_port <= 65535
        ):
            raise ValueError("inbound_port должен быть в диапазоне 1–65535")
        sni = values["sni"]
        dest = values["dest"]
        if not sni or any(ch.isspace() for ch in sni):
            raise ValueError("Некорректный SNI")
        if not dest or any(ch.isspace() for ch in dest) or ":" not in dest:
            raise ValueError("Reality dest должен иметь формат host:port")
        host, dest_port = dest.rsplit(":", 1)
        if not host:
            raise ValueError("В Reality dest отсутствует имя хоста")
        try:
            dest_port = int(dest_port)
        except ValueError as exc:
            raise ValueError("Порт Reality dest должен быть числом") from exc
        if not 1 <= dest_port <= 65535:
            raise ValueError("Порт Reality dest должен быть в диапазоне 1–65535")
    else:
        for key, value in values.items():
            if key != "port" and (type(value) is not int or value < 0):
                raise ValueError(f"{key} должен быть неотрицательным целым числом")
        if values["jmin"] > values["jmax"]:
            raise ValueError("Jmin не может быть больше Jmax")

    return values


def _xray_inbound_defaults(inbound: dict) -> dict:
    """Возвращает параметры конкретного VLESS Reality inbound."""
    port = inbound.get("port")
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("В существующем VLESS-конфиге некорректный порт.")

    stream = inbound.get("streamSettings")
    if not isinstance(stream, dict):
        raise ValueError("В VLESS-конфиге отсутствуют streamSettings.")
    if stream.get("network") != "tcp" or stream.get("security") != "reality":
        raise ValueError("Поддерживается только VLESS TCP Reality.")

    reality = stream.get("realitySettings")
    if not isinstance(reality, dict):
        raise ValueError("В VLESS-конфиге отсутствуют Reality settings.")

    server_names = reality.get("serverNames")
    if (
        not isinstance(server_names, list)
        or not server_names
        or not isinstance(server_names[0], str)
        or not server_names[0]
    ):
        raise ValueError("Невозможно определить SNI: serverNames пуст или повреждён.")

    dest = reality.get("dest")
    if not isinstance(dest, str) or not dest:
        raise ValueError("В VLESS-конфиге отсутствует Reality dest.")

    settings = inbound.get("settings")
    clients = settings.get("clients") if isinstance(settings, dict) else None
    if not isinstance(clients, list):
        raise ValueError("Список VLESS-клиентов повреждён.")

    flows = set()
    for client in clients:
        if not isinstance(client, dict):
            raise ValueError("В VLESS-конфиге обнаружена некорректная запись клиента.")
        flow = client.get("flow") or ""
        if not isinstance(flow, str) or flow not in ("", "xtls-rprx-vision"):
            raise ValueError(f"Неподдерживаемый Flow в VLESS-конфиге: {flow!r}")
        flows.add(flow)

    if len(flows) > 1:
        raise ValueError(
            "У клиентов выбранного VLESS inbound разные Flow. "
            "Автоматическая перенастройка небезопасна."
        )

    return {
        "port": port,
        "sni": server_names[0],
        "dest": dest,
        "flow": next(iter(flows), ""),
    }


def _initial_protocol_params(protocol: str, config_exists: bool) -> dict:
    """Загружает текущие параметры протокола для нового черновика."""
    if protocol == "hysteria":
        return {}
    if protocol == "naiveproxy":
        if not config_exists:
            return {}
        from services.naiveproxy.config_manager import load_naive_config

        config = load_naive_config()
        return {"port": config["port"]}
    if not config_exists:
        return parse_custom_parameters(protocol, "")

    if protocol == "xray":
        config = load_xray_config()
        if is_xray_example_template(config):
            # Установочный шаблон не определяет рабочий порт.
            # setup_xray_server выберет свободный порт из диапазона 20000–60000.
            return parse_custom_parameters("xray", "")

        inbounds = get_vless_inbounds(config)
        if not inbounds:
            raise ValueError("В конфигурации не найден VLESS inbound.")

        ports = [inbound.get("port") for inbound in inbounds]
        if any(type(port) is not int or not 1 <= port <= 65535 for port in ports):
            raise ValueError("В существующем VLESS-конфиге некорректный порт.")
        if len(ports) != len(set(ports)):
            raise ValueError("У VLESS inbound должны быть уникальные порты.")

        # При нескольких inbound мастер требует явного выбора исходного порта.
        # Параметры первого входа — только стартовое значение до выбора.
        base_params = _xray_inbound_defaults(inbounds[0])

        base_params["inbound_port"] = (
            base_params["port"] if len(inbounds) == 1 else None
        )
        if len(inbounds) > 1:
            base_params["available_inbound_ports"] = ports

        return parse_custom_parameters("xray", "", base_params=base_params)

    if protocol != "awg":
        raise ValueError("Неизвестный протокол")

    fields = get_awg_interface_params()
    defaults = {"port": AWG_DEFAULT_PORT, **AWG_DEFAULT_PARAMS}

    try:
        base_params = {
            "port": int(fields.get("listenport", defaults["port"])),
            **{
                key: int(fields.get(key, default))
                for key, default in AWG_DEFAULT_PARAMS.items()
            },
        }
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "В существующем AWG-конфиге обнаружены некорректные параметры."
        ) from exc

    return parse_custom_parameters("awg", "", base_params=base_params)


def _draft_key(chat_id, user_id):
    return str(chat_id), str(user_id)


def _hysteria_current_summary() -> str:
    """Показывает фактическое состояние установленной Hysteria 2."""
    import subprocess

    from config import SERVER_IP
    from config.paths import HYSTERIA_CERT
    from services.hysteria.certificate_manager import validate_ip_certificate
    from services.hysteria.config_manager import (
        get_hysteria_port,
        get_hysteria_users,
        load_hysteria_config,
    )
    from services.hysteria.runtime import is_hysteria_service_active
    from services.vpn_config_status import get_hysteria_status

    problems = []
    config = None

    try:
        config = load_hysteria_config()
    except Exception as exc:
        problems.append(f"Ошибка чтения конфига: {exc}")

    try:
        status = get_hysteria_status()
        problems.extend(status.problems)
    except Exception as exc:
        status = None
        problems.append(f"Ошибка проверки конфигурации: {exc}")

    try:
        service_active = is_hysteria_service_active()
    except Exception as exc:
        service_active = False
        problems.append(f"Ошибка проверки службы: {exc}")

    try:
        timer = subprocess.run(
            ["systemctl", "is-active", "zvertbot-hysteria-cert-renew.timer"],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        timer_active = timer.returncode == 0 and timer.stdout.strip() == "active"
    except Exception:
        timer_active = False

    ip_text = str(SERVER_IP) if SERVER_IP else "не задан"
    try:
        port = get_hysteria_port(config) if config else None
    except Exception as exc:
        port = None
        problems.append(f"Ошибка чтения UDP-порта: {exc}")

    try:
        users = get_hysteria_users(config) if config else {}
    except Exception as exc:
        users = {}
        problems.append(f"Ошибка чтения списка клиентов: {exc}")

    obfs = config.get("obfs", {}) if config else {}
    salamander = obfs.get("salamander", {}) if isinstance(obfs, dict) else {}
    salamander_enabled = isinstance(salamander, dict) and bool(
        salamander.get("password")
    )

    try:
        if SERVER_IP:
            cert_ok, cert_text = validate_ip_certificate(HYSTERIA_CERT, SERVER_IP)
        else:
            cert_ok, cert_text = False, "SERVER_IP не задан"
    except Exception as exc:
        cert_ok, cert_text = False, str(exc)

    if not cert_ok:
        problems.append(f"TLS: {cert_text}")
    if not service_active:
        problems.append("Служба Hysteria 2 не активна")

    working = bool(status and status.working and service_active and cert_ok)

    lines = [
        "🌊 <b>Hysteria 2 — текущее состояние</b>",
        "",
        f"Состояние: <b>{'Работает' if working else 'Есть проблемы'}</b>",
        f"Публичный IP: <code>{escape(ip_text)}</code>",
        f"UDP-порт: <code>{port if port is not None else 'не определён'}</code>",
        f"TLS: <code>{'действителен' if cert_ok else 'ошибка'}</code>",
        f"Сертификат: {escape(cert_text)}",
        f"SNI: <code>{escape(ip_text)}</code>",
        "Маскировка Salamander: "
        f"<code>{'включена' if salamander_enabled else 'не настроена'}</code>",
        f"Клиентов: <code>{len(users)}</code>",
        "Автопродление сертификата: "
        f"<code>{'активно' if timer_active else 'не активно'}</code>",
    ]

    if problems:
        lines.extend(["", "<b>Замечания:</b>"])
        lines.extend(f"• {escape(str(item))}" for item in dict.fromkeys(problems))

    return "\n".join(lines)


def _format_summary(protocol: str, params: dict) -> str:
    if protocol == "naiveproxy":
        port_line = (
            f"TCP-порт: <code>{params['port']} (сохраняется при перенастройке)</code>\n"
            if params.get("port") is not None
            else (
                "TCP-порт: <code>8443, если свободен; иначе "
                "свободный 20000–60000</code>\n"
            )
        )
        return (
            "🕶 <b>NaiveProxy — параметры настройки</b>\n\n"
            + port_line
            + "TLS: <code>Let's Encrypt, IP-сертификат</code>\n"
            "Транспорт: <code>HTTP/2 + Naive padding</code>\n"
            "Авторизация: <code>индивидуальные логин и пароль</code>\n"
            "Probe resistance: <code>включена</code>"
        )
    elif protocol in ("hysteria", "naiveproxy"):
        return (
            "🌊 <b>Hysteria 2 — параметры настройки</b>\n\n"
            "Публичный IP: <code>SERVER_IP из .env</code>\n"
            "UDP-порт: <code>случайный, 20000–60000</code>\n"
            "TLS: <code>Let's Encrypt, IP-сертификат</code>\n"
            "SNI: <code>публичный IP VPS</code>\n"
            "Маскировка: <code>Salamander</code>\n"
            "Автопродление сертификата: <code>включено</code>\n"
        )
    if protocol == "xray":
        inbound_port = params.get("inbound_port")
        available_ports = params.get("available_inbound_ports", [])
        inbound_line = (
            f"Текущий inbound для перенастройки: <code>{inbound_port}</code>\n"
            if inbound_port is not None
            else (
                "Текущий inbound для перенастройки: <b>не выбран</b>\n"
                if len(available_ports) > 1
                else ""
            )
        )
        available_line = (
            "Доступные входы: <code>"
            + ", ".join(map(str, available_ports))
            + "</code>\n"
            if len(available_ports) > 1
            else ""
        )
        return (
            "⚡ <b>VLESS Reality — параметры настройки</b>\n\n"
            + inbound_line
            + available_line
            + (
                "Порт после настройки: <code>будет выбран автоматически "
                "(свободный 20000–60000)</code>\n"
                if params["port"] == XRAY_DEFAULT_PORT
                and params.get("inbound_port") is None
                and not available_ports
                else f"Порт после настройки: <code>{params['port']}</code>\n"
            )
            + f"SNI: <code>{escape(str(params['sni']))}</code>\n"
            + f"Reality dest: <code>{escape(str(params['dest']))}</code>\n"
            + f"Flow: <code>{escape(str(params['flow'] or 'None'))}</code>\n"
        )

    lines = [
        "🛡 <b>AmneziaWG — параметры настройки</b>",
        "",
        f"UDP-порт: <code>{params['port']}</code>",
        f"Адрес сервера: <code>{AWG_DEFAULT_ADDRESS}</code>",
    ]
    for key in ("jc", "jmin", "jmax", "s1", "s2", "s3", "s4", "h1", "h2", "h3", "h4"):
        lines.append(f"{key.upper()}: <code>{params[key]}</code>")
    return "\n".join(lines)


_ACTIVE_USERS = TTLDict(ttl=1800)
_SCREEN_ERRORS = TTLDict(ttl=300)
_SCREEN_MESSAGES = TTLDict(ttl=1800)
_RESULTS = TTLDict(ttl=1800)


def _active_key(chat_id):
    user_id = _ACTIVE_USERS.get(str(chat_id))
    if user_id is None:
        return None
    return _draft_key(chat_id, user_id)


def _edit(bot, cid, message_id, text, keyboard):
    try:
        bot.edit_message_text(
            text=text,
            chat_id=cid,
            message_id=message_id,
            parse_mode="HTML",
            reply_markup=keyboard,
        )
    except Exception as exc:
        if "message is not modified" not in str(exc).lower():
            raise
    return True


def _parameter_text(protocol, params, error=None):
    if protocol == "hysteria":
        values = (
            "IP=автоматически из SERVER_IP\n"
            "UDP-порт=случайный 20000–60000\n"
            "SNI=IP VPS\n"
            "TLS=Let's Encrypt IP certificate\n"
            "Obfs=Salamander\n"
            "Автопродление сертификата=включено"
        )
        explanation = (
            "Hysteria 2 будет настроена автоматически.\n\n"
            "Перед выпуском сертификата проверяется доступность TCP/80. "
            "Сертификат Let's Encrypt выпускается непосредственно на публичный "
            "IPv4 сервера. Для клиентов будет сформирован SNI, равный IP VPS.\n\n"
            "UDP-порт и секреты генерируются автоматически; Salamander включена."
        )
    elif protocol == "naiveproxy":
        values = (
            (
                f"TCP-порт={params['port']} (сохраняется при перенастройке)\n"
                if params.get("port") is not None
                else "TCP-порт=8443, если свободен; иначе свободный 20000–60000\n"
            )
            + "TLS=Let's Encrypt IP certificate\n"
            "Транспорт=HTTP/2 + Naive padding\n"
            "Авторизация=индивидуальные логин и пароль\n"
            "Probe resistance=включена"
        )
        explanation = (
            "NaiveProxy будет настроен автоматически через Caddy "
            "с Naive forward_proxy module. Для выпуска IP-сертификата "
            "нужен публичный IPv4 VPS и доступность TCP/80. "
            + (
                "При перенастройке текущий TCP-порт сохраняется. "
                if params.get("port") is not None
                else "При первой настройке порт выбирается автоматически: "
                "8443, если свободен, иначе свободный порт из диапазона "
                "20000–60000. "
            )
            + "Пользователи получают индивидуальные учётные данные."
        )
    elif protocol == "xray":
        auto_port = (
            params["port"] == XRAY_DEFAULT_PORT
            and params.get("inbound_port") is None
            and not params.get("available_inbound_ports")
        )
        values = (
            (
                "port=автоматически (свободный 20000–60000)\n"
                if auto_port
                else f"port={params['port']}\n"
            )
            + f"sni={params['sni']}\n"
            + f"dest={params['dest']}\n"
            + f"flow={params['flow'] or 'none'}"
        )
        available_ports = params.get("available_inbound_ports", [])
        if len(available_ports) > 1:
            values += f"\ninbound_port={params.get('inbound_port') or ''}"
        selection_help = (
            "\n\n<b>Выбор существующего входа:</b>\n"
            "<code>inbound_port</code> — текущий порт входа, который нужно "
            "перенастроить. Это не новый порт.\n"
            f"Укажи, например, <code>inbound_port={available_ports[0]}</code> "
            f"(доступные порты: {', '.join(map(str, available_ports))}). "
            "Новый порт задаётся отдельно параметром <code>port</code>."
            if len(available_ports) > 1
            else ""
        )
        explanation = (
            "Настрой параметры подключения VLESS Reality.\n\n"
            "<b>Описание параметров:</b>\n"
            "<code>port</code> — новый порт, на котором будет работать "
            "выбранный VLESS inbound.\n"
            "<code>sni</code> — доменное имя Server Name (SNI), используемое "
            "в настройках Reality.\n"
            "<code>dest</code> — адрес назначения Reality в формате "
            "домен:порт, например speed.cloudflare.com:443.\n"
            "<code>flow</code> — режим VLESS Flow: "
            "<code>xtls-rprx-vision</code> (можно указать <code>vision</code>) "
            "или <code>none</code> (без Flow)." + selection_help
        )
    elif protocol == "awg":
        values = f"port={params['port']}\n" + "\n".join(
            f"{key}={params[key]}"
            for key in (
                "jc",
                "jmin",
                "jmax",
                "s1",
                "s2",
                "s3",
                "s4",
                "h1",
                "h2",
                "h3",
                "h4",
            )
        )
        explanation = (
            "Описание параметров AmneziaWG:\n"
            "<code>port</code> — UDP-порт WireGuard-интерфейса.\n"
            "<code>jc</code> — количество маскирующих junk-пакетов.\n"
            "<code>jmin</code> и <code>jmax</code> — минимальный и максимальный "
            "размер junk-пакетов.\n"
            "<code>s1–s4</code> — размеры специальных handshake-пакетов.\n"
            "<code>h1–h4</code> — значения масок (magic) заголовков пакетов.\n"
            f"Адрес интерфейса фиксирован: <code>{AWG_DEFAULT_ADDRESS}</code>."
        )

    error_text = f"❌ <b>{escape(error)}</b>\n\n" if error else ""
    if protocol == "hysteria":
        return (
            f"⚙️ <b>Настройка {_protocol_name(protocol)}</b>\n\n"
            f"{error_text}{explanation}\n\n"
            f"<b>Параметры:</b>\n<pre>{escape(values)}</pre>\n"
            "Параметры будут сгенерированы автоматически.\n"
            "Нажми «Далее», чтобы проверить и подтвердить настройку."
        )

    return (
        f"⚙️ <b>Настройка {_protocol_name(protocol)}</b>\n\n"
        f"{error_text}"
        f"{explanation}\n\n"
        "Ниже показаны текущие значения параметров.\n\n"
        "<b>Как изменить настройки:</b>\n"
        "Отправь одну или несколько строк в формате "
        "<code>параметр=значение</code>.\n"
        "Можно изменить только нужные параметры — остальные останутся "
        "без изменений.\n"
        "Изменения сохраняются в черновике и пока не применяются.\n\n"
        f"<b>Текущие параметры:</b>\n<pre>{escape(values)}</pre>\n"
        "Нажми «Далее», чтобы проверить изменения и подтвердить их применение."
    )


def _render_params_screen(bot, cid, message_id):
    key = _active_key(cid)
    draft = _DRAFTS.get(key) if key else None
    if not draft:
        return _edit(
            bot,
            cid,
            message_id,
            "Черновик настройки истёк. Выбери протокол заново.",
            build_vpn_config_menu_keyboard(),
        )

    _SCREEN_MESSAGES[str(cid)] = message_id
    error = _SCREEN_ERRORS.pop(str(cid), None)
    bot.clear_step_handler_by_chat_id(cid)
    if draft["protocol"] not in ("hysteria", "naiveproxy"):
        bot.register_next_step_handler_by_chat_id(cid, _handle_custom_input)

    return _edit(
        bot,
        cid,
        message_id,
        (
            _hysteria_current_summary()
            if draft["protocol"] == "hysteria" and draft["config_exists"]
            else _parameter_text(draft["protocol"], draft["params"], error)
        ),
        vpn_config_params_kb(draft["protocol"], existing=draft["config_exists"]),
    )


def _render_confirm_screen(bot, cid, message_id):
    key = _active_key(cid)
    draft = _DRAFTS.get(key) if key else None
    if not draft:
        return _edit(
            bot,
            cid,
            message_id,
            "Черновик настройки истёк. Начни настройку заново.",
            build_vpn_config_menu_keyboard(),
        )

    protocol = draft["protocol"]
    replacing = draft["config_exists"]
    warning = (
        "\n\n⚠️ <b>ВНИМАНИЕ: конфигурация уже существует.</b>\n"
        "Будет выполнена перенастройка с сохранением ключей, "
        "идентификаторов и существующих клиентов."
        if replacing
        else "\n\nПосле подтверждения будет создан серверный конфиг."
    )
    return _edit(
        bot,
        cid,
        message_id,
        (
            _hysteria_current_summary()
            if protocol == "hysteria" and replacing
            else _format_summary(protocol, draft["params"])
        )
        + warning
        + "\n\nПроверь параметры перед запуском настройки.",
        vpn_config_confirm_kb(protocol, replacing=replacing),
    )


def _render_result_screen(bot, cid, message_id):
    result = _RESULTS.get(str(cid))
    if not result:
        return _edit(
            bot,
            cid,
            message_id,
            "Результат настройки больше недоступен.",
            vpn_config_result_kb(),
        )
    return _edit(
        bot,
        cid,
        message_id,
        result,
        vpn_config_result_kb(),
    )


def _handle_custom_input(message):
    cid = message.chat.id
    user_id = getattr(getattr(message, "from_user", None), "id", None)
    key = _draft_key(cid, user_id)
    screen_message_id = _SCREEN_MESSAGES.get(str(cid))

    active_user_id = _ACTIVE_USERS.get(str(cid))
    if active_user_id != user_id:
        if active_user_id is not None:
            telegram_bot.register_next_step_handler_by_chat_id(
                cid, _handle_custom_input
            )
        return

    if not is_admin_actor(cid, user_id, telegram_bot):
        telegram_bot.clear_step_handler_by_chat_id(cid)
        _DRAFTS.pop(key, None)
        _ACTIVE_USERS.pop(str(cid), None)
        _SCREEN_MESSAGES.pop(str(cid), None)
        return

    safe_delete(telegram_bot, cid, message.message_id)

    draft = _DRAFTS.get(key)
    if not draft:
        telegram_bot.clear_step_handler_by_chat_id(cid)
        _SCREEN_MESSAGES.pop(str(cid), None)
        return

    raw = (message.text or "").strip()
    if raw.lower() in ("/cancel", "cancel", "отмена"):
        telegram_bot.clear_step_handler_by_chat_id(cid)
        _SCREEN_MESSAGES.pop(str(cid), None)
        _DRAFTS.pop(key, None)
        _ACTIVE_USERS.pop(str(cid), None)
        screen_id = navigation.back(cid) or ADMIN_VPN_CONFIG
        if screen_id == ADMIN_VPN_CONFIG:
            navigation.start(cid, ADMIN_VPN_CONFIG)
        navigation.render(screen_id, telegram_bot, cid, screen_message_id)
        return

    try:
        params = parse_custom_parameters(
            draft["protocol"],
            raw,
            base_params=draft["params"],
        )
        selector_lines = [
            line.split("=", 1)[1].strip()
            for line in raw.splitlines()
            if "=" in line and line.split("=", 1)[0].strip().lower() == "inbound_port"
        ]
        if draft["protocol"] == "xray" and any(selector_lines):
            selected_port = params.get("inbound_port")
            config = load_xray_config()
            selected = next(
                (
                    inbound
                    for inbound in get_vless_inbounds(config)
                    if inbound.get("port") == selected_port
                ),
                None,
            )
            if selected is None:
                raise ValueError(
                    f"VLESS inbound с текущим портом {selected_port} не найден."
                )
            selected_defaults = _xray_inbound_defaults(selected)
            provided = {
                line.split("=", 1)[0].strip().lower()
                for line in raw.splitlines()
                if "=" in line
            }
            for name in ("port", "sni", "dest", "flow"):
                if name not in provided:
                    params[name] = selected_defaults[name]
    except (OSError, ValueError) as exc:
        _SCREEN_ERRORS[str(cid)] = str(exc)
        if screen_message_id is not None:
            _render_params_screen(telegram_bot, cid, screen_message_id)
        return

    draft["params"] = params
    _DRAFTS[key] = draft

    if screen_message_id is not None:
        _render_params_screen(telegram_bot, cid, screen_message_id)


def handle_vpn_config_callback(bot, cid, call, data):
    """Callbacks мастера VPN-конфигурации; экраны ведёт NavigationManager."""
    if not data.startswith("vpn_config:"):
        return False

    if not is_admin(cid):
        bot.answer_callback_query(call.id, "Недостаточно прав", show_alert=True)
        return True

    parts = data.split(":")
    action = parts[1] if len(parts) > 1 else ""
    key = _draft_key(cid, call.from_user.id)
    message_id = call.message.message_id

    if action == "protocol" and len(parts) == 3:
        protocol = parts[2]
        if protocol not in get_configurable_protocols():
            bot.answer_callback_query(
                call.id,
                "Протокол не установлен или недоступен.",
                show_alert=True,
            )
            return True

        bot.clear_step_handler_by_chat_id(cid)
        _SCREEN_MESSAGES.pop(str(cid), None)

        config_exists = protocol_config_exists(protocol)
        try:
            params = _initial_protocol_params(protocol, config_exists)
        except (OSError, ValueError) as exc:
            bot.answer_callback_query(
                call.id,
                f"Не удалось загрузить параметры: {exc}",
                show_alert=True,
            )
            return True

        _DRAFTS[key] = {
            "protocol": protocol,
            "params": params,
            "config_exists": config_exists,
        }
        _ACTIVE_USERS[str(cid)] = call.from_user.id
        _SCREEN_ERRORS.pop(str(cid), None)

        navigation.go(cid, ADMIN_VPN_CONFIG_PARAMS)
        navigation.render(ADMIN_VPN_CONFIG_PARAMS, bot, cid, message_id)
        bot.answer_callback_query(call.id)
        return True

    if action == "review" and len(parts) == 3:
        protocol = parts[2]
        draft = _DRAFTS.get(key)
        if not draft or draft.get("protocol") != protocol:
            bot.answer_callback_query(
                call.id,
                "Черновик не найден. Начни настройку заново.",
                show_alert=True,
            )
            return True

        if (
            protocol == "xray"
            and len(draft["params"].get("available_inbound_ports", [])) > 1
            and draft["params"].get("inbound_port") is None
        ):
            bot.answer_callback_query(
                call.id,
                "Сначала выбери существующий inbound: укажи inbound_port=<порт> "
                "на экране параметров.",
                show_alert=True,
            )
            return True

        bot.clear_step_handler_by_chat_id(cid)
        _SCREEN_MESSAGES.pop(str(cid), None)
        navigation.go(cid, ADMIN_VPN_CONFIG_CONFIRM)
        navigation.render(ADMIN_VPN_CONFIG_CONFIRM, bot, cid, message_id)
        bot.answer_callback_query(call.id)
        return True

    if action == "confirm" and len(parts) == 3:
        protocol = parts[2]
        draft = _DRAFTS.get(key)

        if not draft or draft.get("protocol") != protocol:
            bot.answer_callback_query(
                call.id,
                "Черновик не найден или устарел. Начни настройку заново.",
                show_alert=True,
            )
            return True

        if protocol not in get_configurable_protocols():
            _DRAFTS.pop(key, None)
            navigation.start(cid, ADMIN_VPN_CONFIG)
            navigation.render(ADMIN_VPN_CONFIG, bot, cid, message_id)
            bot.answer_callback_query(
                call.id, "Протокол больше недоступен.", show_alert=True
            )
            return True

        if protocol_config_exists(protocol) != draft.get("config_exists"):
            _DRAFTS.pop(key, None)
            navigation.start(cid, ADMIN_VPN_CONFIG)
            navigation.render(ADMIN_VPN_CONFIG, bot, cid, message_id)
            bot.answer_callback_query(
                call.id,
                "Состояние конфигурации изменилось. Начни настройку заново.",
                show_alert=True,
            )
            return True

        if (
            protocol == "xray"
            and len(draft["params"].get("available_inbound_ports", [])) > 1
            and draft["params"].get("inbound_port") is None
        ):
            bot.answer_callback_query(
                call.id,
                "Сначала выбери inbound: укажи inbound_port=<порт> "
                "на экране параметров.",
                show_alert=True,
            )
            return True

        params = {
            name: value
            for name, value in draft["params"].items()
            if name != "available_inbound_ports"
        }
        first_xray_setup = protocol == "xray" and (
            not draft.get("config_exists")
            or is_xray_example_template(load_xray_config())
        )
        first_awg_setup = False
        if protocol == "awg" and not AWG_CONF.is_symlink():
            registry_empty = not load_awg_registry()
            if not AWG_CONF.exists():
                first_awg_setup = registry_empty
            elif registry_empty:
                awg_config_text = load_awg_config()
                private_key = parse_awg_interface(awg_config_text).get("privatekey", "")
                first_awg_setup = (
                    private_key.startswith("REPLACE_WITH_") and not get_awg_peers()
                )
        if protocol == "xray":
            result = setup_xray_server(**params)
        elif protocol == "awg":
            result = setup_awg_server(**params)
        elif protocol == "hysteria":
            from services.hysteria.installer import setup_hysteria_server

            result = setup_hysteria_server()
        elif protocol == "naiveproxy":
            from services.naiveproxy.installer import setup_naiveproxy_server

            result = setup_naiveproxy_server()
        else:
            bot.answer_callback_query(call.id, "Неизвестный протокол", show_alert=True)
            return True

        _DRAFTS.pop(key, None)
        _ACTIVE_USERS.pop(str(cid), None)
        result_message = str(result.message)
        link_marker = "\nСсылка подключения: "
        if first_xray_setup:
            formatted_message = ""
        elif protocol == "hysteria" and link_marker in result_message:
            plain_message, _ = result_message.rsplit(link_marker, 1)
            formatted_message = escape(plain_message)
        else:
            formatted_message = escape(result_message)

        if protocol == "hysteria":
            result_header = (
                "<b>Hysteria 2 успешно настроена!</b>\n\n"
                "Сервер готов к подключению.\n\n"
            )
        else:
            result_header = (
                f"{'✅' if result.created else 'ℹ️'} "
                f"<b>{_protocol_name(protocol)}</b>\n\n"
            )

        _RESULTS[str(cid)] = f"{result_header}{formatted_message}"

        navigation.replace(cid, ADMIN_VPN_CONFIG_RESULT)
        navigation.render(ADMIN_VPN_CONFIG_RESULT, bot, cid, message_id)
        bot.answer_callback_query(call.id)

        if protocol == "naiveproxy" and result.created and result.username:
            try:
                # The default delivery sends the QR code and its URI together.
                send_qr_or_conf(bot, cid, result.username, "naiveproxy")
            except Exception as exc:
                bot.send_message(
                    cid,
                    f"⚠️ Не удалось отправить QR-код и ссылку NaiveProxy: "
                    f"{escape(str(exc))}",
                )
        elif protocol == "hysteria" and result.created:
            try:
                send_qr_or_conf(bot, cid, "hysteria", "hysteria")
            except Exception as exc:
                bot.send_message(
                    cid,
                    "⚠️ Не удалось отправить QR и ссылку Hysteria 2: "
                    f"{escape(str(exc))}",
                )
        elif first_xray_setup:
            try:
                send_qr_or_conf(bot, cid, "xray", "vless")
                send_qr_or_conf(bot, cid, "xray", "vless", config_only=True)
            except Exception as exc:
                bot.send_message(
                    cid,
                    f"⚠️ Не удалось отправить QR или ссылку VLESS: {escape(str(exc))}",
                )
        elif first_awg_setup:
            try:
                creation = get_vpn_client_provision_service("awg").create_client("AWG")
            except Exception as exc:
                creation = None
                client_result = str(exc)
            else:
                client_result = creation.operation.message

            if (
                creation is None
                or creation.operation.status is VpnOperationStatus.FAILED
            ):
                bot.send_message(
                    cid,
                    "⚠️ Первый клиент AWG не создан автоматически. "
                    "Создайте первого клиента вручную через меню "
                    "Клиенты → Создать → AWG. "
                    f"Причина: {escape(str(client_result))}",
                )
            elif creation.operation.status is VpnOperationStatus.RECOVERY_REQUIRED:
                bot.send_message(
                    cid,
                    "⚠️ Итог создания первого клиента AWG не подтверждён. "
                    "Не создавайте его повторно до восстановления. "
                    + (
                        "ID восстановления: "
                        f"{escape(creation.operation.reconciliation_id)}"
                    ),
                )
            elif creation.operation.status is VpnOperationStatus.PARTIAL:
                bot.send_message(
                    cid,
                    "⚠️ Клиент AWG создан, но конфигурацию не удалось сформировать. "
                    "Выдайте её после проверки состояния через меню Клиенты → AWG. "
                    f"Причина: {escape(str(creation.operation.message))}",
                )
            else:
                try:
                    send_qr_or_conf(
                        bot,
                        cid,
                        "AWG",
                        "awg",
                        config_snapshot=creation.client_config.content.reveal(),
                        assigned_address=creation.assigned_address,
                    )
                except Exception as exc:
                    bot.send_message(
                        cid,
                        "⚠️ Клиент AWG создан, но не удалось отправить QR и конфиг. "
                        "Выдайте конфигурацию вручную через меню Клиенты → AWG. "
                        f"Причина: {escape(str(exc))}",
                    )
        return True

    return True
