from unittest.mock import Mock

from services.naiveproxy import installer


def test_valid_managed_certificate_does_not_require_http01_port(monkeypatch):
    validate = Mock(return_value=(True, "certificate is valid"))
    check_port = Mock()
    monkeypatch.setattr(installer, "validate_ip_certificate", validate)
    monkeypatch.setattr(installer, "check_http_challenge_port", check_port)

    installer._preflight_http01_if_needed("203.0.113.10")

    validate.assert_called_once_with(installer.HYSTERIA_CERT, "203.0.113.10")
    check_port.assert_not_called()


def test_invalid_managed_certificate_checks_http01_port(monkeypatch):
    validate = Mock(return_value=(False, "certificate is missing"))
    check_port = Mock()
    monkeypatch.setattr(installer, "validate_ip_certificate", validate)
    monkeypatch.setattr(installer, "check_http_challenge_port", check_port)

    installer._preflight_http01_if_needed("203.0.113.10")

    validate.assert_called_once_with(installer.HYSTERIA_CERT, "203.0.113.10")
    check_port.assert_called_once_with("203.0.113.10")


def test_ensure_service_file_updates_existing_stale_unit(monkeypatch, tmp_path):
    source = (
        tmp_path
        / "deploy"
        / "botinstaller"
        / "systemd"
        / "optional"
        / "naiveproxy.service"
    )
    destination = tmp_path / "system" / "naiveproxy.service"
    source.parent.mkdir(parents=True)
    source.write_text("TimeoutStopSec=15s\n", encoding="utf-8")
    destination.parent.mkdir(parents=True)
    destination.write_text("TimeoutStopSec=90s\n", encoding="utf-8")
    monkeypatch.setattr(installer, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(installer, "SERVICE_FILE", destination)

    installer._ensure_service_file()

    assert destination.read_text(encoding="utf-8") == "TimeoutStopSec=15s\n"


def test_ensure_service_file_does_not_rewrite_matching_unit(
    monkeypatch, tmp_path
):
    source = (
        tmp_path
        / "deploy"
        / "botinstaller"
        / "systemd"
        / "optional"
        / "naiveproxy.service"
    )
    destination = tmp_path / "system" / "naiveproxy.service"
    source.parent.mkdir(parents=True)
    source.write_text("TimeoutStopSec=15s\n", encoding="utf-8")
    destination.parent.mkdir(parents=True)
    destination.write_text("TimeoutStopSec=15s\n", encoding="utf-8")
    monkeypatch.setattr(installer, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(installer, "SERVICE_FILE", destination)

    installer._ensure_service_file()

    assert destination.read_text(encoding="utf-8") == "TimeoutStopSec=15s\n"


def test_botinstaller_all_option_enables_naiveproxy_installation():
    from pathlib import Path

    script = (
        Path(__file__).parents[1]
        / "deploy"
        / "botinstaller"
        / "install.sh"
    ).read_text(encoding="utf-8")

    all_case = script.split("-all)", 1)[1].split(";;", 1)[0]
    assert "INSTALL_NAIVEPROXY=true" in all_case
    assert "-naiveproxy)" in script
    assert 'if [ "$INSTALL_NAIVEPROXY" = true ]; then' in script
    assert "install_naiveproxy" in script


def test_access_log_directory_is_owned_by_caddy_and_writable(monkeypatch, tmp_path):
    from pathlib import Path

    log_dir = tmp_path / "var" / "log" / "naiveproxy"
    original_path = Path

    def mapped_path(value):
        if str(value) == "/var/log/naiveproxy":
            return log_dir
        return original_path(value)

    chowns = []
    chmods = []
    monkeypatch.setattr(installer, "Path", mapped_path)
    monkeypatch.setattr(
        installer.grp,
        "getgrnam",
        lambda _name: type("Group", (), {"gr_gid": 2345})(),
    )
    monkeypatch.setattr(
        __import__("pwd"),
        "getpwnam",
        lambda _name: type("User", (), {"pw_uid": 1234})(),
    )
    monkeypatch.setattr(
        installer.os,
        "chown",
        lambda path, uid, gid: chowns.append((str(path), uid, gid)),
    )
    monkeypatch.setattr(
        installer.os,
        "chmod",
        lambda path, mode: chmods.append((str(path), mode)),
    )
    monkeypatch.setattr(installer, "CADDYFILE", tmp_path / "Caddyfile")
    monkeypatch.setattr(installer, "NAIVEPROXY_CONF", tmp_path / "config.json")
    monkeypatch.setattr(installer, "WEB_ROOT", tmp_path / "www")
    monkeypatch.setattr(installer, "atomic_write", lambda *_args: None)

    installer.CADDYFILE.write_text("{}", encoding="utf-8")
    installer.NAIVEPROXY_CONF.write_text("{}", encoding="utf-8")
    installer._set_permissions()

    access_log = log_dir / "access.log"
    assert access_log.is_file()
    assert (str(log_dir), 1234, 2345) in chowns
    assert (str(log_dir), 0o750) in chmods
    assert (str(access_log), 1234, 2345) in chowns
    assert (str(access_log), 0o640) in chmods


def test_access_log_permissions_are_repaired_when_file_already_exists(
    monkeypatch, tmp_path
):
    from pathlib import Path

    log_dir = tmp_path / "var" / "log" / "naiveproxy"
    log_dir.mkdir(parents=True)
    access_log = log_dir / "access.log"
    access_log.write_text("old log\n", encoding="utf-8")
    access_log.chmod(0o600)

    original_path = Path

    def mapped_path(value):
        if str(value) == "/var/log/naiveproxy":
            return log_dir
        return original_path(value)

    chowns = []
    chmods = []
    monkeypatch.setattr(installer, "Path", mapped_path)
    monkeypatch.setattr(
        installer.grp,
        "getgrnam",
        lambda _name: type("Group", (), {"gr_gid": 2345})(),
    )
    monkeypatch.setattr(
        __import__("pwd"),
        "getpwnam",
        lambda _name: type("User", (), {"pw_uid": 1234})(),
    )
    monkeypatch.setattr(
        installer.os,
        "chown",
        lambda path, uid, gid: chowns.append((str(path), uid, gid)),
    )
    monkeypatch.setattr(
        installer.os,
        "chmod",
        lambda path, mode: chmods.append((str(path), mode)),
    )
    monkeypatch.setattr(installer, "CADDYFILE", tmp_path / "Caddyfile")
    monkeypatch.setattr(installer, "NAIVEPROXY_CONF", tmp_path / "config.json")
    monkeypatch.setattr(installer, "WEB_ROOT", tmp_path / "www")
    monkeypatch.setattr(installer, "atomic_write", lambda *_args: None)

    installer.CADDYFILE.write_text("{}", encoding="utf-8")
    installer.NAIVEPROXY_CONF.write_text("{}", encoding="utf-8")
    installer._set_permissions()

    assert access_log.read_text(encoding="utf-8") == "old log\n"
    assert (str(access_log), 1234, 2345) in chowns
    assert (str(access_log), 0o640) in chmods


def test_access_log_symlink_is_rejected(monkeypatch, tmp_path):
    from pathlib import Path

    import pytest

    log_dir = tmp_path / "var" / "log" / "naiveproxy"
    log_dir.mkdir(parents=True)
    target = tmp_path / "outside.log"
    target.write_text("do not touch\n", encoding="utf-8")
    (log_dir / "access.log").symlink_to(target)

    original_path = Path

    def mapped_path(value):
        if str(value) == "/var/log/naiveproxy":
            return log_dir
        return original_path(value)

    monkeypatch.setattr(installer, "Path", mapped_path)
    monkeypatch.setattr(
        installer.grp,
        "getgrnam",
        lambda _name: type("Group", (), {"gr_gid": 2345})(),
    )
    monkeypatch.setattr(
        __import__("pwd"),
        "getpwnam",
        lambda _name: type("User", (), {"pw_uid": 1234})(),
    )
    monkeypatch.setattr(installer.os, "chown", lambda *_args: None)
    monkeypatch.setattr(installer.os, "chmod", lambda *_args: None)
    monkeypatch.setattr(installer, "CADDYFILE", tmp_path / "Caddyfile")
    monkeypatch.setattr(installer, "NAIVEPROXY_CONF", tmp_path / "config.json")
    monkeypatch.setattr(installer, "WEB_ROOT", tmp_path / "www")
    monkeypatch.setattr(installer, "atomic_write", lambda *_args: None)

    installer.CADDYFILE.write_text("{}", encoding="utf-8")
    installer.NAIVEPROXY_CONF.write_text("{}", encoding="utf-8")

    with pytest.raises(RuntimeError, match="not a regular file"):
        installer._set_permissions()

    assert target.read_text(encoding="utf-8") == "do not touch\n"


def test_choose_tcp_port_probes_configured_server_address(monkeypatch):
    calls = []

    class FakeSocket:
        def __init__(self, family, kind):
            calls.append(("socket", family, kind))

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def bind(self, address):
            calls.append(("bind", address))

    monkeypatch.setattr(installer, "SERVER_IP", "198.51.100.10")
    monkeypatch.setattr(installer.socket, "socket", FakeSocket)

    assert installer.choose_tcp_port(start=20000, end=20010) == 8443
    assert calls == [
        ("socket", installer.socket.AF_INET, installer.socket.SOCK_STREAM),
        ("bind", ("198.51.100.10", 8443)),
    ]
