# NAS Docker 实机验收指南

> 文档类型：实机验收指南
> 状态：已执行（2026-12-14 fnOS 首轮；2026-12-18 可选 WebDAV 镜像内容检查；2026-12-19 SEC-09 镜像固定与隔离冒烟；2026-12-20 SEC-14 Compose 进程数限制与发布标签契约；2026-12-24 可选 Timezone 镜像内容检查、官方 Timezone 变体发布契约与 0.10.0 发布后 GHCR attestation 复核）
> 最后更新：2027-01-01
> 读者：维护者、需要复现 NAS 容器部署的开发者
>
> 相关文档：
> [`../design/docker-deployment-design.md`](../design/docker-deployment-design.md)（镜像结构、权限与分发设计）、
> [`../../user/install-nas-docker.md`](../../user/install-nas-docker.md)（用户安装步骤）、
> [`../design/backend-architecture.md`](../design/backend-architecture.md)（目标后端契约）、
> [`../roadmap.md`](../roadmap.md)（未覆盖缺口）
>
> 适用范围：Linux NAS（本轮为飞牛 fnOS），Docker 24+，Compose v2。
> 目标：在不写生产账本、不动生产照片的前提下，验证镜像、权限、去重、常驻循环与热插拔。
> 本文命令示例中的版本标签为验收时示例；复现时替换为当前版本 tag，不要覆盖发布 tag。

---

## 1. 验收环境

| 项目 | 值 |
|---|---|
| NAS 系统 | 飞牛 fnOS（Debian 12） |
| 架构 | x86_64 |
| Docker / Compose | Docker 28.5.2 / Compose v2.40.3 |
| 存储 | 系统盘 ext4；数据卷 ZFS（启用厂商 ACL） |
| 外接存储 | 默认父目录不可穿越；读卡器挂载名不稳定 |
| 测试卡 | exFAT 64 GB，混合 JPG/RAW 媒体 |
| 既有账本/照片库 | 使用生产账本副本与隔离照片目录做首次验证 |

容器用户与附加组按宿主 UID/GID 调整；验收时的用户/组值不是固定契约。当前 compose 示例使用可调整的用户/组与附加组，实际部署请按宿主权限调整。

---

## 2. 安全边界

不写生产账本：真实卡测试使用生产账本副本，确认 0 新增后才切回。不动生产照片：首次同步指向隔离照片目录，并核对照片库文件数前后一致。不使用 privileged、不挂载 Docker socket、不修改系统 Docker 配置。只用只读方式挂载卡与既有照片库做诊断。清理阶段只删除本轮新建的测试目录与临时镜像包。

---

## 3. 验收清单与步骤

### 3.1 镜像与配置

| ID | 项目 | 判定标准 | 状态 |
|---|---|---|---|
| D-01 | 实际仓库 Dockerfile 构建 | 构建成功，锁定依赖安装完成 | 通过 |
| D-02 | 离线导出/导入 | 导出压缩包，目标机 docker load 成功 | 通过 |
| D-03 | 镜像内工具 | exiftool 有输出，CLI 帮助正常 | 通过 |
| D-04 | compose 解析 | compose config 无错误，挂载点与用户正确 | 通过 |
| D-05 | doctor --offline --json | 全部 ok，退出码 0 | 通过 |
| D-05b | 可选 WebDAV 镜像内容 | 默认镜像不含 httpx；WITH_WEBDAV=1 镜像可导入 httpx；不发布官方 -webdav tag | 本地验证通过，CI 冒烟已接入 |
| D-05c | SEC-09 镜像固定与隔离冒烟 | 基础镜像固定 digest、锁定安装、程序目录非运行用户可写；隔离模式镜像检查通过；compose 只读根文件系统/丢弃 capability/tmpfs/no-new-privileges，只读容器内 doctor 通过 | 开发机本地验证通过（未在真实 NAS 长跑复测） |
| D-05d | SEC-14 Compose 进程数限制与发布标签契约 | compose 示例限制进程数且 config 通过；发布 workflow 使用 PEP 440 标签与 latest=auto，仅 v* tag 发布，publish 校验 tag 祖先与版本一致，启用 provenance/SBOM | 本地静态契约与 compose 配置验证通过；2026-12-24 0.10.0 发布后已复核 GHCR 默认与 Timezone 两组标签 digest 一致且包含 attestation manifest |
| D-05e | 可选 Timezone 镜像内容与发布 | 默认镜像不含 timezonefinder；WITH_TIMEZONE=1 镜像可导入 timezonefinder 且 timezonefinder_available() 为真、不含 httpx；官方发布 `<version>-timezone` / `<major>.<minor>-timezone` / `:latest-timezone` 变体（预发布只发 `<version>-timezone`）；CI 冒烟构建 Timezone 变体 | 本地验证通过，CI 冒烟与发布契约已接入 |

复现关键命令（构建机执行构建，NAS 执行其余步骤）：

```bash
docker build -t nas-photosync:<version>-local .
scripts/export-image.sh -t nas-photosync:<version>-local
# 目标机
docker load -i nas-photosync-<version>-local.tar.gz
docker compose config --quiet
docker compose run --rm nas-photosync --config /config/config.yaml doctor --offline --json
```

网络受限时按用户文档传代理与镜像源 build-arg；基础镜像覆盖仍保留 digest。

### 3.2 权限与挂载

