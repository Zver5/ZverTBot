#!/usr/bin/env python3
"""Download and deploy a GitHub release with Telegram progress."""

import argparse
import fcntl
import hashlib
import hmac
import json
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path, PurePosixPath


def resolve_install_dir(script_path: Path) -> Path:
    """Resolve installation root from the updater deployment path."""
    return Path(script_path).resolve().parent.parent


ROOT = resolve_install_dir(Path(__file__))
SYSTEMD_DIR = Path("/etc/systemd/system")
SYSTEMD_TEMPLATE_DIRS = (
    Path("deploy/botinstaller/systemd/core"),
    Path("deploy/botinstaller/systemd/optional"),
)
ENV_FILE = ROOT / ".env"
API = "https://api.github.com/repos/Zver5/ZverTBot/releases/tags/v{}"
TIMEOUT = 60
RELEASE_MANIFEST_NAME = ".zvertbot-release-manifest.json"
UPDATE_TIMER_UNITS = (
    "geoip-collect.timer",
    "vps-stats.timer",
    "xray-traffic.timer",
    "zvertbot-backup.timer",
    "naiveproxy-cert-renew.timer",
    "zvertbot-hysteria-cert-renew.timer",
)
UPDATE_AUXILIARY_SERVICES = (
    "geoip-collect.service",
    "vps-stats.service",
    "xray-traffic.service",
    "zvertbot-backup.service",
    "naiveproxy-cert-renew.service",
    "zvertbot-hysteria-cert-renew.service",
)
UPDATE_CORE_SERVICES = (
    "zvertbot.service",
    "stats-http.service",
    "zvertbot-vps-monitor.service",
)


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


def load_release_manifest(path: Path) -> set[Path] | None:
    """Load the previous package's ownership manifest, if one exists."""
    if path.is_symlink():
        raise RuntimeError(
            f"Манифест релиза не может быть символической ссылкой: {path}"
        )
    if not path.is_file():
        return None

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise RuntimeError(f"Не удалось прочитать манифест релиза: {path}") from error

    if (
        not isinstance(payload, dict)
        or set(payload) != {"schema_version", "files"}
        or payload.get("schema_version") != 1
        or not isinstance(payload.get("files"), list)
    ):
        raise RuntimeError("Некорректный формат манифеста релиза")

    protected_parts = {
        ".env",
        ".git",
        ".venv",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        "logs",
    }
    files = set()
    for raw_path in payload["files"]:
        if not isinstance(raw_path, str) or not raw_path or "\\" in raw_path:
            raise RuntimeError("Некорректный путь в манифесте релиза")
        relative = PurePosixPath(raw_path)
        if (
            relative.is_absolute()
            or not relative.parts
            or any(part in {"", ".", ".."} for part in relative.parts)
            or any(part in protected_parts for part in relative.parts)
            or relative.parts[:2] == ("deploy", "output")
            or (
                relative.parts[0] == "data"
                and (
                    (relative.suffix == ".json" and relative.name != "asn_types.json")
                    or relative.parts[:2] == ("data", "geoip")
                    or any(part.endswith("_snapshots") for part in relative.parts[:-1])
                )
            )
            or (
                relative.suffix == ".json"
                and relative.parts[:2] in {
                    ("hass", "stats"),
                    ("hass", "traffic"),
                    ("hass", "geo"),
                    ("hass", "backup"),
                }
            )
        ):
            raise RuntimeError(f"Запрещённый путь в манифесте релиза: {raw_path}")
        files.add(Path(*relative.parts))

    if len(files) != len(payload["files"]):
        raise RuntimeError("Манифест релиза содержит повторяющиеся пути")
    return files


def prune_obsolete_files(root: Path, obsolete_files: set[Path]) -> None:
    """Remove only regular files owned by the previous verified release."""
    for relative_path in sorted(obsolete_files, key=lambda item: item.as_posix()):
        destination = root / relative_path
        for parent in destination.parents:
            if parent == root:
                break
            if parent.is_symlink():
                raise RuntimeError(
                    f"Символическая ссылка в каталоге установки: {parent}"
                )
        if destination.is_symlink():
            raise RuntimeError(
                f"Нельзя удалить символическую ссылку при обновлении: {destination}"
            )
        if not destination.exists():
            continue
        if not destination.is_file():
            raise RuntimeError(
                f"Устаревший путь установки занят не-файлом: {destination}"
            )
        destination.unlink()


