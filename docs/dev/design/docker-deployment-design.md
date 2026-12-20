# Docker 部署设计

> 文档类型：设计说明
> 状态：当前（2026-12-14 已在 fnOS 实机验收；2026-12-18 增加可选 WebDAV 镜像；2026-12-19 完成 SEC-09 镜像固定与运行期加固并在开发机 Docker 完成容器内 WebDAV 连接真实 fnOS 的部分验证；2026-12-20 完成 SEC-14 发布标签、provenance/SBOM 与 Compose 进程数限制）
> 最后更新：2026-12-20
> 读者：维护容器镜像、调整部署方式或排查 NAS 容器问题的开发者
>
> 相关文档：
> [`backend-architecture.md`](backend-architecture.md)（目标后端契约）、
> [`upload-safety-design.md`](upload-safety-design.md)（落盘与校验）、
> [`watch-mode-design.md`](watch-mode-design.md)（`watch --loop` 生命周期）、
> [`card-detection-design.md`](card-detection-design.md)（卡识别与卷枚举）、
> [`fast-skip-design.md`](fast-skip-design.md)（卡片标识与快速跳过）、
> [`../test-plans/nas-docker-test-plan.md`](../test-plans/nas-docker-test-plan.md)
> （实机验收记录）、
> [`../../user/install-nas-docker.md`](../../user/install-nas-docker.md)
> （用户安装步骤）

---

## 1. 目标与范围

容器部署面向「读卡器直接插在 NAS 上」的场景：容器读取宿主已挂载的卡，
用 `backend: local` 把照片与账本写到 NAS 的持久目录，用 `watch --loop`
常驻等待下一张卡。

目标：

- NAS 上不安装 Python、uv 或项目代码，只需要 Docker；
- 运行期不联网（镜像自带 venv 与依赖），也不在目标机器上构建；
- 不使用 `privileged`、不挂载 Docker socket、不运行 udev；
- 与既有 SSH/SFTP 部署共享同一套账本语义与相对路径约定。

非目标：

- 容器内挂载/卸载卡片（由 NAS 宿主负责）；
- 多卡并发队列；跨主机目标锁；
- 官方发布带原生 WebDAV 后端的独立镜像 tag：默认镜像保持基础安装，不包含
  可选 `httpx` extra；仅提供 `WITH_WEBDAV=1` 本地构建参数，不发布官方
  `-webdav` tag。容器在 NAS 本机运行时仍优先使用 `backend: local`；原生
  WebDAV 容器属于边缘补充场景，原生 SMB/FTP 后端已明确不做；
- 多架构发布（CI 暂只产出 `linux/amd64`，见第 6 节）。

---

## 2. 镜像结构

`Dockerfile` 采用两阶段构建：

```text
ARG UV_IMAGE / ARG PYTHON_IMAGE        # 默认 tag@sha256:...；可按网络环境覆盖（仍保留 digest）
  ├─ stage uv      ghcr.io/astral-sh/uv:0.13.14@sha256:c27ad...  # 只提供 /uv、/uvx
  └─ stage runtime python:3.14-slim@sha256:f184ac...
       ├─ apt: ca-certificates / libimage-exiftool-perl / openssh-client / tzdata
       ├─ groupadd/useradd photosync（UID/GID 可由 PUID/PGID 覆盖）
       ├─ COPY --from=uv /uv /uvx /bin/
       ├─ COPY pyproject.toml uv.lock README.md LICENSE src
       ├─ ARG WITH_WEBDAV=0（默认只做基础 uv sync；=1 时额外 --extra webdav）
       ├─ uv sync --locked --no-dev --no-editable [--extra webdav]
       ├─ 仅 chown /config /state /cache /photos /ledger /cards；/app 保持 root 所有且不可写
       └─ ENTRYPOINT nasphotosync；CMD watch --loop --config /config/config.yaml
```

基础镜像 digest 在 2026-12-19 通过 `docker buildx imagetools inspect` 核实并同时
固定 tag 与上游多架构 index digest：

```text
ghcr.io/astral-sh/uv:0.13.14@sha256:c27ad011934a5ce853963fef628d402706dac38f6621bf9ccdae416e8fb225e8
python:3.14-slim@sha256:f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76
```

升级时需同时更新 tag 与 digest（先核实再改 `Dockerfile` 与测试）：

