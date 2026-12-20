# 账本、缓存与恢复

> 文档类型：使用指南
> 状态：当前
> 适用平台：Linux / Windows
> 最后更新：2026-12-19

本文解释 NAS PhotoSync 如何判断「这张照片是否已经处理过」，以及删除、恢复、
对账、审计和定时维护的操作方式。数据模型的完整设计见
[`../dev/design/ledger-design.md`](../dev/design/ledger-design.md)。

---

## 1. 先记住三件事

1. **NAS 上的账本是唯一真相**：它记录每个内容哈希是否处理过；
2. **本地 SQLite 和卡片清单只是缓存**：可以删除重建，不承担真相来源；
3. **删除 NAS 照片不会导致下次插卡重传**：账本事件仍然存在；需要重传时必须
   显式执行 `restore`。

---

## 2. 数据都放在哪里

| 数据 | 默认位置 | 作用 | 能否删除 |
|---|---|---|---|
| NAS 账本 | 远程后端为 `destination.ledger_root`（默认 `/volume1/.nas-photosync/ledger`）；`local` 后端为 `destination.local.ledger_dir` | 「处理过」的唯一真相 | 不能随意删除 |
| 本地账本镜像 | `~/.local/share/nas-photosync/ledger` | NAS 账本的本地副本 | 可重新拉取 |
| outbox | `~/.local/share/nas-photosync/outbox` | 尚未成功推送到 NAS 的事件 | **不要删除** |
| SQLite 缓存 | `~/.local/share/nas-photosync/cache.db` | 加速查询、保存状态 | 可删除后重建 |
| 卡片清单 | `cache.db` 同目录的 `manifest.db` | 快速跳过用的本地清单 | 可删除，下次全量哈希 |
| 照片 | `destination.photos_root` | 照片内容本体；`photos.layout` 决定平铺或 `YYYY-MM` 月度目录 | 由用户管理 |

账本以内容哈希识别照片/视频，并记录拍摄时间与时区；GPS 坐标只在内存中使用，
不会写入账本或日志。账本中的文件位置是相对 `destination.photos_root` 的路径；
使用 `photos.layout: monthly` 时会包含 `YYYY-MM/` 前缀，旧平铺路径仍然有效。

---

## 3. 账本语义

| 状态 | 含义 | 下次同步是否上传 |
|---|---|---|
| `processed` | 已上传、已采纳或已被忽略 | 否 |
| `forgotten` | 用户显式要求重新处理 | 是 |
| `ignored` | 用户显式忽略 | 否 |

账本是只追加的：恢复不会删除旧事件，而是追加一个 `forgotten` 事件。

### 3.1 校验、损坏与 outbox 安全性

- 每个账本段都有 `.sha256` 边车；`verify-card` 等严格拉取**始终**校验边车，
  即使配置 `ledger.verify_segments: false` 也会忽略该开关并强制校验；普通
  拉取遇到边车缺失、格式错误或摘要不一致时会明确报错并跳过该段，不再静默
  继续；
- 本地账本镜像在回放前校验 SQLite 中记录的摘要与本地 `.sha256` 边车；
  不一致的段不会进入缓存，`ledger pull` 会尝试从 NAS 重新下载，`rebuild`
  会跳过并报错；旧版本既无摘要也无边车的镜像段会告警后兼容回放并补记摘要；
- 账本事件会严格校验字段类型、数值范围和路径（拒绝 `..`、绝对路径、反斜杠、
  控制字符等）；损坏或恶意事件不会让本地缓存崩溃，非严格模式跳过并汇总
  告警，严格模式直接失败；
- outbox 段先写同目录临时文件并 `fsync` 后原子替换；`flush_outbox` 在推送前
  严格解析整段，截断或含非法事件的段会保留在 outbox 并报错，不会应用、推送、
  移出或覆盖 NAS 上已有的同名段；
- 每台主机只写自己的 `ledger/<host_id>/` 目录。如果多台主机互不信任，建议在
  NAS 上为每台主机配置独立账号/ACL，只允许写各自的 `<host_id>/` 目录；
- 本地镜像段/边车按原始换行读写，Windows 不会把 LF 转成 CRLF；
  `flush_outbox` 在读取/应用前拒绝符号链接或越界的 outbox 段，`append` 在
  推送前复核整段序列化 JSONL；
- POSIX 下状态目录、本地镜像、outbox 与 journal 目录初始化为 `0700`，其中的
  SQLite/WAL/SHM、manifest、`host_id`、账本段/边车、outbox、journal 与锁文件为
  `0600`；临时文件使用随机名/`O_EXCL`/`O_NOFOLLOW`，符号链接段在拉取、重建与
  `ledger export` 时被跳过，预置符号链接不会被写穿；若启动时发现 `cache.db`
  /WAL/SHM/父目录权限或属主异常，会立即清空本地缓存并写入持久化不可信标记，
  同步/在线完整核验会从 NAS 严格账本重建，只有严格重建成功后才清除标记；
  本轮不使用不可信本地 `processed` 跳过上传，也不写入清单验证标记；
