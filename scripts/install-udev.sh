#!/bin/bash
# SnapSync udev 规则安装脚本
# 将 udev 规则和 systemd 服务安装到系统中

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"

echo "=========================================="
echo "SnapSync udev 规则安装程序"
echo "=========================================="
echo

# 检查 root 权限
if [ "$EUID" -ne 0 ]; then
    echo "错误：此脚本需要 root 权限运行"
    echo "请使用 sudo 运行：sudo $0"
    exit 1
fi

# 安装 udev 规则
echo "[1/3] 安装 udev 规则..."
cp "$SCRIPT_DIR/99-snapsync.rules" /etc/udev/rules.d/
echo "  ✓ 已安装到 /etc/udev/rules.d/99-snapsync.rules"

# 安装 systemd 服务
echo "[2/3] 安装 systemd 服务..."
cp "$SCRIPT_DIR/snapsync-trigger@.service" /etc/systemd/system/
systemctl daemon-reload
echo "  ✓ 已安装到 /etc/systemd/system/snapsync-trigger@.service"

# 重新加载 udev 规则
echo "[3/3] 重新加载 udev 规则..."
udevadm control --reload-rules
echo "  ✓ udev 规则已重新加载"

echo
echo "=========================================="
echo "安装完成！"
echo "=========================================="
echo
echo "下一步操作："
echo "1. 拔出当前插入的相机 SD 卡或读卡器"
echo "2. 等待 3 秒"
echo "3. 重新插入相机 SD 卡或读卡器"
echo "4. 观察日志：sudo journalctl -u snapsync-trigger@* -f"
echo
echo "或者运行测试脚本验证："
echo "  sudo $SCRIPT_DIR/test-udev.sh"
echo
echo "如需每日对账和每周全量审计，另行安装定时器："
echo "  sudo $SCRIPT_DIR/install-timers.sh"
echo
