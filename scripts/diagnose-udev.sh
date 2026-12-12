#!/bin/bash
# NAS PhotoSync udev 诊断脚本
#
# 默认执行静态检查：
#   - 检查 udev 规则与 systemd 触发服务是否已安装；
#   - 校验 udev 规则、systemd 单元语法；
#   - 检查单元中的 Python 解释器路径是否存在；
#   - 列出 USB / mmc 候选存储设备；
#   - 以 root 运行时，对候选分区执行 udevadm test，确认会触发
#     nas-photosync-trigger@ 服务。
#
# 使用 --monitor 进入实时事件监控，插入/拔出读卡器观察 block 事件。
#
# 用法：
#   scripts/diagnose-udev.sh [分区名]
#   scripts/diagnose-udev.sh --monitor
#   sudo scripts/diagnose-udev.sh sda1
#
# 说明：非 root 运行时 udevadm test 无法读取块设备，ID_FS_TYPE 会缺失，
# 因此规则匹配检查只在 root 下执行，其余静态检查不受影响。

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RULES_FILE="/etc/udev/rules.d/99-nas-photosync.rules"
SERVICE_FILE="/etc/systemd/system/nas-photosync-trigger@.service"

usage() {
    cat <<'EOF'
用法:
  scripts/diagnose-udev.sh [分区名]   执行静态检查（可指定 sda1、mmcblk0p1）
  scripts/diagnose-udev.sh --monitor  实时监控 block 设备事件
  scripts/diagnose-udev.sh --help     显示本帮助
EOF
}

MONITOR=0
DEVICE=""
while [ "$#" -gt 0 ]; do
    case "$1" in
        -m | --monitor)
            MONITOR=1
            shift
            ;;
        -h | --help)
            usage
            exit 0
            ;;
        -*)
            echo "错误：未知参数 $1" >&2
            usage >&2
            exit 2
            ;;
        *)
            DEVICE="${1#/dev/}"
            shift
            ;;
    esac
done

if [ "$MONITOR" -eq 1 ]; then
    echo "开始监控 udev block 事件（Ctrl+C 停止）..."
    echo "请插入或拔出相机 SD 卡，观察 ACTION/DEVNAME/ID_FS_TYPE 输出。"
    echo
    udevadm monitor --environment --udev --subsystem-match=block |
        grep --line-buffered -E \
            '^(UDEV|ACTION=|DEVNAME=|DEVTYPE=|ID_FS_TYPE=|ID_DRIVE_FLASH_SD=)'
    exit 0
fi

echo "=========================================="
echo "NAS PhotoSync udev 诊断"
echo "=========================================="
echo

FAILED=0

# 1. 规则文件与语法
echo "[1/4] 检查 udev 规则..."
if [ ! -f "$RULES_FILE" ]; then
    echo "  ✗ 规则文件不存在：$RULES_FILE"
    echo "    请先运行：sudo $SCRIPT_DIR/install-udev.sh"
    FAILED=1
else
    echo "  ✓ 规则文件存在：$RULES_FILE"
    if command -v udevadm >/dev/null 2>&1 &&
        udevadm verify --help >/dev/null 2>&1; then
        if udevadm verify "$RULES_FILE"; then
            echo "  ✓ udev 规则语法检查通过"
        else
            echo "  ✗ udev 规则语法检查失败"
            FAILED=1
        fi
    else
        echo "  - 当前 udevadm 不支持 verify，跳过语法检查"
    fi
fi

# 2. 服务文件、语法与解释器路径
echo "[2/4] 检查 systemd 触发服务..."
if [ ! -f "$SERVICE_FILE" ]; then
    echo "  ✗ 服务文件不存在：$SERVICE_FILE"
    echo "    请先运行：sudo $SCRIPT_DIR/install-udev.sh"
    FAILED=1