- 每个哈希的状态版本 `rev` 上限为 1,000,000：达到上限后 `restore` / `ignore`
  或同步会明确报错并安全跳过/返回 1，不会写入非法事件；
- **旧账本兼容边界**：SEC-01 之前写入的事件若在 `name`/`src` 中含冒号、反斜杠、
  控制字符或 `..`/绝对路径，新 schema 会拒绝：普通回放告警跳过，严格拉取和
  `verify-card` 会判定不完整。必要时请人工审查并用 `audit --hash --adopt`
  为现存照片补登记。

**信任边界**：上述校验能发现传输/存储损坏、截断、部分写入、单文件意外改动
与路径伪造，但同目录 `.sha256` 边车和段可被同一账本写权限者一起替换。
被攻陷的 NAS 或拥有账本写权限的攻击者可以伪造合法事件、边车和照片文件；
因此账本与 `verify-card` 都不提供被攻陷 NAS 场景下的可信备份证明，重要照片
请保留独立的可信副本或 NAS 侧快照。

---

## 4. 删除 NAS 照片不会重传

这是设计上的核心行为：

- 你在 NAS 照片应用里删除一张废片；
- 文件从照片目录消失，但账本中的 `uploaded` 事件仍然存在；
- 下次插入同一张 SD 卡，NAS PhotoSync 看到内容哈希已是 `processed`，跳过上传。

`reconcile` 会把该文件标记为 `missing`，但这只用于报告，不改变上传决策。

如果你确实想让它重新上传：

```bash
nasphotosync restore <hash>
```

批量恢复所有 `missing`：

```bash
nasphotosync restore --missing --yes
```

---

## 5. 常用命令

### 查看状态

```bash
nasphotosync status
```

会先推送 outbox、拉取 NAS 账本，再显示：

| 字段 | 含义 |
|---|---|
| `total` | 账本中的内容总数 |
| `processed` | 已处理 |
| `forgotten` | 已恢复、允许重新上传 |
| `present` | 已知位置当前存在 |
| `missing` | 已知位置当前不存在 |
| `unknown_presence` | 尚未对账 |

### 拉取账本

```bash
nasphotosync ledger pull
nasphotosync ledger pull --force    # 重新下载所有远端段，修复本地镜像
```

### 从 NAS 已有照片初始化账本

```bash
nasphotosync ledger import --from-nas
```

扫描 NAS 照片目录，为现有文件生成 `adopted` 事件。适合首次接管已有照片库。
`local` 在进程内计算 SHA-256，并以 argv 列表（不经过 shell、路径前加 `--`）
调用本机 `exiftool`；SFTP 通过远端 shell 调用 `sha256sum` 与 `exiftool`（路径
必须为绝对 POSIX 路径且命令使用 `--`）；`backend: webdav` 会逐个流式下载候选
文件到本地临时文件，在客户端计算哈希并解析元数据，因此需要足够下载流量与
容纳最大单文件的本地临时空间。

### 重建本地缓存

```bash
nasphotosync rebuild
```

从本地账本镜像回放，重建 SQLite；随后尝试拉取远端最新段并校验 NAS 文件。
远端不可达时，本地回放仍会执行。

### 目录对账

```bash
nasphotosync reconcile
```

扫描 NAS 目录，更新 `present` / `missing`。只列目录，不读取文件内容，适合
每天运行。

### 全量哈希审计

```bash
nasphotosync audit --hash
nasphotosync audit --hash --adopt
```

校验全部远端照片的 SHA-256（`local`/SFTP 在目标端计算，WebDAV 流式下载到
客户端计算），检查：

- 缺失：账本有、NAS 上没有；
- 内容变化：同名文件内容与账本不一致；
- 未登记：NAS 上有、账本没有。

`--adopt` 会把未登记文件纳入账本；在 WebDAV 下与 `--hash` 合并为单次流式下载：
每个候选文件只下载一次（临时磁盘需容纳最大单文件）；仅未登记文件额外解析
元数据。

### 核验卡片是否已备份（`verify-card`）

```bash
nasphotosync verify-card
nasphotosync verify-card --json
```

`verify-card` 从卡这一侧回答“是否可以格式化”：默认现场读取卡上同步范围内的
每个受支持媒体并计算完整哈希，只有全部证明已处理、NAS 位置存在且大小一致时
才返回 `safe`。`--quick` 和 `--offline` 只提供有限结论，不会给出 `safe`。

它不会写卡、追加账本、更新 `present`、上传或格式化；`present` 仍由
`reconcile` 维护。默认现场计算卡内容的完整 SHA-256，但对 NAS 端只做“远端
大小确认”（位置存在、大小一致），不会下载 NAS 内容或重新计算哈希（不做内容
哈希确认）；在线结果带 `remote_content_not_hashed` 警告，JSON
`remote.content_hashed` 为 `false`。`--quick` 与在线模式都不会下载全部内容
校验，且 `--quick` 在清单权限/属主异常或 `verified_ts` 无效/过期时会降级为
未验证。被攻陷的 NAS 可以伪造账本和文件，因此 `safe` 不提供独立于 NAS 的可信
备份证明。完整判定、参数、JSON 字段和退出码见 [`commands.md`](commands.md)
第 17 节。

