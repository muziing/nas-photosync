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

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
UNIT_DIR="/etc/systemd/system"

RECONCILE_SERVICE="nas-photosync-reconcile.service"
RECONCILE_TIMER="nas-photosync-reconcile.timer"
AUDIT_SERVICE="nas-photosync-audit.service"
AUDIT_TIMER="nas-photosync-audit.timer"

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
done

# 渲染单元模板并安装到 systemd 目录
install_unit() {
    local source="$1"
    local name
    name="$(basename "$source")"
    nasphotosync_render_unit "$source" "$UNIT_DIR/$name" "$PROJECT_DIR"
    msg install_timers_installed_unit "$UNIT_DIR/$name"
}

msg install_timers_step1
mkdir -p "$UNIT_DIR"
install_unit "$TEMPLATE_DIR/$RECONCILE_SERVICE"
install_unit "$TEMPLATE_DIR/$RECONCILE_TIMER"
install_unit "$TEMPLATE_DIR/$AUDIT_SERVICE"
install_unit "$TEMPLATE_DIR/$AUDIT_TIMER"
echo

msg install_timers_step2
systemctl daemon-reload
msg install_timers_daemon_reloaded
echo

msg install_timers_step3
systemctl enable --now "$RECONCILE_TIMER" "$AUDIT_TIMER"
msg install_timers_enabled "$RECONCILE_TIMER" "$AUDIT_TIMER"
echo

echo "=========================================="
msg install_timers_done
echo "=========================================="
echo
msg install_timers_run_user "$RUN_USER" "$RUN_HOME"
echo
msg install_timers_status_title
systemctl list-timers --all 'nas-photosync-*' --no-pager || true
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
