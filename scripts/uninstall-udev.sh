#!/bin/bash
# NAS PhotoSync udev 规则卸载脚本
#
# 从系统中移除 udev 规则、systemd 触发服务和可选的自动挂载 drop-in。
# 不会删除项目文件、照片、账本或缓存，也不会清理系统 journal。

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RULES_FILE="/etc/udev/rules.d/99-nas-photosync.rules"
UNIT_FILE="/etc/systemd/system/nas-photosync-trigger@.service"
DROPIN_DIR="/etc/systemd/system/nas-photosync-trigger@.service.d"
DROPIN_FILE="$DROPIN_DIR/50-automount.conf"

# shellcheck source=scripts/_install-common.sh
source "$SCRIPT_DIR/_install-common.sh"

echo "=========================================="
msg uninstall_udev_title
echo "=========================================="
echo

nasphotosync_require_root

# 停止所有正在运行的 NAS PhotoSync 服务
msg uninstall_udev_step1
systemctl stop 'nas-photosync-trigger@*' 2>/dev/null || true
msg uninstall_udev_stopped

# 移除 systemd 服务
msg uninstall_udev_step2
if [ -f "$UNIT_FILE" ]; then
    rm -f "$UNIT_FILE"
    systemctl daemon-reload
    msg uninstall_udev_removed
else
    msg uninstall_udev_file_missing
fi

if [ -f "$DROPIN_FILE" ]; then
    rm -f "$DROPIN_FILE"
    rmdir "$DROPIN_DIR" 2>/dev/null || true
    systemctl daemon-reload
    msg uninstall_udev_dropin_removed
else
    msg uninstall_udev_dropin_missing
fi

# 移除 udev 规则
msg uninstall_udev_step3
if [ -f "$RULES_FILE" ]; then
    rm -f "$RULES_FILE"
    udevadm control --reload-rules
    msg uninstall_udev_rule_removed
else
    msg uninstall_udev_rule_missing
fi

echo
echo "=========================================="
msg uninstall_udev_done
echo "=========================================="
echo
msg uninstall_udev_summary_1
msg uninstall_udev_summary_2