def snapshot_deployment_files(
    source: Path,
    root: Path,
    backup_dir: Path,
    obsolete_files: set[Path] | None = None,
):
    """Snapshot files to replace and obsolete release-owned files to remove."""
    backup_dir.mkdir(parents=True, exist_ok=True)
    saved_files = {}
    created_files = []

    for source_file in source.rglob("*"):
        if source_file.is_symlink():
            raise RuntimeError(
                f"Символическая ссылка в пакете обновления запрещена: {source_file}"
            )
        if not source_file.is_file():
            continue

        relative_path = source_file.relative_to(source)
        destination = root / relative_path

        for parent in destination.parents:
            if parent == root:
                break
            if parent.is_symlink():
                raise RuntimeError(
                    f"Символическая ссылка в каталоге установки: {parent}"
                )
        if destination.is_symlink():
            raise RuntimeError(
                f"Нельзя безопасно обновить символическую ссылку: {destination}"
            )

        if destination.exists():
            if not destination.is_file():
                raise RuntimeError(
                    f"Путь установки занят не-файлом: {destination}"
                )
            backup_file = backup_dir / relative_path
            backup_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(destination, backup_file)
            saved_files[relative_path] = backup_file
        else:
            created_files.append(relative_path)

    for relative_path in obsolete_files or set():
        destination = root / relative_path
        for parent in destination.parents:
            if parent == root:
                break
            if parent.is_symlink():
                raise RuntimeError(
                    f"Символическая ссылка в каталоге установки: {parent}"
                )
        if destination.is_symlink():
            raise RuntimeError(
                f"Нельзя безопасно удалить символическую ссылку: {destination}"
            )
        if destination.exists():
            if not destination.is_file():
                raise RuntimeError(
                    f"Устаревший путь установки занят не-файлом: {destination}"
                )
            if relative_path not in saved_files:
                backup_file = backup_dir / relative_path
                backup_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(destination, backup_file)
                saved_files[relative_path] = backup_file

    return saved_files, created_files


def restore_deployment_files(
    root: Path,
    saved_files: dict[Path, Path],
    created_files: list[Path],
) -> list[str]:
    """Restore overwritten files and remove files introduced by a failed update."""
    errors = []

    for relative_path in reversed(created_files):
        destination = root / relative_path
        try:
            if destination.is_file() or destination.is_symlink():
                destination.unlink()
        except OSError as error:
            errors.append(f"remove {destination}: {error}")

    for relative_path, backup_file in saved_files.items():
        destination = root / relative_path
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(backup_file, destination)
        except OSError as error:
            errors.append(f"restore {destination}: {error}")

    return errors


def get_active_systemd_units(units: tuple[str, ...]) -> list[str]:
    """Return only units that systemd currently reports as active."""
    active = []
    for unit in units:
        result = subprocess.run(
            ["systemctl", "is-active", "--quiet", unit],
            check=False,
            timeout=15,
        )
        if result.returncode == 0:
            active.append(unit)
    return active


def get_enabled_systemd_units(units: tuple[str, ...]) -> list[str]:
    """Return enabled timers, including timers currently in failed state."""
    enabled = []
    for unit in units:
        result = subprocess.run(
            ["systemctl", "is-enabled", "--quiet", unit],
            check=False,
            timeout=15,
        )
        if result.returncode == 0:
            enabled.append(unit)
    return enabled