```bash
docker buildx imagetools inspect python:3.14-slim
docker buildx imagetools inspect ghcr.io/astral-sh/uv:0.13.14
```

网络受限时用 `--build-arg PYTHON_IMAGE=...` / `--build-arg UV_IMAGE=...`
覆盖完整 `tag@sha256:` 引用；覆盖时应保留 digest，不要退回到可变 tag。

设计要点：

| 决策 | 原因 |
|---|---|
| 不写 `# syntax=docker/dockerfile:1` | 文件没有 BuildKit 专属语法；去掉后构建不再依赖 `docker/dockerfile` frontend 镜像 |
| 基础镜像用全局 `ARG` 并固定 digest | 默认保持上游地址与不可变内容；网络受限环境用 `--build-arg` 指向镜像站，覆盖时仍保留 `@sha256:`，仓库不写死第三方镜像 |
| `uv sync --locked --no-editable` | `--locked` 校验 `pyproject.toml` 与 `uv.lock` 一致（`--frozen` 不校验）；依赖装进镜像 venv，运行期不需要源码目录或联网 |
| `/app` 保持 root 所有 | 运行用户对程序与 venv 不可写，容器内进程无法改写代码；运行期只依赖挂载的持久目录与 `/tmp` |
| apt 包不固定到 Debian 精确版本 | Debian 仓库会移除被安全更新替代的旧版本，精确固定会让基础镜像更新后无法构建；基础镜像已由 digest 固定，apt 源使用签名元数据，并只安装运行所需的最小包集合；如需更强可复现性可在未来评估固定 Debian snapshot |
| 保留 `exiftool` | `ledger import --from-nas` 在容器内即可运行，不依赖宿主机 |
| 保留 `openssh-client` | sftp 后端仍可在容器中使用；local 后端不需要，但保留兼容 |
| 非 root 用户 | 以 `user: "1000:1001"` 之类的宿主 UID/GID 运行，避免照片变成 root 所有 |
| `WITH_WEBDAV` 只接受 `0/1` | 默认 `0` 保持基础安装；显式 `1` 才安装 `[webdav]` extra；非法值构建失败，避免误以为已装 httpx |
| 不发布官方 `-webdav` tag | 主力 Docker 场景是 NAS 本机 `local`；WebDAV 容器只是边缘补充，不增加发布与支持矩阵 |

镜像体积参考（含 exiftool）：磁盘约 704 MB，`docker save | gzip -1` 后
约 190 MB。构建需要网络（两个基础镜像 + PyPI），**运行期不需要**。

---

## 3. 运行时契约

### 3.1 挂载

| 宿主 | 容器 | 读写 | 原因 |
|---|---|---|---|
| `config/` | `/config` | 只读 | 配置不含在镜像内，修改后重启容器生效 |
| `state/` | `/state` | 读写 | SQLite、manifest、账本镜像、outbox、journal、`host_id` |
| `cache/` | `/cache` | 读写 | staging 暂存与内联哈希 |
| 照片库 | `/photos` | 读写 | `destination.local.photos_dir` |
| 账本 | `/ledger` | 读写 | `destination.local.ledger_dir` |
| 卡挂载父目录（如 `/vol00`） | `/cards` | 只读 | `source.scan_roots`，由宿主负责挂载 |
| `/run/udev` | `/run/udev` | 只读 | 让容器内 `findmnt` 读到卡的文件系统 UUID（见 5.2） |

配置与照片目录**只通过挂载进入容器**：镜像只复制程序与依赖，构建上下文由
`.dockerignore` 排除 `docs`、`tests`、`scripts`、`devtools`、`.git`、
`.local-notes/`、`.env*`、`config/`、`*.db*`、`*.sqlite*`、`*.pem`、`*.key`、
`*.log`、`__pycache__/`、`*.pyc` 等敏感或开发产物（与 `.gitignore` 对齐审查），
个人路径不会被打进镜像层。

### 3.2 配置与路径

- 配置由 `nasphotosync config init --profile nas-docker` 生成，宿主持久化后
  只读挂载；容器内的 `--config /config/config.yaml` 指向它。
- `source.scan_roots`、`destination.local.photos_dir`、
  `destination.local.ledger_dir`、`state.dir`、`cache.dir` 全部是**容器内路径**；
  宿主真实路径只出现在 compose 的挂载左侧。
