#!/bin/bash
# SnapSync udev 规则卸载脚本
# 从系统中移除 udev 规则和 systemd 服务

set -e

echo "=========================================="
echo "SnapSync udev 规则卸载程序"
echo "=========================================="
echo

# 检查 root 权限
if [ "$EUID" -ne 0 ]; then
    echo "错误：此脚本需要 root 权限运行"
    echo "请使用 sudo 运行：sudo $0"
    exit 1
fi

# 停止所有正在运行的 snapsync 服务
echo "[1/4] 停止 SnapSync 服务..."
systemctl stop 'snapsync-trigger@*' 2>/dev/null || true
echo "  ✓ 服务已停止"

# 移除 systemd 服务
echo "[2/4] 移除 systemd 服务..."
if [ -f /etc/systemd/system/snapsync-trigger@.service ]; then
    rm /etc/systemd/system/snapsync-trigger@.service
    systemctl daemon-reload
    echo "  ✓ 服务文件已移除"
else
    echo "  - 服务文件不存在，跳过"
fi

# 移除 udev 规则
echo "[3/4] 移除 udev 规则..."
if [ -f /etc/udev/rules.d/99-snapsync.rules ]; then
    rm /etc/udev/rules.d/99-snapsync.rules
    udevadm control --reload-rules
    echo "  ✓ 规则文件已移除"
else
    echo "  - 规则文件不存在，跳过"
fi

# 清理日志
echo "[4/4] 清理日志..."
journalctl --rotate
journalctl --vacuum-time=1s 2>/dev/null || true
echo "  ✓ 日志已清理"

echo
echo "=========================================="
echo "卸载完成！"
echo "=========================================="
echo
echo "SnapSync 的 udev 规则和 systemd 服务已从系统中移除。"
echo "项目文件仍保留在原目录中。"
echo
