"""Проверка новых стабильных релизов ZverTBot."""

import json
import re
import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import requests

from config import BOT_VERSION
from utils.atomic import atomic_write
from utils.logger import logger

RELEASE_API = "https://api.github.com/repos/Zver5/ZverTBot/releases/latest"
CHECK_INTERVAL = 8 * 60 * 60
REQUEST_TIMEOUT = 10
STATE_FILE = Path("data/update_check_state.json")

_thread = None
_thread_lock = threading.Lock()
_stop_event = threading.Event()


def parse_version(value):
    """Преобразовать версию в кортеж числовых компонентов."""
    match = re.fullmatch(r"v?(\d+(?:\.\d+){2,3})", str(value).strip())
    if not match:
        raise ValueError(f"Некорректная версия: {value!r}")
    return tuple(int(part) for part in match.group(1).split("."))


def get_update_info():
    """Вернуть последнее сохранённое состояние проверки."""
    empty_state = {
        "installed_version": BOT_VERSION,
        "available_version": None,
        "release_url": None,
        "release_notes": None,
        "published_at": None,
        "last_checked": None,
    }
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return empty_state
        if data.get("installed_version") != BOT_VERSION:
            return empty_state
        return data
    except (OSError, ValueError, TypeError):
        return empty_state


def _save_state(state):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(
        STATE_FILE,
        json.dumps(state, ensure_ascii=False, indent=2),
    )



def check_for_updates(on_state_changed: Callable[[dict], None] | None = None):
    """Проверить последний стабильный релиз. При ошибке сохранить прежнее состояние."""
    try:
        response = requests.get(
            RELEASE_API,
            headers={"Accept": "application/vnd.github+json"},
            timeout=REQUEST_TIMEOUT,
        )
        response.raise_for_status()
        release = response.json()

        if release.get("draft") or release.get("prerelease"):
            raise ValueError("GitHub вернул draft/prerelease вместо стабильного релиза")

        tag = release.get("tag_name", "")
        latest = parse_version(tag)
        installed = parse_version(BOT_VERSION)
        width = max(len(latest), len(installed))
        is_newer = latest + (0,) * (width - len(latest)) > installed + (0,) * (
            width - len(installed)
        )

        state = {
            "installed_version": BOT_VERSION,
            "available_version": tag.lstrip("v") if is_newer else None,
            "release_url": release.get("html_url") if is_newer else None,
            "release_notes": (
                release.get("body")
                if is_newer and isinstance(release.get("body"), str)
                else None
            ),
            "published_at": release.get("published_at"),
            "last_checked": datetime.now().astimezone().isoformat(),
        }
        _save_state(state)
        if on_state_changed is not None:
            try:
                on_state_changed(state)
            except Exception:
                logger.exception("update_checker.state_callback_failed")
        logger.info(
            "update_checker.completed | installed=%s | available=%s",
            BOT_VERSION,
            state["available_version"],
        )
        return state
    except Exception:
        logger.exception("update_checker.failed")
        return get_update_info()


def _checker_loop(on_state_changed=None):
    while not _stop_event.is_set():
        check_for_updates(on_state_changed=on_state_changed)
        _stop_event.wait(CHECK_INTERVAL)


def start_update_checker(on_state_changed=None):
    """Запустить единственный фоновый поток проверки."""
    global _thread
    with _thread_lock:
        if _thread is not None and _thread.is_alive():
            return
        _stop_event.clear()
        _thread = threading.Thread(
            target=_checker_loop,
            args=(on_state_changed,),
            name="github-release-checker",
            daemon=True,
        )
        _thread.start()



def stop_update_checker(timeout: float = REQUEST_TIMEOUT + 1) -> bool:
    """Stop the background release checker and wait for its current request.

    Returns True when the worker has stopped. If the bounded join times out,
    the event remains set and the worker exits after its current request.
    """
    global _thread

    with _thread_lock:
        thread = _thread
        _stop_event.set()

    if thread is None:
        return True

    if thread is not threading.current_thread():
        thread.join(timeout=max(0.0, timeout))

    stopped = not thread.is_alive()
    if stopped:
        with _thread_lock:
            if _thread is thread:
                _thread = None

    return stopped
