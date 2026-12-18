#!/bin/bash
# NAS PhotoSync udev 规则安装脚本
#
# 安装 udev 规则与 systemd 触发服务，并按当前项目路径、运行用户渲染
# 服务模板，避免把开发机路径原样带到其他环境。
# 传入 --automount 时额外安装只读自动挂载/卸载 drop-in。

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
RULES_DIR="/etc/udev/rules.d"
UNIT_DIR="/etc/systemd/system"

# shellcheck source=scripts/_install-common.sh
source "$SCRIPT_DIR/_install-common.sh"

AUTOMOUNT=0
while [ "$#" -gt 0 ]; do
    case "$1" in
        --automount)
            AUTOMOUNT=1
            shift
            ;;
        -h | --help)
            msg install_udev_usage
            exit 0
            ;;
        *)
            msg install_udev_unknown_option "$1" >&2
            exit 2
            ;;
    esac
done

TEMPLATE_ROOT="$(nasphotosync_template_root "$PROJECT_DIR")"
RULE_TEMPLATE="$TEMPLATE_ROOT/udev/99-nas-photosync.rules"
TRIGGER_TEMPLATE="$TEMPLATE_ROOT/systemd/nas-photosync-trigger@.service"
DROPIN_DIR="$UNIT_DIR/nas-photosync-trigger@.service.d"
DROPIN_FILE="$DROPIN_DIR/50-automount.conf"
DROPIN_TEMPLATE="$TEMPLATE_ROOT/systemd/nas-photosync-trigger@.service.d/50-automount.conf"

echo "=========================================="
msg install_udev_title
echo "=========================================="
echo

nasphotosync_require_root
nasphotosync_resolve_run_user

REQUIRED_FILES=(
    "$RULE_TEMPLATE"
    "$TRIGGER_TEMPLATE"
)
if [ "$AUTOMOUNT" -eq 1 ]; then
    REQUIRED_FILES+=("$DROPIN_TEMPLATE")
fi

for source in "${REQUIRED_FILES[@]}"; do
    if [ ! -f "$source" ]; then
        msg install_udev_missing_file "$source"
        exit 1
    fi
done

# 安装 udev 规则
msg install_udev_step1
mkdir -p "$RULES_DIR"
install -m 644 "$RULE_TEMPLATE" "$RULES_DIR/99-nas-photosync.rules"
msg install_udev_installed_rule "$RULES_DIR/99-nas-photosync.rules"

# 安装并渲染 systemd 服务
msg install_udev_step2
mkdir -p "$UNIT_DIR"
nasphotosync_render_unit \
    "$TRIGGER_TEMPLATE" \
    "$UNIT_DIR/nas-photosync-trigger@.service" \
    "$PROJECT_DIR"
msg install_udev_installed_unit "$UNIT_DIR/nas-photosync-trigger@.service"

if [ "$AUTOMOUNT" -eq 1 ]; then
    mkdir -p "$DROPIN_DIR"
    nasphotosync_render_unit \
        "$DROPIN_TEMPLATE" \
        "$DROPIN_FILE" \
        "$PROJECT_DIR"
    msg install_udev_installed_automount "$DROPIN_FILE"
fi

systemctl daemon-reload
msg install_udev_run_user "$RUN_USER" "$RUN_HOME"

# 重新加载 udev 规则
msg install_udev_step3
udevadm control --reload-rules
msg install_udev_reloaded

echo
echo "=========================================="
msg install_udev_done
echo "=========================================="
echo
msg install_udev_next_title
msg install_udev_next_1
msg install_udev_next_2
msg install_udev_next_3
msg install_udev_next_4
echo
msg install_udev_alt_diagnose
msg install_udev_diagnose_cmd "$SCRIPT_DIR"
echo
msg install_udev_timers_hint
msg install_udev_timers_cmd "$SCRIPT_DIR"
