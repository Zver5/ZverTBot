#!/bin/bash
# Backup script for ZverTBot VPS
# Version: 2.2
#
# Назначение:
# - создаёт полный конфигурационный backup VPS;
# - сохраняет конфигурацию ZverTBot, Xray, SSH, rclone и firewall;
# - сохраняет реальные конфигурационные файлы AmneziaWG;
# - сохраняет systemd-сервисы и timers ZverTBot;
# - загружает архив и passport-файлы в облачный remote;
# - поддерживает локальную и облачную retention-политику;
# - записывает результат в hass/backup/rclone_backup_status.json.
#
# Мониторинг VPS в backup не реализуется.
# Состояние VPS отслеживает отдельный zvertbot-vps-monitor.service.
#
# Восстановление:
# tar -xzf backup.tar.gz -C /

set -e
set -o pipefail

# Archives contain credentials and private keys. Never create them world-readable.
umask 077

# ============================================================
# CONFIG
# ============================================================

BACKUP_VERSION="2.2"

# ZverTBot installation directory
INSTALL_DIR="$(cd "$(dirname "$0")/.." && pwd)"

# Load project environment.
if [ -f "${INSTALL_DIR}/.env" ]; then
    set -a
    # shellcheck disable=SC1091
    source "${INSTALL_DIR}/.env"
    set +a
fi


PASSPORT_DIR="${PASSPORT_DIR:-/root/passport}"

BACKUP_DIR="${CONFIG_BACKUPS_DIR:-/root/config-backups}"

DATE=$(TZ='Europe/Moscow' date +%Y-%m-%d_%H-%M-%S)

BACKUP_NAME="vps-backup-${DATE}.tar.gz"
BACKUP_START_TIME=$(date +%s)

# Backup configuration is loaded from the project .env.
BACKUP_REMOTE="${BACKUP_REMOTE:-}"
BACKUP_ROOT_DIR="${BACKUP_ROOT_DIR:-}"
XRAY_CONFIG="${XRAY_CONF:-/usr/local/etc/xray/config.json}"
AWG_CONFIG="${AWG_CONF:-/etc/amnezia/amneziawg/awg0.conf}"
NAIVEPROXY_CONFIG="${NAIVEPROXY_CONF:-/etc/naiveproxy/config.json}"
SSH_HOME="${SSH_HOME:-/root}"

STATUS_FILE="${INSTALL_DIR}/hass/backup/rclone_backup_status.json"

STATUS_WRITTEN=0
LOCAL_BACKUP_READY=0

log_info() {
    printf "[INFO] %s\n" "$*"
}

log_warn() {
    printf "[WARN] %s\n" "$*" >&2
}

log_error() {
    printf "[ERROR] %s\n" "$*" >&2
}

