#!/bin/bash
# NAS PhotoSync 安装脚本公共函数
#
# 本文件只提供函数，不直接执行安装逻辑；由 install-udev.sh、
# install-timers.sh、uninstall-*.sh 与 diagnose-udev.sh 通过 source 引入，
# 避免多套脚本各自维护路径替换与信任校验逻辑。
#
# 安全约定：本文件可能被 root 加载；调用脚本必须先校验本文件与脚本目录的
# 所有者/权限，本文件在 source _i18n.sh 之前也会校验消息目录。

# 只允许 root 或安装用户（sudo 调用时的 SUDO_USER）拥有源码文件与模板，
# 且必须拒绝其他用户可写；组可写只在本机私有主组（组名等于属主名且无
# 其他成员）时允许，以兼容 umask 002 的普通开发检出。
_nasphotosync_untrusted_error() {
    local path="$1"
    if declare -F msg >/dev/null 2>&1; then
        msg common_untrusted_path "$path" >&2
    else
        printf 'Error: refusing to use untrusted path (owner or permissions): %s\n' \
            "$path" >&2
    fi
    exit 1
}

_nasphotosync_owner_allowed() {
    local uid="$1" allowed_user current
    if [ "$uid" = "0" ]; then
        return 0
    fi
    if [ "$EUID" -eq 0 ]; then
        if [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != "root" ]; then
            allowed_user="$(/usr/bin/id -u -- "$SUDO_USER" 2>/dev/null || true)"
            if [ -n "$allowed_user" ] && [ "$uid" = "$allowed_user" ]; then
                return 0
            fi
        fi
    else
        current="$(/usr/bin/id -u)"
        if [ "$uid" = "$current" ]; then
            return 0
        fi
    fi
    return 1
}

