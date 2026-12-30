from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

INSTALL = (ROOT / "deploy" / "botinstaller" / "install.sh").read_text()


def test_install_script_installs_core_directory():
    assert "systemd/core" in INSTALL
    assert "*.service" in INSTALL
    assert "*.timer" in INSTALL


def test_vps_stats_timer_runs_after_boot():
    timer = ROOT / "deploy" / "botinstaller" / "systemd" / "core" / "vps-stats.timer"
    text = timer.read_text()

    assert "OnBootSec=3min" in text
    assert "OnUnitActiveSec=3min" in text
    assert "Persistent=true" in text


def test_install_script_installs_optional_directory():
    assert "systemd/optional" in INSTALL
    assert "OPTIONAL_DIR" in INSTALL


def test_core_services_are_started():
    required = [
        "zvertbot.service",
        "stats-http.service",
        "vps-stats.service",
        "vps-stats.timer",
        "geoip-collect.timer",
        "zvertbot-vps-monitor.service",
    ]

    missing = [x for x in required if x not in INSTALL]

    assert not missing, f"Core services missing from startup list: {missing}"


def test_optional_services_are_started():
    required = [
        "xray-traffic.timer",
        "zvertbot-backup.timer",
    ]

    missing = [x for x in required if x not in INSTALL]

    assert not missing, f"Optional services missing from startup list: {missing}"


def test_traffic_collector_is_enabled_for_xray_or_awg():
    start = INSTALL.index("    OPTIONAL_DIR=")
    end = INSTALL.index('    ok "Systemd services installed"', start)
    optional_block = INSTALL[start:end]

    assert (
        'if [[ "$name" == xray-traffic.* && "$INSTALL_XRAY" != true '
        '&& "$INSTALL_AWG" != true '
        '&& "$INSTALL_HYSTERIA" != true '
        '&& "$INSTALL_NAIVEPROXY" != true ]]; then'
        in optional_block
    )
    assert (
        'if [ "$INSTALL_XRAY" = true ] || [ "$INSTALL_AWG" = true ] '
        '|| [ "$INSTALL_HYSTERIA" = true ] '
        '|| [ "$INSTALL_NAIVEPROXY" = true ]; then' in optional_block
    )
    assert (
        'OPTIONAL_SERVICES="xray-traffic.timer\n${OPTIONAL_SERVICES}"' in optional_block
    )

    xray_start = INSTALL.index(
        '    if [ "$INSTALL_XRAY" = true ]; then',
        INSTALL.index("OPTIONAL COMPONENTS"),
    )
    awg_start = INSTALL.index(
        '    if [ "$INSTALL_AWG" = true ]; then',
        xray_start,
    )
    verification = INSTALL[xray_start:awg_start]

    assert 'verify_pass "xray-traffic.timer" "enabled"' in verification
    assert 'verify_fail "xray-traffic.timer" "disabled"' in verification
    assert (
        'if [ "$INSTALL_XRAY" = true ] || [ "$INSTALL_AWG" = true ] '
        '|| [ "$INSTALL_HYSTERIA" = true ] '
        '|| [ "$INSTALL_NAIVEPROXY" = true ]; then' in verification
    )


def test_every_timer_has_matching_service():
    folders = [
        ROOT / "deploy" / "botinstaller" / "systemd" / "core",
        ROOT / "deploy" / "botinstaller" / "systemd" / "optional",
    ]

    missing = []

    for folder in folders:
        for timer in folder.glob("*.timer"):
            service = folder / (timer.stem + ".service")

            if not service.exists():
                missing.append(str(service.relative_to(ROOT)))

    assert not missing, f"Timers without service files: {missing}"


def test_install_script_does_not_silently_ignore_systemd_failures():
    start = INSTALL.index("create_service()")
    end = INSTALL.index("\n}\n", start) + 2
    create_service = INSTALL[start:end]

    assert 'systemctl enable "$service"' in create_service
    assert 'systemctl restart "$service"' in create_service
    # Diagnostic commands are best-effort; service management itself must fail loudly.
    assert not any(
        "systemctl enable" in line and "|| true" in line
        for line in create_service.splitlines()
    )
    assert not any(
        "systemctl restart" in line and "|| true" in line
        for line in create_service.splitlines()
    )


