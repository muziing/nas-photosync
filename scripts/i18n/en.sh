# shellcheck shell=bash
# NAS PhotoSync Shell 脚本英文消息目录
#
# 英文是兜底语言：所有消息必须先在这里定义，其他语言目录覆盖同名函数。

# 公共
msg_common_root_required() {
    printf 'Error: this script must be run as root\n'
}
msg_common_run_with_sudo() {
    printf 'Run it with sudo: sudo %s\n' "$1"
}
msg_common_require_non_root() {
    printf 'Error: run this script as a normal user via sudo, not as root\n'
}
msg_common_home_not_found() {
    printf 'Error: home directory of user %s not found\n' "$1"
}
msg_common_unknown_template_token() {
    printf 'Error: unresolved template placeholder %s in %s\n' "$1" "$2"
}
msg_common_untrusted_path() {
    printf 'Error: refusing to use untrusted path (owner or permissions): %s\n' "$1"
}
msg_common_invalid_template_value() {
    printf 'Error: template value for %s contains control characters\n' "$1"
}
msg_common_render_failed() {
    printf 'Error: failed to render template %s to %s\n' "$1" "$2"
}

# install-udev.sh
msg_install_udev_title() {
    printf 'NAS PhotoSync udev rule installer\n'
}
msg_install_udev_usage() {
    printf 'Usage: sudo %s [--automount]\n' "$0"
    printf '  --automount  Also enable read-only automount and unmount after sync\n'
}
msg_install_udev_unknown_option() {
    printf 'Error: unknown option %s\n' "$1"
}
msg_install_udev_installed_automount() {
    printf '  ✓ Installed automount drop-in to %s\n' "$1"
}
msg_install_udev_installed_helper() {
    printf '  ✓ Installed protected udev helper to %s\n' "$1"
}
msg_install_udev_migrated_legacy_dropin() {
    printf '  ✓ Migrated legacy automount drop-in to protected udev helper: %s\n' "$1"
}
msg_install_udev_missing_file() {
    printf 'Error: missing install file %s\n' "$1"
}
msg_install_udev_step1() {
    printf '[1/3] Installing udev rule...\n'
}
msg_install_udev_installed_rule() {
    printf '  ✓ Installed to %s\n' "$1"
}
msg_install_udev_step2() {
    printf '[2/3] Installing systemd service...\n'
}
msg_install_udev_installed_unit() {
    printf '  ✓ Installed to %s\n' "$1"
}
msg_install_udev_run_user() {
    printf '  ✓ Run user: %s (%s)\n' "$1" "$2"
}
msg_install_udev_step3() {
    printf '[3/3] Reloading udev rules...\n'
}
msg_install_udev_reloaded() {
    printf '  ✓ udev rules reloaded\n'
}
msg_install_udev_done() {
    printf 'Installation complete!\n'
}
msg_install_udev_next_title() {
    printf 'Next steps:\n'
}
msg_install_udev_next_1() {
    printf '1. Unplug the camera SD card or card reader\n'
}
msg_install_udev_next_2() {
    printf '2. Wait 3 seconds\n'
}
msg_install_udev_next_3() {
    printf '3. Insert the camera SD card or card reader again\n'
}
msg_install_udev_next_4() {
    printf '4. Watch the log: sudo journalctl -u nas-photosync-trigger@* -f\n'
}
msg_install_udev_alt_diagnose() {
    printf 'Or run the diagnostic script:\n'
}
msg_install_udev_diagnose_cmd() {
    printf '  sudo %s/diagnose-udev.sh\n' "$1"
}
msg_install_udev_timers_hint() {
    printf 'For daily reconciliation and weekly full audits, install the timers:\n'
}
msg_install_udev_timers_cmd() {
    printf '  sudo %s/install-timers.sh\n' "$1"
}

