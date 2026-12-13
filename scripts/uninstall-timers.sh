#!/bin/bash
# NAS PhotoSync 定时维护任务卸载脚本
#
# 停止并禁用 reconcile/audit 定时器，删除已安装的 systemd 单元。
# 不会删除账本、照片、缓存或日志。

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
UNIT_DIR="/etc/systemd/system"

RECONCILE_SERVICE="nas-photosync-reconcile.service"
RECONCILE_TIMER="nas-photosync-reconcile.timer"
AUDIT_SERVICE="nas-photosync-audit.service"
AUDIT_TIMER="nas-photosync-audit.timer"

# shellcheck source=scripts/_install-common.sh
source "$SCRIPT_DIR/_install-common.sh"

echo "=========================================="
msg uninstall_timers_title
echo "=========================================="
echo

nasphotosync_require_root

msg uninstall_timers_step1
systemctl disable --now "$RECONCILE_TIMER" "$AUDIT_TIMER" 2>/dev/null || true
msg uninstall_timers_stopped
echo

msg uninstall_timers_step2
for unit in \
    "$RECONCILE_SERVICE" \
    "$RECONCILE_TIMER" \
    "$AUDIT_SERVICE" \
    "$AUDIT_TIMER"; do
    rm -f "$UNIT_DIR/$unit"
    msg uninstall_timers_deleted "$UNIT_DIR/$unit"
done
echo

msg uninstall_timers_step3
systemctl daemon-reload
msg uninstall_timers_reloaded
echo
msg uninstall_timers_done
