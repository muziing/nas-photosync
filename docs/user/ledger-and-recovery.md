# 账本、缓存与恢复

> 文档类型：使用指南
> 状态：当前
> 适用平台：Linux / Windows
> 最后更新：2027-01-01

本文解释 NAS PhotoSync 如何判断「这张照片是否已经处理过」，以及删除、恢复、对账、审计和定时维护的操作方式。数据模型的完整设计见 [`../dev/design/ledger-design.md`](../dev/design/ledger-design.md)。日常插卡同步、缓存与快速跳过见 [`daily-use.md`](daily-use.md)；本页重点是无损恢复和维护命令。

---

## 1. 先记住三件事

1. **NAS 上的账本是唯一真相**：它记录每个内容哈希是否处理过；
2. **本地 SQLite 和卡片清单只是缓存**：可以删除重建，不承担真相来源；
3. **删除 NAS 照片不会导致下次插卡重传**：账本事件仍然存在；需要重传时必须显式执行 `restore`。

---

## 2. 数据都放在哪里

| 数据 | 默认位置 | 作用 | 能否删除 |
|---|---|---|---|
| NAS 账本 | 远程后端为 `destination.ledger_root`（推荐/示例路径 `/volume1/.nas-photosync/ledger`，需自行配置）；`local` 后端为 `destination.local.ledger_dir` | 「处理过」的唯一真相 | 不能随意删除 |
| 本地账本镜像 | `~/.local/share/nas-photosync/ledger` | NAS 账本的本地副本 | 可重新拉取 |
| outbox | `~/.local/share/nas-photosync/outbox` | 尚未成功推送到 NAS 的事件 | **不要删除** |
| SQLite 缓存 | `~/.local/share/nas-photosync/cache.db` | 加速查询、保存状态 | 可删除后重建 |
| 卡片清单 | `cache.db` 同目录的 `manifest.db` | 快速跳过用的本地清单 | 可删除，下次全量哈希 |
| 照片 | 远程后端为 `destination.photos_root`；`local` 后端优先 `destination.local.photos_dir`（为空且 `destination.photos_root` 已配置时回退到后者） | 照片内容本体；`photos.layout` 决定平铺或 `YYYY-MM` 月度目录 | 由用户管理 |

账本以内容哈希识别照片/视频，并记录本地拍摄时间、UTC 偏移和绝对 UTC 时刻；GPS 坐标只在内存中使用，不会写入账本或日志。账本中的文件位置是相对当前目标后端照片根目录的路径：远程后端为 `destination.photos_root`，`local` 后端为 `destination.local.photos_dir`（为空且 `destination.photos_root` 已配置时回退到后者）；使用 `photos.layout: monthly` 时会包含 `YYYY-MM/` 前缀，旧平铺路径仍然有效。

---

## 3. 账本语义

账本持久状态只有 `processed` 与 `forgotten`；`ignored` 是 `processed` 状态下最近一次事件为显式忽略的语义标记，不是独立持久状态。

| 事件/状态 | 含义 | 下次同步是否上传 |
|---|---|---|
| `uploaded` / `adopted` → `processed` | 已上传或已采纳 | 否 |
| `ignored` → 仍为 `processed` | 用户显式忽略 | 否 |
| `forgotten` | 用户显式要求重新处理 | 是 |

账本是只追加的：恢复不会删除旧事件，而是追加一个 `forgotten` 事件。

### 3.1 校验、损坏与 outbox 安全性