write_failed_status() {
    local rc="${1:-1}"
    local error="${2:-Backup script failed}"
    local size_mb=""
    local size_bytes=""
    local tmp_file="${STATUS_FILE}.tmp.$$"

    size_bytes="$(stat -c%s "${BACKUP_DIR}/${BACKUP_NAME}" 2>/dev/null || echo 0)"
    size_mb="$(awk "BEGIN {printf \"%.2f\", ${size_bytes:-0}/1048576}")"
    local local_status="failed"
    local cloud_status="not_applicable"
    local attempt_time
    local last_successful_backup=""
    local last_successful_cloud_backup=""

    attempt_time="$(TZ='Europe/Moscow' date -Iseconds)"

    if [ -f "${STATUS_FILE}" ] && command -v jq >/dev/null 2>&1; then
        last_successful_backup="$(jq -r '.last_successful_backup // (if (.local_status == "success" or .status == "success" or .status == "local_only") then (.last_backup // empty) else empty end)' "${STATUS_FILE}" 2>/dev/null || true)"
        last_successful_cloud_backup="$(jq -r '.last_successful_cloud_backup // (if (.cloud_status == "success" or .status == "success") then (.last_cloud_backup // .last_backup // empty) else empty end)' "${STATUS_FILE}" 2>/dev/null || true)"
    fi

    if [ "${LOCAL_BACKUP_READY}" -eq 1 ]; then
        local_status="success"
        cloud_status="failed"
        last_successful_backup="${attempt_time}"
    fi

    if ! command -v jq >/dev/null 2>&1; then
        log_error "backup.status.jq_missing"
        return 1
    fi
    if ! mkdir -p "$(dirname "${STATUS_FILE}")" 2>/dev/null; then
        log_error "backup.status.directory_create_failed"
        return 1
    fi

    if ! jq -n \
        --arg last_backup "${attempt_time}" \
        --arg last_successful_backup "${last_successful_backup}" \
        --arg last_successful_cloud_backup "${last_successful_cloud_backup}" \
        --arg status "failed" \
        --arg local_status "${local_status}" \
        --arg cloud_status "${cloud_status}" \
        --arg size_mb "${size_mb}" \
        --argjson size_bytes "${size_bytes:-0}" \
        --arg file_name "${BACKUP_NAME}" \
        --arg remote "${BACKUP_REMOTE}:${BACKUP_ROOT_DIR}" \
        --arg error "${error}" \
        --argjson code "${rc}" \
        '{last_backup:$last_backup,status:$status,local_status:$local_status,cloud_status:$cloud_status,size_mb:$size_mb,size_bytes:$size_bytes,file_name:$file_name,remote:$remote,error:$error,code:$code} + (if $last_successful_backup != "" then {last_successful_backup:$last_successful_backup} else {} end) + (if $last_successful_cloud_backup != "" then {last_successful_cloud_backup:$last_successful_cloud_backup} else {} end)' \
        > "${tmp_file}"; then
        rm -f -- "${tmp_file}"
        log_error "backup.status.write_failed"
        return 1
    fi

    if ! jq -e . "${tmp_file}" >/dev/null 2>&1 ||
       ! mv -f -- "${tmp_file}" "${STATUS_FILE}"; then
        rm -f -- "${tmp_file}"
        log_error "backup.status.write_failed"
        return 1
    fi

    STATUS_WRITTEN=1
}

write_local_only_status() {
    local remote="${1:-}"
    local error="${2:-Backup remote is not configured}"
    local size_mb=""
    local size_bytes=""
    local tmp_file="${STATUS_FILE}.tmp.$$"

    size_bytes="$(stat -c%s "${BACKUP_DIR}/${BACKUP_NAME}" 2>/dev/null || echo 0)"
    size_mb="$(awk "BEGIN {printf \"%.2f\", ${size_bytes:-0}/1048576}")"

    if ! command -v jq >/dev/null 2>&1; then
        log_error "backup.status.jq_missing"
        return 1
    fi
    if ! mkdir -p "$(dirname "${STATUS_FILE}")" 2>/dev/null; then
        log_error "backup.status.directory_create_failed"
        return 1
    fi

    if ! jq -n \
        --arg status "local_only" \
        --arg local_status "success" \
        --arg cloud_status "not_configured" \
        --arg last_backup "$(TZ='Europe/Moscow' date -Iseconds)" \
        --arg last_successful_backup "$(TZ='Europe/Moscow' date -Iseconds)" \
        --arg file_name "${BACKUP_NAME}" \
        --arg size_mb "${size_mb}" \
        --argjson size_bytes "${size_bytes:-0}" \
        --arg remote "${remote}" \
        --arg error "${error}" \
        '{status:$status,local_status:$local_status,cloud_status:$cloud_status,last_backup:$last_backup,last_successful_backup:$last_successful_backup,file_name:$file_name,size_mb:$size_mb,size_bytes:$size_bytes,remote:$remote,error:$error}' \
        > "${tmp_file}"; then
        rm -f -- "${tmp_file}"
        log_error "backup.status.write_failed"
        return 1
    fi

    if ! jq -e . "${tmp_file}" >/dev/null 2>&1 ||
       ! mv -f -- "${tmp_file}" "${STATUS_FILE}"; then
        rm -f -- "${tmp_file}"
        log_error "backup.status.write_failed"
        return 1
    fi

    STATUS_WRITTEN=1
}

