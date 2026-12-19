#!/bin/bash
# NAS PhotoSync udev 规则安装脚本
#
# 安装 udev 规则与 systemd 触发服务，并按当前项目路径、运行用户渲染
# 服务模板，避免把开发机路径原样带到其他环境。
# 传入 --automount 时额外安装 root 所有的独立挂载 helper 与只读自动挂载/
# 卸载 drop-in；root 前缀使用干净 PATH，不执行用户可写目录中的 Python。

set -euo pipefail
PATH="/usr/sbin:/usr/bin:/sbin:/bin"
export PATH

SCRIPT_DIR="$(cd "$(/usr/bin/dirname "${BASH_SOURCE[0]}")" && pwd -P)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd -P)"
RULES_DIR="/etc/udev/rules.d"
UNIT_DIR="/etc/systemd/system"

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
HELPER_SOURCE="$TEMPLATE_ROOT/platforms/mounting.py"

echo "=========================================="
msg install_udev_title
echo "=========================================="
echo

nasphotosync_require_root
nasphotosync_resolve_run_user

# 不带 --automount 升级重装时，也检测旧的 root 执行 drop-in 并自动迁移
LEGACY_DROPIN=0
if [ "$AUTOMOUNT" -eq 0 ] && [ -f "$DROPIN_FILE" ]; then
    if nasphotosync_dropin_is_unsafe "$DROPIN_FILE"; then
        LEGACY_DROPIN=1
    fi
fi

REQUIRED_FILES=(
    "$RULE_TEMPLATE"
    "$TRIGGER_TEMPLATE"
)
if [ "$AUTOMOUNT" -eq 1 ] || [ "$LEGACY_DROPIN" -eq 1 ]; then
    REQUIRED_FILES+=("$DROPIN_TEMPLATE" "$HELPER_SOURCE")
fi

for source in "${REQUIRED_FILES[@]}"; do
    if [ ! -f "$source" ]; then
        msg install_udev_missing_file "$source"
        exit 1
    fi
    nasphotosync_assert_trusted_file "$source"
done

# 安装 udev 规则
msg install_udev_step1
/usr/bin/mkdir -p -- "$RULES_DIR"
/usr/bin/install -m 644 -- "$RULE_TEMPLATE" "$RULES_DIR/99-nas-photosync.rules"
msg install_udev_installed_rule "$RULES_DIR/99-nas-photosync.rules"

# 安装并渲染 systemd 服务
msg install_udev_step2
/usr/bin/mkdir -p -- "$UNIT_DIR"
nasphotosync_render_unit \
    "$TRIGGER_TEMPLATE" \
    "$UNIT_DIR/nas-photosync-trigger@.service" \
    "$PROJECT_DIR"
msg install_udev_installed_unit "$UNIT_DIR/nas-photosync-trigger@.service"

if [ "$AUTOMOUNT" -eq 1 ] || [ "$LEGACY_DROPIN" -eq 1 ]; then
    nasphotosync_install_udev_helper "$HELPER_SOURCE"
    msg install_udev_installed_helper "$UDEV_HELPER_PATH"
    /usr/bin/mkdir -p -- "$DROPIN_DIR"
    if [ "$LEGACY_DROPIN" -eq 1 ] && [ -f "$DROPIN_FILE" ]; then
        BACKUP_FILE="${DROPIN_FILE}.bak.$(/usr/bin/date '+%Y%m%d-%H%M%S')"
        /usr/bin/cp -p -- "$DROPIN_FILE" "$BACKUP_FILE"
    fi
    nasphotosync_render_unit \
        "$DROPIN_TEMPLATE" \
        "$DROPIN_FILE" \
        "$PROJECT_DIR"
    if [ "$LEGACY_DROPIN" -eq 1 ]; then
        msg install_udev_migrated_legacy_dropin "$DROPIN_FILE"
    else
        msg install_udev_installed_automount "$DROPIN_FILE"
    fi
fi

/usr/bin/systemctl daemon-reload
msg install_udev_run_user "$RUN_USER" "$RUN_HOME"

# 重新加载 udev 规则
msg install_udev_step3
/usr/bin/udevadm control --reload-rules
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
