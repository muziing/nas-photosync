#!/bin/bash
# NAS PhotoSync udev 规则安装脚本
#
# 安装 udev 规则与 systemd 触发服务，并按当前项目路径、运行用户渲染
# 服务模板，避免把开发机路径原样带到其他环境。

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
RULES_DIR="/etc/udev/rules.d"
UNIT_DIR="/etc/systemd/system"

# shellcheck source=scripts/_install-common.sh
source "$SCRIPT_DIR/_install-common.sh"

echo "=========================================="
echo "NAS PhotoSync udev 规则安装程序"
echo "=========================================="
echo

nasphotosync_require_root
nasphotosync_resolve_run_user

for source in "$SCRIPT_DIR/99-nas-photosync.rules" "$SCRIPT_DIR/nas-photosync-trigger@.service"; do
    if [ ! -f "$source" ]; then
        echo "错误：缺少安装文件 $source"
        exit 1
    fi
done

# 安装 udev 规则
echo "[1/3] 安装 udev 规则..."
mkdir -p "$RULES_DIR"
install -m 644 "$SCRIPT_DIR/99-nas-photosync.rules" "$RULES_DIR/99-nas-photosync.rules"
echo "  ✓ 已安装到 $RULES_DIR/99-nas-photosync.rules"

# 安装并渲染 systemd 服务
echo "[2/3] 安装 systemd 服务..."
mkdir -p "$UNIT_DIR"
nasphotosync_render_unit \
    "$SCRIPT_DIR/nas-photosync-trigger@.service" \
    "$UNIT_DIR/nas-photosync-trigger@.service" \
    "$PROJECT_DIR"
systemctl daemon-reload
echo "  ✓ 已安装到 $UNIT_DIR/nas-photosync-trigger@.service"
echo "  ✓ 运行用户: $RUN_USER ($RUN_HOME)"

# 重新加载 udev 规则
echo "[3/3] 重新加载 udev 规则..."
udevadm control --reload-rules
echo "  ✓ udev 规则已重新加载"

echo
echo "=========================================="
echo "安装完成！"
echo "=========================================="
echo
echo "下一步操作："
echo "1. 拔出当前插入的相机 SD 卡或读卡器"
echo "2. 等待 3 秒"
echo "3. 重新插入相机 SD 卡或读卡器"
echo "4. 观察日志：sudo journalctl -u nas-photosync-trigger@* -f"
echo
echo "或者运行诊断脚本验证："
echo "  sudo $SCRIPT_DIR/diagnose-udev.sh"
echo
echo "如需每日对账和每周全量审计，另行安装定时器："
echo "  sudo $SCRIPT_DIR/install-timers.sh"
