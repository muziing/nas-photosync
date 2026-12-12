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

if ! cd "$PROJECT_DIR"; then
    echo "错误: 无法进入项目目录: $PROJECT_DIR" >&2
    exit 1
fi

if [ ! -f "pyproject.toml" ]; then
    echo "错误: 当前目录不是 NAS PhotoSync 项目根目录: $PROJECT_DIR" >&2
    exit 1
fi

if ! command -v uv >/dev/null 2>&1; then
    echo "错误: 未找到 uv。" >&2
    echo "请先安装 uv（https://docs.astral.sh/uv/），然后重新运行本脚本。" >&2
    exit 127
fi

# exec 让 nasphotosync 直接接收 Ctrl+C，并把退出码原样返回给调用方
exec uv run nasphotosync watch "$@"
