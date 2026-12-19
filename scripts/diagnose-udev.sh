#!/bin/bash
# NAS PhotoSync udev 诊断脚本
#
# 默认执行静态检查：
#   - 检查 udev 规则与 systemd 触发服务是否已安装；
#   - 校验 udev 规则、systemd 单元语法；
#   - 检查单元中的 Python 解释器与受保护挂载 helper 是否存在；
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
PATH="/usr/sbin:/usr/bin:/sbin:/bin"
export PATH

SCRIPT_DIR="$(cd "$(/usr/bin/dirname "${BASH_SOURCE[0]}")" && pwd -P)"
RULES_FILE="/etc/udev/rules.d/99-nas-photosync.rules"
SERVICE_FILE="/etc/systemd/system/nas-photosync-trigger@.service"
AUTOMOUNT_FILE="/etc/systemd/system/nas-photosync-trigger@.service.d/50-automount.conf"
UDEVADM="/usr/bin/udevadm"
SYSTEMD_ANALYZE="/usr/bin/systemd-analyze"
LSBLK="/usr/bin/lsblk"

# 在 source 任何仓库脚本前校验脚本目录与公共文件的所有者/权限
_nasphotosync_bootstrap_guard_one() {
    local path="$1"
    local kind="$2"
    local owner gid mode allowed=""
    local numeric_mode owner_name group_entry group_name members

    if [ "$kind" = "file" ]; then
        if [ ! -f "$path" ] || [ -L "$path" ]; then
            printf 'Error: refusing untrusted path (owner or permissions): %s\n' \
                "$path" >&2
            exit 1
        fi
    else
        if [ ! -d "$path" ] || [ -L "$path" ]; then
            printf 'Error: refusing untrusted path (owner or permissions): %s\n' \
                "$path" >&2
            exit 1
        fi
    fi
    owner="$(/usr/bin/stat -c '%u' -- "$path")"
    gid="$(/usr/bin/stat -c '%g' -- "$path")"
    mode="$(/usr/bin/stat -c '%a' -- "$path")"
    if [ "$EUID" -eq 0 ]; then
        if [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != "root" ]; then
            allowed="$(/usr/bin/id -u -- "$SUDO_USER" 2>/dev/null || true)"
        fi
    else
        allowed="$(/usr/bin/id -u)"
    fi
    numeric_mode=$((8#$mode))
    if [ $((numeric_mode & 8#002)) -ne 0 ] ||
        { [ "$owner" -ne 0 ] && [ "$owner" != "$allowed" ]; }; then
        printf 'Error: refusing untrusted path (owner or permissions): %s\n' \
            "$path" >&2
        exit 1
    fi
    if [ $((numeric_mode & 8#020)) -ne 0 ]; then
        owner_name="$(/usr/bin/id -nu "$owner" 2>/dev/null || true)"
        group_entry="$(/usr/bin/getent group "$gid" 2>/dev/null || true)"
        group_name="${group_entry%%:*}"
        members="${group_entry##*:}"
        if [ -z "$owner_name" ] ||
            [ "$group_name" != "$owner_name" ] ||
            [ -n "$members" ]; then
            printf 'Error: refusing untrusted path (owner or permissions): %s\n' \
                "$path" >&2
            exit 1
        fi
    fi
}

_nasphotosync_bootstrap_guard() {
    local path="$1"
    local kind="$2"
    local current parent

    _nasphotosync_bootstrap_guard_one "$path" "$kind"
    if [ "$kind" = "dir" ]; then
        current="$path"
    else
        current="${path%/*}"
        if [ -z "$current" ]; then
            current="/"
        fi
    fi
    while :; do
        _nasphotosync_bootstrap_guard_one "$current" dir
        if [ "$current" = "/" ]; then
            break
        fi
        parent="${current%/*}"
        if [ -z "$parent" ]; then
            parent="/"
        fi
        if [ "$parent" = "$current" ]; then
            _nasphotosync_bootstrap_guard_one "/" dir
            break
        fi
        current="$parent"
    done
}

_nasphotosync_bootstrap_guard "$SCRIPT_DIR" dir
_nasphotosync_bootstrap_guard "$SCRIPT_DIR/_install-common.sh" file

# shellcheck source=scripts/_install-common.sh
source "$SCRIPT_DIR/_install-common.sh"

usage() {
    msg diagnose_usage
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
            msg diagnose_unknown_arg "$1" >&2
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
    msg diagnose_monitor_start
    echo
    "$UDEVADM" monitor --environment --udev --subsystem-match=block |
        /usr/bin/grep --line-buffered -E \
            '^(UDEV|ACTION=|DEVNAME=|DEVTYPE=|ID_FS_TYPE=|ID_DRIVE_FLASH_SD=)'
    exit 0
fi

echo "=========================================="
msg diagnose_title
echo "=========================================="
echo

FAILED=0

# 1. 规则文件与语法
msg diagnose_check_rules
if [ ! -f "$RULES_FILE" ]; then
    msg diagnose_rule_missing "$RULES_FILE"
    msg diagnose_install_hint "$SCRIPT_DIR"
    FAILED=1
else
    msg diagnose_rule_exists "$RULES_FILE"
    if [ -x "$UDEVADM" ] && "$UDEVADM" verify --help >/dev/null 2>&1; then
        if "$UDEVADM" verify "$RULES_FILE"; then
            msg diagnose_rule_syntax_ok
        else
            msg diagnose_rule_syntax_fail
            FAILED=1
        fi
    else
        msg diagnose_udev_verify_unsupported
    fi
fi

# 2. 服务文件、语法与解释器路径
msg diagnose_check_service
if [ ! -f "$SERVICE_FILE" ]; then
    msg diagnose_service_missing "$SERVICE_FILE"
    msg diagnose_install_hint "$SCRIPT_DIR"
    FAILED=1
else
    msg diagnose_service_exists "$SERVICE_FILE"
    if [ -x "$SYSTEMD_ANALYZE" ]; then
        if "$SYSTEMD_ANALYZE" verify --man=no --generators=no "$SERVICE_FILE"; then
            msg diagnose_unit_syntax_ok
        else
            msg diagnose_unit_syntax_fail
            FAILED=1
        fi
    else
        msg diagnose_systemd_analyze_missing
    fi

    EXEC_LINE="$(/usr/bin/grep -m1 '^ExecStart=' "$SERVICE_FILE" || true)"
    EXEC_PATH="${EXEC_LINE#ExecStart=}"
    EXEC_PATH="${EXEC_PATH%% *}"
    if [ -n "$EXEC_PATH" ] && [ -x "$EXEC_PATH" ]; then
        msg diagnose_exec_ok "$EXEC_PATH"
    elif [ -n "$EXEC_PATH" ]; then
        msg diagnose_exec_missing "$EXEC_PATH"
        msg diagnose_exec_hint
        FAILED=1
    fi

    if [ -f "$AUTOMOUNT_FILE" ]; then
        msg diagnose_automount_enabled "$AUTOMOUNT_FILE"
        AUTOMOUNT_LINE="$(/usr/bin/grep -m1 '^ExecStartPre=' "$AUTOMOUNT_FILE" || true)"
        AUTOMOUNT_FIELDS=()
        read -r -a AUTOMOUNT_FIELDS <<< "$AUTOMOUNT_LINE"
        AUTOMOUNT_EXEC=""
        for field in "${AUTOMOUNT_FIELDS[@]}"; do
            case "$field" in
                */"$UDEV_HELPER_NAME")
                    AUTOMOUNT_EXEC="$field"
                    ;;
            esac
        done
        if [ -n "$AUTOMOUNT_EXEC" ] && [ -x "$AUTOMOUNT_EXEC" ]; then
            msg diagnose_exec_ok "$AUTOMOUNT_EXEC"
        else
            msg diagnose_exec_missing "$AUTOMOUNT_EXEC"
            FAILED=1
        fi
    else
        msg diagnose_automount_disabled
    fi
fi

# 3. 候选设备
msg diagnose_check_devices
if [ -x "$LSBLK" ]; then
    "$LSBLK" -o NAME,SIZE,FSTYPE,MOUNTPOINT,MODEL,TRAN 2>/dev/null |
        /usr/bin/awk 'NR == 1 || tolower($0) ~ /usb|mmc/' |
        /usr/bin/sed 's/^/  /'
else
    msg diagnose_lsblk_missing
fi

# 未显式指定时，自动选择第一个 USB/mmc 磁盘的第一个分区
if [ -z "$DEVICE" ] && [ -x "$LSBLK" ]; then
    DISK="$("$LSBLK" -d -n -o NAME,TRAN |
        /usr/bin/awk '$2 == "usb" || $2 == "mmc" {print $1; exit}')"
    if [ -n "$DISK" ]; then
        DEVICE="$("$LSBLK" -rno NAME,TYPE "/dev/$DISK" |
            /usr/bin/awk '$2 == "part" {print $1; exit}')"
        if [ -z "$DEVICE" ]; then
            DEVICE="$DISK"
        fi
    fi
fi

# 4. 规则匹配
msg diagnose_check_match
if [ -z "$DEVICE" ]; then
    msg diagnose_no_device
    msg diagnose_manual_device_hint "$0"
elif [ "$EUID" -ne 0 ]; then
    msg diagnose_non_root
    msg diagnose_sudo_hint "$0" "$DEVICE"
elif [ ! -b "/dev/$DEVICE" ]; then
    msg diagnose_device_missing "$DEVICE"
    FAILED=1
else
    msg diagnose_target_device "$DEVICE"
    SYSPATH="$("$UDEVADM" info -q path -n "/dev/$DEVICE" 2>/dev/null || true)"
    if [ -z "$SYSPATH" ]; then
        msg diagnose_syspath_fail
        FAILED=1
    elif OUTPUT="$("$UDEVADM" test "$SYSPATH" 2>&1)"; then
        if /usr/bin/grep -q 'SYSTEMD_WANTS=nas-photosync-trigger@' <<<"$OUTPUT"; then
            msg diagnose_rule_hit
        else
            msg diagnose_rule_miss
            msg diagnose_rule_miss_reasons
            msg diagnose_rule_miss_cmd "$SYSPATH"
        fi
    else
        msg diagnose_udevadm_fail
    fi
fi

echo
echo "=========================================="
if [ "$FAILED" -ne 0 ]; then
    msg diagnose_failed_summary
    exit 1
fi
msg diagnose_done
echo "=========================================="
echo
msg diagnose_monitor_hint
echo "  sudo $SCRIPT_DIR/diagnose-udev.sh --monitor"
msg diagnose_log_hint
echo "  sudo journalctl -u 'nas-photosync-trigger@*' -f"
