#!/bin/bash
# SnapSync udev 规则测试脚本
# 用于验证 udev 规则是否正确触发

set -e

# 检查 root 权限
if [ "$EUID" -ne 0 ]; then
    echo "错误：此脚本需要 root 权限运行"
    echo "请使用 sudo 运行：sudo $0"
    exit 1
fi

echo "=========================================="
echo "SnapSync udev 规则测试工具"
echo "=========================================="
echo

# 显示当前连接的 USB 存储设备
echo "当前连接的 USB 存储设备："
echo "----------------------------------------"
lsblk -o NAME,SIZE,FSTYPE,MOUNTPOINT,MODEL | grep -E "(sd|NAME)" | grep -v loop
echo

# 显示已安装的 udev 规则
echo "已安装的 SnapSync udev 规则："
echo "----------------------------------------"
if [ -f /etc/udev/rules.d/99-snapsync.rules ]; then
    echo "✓ 规则文件存在"
    grep -v "^#" /etc/udev/rules.d/99-snapsync.rules | grep -v "^$" | head -3
else
    echo "✗ 规则文件不存在"
    echo "请先运行安装脚本：sudo scripts/install-udev.sh"
    exit 1
fi
echo

# 显示已安装的 systemd 服务
echo "已安装的 systemd 服务："
echo "----------------------------------------"
if [ -f /etc/systemd/system/snapsync-trigger@.service ]; then
    echo "✓ 服务文件存在"
    systemctl list-unit-files | grep snapsync || echo "  （服务未激活）"
else
    echo "✗ 服务文件不存在"
    echo "请先运行安装脚本：sudo scripts/install-udev.sh"
    exit 1
fi
echo

# 测试指导
echo "=========================================="
echo "测试步骤"
echo "=========================================="
echo
echo "1. 打开新的终端窗口，运行以下命令监控日志："
echo "   sudo journalctl -u snapsync-trigger@* -f"
echo
echo "2. 拔出当前插入的 USB 读卡器"
echo "   等待 3 秒"
echo
echo "3. 重新插入 USB 读卡器"
echo
echo "4. 观察日志输出，应该看到："
echo "   - snapsync-trigger@.service 被触发"
echo "   - SnapSync 程序开始运行"
echo "   - 照片上传过程"
echo
echo "5. 测试完成后，按 Ctrl+C 停止监控"
echo
echo "=========================================="
echo

# 实时监控 udev 事件
echo "现在开始监控 udev 事件（按 Ctrl+C 停止）..."
echo "请拔出并重新插入 USB 读卡器..."
echo
echo "----------------------------------------"
udevadm monitor --environment --udev | grep --line-buffered -E "(ID_FS_TYPE=exfat|ID_FS_TYPE=vfat|ID_FS_TYPE=ntfs|ID_DRIVE_FLASH_SD=1|KERNEL=mmcblk)" || true