def test_install_script_protects_existing_env_file():
    start = INSTALL.index("create_env()")
    end = INSTALL.index("\n}\n", start) + 2
    create_env = INSTALL[start:end]

    assert 'ENV_FILE="${INSTALL_DIR}/.env"' in create_env
    assert 'if [ -f "$ENV_FILE" ]; then' in create_env
    assert 'chmod 600 "$ENV_FILE"' in create_env


def test_install_script_reports_sysctl_apply_failure():
    start = INSTALL.index("enable_ip_forwarding()")
    end = INSTALL.index("\n}\n", start) + 2
    enable_ip_forwarding = INSTALL[start:end]

    assert "if ! sysctl -p >/dev/null 2>&1; then" in enable_ip_forwarding
    assert 'warn "Failed to apply sysctl configuration"' in enable_ip_forwarding
    assert "|| true" not in enable_ip_forwarding


def test_xray_dynamic_port_is_assigned_only_to_new_installer_config():
    start = INSTALL.index("install_xray()")
    end = INSTALL.index("\n}\n", start) + 3
    function = INSTALL[start:end]

    assert "XRAY_CONFIG_CREATED=false" in function
    assert function.count("XRAY_CONFIG_CREATED=true") == 2
    assert 'if [ "$XRAY_CONFIG_CREATED" = true ]; then' in function
    assert 'sock.bind(("0.0.0.0", 0))' in function
    assert "os.replace(temporary, path)" in function
    assert "Xray Reality port selected:" in function


def test_xray_access_log_permissions_are_managed_by_installer():
    start = INSTALL.index("install_xray()")
    end = INSTALL.index("\n}\n", start) + 3
    function = INSTALL[start:end]

    assert 'XRAY_LOG_DIR="/var/log/xray"' in function
    assert 'install -d -o xray -g xray -m 0700 "$XRAY_LOG_DIR"' in function
    assert 'chown xray:xray "$XRAY_ACCESS_LOG"' in function
    assert 'chmod 600 "$XRAY_ACCESS_LOG"' in function
    assert 'if [ -L "$XRAY_ACCESS_LOG" ]; then' in function
    assert "LogsDirectory=xray" in function
    assert "LogsDirectoryMode=0700" in function
    assert "98-zvertbot-logs.conf" in function
    assert "systemctl daemon-reload" in function

    assert 'XRAY_LOG_DIR_STATE="$(stat -c' in function
    assert 'warn "Xray log directory permissions:' in function
    assert "if [ -f /var/log/xray/access.log ]; then" in function
    assert 'XRAY_ACCESS_LOG_STATE="$(stat -c' in function
    assert 'warn "Xray access log permissions:' in function
    assert 'if [ ! -e "$XRAY_ACCESS_LOG" ]; then' in function
    assert 'install -o xray -g xray -m 0600 /dev/null "$XRAY_ACCESS_LOG"' in function
    assert "Xray access log will be created with UMask=0077" not in function
    assert 'verify_value "Xray log directory permissions"' not in function
    assert 'verify_value "Xray access log permissions"' not in function


def test_xray_telemetry_migration_runs_only_when_xray_requested():
    start = INSTALL.index(
        'if [ "$INSTALL_XRAY" = true ]; then\n'
        '    if [ "$XRAY_RESTART_REQUIRED" = true ]; then'
    )
    end = INSTALL.index("\nfi", start) + 3
    block = INSTALL[start:end]

    assert "scripts/migrate_xray_telemetry.py --restart" in block
    assert "scripts/migrate_xray_telemetry.py" in block
    assert block.count('if [ "$INSTALL_XRAY" = true ]; then') == 1


def test_xray_telemetry_migration_runs_after_venv_creation():
    venv_pos = INSTALL.index("create_venv\n", INSTALL.index("enable_ip_forwarding\n"))
    migration_pos = INSTALL.index("scripts/migrate_xray_telemetry.py")
    service_pos = INSTALL.index("\ncreate_service\n", migration_pos)

    assert venv_pos < migration_pos < service_pos


