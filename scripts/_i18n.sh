# shellcheck shell=bash
# NAS PhotoSync Shell 脚本国际化支持
#
# 提供语言检测、消息目录加载和 msg 分发。英文目录总是先加载作为兜底，
# 目标语言目录按需覆盖同名函数。
#
# 检测顺序：
#   1. NASPHOTOSYNC_LANG
#   2. LC_ALL / LC_MESSAGES / LANGUAGE / LANG
#   3. SUDO_USER 的 NAS PhotoSync 配置 language
#   4. /etc/default/locale 的 LANG
#   5. en

# 把 POSIX/BCP-47 语言标识规范化为支持的标签
#
# 参数：
#   $1 原始语言标识
# 输出：
#   en、zh-Hans，或空字符串（无法识别）
nasphotosync_normalize_lang() {
    local raw="${1:-}"
    [ -n "$raw" ] || return 0
    raw="${raw%%.*}"
    raw="${raw%%@*}"
    raw="${raw//_/-}"
    raw="${raw,,}"
    case "$raw" in
        c | posix | en | en-*) printf 'en\n' ;;
        zh | zh-cn | zh-sg | zh-hans | zh-hans-* | zh-tw | zh-hk | zh-mo | zh-hant*)
            printf 'zh-Hans\n'
            ;;
    esac
}

# 读取 SUDO_USER 的 NAS PhotoSync 配置文件中的 language
#
# 安装脚本通常通过 sudo 运行，环境变量可能被重置；此时以安装用户的
# 长期偏好作为回落。
nasphotosync_lang_from_sudo_config() {
    local user="${SUDO_USER:-}" home config value
    [ -n "$user" ] && [ "$user" != "root" ] || return 0
    home="$(getent passwd "$user" 2>/dev/null | cut -d: -f6)"
    [ -n "$home" ] || return 0
    config="$home/.config/nas-photosync/config.yaml"
    [ -f "$config" ] || return 0

    value="$(/usr/bin/grep -m1 '^language:' "$config" || true)"
    value="${value#language:}"
    value="${value//[[:space:]]/}"
    value="${value//\"/}"
    value="${value//\'/}"
    [ -n "$value" ] && [ "$value" != "auto" ] || return 0
    nasphotosync_normalize_lang "$value"
}

# 读取 /etc/default/locale 中的系统默认 LANG
nasphotosync_lang_from_default_locale() {
    local value
    [ -f /etc/default/locale ] || return 0
    value="$(/usr/bin/grep -m1 '^LANG=' /etc/default/locale || true)"
    value="${value#LANG=}"
    value="${value//\"/}"
    nasphotosync_normalize_lang "$value"
}

# 按优先级检测当前语言
#
# 输出：
#   受支持的语言标签，兜底为 en
nasphotosync_detect_lang() {
    local value normalized item old_ifs
    for value in \
        "${NASPHOTOSYNC_LANG:-}" \
        "${LC_ALL:-}" \
        "${LC_MESSAGES:-}"; do
        normalized="$(nasphotosync_normalize_lang "$value")"
        if [ -n "$normalized" ]; then
            printf '%s\n' "$normalized"
            return 0
        fi
    done

    if [ -n "${LANGUAGE:-}" ]; then
        old_ifs="$IFS"
        IFS=:
        for item in $LANGUAGE; do
            normalized="$(nasphotosync_normalize_lang "$item")"
            if [ -n "$normalized" ]; then
                IFS="$old_ifs"
                printf '%s\n' "$normalized"
                return 0
            fi
        done
        IFS="$old_ifs"
    fi

    normalized="$(nasphotosync_normalize_lang "${LANG:-}")"
    if [ -n "$normalized" ]; then
        printf '%s\n' "$normalized"
        return 0
    fi

    normalized="$(nasphotosync_lang_from_sudo_config)"
    if [ -n "$normalized" ]; then
        printf '%s\n' "$normalized"
        return 0
    fi

    normalized="$(nasphotosync_lang_from_default_locale)"
    if [ -n "$normalized" ]; then
        printf '%s\n' "$normalized"
        return 0
    fi

    printf 'en\n'
}

# 加载消息目录
#
# 参数：
#   $1 脚本所在目录（其中包含 i18n/）
nasphotosync_i18n_init() {
    local script_dir="$1"
    NASPHOTOSYNC_LANG="$(nasphotosync_detect_lang)"
    # shellcheck source=scripts/i18n/en.sh
    source "$script_dir/i18n/en.sh"
    if [ "$NASPHOTOSYNC_LANG" = "zh-Hans" ]; then
        # shellcheck source=scripts/i18n/zh-Hans.sh
        source "$script_dir/i18n/zh-Hans.sh"
    fi
}

# 调用一条本地化消息
#
# 参数：
#   $1 消息键（对应 msg_<key> 函数）
#   $@ 传给消息函数的参数
msg() {
    local key="$1"
    shift
    local handler="msg_${key}"
    if ! declare -F "$handler" >/dev/null 2>&1; then
        printf 'i18n: missing message "%s" for language %s\n' \
            "$key" "${NASPHOTOSYNC_LANG:-unknown}" >&2
        return 1
    fi
    "$handler" "$@"
}
