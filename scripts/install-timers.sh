#!/bin/bash
# NAS PhotoSync 定时维护任务安装脚本
#
# 安装并启用两个 systemd timer：
#   - nas-photosync-reconcile.timer：每天 03:00 执行 reconcile
#   - nas-photosync-audit.timer：每周一 04:00 执行 audit --hash
#
# 定时任务与插卡同步共用本地 flock：
#   - 插卡同步遇到其他任务时快速失败；
#   - 维护任务会等待同步结束后再执行。
#
# 单元模板中的项目路径、用户、组和 HOME 会按当前环境替换。

set -euo pipefail
PATH="/usr/sbin:/usr/bin:/sbin:/bin"
export PATH

SCRIPT_DIR="$(cd "$(/usr/bin/dirname "${BASH_SOURCE[0]}")" && pwd -P)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd -P)"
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
msg install_timers_title
echo "=========================================="
echo

nasphotosync_require_root
nasphotosync_resolve_run_user

VENV_PY="$PROJECT_DIR/.venv/bin/python"
TEMPLATE_DIR="$(nasphotosync_template_root "$PROJECT_DIR")/systemd"

if [ ! -x "$VENV_PY" ]; then
    msg install_timers_venv_missing "$VENV_PY"
    msg install_timers_uv_sync_hint
    exit 1
fi

for unit in \
    "$TEMPLATE_DIR/$RECONCILE_SERVICE" \
    "$TEMPLATE_DIR/$RECONCILE_TIMER" \
    "$TEMPLATE_DIR/$AUDIT_SERVICE" \
    "$TEMPLATE_DIR/$AUDIT_TIMER"; do
    if [ ! -f "$unit" ]; then
        msg install_timers_missing_unit "$unit"
        exit 1
    fi
    nasphotosync_assert_trusted_file "$unit"
done

# 渲染单元模板并安装到 systemd 目录
install_unit() {
    local source="$1"
    local name
    name="$(/usr/bin/basename "$source")"
    nasphotosync_render_unit "$source" "$UNIT_DIR/$name" "$PROJECT_DIR"
    msg install_timers_installed_unit "$UNIT_DIR/$name"
}

msg install_timers_step1
/usr/bin/mkdir -p -- "$UNIT_DIR"
install_unit "$TEMPLATE_DIR/$RECONCILE_SERVICE"
install_unit "$TEMPLATE_DIR/$RECONCILE_TIMER"
install_unit "$TEMPLATE_DIR/$AUDIT_SERVICE"
install_unit "$TEMPLATE_DIR/$AUDIT_TIMER"
echo

msg install_timers_step2
/usr/bin/systemctl daemon-reload
msg install_timers_daemon_reloaded
echo

msg install_timers_step3
/usr/bin/systemctl enable --now "$RECONCILE_TIMER" "$AUDIT_TIMER"
msg install_timers_enabled "$RECONCILE_TIMER" "$AUDIT_TIMER"
echo

echo "=========================================="
msg install_timers_done
echo "=========================================="
echo
msg install_timers_run_user "$RUN_USER" "$RUN_HOME"
echo
msg install_timers_status_title
/usr/bin/systemctl list-timers --all 'nas-photosync-*' --no-pager || true
echo
msg install_timers_trigger_reconcile
msg install_timers_reconcile_cmd "$RECONCILE_SERVICE"
msg install_timers_reconcile_log
msg install_timers_journal_cmd "${RECONCILE_SERVICE%.service}"
echo
msg install_timers_trigger_audit
msg install_timers_audit_cmd "$AUDIT_SERVICE"
msg install_timers_audit_log
msg install_timers_journal_cmd "${AUDIT_SERVICE%.service}"
echo
msg install_timers_stop
msg install_timers_uninstall_cmd "$SCRIPT_DIR"
