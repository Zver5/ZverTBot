import subprocess

from utils.service_control import get_service_invocation_id


def test_get_service_invocation_id_returns_valid_systemd_id(monkeypatch):
    monkeypatch.setattr(
        "utils.service_control.subprocess.run",
        lambda *_args, **_kwargs: subprocess.CompletedProcess(
            args=["systemctl"],
            returncode=0,
            stdout="a" * 32 + "\n",
            stderr="",
        ),
    )

    assert get_service_invocation_id("xray.service") == "a" * 32


def test_get_service_invocation_id_rejects_missing_or_malformed_id(monkeypatch):
    for output in ("", "not-an-id", "a" * 31, "g" * 32):
        monkeypatch.setattr(
            "utils.service_control.subprocess.run",
            lambda *_args, _output=output, **_kwargs: subprocess.CompletedProcess(
                args=["systemctl"],
                returncode=0,
                stdout=_output,
                stderr="",
            ),
        )
        assert get_service_invocation_id("xray.service") is None


def test_get_service_invocation_id_returns_none_on_systemctl_failure(monkeypatch):
    monkeypatch.setattr(
        "utils.service_control.subprocess.run",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            subprocess.TimeoutExpired(["systemctl"], 5)
        ),
    )

    assert get_service_invocation_id("xray.service") is None
