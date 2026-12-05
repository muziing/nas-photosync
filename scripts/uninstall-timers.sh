#!/bin/bash
# SnapSync 定时维护任务卸载脚本
#
# 停止并禁用 reconcile/audit 定时器，删除已安装的 systemd 单元。
# 不会删除账本、照片、缓存或日志。

set -euo pipefail

UNIT_DIR="/etc/systemd/system"

RECONCILE_SERVICE="snapsync-reconcile.service"
RECONCILE_TIMER="snapsync-reconcile.timer"
AUDIT_SERVICE="snapsync-audit.service"
AUDIT_TIMER="snapsync-audit.timer"

echo "=========================================="
echo "SnapSync 定时维护任务卸载程序"
echo "=========================================="
echo

if [ "$EUID" -ne 0 ]; then
    echo "错误：此脚本需要 root 权限运行"
    echo "请使用 sudo 运行：sudo $0"
    exit 1
fi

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
