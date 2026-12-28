#!/usr/bin/env python3
"""Download and deploy a GitHub release with Telegram progress."""

import argparse
import fcntl
import hashlib
import hmac
import json
import re
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path("/opt/ZverTBot")
ENV_FILE = ROOT / ".env"
API = "https://api.github.com/repos/Zver5/ZverTBot/releases/tags/v{}"
TIMEOUT = 60


def load_env():
    values = {}
    if not ENV_FILE.is_file():
        return values
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def admin_chats(env):
    raw = env.get("ADMIN_CHATS") or env.get("ADMIN_CHAT", "")
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [str(item) for item in parsed if str(item).strip()]
    except (ValueError, TypeError):
        pass
    return [item for item in re.split(r"[,;\s]+", raw.strip()) if item]


def notify(env, message, exclude_chat=None):
    token = env.get("BOT_TOKEN", "")
    if not token:
        return
    for chat_id in admin_chats(env):
        if exclude_chat is not None and str(chat_id) == str(exclude_chat):
            continue
        data = urllib.parse.urlencode({"chat_id": chat_id, "text": message}).encode()
        request = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data=data,
        )
        try:
            with urllib.request.urlopen(request, timeout=15):
                pass
        except Exception as exc:
            print(f"Telegram notification failed for {chat_id}: {exc}", flush=True)


def edit_message(env, chat_id, message_id, message):
    token = env.get("BOT_TOKEN", "")
    if not token or chat_id is None or message_id is None:
        return
    payload = {
        "chat_id": str(chat_id),
        "message_id": int(message_id),
        "text": message[:4000],
        "parse_mode": "Markdown",
        "reply_markup": {"inline_keyboard": []},
    }
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/editMessageText",
        data=urllib.parse.urlencode(
            {
                "chat_id": payload["chat_id"],
                "message_id": payload["message_id"],
                "text": payload["text"],
                "parse_mode": payload["parse_mode"],
                "reply_markup": json.dumps(payload["reply_markup"]),
            },
        ).encode(),
    )
    try:
        with urllib.request.urlopen(request, timeout=15):
            pass
    except Exception as exc:
        # Telegram progress must never interrupt the actual update.
        print(f"Telegram progress edit failed: {exc}", flush=True)


