from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BOTINSTALLER = ROOT / "deploy" / "botinstaller"


def test_required_botinstaller_files_exist():
    required = [
        "install.sh",
        "checks.sh",
        "system_tuning.sh",
        "packages.txt",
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
        "naiveproxy.service",
        "naiveproxy-cert-renew.service",
        "naiveproxy-cert-renew.timer",
        "zvertbot-hysteria-cert-renew.service",
        "zvertbot-hysteria-cert-renew.timer",
    ]

    missing = [x for x in required if not (optional / x).exists()]

    assert not missing, f"Missing optional templates: {missing}"


def test_hysteria_is_an_explicit_optional_installer_component():
    install_script = (BOTINSTALLER / "install.sh").read_text(encoding="utf-8")

    assert "-hysteria" in install_script
    assert "INSTALL_HYSTERIA=true" in install_script
    assert '"$INSTALL_HYSTERIA" = true' in install_script



def test_naiveproxy_is_an_explicit_optional_installer_component():
    install_script = (BOTINSTALLER / "install.sh").read_text(encoding="utf-8")
    runtime_script = (BOTINSTALLER / "install-naiveproxy.sh").read_text(encoding="utf-8")

    assert "-naiveproxy" in install_script
    assert "INSTALL_NAIVEPROXY=true" in install_script
    assert "setup_naiveproxy_server" in install_script
    assert "github.com/klzgrad/forwardproxy@naive" in runtime_script
    assert "sha256sum -c" in runtime_script
