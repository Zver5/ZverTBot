#!/usr/bin/env python3
# xray-traffic-collect.py — v8.0 (Cumulative: Xray VLESS + AmneziaWG + Hysteria 2)
import importlib.util
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import grpc

from data.traffic import load_usage_strict
from utils.atomic import atomic_write
from utils.client_operation_lock import client_operation_lock
from utils.logger import logger
from utils.service_control import get_service_invocation_id, service_exists

PROJECT_ROOT = Path(__file__).resolve().parents[2]

paths_file = PROJECT_ROOT / "config" / "paths.py"

spec = importlib.util.spec_from_file_location("paths", paths_file)

paths = importlib.util.module_from_spec(spec)
spec.loader.exec_module(paths)

TRAFFIC_DIR = paths.TRAFFIC_DIR
DATA_DIR = paths.DATA_DIR
USAGE_JSON = paths.USAGE_JSON
OUT = USAGE_JSON
API = "127.0.0.1:10085"
_XRAY_CHANNEL = None
ARCHIVE_JSON = paths.ARCHIVE_JSON
AWG_USERS_JSON = paths.AWG_USERS_JSON
AWG_CONF = paths.AWG_CONF
NAIVEPROXY_CONF = paths.NAIVEPROXY_CONF
HYSTERIA_CONF = paths.HYSTERIA_CONF
XRAY_CONF = paths.XRAY_CONF

from services.xray.config_manager import (  # noqa: E402
    get_vless_client_names,
    get_vless_clients,
    load_xray_config,
)


def log(message: str) -> None:
    logger.info(message)


def get_xray_clients_from_config(cfg):
    """Возвращает уникальных VLESS-клиентов, сгруппированных по UUID."""
    return get_vless_clients(cfg)


def get_naiveproxy_raw_stats() -> dict | None:
    """Return cumulative per-user byte counters from Caddy access-log events."""
    from config.paths import NAIVEPROXY_ACCESS_LOG
    try:
        from services.naiveproxy.traffic import (
            NAIVEPROXY_TRAFFIC_STATE,
            collect_access_log_traffic,
        )

        return collect_access_log_traffic(
            NAIVEPROXY_ACCESS_LOG,
            NAIVEPROXY_TRAFFIC_STATE,
        )
    except Exception as exc:
        logger.warning("naiveproxy_traffic.collect_failed | error=%s", exc)
        return None


