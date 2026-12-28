"""Validation helpers for encrypted rclone backup destinations."""

import configparser


def validate_rclone_crypt_config(config_text: str, remote_name: str) -> str:
    """Return the encrypted remote's backing path or reject unsafe config."""
    if not remote_name or not remote_name.strip():
        raise ValueError("remote name is empty")

    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read_string(config_text)
    except configparser.Error as error:
        raise ValueError("rclone remote configuration is invalid") from error

    if not parser.has_section(remote_name):
        raise ValueError("configured remote section was not found")

    remote = parser[remote_name]
    if remote.get("type", "").strip().lower() != "crypt":
        raise ValueError("remote type must be crypt")

    backing_path = remote.get("remote", "").strip()
    if not backing_path:
        raise ValueError("crypt remote backing path is empty")
    backing_name = backing_path.split(":", 1)[0]
    if backing_name == remote_name:
        raise ValueError("crypt remote cannot point to itself")

    filename_encryption = remote.get("filename_encryption", "standard").strip().lower()
    if filename_encryption != "standard":
        raise ValueError("filename encryption must be standard")

    directory_encryption = remote.get("directory_name_encryption", "true")
    if directory_encryption.strip().lower() not in {"true", "1", "yes"}:
        raise ValueError("directory name encryption must be enabled")

    if not remote.get("password", "").strip():
        raise ValueError("crypt password is missing")

    return backing_path
