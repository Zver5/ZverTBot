import io
import os
import subprocess
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BOTINSTALLER = ROOT / "deploy" / "botinstaller"


def test_required_botinstaller_files_exist():
    required = [
        "install.sh",
        "checks.sh",
        "system_tuning.sh",
        "packages.txt",
        "install-naiveproxy.sh",
    ]

    missing = [x for x in required if not (BOTINSTALLER / x).exists()]

    assert not missing, f"Missing botinstaller files: {missing}"
    assert os.access(BOTINSTALLER / "install.sh", os.X_OK)
    assert os.access(ROOT / "deploy" / "build.sh", os.X_OK)


def test_required_systemd_core_templates():
    core = BOTINSTALLER / "systemd" / "core"

    required = [
        "zvertbot.service",
        "stats-http.service",
        "zvertbot-vps-monitor.service",
        "geoip-collect.service",
        "geoip-collect.timer",
        "vps-stats.service",
        "vps-stats.timer",
    ]

    missing = [x for x in required if not (core / x).exists()]

    assert not missing, f"Missing core templates: {missing}"


def test_required_optional_templates():
    optional = BOTINSTALLER / "systemd" / "optional"

    required = [
        "xray-traffic.service",
        "xray-traffic.timer",
        "zvertbot-backup.service",
        "zvertbot-backup.timer",
        "hysteria-server.service",
        "zvertbot-hysteria-cert-renew.service",
        "zvertbot-hysteria-cert-renew.timer",
        "naiveproxy.service",
        "naiveproxy-cert-renew.service",
        "naiveproxy-cert-renew.timer",
    ]

    missing = [x for x in required if not (optional / x).exists()]

    assert not missing, f"Missing optional templates: {missing}"


def test_hysteria_is_an_explicit_optional_installer_component():
    install_script = (BOTINSTALLER / "install.sh").read_text(encoding="utf-8")

    assert "-hysteria" in install_script
    assert "INSTALL_HYSTERIA=true" in install_script
    assert '"$INSTALL_HYSTERIA" = true' in install_script



def test_naiveproxy_installer_is_pinned_and_shell_valid():
    script = BOTINSTALLER / "install-naiveproxy.sh"
    content = script.read_text(encoding="utf-8")
    service_installer = (
        ROOT / "services" / "naiveproxy" / "installer.py"
    ).read_text(encoding="utf-8")
    renewal_hook = (
        ROOT / "scripts" / "naiveproxy-cert-renew-hook.sh"
    ).read_text(encoding="utf-8")

    assert "v2.11.9" in content
    assert "xcaddy@v0.4.7" in content
    assert "e747854e78743dba85c039b38ed185fb11d93667" in content
    assert "golang.org/x/net@v0.64.0" in content
    assert "github.com/klauspost/compress@v1.20.3" in content
    assert "sha256sum -c" in content
    assert "CADDY_BACKUP" in content
    assert "CADDY_SERVICE_WAS_ACTIVE" in content
    assert "systemctl restart naiveproxy.service" in content
    assert '_systemctl("enable", SERVICE_NAME)' in service_installer
    assert '_systemctl("restart", SERVICE_NAME)' in service_installer
    assert "restart hysteria-server.service" in renewal_hook
    assert "check_http_challenge_port(ip)" in service_installer
    preflight = service_installer.index("def _preflight_http01_if_needed")
    setup_start = service_installer.index("def setup_naiveproxy_server")
    challenge_check = service_installer.index(
        "check_http_challenge_port(ip)", preflight
    )
    preflight_call = service_installer.index(
        "_preflight_http01_if_needed(str(address))", setup_start
    )
    account_setup = service_installer.index(
        "_ensure_service_accounts()", setup_start
    )
    assert challenge_check < setup_start
    assert preflight_call < account_setup

    subprocess.run(["bash", "-n", str(script)], check=True)
    subprocess.run(
        ["bash", "-n", str(ROOT / "scripts" / "naiveproxy-cert-renew-hook.sh")],
        check=True,
    )
    subprocess.run(
        ["bash", "-n", str(ROOT / "scripts" / "hysteria-cert-deploy.sh")],
        check=True,
    )