# install-timers.sh
msg_install_timers_title() {
    printf 'NAS PhotoSync scheduled maintenance installer\n'
}
msg_install_timers_venv_missing() {
    printf 'Error: executable virtualenv Python not found: %s\n' "$1"
}
msg_install_timers_uv_sync_hint() {
    printf 'Run this in the project directory first: uv sync\n'
}
msg_install_timers_missing_unit() {
    printf 'Error: missing unit file %s\n' "$1"
}
msg_install_timers_step1() {
    printf '[1/3] Installing systemd units...\n'
}
msg_install_timers_installed_unit() {
    printf '  ✓ Installed %s\n' "$1"
}
msg_install_timers_step2() {
    printf '[2/3] Reloading systemd...\n'
}
msg_install_timers_daemon_reloaded() {
    printf '  ✓ daemon-reload complete\n'
}
msg_install_timers_step3() {
    printf '[3/3] Enabling and starting timers...\n'
}
msg_install_timers_enabled() {
    printf '  ✓ Enabled %s and %s\n' "$1" "$2"
}
msg_install_timers_done() {
    printf 'Installation complete!\n'
}
msg_install_timers_run_user() {
    printf 'Run user: %s (%s)\n' "$1" "$2"
}
msg_install_timers_status_title() {
    printf 'Current timer status:\n'
}
msg_install_timers_trigger_reconcile() {
    printf 'Trigger one reconciliation manually:\n'
}
msg_install_timers_reconcile_cmd() {
    printf '  sudo systemctl start %s\n' "$1"
}
msg_install_timers_reconcile_log() {
    printf 'View reconciliation logs:\n'
}
msg_install_timers_journal_cmd() {
    printf '  sudo journalctl -u %s -n 100 --no-pager\n' "$1"
}
msg_install_timers_trigger_audit() {
    printf 'Trigger a full hash audit manually:\n'
}
msg_install_timers_audit_cmd() {
    printf '  sudo systemctl start %s\n' "$1"
}
msg_install_timers_audit_log() {
    printf 'View audit logs:\n'
}
msg_install_timers_stop() {
    printf 'Stop and disable the timers:\n'
}
msg_install_timers_uninstall_cmd() {
    printf '  sudo %s/uninstall-timers.sh\n' "$1"
}

# uninstall-udev.sh
msg_uninstall_udev_title() {
    printf 'NAS PhotoSync udev rule uninstaller\n'
}
msg_uninstall_udev_step1() {
    printf '[1/3] Stopping NAS PhotoSync services...\n'
}
msg_uninstall_udev_stopped() {
    printf '  ✓ Services stopped\n'
}
msg_uninstall_udev_step2() {
    printf '[2/3] Removing the systemd service...\n'
}
msg_uninstall_udev_removed() {
    printf '  ✓ Service file removed\n'
}
msg_uninstall_udev_file_missing() {
    printf '  - Service file does not exist; skipping\n'
}
msg_uninstall_udev_dropin_removed() {
    printf '  ✓ Automount drop-in removed\n'
}
msg_uninstall_udev_dropin_missing() {
    printf '  - Automount drop-in does not exist; skipping\n'
}
msg_uninstall_udev_helper_removed() {
    printf '  ✓ Protected udev helper removed\n'
}
msg_uninstall_udev_helper_missing() {
    printf '  - Protected udev helper does not exist; skipping\n'
}
msg_uninstall_udev_step3() {
    printf '[3/3] Removing the udev rule...\n'
}
msg_uninstall_udev_rule_removed() {
    printf '  ✓ Rule file removed\n'
}
msg_uninstall_udev_rule_missing() {
    printf '  - Rule file does not exist; skipping\n'
}
msg_uninstall_udev_done() {
    printf 'Uninstall complete!\n'
}
msg_uninstall_udev_summary_1() {
    printf 'The NAS PhotoSync udev rule and systemd service were removed.\n'
}
msg_uninstall_udev_summary_2() {
    printf 'Project files, photos, ledger, cache and system logs are untouched.\n'
}

