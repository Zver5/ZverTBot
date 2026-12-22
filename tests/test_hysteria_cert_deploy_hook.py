import os
import shutil
import subprocess
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "scripts" / "hysteria-cert-deploy.sh"
SERVER_IP = "198.51.100.10"


def prepare_hook_environment(tmp_path, monkeypatch):
    project = tmp_path / "project"
    scripts = project / "scripts"
    scripts.mkdir(parents=True)
    hook = scripts / "hysteria-cert-deploy.sh"
    shutil.copy2(HOOK, hook)

    python_bin = project / ".venv" / "bin" / "python"
    python_bin.parent.mkdir(parents=True)
    python_bin.write_text(
        f"#!/bin/sh\nprintf '%s\\n' '{SERVER_IP}'\n",
        encoding="utf-8",
    )
    python_bin.chmod(0o755)

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()

    install_bin = bin_dir / "install"
    install_bin.write_text(
        """#!/bin/sh
if [ "$1" = "-d" ]; then
    shift
    while [ "$#" -gt 1 ]; do
        case "$1" in
            -o|-g|-m) shift 2 ;;
            *) break ;;
        esac
    done
    mkdir -p "$1"
else
    while [ "$#" -gt 2 ]; do
        case "$1" in
            -o|-g|-m) shift 2 ;;
            *) break ;;
        esac
    done
    cp "$1" "$2"
fi
""",
        encoding="utf-8",
    )
    install_bin.chmod(0o755)

    openssl_bin = bin_dir / "openssl"
    openssl_bin.write_text(
        """#!/bin/sh
case "$*" in
    *"x509 "*" -pubkey "*) printf 'matching-public-key\\n' ;;
    *"pkey "*" -pubout"*) printf 'matching-public-key\\n' ;;
    *"-checkip"*)
        [ "${OPENSSL_FAIL_CHECKIP:-0}" != "1" ]
        ;;
    *"-checkend"*) exit 0 ;;
    *) exit 2 ;;
esac
""",
        encoding="utf-8",
    )
    openssl_bin.chmod(0o755)

    systemctl_bin = bin_dir / "systemctl"
    systemctl_bin.write_text(
        """#!/bin/sh
printf '%s\\n' "$*" >> "$SYSTEMCTL_LOG"
if [ "$1" = "restart" ] && [ "${SYSTEMCTL_FAIL_FIRST_RESTART:-0}" = "1" ]; then
    if [ ! -e "$SYSTEMCTL_MARKER" ]; then
        : > "$SYSTEMCTL_MARKER"
        exit 1
    fi
fi
exit 0
""",
        encoding="utf-8",
    )
    systemctl_bin.chmod(0o755)

    lineage = tmp_path / "lineage"
    lineage.mkdir()
    (lineage / "fullchain.pem").write_text("test-certificate", encoding="utf-8")
    (lineage / "privkey.pem").write_text("test-private-key", encoding="utf-8")

    cert_dir = tmp_path / "certs"
    log = tmp_path / "systemctl.log"

    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:{env.get('PATH', '')}",
            "ZVERTBOT_PROJECT_ROOT": str(project),
            "ZVERTBOT_PYTHON": str(python_bin),
            "OPENSSL_BIN": str(openssl_bin),
            "INSTALL_BIN": str(install_bin),
            "SYSTEMCTL_BIN": str(systemctl_bin),
            "HYSTERIA_LINEAGE_DIR": str(lineage),
            "RENEWED_LINEAGE": str(lineage),
            "HYSTERIA_CERT_DIR": str(cert_dir),
            "SYSTEMCTL_LOG": str(log),
            "SYSTEMCTL_MARKER": str(tmp_path / "restart-failed-once"),
        }
    )
    return hook, env, lineage, cert_dir, log


def run_hook(hook, env):
    return subprocess.run(
        ["sh", str(hook)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_deploy_hook_installs_certificate_and_restarts_service(tmp_path, monkeypatch):
    hook, env, _lineage, cert_dir, log = prepare_hook_environment(tmp_path, monkeypatch)

    result = run_hook(hook, env)

    assert result.returncode == 0, result.stderr
    current = cert_dir / "current"
    assert current.is_symlink()
    assert (current / "fullchain.pem").read_text() == "test-certificate"
    assert (current / "privkey.pem").read_text() == "test-private-key"
    assert log.read_text().splitlines() == [
        "restart hysteria-server.service",
        "is-active --quiet naiveproxy.service",
        "restart naiveproxy.service",
    ]


def test_deploy_hook_rejects_unexpected_lineage(tmp_path, monkeypatch):
    hook, env, _lineage, cert_dir, _log = prepare_hook_environment(
        tmp_path, monkeypatch
    )
    env["RENEWED_LINEAGE"] = str(tmp_path / "another-lineage")

    result = run_hook(hook, env)

    assert result.returncode != 0
    assert "Unexpected certificate lineage" in result.stderr
    assert not cert_dir.exists()


def test_deploy_hook_rejects_certificate_without_server_ip_san(tmp_path, monkeypatch):
    hook, env, _lineage, cert_dir, log = prepare_hook_environment(tmp_path, monkeypatch)
    env["OPENSSL_FAIL_CHECKIP"] = "1"

    result = run_hook(hook, env)

    assert result.returncode != 0
    assert not (cert_dir / "current").exists()
    assert not log.exists()


def test_deploy_hook_restores_previous_certificate_after_restart_failure(
    tmp_path, monkeypatch
):
    hook, env, _lineage, cert_dir, log = prepare_hook_environment(tmp_path, monkeypatch)
    old_release = cert_dir / "releases" / "old"
    old_release.mkdir(parents=True)
    (old_release / "fullchain.pem").write_text("old-certificate")
    (old_release / "privkey.pem").write_text("old-private-key")
    (cert_dir / "current").symlink_to("releases/old")
    env["SYSTEMCTL_FAIL_FIRST_RESTART"] = "1"

    result = run_hook(hook, env)

    assert result.returncode != 0
    assert (cert_dir / "current").is_symlink()
    assert os.readlink(cert_dir / "current") == "releases/old"
    assert (cert_dir / "current" / "fullchain.pem").read_text() == ("old-certificate")
    assert log.read_text().splitlines() == [
        "restart hysteria-server.service",
        "restart hysteria-server.service",
    ]


def test_deploy_hook_stops_service_if_restart_fails_without_previous_certificate(
    tmp_path, monkeypatch
):
    hook, env, _lineage, cert_dir, log = prepare_hook_environment(tmp_path, monkeypatch)
    env["SYSTEMCTL_FAIL_FIRST_RESTART"] = "1"

    result = run_hook(hook, env)

    assert result.returncode != 0
    assert not (cert_dir / "current").exists()
    assert log.read_text().splitlines() == [
        "restart hysteria-server.service",
        "stop hysteria-server.service",
    ]
