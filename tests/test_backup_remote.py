import pytest

from utils.backup_remote import validate_rclone_crypt_config


def test_accepts_fully_encrypted_rclone_crypt_remote():
    config = """
[zvertbot-crypt]
type = crypt
remote = yandex:VPS_203.0.113.10
filename_encryption = standard
directory_name_encryption = true
password = obscured-secret
"""
    assert (
        validate_rclone_crypt_config(config, "zvertbot-crypt")
        == "yandex:VPS_203.0.113.10"
    )


@pytest.mark.parametrize(
    ("config", "message"),
    [
        (
            "[secure]\ntype = yandex\ntoken = token\n",
            "type must be crypt",
        ),
        (
            "[secure]\ntype = crypt\nremote = yandex:backup\n",
            "password is missing",
        ),
        (
            "[secure]\ntype = crypt\nremote = yandex:backup\n"
            "password = secret\nfilename_encryption = off\n",
            "filename encryption must be standard",
        ),
        (
            "[secure]\ntype = crypt\nremote = yandex:backup\n"
            "password = secret\ndirectory_name_encryption = false\n",
            "directory name encryption must be enabled",
        ),
        (
            "[secure]\ntype = crypt\nremote = \npassword = secret\n",
            "backing path is empty",
        ),
    ],
)
def test_rejects_unsafe_rclone_remote_configs(config, message):
    with pytest.raises(ValueError, match=message):
        validate_rclone_crypt_config(config, "secure")


def test_rejects_invalid_rclone_config():
    with pytest.raises(ValueError, match="configuration is invalid"):
        validate_rclone_crypt_config("[broken", "secure")


def test_rejects_missing_remote_section():
    with pytest.raises(ValueError, match="section was not found"):
        validate_rclone_crypt_config("[other]\ntype = crypt\n", "secure")