def test_all_flag_enables_all_components_and_default_settings():
    start = INSTALL.index("        -all)")
    end = INSTALL.index("        -xray)", start)
    all_block = INSTALL[start:end]
    assert "INSTALL_XRAY=true" in all_block
    assert "INSTALL_AWG=true" in all_block
    assert "INSTALL_HYSTERIA=true" in all_block
    assert "SET_MOSCOW_TIMEZONE=true" in all_block
    assert "SET_ROOT_BASHRC2=true" in all_block
    assert "SET_ROOT_BASHRC1=true" not in all_block


def test_moscow_timezone_flag_is_optional_and_supported():
    assert "SET_MOSCOW_TIMEZONE=false" in INSTALL
    assert (
        "        -tm)\n            SET_MOSCOW_TIMEZONE=true\n            ;;" in INSTALL
    )
    assert 'fail "Unknown option: $arg"' in INSTALL


def test_moscow_timezone_is_changed_only_when_requested():
    start = INSTALL.index("set_moscow_timezone()")
    end = INSTALL.index("\n}\n", start) + 2
    function = INSTALL[start:end]
    assert 'if [ "$SET_MOSCOW_TIMEZONE" != true ]; then' in function
    assert 'timedatectl list-timezones | grep -Fxq "Europe/Moscow"' in function
    assert "timedatectl set-timezone Europe/Moscow" in function
    assert "timedatectl is not available" in function
    assert "Timezone Europe/Moscow is not available" in function


def test_moscow_timezone_is_applied_after_system_checks():
    main_start = INSTALL.index("main() {")
    main = INSTALL[main_start:]
    root_pos = main.index("\ncheck_root\n")
    os_pos = main.index("\ncheck_os\n")
    network_pos = main.index("\ncheck_network\n")
    archive_pos = main.index("\nextract_archive\n")
    timezone_pos = main.index("\nset_moscow_timezone\n")
    assert root_pos < os_pos < network_pos < archive_pos < timezone_pos


def test_installation_summary_displays_system_timezone():
    summary_start = INSTALL.index("summary()")
    summary_end = INSTALL.index("\n}\n", summary_start) + 2
    summary = INSTALL[summary_start:summary_end]
    assert 'echo "System timezone:"' in summary
    assert "timedatectl show -p Timezone --value" in summary


def test_root_bashrc_prompt_flags_are_optional_and_mutually_exclusive():
    assert "SET_ROOT_BASHRC1=false" in INSTALL
    assert "SET_ROOT_BASHRC2=false" in INSTALL
    assert "-bashrc1)" in INSTALL
    assert "-bashrc2)" in INSTALL
    assert "Use only one of -bashrc1 or -bashrc2" in INSTALL


def test_root_bashrc_prompt_updates_only_root_and_keeps_backup():
    start = INSTALL.index("set_root_bashrc_prompt()")
    end = INSTALL.index("\n}\n", start) + 2
    function = INSTALL[start:end]
    assert 'local bashrc="/root/.bashrc"' in function
    assert 'cp -a "$bashrc" "$backup"' in function
    assert "ZverTBot managed prompt" in function
    assert "chmod --reference" in function
    assert "chown --reference" in function


def test_root_bashrc_prompt_contains_both_requested_formats():
    assert "load: `cat /proc/loadavg" in INSTALL
    assert "jobs:\\j cmd:\\!" in INSTALL
    assert "$PWD" in INSTALL


def test_root_bashrc_prompt_runs_after_root_and_os_checks():
    root_pos = INSTALL.index("\ncheck_root\n", INSTALL.index("main()"))
    os_pos = INSTALL.index("\ncheck_os\n", root_pos)
    prompt_pos = INSTALL.index("\nset_root_bashrc_prompt\n", os_pos)
    assert root_pos < os_pos < prompt_pos



def test_naiveproxy_installer_flag_and_optional_services():
    assert "-naiveproxy)" in INSTALL
    assert "INSTALL_NAIVEPROXY=true" in INSTALL

    start = INSTALL.index('    OPTIONAL_DIR="')
    end = INSTALL.index('    ok "Systemd services installed"', start)
    optional_block = INSTALL[start:end]

    assert (
        'if [[ "$name" == naiveproxy* && "$INSTALL_NAIVEPROXY" != true ]]; then'
        in optional_block
    )
    assert 'OPTIONAL_SERVICES="naiveproxy.service' in optional_block
    assert "naiveproxy-cert-renew.timer" in optional_block