# uninstall-timers.sh
msg_uninstall_timers_title() {
    printf 'NAS PhotoSync scheduled maintenance uninstaller\n'
}
msg_uninstall_timers_step1() {
    printf '[1/3] Stopping and disabling timers...\n'
}
msg_uninstall_timers_stopped() {
    printf '  ✓ Timers stopped and disabled\n'
}
msg_uninstall_timers_step2() {
    printf '[2/3] Removing systemd units...\n'
}
msg_uninstall_timers_deleted() {
    printf '  ✓ Removed %s\n' "$1"
}
msg_uninstall_timers_step3() {
    printf '[3/3] Reloading systemd...\n'
}
msg_uninstall_timers_reloaded() {
    printf '  ✓ daemon-reload complete\n'
}
msg_uninstall_timers_done() {
    printf 'Uninstall complete. Ledger, photos, cache and logs are untouched.\n'
}

# diagnose-udev.sh
msg_diagnose_usage() {
    printf 'Usage:\n'
    printf '  scripts/diagnose-udev.sh [partition]   Run static checks (e.g. sda1, mmcblk0p1)\n'
    printf '  scripts/diagnose-udev.sh --monitor     Monitor block device events live\n'
    printf '  scripts/diagnose-udev.sh --help        Show this help\n'
}
msg_diagnose_unknown_arg() {
    printf 'Error: unknown argument %s\n' "$1"
}
msg_diagnose_monitor_start() {
    printf 'Monitoring udev block events (Ctrl+C to stop)...\n'
    printf 'Insert or remove a camera SD card and watch ACTION/DEVNAME/ID_FS_TYPE.\n'
}
msg_diagnose_title() {
    printf 'NAS PhotoSync udev diagnostics\n'
}
msg_diagnose_check_rules() {
    printf '[1/4] Checking the udev rule...\n'
}
msg_diagnose_rule_missing() {
    printf '  ✗ Rule file does not exist: %s\n' "$1"
}
msg_diagnose_install_hint() {
    printf '    Run this first: sudo %s/install-udev.sh\n' "$1"
}
msg_diagnose_rule_exists() {
    printf '  ✓ Rule file exists: %s\n' "$1"
}
msg_diagnose_rule_syntax_ok() {
    printf '  ✓ udev rule syntax check passed\n'
}
msg_diagnose_rule_syntax_fail() {
    printf '  ✗ udev rule syntax check failed\n'
}
msg_diagnose_udev_verify_unsupported() {
    printf '  - This udevadm does not support verify; skipping syntax check\n'
}
msg_diagnose_check_service() {
    printf '[2/4] Checking the systemd trigger service...\n'
}
msg_diagnose_service_missing() {
    printf '  ✗ Service file does not exist: %s\n' "$1"
}
msg_diagnose_service_exists() {
    printf '  ✓ Service file exists: %s\n' "$1"
}
msg_diagnose_automount_enabled() {
    printf '  ✓ Automount drop-in enabled: %s\n' "$1"
}
msg_diagnose_automount_disabled() {
    printf '  - Automount drop-in not enabled (using existing system mounts)\n'
}
msg_diagnose_unit_syntax_ok() {
    printf '  ✓ systemd unit syntax check passed\n'
}
msg_diagnose_unit_syntax_fail() {
    printf '  ✗ systemd unit syntax check failed\n'
}
msg_diagnose_systemd_analyze_missing() {
    printf '  - systemd-analyze not found; skipping unit syntax check\n'
}
msg_diagnose_exec_ok() {
    printf '  ✓ Interpreter is executable: %s\n' "$1"
}
msg_diagnose_exec_missing() {
    printf '  ✗ Interpreter is missing or not executable: %s\n' "$1"
}
msg_diagnose_exec_hint() {
    printf '    Check the unit template path, or run install-udev.sh again\n'
}
msg_diagnose_check_devices() {
    printf '[3/4] Listing candidate storage devices...\n'
}
msg_diagnose_lsblk_missing() {
    printf '  - lsblk not found; skipping device enumeration\n'
}
msg_diagnose_check_match() {
    printf '[4/4] Checking rule matching...\n'
}
msg_diagnose_no_device() {
    printf '  - No candidate storage device found; skipping rule matching\n'
}
msg_diagnose_manual_device_hint() {
    printf '    Insert a camera card, then specify it: sudo %s sda1\n' "$1"
}
msg_diagnose_non_root() {
    printf '  - Cannot read block devices without root; skipping rule matching\n'
}
msg_diagnose_sudo_hint() {
    printf '    For accurate results run: sudo %s %s\n' "$1" "$2"
}
msg_diagnose_device_missing() {
    printf '  ✗ Device does not exist: /dev/%s\n' "$1"
}
msg_diagnose_target_device() {
    printf '  - Target device: /dev/%s\n' "$1"
}
msg_diagnose_syspath_fail() {
    printf '  ✗ Cannot obtain the sysfs path\n'
}
msg_diagnose_rule_hit() {
    printf '  ✓ Rule matched; nas-photosync-trigger@ will be triggered\n'
}
msg_diagnose_rule_miss() {
    printf '  ⚠ Rule did not match; NAS PhotoSync will not be triggered\n'
}
msg_diagnose_rule_miss_reasons() {
    printf '    Possible reasons: the file system is not exfat/vfat/ntfs, or udev has not detected the partition\n'
}
msg_diagnose_rule_miss_cmd() {
    printf '    Full output: sudo udevadm test "%s"\n' "$1"
}
msg_diagnose_udevadm_fail() {
    printf '  ⚠ udevadm test failed\n'
}
msg_diagnose_failed_summary() {
    printf 'Issues were found; fix them following the hints above.\n'
}
msg_diagnose_done() {
    printf 'Check complete.\n'
}
msg_diagnose_monitor_hint() {
    printf 'Watch insert events live:\n'
}
msg_diagnose_log_hint() {
    printf 'View sync logs:\n'
}