else
    echo "  ✓ 服务文件存在：$SERVICE_FILE"
    if command -v systemd-analyze >/dev/null 2>&1; then
        if systemd-analyze verify --man=no --generators=no "$SERVICE_FILE"; then
            echo "  ✓ systemd 单元语法检查通过"
        else
            echo "  ✗ systemd 单元语法检查失败"
            FAILED=1
        fi
    else
        echo "  - 未找到 systemd-analyze，跳过单元语法检查"
    fi

    EXEC_LINE="$(grep -m1 '^ExecStart=' "$SERVICE_FILE" || true)"
    EXEC_PATH="${EXEC_LINE#ExecStart=}"
    EXEC_PATH="${EXEC_PATH%% *}"
    if [ -n "$EXEC_PATH" ] && [ -x "$EXEC_PATH" ]; then
        echo "  ✓ 解释器可执行：$EXEC_PATH"
    elif [ -n "$EXEC_PATH" ]; then
        echo "  ✗ 解释器不存在或不可执行：$EXEC_PATH"
        echo "    请检查单元模板路径，或重新运行 install-udev.sh"
        FAILED=1
    fi
fi

# 3. 候选设备
echo "[3/4] 列出候选存储设备..."
if command -v lsblk >/dev/null 2>&1; then
    lsblk -o NAME,SIZE,FSTYPE,MOUNTPOINT,MODEL,TRAN 2>/dev/null |
        awk 'NR == 1 || tolower($0) ~ /usb|mmc/' | sed 's/^/  /'
else
    echo "  - 未找到 lsblk，跳过设备枚举"
fi

# 未显式指定时，自动选择第一个 USB/mmc 磁盘的第一个分区
if [ -z "$DEVICE" ] && command -v lsblk >/dev/null 2>&1; then
    DISK="$(lsblk -d -n -o NAME,TRAN |
        awk '$2 == "usb" || $2 == "mmc" {print $1; exit}')"
    if [ -n "$DISK" ]; then
        DEVICE="$(lsblk -rno NAME,TYPE "/dev/$DISK" |
            awk '$2 == "part" {print $1; exit}')"
        if [ -z "$DEVICE" ]; then
            DEVICE="$DISK"
        fi
    fi
fi

# 4. 规则匹配
echo "[4/4] 检查规则匹配..."
if [ -z "$DEVICE" ]; then
    echo "  - 未发现候选存储设备，跳过规则匹配检查"
    echo "    插入相机卡后可手动指定：sudo $0 sda1"
elif [ "$EUID" -ne 0 ]; then
    echo "  - 非 root 运行无法读取块设备，跳过规则匹配检查"
    echo "    如需准确结果，请使用：sudo $0 $DEVICE"
elif [ ! -b "/dev/$DEVICE" ]; then
    echo "  ✗ 设备不存在：/dev/$DEVICE"
    FAILED=1
else
    echo "  - 目标设备：/dev/$DEVICE"
    SYSPATH="$(udevadm info -q path -n "/dev/$DEVICE" 2>/dev/null || true)"
    if [ -z "$SYSPATH" ]; then
        echo "  ✗ 无法获取 sysfs 路径"
        FAILED=1
    elif OUTPUT="$(udevadm test "$SYSPATH" 2>&1)"; then
        if grep -q 'SYSTEMD_WANTS=nas-photosync-trigger@' <<<"$OUTPUT"; then
            echo "  ✓ 规则命中，会触发 nas-photosync-trigger@ 服务"
        else
            echo "  ⚠ 规则未命中，不会触发 NAS PhotoSync"
            echo "    可能原因：文件系统不是 exfat/vfat/ntfs，或 udev 尚未识别分区"
            echo "    完整输出：sudo udevadm test \"$SYSPATH\""
        fi
    else
        echo "  ⚠ udevadm test 执行失败"
    fi
fi

echo
echo "=========================================="
if [ "$FAILED" -ne 0 ]; then
    echo "检查发现问题，请按上面的提示修复。"
    exit 1
fi
echo "检查完成。"
echo "=========================================="
echo
echo "实时观察插入事件："
echo "  sudo $SCRIPT_DIR/diagnose-udev.sh --monitor"
echo "查看同步日志："
echo "  sudo journalctl -u 'nas-photosync-trigger@*' -f"
