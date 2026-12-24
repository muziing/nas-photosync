#!/bin/bash
# NAS PhotoSync 镜像离线导出脚本
#
# 用途：在没有镜像仓库或外网受限的环境里分发容器镜像。在任意已构建镜像的
# 机器上导出压缩 tar 包，拷贝到目标机器后 `docker load` 即可；目标机器不需要
# 访问 docker.io 或 ghcr.io，也不需要构建镜像。
#
# 用法：
#   scripts/export-image.sh
#   scripts/export-image.sh -t nas-photosync:0.3.1
#   scripts/export-image.sh -t nas-photosync:0.3.1 -o /tmp/nas-photosync.tar.gz
#
# 说明：
#   - 默认导出 ghcr.io/muziing/nas-photosync:latest，输出到当前目录；
#   - 使用 gzip -1 快速压缩：典型镜像约 300 MB，压缩后约 110 MB；
#   - 只导出镜像层，不含卷与配置：`/config`、`/state` 需要另行迁移；
#   - 导出失败时不会留下半成品文件（先写 .part 再改名）。

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEFAULT_IMAGE="ghcr.io/muziing/nas-photosync:latest"

# shellcheck source=scripts/_i18n.sh
source "$SCRIPT_DIR/_i18n.sh"
nasphotosync_i18n_init "$SCRIPT_DIR"

# 显示帮助
usage() {
    msg export_usage "$(/usr/bin/basename -- "$0")" "$DEFAULT_IMAGE"
}

# 解析命令行参数
IMAGE="$DEFAULT_IMAGE"
OUTPUT=""
FORCE=0

while [ "$#" -gt 0 ]; do
    case "$1" in
        -t | --tag)
            if [ "$#" -lt 2 ]; then
                msg export_missing_value "$1" >&2
                exit 2
            fi
            IMAGE="$2"
            shift 2
            ;;
        -o | --output)
            if [ "$#" -lt 2 ]; then
                msg export_missing_value "$1" >&2
                exit 2
            fi
            OUTPUT="$2"
            shift 2
            ;;
        -f | --force)
            FORCE=1
            shift
            ;;
        -h | --help)
            usage
            exit 0
            ;;
        *)
            msg export_unknown_option "$1" >&2
            usage >&2
            exit 2
            ;;
    esac
done

if ! command -v docker >/dev/null 2>&1; then
    msg export_missing_docker >&2
    exit 1
fi

if ! docker image inspect -- "$IMAGE" >/dev/null 2>&1; then
    msg export_missing_image "$IMAGE" >&2
    exit 1
fi

# 默认输出名由镜像引用推导：取镜像名最后一段并把 `:`、`@` 换成 `-`，
# 保留完整 tag，避免版本号或 `-local-webdav` 后缀丢失导致文件碰撞。
# 例如：
#   ghcr.io/muziing/nas-photosync:latest → nas-photosync-latest.tar.gz
#   nas-photosync:0.6.0-local-webdav → nas-photosync-0.6.0-local-webdav.tar.gz
if [ -z "$OUTPUT" ]; then
    image_tail="${IMAGE##*/}"
    safe_tail="$(printf '%s' "$image_tail" | tr ':@' '--')"
    OUTPUT="${safe_tail}.tar.gz"
fi

if [ -e "$OUTPUT" ] && [ "$FORCE" -ne 1 ]; then
    msg export_refuse_overwrite "$OUTPUT" >&2
    exit 1
fi

# 先写随机临时文件：中途失败不会覆盖已有产物，也不会留下半截 tar.gz；
# cleanup 为固定函数，不把路径变量拼入 trap 字符串，避免引号逃逸执行命令。
PARTIAL=""
cleanup() {
    local path="${PARTIAL:-}"
    if [ -n "$path" ] && [ -f "$path" ] && [ ! -L "$path" ]; then
        rm -f -- "$path"
    fi
}
trap cleanup EXIT

msg export_start "$IMAGE" "$OUTPUT"
mkdir -p -- "$(dirname -- "$OUTPUT")"
PARTIAL="$(mktemp -- "${OUTPUT}.part.XXXXXX")"
docker save -- "$IMAGE" | gzip -1 >"$PARTIAL"
mv -f -- "$PARTIAL" "$OUTPUT"
PARTIAL=""
trap - EXIT

msg export_done "$OUTPUT" "$(du -h -- "$OUTPUT" | /usr/bin/cut -f1)"
msg export_next_scp "$OUTPUT"
msg export_next_load "$(/usr/bin/basename -- "$OUTPUT")"
msg export_next_tag "$IMAGE"