- 每个账本段默认都有 `.sha256` 校验文件（`ledger.verify_segments: false` 时新推送的段不写边车）。普通拉取遇到缺失、格式错误或摘要不一致会报错并跳过该段；`verify-card` 等严格拉取始终强制要求并校验边车，忽略 `ledger.verify_segments: false`，缺失边车会失败并判定 `incomplete`；
- 本地账本镜像在回放前校验摘要；不一致的段不会进入缓存，`ledger pull` 会尝试重新下载，`rebuild` 会跳过并报错。旧版本无校验信息的镜像段会告警后兼容回放并补记校验值；
- 账本事件会校验字段类型、范围和路径（拒绝 `..`、绝对路径、反斜杠和控制字符等）。损坏或非法事件不会让缓存崩溃：非严格模式跳过并汇总告警，严格模式失败；
- outbox 内容原子写入，并在推送前整段校验；截断或含非法事件的段会保留在 outbox 并报错，不会被应用、推送、移出或覆盖 NAS 上已有段；
- 每台主机只写自己的 `ledger/<host_id>/` 目录。多台主机互不信任时，建议在 NAS 上为每台主机配置独立账号或 ACL，只允许写各自目录；
- 本地清单与账本缓存的权限、属主异常会在启动时处理：拒绝信任旧缓存，必要时从 NAS 严格账本重建并禁用本轮快速跳过，详见 [`daily-use.md`](daily-use.md) 第 2 节；
- 旧版本写入的账本事件若包含新规则拒绝的路径（如含冒号、反斜杠、控制字符或 `..`），普通回放会告警跳过，严格拉取和 `verify-card` 会判定不完整；必要时人工审查后用 `audit --hash --adopt` 为现存照片补登记。

**信任边界**：上述校验能发现传输/存储损坏、截断、部分写入、单文件意外改动与路径伪造，但同目录 `.sha256` 边车和段可被同一账本写权限者一起替换。被攻陷的 NAS 或拥有账本写权限的攻击者可以伪造合法事件、边车和照片文件；因此账本与 `verify-card` 都不提供被攻陷 NAS 场景下的可信备份证明，重要照片请保留独立的可信副本或 NAS 侧快照。

### 3.2 从 V1 账本升级到 V2

V2 账本不再保存 IANA 时区名，也不再提供 V1/V2 双读取层；新版本会明确拒绝 V1 账本段。升级到使用 V2 账本的版本前，需先停止同步与维护任务，再运行源码仓库中的一次性迁移工具 `devtools/migrations/migrate_ledger_v1_to_v2.py`（不随 PyPI wheel 或容器镜像分发）。

1. 确认本地 outbox 已推送；若 outbox 仍有 V1 待推送段，迁移时为同一命令追加 `--outbox-root <outbox 目录>`（例如 `~/.local/share/nas-photosync/outbox`）。
2. `local` 后端可直接迁移配置的账本目录；`sftp` / `webdav` 后端先在本机把 NAS 账本目录复制到本地可访问的目录，迁移完成后再替换 NAS 上的账本根，原 V1 目录保留作备份。
3. 先 dry-run 校验，再执行 `--apply` 写入；工具会保留带时间戳的 V1 备份，并把迁移后的目录原子切换到位：

```bash
# /path/to/ledger 替换为实际账本目录或本地副本
uv run python devtools/migrations/migrate_ledger_v1_to_v2.py /path/to/ledger
uv run python devtools/migrations/migrate_ledger_v1_to_v2.py /path/to/ledger --apply
```

4. 备份并移走本地的 `cache.db` 与 `ledger/` 镜像（不要删除 `outbox/` 和 `host_id`），再执行 `nasphotosync ledger pull --force` 从 V2 账本重新拉取并重建缓存。旧的 V1 SQLite 缓存即使保留也会在打开时被丢弃重建，但本地 V1 镜像不会自动转换。

迁移会保留旧事件的 `taken_at` 作为 `captured_at_utc`，由旧 `exif_time` 与 `taken_at` 之差推导 `utc_offset_minutes`，并把 `offset_source` 标为 `legacy_v1`。迁移不改变已处理哈希集合，不需要重新上传照片。

---

## 4. 删除 NAS 照片不会重传

这是设计上的核心行为：

- 你在 NAS 照片应用里删除一张废片；
- 文件从照片目录消失，但账本中的 `uploaded` 事件仍然存在；
- 下次插入同一张 SD 卡，NAS PhotoSync 看到内容哈希已是 `processed`，跳过上传。

`reconcile` 会把该文件标记为 `missing`，但这只用于报告，不改变上传决策。

如果你确实想让它重新上传（会修改 NAS 账本，请先确认 `<hash>`）：

