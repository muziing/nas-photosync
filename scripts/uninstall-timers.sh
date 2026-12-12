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
echo "NAS PhotoSync 定时维护任务卸载程序"
echo "=========================================="
echo

nasphotosync_require_root

echo "[1/3] 停止并禁用定时器..."
systemctl disable --now "$RECONCILE_TIMER" "$AUDIT_TIMER" 2>/dev/null || true
echo "  ✓ 定时器已停止并禁用"
echo

echo "[2/3] 删除 systemd 单元..."
for unit in \
    "$RECONCILE_SERVICE" \
    "$RECONCILE_TIMER" \
    "$AUDIT_SERVICE" \
    "$AUDIT_TIMER"; do
    rm -f "$UNIT_DIR/$unit"
    echo "  ✓ 已删除 $UNIT_DIR/$unit"
done
echo

echo "[3/3] 重新加载 systemd..."
systemctl daemon-reload
echo "  ✓ daemon-reload 完成"
echo
echo "卸载完成。账本、照片、缓存和日志均未修改。"
