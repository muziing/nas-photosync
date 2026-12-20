# NAS Docker 实机验收指南

> 文档类型：实机验收指南
> 状态：2026-12-14 fnOS 首轮验收完成（D-01–D-21）；2026-12-18 增加可选 WebDAV 镜像内容检查（D-05b）；2026-12-19 增加 SEC-09 镜像固定与隔离冒烟（D-05c）；2026-12-20 增加 SEC-14 Compose 进程数限制与发布标签/attestation 契约（D-05d）
> 最后更新：2026-12-20
> 读者：维护者、需要复现 NAS 容器部署的用户
>
> 相关文档：
> [`../design/docker-deployment-design.md`](../design/docker-deployment-design.md)
> （镜像结构、权限与分发设计）、
> [`../../user/install-nas-docker.md`](../../user/install-nas-docker.md)
> （用户安装步骤）、
> [`../design/backend-architecture.md`](../design/backend-architecture.md)
> （目标后端契约）
>
> 适用范围：Linux NAS（本轮为飞牛 fnOS），Docker 24+，Compose v2。
> 目标：在不写生产账本、不动生产照片的前提下，验证镜像、权限、去重、
> 常驻循环与热插拔；结论记录在第 4 节。
>
> 本文命令示例中的 `0.4.0` 是 2026-12-14 验收时的版本；复现时请替换为
> 当前版本 tag，不要覆盖发布 tag。

---

## 1. 验收环境

| 项目 | 值 |
|---|---|
| NAS 系统 | 飞牛 fnOS（Debian GNU/Linux 12 bookworm） |
| 架构 | x86_64 |
| Docker / Compose | Docker 28.5.2 / Compose v2.40.3 |
| 存储 | 系统盘 ext4；数据卷 `/vol1` 为 ZFS（启用 `trimacl`） |
| 外接存储 | `/vol00`（ext4，默认权限 `000`）；读卡器挂载为 `/vol00/<label>` |
| 测试卡 | exfat，64 GB，1790 个媒体文件（1772 JPG + 18 RAW，15.9 GiB） |
| 既有账本 | 16 段，2513 条已处理记录（此前由 SSH/SFTP 部署写入） |
| 既有照片库 | 2511 个文件，`monthly` 布局 |

容器用户：`1000:1001`（宿主 `Muzing:Users`），并通过 `group_add` 追加
宿主 `Administrators`（GID 1000）。这是 2026-12-14 验收时的环境值；当前
`docker/compose.example.yaml` 使用可调整的 `1000:1000`，实际部署请按宿主
UID/GID 与附加组调整，不要把验收值当作固定契约。

---

## 2. 安全边界

- 不写生产账本：真实卡测试使用生产账本的**副本**，确认 0 新增后才切回；
- 不动生产照片：首次同步指向 `photos-test`，并核对照片库文件数前后一致；
- 不使用 `privileged`、不挂载 Docker socket、不修改系统 Docker 配置；
- 只用只读方式挂载卡与既有照片库做诊断；
- 清理阶段只删除本轮新建的测试目录与临时镜像包。

---

## 3. 验收清单与步骤

### 3.1 镜像与配置