def test_naiveproxy_service_waits_for_first_configuration():
    start = INSTALL.index("        for service in $OPTIONAL_SERVICES")
    end = INSTALL.index("\n        done", start)
    block = INSTALL[start:end]

    assert 'if [[ "$service" == "naiveproxy.service" ]]' in block
    assert "[ ! -s /etc/naiveproxy/config.json ]" in block
    assert "[ ! -s /etc/naiveproxy/Caddyfile ]" in block
    assert (
        "NaiveProxy will be started after its first configuration in Telegram"
        in block
    )
    assert "continue" in block


def test_naiveproxy_verification_allows_pending_telegram_setup():
    verify_start = INSTALL.index("verify_install()")
    start = INSTALL.index('if [ "$INSTALL_NAIVEPROXY" = true ]; then', verify_start)
    end_marker = '    else\n        verify_skip "NaiveProxy" "not requested"'
    end = INSTALL.index(end_marker, start)
    block = INSTALL[start:end]

    assert (
        'verify_skip "NaiveProxy config" "initial setup is pending in Telegram"'
        in block
    )
    assert (
        'verify_skip "naiveproxy.service" "starts after initial configuration"'
        in block
    )
    assert (
        'verify_skip "NaiveProxy cert timer" "activated during initial configuration"'
        in block
    )



def test_core_zvertbot_services_use_private_umask():
    systemd = ROOT / "deploy" / "botinstaller" / "systemd" / "core"
    for name in (
        "zvertbot.service",
        "zvertbot-vps-monitor.service",
        "stats-http.service",
    ):
        assert "UMask=0077" in (systemd / name).read_text()



def test_hysteria_cert_renew_unit_passes_dynamic_project_paths():
    unit = (
        ROOT
        / "deploy"
        / "botinstaller"
        / "systemd"
        / "optional"
        / "zvertbot-hysteria-cert-renew.service"
    ).read_text(encoding="utf-8")
    assert "Environment=ZVERTBOT_PROJECT_ROOT={{INSTALL_DIR}}" in unit
    assert "Environment=ZVERTBOT_PYTHON={{INSTALL_DIR}}/.venv/bin/python" in unit
    assert "{{INSTALL_DIR}}/scripts/hysteria-cert-deploy.sh" in unit
    assert "/opt/ZverTBot/scripts/hysteria-cert-deploy.sh" not in unit


def test_deploy_archive_lock_is_validated_before_copy_and_host_changes():
    start = INSTALL.index("extract_archive()")
    end = INSTALL.index("\n}\n", start) + 2
    extract = INSTALL[start:end]

    lock_check = extract.index('RUNTIME_LOCK="$EXTRACTED_DIR/requirements.lock"')
    regular_file_check = extract.index('[ ! -f "$RUNTIME_LOCK" ]')
    symlink_check = extract.index('[ -L "$RUNTIME_LOCK" ]')
    nonempty_check = extract.index('[ ! -s "$RUNTIME_LOCK" ]')
    copy = extract.index('rsync -a')

    assert lock_check < regular_file_check < symlink_check < nonempty_check < copy

    main_start = INSTALL.index("main() {")
    main = INSTALL[main_start:]
    network = main.index("\ncheck_network\n")
    archive = main.index("\nextract_archive\n")
    host_prompt = main.index("\nset_root_bashrc_prompt\n")
    timezone = main.index("\nset_moscow_timezone\n")
    packages = main.index("\ninstall_packages\n")

    assert network < archive < host_prompt < timezone < packages


def test_create_venv_validates_lock_before_any_pip_install():
    start = INSTALL.index("create_venv()")
    end = INSTALL.index("\n}\n", start) + 2
    create_venv = INSTALL[start:end]

    lock_check = create_venv.index('if [ ! -f "requirements.lock" ]')
    venv_create = create_venv.index("python3 -m venv .venv")
    pip_upgrade = create_venv.index('pip install --upgrade "pip==26.3.1"')
    pip_runtime = create_venv.index('pip install --require-hashes -r requirements.lock')

    assert lock_check < venv_create < pip_upgrade < pip_runtime
    assert "pip install -r requirements.txt" not in create_venv