```bash
# 为指定内容哈希追加 forgotten 事件，允许未来同步重新上传；不会恢复已删除的文件
nasphotosync restore <hash>
```

批量恢复所有 `missing`（**批量写入账本事件**，执行前先运行 `nasphotosync status` 或 `reconcile` 核对范围）：

```bash
# --missing 选择 present=0 的全部照片；--yes 跳过二次确认
nasphotosync restore --missing --yes
```

上传时若 NAS 上已有同名但内容不同的文件，程序不会覆盖，而是保存为 `原名__<内容哈希前 8 位>.扩展名`；内容相同的重复上传会复用已有文件。

---

## 5. 常用命令

下表只列出常用操作入口；命令参数、输出字段和完整语义以 [`commands.md`](commands.md) 对应章节为准。

| 操作 | 命令 | 参考 |
|---|---|---|
| 查看状态 | `nasphotosync status` | [`commands.md`](commands.md) 第 5 节 |
| 拉取或修复本地镜像 | `nasphotosync ledger pull`（必要时 `--force`） | [`commands.md`](commands.md) 第 6 节 |
| 从 NAS 已有照片初始化账本 | `nasphotosync ledger import --from-nas` | [`commands.md`](commands.md) 第 6 节 |
| 重建本地缓存 | `nasphotosync rebuild` | [`commands.md`](commands.md) 第 7 节 |
| 目录对账 | `nasphotosync reconcile` | [`commands.md`](commands.md) 第 8 节 |
| 全量哈希审计 | `nasphotosync audit --hash`（`--adopt` 纳入未登记文件） | [`commands.md`](commands.md) 第 9 节 |
| 核验卡片是否已备份 | `nasphotosync verify-card` | [`commands.md`](commands.md) 第 17 节 |
| 导出本地账本 | `nasphotosync ledger export --out FILE` | [`commands.md`](commands.md) 第 6 节 |
| 允许重新上传 | `nasphotosync restore <hash>`（或 `--missing --yes`） | [`commands.md`](commands.md) 第 10 节 |

---

## 6. 定时维护（Linux）

Ubuntu / Debian 等 systemd 系统可以安装两个 timer：

| timer | 时间 | 作用 |
|---|---|---|
| `nas-photosync-reconcile.timer` | 每天 03:00 | 扫描 NAS 目录，更新 `present` |
| `nas-photosync-audit.timer` | 每周一 04:00 | 计算全量 SHA-256（WebDAV 为流式下载计算） |

安装（推荐 PyPI 安装用户使用 `system` 命令；源码目录也可使用 `sudo scripts/install-timers.sh`）：

```bash
# 安装并启用每日 reconcile 与每周 audit timer；需要 root；不会修改照片或账本内容
sudo "$(command -v nasphotosync)" system install-timers
```

查看：

```bash
# 查看 timer 下次触发时间和上次运行时间；正常应看到两个 nas-photosync-* timer
systemctl list-timers --all 'nas-photosync-*'
# 查看最近一次每日对账日志
sudo journalctl -u nas-photosync-reconcile -n 100 --no-pager
# 查看最近一次每周审计日志
sudo journalctl -u nas-photosync-audit -n 100 --no-pager
```

手动触发：

```bash
# 立即手动执行一次目录对账（只更新 present/missing，不读取文件内容）
sudo systemctl start nas-photosync-reconcile.service
# 立即手动执行一次全量哈希审计（WebDAV 会流式下载，耗时和流量较大）
sudo systemctl start nas-photosync-audit.service
```

卸载（不会删除账本、照片、缓存或日志）：

```bash
# 停止、禁用并移除两个 timer 及对应 service；不会删除账本、照片、缓存或日志
sudo "$(command -v nasphotosync)" system uninstall-timers
```

定时任务与插卡同步共用本地操作锁：

- 插卡同步遇到维护任务时快速失败；
- 维护任务会等待同步结束后执行（只读的 `ledger export` 不获取操作锁）；
- 关机错过执行时间时，`Persistent=true` 会在下次开机后补跑。