def sync_and_archive(data):
    """Sync configured VPN users and archive removed users."""
    try:
        active_users = set()
        hysteria_users = set()
        awg_users = set()
        naiveproxy_users = set()

        # A missing config is safe to ignore only when its systemd unit is
        # also absent. A deleted config for an installed protocol must block
        # archiving, otherwise all of that protocol's users look like ghosts.
        xray_config_loaded = False
        awg_config_loaded = (
            not AWG_USERS_JSON.exists()
            and not AWG_CONF.exists()
            and not service_exists("awg-quick@awg0.service")
        )
        hysteria_config_loaded = (
            not HYSTERIA_CONF.exists()
            and not service_exists("hysteria-server.service")
        )
        naiveproxy_config_loaded = (
            not NAIVEPROXY_CONF.exists()
            and not service_exists("naiveproxy.service")
        )

        try:
            active_users.update(get_vless_client_names(load_xray_config()))
            xray_config_loaded = True
        except FileNotFoundError as exc:
            xray_config_loaded = (
                not XRAY_CONF.exists() and not service_exists("xray.service")
            )
            if not xray_config_loaded:
                logger.warning("xray_traffic.config.load_failed | error=%s", exc)
        except (OSError, ValueError) as exc:
            logger.warning("xray_traffic.config.load_failed | error=%s", exc)

        if HYSTERIA_CONF.is_file():
            try:
                with open(HYSTERIA_CONF, encoding="utf-8") as hysteria_file:
                    hysteria_config = json.load(hysteria_file)
                auth = hysteria_config.get("auth")
                if not isinstance(auth, dict) or auth.get("type") != "userpass":
                    raise ValueError("Hysteria auth.type must be userpass")
                users = auth.get("userpass")
                if not isinstance(users, dict):
                    raise ValueError("Hysteria auth.userpass must be an object")
                if any(
                    not isinstance(name, str)
                    or not name.strip()
                    or not isinstance(password, str)
                    or not password
                    for name, password in users.items()
                ):
                    raise ValueError("Hysteria auth.userpass contains invalid users")
                hysteria_users = set(users)
                active_users.update(hysteria_users)
                hysteria_config_loaded = True
            except Exception as exc:
                logger.warning("hysteria_traffic.config.load_failed | error=%s", exc)

        if AWG_USERS_JSON.is_file() and AWG_CONF.is_file():
            try:
                with open(AWG_USERS_JSON, encoding="utf-8") as awg_users_file:
                    loaded_awg_users = json.load(awg_users_file)
                if not isinstance(loaded_awg_users, dict):
                    raise ValueError("AWG users registry must be an object")

                from services.awg.config_manager import (
                    parse_awg_interface,
                    parse_awg_peers,
                )

                awg_config_text = AWG_CONF.read_text(encoding="utf-8")
                interface = parse_awg_interface(awg_config_text)
                if not all(
                    interface.get(field)
                    for field in ("privatekey", "address", "listenport")
                ):
                    raise ValueError("AWG interface config is incomplete")
                listen_port = int(interface["listenport"])
                if not 1 <= listen_port <= 65535:
                    raise ValueError("AWG listen port is invalid")

                peers = parse_awg_peers(awg_config_text)
                registry_by_public_key = {}
                for name, record in loaded_awg_users.items():
                    if (
                        not isinstance(name, str)
                        or not name.strip()
                        or not isinstance(record, dict)
                    ):
                        raise ValueError("AWG users registry contains invalid entries")
                    public_key = record.get("pubkey")
                    if not isinstance(public_key, str) or not public_key:
                        raise ValueError("AWG registry entry is missing its public key")
                    if public_key in registry_by_public_key:
                        raise ValueError("AWG registry contains duplicate public keys")
                    registry_by_public_key[public_key] = name

                config_public_keys = {peer.public_key for peer in peers}
                if not set(registry_by_public_key).issubset(config_public_keys):
                    raise ValueError("AWG registry and server config are inconsistent")

                for peer in peers:
                    registry_name = registry_by_public_key.get(peer.public_key)
                    if registry_name is not None:
                        if peer.name not in {"Unknown", registry_name}:
                            raise ValueError(
                                "AWG peer name differs from its registry entry"
                            )
                        active_users.add(registry_name)
                    elif peer.name != "Unknown":
                        active_users.add(peer.name)
                    else:
                        raise ValueError("Unregistered AWG peer has no Name comment")

                awg_users = set(loaded_awg_users)
                active_users.update(awg_users)
                awg_config_loaded = True
            except Exception as exc:
                logger.warning("awg_traffic.source.load_failed | error=%s", exc)
        elif (
            AWG_USERS_JSON.exists()
            or AWG_CONF.exists()
            or service_exists("awg-quick@awg0.service")
        ):
            logger.warning(
                "awg_traffic.source.incomplete | registry=%s config=%s",
                AWG_USERS_JSON.exists(),
                AWG_CONF.exists(),
            )

        if NAIVEPROXY_CONF.is_file():
            try:
                from services.naiveproxy.config_manager import load_naive_config

                naive_config = load_naive_config(NAIVEPROXY_CONF)
                naiveproxy_users = {
                    name
                    for name in naive_config.get("users", {})
                    if isinstance(name, str)
                }
                active_users.update(naiveproxy_users)
                naiveproxy_config_loaded = True
            except Exception as exc:
                logger.warning("naiveproxy_traffic.config.load_failed | error=%s", exc)

        clients = data.get("clients", {})
        archive_file = ARCHIVE_JSON
        sources_loaded = (
            xray_config_loaded and awg_config_loaded and hysteria_config_loaded
            and naiveproxy_config_loaded
        )

        # Do not archive anyone while a present protocol config is unreadable.
        ghosts = (
            [name for name in list(clients.keys()) if name not in active_users]
            if sources_loaded
            else []
        )
        if ghosts:
            if os.path.exists(archive_file):
                with open(archive_file, encoding="utf-8") as archive_file_obj:
                    archive = json.load(archive_file_obj)
            else:
                archive = {}
            # Persist the archive before removing entries from usage.json.
            # If the archive write fails, the caller must retain every client.
            for ghost in ghosts:
                archive[ghost] = clients[ghost]
            content = json.dumps(archive, indent=2)
            atomic_write(archive_file, content)
            for ghost in ghosts:
                clients.pop(ghost, None)
                print(f"📦 {ghost} перенесен в архив")

        # Add clients missing from usage.json and retain their protocol label.
        for user in active_users:
            if user not in clients:
                proto = (
                    "hysteria"
                    if user in hysteria_users
                    else "awg"
                    if user in awg_users
                    else "naiveproxy"
                    if user in naiveproxy_users
                    else "vless"
                )
                clients[user] = {
                    "uplink": 0,
                    "downlink": 0,
                    "total": 0,
                    "_snap_up": 0,
                    "_snap_down": 0,
                    "_delta": 0,
                    "last_seen": "never",
                    "proto": proto,
                }

    except Exception as e:
        logger.exception("sync_and_archive error: %s", e)


