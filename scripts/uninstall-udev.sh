#!/bin/bash
# SnapSync udev 规则卸载脚本
#
# 从系统中移除 udev 规则和 systemd 触发服务。
# 不会删除项目文件、照片、账本或缓存，也不会清理系统 journal。

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RULES_FILE="/etc/udev/rules.d/99-snapsync.rules"
UNIT_FILE="/etc/systemd/system/snapsync-trigger@.service"

# shellcheck source=scripts/_install-common.sh
source "$SCRIPT_DIR/_install-common.sh"

echo "=========================================="
echo "SnapSync udev 规则卸载程序"
echo "=========================================="
echo

snapsync_require_root

# 停止所有正在运行的 snapsync 服务
echo "[1/3] 停止 SnapSync 服务..."
systemctl stop 'snapsync-trigger@*' 2>/dev/null || true
echo "  ✓ 服务已停止"

# 移除 systemd 服务
echo "[2/3] 移除 systemd 服务..."
if [ -f "$UNIT_FILE" ]; then
    rm -f "$UNIT_FILE"
    systemctl daemon-reload
    echo "  ✓ 服务文件已移除"
else
    echo "  - 服务文件不存在，跳过"
fi

# 移除 udev 规则
echo "[3/3] 移除 udev 规则..."
if [ -f "$RULES_FILE" ]; then
    rm -f "$RULES_FILE"
    udevadm control --reload-rules
    echo "  ✓ 规则文件已移除"
else
    echo "  - 规则文件不存在，跳过"
fi

echo
echo "=========================================="
echo "卸载完成！"
echo "=========================================="
echo
echo "SnapSync 的 udev 规则和 systemd 服务已从系统中移除。"
echo "项目文件、照片、账本、缓存和系统日志均未修改。"
