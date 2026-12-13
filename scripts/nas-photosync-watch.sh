#!/usr/bin/env bash
#
# NAS PhotoSync 本地 watch 启动脚本（Linux 桌面）
#
# 用途：
#   在项目仓库根目录运行 `uv run nasphotosync watch`，等待相机 SD 卡插入，
#   同步一次后退出。脚本不硬编码用户路径，可放在任意位置运行。
#
# 用法：
#   ./scripts/nas-photosync-watch.sh
#   ./scripts/nas-photosync-watch.sh --timeout 600
#   ./scripts/nas-photosync-watch.sh --mount-point /media/user/SD_CARD --no-eject

set -u

# 解析项目目录：脚本位于 <项目根>/scripts/ 下
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

# shellcheck source=scripts/_i18n.sh
source "$SCRIPT_DIR/_i18n.sh"
nasphotosync_i18n_init "$SCRIPT_DIR"

if ! cd "$PROJECT_DIR"; then
    msg watch_cd_fail "$PROJECT_DIR" >&2
    exit 1
fi

if [ ! -f "pyproject.toml" ]; then
    msg watch_not_project "$PROJECT_DIR" >&2
    exit 1
fi

if ! command -v uv >/dev/null 2>&1; then
    msg watch_uv_missing >&2
    msg watch_uv_install_hint >&2
    exit 127
fi

# exec 让 nasphotosync 直接接收 Ctrl+C，并把退出码原样返回给调用方
exec uv run nasphotosync watch "$@"