# nas-photosync-watch.sh
msg_watch_cd_fail() {
    printf 'Error: cannot enter the project directory: %s\n' "$1"
}
msg_watch_not_project() {
    printf 'Error: the current directory is not the NAS PhotoSync project root: %s\n' "$1"
}
msg_watch_uv_missing() {
    printf 'Error: uv not found.\n'
}
msg_watch_uv_install_hint() {
    printf 'Install uv (https://docs.astral.sh/uv/), then run this script again.\n'
}

# export-image.sh
msg_export_usage() {
    printf 'Usage: %s [-t IMAGE] [-o FILE] [-f]\n' "$1"
    printf '\n'
    printf 'Export a NAS PhotoSync image as a gzip-compressed tar for offline use.\n'
    printf '\n'
    printf 'Options:\n'
    printf '  -t, --tag IMAGE    image reference to export (default: %s)\n' "$2"
    printf '  -o, --output FILE  output path (default: ./nas-photosync-<tag>.tar.gz)\n'
    printf '  -f, --force        overwrite an existing output file\n'
    printf '  -h, --help         show this help\n'
}
msg_export_missing_value() {
    printf 'Error: option %s requires a value\n' "$1"
}
msg_export_unknown_option() {
    printf 'Error: unknown option %s\n' "$1"
}
msg_export_missing_docker() {
    printf 'Error: docker not found; install Docker first\n'
}
msg_export_missing_image() {
    printf 'Error: image %s not found locally; build or pull it first\n' "$1"
}
msg_export_refuse_overwrite() {
    printf 'Error: %s already exists; use --force to overwrite\n' "$1"
}
msg_export_start() {
    printf 'Exporting %s -> %s ...\n' "$1" "$2"
}
msg_export_done() {
    printf 'Done: %s (%s)\n' "$1" "$2"
}
msg_export_next_scp() {
    printf 'Copy it to the target host:\n  scp %s NAS_HOST:/tmp/\n' "$1"
}
msg_export_next_load() {
    printf 'Load it there:\n  gunzip -c /tmp/%s | docker load\n' "$1"
}
msg_export_next_tag() {
    printf 'Then start the container:\n  NAS_PHOTOSYNC_IMAGE=%s docker compose -f docker/compose.yaml up -d\n' "$1"
}