def get_awg_raw_stats() -> dict | None:
    """Return cumulative AWG peer counters, or None when runtime is unavailable."""
    if not AWG_USERS_JSON.is_file():
        return {}
    try:
        with open(AWG_USERS_JSON, encoding="utf-8") as awg_users_file:
            registry = json.load(awg_users_file)
        if not isinstance(registry, dict):
            raise ValueError("AWG users registry must be an object")
        from services.awg.runtime import get_runtime_peers_snapshot

        peers = get_runtime_peers_snapshot()
        if peers is None:
            log("AWG runtime telemetry unavailable; retaining previous snapshots")
            return None
        invocation_id = get_service_invocation_id("awg-quick@awg0.service")
        result = {}
        for username, client in registry.items():
            if not isinstance(username, str) or not isinstance(client, dict):
                raise ValueError("AWG users registry contains a malformed client")
            public_key = client.get("pubkey")
            if not isinstance(public_key, str) or not public_key:
                raise ValueError("AWG registry client has no valid PublicKey")
            peer = peers.get(public_key)
            if peer is None:
                continue
            if (
                type(peer.rx_bytes) is not int
                or peer.rx_bytes < 0
                or type(peer.tx_bytes) is not int
                or peer.tx_bytes < 0
            ):
                raise ValueError("AWG runtime contains invalid traffic counters")
            result[username] = {
                "up": peer.rx_bytes,
                "down": peer.tx_bytes,
                "epoch": (
                    f"{invocation_id}:{public_key}"
                    if invocation_id is not None
                    else None
                ),
            }
        return result
    except Exception as exc:
        logger.warning("awg_traffic.stats.load_failed | error=%s", exc)
        return None

def get_hysteria_raw_stats():
    """Read cumulative Hysteria counters; do not clear them before saving."""
    if not HYSTERIA_CONF.is_file():
        return {}
    try:
        from services.hysteria.stats import get_hysteria_traffic

        stats = get_hysteria_traffic()
        if stats is None:
            log("Hysteria Traffic Stats API unavailable; retaining previous snapshots")
            return None
        with open(HYSTERIA_CONF, encoding="utf-8") as hysteria_file:
            json.load(hysteria_file)
        return stats
    except Exception as exc:
        log(f"Hysteria stats error: {exc}")
        return None


def _encode_varint(value: int) -> bytes:
    output = bytearray()
    while value > 0x7F:
        output.append((value & 0x7F) | 0x80)
        value >>= 7
    output.append(value)
    return bytes(output)