### 导出本地账本

```bash
nasphotosync ledger export --out ~/nas-photosync-ledger.jsonl
```

把所有本地段合并成一个文件，便于备份或分析。

---

## 6. 定时维护（Linux）

Ubuntu / Debian 等 systemd 系统可以安装两个 timer：

| timer | 时间 | 作用 |
|---|---|---|
| `nas-photosync-reconcile.timer` | 每天 03:00 | 扫描 NAS 目录，更新 `present` |
| `nas-photosync-audit.timer` | 每周一 04:00 | 计算全量 SHA-256（WebDAV 为流式下载计算） |

安装（推荐 PyPI 安装用户使用 `system` 命令；源码目录也可使用
`sudo scripts/install-timers.sh`）：

```bash
sudo "$(command -v nasphotosync)" system install-timers
```

查看：

```bash
systemctl list-timers --all 'nas-photosync-*'
sudo journalctl -u nas-photosync-reconcile -n 100 --no-pager
sudo journalctl -u nas-photosync-audit -n 100 --no-pager
```

手动触发：

```bash
sudo systemctl start nas-photosync-reconcile.service
sudo systemctl start nas-photosync-audit.service
```

卸载（不会删除账本、照片、缓存或日志）：

```bash
sudo "$(command -v nasphotosync)" system uninstall-timers
```

定时任务与插卡同步共用本地操作锁：

- 插卡同步遇到维护任务时快速失败；
- 维护任务会等待同步结束后执行；
- 关机错过执行时间时，`Persistent=true` 会在下次开机后补跑。

---

## 7. 本地缓存损坏或丢失

可以安全删除 SQLite 缓存和卡片清单，然后重建：

```bash
# 先确认并停止正在运行的同步任务（status 仅查看状态）
nasphotosync status

# 删除缓存（示例；路径以配置为准）
rm ~/.local/share/nas-photosync/cache.db
rm ~/.local/share/nas-photosync/manifest.db

# 重新拉取并重建
nasphotosync ledger pull
nasphotosync rebuild
```

结果：

- 已上传照片不会重复上传；
- 下一次插入相机卡时，因为清单为空，会重新全量哈希一次；
- `present` 状态需要重新 `reconcile` 才会更新。

不要删除 `outbox_dir`，除非你确认其中没有尚未推送的账本事件。

---

## 8. 账本丢失怎么办

如果 NAS 账本目录被误删，只能用 NAS 上**当前仍存在**的照片重建：

```bash
nasphotosync ledger import --from-nas
```

这会为现存照片生成 `adopted` 事件。已经被删除的照片没有文件可扫描，其历史
记录无法恢复；如果 SD 卡里还保留这些照片，下一次同步会把它们当作新照片重新
上传。这是账本方案唯一的硬边界。`backend: webdav` 也可执行该命令，但会逐个
流式下载现存照片到本地临时文件计算哈希与元数据，需要足够带宽与本地临时空间。

因此：

- 不要把账本目录放在临时存储；
- 建议定期备份 NAS 账本目录（`destination.ledger_root` 或 `destination.local.ledger_dir`）；
  `ledger export --out FILE` 生成的合并导出文件为 `0600` 原子写入，适合作为
  备份输入或分析材料；
- 不要把账本目录和照片目录混在一起，避免误删。

---

## 9. 多台电脑

`ledger.host_id` 默认自动生成，用于记录事件来源。多台电脑共用同一个 NAS
账本时：

- 保持 `host_id` 留空，让每台机器自动生成自己的标识；如需显式配置，只能使用
  1–64 位字母、数字、`.`、`_`、`-` 且不能为 `.`/`..`，非法配置会报错；已有
  `host_id` 文件内容非法时会告警并重新生成；旧标识对应的本地镜像、outbox 与
  journal 目录不会自动迁移或清理，需要按告警人工确认；
- 两台机器都会拉取同一份账本，因此一台机器上传并写入账本后，另一台不会重传；
- 当前版本没有跨主机锁：多台电脑共用同一个 NAS 时，可以同时各自同步不同的
  卡；如果不同电脑同时处理了相同内容，可能重复传输并多写一条账本事件。同一
  张卡在上一台电脑的账本还没同步到 NAS 时换到另一台电脑，也可能被重复处理。
  这些情况只会多花读取和传输时间，不会导致数据丢失；
- 并发写入不会覆盖已有最终文件，也不会把一台机器的内容记到另一台机器的
  哈希下；配置一致时相同内容会复用已有文件，远端临时文件按主机和运行批次
  隔离；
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