| ID | 项目 | 判定标准 | 状态 |
|---|---|---|---|
| D-06 | 容器内持久目录可写 | 照片/状态/缓存/账本目录写入探针成功 | 通过 |
| D-07 | 真实照片库可读写 | 容器内可列目录并创建/删除探针文件 | 通过 |
| D-08 | 卡目录可读 | 对齐 UID/GID 与附加组后可读 | 通过 |
| D-09 | 父目录可穿越 | 外接存储父目录授予穿越位后容器可访问 | 通过 |

关键结论：外接存储父目录默认不可访问时，只授予穿越位即可，不要 chmod 777；厂商 ACL 可能只对数据卷放行，外接存储必须依赖附加组与穿越位。

### 3.3 识别、去重与账本

| ID | 项目 | 判定标准 | 状态 |
|---|---|---|---|
| D-10 | inspect 识别 | 识别为相机卡，媒体数正确 | 通过 |
| D-11 | sync --dry-run | 只分类不写入，目标目录与布局正确 | 通过 |
| D-12 | 首次真实同步（账本副本） | 全部命中既有哈希，0 上传、0 失败 | 通过 |
| D-13 | 生产同步（真实账本） | 0 新增；照片库文件数与账本段数不变 | 通过 |
| D-14 | fast-skip | trusted 命中，跳过整卡读取，整轮数秒级 | 通过 |
| D-15 | status --json | 计数与既有账本一致 | 通过 |
| D-16 | audit --hash | 无缺失、无变更、无未登记 | 通过 |
| D-17 | ledger import --from-nas | 生成 adopted 事件与账本段 | 通过（独立环境） |

### 3.4 常驻、健康与热插拔

| ID | 项目 | 判定标准 | 状态 |
|---|---|---|---|
| D-18 | watch --loop 启动 | 容器 healthy，自动发现卡并同步 | 通过 |
| D-19 | docker stop | 退出码 0，无 OOM，日志记录停止信号 | 通过 |
| D-20 | 拔插热插拔 | 移除被识别；重新插入自动发现并再次同步 | 通过（挂载名变化） |
| D-21 | 日志与轮转 | 无每秒刷屏，json-file 轮转生效 | 通过 |

热插拔观察：同一张卡重新插入后挂载名可能变化，容器通过 rslave 传播直接看到新挂载，无需重启；卡片 UUID 保持稳定，fast-skip 继续命中。

---

## 4. 结果汇总

2026-12-14 首轮验收 D-01～D-21 全部通过；后续 D-05b/c/d/e 补充本地/静态契约验证通过。关键量级：镜像导出压缩包约百 MB 级；首次全量哈希为分钟级；fast-skip 命中为秒级；真实卡同步 0 文件/0 账本事件；健康检查 healthy；单轮日志量低。具体数值随版本与卡规模变化，不作为固定契约。

---

## 5. 未覆盖与后续

| 项目 | 状态 |
|---|---|
| 群晖 / 威联通等其他 NAS | 未验证 |
| NAS 本机 Docker 内原生 WebDAV 完整复测 | 部分验证（开发机 Docker 已连接真实 fnOS WebDAV 完成同步/哈希/二次跳过/审计采纳；未在 NAS 本机 Docker 复测） |
| ARM64 镜像 | 未构建 |
| 大文件/视频上传、长时间运行 | 未验证 |
| 容器重建后的完整状态恢复 | 部分验证（host_id 保持） |
| GHCR 发布标签/attestation 线上行为 | 2026-12-24 0.10.0 发布后已复核默认与 Timezone 标签 digest 一致且包含 attestation manifest；其他版本与异常/回滚场景未逐一演练 |
| 仅图形界面操作 | 未按 GUI 流程验收 |
| 原生 SMB/FTP 后端 | 明确不做；使用 WebDAV 或 OS 挂载 + local |
| 跨主机目标锁、多卡队列 | 未实现 |

缺口优先级见 [`../roadmap.md`](../roadmap.md)。

---

## 6. 复现检查表（下次交付前）

- [ ] 仓库 Dockerfile 构建成功，镜像 tag 带 `-local` / `-local-webdav` / `-local-timezone` 后缀，不覆盖发布 tag；基础镜像仍固定 digest。
- [ ] 默认镜像不含 httpx 与 timezonefinder；如验证 WebDAV 或 Timezone 变体，WITH_WEBDAV=1 / WITH_TIMEZONE=1 镜像分别通过隔离模式镜像检查。
- [ ] compose 使用只读根文件系统、丢弃 capability、进程数限制、tmpfs 与 no-new-privileges 时，config 与容器内写入/doctor 正常。
- [ ] 发布 workflow 仅在推送 v* tag 时推镜像；publish 校验 tag 祖先与版本一致；稳定版本更新 latest 与 Timezone 对应 `-timezone` tag，预发布只产生明确预发布 tag（含 `-timezone`）；默认与 Timezone 镜像附带 provenance/SBOM，不发布官方 `-webdav` tag。
- [ ] doctor --offline 全部 ok。
- [ ] 容器内持久目录与照片库写入探针通过。
- [ ] inspect 识别为相机卡，媒体数与卡一致。
- [ ] 首次同步使用账本副本，确认 0 新增后再切生产账本。
- [ ] status 计数与既有账本一致，照片库文件数不变。
- [ ] fast-skip 命中，整轮时间与本文同数量级。
- [ ] watch --loop + docker stop 退出码为 0。
- [ ] 拔插一次，确认自动重新发现。
- [ ] 日志轮转生效、无每秒刷屏。
- [ ] 清理测试目录与临时镜像包，生产账本/照片未被改动。