- 账本事件里的 `name` 始终相对照片根目录，因此同一份 NAS 账本可以同时被
  SSH/SFTP、原生 WebDAV 上传与容器 local 上传复用，不会因为部署方式切换而
  重传。

---

## 4. 权限模型

- 容器以非 root 运行，UID/GID 必须与宿主照片/账本目录属主一致；
- NAS 若用附加组控制外接存储（例如 fnOS 的 `trimacl` 只对
  `Administrators` 组放行），用 `group_add` 追加对应 GID；
- 外接存储的**父目录**必须可穿越：fnOS 的 `/vol00` 默认 `000`，容器内
  会 `Permission denied`，`chmod 711 /vol00` 只授予穿越、不授予列目录；
- 不要用 `chmod 777` 解决权限问题，优先对齐 UID/GID 或组；
- 安全基线：`no-new-privileges: true`、根文件系统只读（`read_only: true`）、
  丢弃全部 capability（`cap_drop: ["ALL"]`）、限制容器进程数为 256
  （`pids_limit: 256`，降低 fork 炸弹或进程失控风险；`watch` 单进程加少量
  短时子进程足够使用）、卡目录只读、不使用 `privileged`、不挂载
  `/var/run/docker.sock`；
- 根文件系统只读时仅 bind mount 的持久目录（`/state`、`/cache`、`/photos`、
  `/ledger`）和 `/tmp` tmpfs（compose 默认 `64m`、`noexec,nosuid,nodev`、
  `mode=1777`）可写；镜像内 `/app` 归 root 所有不可写。WebDAV 导入/校验临时
  文件较大时需按最大单文件调大 `/tmp` 或改用专用持久卷；
- 容器内不依赖额外 Linux capabilities，直接 `docker run` 时也建议传入
  `--read-only --cap-drop ALL --security-opt no-new-privileges:true` 与 `/tmp` tmpfs。

实测结论：在 fnOS 上，`/vol1/1000/Photos` 的 POSIX 权限是 `root:root 700`，
但 ZFS `trimacl` 对 UID 1000 生效，容器内 UID 1000 可以正常读写；外接存储
（ext4 上的 `/vol00` 与 exfat 卡）没有这层兜底，因此需要上面的组与穿越位。

---

## 5. 相机卡与热插拔

### 5.1 宿主挂载与传播

- NAS 把卡挂到 `/vol00/<卷标或型号>`；**挂载名不稳定**，同一张卡可能从
  `RemovableDisk` 变成 `MassStorageClass`，配置不应写死具体子目录；
- compose 对卡挂载父目录使用只读 bind + `bind.propagation: rslave`，
  容器启动后插入/拔出卡片会被容器内看到（2026-12-14 实机验证通过）；
- `source.discovery: fs` + `source.scan_roots: ["/cards"]` 递归寻找含
  `DCIM` 的目录，不依赖容器内 `lsblk`；
- `source.eject: never`：容器不尝试卸载宿主的卡。

### 5.2 卡片标识与快速跳过

快速跳过依赖稳定的卡片标识。Linux 上标识来自挂载文件系统的 UUID，而
`findmnt` 在容器内需要 udev 数据库：

| 是否挂载 `/run/udev` | 卡片标识 | 行为 |
|---|---|---|
| 挂载（推荐） | `linux-uuid:<UUID>`，`reliable=True` | fast-skip 命中，重复插卡数秒完成 |
| 未挂载 | `unknown` | 每次全量哈希，并把同等大小的临时数据写进 `/cache` |

实测（15.9 GiB / 1790 文件的卡）：命中 fast-skip 时整轮约 7 秒；不命中时
约 3 分钟。`source.card_id: "off"` 只用于完全读不到 UUID 的环境，它意味着
主动放弃快速跳过。

---

## 6. 分发与版本

