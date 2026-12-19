#!/bin/bash
# NAS PhotoSync udev 规则卸载脚本
#
# 从系统中移除 udev 规则、systemd 触发服务、可选的自动挂载 drop-in 与
# root 所有的受保护挂载 helper。不会删除项目文件、照片、账本或缓存，
# 也不会清理系统 journal。

set -euo pipefail
PATH="/usr/sbin:/usr/bin:/sbin:/bin"
export PATH

SCRIPT_DIR="$(cd "$(/usr/bin/dirname "${BASH_SOURCE[0]}")" && pwd -P)"
RULES_FILE="/etc/udev/rules.d/99-nas-photosync.rules"
UNIT_FILE="/etc/systemd/system/nas-photosync-trigger@.service"
DROPIN_DIR="/etc/systemd/system/nas-photosync-trigger@.service.d"
DROPIN_FILE="$DROPIN_DIR/50-automount.conf"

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

echo "=========================================="
msg uninstall_udev_title
echo "=========================================="
echo

nasphotosync_require_root

# 停止所有正在运行的 NAS PhotoSync 服务
msg uninstall_udev_step1
/usr/bin/systemctl stop 'nas-photosync-trigger@*' 2>/dev/null || true
msg uninstall_udev_stopped

# 移除 systemd 服务
msg uninstall_udev_step2
if [ -f "$UNIT_FILE" ]; then
    /usr/bin/rm -f -- "$UNIT_FILE"
    /usr/bin/systemctl daemon-reload
    msg uninstall_udev_removed
else
    msg uninstall_udev_file_missing
fi

if [ -f "$DROPIN_FILE" ]; then
    /usr/bin/rm -f -- "$DROPIN_FILE"
    /usr/bin/rmdir -- "$DROPIN_DIR" 2>/dev/null || true
    /usr/bin/systemctl daemon-reload
    msg uninstall_udev_dropin_removed
else
    msg uninstall_udev_dropin_missing
fi

if [ -L "$UDEV_HELPER_DIR" ]; then
    msg common_untrusted_path "$UDEV_HELPER_DIR"
    exit 1
fi
if [ -f "$UDEV_HELPER_PATH" ] && [ ! -L "$UDEV_HELPER_PATH" ]; then
    /usr/bin/rm -f -- "$UDEV_HELPER_PATH"
    /usr/bin/rmdir -- "$UDEV_HELPER_DIR" 2>/dev/null || true
    msg uninstall_udev_helper_removed
elif [ -e "$UDEV_HELPER_PATH" ] || [ -L "$UDEV_HELPER_PATH" ]; then
    msg common_untrusted_path "$UDEV_HELPER_PATH"
    exit 1
else
    msg uninstall_udev_helper_missing
fi

# 移除 udev 规则
msg uninstall_udev_step3
if [ -f "$RULES_FILE" ]; then
    /usr/bin/rm -f -- "$RULES_FILE"
    /usr/bin/udevadm control --reload-rules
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