_nasphotosync_mode_allowed() {
    local owner_uid="$1" group_gid="$2" mode="$3"
    local owner_name group_entry group_name members
    local numeric_mode=$((8#$mode))
    if [ $((numeric_mode & 8#002)) -ne 0 ]; then
        return 1
    fi
    if [ $((numeric_mode & 8#020)) -eq 0 ]; then
        return 0
    fi
    owner_name="$(/usr/bin/id -nu "$owner_uid" 2>/dev/null || true)"
    group_entry="$(/usr/bin/getent group "$group_gid" 2>/dev/null || true)"
    group_name="${group_entry%%:*}"
    members="${group_entry##*:}"
    if [ -n "$owner_name" ] &&
        [ "$group_name" = "$owner_name" ] &&
        [ -z "$members" ]; then
        return 0
    fi
    return 1
}

nasphotosync_assert_trusted_file() {
    local path="$1" owner gid mode
    if [ ! -f "$path" ] || [ -L "$path" ]; then
        _nasphotosync_untrusted_error "$path"
    fi
    owner="$(/usr/bin/stat -c '%u' -- "$path")" ||
        _nasphotosync_untrusted_error "$path"
    gid="$(/usr/bin/stat -c '%g' -- "$path")" ||
        _nasphotosync_untrusted_error "$path"
    mode="$(/usr/bin/stat -c '%a' -- "$path")" ||
        _nasphotosync_untrusted_error "$path"
    if ! _nasphotosync_owner_allowed "$owner" ||
        ! _nasphotosync_mode_allowed "$owner" "$gid" "$mode"; then
        _nasphotosync_untrusted_error "$path"
    fi
}

nasphotosync_assert_trusted_dir() {
    local path="$1" owner gid mode
    if [ ! -d "$path" ] || [ -L "$path" ]; then
        _nasphotosync_untrusted_error "$path"
    fi
    owner="$(/usr/bin/stat -c '%u' -- "$path")" ||
        _nasphotosync_untrusted_error "$path"
    gid="$(/usr/bin/stat -c '%g' -- "$path")" ||
        _nasphotosync_untrusted_error "$path"
    mode="$(/usr/bin/stat -c '%a' -- "$path")" ||
        _nasphotosync_untrusted_error "$path"
    if ! _nasphotosync_owner_allowed "$owner" ||
        ! _nasphotosync_mode_allowed "$owner" "$gid" "$mode"; then
        _nasphotosync_untrusted_error "$path"
    fi
}

# 校验路径自身（目录或文件）及其所有祖先目录的所有者/权限
#
# 共享仓库中父目录可写时，其他用户可在校验后重命名替换 scripts 目录再触发
# source；这里从路径所在目录逐级校验到 /，拒绝非私有组/他人可写或属主不可信。
#
# 参数：
#   $1 文件或目录路径
nasphotosync_assert_trusted_ancestors() {
    local path="$1"
    local current parent
    if [ -d "$path" ] && [ ! -L "$path" ]; then
        current="$path"
    else
        current="${path%/*}"
        if [ -z "$current" ]; then
            current="/"
        fi
    fi
    while :; do
        nasphotosync_assert_trusted_dir "$current"
        if [ "$current" = "/" ]; then
            break
        fi
        parent="${current%/*}"
        if [ -z "$parent" ]; then
            parent="/"
        fi
        if [ "$parent" = "$current" ]; then
            nasphotosync_assert_trusted_dir "/"
            break
        fi
        current="$parent"
    done
}

# 判断已有 automount drop-in 是否包含旧版 root 执行路径
#
# 兼容旧版本生成的 `ExecStartPre=+<用户 CLI> system udev-mount %i` 以及
# root 前缀引用用户可写目录（.venv、/home、/root、/tmp 等）的情况；安全的
# 非 root 自定义指令或固定 root helper 行不会被误判。
#
# 参数：
#   $1 drop-in 文件路径
# 返回：
#   0 表示需要迁移重写，1 表示安全/无需处理
nasphotosync_dropin_is_unsafe() {
    local file="$1" helper_regex
    if /usr/bin/grep -Eq \
        '^[[:space:]]*Exec[A-Za-z]*=[[:space:]]*\+.*(system udev-(mount|unmount)|/\.venv/|/home/|/root/|/tmp/|/var/tmp/)' \
        "$file"; then
        return 0
    fi
    # SEC-03 版本的受保护 helper 调用未传入运行用户/组，需要迁移重写为
    # 带 uid/gid/umask=077 权限隔离的新格式（新格式行尾为用户组参数）。
    helper_regex="$(printf '%s' "$UDEV_HELPER_PATH" |
        /usr/bin/sed -e 's/[][\.^$*+?(){}|]/\\&/g')"
    if /usr/bin/grep -Eq \
        "^[[:space:]]*Exec[A-Za-z]*=[[:space:]]*\\+.*${helper_regex}[[:space:]]+mount[[:space:]]+%i[[:space:]]*$" \
        "$file"; then
        return 0
    fi
    return 1
}

# 允许单独 source 本文件（例如测试）时自动推断脚本目录
if [ -z "${SCRIPT_DIR:-}" ]; then
    _script_path="${BASH_SOURCE[0]}"
    case "$_script_path" in
        */*) SCRIPT_DIR="${_script_path%/*}" ;;
        *) SCRIPT_DIR="." ;;
    esac
    SCRIPT_DIR="$(cd "$SCRIPT_DIR" && pwd -P)"
    unset _script_path
fi

# 内置辅助命令安装位置；正式安装由 root 复制并校验属主/权限
UDEV_HELPER_DIR="/usr/libexec/nas-photosync"
UDEV_HELPER_NAME="nas-photosync-udev-helper"
UDEV_HELPER_PATH="$UDEV_HELPER_DIR/$UDEV_HELPER_NAME"

# 在加载消息目录前先校验脚本目录、父目录链与语言文件，避免 root 执行被替换的文件
nasphotosync_assert_trusted_ancestors "$SCRIPT_DIR"
nasphotosync_assert_trusted_dir "$SCRIPT_DIR"
nasphotosync_assert_trusted_file "$SCRIPT_DIR/_i18n.sh"
nasphotosync_assert_trusted_ancestors "$SCRIPT_DIR/i18n"
nasphotosync_assert_trusted_dir "$SCRIPT_DIR/i18n"
nasphotosync_assert_trusted_file "$SCRIPT_DIR/i18n/en.sh"
nasphotosync_assert_trusted_file "$SCRIPT_DIR/i18n/zh-Hans.sh"

# shellcheck source=scripts/_i18n.sh
source "$SCRIPT_DIR/_i18n.sh"
nasphotosync_i18n_init "$SCRIPT_DIR"

# 检查是否以 root 权限运行
#
# 退出码：
#   0 表示是 root；否则打印提示并以 1 退出。
nasphotosync_require_root() {
    if [ "$EUID" -ne 0 ]; then
        msg common_root_required
        msg common_run_with_sudo "$0"
        exit 1
    fi
}

# 解析运行用户及其主目录、主组
#
# 通过 sudo 调用时使用 SUDO_USER。直接以 root 登录运行、或无法确定普通
# 用户时直接报错，避免把 systemd 服务安装到错误用户下。
#
# 执行后设置全局变量：
#   RUN_USER  - 运行用户
#   RUN_HOME  - 用户主目录
#   RUN_GROUP - 用户主组
nasphotosync_resolve_run_user() {
    RUN_USER="${SUDO_USER:-}"
    if [ -z "$RUN_USER" ] || [ "$RUN_USER" = "root" ]; then
        msg common_require_non_root
        exit 1
    fi

    RUN_HOME="$(/usr/bin/getent passwd "$RUN_USER" | /usr/bin/cut -d: -f6)" ||
        RUN_HOME=""
    RUN_GROUP="$(/usr/bin/id -gn "$RUN_USER")" || RUN_GROUP=""

    if [ -z "$RUN_HOME" ] || [ ! -d "$RUN_HOME" ]; then
        msg common_home_not_found "$RUN_USER"
        exit 1
    fi
}

# 返回包内系统集成模板根目录
#
# 模板唯一来源是包内 src/nas_photosync/；源码安装脚本直接读取同一份
# udev/systemd 模板，避免 scripts/ 与包内副本漂移。
#
# 参数：
#   $1 项目根目录
# 输出：
#   <项目根目录>/src/nas_photosync
nasphotosync_template_root() {
    local project_dir="$1"
    printf '%s/src/nas_photosync\n' "$project_dir"
}

# 转义 sed 替换文本中的特殊字符
#
# 使用 | 作为分隔符；反斜杠、& 和分隔符本身需要转义，避免项目路径或
# 用户信息中的特殊字符破坏模板替换。
#
# 参数：
#   $1 待转义文本
# 输出：
#   可安全放入 sed 替换段的文本
nasphotosync_escape_sed_replacement() {
    printf '%s' "$1" | /usr/bin/sed -e 's/[\\&|]/\\&/g'
}

# 判断文本是否包含 ASCII/C1 控制字符
#
# 使用 C locale 下的显式字节范围：ASCII 0x01-0x1f、DEL 0x7f 与 UTF-8
# C1 控制字符 U+0080-U+009F（C2 80-C2 9F），不依赖 locale 的 [:cntrl:]。
#
# 参数：
#   $1 待检查文本
# 返回：
#   0 表示包含控制字符
nasphotosync_has_control_char() {
    local value="$1"
    local LC_ALL=C
    if [[ "$value" == *[$'\x01'-$'\x1f'$'\x7f']* ]]; then
        return 0
    fi
    if [[ "$value" == *$'\xc2'[$'\x80'-$'\x9f']* ]]; then
        return 0
    fi
    return 1
}

# 校验并转义写入 systemd 单元的占位符取值
#
# 拒绝换行、NUL 与其他控制字符，避免向单元注入额外指令；字面量 % 转义为 %%
# 防止被 systemd 当作说明符展开。
#
# 参数：
#   $1 原始文本
#   $2 占位符名称（用于报错）
# 输出：
#   可安全替换进模板的文本
nasphotosync_sanitize_systemd_value() {
    local value="$1"
    local token="$2"
    if nasphotosync_has_control_char "$value"; then
        msg common_invalid_template_value "$token" >&2
        return 1
    fi
    printf '%s' "${value//%/%%}"
}

# 将单元模板渲染到目标路径
#
# 把模板中的占位符替换为当前环境：
#   @CLI_COMMAND@  -> 项目虚拟环境 Python 运行 nasphotosync 的完整命令
#   @CLI_BIN_DIR@  -> 项目虚拟环境 bin 目录
#   @RUN_USER@     -> 运行用户
#   @RUN_GROUP@    -> 运行用户主组
#   @RUN_HOME@     -> 运行用户主目录
#   @UDEV_HELPER@  -> root 所有的受保护 udev helper 路径
#
# 先校验模板属主/权限，再写入随机临时文件并校验无残留占位符，最后原子替换
# 目标文件，避免模板新增未支持的占位符或异常临时文件名留下半成品单元。
#
# 参数：
#   $1 模板路径
#   $2 目标路径
#   $3 项目根目录
nasphotosync_render_unit() {
    local source="$1"
    local destination="$2"
    local project_dir="$3"
    local cli_command="${project_dir}/.venv/bin/python -m nas_photosync"
    local cli_bin_dir="${project_dir}/.venv/bin"
    local cli_command_safe cli_bin_dir_safe
    local run_user_safe run_group_safe run_home_safe helper_safe
    local temp="" leftover=""

    nasphotosync_assert_trusted_file "$source"
    if [[ "$source" == "$project_dir"/* ]]; then
        nasphotosync_assert_trusted_ancestors "$source"
    fi

    if ! cli_command_safe="$(
        nasphotosync_sanitize_systemd_value "$cli_command" "@CLI_COMMAND@"
    )"; then
        exit 1
    fi
    if ! cli_bin_dir_safe="$(
        nasphotosync_sanitize_systemd_value "$cli_bin_dir" "@CLI_BIN_DIR@"
    )"; then
        exit 1
    fi
    if ! run_user_safe="$(
        nasphotosync_sanitize_systemd_value "$RUN_USER" "@RUN_USER@"
    )"; then
        exit 1
    fi
    if ! run_group_safe="$(
        nasphotosync_sanitize_systemd_value "$RUN_GROUP" "@RUN_GROUP@"
    )"; then
        exit 1
    fi
    if ! run_home_safe="$(
        nasphotosync_sanitize_systemd_value "$RUN_HOME" "@RUN_HOME@"
    )"; then
        exit 1
    fi
    if ! helper_safe="$(
        nasphotosync_sanitize_systemd_value "$UDEV_HELPER_PATH" "@UDEV_HELPER@"
    )"; then
        exit 1
    fi

    temp="$(/usr/bin/mktemp "${destination}.tmp.XXXXXX")"
    # 在子 shell 中渲染并用 EXIT trap 保证 sed/校验/替换任一环节失败都清理临时文件
    if ! (
        set -e
        trap '/usr/bin/rm -f -- "$temp"' EXIT
        if ! /usr/bin/sed \
            -e "s|@CLI_COMMAND@|$(nasphotosync_escape_sed_replacement "$cli_command_safe")|g" \
            -e "s|@CLI_BIN_DIR@|$(nasphotosync_escape_sed_replacement "$cli_bin_dir_safe")|g" \
            -e "s|@RUN_USER@|$(nasphotosync_escape_sed_replacement "$run_user_safe")|g" \
            -e "s|@RUN_GROUP@|$(nasphotosync_escape_sed_replacement "$run_group_safe")|g" \
            -e "s|@RUN_HOME@|$(nasphotosync_escape_sed_replacement "$run_home_safe")|g" \
            -e "s|@UDEV_HELPER@|$(nasphotosync_escape_sed_replacement "$helper_safe")|g" \
            "$source" > "$temp"; then
            msg common_render_failed "$source" "$destination" >&2
            exit 1
        fi
        leftover="$(
            /usr/bin/grep -oE '@[A-Z][A-Z0-9_]*@' "$temp" |
                /usr/bin/head -n 1 || true
        )"
        if [ -n "$leftover" ]; then
            msg common_unknown_template_token "$leftover" "$destination"
            exit 1
        fi
        /usr/bin/chmod 0644 -- "$temp"
        /usr/bin/mv -f -- "$temp" "$destination"
    ); then
        exit 1
    fi
}

# 安装受保护的 udev 挂载 helper
#
# helper 由 root 复制到 /usr/libexec/nas-photosync/，内容来自包内
# platforms/mounting.py（自包含、带 /usr/bin/python3 -I shebang、只调用绝对
# 路径系统工具），不执行用户可写 venv 或项目目录中的 Python。
#
# 参数：
#   $1 helper 源文件路径
nasphotosync_install_udev_helper() {
    local source="$1"
    local owner mode temp=""

    nasphotosync_assert_trusted_file "$source"
    if [ -L "$UDEV_HELPER_DIR" ]; then
        msg common_untrusted_path "$UDEV_HELPER_DIR"
        exit 1
    fi
    if [ -e "$UDEV_HELPER_DIR" ]; then
        if [ ! -d "$UDEV_HELPER_DIR" ]; then
            msg common_untrusted_path "$UDEV_HELPER_DIR"
            exit 1
        fi
        owner="$(/usr/bin/stat -c '%u' -- "$UDEV_HELPER_DIR")"
        mode="$(/usr/bin/stat -c '%a' -- "$UDEV_HELPER_DIR")"
        if [ "$owner" -ne 0 ]; then
            msg common_untrusted_path "$UDEV_HELPER_DIR"
            exit 1
        fi
        if [ $((8#$mode & 8#022)) -ne 0 ]; then
            /usr/bin/chmod 0755 -- "$UDEV_HELPER_DIR"
        fi
    else
        /usr/bin/mkdir -p -- "$UDEV_HELPER_DIR"
        /usr/bin/chmod 0755 -- "$UDEV_HELPER_DIR"
    fi

    nasphotosync_assert_trusted_dir "$UDEV_HELPER_DIR"
    owner="$(/usr/bin/stat -c '%u' -- "$UDEV_HELPER_DIR")"
    mode="$(/usr/bin/stat -c '%a' -- "$UDEV_HELPER_DIR")"
    if [ "$owner" -ne 0 ] || [ $((8#$mode & 8#022)) -ne 0 ]; then
        msg common_untrusted_path "$UDEV_HELPER_DIR"
        exit 1
    fi
    if [ -e "$UDEV_HELPER_PATH" ] || [ -L "$UDEV_HELPER_PATH" ]; then
        if [ -L "$UDEV_HELPER_PATH" ] || [ ! -f "$UDEV_HELPER_PATH" ]; then
            msg common_untrusted_path "$UDEV_HELPER_PATH"
            exit 1
        fi
        owner="$(/usr/bin/stat -c '%u' -- "$UDEV_HELPER_PATH")"
        if [ "$owner" -ne 0 ]; then
            msg common_untrusted_path "$UDEV_HELPER_PATH"
            exit 1
        fi
    fi

    temp="$(/usr/bin/mktemp "$UDEV_HELPER_DIR/.nas-photosync-udev-helper.XXXXXX")"
    if ! /usr/bin/install -m 0755 -- "$source" "$temp"; then
        /usr/bin/rm -f -- "$temp"
        msg common_untrusted_path "$source"
        exit 1
    fi
    /usr/bin/chmod 0755 -- "$temp"
    owner="$(/usr/bin/stat -c '%u' -- "$temp")"
    if [ "$owner" -ne 0 ]; then
        /usr/bin/rm -f -- "$temp"
        msg common_untrusted_path "$temp"
        exit 1
    fi
    /usr/bin/mv -f -- "$temp" "$UDEV_HELPER_PATH"
}