| 渠道 | 实现 | 适用 |
|---|---|---|
| GHCR 预构建 | [`.github/workflows/docker.yml`](https://github.com/muziing/nas-photosync/blob/master/.github/workflows/docker.yml)：仅推送 `v*` 标签触发 buildx 发布（`workflow_dispatch` 与 PR 只运行无凭据冒烟，不推送）；`publish` 使用 `fetch-depth: 0`，在登录 GHCR/推送前校验 tag 提交位于 `origin/master` 历史且 tag 与 `pyproject.toml`/`core/version.py` 版本一致（与 `release.yml` 等效），校验失败不推送；使用 metadata-action `type=pep440`（与 PyPI 版本规则一致）与 `flavor: latest=auto`：稳定版本产出 `:<version>`、`:<major>.<minor>`、`:latest`，预发布版本（如 `v0.8.0rc1`）只产出明确的 `:<version>` 预发布 tag，不移动 `:latest` 与 `:<major>.<minor>`；发布 push 在 `publish` job 启用 BuildKit provenance（`mode=max`）与 SBOM attestation；所有 Actions 固定完整 commit SHA，由 Dependabot 每周更新并人工审核（[`release.md`](../release.md)）；workflow 顶层仅 `contents: read`，`packages: write` 只授予 `publish` job；PR smoke 为无凭据最小权限 job（checkout 不保留凭据、不登录 registry），镜像内容检查在 `--network none --cap-drop ALL --read-only --security-opt no-new-privileges:true` + `/tmp` tmpfs 隔离容器中执行 | NAS 可访问 `ghcr.io`（或镜像站） |
| 离线导入 | [`scripts/export-image.sh`](https://github.com/muziing/nas-photosync/blob/master/scripts/export-image.sh)：`docker save \| gzip -1`，再 `docker load` | NAS 不联网、内网部署 |
| 本地构建 | `docker build`（网络受限时配合 `--build-arg` 与 `--network host`） | 开发验证、定制镜像 |
| 可选 WebDAV 构建 | `docker build --build-arg WITH_WEBDAV=1 -t nas-photosync:<version>-local-webdav .` | 容器不在 NAS 本机或目标目录无法方便 bind mount 的边缘场景 |

版本约定：

- 发布镜像的 tag 由 CI 从 Git 标签生成；**本地补丁镜像使用 `-local` 等后缀**，
  不覆盖发布 tag（例如 `nas-photosync:0.7.0-local`、
  `nas-photosync:0.7.0-local-webdav`）；
- 发布 tag 语义：稳定版本（例如 `v0.7.0`）更新 `:<version>`、
  `:<major>.<minor>` 与 `:latest`；预发布版本（例如 `v0.8.0rc1`，PEP 440
  版本规则）只发布明确的 `:<version>` 预发布 tag（如 `:0.8.0rc1`），不移动
  `:latest` 与 `:<major>.<minor>`；`workflow_dispatch` 与 PR 仅运行镜像冒烟，
  不发布镜像；publish job 在登录 GHCR/推送前用完整历史校验 tag 提交是
  `origin/master` 祖先，并用锁定 uv 环境校验 tag 与项目版本一致（与
  `release.yml` 等效），任意脱离 `master` 或版本不匹配的 `v*` tag 不会更新
  GHCR；
- 发布镜像附带 BuildKit provenance（SLSA，`mode=max`）与 SPDX SBOM
  attestation，供下游用 `docker buildx imagetools inspect` 或
  `docker scout`/`cosign` 等工具核验来源与依赖清单；
- 不发布官方 `-webdav` 镜像 tag；需要容器内 WebDAV 的用户自行使用
  `--build-arg WITH_WEBDAV=1` 构建，并优先评估是否直接使用 `local`；
- 离线导出脚本 `scripts/export-image.sh` 的默认文件名保留完整 tag，
  例如 `nas-photosync:0.7.0-local-webdav` 导出为
  `nas-photosync-0.7.0-local-webdav.tar.gz`；
- compose 用 `NAS_PHOTOSYNC_IMAGE` 变量指定镜像，默认拉取 GHCR 的 `latest`
  （只跟随稳定版本）；需要可复现部署时固定到具体版本 tag；
- 仅构建 `linux/amd64`。要支持 ARM NAS 时改 workflow 的 `PLATFORMS` 并确认
  QEMU/binfmt，依赖 `numpy` 等 wheel 在 arm64 上的可用性。

---

## 7. 健康检查与日志

- 镜像内置 `HEALTHCHECK`：`nasphotosync --config /config/config.yaml doctor
  --offline --json`，失败会让 Docker 标记 unhealthy；
- 配置 `logging.file: ""` 时日志只写 stdout/stderr，由 Docker 收集；
- compose 必须配置 json-file 轮转（`max-size: "10m"`、`max-file: "3"`），
  否则常驻容器的日志会无限增长；
- 轮询日志已降噪：等待下一张卡时不再每秒输出检出日志，只在状态变化时记录
  INFO（见 `perf(watch)` 提交）。容器一轮典型同步约 20 行日志。

---

## 8. 升级、回滚与数据安全

- 升级只替换镜像与容器，`/state`、照片库、账本目录不动；
- 账本是唯一真相；`/state` 丢失后可以从账本重建，代价是重新哈希卡片；
- 不要删除 `/state/outbox`，它保存尚未推送的账本事件；
- 回滚只需把 compose 的 `image` 指回旧 tag 并 `docker compose up -d`；
- 首次部署到生产照片库前，建议先用临时照片目录 + 账本副本来演练，
  确认权限、去重与账本写入无误后再切换。

---

## 9. 已验证与未验证

已验证（2026-12-14，fnOS / Debian 12 / Docker 28.5.2 / Compose v2.40.3 /
x86_64 / exfat 卡 64 GB）：

| 项目 | 结果 |
|---|---|
| 实际仓库 Dockerfile 构建 | 通过（代理下 `uv sync` 约 12 秒） |
| 镜像导入/导出 | 190 MB tar.gz，`docker load` 往返正常 |
| `doctor --offline` / `status` | 全部 `ok` / 空账本 `total=0` |
| 真实卡识别与同步 | 1790 文件全部命中既有账本，0 上传、0 写入 |
| 二次同步与 fast-skip | `trusted=1790`，约 7 秒 |
| `audit --hash`、`ledger import --from-nas` | 通过（exiftool 生效） |
| `watch --loop` + `docker stop` | 退出码 0，`host_id` 保持 |
| 健康检查 | `healthy` |
| 热插拔 | 拔插后自动发现并再次同步 |
| compose `up/stop/down` | 正常，无残留容器 |
| Dockerfile 默认 / `WITH_WEBDAV=1` 两种构建 | 2026-12-18 本地构建并通过 `devtools/check-docker-image.py`：默认镜像无 httpx，WebDAV 镜像可导入 httpx，非法参数构建失败；CI 冒烟 workflow 已接入 |
| SEC-09 镜像固定与运行期加固 | 2026-12-19 本地构建默认/WebDAV 镜像（基础镜像 digest 固定、`uv sync --locked`、`/app` root 所有）并通过隔离模式 `check-docker-image.py`；compose 示例配置 `read_only: true`、`cap_drop: ["ALL"]`、`/tmp` tmpfs 与 `no-new-privileges`，本地验证 `docker compose config` 与只读容器内 `doctor --offline` |
| SEC-14 发布标签与 Compose 进程数限制 | 2026-12-20 静态契约测试验证 `docker.yml` 使用 `type=pep440` + `latest=auto`、仅推送 `v*` tag 才发布、`publish` 在登录/推送前校验 tag 属于 `origin/master` 历史且版本一致（`fetch-depth: 0`、`git merge-base --is-ancestor`、`uv run --locked python devtools/check-version.py --expect`），并启用 `provenance: mode=max` 与 `sbom: true`；compose 示例增加 `pids_limit: 256` 且 `docker compose -f docker/compose.example.yaml config --quiet` 通过 |

未验证 / 部分验证：

- 容器内原生 WebDAV 与 NAS 本机 Docker 的完整复测：2026-12-19 已在开发机 Docker 0.7.0 `WITH_WEBDAV=1` 镜像连接真实 fnOS WebDAV 完成同步、哈希校验、二次跳过与 `audit --hash --adopt`（见 [`../test-plans/fnos-webdav-test-plan.md`](../test-plans/fnos-webdav-test-plan.md) 第 5.5 节），但未在 NAS 本机 Docker 上复测；
- SEC-09 加固后的 compose（只读根文件系统 + tmpfs）在真实 NAS 上的完整长跑复测（本轮在开发机 Docker 上验证配置解析、隔离镜像检查与只读容器内 `doctor --offline`）；
- SEC-14 的线上 GHCR 发布标签/attestation 行为（本地仅做 workflow 静态契约与 compose 配置验证，未触发真实 tag 推送；首次发布后需用 `docker buildx imagetools inspect` 复核 `latest` 与 provenance/SBOM attestation）；
- 其他 NAS 厂商（群晖、威联通）与不同 UID 映射；
- ARM64 架构；
- 大文件/视频、长时间运行（>24h）、容器重建后的完整恢复；
- 完全只用图形界面管理（本文的验收均通过 SSH + CLI）；
- 多卡并发与跨主机目标锁（设计尚未实现）。

---

## 10. 设计决策记录

| 决策 | 理由 | 代价 |
|---|---|---|
| 容器用 `local` 而非容器内 `sftp` | 不依赖 SSH、不暴露密钥；路径直接可审计 | 需要宿主把卡与目录挂载进来 |
| 保留 staging 而非直传 | 复用既有校验/journal/不覆盖改名语义，失败可重试 | 首次同步需要一份缓存写入 |
| 只读挂载 `/run/udev` | 恢复卡片 UUID 与 fast-skip，不暴露块设备 | 依赖宿主有 udev 数据库（Linux） |
| 不在容器内跑 udev | 容器没有 systemd/udev 管理权限，越权风险高 | 热插拔依赖 bind propagation |
| 日志轮转放在 compose | 由部署方决定保留策略，应用不绑定宿主机 | 用户必须显式配置 |
| NAS 内路径 + 相对账本 | SSH 与 Docker 共享账本，切换部署方式不重传 | 要求照片根目录语义一致 |
| WebDAV extra 只做本地构建参数，不发布官方 tag | 主力 Docker 场景是 NAS 本机 `local`；WebDAV 只覆盖容器不在 NAS 本机或目标挂载受限的边缘场景，避免增加发布/测试矩阵 | 需要 WebDAV 的用户需自行构建；若后续出现明确需求再扩展发布矩阵 |
| 基础镜像 tag + digest 固定，apt 不精确锁版本 | 防止上游 tag 漂移；apt 仓库不保留旧版本，精确锁版本会使构建不可复现地失败，安全更新应随 Debian 仓库签名分发 | 升级基础镜像需维护者手动核实 digest 并同步更新测试（见 §2 命令） |
| 运行期只读根文件系统 + 丢弃全部 capability + `/tmp` tmpfs | 容器内进程无法改写镜像代码或获得额外能力；临时文件需求集中在 `/tmp` | WebDAV 大文件临时空间受 tmpfs 大小限制，需要部署方按需调大 |
| Compose 设置 `pids_limit: 256` | 限制 fork 炸弹/进程失控；watch 单进程加少量短时子进程足够使用 | 极端并发的自定义扩展或外部钩子可能需要调大 |
| metadata-action 使用 `type=pep440` + `latest=auto` | 与 PyPI 的 PEP 440 版本标签（含 `v0.8.0rc1`）一致；仅稳定版本生成 `latest`，预发布只产出明确预发布 tag | 预发布不会生成 `<major>.<minor>` 或 `latest`，需显式拉取预发布 tag |
| 发布 job 启用 provenance（`mode=max`）与 SBOM attestation | 发布镜像可追溯到构建材料与依赖清单，满足供应链审计 | 需要 GHCR 支持 OCI attestation；首次线上发布需实际复核，本地无法替代真实 registry 验证 |
| 发布 job 只在推送 `v*` tag 时运行 | 防止手动触发或分支事件绕过版本发布语义、移动 `latest` | `workflow_dispatch` 只用于镜像冒烟，不用于发布 |
| publish job 校验 tag 祖先与版本一致性 | 与 `release.yml` 保持同一供应链门禁：脱离 `origin/master` 或 tag/版本不一致的 `v*` tag 无法推送镜像或更新 `latest` | 发布 job 需要 `fetch-depth: 0` 与 setup-uv（固定版本）步骤，略增作业耗时 |

---

## 11. 相关文档

- 用户安装与排障：[`../../user/install-nas-docker.md`](../../user/install-nas-docker.md)
- 实机验收记录：[`../test-plans/nas-docker-test-plan.md`](../test-plans/nas-docker-test-plan.md)
- 后端能力与扩展：[`backend-architecture.md`](backend-architecture.md)
- 落盘与校验语义：[`upload-safety-design.md`](upload-safety-design.md)
- 常驻循环与信号：[`watch-mode-design.md`](watch-mode-design.md)
