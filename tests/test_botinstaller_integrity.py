import subprocess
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
