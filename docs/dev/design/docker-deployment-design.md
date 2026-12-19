# Docker 部署设计

> 文档类型：设计说明
> 状态：当前（2026-12-14 已在 fnOS 实机验收）
> 最后更新：2026-12-18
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
ARG UV_IMAGE / ARG PYTHON_IMAGE        # 默认上游地址，可按网络环境覆盖
  ├─ stage uv      ghcr.io/astral-sh/uv:<ver>   # 只提供 /uv、/uvx 静态二进制
  └─ stage runtime python:3.14-slim
       ├─ apt: ca-certificates / libimage-exiftool-perl / openssh-client / tzdata
       ├─ groupadd/useradd photosync（UID/GID 可由 PUID/PGID 覆盖）
       ├─ COPY --from=uv /uv /uvx /bin/
       ├─ COPY pyproject.toml uv.lock README.md LICENSE src
       ├─ ARG WITH_WEBDAV=0（默认只做基础 uv sync；=1 时额外 --extra webdav）
       ├─ uv sync --frozen --no-dev --no-editable [--extra webdav]
       └─ ENTRYPOINT nasphotosync；CMD watch --loop --config /config/config.yaml
```

设计要点：

| 决策 | 原因 |
|---|---|
| 不写 `# syntax=docker/dockerfile:1` | 文件没有 BuildKit 专属语法；去掉后构建不再依赖 `docker/dockerfile` frontend 镜像 |
| 基础镜像用全局 `ARG` | 默认保持上游地址，网络受限环境用 `--build-arg` 指向镜像站，仓库不写死第三方镜像 |
| `uv sync --no-editable` | 依赖装进镜像 venv，运行期不需要源码目录或联网 |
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
`.dockerignore` 排除 `docs`、`tests`、`scripts`、`.git` 等，个人路径
不会被打进镜像层。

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
- 安全基线：`no-new-privileges: true`、卡目录只读、不使用 `privileged`、
  不挂载 `/var/run/docker.sock`。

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
| GHCR 预构建 | [`.github/workflows/docker.yml`](https://github.com/muziing/nas-photosync/blob/master/.github/workflows/docker.yml)：推送 `v*` 标签触发 buildx，产出 `:<version>`、`:<major>.<minor>`、`:latest`；所有 Actions 固定完整 commit SHA，由 Dependabot 每周更新并人工审核（[`release.md`](../release.md)） | NAS 可访问 `ghcr.io`（或镜像站） |
| 离线导入 | [`scripts/export-image.sh`](https://github.com/muziing/nas-photosync/blob/master/scripts/export-image.sh)：`docker save \| gzip -1`，再 `docker load` | NAS 不联网、内网部署 |
| 本地构建 | `docker build`（网络受限时配合 `--build-arg` 与 `--network host`） | 开发验证、定制镜像 |
| 可选 WebDAV 构建 | `docker build --build-arg WITH_WEBDAV=1 -t nas-photosync:<version>-local-webdav .` | 容器不在 NAS 本机或目标目录无法方便 bind mount 的边缘场景 |

版本约定：

- 发布镜像的 tag 由 CI 从 Git 标签生成；**本地补丁镜像使用 `-local` 等后缀**，
  不覆盖发布 tag（例如 `nas-photosync:0.7.0-local`、
  `nas-photosync:0.7.0-local-webdav`）；
- 不发布官方 `-webdav` 镜像 tag；需要容器内 WebDAV 的用户自行使用
  `--build-arg WITH_WEBDAV=1` 构建，并优先评估是否直接使用 `local`；
- 离线导出脚本 `scripts/export-image.sh` 的默认文件名保留完整 tag，
  例如 `nas-photosync:0.7.0-local-webdav` 导出为
  `nas-photosync-0.7.0-local-webdav.tar.gz`；
- compose 用 `NAS_PHOTOSYNC_IMAGE` 变量指定镜像，默认拉取 GHCR 的 `latest`；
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

未验证：

- 容器内原生 WebDAV 连接真实 NAS 的实机同步（本轮只验证镜像构建与依赖内容，不改变默认验收范围）；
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

---

## 11. 相关文档

- 用户安装与排障：[`../../user/install-nas-docker.md`](../../user/install-nas-docker.md)
- 实机验收记录：[`../test-plans/nas-docker-test-plan.md`](../test-plans/nas-docker-test-plan.md)
- 后端能力与扩展：[`backend-architecture.md`](backend-architecture.md)
- 落盘与校验语义：[`upload-safety-design.md`](upload-safety-design.md)
- 常驻循环与信号：[`watch-mode-design.md`](watch-mode-design.md)
