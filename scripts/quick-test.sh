#!/bin/bash
# SnapSync udev 快速测试脚本
# 用于快速验证 udev 规则是否正确配置

set -e

echo "=========================================="
echo "SnapSync udev 快速测试"
echo "=========================================="
echo

# 检查 root 权限
if [ "$EUID" -ne 0 ]; then
    echo "错误：此脚本需要 root 权限运行"
    echo "请使用 sudo 运行：sudo $0"
    exit 1
fi

# 1. 检查 udev 规则文件
echo "[1/5] 检查 udev 规则文件..."
if [ -f /etc/udev/rules.d/99-snapsync.rules ]; then
    echo "  ✓ 规则文件存在"
else
    echo "  ✗ 规则文件不存在"
    echo "  请先运行：sudo scripts/install-udev.sh"
    exit 1
fi

# 2. 检查 systemd 服务文件
echo "[2/5] 检查 systemd 服务文件..."
if [ -f /etc/systemd/system/snapsync-trigger@.service ]; then
    echo "  ✓ 服务文件存在"
else
    echo "  ✗ 服务文件不存在"
    echo "  请先运行：sudo scripts/install-udev.sh"
    exit 1
fi

# 3. 检查当前 USB / mmc 存储设备
echo "[3/5] 检查 USB / 内置 mmc 存储设备..."
DEVICE_COUNT=$(lsblk -d -n -o NAME,TRAN | grep -E "(usb|mmc)" | wc -l)
if [ "$DEVICE_COUNT" -gt 0 ]; then
    echo "  ✓ 发现 $DEVICE_COUNT 个候选存储设备"
    lsblk -d -n -o NAME,SIZE,MODEL,TRAN | grep -E "(usb|mmc)" | sed 's/^/    /'
else
    echo "  ✗ 未发现 USB 或 mmc 存储设备"
    echo "  请插入相机 SD 卡后重试"
    exit 1
fi

# 4. 检查设备详情
echo "[4/5] 检查设备详情..."
DEVICE=$(lsblk -d -n -o NAME,TRAN | grep -E "(usb|mmc)" | head -1 | awk '{print $1}')
if [ -n "$DEVICE" ]; then
    case "$DEVICE" in
        mmcblk*) PARTITION="${DEVICE}p1" ;;
        *) PARTITION="${DEVICE}1" ;;
    esac
    if [ -b "/dev/$PARTITION" ]; then
        echo "  ✓ 设备分区: /dev/$PARTITION"
        FSTYPE=$(lsblk -n -o FSTYPE /dev/$PARTITION | head -1)
        echo "  ✓ 文件系统: $FSTYPE"
        MOUNTPOINT=$(lsblk -n -o MOUNTPOINT /dev/$PARTITION | head -1)
        if [ -n "$MOUNTPOINT" ]; then
            echo "  ✓ 挂载点: $MOUNTPOINT"
        else
            echo "  ⚠ 未挂载"
        fi
    else
        echo "  ⚠ 未发现分区 /dev/$PARTITION"
    fi
else
    echo "  ✗ 无法获取设备信息"
    exit 1
fi

# 5. 测试 udev 规则匹配
echo "[5/5] 测试 udev 规则匹配..."
if [ -b "/dev/$PARTITION" ]; then
    # 获取设备的 sysfs 路径
    SYSPATH=$(udevadm info -n /dev/$PARTITION | grep "P:" | cut -d' ' -f2)
    if [ -n "$SYSPATH" ]; then
        echo "  ✓ 设备 sysfs 路径: $SYSPATH"

        # 测试规则匹配
        if udevadm test "$SYSPATH" 2>&1 | grep -q "99-snapsync.rules"; then
            echo "  ✓ udev 规则匹配成功"
        else
            echo "  ⚠ udev 规则可能未匹配"
            echo "  尝试重新加载规则..."
            udevadm control --reload-rules
            echo "  ✓ 规则已重新加载"
        fi
    else
        echo "  ⚠ 无法获取 sysfs 路径"
    fi
else
    echo "  ⚠ 跳过规则匹配测试"
fi

echo
echo "=========================================="
echo "测试完成！"
echo "=========================================="
echo
echo "下一步操作："
echo
echo "1. 打开日志监控（新终端窗口）："
echo "   sudo journalctl -u snapsync-trigger@* -f"
echo
echo "2. 拔出相机 SD 卡或读卡器，等待 3 秒"
echo
echo "3. 重新插入相机 SD 卡或读卡器"
echo
echo "4. 观察日志输出，确认 SnapSync 自动运行"
echo
echo "详细测试指南请查看：docs/UDEV_TESTING_GUIDE.md"
echo
