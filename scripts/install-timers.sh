#!/bin/bash
# SnapSync 定时维护任务安装脚本
#
# 安装并启用两个 systemd timer：
#   - snapsync-reconcile.timer：每天 03:00 执行 reconcile
#   - snapsync-audit.timer：每周一 04:00 执行 audit --hash
#
# 定时任务与插卡同步共用本地 flock：
#   - 插卡同步遇到其他任务时快速失败；
#   - 维护任务会等待同步结束后再执行。

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
UNIT_DIR="/etc/systemd/system"

RECONCILE_SERVICE="snapsync-reconcile.service"
RECONCILE_TIMER="snapsync-reconcile.timer"
AUDIT_SERVICE="snapsync-audit.service"
AUDIT_TIMER="snapsync-audit.timer"

echo "=========================================="
echo "SnapSync 定时维护任务安装程序"
echo "=========================================="
echo

if [ "$EUID" -ne 0 ]; then
    echo "错误：此脚本需要 root 权限运行"
    echo "请使用 sudo 运行：sudo $0"
    exit 1
fi

RUN_USER="${SUDO_USER:-user}"
if [ "$RUN_USER" = "root" ]; then
    echo "错误：请以普通用户身份通过 sudo 运行，而不是直接以 root 登录运行"
    exit 1
fi

RUN_HOME="$(getent passwd "$RUN_USER" | cut -d: -f6)"
RUN_GROUP="$(id -gn "$RUN_USER")"
VENV_PY="$PROJECT_DIR/.venv/bin/python"

if [ -z "$RUN_HOME" ]; then
    echo "错误：找不到用户 $RUN_USER 的主目录"
    exit 1
fi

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

# 把单元文件中的默认路径/用户替换为当前项目与运行用户，
# 这样项目目录不是 @PROJECT_DIR@ 时也能正确安装。
install_unit() {
    local source="$1"
    local name
    name="$(basename "$source")"
    sed \
        -e "s|@PROJECT_DIR@|$PROJECT_DIR|g" \
        -e "s|^User=@RUN_USER@$|User=$RUN_USER|" \
        -e "s|^Group=@RUN_GROUP@$|Group=$RUN_GROUP|" \
        -e "s|HOME=@RUN_HOME@|HOME=$RUN_HOME|" \
        "$source" > "$UNIT_DIR/$name"
    chmod 644 "$UNIT_DIR/$name"
    echo "  ✓ 已安装 $UNIT_DIR/$name"
}

echo "[1/3] 安装 systemd 单元..."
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
echo "当前定时器状态："
systemctl list-timers --all 'snapsync-*' --no-pager || true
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
