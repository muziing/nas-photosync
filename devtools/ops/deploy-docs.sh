#!/bin/bash
# NAS PhotoSync 文档站点部署脚本（维护者本地使用）
#
# 作用：
#   1. 用 uv 调用 MkDocs 以严格模式构建文档站点到 site/；
#   2. 通过 rsync-over-SSH 把 site/ 同步到远端静态站点目录（带 --delete）。
#
# 本脚本不包含任何主机、账号、密钥等个人信息；这些值通过环境变量或
# 本地配置文件提供（默认 ~/.config/nas-photosync/deploy.env，建议权限 600）。
# 脚本放在 devtools/ 下，仅维护者本地使用，不随 sdist 分发。
#
# 用法：
#   devtools/ops/deploy-docs.sh [--dry-run]
#
# 配置项（环境变量或配置文件）：
#   DOCS_DEPLOY_HOST         必填，目标主机（ECS 公网 IP 或域名）
#   DOCS_DEPLOY_USER         必填，远端 SSH 用户（如 agent）
#   DOCS_DEPLOY_PATH         必填，远端站点目录绝对路径
#   DOCS_DEPLOY_PORT         可选，SSH 端口，默认 22
#   DOCS_DEPLOY_SSH_KEY      可选，SSH 私钥路径
#   DOCS_DEPLOY_KNOWN_HOSTS  可选，known_hosts 文件路径（默认 ~/.ssh/known_hosts）
#   DOCS_DEPLOY_ENV_FILE     可选，配置文件路径（默认 ~/.config/nas-photosync/deploy.env）
#
# 安全说明：SSH 固定使用 BatchMode=yes 与 StrictHostKeyChecking=yes，
# 因此需要预先在本机手动登录过一次目标主机（写入 known_hosts），且私钥
# 无口令（或已由 ssh-agent 托管），不会在部署过程中弹出密码输入。

set -euo pipefail

usage() {
    cat <<'EOF'
用法：devtools/ops/deploy-docs.sh [--dry-run]

  --dry-run   仅构建并显示 rsync 将要做出的变更（不写入远端）
  -h, --help  显示本帮助

配置来源（环境变量，或默认配置文件 ~/.config/nas-photosync/deploy.env）：
  DOCS_DEPLOY_HOST         必填，目标主机（ECS 公网 IP 或域名）
  DOCS_DEPLOY_USER         必填，远端 SSH 用户
  DOCS_DEPLOY_PATH         必填，远端站点目录绝对路径
  DOCS_DEPLOY_PORT         可选，SSH 端口，默认 22
  DOCS_DEPLOY_SSH_KEY      可选，SSH 私钥路径
  DOCS_DEPLOY_KNOWN_HOSTS  可选，known_hosts 文件路径
  DOCS_DEPLOY_ENV_FILE     可选，配置文件路径
EOF
}

DRY_RUN=0
while [ $# -gt 0 ]; do
    case "$1" in
        --dry-run)
            DRY_RUN=1
            shift
            ;;
        -h | --help)
            usage
            exit 0
            ;;
        *)
            printf '错误：未知参数：%s\n' "$1" >&2
            usage >&2
            exit 2
            ;;
    esac
done

# 读取本地配置文件（默认 $HOME/.config/nas-photosync/deploy.env）
ENV_FILE="${DOCS_DEPLOY_ENV_FILE:-$HOME/.config/nas-photosync/deploy.env}"
if [ -n "${DOCS_DEPLOY_ENV_FILE:-}" ] && [ ! -f "$ENV_FILE" ]; then
    printf '错误：指定的配置文件不存在：%s\n' "$ENV_FILE" >&2
    exit 2
fi
if [ -f "$ENV_FILE" ]; then
    if [ ! -r "$ENV_FILE" ]; then
        printf '错误：配置文件不可读：%s\n' "$ENV_FILE" >&2
        exit 2
    fi
    perm="$(stat -c '%a' "$ENV_FILE")"
    if [ "$perm" != "600" ] && [ "$perm" != "400" ]; then
        printf '警告：%s 权限为 %s，建议执行 chmod 600\n' "$ENV_FILE" "$perm" >&2
    fi
    # shellcheck source=/dev/null
    source "$ENV_FILE"
fi

HOST="${DOCS_DEPLOY_HOST:-}"
REMOTE_USER="${DOCS_DEPLOY_USER:-}"
REMOTE_PATH="${DOCS_DEPLOY_PATH:-}"
PORT="${DOCS_DEPLOY_PORT:-22}"
SSH_KEY="${DOCS_DEPLOY_SSH_KEY:-}"
KNOWN_HOSTS="${DOCS_DEPLOY_KNOWN_HOSTS:-}"

