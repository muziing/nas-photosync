#!/bin/bash
# SnapSync 安装脚本公共函数
#
# 本文件只提供函数，不直接执行安装逻辑；由 install-udev.sh 与
# install-timers.sh 通过 source 引入，避免两套脚本各自维护路径替换逻辑。

# 检查是否以 root 权限运行
#
# 退出码：
#   0 表示是 root；否则打印提示并以 1 退出。
snapsync_require_root() {
    if [ "$EUID" -ne 0 ]; then
        echo "错误：此脚本需要 root 权限运行"
        echo "请使用 sudo 运行：sudo $0"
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
snapsync_resolve_run_user() {
    RUN_USER="${SUDO_USER:-}"
    if [ -z "$RUN_USER" ] || [ "$RUN_USER" = "root" ]; then
        echo "错误：请以普通用户身份通过 sudo 运行，而不是直接以 root 登录运行"
        exit 1
    fi

    RUN_HOME="$(getent passwd "$RUN_USER" | cut -d: -f6)"
    RUN_GROUP="$(id -gn "$RUN_USER")"

    if [ -z "$RUN_HOME" ] || [ ! -d "$RUN_HOME" ]; then
        echo "错误：找不到用户 $RUN_USER 的主目录"
        exit 1
    fi
}

# 将单元模板渲染到目标路径
#
# 把模板中的开发机默认项目路径、用户、组和 HOME 替换为当前环境：
#   @PROJECT_DIR@ -> $3
#   User=@RUN_USER@                 -> User=$RUN_USER
#   Group=@RUN_GROUP@                -> Group=$RUN_GROUP
#   HOME=@RUN_HOME@           -> HOME=$RUN_HOME
#
# 参数：
#   $1 模板路径
#   $2 目标路径
#   $3 项目根目录
snapsync_render_unit() {
    local source="$1"
    local destination="$2"
    local project_dir="$3"

    sed \
        -e "s|@PROJECT_DIR@|$project_dir|g" \
        -e "s|^User=@RUN_USER@$|User=$RUN_USER|" \
        -e "s|^Group=@RUN_GROUP@$|Group=$RUN_GROUP|" \
        -e "s|HOME=@RUN_HOME@|HOME=$RUN_HOME|" \
        "$source" > "$destination"
    chmod 644 "$destination"
}