---

## 7. 本地缓存损坏或丢失

可以安全删除 SQLite 缓存和卡片清单，然后重建：

```bash
# 先确认当前状态；status 只读取状态，不会停止正在运行的其他同步/维护任务
nasphotosync status

# 删除本地 SQLite 缓存和卡片清单（示例路径，以 state.dir / 配置为准）；不要删除 ledger/ 或 outbox/
rm ~/.local/share/nas-photosync/cache.db
rm ~/.local/share/nas-photosync/manifest.db

# 重新拉取 NAS 账本并推送本地 outbox，再从本地镜像重建缓存
nasphotosync ledger pull
nasphotosync rebuild
```

结果：

- 已上传照片不会重复上传；
- 下一次插入相机卡时，因为清单为空，会重新全量哈希一次；
- `present` 状态可由 `reconcile` 刷新；远端可达时 `rebuild` 也会拉取远端目录并刷新 `present`。

不要删除 `outbox_dir`，除非你确认其中没有尚未推送的账本事件。

---

## 8. 账本丢失怎么办

如果 NAS 账本目录被误删，只能用 NAS 上**当前仍存在**的照片重建：

```bash
# 扫描 NAS 现存照片并生成 adopted 事件；已被删除的照片无法通过此命令恢复
nasphotosync ledger import --from-nas
```

这会为现存照片生成 `adopted` 事件。已经被删除的照片没有文件可扫描，其历史记录无法恢复；如果 SD 卡里还保留这些照片，下一次同步会把它们当作新照片重新上传。这是账本方案唯一的硬边界。`backend: webdav` 也可执行该命令，但会逐个流式下载现存照片到本地临时文件计算哈希与元数据，需要足够带宽与本地临时空间。

因此：

- 不要把账本目录放在临时存储；
- 建议定期备份 NAS 账本目录（`destination.ledger_root` 或 `destination.local.ledger_dir`）；`ledger export --out FILE` 生成的合并导出文件权限为 `0600`，适合作为备份输入或分析材料；
- 不要把账本目录和照片目录混在一起，避免误删。

---

## 9. 多台电脑

`ledger.host_id` 默认自动生成，用于记录事件来源。多台电脑共用同一个 NAS 账本时：

- 保持 `host_id` 留空，让每台机器自动生成自己的标识；如需显式配置，只能使用 1–64 位字母、数字、`.`、`_`、`-` 且不能为 `.`/`..`，非法配置会报错；已有 `host_id` 文件内容非法时会告警并重新生成；旧标识对应的本地镜像、outbox 与 journal 目录不会自动迁移或清理，需要按告警人工确认；
- 两台机器都会拉取同一份账本，因此一台机器上传并写入账本后，另一台不会重传；
- 当前版本没有跨主机锁：多台电脑共用同一个 NAS 时，可以同时各自同步不同的卡；如果不同电脑同时处理了相同内容，可能重复传输并多写一条账本事件。同一张卡在上一台电脑的账本还没同步到 NAS 时换到另一台电脑，也可能被重复处理。这些情况只会多花读取和传输时间，不会导致数据丢失；
- 并发写入不会覆盖已有最终文件，也不会把一台机器的内容记到另一台机器的哈希下；配置一致时相同内容会复用已有文件，远端临时文件按主机和运行批次隔离；
- 如果两台机器生成同名目标但内容不同，后到者会使用带内容哈希后缀的新文件名。

---

## 10. 安全操作清单

- [ ] 不要删除 NAS 账本目录；
- [ ] 不要删除本地 `outbox`；
- [ ] 删除缓存前先停止同步；
- [ ] 恢复照片用 `restore`，不要删除账本；
- [ ] 定期备份 NAS 账本；
- [ ] 修改 `destination.ledger_root` / `destination.local.ledger_dir` 前先备份旧账本；
- [ ] 全量审计和恢复操作前，确认 NAS 空间和网络稳定。

---

**相关**：[用户文档入口](README.md) · [命令参考](commands.md) · [配置参考](configuration.md) · [故障排查](troubleshooting.md)
