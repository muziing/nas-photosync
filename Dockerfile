# NAS PhotoSync 容器镜像
#
# 默认按 NAS 本机/Docker 场景运行：照片与账本通过 bind mount 暴露给容器，
# 源卡目录只读挂载；镜像同时保留 OpenSSH Client，便于在容器中使用 sftp 后端，
# 并安装 exiftool，使容器内可以直接运行 `ledger import --from-nas`。
#
# 默认镜像保持基础安装：不安装原生 WebDAV 所需的 `[webdav]` extra（httpx），
# 也不安装可选的 `[timezone]` extra（timezonefinder），拍摄时间偏移使用内置
# 后备来源。需要额外能力时显式传入 `--build-arg WITH_WEBDAV=1` 和/或
# `--build-arg WITH_TIMEZONE=1`，两个参数相互独立、可以同时启用。
# 容器在 NAS 本机运行时仍优先使用 `backend: local`。
#
# 说明：
# - 不使用 BuildKit `# syntax` 指示行：本文件没有 BuildKit 专属语法，去掉后
#   构建不再需要额外从 docker.io 拉取 `docker/dockerfile` frontend 镜像；
# - 两个基础镜像默认同时固定 tag 与上游多架构 index digest（2026-12-19 通过
#   `docker buildx imagetools inspect` 核实），升级时需同时更新 tag 与 digest：
#     docker buildx imagetools inspect python:3.14-slim
#     docker buildx imagetools inspect ghcr.io/astral-sh/uv:0.13.14
#   网络受限环境可通过全局 ARG 覆盖完整引用，例如：
#     --build-arg PYTHON_IMAGE=docker.m.daocloud.io/library/python:3.14-slim@sha256:<digest>
#     --build-arg UV_IMAGE=ghcr.m.daocloud.io/astral-sh/uv:0.13.14@sha256:<digest>
#   覆盖时仍应保留 `@sha256:` digest，避免退回到可变 tag；默认值保持上游地址，
#   避免把第三方镜像站写死，便于在任意网络环境复现构建。

ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.13.14@sha256:c27ad011934a5ce853963fef628d402706dac38f6621bf9ccdae416e8fb225e8
ARG PYTHON_IMAGE=python:3.14-slim@sha256:f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76

FROM ${UV_IMAGE} AS uv

# builder 阶段安装锁定依赖到 /app/.venv；缓存与构建元数据不进入运行镜像。
FROM ${PYTHON_IMAGE} AS builder

ENV UV_COMPILE_BYTECODE=0 \
    UV_LINK_MODE=copy

WORKDIR /app

COPY --from=uv /uv /uvx /bin/
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src

# 默认保持基础安装；WITH_WEBDAV=1 / WITH_TIMEZONE=1 可独立或组合启用对应 extra。
ARG WITH_WEBDAV=0
ARG WITH_TIMEZONE=0

RUN set -eu; \
    case "${WITH_WEBDAV}:${WITH_TIMEZONE}" in \
        0:0) uv sync --locked --no-dev --no-editable --no-cache ;; \
        1:0) uv sync --locked --no-dev --no-editable --no-cache --extra webdav ;; \
        0:1) uv sync --locked --no-dev --no-editable --no-cache --extra timezone ;; \
        1:1) uv sync --locked --no-dev --no-editable --no-cache --extra webdav --extra timezone ;; \
        *) echo "WITH_WEBDAV and WITH_TIMEZONE must be 0 or 1" >&2; exit 2 ;; \
    esac

FROM ${PYTHON_IMAGE} AS runtime

ARG PUID=1000
ARG PGID=1000

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/app/.venv/bin:${PATH}"

# apt 包不精确固定到某个 Debian 版本号：Debian 仓库会移除被安全更新替代的旧
# 版本，精确固定会让基础镜像更新后无法构建；基础镜像本身已由 digest 固定，
# apt 仓库元数据由 Debian 签名校验，这里只安装运行所需的最小包集合。
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        libimage-exiftool-perl \
        openssh-client \
        tzdata \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd --gid "${PGID}" photosync \
    && useradd --create-home --uid "${PUID}" --gid "${PGID}" photosync \
    && mkdir -p /config /state /cache /photos /ledger /cards \
    && chown -R photosync:photosync /config /state /cache /photos /ledger /cards

WORKDIR /app

# 只复制已安装好的 venv 与许可证：uv/uvx、uv 缓存、源码和项目元数据
# 均留在 builder 阶段，不进入最终镜像。
COPY --from=builder /app/.venv /app/.venv
COPY LICENSE /app/LICENSE
# /app 保持 root 所有且运行用户不可写，避免容器内进程改写代码或 venv；
# 持久化/可写目录通过挂载显式提供。

USER photosync

VOLUME ["/state", "/cache"]

HEALTHCHECK --interval=5m --timeout=30s --start-period=1m --retries=3 \
    CMD nasphotosync --config /config/config.yaml doctor --offline --json >/dev/null || exit 1

ENTRYPOINT ["nasphotosync"]
CMD ["watch", "--loop", "--config", "/config/config.yaml"]