| ID | 项目 | 判定标准 | 状态 |
|---|---|---|---|
| D-01 | 实际仓库 Dockerfile 构建 | 构建成功；`uv sync` 完成 | [x] 通过（代理下 12 s） |
| D-02 | 离线导出/导入 | `export-image.sh` 产出约 190 MB tar.gz；`docker load` 成功 | [x] 通过 |
| D-03 | 镜像内工具 | `exiftool -ver` 有输出；`nasphotosync --help` 正常 | [x] 通过（13.25） |
| D-04 | compose 解析 | `docker compose config` 无错误，挂载点与用户正确 | [x] 通过 |
| D-05 | `doctor --offline --json` | 全部 `ok`，退出码 0 | [x] 通过 |
| D-05b | 可选 WebDAV 镜像内容（本轮新增） | 默认镜像不含 httpx；`WITH_WEBDAV=1` 镜像可导入 httpx；不发布官方 `-webdav` tag | [x] 本地验证通过（2026-12-18，`check-docker-image.py`；CI 冒烟已接入） |
| D-05c | SEC-09 镜像固定与隔离冒烟（2026-12-19） | Dockerfile 基础镜像固定 `tag@sha256:`、`uv sync --locked`、`/app` 非运行用户可写；`check-docker-image.py` 在 `--network none --cap-drop ALL --read-only --security-opt no-new-privileges:true` + `/tmp` tmpfs 容器中通过；compose 启用 `read_only: true`、`cap_drop: ["ALL"]`、`/tmp` tmpfs 与 `no-new-privileges`，只读容器内 `doctor --offline` 通过 | [x] 开发机本地验证通过（未在真实 NAS 长跑复测） |
| D-05d | SEC-14 Compose 进程数限制与发布标签契约（2026-12-20） | compose 示例增加 `pids_limit: 256` 且 `docker compose config --quiet` 通过；`docker.yml` 使用 metadata-action `type=pep440` + `flavor: latest=auto`（稳定版本更新 `:<version>`/`:<major>.<minor>`/`:latest`，预发布仅明确预发布 tag；仅推送 `v*` tag 发布，`workflow_dispatch`/PR 仅冒烟）；`publish` 使用 `fetch-depth: 0`，在登录/推送前校验 tag 提交位于 `origin/master` 历史且版本一致（`git merge-base --is-ancestor` + `uv run --locked python devtools/check-version.py --expect`），并启用 `provenance: mode=max` 与 `sbom: true` | [x] 本地静态契约与 compose 配置验证通过（2026-12-20；未触发真实 GHCR 发布或线上 attestation 校验） |

复现命令（在仓库根目录构建，NAS 上执行其余步骤）：

```bash
# 构建机（网络受限时按文档传代理与镜像源参数）
docker build --network host \
  --build-arg HTTP_PROXY=http://127.0.0.1:7890 \
  --build-arg HTTPS_PROXY=http://127.0.0.1:7890 \
  -t nas-photosync:0.4.0-local .

scripts/export-image.sh -t nas-photosync:0.4.0-local
scp nas-photosync-0.4.0-local.tar.gz NAS:/tmp/

# NAS
docker load -i /tmp/nas-photosync-0.4.0-local.tar.gz
cd /vol1/1000/docker/nas-photosync
docker compose config --quiet
docker compose run --rm nas-photosync \
  --config /config/config.yaml doctor --offline --json
```

### 3.2 权限与挂载

| ID | 项目 | 判定标准 | 状态 |
|---|---|---|---|
| D-06 | 容器内四目录可写 | `/photos`、`/state`、`/cache`、`/ledger` 写入探针成功 | [x] 通过 |
| D-07 | 真实照片库可读写 | 容器内可列目录并创建/删除探针文件 | [x] 通过 |
| D-08 | 卡目录可读 | `uid=1000` 加 `group_add: ["1000"]` 后可读 | [x] 通过 |
| D-09 | 父目录可穿越 | `/vol00` 为 `711` 时容器可访问 | [x] 通过 |

问题与结论：

- `/vol00` 默认 `000`，容器内 `Permission denied`；宿主普通用户也列不出目录。
  `chmod 711 /vol00`（仅穿越）后正常；
- fnOS 的 `trimacl` 对 `/vol1/1000/Photos` 的 UID 1000 放行，容器内可直接
  读写；外接存储没有这层兜底，必须依赖附加组。

### 3.3 识别、去重与账本

| ID | 项目 | 判定标准 | 状态 |
|---|---|---|---|
| D-10 | `inspect` 识别 | `is_camera: true`，`dcf_media`，媒体数正确 | [x] 通过（1790） |
| D-11 | `sync --dry-run` | 只分类不写入；目标目录与布局正确 | [x] 通过（`2026-11`/`2026-12`） |
| D-12 | 首次真实同步（账本副本） | 全部命中既有哈希，0 上传、0 失败 | [x] 通过（1790 already processed） |
| D-13 | 生产同步（真实账本） | 0 新增；照片库文件数与账本段数不变 | [x] 通过（2511 / 16） |
| D-14 | fast-skip | `trusted=1790`，跳过 15.9 GiB，整轮数秒 | [x] 通过（约 7 s） |
| D-15 | `status --json` | `total=processed=2511`，`segments=16` | [x] 通过 |
| D-16 | `audit --hash` | 无缺失、无变更、无未登记 | [x] 通过 |
| D-17 | `ledger import --from-nas` | 生成 `adopted` 事件与账本段 | [x] 通过（独立环境） |

### 3.4 常驻、健康与热插拔