write_success_status() {
    local tmp_file="${STATUS_FILE}.tmp.$$"

    if ! command -v jq >/dev/null 2>&1; then
        log_error "backup.status.jq_missing"
        return 1
    fi
    if ! mkdir -p "$(dirname "${STATUS_FILE}")" 2>/dev/null; then
        log_error "backup.status.directory_create_failed"
        return 1
    fi

    if ! jq -n \
        --arg last_backup "$(TZ='Europe/Moscow' date -Iseconds)" \
        --arg status "success" \
        --arg local_status "success" \
        --arg cloud_status "success" \
        --arg last_cloud_backup "$(TZ='Europe/Moscow' date -Iseconds)" \
        --arg last_successful_backup "$(TZ='Europe/Moscow' date -Iseconds)" \
        --arg last_successful_cloud_backup "$(TZ='Europe/Moscow' date -Iseconds)" \
        --argjson size_mb "${SIZE_MB}" \
        --argjson size_bytes "${SIZE_BYTES}" \
        --argjson duration_sec "${BACKUP_DURATION_SEC}" \
        --arg next_run "${NEXT_RUN}" \
        --arg file_name "${BACKUP_NAME}" \
        --arg remote "${BACKUP_REMOTE}:${BACKUP_ROOT_DIR}/configs/" \
        '{last_backup:$last_backup,last_cloud_backup:$last_cloud_backup,last_successful_backup:$last_successful_backup,last_successful_cloud_backup:$last_successful_cloud_backup,status:$status,local_status:$local_status,cloud_status:$cloud_status,size_mb:$size_mb,size_bytes:$size_bytes,duration_sec:$duration_sec,next_run:$next_run,file_name:$file_name,remote:$remote}' \
        > "${tmp_file}"; then
        rm -f -- "${tmp_file}"
        log_error "backup.status.write_failed"
        return 1
    fi

    if ! jq -e . "${tmp_file}" >/dev/null 2>&1 ||
       ! mv -f -- "${tmp_file}" "${STATUS_FILE}"; then
        rm -f -- "${tmp_file}"
        log_error "backup.status.write_failed"
        return 1
    fi

    STATUS_WRITTEN=1
}

handle_unexpected_error() {
    local rc=$?

    if [ "${STATUS_WRITTEN}" -eq 0 ]; then
        write_failed_status "${rc}" "Unexpected backup script failure"
    fi

    exit "${rc}"
}

set -E
trap 'handle_unexpected_error' ERR

mkdir -p "${BACKUP_DIR}"
chmod 700 "${BACKUP_DIR}"

TEMP_DIR=$(mktemp -d)
chmod 700 "${TEMP_DIR}"

trap "rm -rf ${TEMP_DIR}" EXIT


log_info "backup.started | version=${BACKUP_VERSION} | file=${BACKUP_NAME}"


cd /


# ============================================================
# 🔴 CRITICAL SYSTEM FILES
# ============================================================

log_info "backup.section.started | section=critical"


# Xray — use the same path as the running application.
if [ -e "${XRAY_CONFIG}" ]; then
    if ! cp --parents "${XRAY_CONFIG}" "${TEMP_DIR}/"; then
        log_error "backup.xray.copy_failed | path=${XRAY_CONFIG}"
        exit 1
    fi
fi

# Hysteria 2 config and the short-lived Let's Encrypt IP certificate lineage.
for HYSTERIA_PATH in \
    /etc/hysteria \
    /etc/letsencrypt/accounts \
    /etc/letsencrypt/archive/hysteria-ip \
    /etc/letsencrypt/live/hysteria-ip \
    /etc/letsencrypt/renewal/hysteria-ip.conf
do
    if [ -e "${HYSTERIA_PATH}" ]; then
        if ! cp -a --parents "${HYSTERIA_PATH}" "${TEMP_DIR}/"; then
            log_error "backup.hysteria.copy_failed | path=${HYSTERIA_PATH}"
            exit 1
        fi
    fi
done


# Telegram bot PROJECT — backup migration-critical state/config files.

if [ -d "${INSTALL_DIR}" ]; then

    # .env is mandatory: it contains credentials and runtime configuration.
    if [ ! -f "${INSTALL_DIR}/.env" ]; then
        log_error "backup.project.env_missing | path=${INSTALL_DIR}/.env"
        exit 1
    fi

    ZVERTBOT_BACKUP_FILES=(
        .env
        scripts/backup-to-yandex.sh
        scripts/hysteria-cert-deploy.sh
        data/awg_users.json
        data/bot_history.json
        data/bot_stats.json
        data/client_bindings.json
        data/pending_bindings.json
        data/tickets.json
        data/vps_monitor_notifications.json
        data/vps_monitor_state.json
        data/vps_monitor_incidents.json
        data/vpn_cascade_registry.json
        data/vpn_cascade_credentials.json
        data/vpn_cascade_connection_status.json
        data/vpn_cascade_recovery.json
        data/client_delete_journal.json
        data/client_rename_journal.json
        data/xray_routing_rules.json
        data/naiveproxy_traffic_state.json
        data/ru_geo.conf
        hass/geo/geoip.json
        hass/traffic/usage.json
        hass/traffic/archive.json
    )

    for RELATIVE_FILE in "${ZVERTBOT_BACKUP_FILES[@]}"; do
        SOURCE_FILE="${INSTALL_DIR}/${RELATIVE_FILE}"

        if [ -f "${SOURCE_FILE}" ]; then
            if ! cp -p --parents "${SOURCE_FILE}" "${TEMP_DIR}/"; then
                log_error "backup.project.file_copy_failed | path=${SOURCE_FILE}"
                exit 1
            fi
        else
            log_warn "backup.project.file_missing | path=${SOURCE_FILE}"
        fi
    done

