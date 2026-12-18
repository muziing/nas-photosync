# NAS PhotoSync 容器镜像
#
# 默认按 NAS 本机/Docker 场景运行：照片与账本通过 bind mount 暴露给容器，
# 源卡目录只读挂载；镜像同时保留 OpenSSH Client，便于在容器中使用 sftp 后端，
# 并安装 exiftool，使容器内可以直接运行 `ledger import --from-nas`。
#
# 原生 WebDAV 后端是可选的边缘路径：默认镜像不安装 `[webdav]` extra；
# 只有显式传入 `--build-arg WITH_WEBDAV=1` 时才安装 httpx。容器在 NAS
# 本机运行时仍优先使用 `backend: local`。
#
# 说明：
# - 不使用 BuildKit `# syntax` 指示行：本文件没有 BuildKit 专属语法，去掉后
#   构建不再需要额外从 docker.io 拉取 `docker/dockerfile` frontend 镜像；
# - 两个基础镜像通过全局 ARG 暴露，网络受限环境可在构建时覆盖，例如：
#     --build-arg PYTHON_IMAGE=docker.m.daocloud.io/library/python:3.14-slim
#     --build-arg UV_IMAGE=ghcr.m.daocloud.io/astral-sh/uv:0.13.14
#   默认值保持上游地址，避免把第三方镜像站写死，便于在任意网络环境复现构建。

ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.13.14
ARG PYTHON_IMAGE=python:3.14-slim

FROM ${UV_IMAGE} AS uv

FROM ${PYTHON_IMAGE} AS runtime

ARG PUID=1000
ARG PGID=1000

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:${PATH}"

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        libimage-exiftool-perl \
        openssh-client \
        tzdata \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd --gid "${PGID}" photosync \
    && useradd --create-home --uid "${PUID}" --gid "${PGID}" photosync

WORKDIR /app

COPY --from=uv /uv /uvx /bin/
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src

# 默认保持基础安装；仅显式传入 WITH_WEBDAV=1 时安装原生 WebDAV 所需的 httpx。
ARG WITH_WEBDAV=0

RUN set -eu; \
    case "${WITH_WEBDAV}" in \
        0) uv sync --frozen --no-dev --no-editable ;; \
        1) uv sync --frozen --no-dev --no-editable --extra webdav ;; \
        *) echo "WITH_WEBDAV must be 0 or 1" >&2; exit 2 ;; \
    esac; \
    mkdir -p /config /state /cache /photos /ledger /cards \
    && chown -R photosync:photosync /app /config /state /cache /photos /ledger /cards

USER photosync

VOLUME ["/state", "/cache"]

HEALTHCHECK --interval=5m --timeout=30s --start-period=1m --retries=3 \
    CMD nasphotosync --config /config/config.yaml doctor --offline --json >/dev/null || exit 1

ENTRYPOINT ["nasphotosync"]
CMD ["watch", "--loop", "--config", "/config/config.yaml"]
