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
echo "NAS PhotoSync 定时维护任务安装程序"
echo "=========================================="
echo

nasphotosync_require_root
nasphotosync_resolve_run_user

VENV_PY="$PROJECT_DIR/.venv/bin/python"

if [ ! -x "$VENV_PY" ]; then
    echo "错误：未找到可执行的虚拟环境 Python：$VENV_PY"
    echo "请先在项目目录运行：uv sync"
    exit 1
fi

for unit in \
    "$SCRIPT_DIR/$RECONCILE_SERVICE" \
    "$SCRIPT_DIR/$RECONCILE_TIMER" \
    "$SCRIPT_DIR/$AUDIT_SERVICE" \
    "$SCRIPT_DIR/$AUDIT_TIMER"; do
    if [ ! -f "$unit" ]; then
        echo "错误：缺少单元文件 $unit"
        exit 1
    fi
done

# 渲染单元模板并安装到 systemd 目录
install_unit() {
    local source="$1"
    local name
    name="$(basename "$source")"
    nasphotosync_render_unit "$source" "$UNIT_DIR/$name" "$PROJECT_DIR"
    echo "  ✓ 已安装 $UNIT_DIR/$name"
}

echo "[1/3] 安装 systemd 单元..."
mkdir -p "$UNIT_DIR"
install_unit "$SCRIPT_DIR/$RECONCILE_SERVICE"
install_unit "$SCRIPT_DIR/$RECONCILE_TIMER"
install_unit "$SCRIPT_DIR/$AUDIT_SERVICE"
install_unit "$SCRIPT_DIR/$AUDIT_TIMER"
echo

echo "[2/3] 重新加载 systemd..."
systemctl daemon-reload
echo "  ✓ daemon-reload 完成"
echo

echo "[3/3] 启用并启动定时器..."
systemctl enable --now "$RECONCILE_TIMER" "$AUDIT_TIMER"
echo "  ✓ 已启用 $RECONCILE_TIMER 和 $AUDIT_TIMER"
echo

echo "=========================================="
echo "安装完成！"
echo "=========================================="
echo
echo "运行用户: $RUN_USER ($RUN_HOME)"
echo
echo "当前定时器状态："
systemctl list-timers --all 'nas-photosync-*' --no-pager || true
echo
echo "手动触发一次对账："
echo "  sudo systemctl start $RECONCILE_SERVICE"
echo "查看对账日志："
echo "  sudo journalctl -u ${RECONCILE_SERVICE%.service} -n 100 --no-pager"
echo
echo "手动触发全量哈希审计："
echo "  sudo systemctl start $AUDIT_SERVICE"
echo "查看审计日志："
echo "  sudo journalctl -u ${AUDIT_SERVICE%.service} -n 100 --no-pager"
echo
echo "停止并禁用定时器："
echo "  sudo $SCRIPT_DIR/uninstall-timers.sh"