| ID | 项目 | 判定标准 | 状态 |
|---|---|---|---|
| D-18 | `watch --loop` 启动 | 容器 `Up (healthy)`；自动发现卡并同步 | [x] 通过 |
| D-19 | `docker stop` | 退出码 0，无 OOM，日志含 `Received signal 15` | [x] 通过 |
| D-20 | 拔插热插拔 | 移除被识别；重新插入自动发现并再次同步 | [x] 通过（挂载名变化） |
| D-21 | 日志与轮转 | 无每秒刷屏；`json-file` 轮转生效 | [x] 通过（1 条检出日志/轮） |

热插拔观察：同一张卡重新插入后挂载名从 `RemovableDisk` 变为
`MassStorageClass`，容器通过 `rslave` 传播直接看到新挂载，无需重启。
卡片 UUID 保持 `linux-uuid:<UUID>`，fast-skip 继续命中。

---

## 4. 结果汇总

2026-12-14 首轮验收：D-01–D-21 全部通过。关键数据：

| 指标 | 结果 |
|---|---|
| 镜像体积 | 704 MB（磁盘）/ 190 MB（`gzip -1`） |
| 首次全量哈希 | 15.9 GiB，约 3 分 10 秒 |
| fast-skip 命中 | 15.9 GiB 跳过，约 7 秒 |
| 真实卡同步写入 | 0 文件、0 账本事件 |
| 健康检查 | `healthy` |
| 日志量 | 单轮约 20 行 |

---

## 5. 未覆盖与后续

| 项目 | 状态 |
|---|---|
| 群晖 / 威联通等其他 NAS | 未验证 |
| 容器内 WebDAV 连接真实 NAS 同步 | 部分验证（2026-12-19 开发机 Docker 0.7.0 `WITH_WEBDAV=1` 镜像连接真实 fnOS WebDAV 完成 sync/hash 校验/二次跳过/`audit --hash --adopt`；未在 NAS 本机 Docker 复测） |
| ARM64 镜像 | 未构建 |
| 大文件/视频上传、长时间运行 | 未验证 |
| 容器重建后的完整状态恢复 | 部分验证（`host_id` 保持） |
| GHCR 发布标签/attestation 线上行为（SEC-14） | 未触发真实发布；本地验证 workflow 静态契约与 compose 配置，首次发布后需用 `docker buildx imagetools inspect` 复核 `latest` 与 provenance/SBOM attestation |
| 仅图形界面操作（fnOS Docker GUI） | 未按 GUI 流程验收 |
| 原生 SMB/FTP 后端 | 明确不做；使用 WebDAV 或 OS 挂载 + `local` |
| 跨主机目标锁、多卡队列 | 未实现 |

---

## 6. 复现检查表（下次交付前）

- [ ] 仓库 Dockerfile 构建成功，镜像 tag 带 `-local` / `-local-webdav` 等后缀，不覆盖发布 tag；基础镜像仍固定 `tag@sha256:`；
- [ ] 默认镜像不含 httpx；如验证 WebDAV 变体，`WITH_WEBDAV=1` 镜像通过 `devtools/check-docker-image.py`（隔离参数）；
- [ ] compose 使用 `read_only: true`、`cap_drop: ["ALL"]`、`pids_limit: 256`、`/tmp` tmpfs 与 `no-new-privileges` 时，`docker compose config` 与容器内写入/`doctor --offline` 正常；
- [ ] 发布 workflow 仅在推送 `v*` tag 时推镜像；publish 在登录/推送前校验 tag 属于 `origin/master` 历史且与版本一致；稳定版本更新 `latest`，预发布（如 `v0.8.0rc1`）只产生明确预发布 tag，不移动 `latest`；镜像附带 provenance/SBOM attestation；
- [ ] `doctor --offline` 全部 `ok`；
- [ ] 容器内四个可写目录与照片库写入探针通过；
- [ ] `inspect` 识别为相机卡，媒体数与卡一致；
- [ ] 首次同步使用账本副本，确认 0 新增后再切生产账本；
- [ ] `status` 计数与既有账本一致，照片库文件数不变；
- [ ] fast-skip 命中，整轮时间与本文同数量级；
- [ ] `watch --loop` + `docker stop` 退出码为 0；
- [ ] 拔插一次，确认自动重新发现；
- [ ] 日志轮转生效、无每秒刷屏；
- [ ] 清理测试目录与临时镜像包，生产账本/照片未被改动。
