# Encrypted cloud backups

ZverTBot backups contain sensitive material: `.env`, Telegram credentials, SSH
keys, rclone configuration, VPN server configuration, client registries and
certificates. Uploading the tar archive to an ordinary Yandex Disk remote is
not sufficient protection.

The backup script now uploads only through an **rclone crypt** remote. It
requires all of the following:

- remote type `crypt`;
- content encryption password configured;
- standard filename encryption;
- directory-name encryption enabled.

## Configure the encrypted remote

1. Keep the existing cloud remote (for example, `yandex`) as the backing
   storage. Do not point `BACKUP_REMOTE` at it directly.
2. Run `rclone config` and create a new remote, for example
   `zvertbot-crypt`, with storage type `crypt`.
3. Set its backing path to the existing cloud remote and an optional parent
   directory, for example `yandex:ZverTBotEncrypted`. The script appends
   `BACKUP_ROOT_DIR/configs` and `BACKUP_ROOT_DIR/passport` inside this
   encrypted remote, so do not duplicate the server-specific directory here.
4. Select standard filename encryption and enable directory-name encryption.
5. Set a strong encryption password. Store the password and any optional
   second password separately from the VPS and separately from the cloud
   backup. Without the password, encrypted backups cannot be restored.
6. Set `BACKUP_REMOTE=zvertbot-crypt` in `/opt/ZverTBot/.env`. Keep
   `BACKUP_ROOT_DIR` as the logical directory used by the bot.
7. Run a backup and confirm the status reports cloud success.

The script refuses to upload through a plain remote. It still creates a
local-only archive with restrictive permissions and records that cloud upload
was skipped.

## Existing unencrypted backups

Existing objects already uploaded through a plain remote are **not encrypted
retroactively**. Keep them until a new encrypted backup has been uploaded,
downloaded and verified, and a restore test has succeeded. Only then remove
old plaintext backups manually from the original cloud remote.

The encryption password is a recovery dependency. Keep a tested copy in a
separate secure location and include it in the server recovery runbook.