missing=()
[ -n "$HOST" ] || missing+=("DOCS_DEPLOY_HOST")
[ -n "$REMOTE_USER" ] || missing+=("DOCS_DEPLOY_USER")
[ -n "$REMOTE_PATH" ] || missing+=("DOCS_DEPLOY_PATH")
if [ "${#missing[@]}" -gt 0 ]; then
    printf '错误：缺少配置项：%s\n' "${missing[*]}" >&2
    printf '请在 %s 中配置，或通过环境变量提供。\n' "$ENV_FILE" >&2
    exit 2
fi

# 校验配置值，避免把异常字符带入 ssh/rsync 参数
if ! [[ "$HOST" =~ ^[A-Za-z0-9._-]+$ ]]; then
    printf '错误：DOCS_DEPLOY_HOST 含非法字符：%s\n' "$HOST" >&2
    exit 2
fi
if ! [[ "$REMOTE_USER" =~ ^[A-Za-z_][A-Za-z0-9_.-]*$ ]]; then
    printf '错误：DOCS_DEPLOY_USER 含非法字符：%s\n' "$REMOTE_USER" >&2
    exit 2
fi
if ! [[ "$REMOTE_PATH" =~ ^/[A-Za-z0-9._/-]*$ ]]; then
    printf '错误：DOCS_DEPLOY_PATH 必须是仅含字母数字和 ._/- 的绝对路径：%s\n' \
        "$REMOTE_PATH" >&2
    exit 2
fi
if ! [[ "$PORT" =~ ^[0-9]+$ ]] || [ "$PORT" -lt 1 ] || [ "$PORT" -gt 65535 ]; then
    printf '错误：DOCS_DEPLOY_PORT 必须是 1-65535 的整数：%s\n' "$PORT" >&2
    exit 2
fi
if [ -n "$SSH_KEY" ]; then
    if [ ! -f "$SSH_KEY" ] || [ ! -r "$SSH_KEY" ]; then
        printf '错误：SSH 私钥不存在或不可读：%s\n' "$SSH_KEY" >&2
        exit 2
    fi
fi
if [ -n "$KNOWN_HOSTS" ] && [ ! -f "$KNOWN_HOSTS" ]; then
    printf '错误：known_hosts 文件不存在：%s\n' "$KNOWN_HOSTS" >&2
    exit 2
fi

if ! command -v uv >/dev/null 2>&1; then
    printf '错误：未找到 uv，请先安装 uv。\n' >&2
    exit 1
fi
if ! command -v rsync >/dev/null 2>&1; then
    printf '错误：未找到 rsync，请先安装 rsync。\n' >&2
    exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd -P)"
cd "$REPO_ROOT"

printf '==> 构建文档站点：uv run --locked mkdocs build --strict\n'
uv run --locked mkdocs build --strict
if [ ! -f site/index.html ]; then
    printf '错误：构建完成后未找到 site/index.html。\n' >&2
    exit 1
fi

# 组装 ssh 参数：禁用口令交互并强制校验主机密钥
SSH_ARGS=(-p "$PORT" -o BatchMode=yes -o StrictHostKeyChecking=yes)
if [ -n "$SSH_KEY" ]; then
    SSH_ARGS+=(-i "$SSH_KEY" -o IdentitiesOnly=yes)
fi
if [ -n "$KNOWN_HOSTS" ]; then
    SSH_ARGS+=(-o "UserKnownHostsFile=${KNOWN_HOSTS}")
fi

# rsync 的 -e 需要单个字符串，逐参数转义以支持带空格的路径
SSH_CMD="ssh"
for arg in "${SSH_ARGS[@]}"; do
    printf -v quoted '%q' "$arg"
    SSH_CMD+=" ${quoted}"
done

TARGET_PATH="${REMOTE_PATH%/}"
REMOTE_TARGET="${REMOTE_USER}@${HOST}:${TARGET_PATH}/"

printf '==> 检查远端目录：%s\n' "$REMOTE_TARGET"
if ! ssh "${SSH_ARGS[@]}" "${REMOTE_USER}@${HOST}" \
    "test -d '${TARGET_PATH}' && test -w '${TARGET_PATH}'"; then
    printf '错误：远端目录不存在或不可写：%s\n' "$REMOTE_PATH" >&2
    printf '请先在远端创建该目录并确保属主为 %s。\n' "$REMOTE_USER" >&2
    exit 1
fi

RSYNC_ARGS=(-az --delete)
if [ "$DRY_RUN" -eq 1 ]; then
    RSYNC_ARGS+=(-n -i)
    printf '==> 演练模式：仅显示将要同步的变更（不写入远端）\n'
else
    printf '==> 同步 site/ 到 %s\n' "$REMOTE_TARGET"
fi

rsync "${RSYNC_ARGS[@]}" -e "$SSH_CMD" site/ "$REMOTE_TARGET"

if [ "$DRY_RUN" -eq 1 ]; then
    printf '==> 演练完成（远端文件未修改）。\n'
else
    printf '==> 部署完成：%s\n' "$REMOTE_TARGET"
fi