def test_installer_fails_closed_without_hash_locked_runtime_dependencies():
    install_script = (BOTINSTALLER / "install.sh").read_text(encoding="utf-8")

    assert 'if [ ! -f "requirements.lock" ]' in install_script
    assert '[ -L "requirements.lock" ]' in install_script
    assert '[ ! -s "requirements.lock" ]' in install_script
    assert 'pip install --require-hashes -r requirements.lock' in install_script
    assert 'pip install -r requirements.txt' not in install_script


def test_deploy_builder_requires_and_packages_runtime_lock():
    build_script = (ROOT / "deploy" / "build.sh").read_text(encoding="utf-8")

    assert 'RUNTIME_LOCK="$BASE_DIR/requirements.lock"' in build_script
    assert '[ -L "$RUNTIME_LOCK" ]' in build_script
    assert '[ ! -s "$RUNTIME_LOCK" ]' in build_script
    assert 'grep -Fx -- "$APP_NAME/requirements.lock"' in build_script

    subprocess.run(["bash", "-n", str(ROOT / "deploy" / "build.sh")], check=True)
    subprocess.run(["bash", "-n", str(BOTINSTALLER / "install.sh")], check=True)


def test_installer_rejects_missing_empty_and_symlink_runtime_lock_before_copy(
    tmp_path,
):
    install_script = (BOTINSTALLER / "install.sh").read_text(encoding="utf-8")
    start = install_script.index("extract_archive() {")
    end = install_script.index("\n}\n", start) + 2
    extract_function = install_script[start:end]

    cases = ("missing", "empty", "symlink", "valid")
    for case in cases:
        package_dir = tmp_path / case / "package"
        package_dir.mkdir(parents=True)
        archive = package_dir / "ZverTBot-deploy-0.0.0.tar.gz"
        target_dir = tmp_path / case / "installed"

        with tarfile.open(archive, "w:gz") as bundle:
            root = tarfile.TarInfo("ZverTBot")
            root.type = tarfile.DIRTYPE
            root.mode = 0o755
            bundle.addfile(root)

            if case == "empty":
                lock = tarfile.TarInfo("ZverTBot/requirements.lock")
                lock.size = 0
                bundle.addfile(lock, io.BytesIO(b""))
            elif case == "symlink":
                requirements = b"pytest==9.1.1\\n"
                target = tarfile.TarInfo("ZverTBot/requirements.txt")
                target.size = len(requirements)
                bundle.addfile(target, io.BytesIO(requirements))

                lock = tarfile.TarInfo("ZverTBot/requirements.lock")
                lock.type = tarfile.SYMTYPE
                lock.linkname = "requirements.txt"
                bundle.addfile(lock)
            elif case == "valid":
                lock_content = b"pytest==9.1.1 --hash=sha256:" + b"0" * 64 + b"\\n"
                lock = tarfile.TarInfo("ZverTBot/requirements.lock")
                lock.size = len(lock_content)
                bundle.addfile(lock, io.BytesIO(lock_content))

                config_dir = tarfile.TarInfo("ZverTBot/config")
                config_dir.type = tarfile.DIRTYPE
                config_dir.mode = 0o755
                bundle.addfile(config_dir)
                config = b'BOT_VERSION = "1.0.0"\\n'
                config_file = tarfile.TarInfo("ZverTBot/config/config.py")
                config_file.size = len(config)
                bundle.addfile(config_file, io.BytesIO(config))
        harness = (
            'set -e\\n'
            'fail() { echo "$1" >&2; exit 42; }\n'
            'info() { :; }\n'
            'ok() { :; }\n'
            'TMP_DIR=""\n'
            'trap \'if [ -n "${TMP_DIR:-}" ] && [ -d "$TMP_DIR" ]; then '
            'rm -rf -- "$TMP_DIR"; fi\' EXIT\n'
            + extract_function
            + "\nextract_archive\n"
        )
        result = subprocess.run(
            ["bash", "-c", harness],
            env={
                **os.environ,
                "SCRIPT_DIR": str(package_dir),
                "INSTALL_DIR": str(target_dir),
            },
            capture_output=True,
            text=True,
            check=False,
        )

        if case == "valid":
            assert result.returncode == 0, (case, result.stdout, result.stderr)
            assert (target_dir / "requirements.lock").is_file()
            assert (target_dir / "requirements.lock").read_bytes() == lock_content
        else:
            assert result.returncode == 42, (case, result.stdout, result.stderr)
            assert not target_dir.exists(), case