def _write_systemd_unit(path: Path, content: bytes) -> None:
    """Atomically write a root-owned systemd unit with standard permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            prefix=f".{path.name}.",
            delete=False,
        ) as output:
            temporary = Path(output.name)
            output.write(content)
        temporary.chmod(0o644)
        temporary.replace(path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def restore_systemd_unit_templates(backups: dict[Path, bytes | None]) -> list[str]:
    """Restore systemd units after a failed deployment."""
    errors = []
    for destination, previous in backups.items():
        try:
            if previous is None:
                destination.unlink(missing_ok=True)
            else:
                _write_systemd_unit(destination, previous)
        except OSError as error:
            errors.append(f"restore {destination}: {error}")
    return errors


def install_systemd_unit_templates(
    source_root: Path,
    systemd_dir: Path = SYSTEMD_DIR,
) -> dict[Path, bytes | None]:
    """Render bundled units without touching absent optional units."""
    backups: dict[Path, bytes | None] = {}
    try:
        for relative_dir in SYSTEMD_TEMPLATE_DIRS:
            template_dir = source_root / relative_dir
            if not template_dir.is_dir():
                continue

            optional = relative_dir.name == "optional"
            templates = (*template_dir.glob("*.service"), *template_dir.glob("*.timer"))
            for template in sorted(templates):
                destination = systemd_dir / template.name
                # A configured backup timer must always receive its matching
                # service template, even if the service unit was deleted.
                backup_pair_required = (
                    template.name
                    in {"zvertbot-backup.service", "zvertbot-backup.timer"}
                    and (systemd_dir / "zvertbot-backup.timer").exists()
                )
                if optional and (
                    (not destination.exists() and not backup_pair_required)
                    or destination.is_symlink()
                ):
                    continue

                if destination.is_symlink():
                    raise RuntimeError(
                        "Нельзя безопасно заменить символическую ссылку "
                        f"systemd unit: {destination}"
                    )
                if destination.exists() and not destination.is_file():
                    raise RuntimeError(
                        f"Путь systemd unit занят не-файлом: {destination}"
                    )
                previous = destination.read_bytes() if destination.is_file() else None
                rendered = template.read_text(encoding="utf-8").replace(
                    "{{INSTALL_DIR}}",
                    str(ROOT),
                )
                if "{{" in rendered or "}}" in rendered:
                    raise RuntimeError(
                        "Неразрешённый шаблонный параметр в systemd unit: "
                        f"{template.name}"
                    )

                backups[destination] = previous
                _write_systemd_unit(destination, rendered.encode("utf-8"))
    except Exception:
        restore_systemd_unit_templates(backups)
        raise

    return backups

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
            if not (member.isfile() or member.isdir()):
                raise RuntimeError(
                    f"Недопустимый тип объекта в архиве: {member.name}"
                )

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

    new_manifest = load_release_manifest(source / RELEASE_MANIFEST_NAME)
    old_manifest = load_release_manifest(ROOT / RELEASE_MANIFEST_NAME)
    obsolete_files = (
        old_manifest - new_manifest
        if old_manifest is not None and new_manifest is not None
        else set()
    )

    backup_dir = workdir / "rollback"
    saved_files, created_files = snapshot_deployment_files(
        source,
        ROOT,
        backup_dir,
        obsolete_files,
    )
    old_lock_backup = saved_files.get(Path("requirements.lock"))
    systemd_backups: dict[Path, bytes | None] = {}

    services = UPDATE_CORE_SERVICES

    # Pause scheduled collectors and renewals so they cannot import half-updated
    # source files. If a one-shot task is already running (especially backup),
    # defer the update instead of interrupting it.
    active_timers = get_active_systemd_units(UPDATE_TIMER_UNITS)
    enabled_timers = get_enabled_systemd_units(UPDATE_TIMER_UNITS)
    timers_to_restore = list(dict.fromkeys((*active_timers, *enabled_timers)))
    stopped_timers = []
    try:
        for timer in active_timers:
            subprocess.run(
                ["systemctl", "stop", timer],
                check=True,
                timeout=60,
            )
            stopped_timers.append(timer)

        active_auxiliary = get_active_systemd_units(UPDATE_AUXILIARY_SERVICES)
        if active_auxiliary:
            raise RuntimeError(
                "Обновление отложено: выполняется фоновая задача "
                + ", ".join(active_auxiliary)
            )
    except Exception:
        for timer in stopped_timers:
            subprocess.run(
                ["systemctl", "start", timer],
                check=False,
                timeout=60,
            )
        raise

    try:
        # Stop the bot and its collectors before replacing files in-place.
        for service in services:
            subprocess.run(
                ["systemctl", "stop", service],
                check=True,
                timeout=120,
            )

        subprocess.run(
            ["rsync", "-rlptD", f"{source}/", f"{ROOT}/"],
            check=True,
            timeout=300,
        )
        systemd_backups = install_systemd_unit_templates(source, SYSTEMD_DIR)
        if obsolete_files:
            prune_obsolete_files(ROOT, obsolete_files)
        progress.install(65, "Файлы ZverTBot обновлены")

        requirements = ROOT / "requirements.lock"
        if not requirements.is_file():
            raise RuntimeError("После обновления не найден requirements.lock")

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

        for index, service in enumerate(services):
            progress.install(
                88 + index * 4,
                f"Перезапуск {service}",
            )
            subprocess.run(
                ["systemctl", "restart", service],
                check=True,
                timeout=120,
            )
            subprocess.run(
                ["systemctl", "is-active", "--quiet", service],
                check=True,
                timeout=30,
            )

        for timer in timers_to_restore:
            subprocess.run(
                ["systemctl", "reset-failed", timer],
                check=False,
                timeout=60,
            )
            subprocess.run(
                ["systemctl", "start", timer],
                check=True,
                timeout=60,
            )
    except Exception as deployment_error:
        rollback_errors = []

        for service in services:
            try:
                subprocess.run(
                    ["systemctl", "stop", service],
                    check=False,
                    timeout=60,
                )
            except Exception as error:
                rollback_errors.append(f"stop {service}: {error}")

        rollback_errors.extend(
            restore_deployment_files(ROOT, saved_files, created_files)
        )
        rollback_errors.extend(restore_systemd_unit_templates(systemd_backups))

        if systemd_backups:
            try:
                subprocess.run(
                    ["systemctl", "daemon-reload"],
                    check=True,
                    timeout=60,
                )
            except Exception as error:
                rollback_errors.append(
                    f"systemd daemon-reload after unit rollback: {error}"
                )

        if old_lock_backup is not None:
            try:
                subprocess.run(
                    [
                        str(python),
                        "-m",
                        "pip",
                        "install",
                        "--require-hashes",
                        "-r",
                        str(old_lock_backup),
                    ],
                    cwd=ROOT,
                    check=True,
                    timeout=900,
                )
            except Exception as error:
                rollback_errors.append(f"restore Python dependencies: {error}")
        else:
            rollback_errors.append("previous requirements.lock was not available")

        try:
            subprocess.run(
                ["systemctl", "daemon-reload"],
                check=True,
                timeout=60,
            )
        except Exception as error:
            rollback_errors.append(f"systemd daemon-reload: {error}")

        for service in services:
            try:
                subprocess.run(
                    ["systemctl", "restart", service],
                    check=True,
                    timeout=120,
                )
                subprocess.run(
                    ["systemctl", "is-active", "--quiet", service],
                    check=True,
                    timeout=30,
                )
            except Exception as error:
                rollback_errors.append(f"restart {service}: {error}")

        for timer in timers_to_restore:
            try:
                subprocess.run(
                    ["systemctl", "reset-failed", timer],
                    check=False,
                    timeout=60,
                )
                subprocess.run(
                    ["systemctl", "start", timer],
                    check=True,
                    timeout=60,
                )
            except Exception as error:
                rollback_errors.append(f"restart timer {timer}: {error}")

        if rollback_errors:
            raise RuntimeError(
                f"Обновление завершилось ошибкой: {deployment_error}. "
                "Откат выполнен не полностью: " + "; ".join(rollback_errors)
            ) from deployment_error

        raise RuntimeError(
            f"Обновление не удалось; предыдущая версия восстановлена: "
            f"{deployment_error}"
        ) from deployment_error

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
