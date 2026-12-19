#!/bin/bash
# NAS PhotoSync 定时维护任务卸载脚本
#
# 停止并禁用 reconcile/audit 定时器，删除已安装的 systemd 单元。
# 不会删除账本、照片、缓存或日志。

set -euo pipefail
PATH="/usr/sbin:/usr/bin:/sbin:/bin"
export PATH

SCRIPT_DIR="$(cd "$(/usr/bin/dirname "${BASH_SOURCE[0]}")" && pwd -P)"
UNIT_DIR="/etc/systemd/system"

RECONCILE_SERVICE="nas-photosync-reconcile.service"
RECONCILE_TIMER="nas-photosync-reconcile.timer"
AUDIT_SERVICE="nas-photosync-audit.service"
AUDIT_TIMER="nas-photosync-audit.timer"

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
msg uninstall_timers_title
echo "=========================================="
echo

nasphotosync_require_root

msg uninstall_timers_step1
/usr/bin/systemctl disable --now "$RECONCILE_TIMER" "$AUDIT_TIMER" 2>/dev/null || true
msg uninstall_timers_stopped
echo

msg uninstall_timers_step2
for unit in \
    "$RECONCILE_SERVICE" \
    "$RECONCILE_TIMER" \
    "$AUDIT_SERVICE" \
    "$AUDIT_TIMER"; do
    /usr/bin/rm -f -- "$UNIT_DIR/$unit"
    msg uninstall_timers_deleted "$UNIT_DIR/$unit"
done
echo

msg uninstall_timers_step3
/usr/bin/systemctl daemon-reload
msg uninstall_timers_reloaded
echo
msg uninstall_timers_done
