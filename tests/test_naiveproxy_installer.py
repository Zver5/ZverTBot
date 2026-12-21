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
    check_port.assert_called_once_with()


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