else
    log_error "backup.project.missing | path=${INSTALL_DIR}"
    exit 1
fi


# NaiveProxy config contains user credentials and its generated Caddyfile.
if [ -d /etc/naiveproxy ]; then
    if ! cp -a --parents /etc/naiveproxy "${TEMP_DIR}/"; then
        log_error "backup.naiveproxy.copy_failed | path=/etc/naiveproxy"
        exit 1
    fi
fi
case "${NAIVEPROXY_CONFIG}" in
    /etc/naiveproxy/*) ;;
    *)
        if [ -e "${NAIVEPROXY_CONFIG}" ]; then
            if ! cp --parents "${NAIVEPROXY_CONFIG}" "${TEMP_DIR}/"; then
                log_error "backup.naiveproxy.config_copy_failed | path=${NAIVEPROXY_CONFIG}"
                exit 1
            fi
        fi
        ;;
esac

# SSH — back up the configured home, matching config.paths.SSH_HOME.
SSH_DIR="${SSH_HOME%/}/.ssh"
if [ -d "${SSH_DIR}" ]; then
    if ! cp -a --parents "${SSH_DIR}" "${TEMP_DIR}/"; then
        log_error "backup.ssh.copy_failed | path=${SSH_DIR}"
        exit 1
    fi
fi



# rclone token

if [ -d /root/.config/rclone ]; then

    cp -r --parents \
    /root/.config/rclone \
    "${TEMP_DIR}/"

fi



# firewall

if [ -d /etc/iptables ]; then

    cp -r --parents \
    /etc/iptables \
    "${TEMP_DIR}/"

fi



# sysctl

if [ -e /etc/sysctl.conf ]; then

    cp --parents \
    /etc/sysctl.conf \
    "${TEMP_DIR}/"

fi


# Fail2ban — сохраняем фактическую конфигурацию целиком.

if [ -d /etc/fail2ban ]; then
    if ! cp -a --parents /etc/fail2ban "${TEMP_DIR}/"; then
        log_error "backup.fail2ban.copy_failed | path=/etc/fail2ban"
        write_failed_status 1 "Failed to copy Fail2ban configuration" || true
        exit 1
    fi

    FAIL2BAN_FILE_COUNT=$(find /etc/fail2ban -type f | wc -l)
    log_info "backup.fail2ban.completed | files=${FAIL2BAN_FILE_COUNT}"
else
    log_warn "backup.fail2ban.not_installed | skipped"
fi


# НОВОЕ v2.0: бэкап /etc/amnezia/amneziawg/ (реальные файлы, не симлинки)
if [ -d /etc/amnezia/amneziawg ]; then

    # Сначала сохраняем список файлов, затем проверяем каждое копирование.
    AWG_FILES_LIST="${TEMP_DIR}/awg-files.list"
    if ! find /etc/amnezia/amneziawg -type f -print0 > "${AWG_FILES_LIST}" 2>/dev/null; then
        log_error "backup.awg.find_failed"
        write_failed_status 1 "Failed to list AmneziaWG configuration files" || true
        exit 1
    fi

    while IFS= read -r -d '' FILE; do
        if ! cp --parents "$FILE" "${TEMP_DIR}/"; then
            log_error "backup.awg.copy_failed | path=${FILE}"
            write_failed_status 1 "Failed to copy AmneziaWG configuration" || true
            exit 1
        fi
    done < "${AWG_FILES_LIST}"

fi

# Also preserve a non-default AWG_CONF configured outside the native directory.
case "${AWG_CONFIG}" in
    /etc/amnezia/amneziawg/*) ;;
    *)
        if [ -f "${AWG_CONFIG}" ]; then
            if ! cp --parents "${AWG_CONFIG}" "${TEMP_DIR}/"; then
                log_error "backup.awg.custom_config_copy_failed | path=${AWG_CONFIG}"
                write_failed_status 1 "Failed to copy custom AWG configuration" || true
                exit 1
            fi
        fi
        ;;
esac


log_info "backup.section.completed | section=critical"



# ============================================================
# 🟡 SERVICES
# ============================================================

log_info "backup.section.started | section=services"





# systemd services

for SERVICE in \
zvertbot.service \
zvertbot-vps-monitor.service \
stats-http.service \
vps-stats.service \
xray-traffic.service \
geoip-collect.service \
hysteria-server.service \
zvertbot-hysteria-cert-renew.service \
zvertbot-backup.service

do

if [ -e "/etc/systemd/system/${SERVICE}" ]; then

cp --parents \
"/etc/systemd/system/${SERVICE}" \
"${TEMP_DIR}/"

fi

done



# systemd overrides

for DIR in \
/etc/systemd/system/xray.service.d

do

if [ -d "${DIR}" ]; then

cp -r --parents \
"${DIR}" \
"${TEMP_DIR}/"

fi

done


log_info "backup.section.completed | section=services"

# systemd timers
for TIMER in \
vps-stats.timer \
xray-traffic.timer \
geoip-collect.timer \
zvertbot-hysteria-cert-renew.timer \
zvertbot-backup.timer
do
    if [ -e "/etc/systemd/system/${TIMER}" ]; then
        cp --parents \
        "/etc/systemd/system/${TIMER}" \
        "${TEMP_DIR}/"
    fi
done

log_info "backup.section.completed | section=timers"
# ============================================================
# 🟢 ADDITIONAL FILES
# ============================================================

log_info "backup.section.started | section=additional"



# passport

if [ -d "${PASSPORT_DIR}" ]; then

cp -r --parents \
"${PASSPORT_DIR}" \
"${TEMP_DIR}/"

fi





# system configs

for FILE in \
/etc/fstab \
/etc/logrotate.d/rsyslog \
/etc/apt/apt.conf.d/50unattended-upgrades \
/etc/systemd/journald.conf \
/etc/sysctl.d/99-zvertbot-network.conf \
/etc/sysctl.d/99-zvertbot-swap.conf

do

if [ -e "${FILE}" ]; then

cp --parents \
"${FILE}" \
"${TEMP_DIR}/"

fi

done



log_info "backup.section.completed | section=additional"



# ============================================================
# CREATE ARCHIVE
# ============================================================

log_info "backup.archive.create_started | file=${BACKUP_NAME}"


if ! tar \
--dereference \
--exclude="__pycache__" \
--exclude="*.pyc" \
--exclude="*.backup" \
--exclude=".venv" \
--exclude=".git" \
--exclude=".pytest_cache" \
--exclude=".ruff_cache" \
--exclude="data/geoip/*.mmdb" \
--exclude="deploy/output/*.tar.gz" \
--exclude=".backup_before_cleanup" \
--exclude="*.bak" \
--exclude="*.log" \
--exclude="*.tmp" \
-czf \
"${BACKUP_DIR}/${BACKUP_NAME}" \
-C "${TEMP_DIR}" .; then
    log_error "backup.archive.create_failed | file=${BACKUP_NAME}"

    if ! write_failed_status 1 "Failed to create backup archive"; then
        log_error "backup.status.write_failed"
    fi

    exit 1
fi


chmod 600 "${BACKUP_DIR}/${BACKUP_NAME}"

log_info "backup.archive.created | file=${BACKUP_NAME}"

log_info "backup.archive.verify_started | file=${BACKUP_NAME}"
if tar -tzf "${BACKUP_DIR}/${BACKUP_NAME}" >/dev/null 2>&1; then
    log_info "backup.archive.verified | file=${BACKUP_NAME}"
    LOCAL_BACKUP_READY=1
else
    log_error "backup.archive.verify_failed | file=${BACKUP_NAME}"

    if ! write_failed_status 1 "Backup archive is corrupted"; then
        log_error "backup.status.write_failed"
    fi

    exit 1
fi

ls -lh \
"${BACKUP_DIR}/${BACKUP_NAME}"



# ============================================================
# CHECK RCLONE CONFIGURATION
# ============================================================

if [ -z "${BACKUP_REMOTE}" ] || [ -z "${BACKUP_ROOT_DIR}" ]; then
    log_warn "backup.remote.not_configured"
    log_info "backup.local_only | file=${BACKUP_NAME}"


    if ! write_local_only_status "" "Backup remote is not configured"; then
        log_error "backup.status.write_failed"
    fi

    exit 2
fi

RCLONE_REMOTES_FILE="${TEMP_DIR}/rclone-remotes.txt"

if ! rclone listremotes > "${RCLONE_REMOTES_FILE}" 2>/dev/null; then
    log_error "backup.remote.list_failed | remote=${BACKUP_REMOTE}"

    if ! write_failed_status 1 "Failed to list rclone remotes"; then
        log_error "backup.status.write_failed"
    fi

    exit 1
fi

if ! grep -Fxq "${BACKUP_REMOTE}:" "${RCLONE_REMOTES_FILE}"; then
    log_warn "backup.remote.not_found | remote=${BACKUP_REMOTE}"
    log_info "backup.local_only | file=${BACKUP_NAME}"

    if ! write_local_only_status "${BACKUP_REMOTE}" "Configured rclone remote is missing"; then
        log_error "backup.status.write_failed"
    fi

    exit 2
fi

# The selected rclone remote may be a regular provider remote (for example,
# Yandex Disk). Upload is intentionally unencrypted; access control is managed
# by the cloud account and its sharing settings.

# ============================================================
# UPLOAD BACKUP
# ============================================================

log_info "backup.remote.upload_started | remote=${BACKUP_REMOTE} | file=${BACKUP_NAME}"

RCLONE_UPLOAD_LOG="${TEMP_DIR}/rclone-upload.log"

if rclone copy \
"${BACKUP_DIR}/${BACKUP_NAME}" \
"${BACKUP_REMOTE}:${BACKUP_ROOT_DIR}/configs/" \
--stats=1s \
--use-json-log \
--stats-log-level=INFO \
-vv 2> >(tee "${RCLONE_UPLOAD_LOG}" >&2); then
    :
else
    upload_rc=$?
    log_error "backup.remote.upload_failed | remote=${BACKUP_REMOTE} | file=${BACKUP_NAME} | code=${upload_rc}"

    error_detail="$(jq -r 'select((.level // "") == "error" or (.level // "") == "fatal") | .msg // empty' \
        "${RCLONE_UPLOAD_LOG}" 2>/dev/null | tail -n 3 | paste -sd '; ' -)"

    if [ -z "${error_detail}" ]; then
        error_detail="$(tail -n 8 "${RCLONE_UPLOAD_LOG}" 2>/dev/null | paste -sd ' ' - | cut -c1-700)"
    fi

    if [ -z "${error_detail}" ]; then
        error_detail="rclone завершился с ошибкой, код ${upload_rc}"
    fi

    if ! write_failed_status "${upload_rc}" "Не удалось загрузить бэкап в облако (${BACKUP_REMOTE}:${BACKUP_ROOT_DIR}/configs/). Причина: ${error_detail}"; then
        log_error "backup.status.write_failed"
    fi

    exit "${upload_rc}"
fi

log_info "backup.remote.uploaded | remote=${BACKUP_REMOTE} | file=${BACKUP_NAME}"

log_info "backup.remote.verify_started | remote=${BACKUP_REMOTE} | file=${BACKUP_NAME}"
REMOTE_UPLOAD_LIST="${TEMP_DIR}/uploaded-backups.txt"

if ! rclone lsf "${BACKUP_REMOTE}:${BACKUP_ROOT_DIR}/configs/" --files-only > "${REMOTE_UPLOAD_LIST}"; then
    log_error "backup.remote.verify_failed | file=${BACKUP_NAME}"

    if ! write_failed_status 1 "Failed to verify uploaded archive"; then
        log_error "backup.status.write_failed"
    fi

    exit 1
fi

if grep -Fxq "${BACKUP_NAME}" "${REMOTE_UPLOAD_LIST}"; then
    log_info "backup.remote.verified | file=${BACKUP_NAME}"
else
    log_error "backup.remote.archive_not_found | remote=${BACKUP_REMOTE} | file=${BACKUP_NAME}"

    if ! write_failed_status 1 "Uploaded archive was not found on remote"; then
        log_error "backup.status.write_failed"
    fi

    exit 1
fi

# Проверяем содержимое архива на удалённой стороне, а не только имя.
log_info "backup.remote.check_started | file=${BACKUP_NAME}"
if ! rclone check \
    "${BACKUP_DIR}" \
    "${BACKUP_REMOTE}:${BACKUP_ROOT_DIR}/configs/" \
    --one-way \
    --include "${BACKUP_NAME}"; then
    log_error "backup.remote.check_failed | file=${BACKUP_NAME}"
    write_failed_status 1 "Uploaded backup integrity check failed" || true
    exit 1
fi
log_info "backup.remote.check_passed | file=${BACKUP_NAME}"

# ============================================================
# PASSPORTS
# ============================================================

if [ -d "${PASSPORT_DIR}" ]; then

if ! rclone copy \
"${PASSPORT_DIR}/" \
"${BACKUP_REMOTE}:${BACKUP_ROOT_DIR}/passport/" \
--progress; then
    log_error "backup.passport.upload_failed | remote=${BACKUP_REMOTE}"

    if ! write_failed_status 1 "Failed to upload passports to remote"; then
        log_error "backup.status.write_failed"
    fi

    exit 1
fi

fi



# ============================================================
# CLEAN CLOUD
# ============================================================

log_info "backup.cloud_retention.started"


REMOTE_BACKUPS_FILE="${TEMP_DIR}/remote-backups.txt"

if ! rclone lsf \
"${BACKUP_REMOTE}:${BACKUP_ROOT_DIR}/configs/" \
--files-only > "${REMOTE_BACKUPS_FILE}" 2>/dev/null; then
    log_error "backup.remote_retention.list_failed | remote=${BACKUP_REMOTE}"

    if ! write_failed_status 1 "Failed to list remote backups"; then
        log_error "backup.status.write_failed"
    fi

    exit 1
fi

REMOTE_BACKUPS_TO_DELETE=()

while IFS= read -r FILE; do
    [ -n "${FILE}" ] || continue
    [ "${FILE}" = "${BACKUP_NAME}" ] && continue

    REMOTE_BACKUPS_TO_DELETE+=("${FILE}")
done < <(
    awk '/^vps-backup-.*\.tar.gz$/ {print}' "${REMOTE_BACKUPS_FILE}" | sort -r
)

if [ "${#REMOTE_BACKUPS_TO_DELETE[@]}" -gt 9 ]; then
    REMOTE_BACKUPS_TO_DELETE=(
        "${REMOTE_BACKUPS_TO_DELETE[@]:9}"
    )
fi

for FILE in "${REMOTE_BACKUPS_TO_DELETE[@]}"; do
    if ! rclone delete \
    "${BACKUP_REMOTE}:${BACKUP_ROOT_DIR}/configs/${FILE}" \
    2>/dev/null; then
        log_warn "backup.remote_retention.delete_failed | file=${FILE}"
    fi
done


# ============================================================
# CLEAN LOCAL
# ============================================================

log_info "backup.local_retention.started"


cd "${BACKUP_DIR}"


BACKUP_FILES=()
while IFS= read -r FILE; do
    BACKUP_FILES+=("${FILE}")
done < <(
    find "${BACKUP_DIR}" \
        -maxdepth 1 \
        -type f \
        -name 'vps-backup-*.tar.gz' \
        -printf '%T@ %p\n' \
        2>/dev/null | sort -nr
)

if [ "${#BACKUP_FILES[@]}" -gt 5 ]; then
    for ((i=5; i<${#BACKUP_FILES[@]}; i++)); do
        FILE="${BACKUP_FILES[$i]#* }"

        if [ "${FILE}" = "${BACKUP_DIR}/${BACKUP_NAME}" ]; then
            continue
        fi

        rm -f -- "${FILE}"
    done
fi





# ============================================================
# STATUS JSON
# ============================================================


SIZE_BYTES=$(stat -c%s "${BACKUP_DIR}/${BACKUP_NAME}" 2>/dev/null || echo 0)

SIZE_MB=$(awk "BEGIN {printf \"%.2f\", ${SIZE_BYTES}/1048576}")

BACKUP_DURATION_SEC=$(( $(date +%s) - BACKUP_START_TIME ))

NEXT_RUN=$(TZ='Europe/Moscow' date -d "+8 hours" -Iseconds)



if ! write_success_status; then
    log_error "backup.status.write_failed"
    exit 1
fi



log_info "backup.completed | file=${BACKUP_NAME} | size_mb=${SIZE_MB} | remote=${BACKUP_REMOTE}:${BACKUP_ROOT_DIR}/configs/"
log_info "backup.restore | command=tar -xzf ${BACKUP_NAME} -C /"