def _decode_varint(data: bytes, offset: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while offset < len(data):
        byte = data[offset]
        offset += 1
        value |= (byte & 0x7F) << shift
        if byte < 0x80:
            return value, offset
        shift += 7
        if shift >= 70:
            break
    raise ValueError("Invalid protobuf varint")


def _serialize_get_stats_request(request: dict) -> bytes:
    name = str(request.get("name", "")).encode("utf-8")
    payload = b"\x0a" + _encode_varint(len(name)) + name
    if request.get("reset"):
        payload += b"\x10\x01"
    return payload


def _parse_stat_value(payload: bytes) -> int | None:
    offset = 0
    while offset < len(payload):
        tag, offset = _decode_varint(payload, offset)
        field_number = tag >> 3
        wire_type = tag & 0x07
        if wire_type == 0:
            value, offset = _decode_varint(payload, offset)
            if field_number == 2:
                return value
        elif wire_type == 1:
            offset += 8
        elif wire_type == 2:
            length, offset = _decode_varint(payload, offset)
            offset += length
        elif wire_type == 5:
            offset += 4
        else:
            raise ValueError("Unsupported protobuf wire type")
    return None


def _deserialize_get_stats_response(payload: bytes) -> int | None:
    offset = 0
    while offset < len(payload):
        tag, offset = _decode_varint(payload, offset)
        field_number = tag >> 3
        wire_type = tag & 0x07
        if wire_type == 2:
            length, offset = _decode_varint(payload, offset)
            value = payload[offset : offset + length]
            offset += length
            if field_number == 1:
                return _parse_stat_value(value)
        elif wire_type == 0:
            _, offset = _decode_varint(payload, offset)
        elif wire_type == 1:
            offset += 8
        elif wire_type == 5:
            offset += 4
        else:
            raise ValueError("Unsupported protobuf wire type")
    return None


def query_xray_stat(name: str) -> int | None:
    """Query one Xray StatsService counter through its local gRPC API."""
    if _XRAY_CHANNEL is None:
        return None
    try:
        call = _XRAY_CHANNEL.unary_unary(
            "/xray.app.stats.command.StatsService/GetStats",
            request_serializer=_serialize_get_stats_request,
            response_deserializer=_deserialize_get_stats_response,
        )
        return call({"name": name, "reset": False}, timeout=3)
    except grpc.RpcError as exc:
        # Xray creates per-user counters lazily, after the first traffic.
        # A missing counter is therefore a normal zero baseline (also after
        # an Xray restart), not a failed StatsService request.
        if exc.code() == grpc.StatusCode.NOT_FOUND:
            logger.debug(
                "xray_traffic.stats.counter_not_initialized | name=%s",
                name,
            )
            return 0
        logger.warning(
            "xray_traffic.stats.query_failed | name=%s | error=%s",
            name,
            exc,
        )
        return None
    except (OSError, ValueError) as exc:
        logger.warning(
            "xray_traffic.stats.query_failed | name=%s | error=%s",
            name,
            exc,
        )
        return None


def get_xray_last_ips():
    try:
        from services.xray.access_log import get_last_client_ips

        return get_last_client_ips(paths.XRAY_ACCESS_LOG, 1000)
    except Exception as e:
        log(f"IP parse error: {e}")
        return {}


@client_operation_lock
def collect():
    """Collect and persist traffic while serialized with client mutations."""
    # A corrupt usage store must stop collection. Treating it as empty
    # would reset cumulative counters and overwrite the only traffic history.
    old = load_usage_strict(OUT)

    ts = datetime.now().isoformat()
    xray_last_ips = get_xray_last_ips()
    new = {"updated": ts, "clients": old.get("clients", {}).copy()}
    old_cl = old.get("clients", {})

    # Динамическое получение уникальных Xray-клиентов из config.json.
    xray_user_ids = {}
    try:
        for client in get_vless_clients(load_xray_config()):
            username = client.get("name")
            client_id = client.get("id")
            if (
                not isinstance(username, str)
                or not username
                or not isinstance(client_id, str)
                or not client_id
            ):
                raise ValueError("Xray VLESS client identity is incomplete")
            previous_id = xray_user_ids.get(username)
            if previous_id is not None and previous_id != client_id:
                raise ValueError("Xray VLESS username maps to multiple UUIDs")
            xray_user_ids[username] = client_id
    except (FileNotFoundError, ValueError) as exc:
        logger.warning("xray_traffic.config.load_failed | error=%s", exc)
        xray_user_ids = {}

    xray_users = list(xray_user_ids)
    xray_invocation_id = (
        get_service_invocation_id("xray.service") if xray_users else None
    )

    global _XRAY_CHANNEL
    _XRAY_CHANNEL = grpc.insecure_channel(API) if xray_users else None
    try:
        for u in xray_users:
            r_up = query_xray_stat(f"user>>>{u}>>>traffic>>>uplink")
            r_dn = query_xray_stat(f"user>>>{u}>>>traffic>>>downlink")
            h = old_cl.get(u, {})
            s_up = h.get("uplink", 0)
            s_dn = h.get("downlink", 0)
            ls_up = h.get("_snap_up", r_up if r_up is not None else 0)
            ls_dn = h.get("_snap_down", r_dn if r_dn is not None else 0)

            counter_epoch = (
                f"{xray_invocation_id}:{xray_user_ids[u]}"
                if xray_invocation_id is not None
                else None
            )
            previous_epoch = h.get("_counter_epoch")
            epoch_changed = (
                counter_epoch is not None
                and previous_epoch is not None
                and counter_epoch != previous_epoch
            )

            if epoch_changed and (r_up is None or r_dn is None):
                # Do not advance either baseline until both directions have
                # been sampled in the new generation.
                d_up = d_dn = 0
                next_snap_up, next_snap_dn = ls_up, ls_dn
            else:
                if r_up is None:
                    d_up = 0
                    next_snap_up = ls_up
                else:
                    d_up = (
                        r_up
                        if epoch_changed
                        else r_up - ls_up if r_up >= ls_up else r_up
                    )
                    next_snap_up = r_up

                if r_dn is None:
                    d_dn = 0
                    next_snap_dn = ls_dn
                else:
                    d_dn = (
                        r_dn
                        if epoch_changed
                        else r_dn - ls_dn if r_dn >= ls_dn else r_dn
                    )
                    next_snap_dn = r_dn

            f_up = s_up + d_up
            f_dn = s_dn + d_dn
            delta = d_up + d_dn

            client_data = {
                "uplink": f_up,
                "downlink": f_dn,
                "total": f_up + f_dn,
                "last_ip": xray_last_ips.get(u, h.get("last_ip", "")),
                "_snap_up": next_snap_up,
                "_snap_down": next_snap_dn,
                "_delta": delta,
                "_counter_epoch": (
                    counter_epoch
                    if (
                        type(r_up) is int
                        and r_up >= 0
                        and type(r_dn) is int
                        and r_dn >= 0
                    )
                    else h.get("_counter_epoch")
                ),
                "proto": "vless",
                "_source_observed_at": (
                    datetime.now(timezone.utc).isoformat()
                    if type(r_up) is int
                    and r_up >= 0
                    and type(r_dn) is int
                    and r_dn >= 0
                    else h.get("_source_observed_at")
                ),
            }

            # Сохраняем последнее реальное время активности Xray-клиента.
            # При offline старое значение не затирается.
            if delta > 100:
                client_data["last_seen"] = ts
            else:
                client_data["last_seen"] = h.get("last_seen", "never")

            new["clients"][u] = client_data
            log(f"Xray {u}: raw={r_up}/{r_dn} -> total={f_up}/{f_dn}")
    finally:
        channel = _XRAY_CHANNEL
        _XRAY_CHANNEL = None
        if channel is not None:
            channel.close()

    awg = get_awg_raw_stats()

    if awg is None:
        log("AWG traffic unavailable; retaining previous snapshots")
    else:
        for u, stat in awg.items():
            r_up = stat["up"]
            r_dn = stat["down"]

            h = old_cl.get(u, {})

            old_up = h.get("uplink", 0)
            old_dn = h.get("downlink", 0)

            snap_up = h.get("_snap_up", r_up)
            snap_dn = h.get("_snap_down", r_dn)

            counter_epoch = stat.get("epoch")
            previous_epoch = h.get("_counter_epoch")
            epoch_changed = (
                isinstance(counter_epoch, str)
                and previous_epoch is not None
                and counter_epoch != previous_epoch
            )
            delta_up = (
                r_up
                if epoch_changed
                else r_up - snap_up if r_up >= snap_up else r_up
            )
            delta_dn = (
                r_dn
                if epoch_changed
                else r_dn - snap_dn if r_dn >= snap_dn else r_dn
            )

            total_up = old_up + delta_up
            total_dn = old_dn + delta_dn

            new["clients"][u] = {
                "uplink": total_up,
                "downlink": total_dn,
                "total": total_up + total_dn,
                "_snap_up": r_up,
                "_snap_down": r_dn,
                "_delta": delta_up + delta_dn,
                "_counter_epoch": counter_epoch or h.get("_counter_epoch"),
                "proto": "awg",
            }

            log(
                f"AWG {u}: "
                f"raw={r_up}/{r_dn} "
                f"delta={delta_up}/{delta_dn} "
                f"total={total_up}/{total_dn}"
            )

    hysteria = get_hysteria_raw_stats()
    hysteria_invocation_id = (
        get_service_invocation_id("hysteria-server.service")
        if hysteria is not None
        else None
    )
    if hysteria is not None:
        for username, stat in hysteria.items():
            # TrafficLogger uses server-remote perspective:
            # tx=client upload, rx=client download.
            r_up = stat["tx"]
            r_dn = stat["rx"]
            history = old_cl.get(username, {})
            old_up = history.get("uplink", 0)
            old_dn = history.get("downlink", 0)
            snap_up = history.get("_snap_up", r_up)
            snap_dn = history.get("_snap_down", r_dn)
            counter_epoch = (
                f"{hysteria_invocation_id}:{username}"
                if hysteria_invocation_id is not None
                else None
            )
            previous_epoch = history.get("_counter_epoch")
            epoch_changed = (
                counter_epoch is not None
                and previous_epoch is not None
                and counter_epoch != previous_epoch
            )
            delta_up = (
                r_up
                if epoch_changed
                else r_up - snap_up if r_up >= snap_up else r_up
            )
            delta_dn = (
                r_dn
                if epoch_changed
                else r_dn - snap_dn if r_dn >= snap_dn else r_dn
            )
            total_up = old_up + delta_up
            total_dn = old_dn + delta_dn
            delta = delta_up + delta_dn
            client_data = {
                "uplink": total_up,
                "downlink": total_dn,
                "total": total_up + total_dn,
                "_snap_up": r_up,
                "_snap_down": r_dn,
                "_delta": delta,
                "_counter_epoch": counter_epoch or history.get("_counter_epoch"),
                "proto": "hysteria",
            }
            client_data["last_seen"] = (
                ts if delta > 100 else history.get("last_seen", "never")
            )
            new["clients"][username] = client_data
            log(
                f"Hysteria {username}: raw={r_up}/{r_dn} "
                f"delta={delta_up}/{delta_dn} total={total_up}/{total_dn}"
            )

    naiveproxy = get_naiveproxy_raw_stats()
    if naiveproxy is None:
        log("NaiveProxy traffic unavailable; preserving previous snapshots")
    else:
        for username, stat in naiveproxy.items():
            history = old_cl.get(username, {})
            raw_up = max(0, int(stat.get("uplink", 0)))
            raw_dn = max(0, int(stat.get("downlink", 0)))
            old_up = max(0, int(history.get("uplink", 0)))
            old_dn = max(0, int(history.get("downlink", 0)))
            previous_snap_up = max(0, int(history.get("_snap_up", old_up)))
            previous_snap_dn = max(0, int(history.get("_snap_down", old_dn)))

            # A rebuilt sidecar replays retained log events, not a fresh
            # zero-based counter. Never add a lower replayed total again:
            # hold the old baseline until the rebuilt total overtakes it.
            next_snap_up = max(raw_up, previous_snap_up)
            next_snap_dn = max(raw_dn, previous_snap_dn)
            delta_up = next_snap_up - previous_snap_up
            delta_dn = next_snap_dn - previous_snap_dn
            total_up = old_up + delta_up
            total_dn = old_dn + delta_dn
            delta = delta_up + delta_dn
            new["clients"][username] = {
                "uplink": total_up,
                "downlink": total_dn,
                "total": total_up + total_dn,
                "_snap_up": next_snap_up,
                "_snap_down": next_snap_dn,
                "_delta": delta,
                "proto": "naiveproxy",
                "last_seen": ts if delta > 100 else history.get("last_seen", "never"),
            }
            log(f"NaiveProxy {username}: delta={delta} total={total_up}/{total_dn}")
    sync_and_archive(new)
    content = json.dumps(new, indent=2)
    atomic_write(OUT, content)
    log("✓ v8.0 saved")


if __name__ == "__main__":
    collect()
