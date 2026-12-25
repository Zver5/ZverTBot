"""Optional authenticated Cheburcheck probe integration."""

import html
import json
import logging
import os
from collections import Counter
from datetime import timedelta
from urllib.parse import quote
from urllib.request import Request, urlopen

from services.cheburcheck_monitor import DEFAULT_STATE_FILE, _load, _now, _save

logger = logging.getLogger(__name__)

API_URL = "https://cheburcheck.ru/api/v1"
PROBE_INTERVAL = timedelta(hours=6)
RETRY_INTERVAL = timedelta(minutes=30)
ALERT_VERDICTS = {"cdn_block", "sni_block", "dns_spoofing", "tspu_block"}


def _sse_events(response):
    event_name = "message"
    data_lines = []

    while True:
        line = response.readline()
        if not line:
            break
        if isinstance(line, bytes):
            line = line.decode("utf-8", errors="replace")
        line = line.rstrip("\r\n")

        if not line:
            if data_lines:
                yield event_name, json.loads("\n".join(data_lines))
            event_name = "message"
            data_lines = []
            continue

        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            event_name = line[6:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].lstrip())

    if data_lines:
        yield event_name, json.loads("\n".join(data_lines))


def _collect_verdicts(value):
    found = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "verdict" and isinstance(item, str):
                found.add(item.lower())
            found.update(_collect_verdicts(item))
    elif isinstance(value, list):
        for item in value:
            found.update(_collect_verdicts(item))
    elif isinstance(value, str) and value.lower() in {
        "ok",
        "uncertain",
        "cdn_block",
        "sni_block",
        "dns_spoofing",
        "tspu_block",
        "whitelist",
    }:
        found.add(value.lower())
    return found


def _probe_message(target, verdicts, results):
    """Build a compact summary of probe results for Telegram."""
    total = len(results)
    point_verdicts = []
    problem_regions = Counter()
    problem_providers = Counter()

    for result in results:
        found = _collect_verdicts(
            {
                "verdicts": result.get("verdicts", []),
                "host_results": result.get("host_results", []),
            }
        )
        point_verdicts.append(found)

        if found & ALERT_VERDICTS:
            region = str(result.get("region") or "Неизвестный регион")
            provider = str(result.get("provider") or "Неизвестный провайдер")
            problem_regions[region] += 1
            problem_providers[provider] += 1

    ok_count = sum("ok" in item for item in point_verdicts)
    uncertain_count = sum("uncertain" in item for item in point_verdicts)
    tspu_count = sum("tspu_block" in item for item in point_verdicts)
    other_alerts = ALERT_VERDICTS - {"tspu_block"}
    other_count = sum(bool(item & other_alerts) for item in point_verdicts)
    problem_count = sum(bool(item & ALERT_VERDICTS) for item in point_verdicts)

    bad = sorted(verdicts & ALERT_VERDICTS)
    lines = [
        "🔎 <b>Cheburcheck — результат сетевого probe</b>",
        f"🌐 IP: <code>{html.escape(str(target))}</code>",
        ("⚠️ <b>Обнаружены проблемы</b>" if bad else "✅ <b>Проблем не обнаружено</b>"),
        f"📡 Точек проверено: <b>{total}</b>",
        "",
        "<b>Результаты по точкам:</b>",
        f"🟢 OK: {ok_count}",
        f"⚠️ Неопределённо: {uncertain_count}",
        f"⛔ TSPU block: {tspu_count}",
        f"🚫 Другие проблемные verdict: {other_count}",
        f"Проблемных точек: <b>{problem_count} из {total}</b>",
    ]

    def append_group(title, counts):
        if not counts:
            return

        heading = f"\n<b>{title}:</b>"
        if len("\n".join(lines)) + len(heading) <= 3500:
            lines.append(heading)

        ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        for name, count in ordered[:5]:
            line = f"• {html.escape(name)} — {count}"
            if len("\n".join(lines)) + len(line) + 1 > 3500:
                break
            lines.append(line)

        if len(ordered) > 5:
            omitted = f"• Ещё записей: {len(ordered) - 5}"
            if len("\n".join(lines)) + len(omitted) + 1 <= 3500:
                lines.append(omitted)

    append_group("Проблемные провайдеры", problem_providers)
    append_group("Проблемные регионы", problem_regions)

    return "\n".join(lines)


def probe_due(
    path=DEFAULT_STATE_FILE,
    token=None,
    now=None,
    opener=urlopen,
):
    """Run an optional probe without affecting the regular IP check status."""
    token = (
        os.getenv("CHEBURCHECK_API_TOKEN", "").strip()
        if token is None
        else token.strip()
    )
    state = _load(path)

    # No token means probe is disabled; the ordinary /check remains operational.
    if not token or state.get("api_status") != "available":
        return state

    result = state.get("last_result")
    probe_id = result.get("id") if isinstance(result, dict) else None
    if not probe_id:
        return state

    current = _now(now)
    next_probe = state.get("next_probe_at")
    if next_probe:
        try:
            if current < __import__("datetime").datetime.fromisoformat(next_probe):
                return state
        except (TypeError, ValueError):
            pass

    request = Request(
        f"{API_URL}/probe/{quote(str(probe_id), safe='')}",
        headers={
            "Accept": "text/event-stream",
            "Authorization": f"Bearer {token}",
            "User-Agent": "ZverTBot-Monitor/1.0",
        },
    )

    try:
        events = []
        results = []
        completed = False

        with opener(request, timeout=60) as response:
            for event_name, payload in _sse_events(response):
                if not isinstance(payload, dict):
                    continue
                events.append({"event": event_name, "data": payload})
                if event_name == "result":
                    results.append(payload)
                elif event_name == "done":
                    completed = True
                    break

        if not completed:
            raise ValueError("Cheburcheck probe stream ended without done event")

        verdicts = set()
        for item in results:
            verdicts.update(_collect_verdicts(item.get("verdicts", [])))
            verdicts.update(_collect_verdicts(item.get("host_results", [])))

        alert_verdicts = sorted(verdicts & ALERT_VERDICTS)
        fingerprint = ",".join(alert_verdicts)

        state.update(
            {
                "last_probe_at": current.isoformat(),
                "next_probe_at": (current + PROBE_INTERVAL).isoformat(),
                "last_probe_error": None,
                "probe_events": events,
                "probe_verdicts": sorted(verdicts),
            }
        )

        if alert_verdicts and fingerprint != state.get("last_probe_alert"):
            state.setdefault("pending_probe_notifications", []).append(
                {
                    "kind": "event",
                    "message": _probe_message(
                        state.get("target", ""), verdicts, results
                    ),
                }
            )
        state["last_probe_alert"] = fingerprint or None

    except Exception as exc:
        # Probe failures are independent and must not modify the IP check state.
        state.update(
            {
                "last_probe_error": f"{type(exc).__name__}: {exc}"[:300],
                "next_probe_at": (current + RETRY_INTERVAL).isoformat(),
            }
        )
        logger.warning("cheburcheck.probe_failed: %s", type(exc).__name__)

    _save(state, path)
    return state


def clear_pending_probe_notifications(path=DEFAULT_STATE_FILE):
    """Clear probe events after they enter the durable Telegram queue."""
    state = _load(path)
    if "pending_probe_notifications" not in state:
        return
    state.pop("pending_probe_notifications", None)
    _save(state, path)