class Progress:
    def __init__(self, env, chat_id, message_id, version):
        self.env = env
        self.chat_id = chat_id
        self.message_id = message_id
        self.version = version
        self.last_edit = 0.0
        self.last_text = None

    def show(self, text, force=False):
        now = time.monotonic()
        if not force and now - self.last_edit < 2:
            return
        if text == self.last_text:
            return
        edit_message(self.env, self.chat_id, self.message_id, text)
        self.last_edit = now
        self.last_text = text

    def stage(self, title, detail=None, force=False):
        text = f"🔄 *Обновление ZverTBot до v{self.version}*\n\n{title}"
        if detail:
            text += f"\n\n`{detail[:500]}`"
        self.show(text, force=force)

    def download(self, name, done, total, started):
        if total <= 0:
            self.stage(f"📥 Скачивание `{name}`\nПолучено: {done / 1048576:.1f} MB")
            return
        percentage = max(0, min(100, int(done * 100 / total)))
        bar = "█" * (percentage // 5) + "░" * (20 - percentage // 5)
        elapsed = max(time.monotonic() - started, 0.01)
        speed = done / elapsed
        remaining = max(total - done, 0)
        eta = int(remaining / speed) if speed > 0 else 0
        self.stage(
            f"📥 Скачивание `{name}`\n"
            f"`[{bar}]` *{percentage}%*\n\n"
            f"📦 `{done / 1048576:.1f} / {total / 1048576:.1f} MB`\n"
            f"⚡ `{speed / 1048576:.1f} MB/s`\n"
            f"⏳ Осталось: `{eta} сек`"
        )

    def install(self, percentage, label):
        percentage = max(0, min(100, int(percentage)))
        filled = percentage // 5
        bar = "█" * filled + "░" * (20 - filled)
        self.stage(
            f"⚙️ Обновление ZverTBot\n`[{bar}]` *{percentage}%*\n\n{label}",
            force=True,
        )


def get_release(version):
    request = urllib.request.Request(
        API.format(version),
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "ZverTBot-Updater",
        },
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        release = json.load(response)
    if release.get("draft") or release.get("prerelease"):
        raise RuntimeError("GitHub release is draft or prerelease")
    if release.get("tag_name") != f"v{version}":
        raise RuntimeError("GitHub returned an unexpected release tag")
    assets = {
        asset.get("name"): asset.get("browser_download_url")
        for asset in release.get("assets", [])
    }
    names = (f"ZverTBot-deploy-{version}.tar.gz", "SHA256SUMS")
    missing = [name for name in names if not assets.get(name)]
    if missing:
        raise RuntimeError(f"Release assets missing: {', '.join(missing)}")
    return [(name, assets[name]) for name in names]


def verify_archive_checksum(archive: Path, checksum_file: Path) -> None:
    """Verify the release archive against the published SHA256SUMS asset."""
    expected = None
    for line in checksum_file.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        parts = line.split(maxsplit=1)
        if len(parts) != 2:
            raise RuntimeError("Некорректный формат SHA256SUMS")
        digest, filename = parts
        filename = filename.lstrip("*")
        if Path(filename).name != archive.name:
            continue
        if expected is not None:
            raise RuntimeError("SHA256SUMS содержит повторную запись архива")
        if not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
            raise RuntimeError("Некорректный SHA-256 в SHA256SUMS")
        expected = digest.lower()

    if expected is None:
        raise RuntimeError(f"SHA256SUMS не содержит {archive.name}")

    actual_hash = hashlib.sha256()
    with archive.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            actual_hash.update(chunk)
    if not hmac.compare_digest(actual_hash.hexdigest(), expected):
        raise RuntimeError(f"SHA-256 архива {archive.name} не совпадает с SHA256SUMS")


def download(url, destination, progress=None, name="файл"):
    request = urllib.request.Request(url, headers={"User-Agent": "ZverTBot-Updater"})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        total = int(response.headers.get("Content-Length") or 0)
        done = 0
        started = time.monotonic()
        last_report = 0.0
        with destination.open("wb") as output:
            while chunk := response.read(1024 * 1024):
                output.write(chunk)
                done += len(chunk)
                now = time.monotonic()
                if progress and (now - last_report >= 1 or (total and done >= total)):
                    progress.download(name, done, total, started)
                    last_report = now
        if progress:
            progress.download(name, done, total, started)


def deploy_archive(archive, workdir, progress, version):
    progress.install(10, "Проверка архива релиза")

    with tarfile.open(archive, "r:gz") as package:
        members = package.getmembers()
        if not members:
            raise RuntimeError("Архив релиза пуст")

        for member in members:
            path = Path(member.name)
            if path.is_absolute() or ".." in path.parts:
                raise RuntimeError(f"Недопустимый путь в архиве: {member.name}")
            if not path.parts or path.parts[0] != "ZverTBot":
                raise RuntimeError(f"Неожиданная структура архива: {member.name}")

        package.extractall(workdir, filter="data")

    source = workdir / "ZverTBot"
    config_file = source / "config/config.py"
    if not source.is_dir() or not config_file.is_file():
        raise RuntimeError("В архиве не найдена структура ZverTBot")

    config_text = config_file.read_text(encoding="utf-8")
    match = re.search(r"""(?m)^BOT_VERSION\s*=\s*["']([^"']+)["']""", config_text)
    if not match or match.group(1) != version:
        actual = match.group(1) if match else "не определена"
        raise RuntimeError(
            f"Версия архива не совпадает с релизом: "
            f"ожидалась {version}, получена {actual}"
        )

    requirements_in_archive = source / "requirements.lock"
    python = ROOT / ".venv/bin/python"
    if not requirements_in_archive.is_file():
        raise RuntimeError("В архиве релиза не найден requirements.lock")
    if not python.is_file():
        raise RuntimeError("Не найден Python виртуального окружения .venv")

    progress.install(30, "Архив проверен, версия совпадает")

    subprocess.run(
        ["rsync", "-rlptD", f"{source}/", f"{ROOT}/"],
        check=True,
        timeout=300,
    )

    progress.install(65, "Файлы ZverTBot обновлены")

    requirements = ROOT / "requirements.lock"
    python = ROOT / ".venv/bin/python"
    if not requirements.is_file():
        raise RuntimeError("После обновления не найден requirements.lock")
    if not python.is_file():
        raise RuntimeError("Не найден Python виртуального окружения .venv")

    subprocess.run(
        [
            str(python),
            "-m",
            "pip",
            "install",
            "--require-hashes",
            "-r",
            str(requirements),
        ],
        cwd=ROOT,
        check=True,
        timeout=900,
    )

    progress.install(85, "Python-зависимости проверены")

    subprocess.run(
        ["systemctl", "daemon-reload"],
        check=True,
        timeout=60,
    )

    services = (
        "zvertbot.service",
        "stats-http.service",
        "zvertbot-vps-monitor.service",
    )
    failures = []
    for index, service in enumerate(services):
        progress.install(
            88 + index * 4,
            f"Перезапуск {service}",
        )
        try:
            subprocess.run(
                ["systemctl", "restart", service],
                check=True,
                timeout=120,
            )
        except Exception as exc:
            failures.append(f"{service}: restart: {exc}")

        try:
            subprocess.run(
                ["systemctl", "is-active", "--quiet", service],
                check=True,
                timeout=30,
            )
        except Exception as exc:
            failures.append(f"{service}: health check: {exc}")

    if failures:
        raise RuntimeError(
            "Не все службы удалось перезапустить и проверить: " + "; ".join(failures)
        )

    progress.install(100, "ZverTBot и все службы успешно обновлены")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", required=True)
    parser.add_argument("--chat-id", required=True)
    parser.add_argument("--message-id", required=True, type=int)
    args = parser.parse_args()

    version = args.version
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:-beta\.\d+)?", version):
        print("Invalid version", file=sys.stderr)
        return 2

    lock_path = Path("/run/lock/zvertbot-update.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Another ZverTBot update is already running", file=sys.stderr)
            return 1

        env = load_env()
        progress = Progress(env, args.chat_id, args.message_id, version)
        try:
            progress.stage("🔎 Получение информации о релизе...", force=True)
            with tempfile.TemporaryDirectory(prefix="zvertbot-release-") as temp:
                workdir = Path(temp)
                assets = get_release(version)
                for name, url in assets:
                    progress.stage(
                        f"📥 Подготовка к скачиванию `{name}`...", force=True
                    )
                    download(url, workdir / name, progress, name)

                archive = workdir / f"ZverTBot-deploy-{version}.tar.gz"
                checksums = workdir / "SHA256SUMS"
                progress.stage("🔐 Проверка SHA-256 архива...", force=True)
                verify_archive_checksum(archive, checksums)
                progress.stage("⚙️ Обновление файлов ZverTBot...", force=True)
                deploy_archive(archive, workdir, progress, version)

            progress.stage(
                f"✅ *Обновление до v{version} завершено успешно!*",
                force=True,
            )
            notify(
                env,
                f"Обновление ZverTBot до v{version} завершено успешно.",
                exclude_chat=args.chat_id,
            )
            return 0
        except Exception as exc:
            error_text = str(exc)[:700]
            message = f"❌ *Ошибка обновления ZverTBot до v{version}*\n\n`{error_text}`"
            progress.show(message, force=True)
            notify(
                env,
                f"Ошибка обновления ZverTBot до v{version}: {exc}",
                exclude_chat=args.chat_id,
            )
            print(f"Update failed: {exc}", file=sys.stderr)
            return 1


if __name__ == "__main__":
    raise SystemExit(main())
