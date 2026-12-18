#!/bin/bash
# NAS PhotoSync 安装脚本公共函数
#
# 本文件只提供函数，不直接执行安装逻辑；由 install-udev.sh 与
# install-timers.sh 通过 source 引入，避免两套脚本各自维护路径替换逻辑。

# 允许单独 source 本文件（例如测试）时自动推断脚本目录
SCRIPT_DIR="${SCRIPT_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)}"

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

    RUN_HOME="$(getent passwd "$RUN_USER" | cut -d: -f6)"
    RUN_GROUP="$(id -gn "$RUN_USER")"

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
    printf '%s' "$1" | sed -e 's/[\\&|]/\\&/g'
}

# 将单元模板渲染到目标路径
#
# 把模板中的占位符替换为当前环境：
#   @CLI_COMMAND@  -> 项目虚拟环境 Python 运行 nasphotosync 的完整命令
#   @CLI_BIN_DIR@  -> 项目虚拟环境 bin 目录
#   @RUN_USER@     -> 运行用户
#   @RUN_GROUP@    -> 运行用户主组
#   @RUN_HOME@     -> 运行用户主目录
#
# 先写入临时文件并校验无残留占位符，再原子替换目标文件，避免模板新增
# 未支持的占位符时留下半成品单元。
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
    local temp="${destination}.tmp.$$"
    local leftover=""

    sed \
        -e "s|@CLI_COMMAND@|$(nasphotosync_escape_sed_replacement "$cli_command")|g" \
        -e "s|@CLI_BIN_DIR@|$(nasphotosync_escape_sed_replacement "$cli_bin_dir")|g" \
        -e "s|@RUN_USER@|$(nasphotosync_escape_sed_replacement "$RUN_USER")|g" \
        -e "s|@RUN_GROUP@|$(nasphotosync_escape_sed_replacement "$RUN_GROUP")|g" \
        -e "s|@RUN_HOME@|$(nasphotosync_escape_sed_replacement "$RUN_HOME")|g" \
        "$source" > "$temp"

    leftover="$(grep -oE '@[A-Z][A-Z0-9_]*@' "$temp" | head -n 1 || true)"
    if [ -n "$leftover" ]; then
        rm -f "$temp"
        msg common_unknown_template_token "$leftover" "$destination"
        exit 1
    fi

    chmod 644 "$temp"
    mv "$temp" "$destination"
}
