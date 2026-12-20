# 日常使用

> 文档类型：使用指南
> 状态：当前
> 适用平台：Linux / Windows
> 最后更新：2026-12-18

本文说明安装完成后的日常操作：第一次同步、重复插卡、快速跳过、日志、卸载
和并发限制。命令参数见 [`commands.md`](commands.md)，配置字段见
[`configuration.md`](configuration.md)。

---

## 1. 第一次同步

建议按下面顺序做：

```bash
# 1. 插入相机卡
# 2. 只读检查识别结果，不访问 NAS
nasphotosync inspect

# 3. 只扫描、不上传，确认候选数量（完全离线，不访问 NAS）
nasphotosync preview

# 4. 真正同步
nasphotosync watch
```

`watch` 会等待一张卡，识别后同步一次并退出。Linux 桌面也可以改用 udev
自动触发，见 [`install-linux-desktop.md`](install-linux-desktop.md)。

第一次运行时，如果本地没有卡片清单，会对所有照片计算完整 SHA-256，并建立
清单。这是预期行为；之后同一张卡重复插入会走快速跳过。

---

## 2. 正常同步流程

```text
插卡 → 挂载 → 识别相机卡 → 扫描文件列表
     → 快速跳过已处理照片 → 只对新照片计算 SHA-256
     → 复制到本地缓存（可选）→ 上传 NAS
     → 写账本 → 更新清单 → 提示音/通知 → 按策略卸载
```

同步完成后：

- 有新照片：提示音为成功音，并发送「同步完成」通知；
- 没有新照片：按 `notify_no_photos` 决定是否通知；
- 空相机卡：按无照片处理；
- 普通 U 盘：良性跳过，不上传、不响铃、不通知；
- 失败：播放失败音，发送带原因和日志路径的通知。

### 2.1 目标目录布局

`photos.layout` 决定 NAS 上的目录结构：

| 取值 | 示例 |
|---|---|
| `flat`（默认） | `/volume1/Photos/20261201_171230_000_DSC_1607.JPG` |
| `monthly` | `/volume1/Photos/2026-12/20261201_171230_000_DSC_1607.JPG` |

`monthly` 按照片的本地拍摄时间分月：EXIF 优先，缺失时使用文件 mtime。
切换布局只影响以后上传的照片，旧文件不会移动；两种布局可以长期混存，
`reconcile`、`audit` 和恢复操作都会递归处理。

> **建议在首次使用时确定布局，并且不要频繁变更。** 本工具不提供存量布局
> 迁移或重排能力：修改 `photos.layout` 只会改变以后上传的路径，已有文件始终
> 留在原处；反复切换会形成平铺与月度目录长期混合的结构。混合本身不影响同步、
> 去重、对账、审计和恢复，但如果希望整个照片库保持统一布局，请在刚开始使用时
> 根据预计照片量和相册应用习惯决定。不要通过手工移动 NAS 文件来模拟迁移：
> 账本中的旧位置不会自动更新，`audit` / `reconcile` 会报告 missing 或 unknown。

`nasphotosync preview` 是**完全离线**的本地预览：逐项打印 `source -> target`
和目标目录汇总，不访问 NAS、不构建目标后端、不要求 SSH/WebDAV 凭据，也不
计算哈希、不上传、不写清单/账本/outbox/缓存，不播放声音、不发送通知、不卸载。
它只读取本地已有的缓存和清单；缺失或损坏时按全部候选预览并给出警告，
因此结果只是本地状态估计，未包含 NAS 最新账本，候选数可能偏多。若发现
缓存权限异常，只会写入内部不可信隔离标记并降级为不使用该缓存。

`sync --dry-run` 和 `watch --dry-run` 则是**在线只读预演**：会读取 NAS 最新
账本并检查目标目录可写性，但同样不哈希、不上传、不写清单，也不会向 NAS
写入（不推送 outbox、不创建远端目录）。`read_only=True` 只表示不创建远端
目录，仍会更新本地镜像与缓存；若本地账本缓存不可信，会先清空并严格重建，
失败时保留不可信标记。NAS 不可达或缺少主机密钥时仍会失败；这种情况请改用
`nasphotosync preview`。

---

## 3. 快速跳过

默认 `fast_skip.known: auto` 会利用本地卡片清单跳过已处理照片，
避免每次完整读取整张 SD 卡。

用户需要知道的三件事：

1. **新照片仍然走完整 SHA-256**，内容哈希仍是账本中的唯一身份；
2. **清单和缓存可以删除**，删除后下一次会重新全量哈希，不会导致漏传；
3. **需要更严格检查时**，可以显式要求全量哈希。

常用命令：

```bash
# 强制对所有照片计算完整 SHA-256
nasphotosync sync --full-hash

# 等价别名
nasphotosync sync --no-fast-path

# 本次额外滚动校验 200 张 trusted 照片
nasphotosync sync --verify-sample 200

# 关闭快速跳过（配置方式，长期生效）
# fast_skip:
#   known: "off"
```

**信任边界与残余风险**：

- 快速跳过（L0/L1）适用于**单用户可信本机 + 正常相机写入的 SD 卡**。
  新照片和歧义路径仍走完整 SHA-256；L0 只信任带有有效完整哈希确认时间
  （`verified_ts`）的清单条目，L1 元数据推断的条目不会在下次自动升级为 L0；
- 若有人把同路径、同大小、同 mtime 的文件替换成不同内容（或刻意保留
  EXIF 时间），L0/L1 可能误判为旧照片而跳过上传。正常相机不会这样写卡，
  这是纯元数据方案的已知残余风险；滚动校验会发现不一致并整卡回退全量哈希；
- 本地卡片清单（`manifest.db`）、账本缓存（`cache.db` 及 WAL/SHM）与父目录
  要求仅当前用户可读写（POSIX `0700`/`0600`、属主一致、拒绝符号链接）。
  即使清单正常或 `state.manifest` 指向其他目录，只要任一数据库权限异常，
  打开时会删除旧缓存数据库并重建为全新受控 schema（清除可能注入的触发器/
  伪造条目）；账本缓存写入持久化不可信标记，同步或在线完整核验会从 NAS
  严格账本重建（dry-run 也一样，重建失败即失败关闭，且保留标记），只有
  严格重建成功并复核 schema 后才清除标记；本次运行禁用快速跳过（全部回退
  完整哈希），且不会把本轮暂存/哈希结果写入清单验证标记；`preview` 等只读
  命令会拒绝使用带标记/权限异常的缓存并降级为无缓存/无清单；
- `doctor` 会检查数据库与清单文件权限；`verify-card --quick` 在清单权限异常
  或 `verified_ts` 无效/过期时拒绝信任清单并给出
  `manifest_permissions_untrusted` 警告，在本地账本缓存权限异常时给出
  `ledger_cache_permissions_untrusted` 并回退为未验证；
- 如需要限制旧清单条目的信任时间，可设置 `fast_skip.verified_ttl_days`
  （默认 `0` 关闭以保持兼容；可设为 30–90 天，使过期条目不参与 L0 并且
  quick 核验记为未验证；超过 36500 天按上限处理并告警）；
- 同一用户账户被攻陷、或被攻陷的 NAS 伪造账本与文件时，本地快速跳过和
  `verify-card` 都不能提供独立的可信备份证明。

建议：

- 首次使用、换电脑、删除本地清单后，会自然全量哈希一次；
- 准备格式化 SD 卡前，先同步，再运行 `nasphotosync verify-card`；只有
  `SAFE TO FORMAT` 才格式化；
- 如果怀疑漏传或怀疑卡/本机被篡改，运行 `sync --full-hash`（或
  `--no-fast-path`，或长期设置 `fast_skip.known: "off"`），而不是直接删除
  账本。

快速跳过的原理和残余风险见
[`../dev/design/fast-skip-design.md`](../dev/design/fast-skip-design.md)。

### 3.1 格式化前只读核验

同步完成后、在相机里格式化之前，运行：

```bash
nasphotosync verify-card
```

默认会现场读取卡上同步范围内的每个受支持媒体文件并计算完整 SHA-256，再
逐文件对照账本和 NAS 位置。只有所有文件都已安全备份时才输出
`SAFE TO FORMAT` 并返回 0：

```bash
nasphotosync verify-card --json
nasphotosync verify-card --quick      # 快速自查，最高只给 likely_safe
nasphotosync verify-card --offline    # NAS 不可达时用本地缓存
```

要点：

- 只有 `safe` 返回 0；`--quick` / `--offline` 即使没有发现故障也返回 1，
  因为它们是有限结论；
- `DCIM` 外的受支持媒体、`media.include_videos: false` 时未同步的视频会
  阻止 `safe`；
- 侧车文件只警告，不阻止 `safe`；
- `ignored` 文件默认放行，需要严格时加 `--strict-ignored`；
- **确认强度区分**：默认 full 模式会对**卡上内容**现场计算完整 SHA-256；
  在线核验对 **NAS 端**只做“远端大小确认”（位置存在 + 大小匹配），不会
  下载 NAS 内容重新计算哈希，因此结果带 `remote_content_not_hashed` 警告，
  `--quick` 与在线模式都不会下载全部 NAS 内容做内容哈希校验；需要 NAS 内容
  一致性检查时使用 `audit --hash`（同样不能防御被攻陷 NAS）；
- `--quick` 只根据本地清单和元数据判断，不做内容哈希，也不会给出 `safe`；
  如果同大小同 mtime 的内容被替换，`--quick` 可能误判，请使用默认 full
  模式最终确认；
- 被攻陷的 NAS 可以同时伪造账本、`.sha256` 边车和同大小文件，因此 `safe`
  只在与可信 NAS 一致时有意义，不提供独立于 NAS 的可信备份证明；
- 命令只读：不写卡、不上传、不追加账本、不格式化、不卸载。

完整参数、JSON 字段和退出码见 [`commands.md`](commands.md) 第 17 节。

---

## 4. 本地缓存

默认 `transfer.strategy: auto`：

- 新照片先复制到本地 SSD 缓存，再上传 NAS；
- 复制的同时计算 SHA-256，候选照片只从卡上完整读取一次；
- 已被账本记录或内容重复的照片只计算哈希，临时文件随即删除，不占用缓存；
- 缓存文件先写入临时文件并落盘、校验，再原子改名，避免断电留下半成品；
- 超过 `cache.max_size_gb` 时自动分批，并始终为系统保留
  `cache.min_free_gb` 的可用空间；空间不足时在复制前失败；
- 只有本次上传全部成功且通过配置的上传后校验后，才按
  `cache.cleanup_on_success` 清理缓存；失败、未校验或源卡变化时保留并记录原因；
- 超过 `cache.retention_days` 的旧缓存会在下次同步启动时自动清理；
- 上传超时按文件大小动态计算，日志会记录每个文件或批次的耗时与平均吞吐；
- 上传、校验或改名失败时会尽力删除 NAS 上的临时文件，上次中断的残留会在
  下次同步开始时清理；
- 如果 NAS 上已有同名文件，不会覆盖：内容一致时复用已有文件，内容不一致
  时生成带内容哈希后缀的新文件名。

缓存目录默认 `~/.cache/nas-photosync`。如果系统盘空间紧张，可以把
`cache.dir` 指向另一块 SSD。

关闭本地缓存：

```yaml
transfer:
  strategy: direct
```

这样会直接从 SD 卡读取并上传，通常更慢，但少占用本地磁盘。

### 4.1 上传后校验

默认 `transfer.verify.mode: size`：

- 上传到 NAS 的临时文件后，先比较远端文件大小；
- 校验通过才改名为最终文件并写入账本；
- 校验失败不会留下最终文件，也不会写 `uploaded` 事件，下次会重试。

需要更强保证时可以改成 `hash`：

```yaml
transfer:
  verify:
    mode: hash
```

`hash` 会校验每个远端文件的 SHA-256：`local` 与 SFTP 在目标端计算，大视频会
明显增加 NAS 的 I/O 和耗时；WebDAV 无服务端哈希，会流式下载到客户端计算，
增加下载流量与耗时。`sample` 对全部文件比较大小，再按比例做哈希，是两者
之间的折中。详细取值见 [`configuration.md`](configuration.md) 第 6 节
`transfer`。

---

## 5. 查看状态与日志

日志固定使用英文，便于跨语言排查；只有界面文案随 `language` 切换。

```bash
# 账本缓存状态
nasphotosync status

# 文件日志
tail -f ~/.local/share/nas-photosync/logs/nasphotosync.log

# udev 服务日志（Linux；含自动挂载/卸载 helper 输出）
sudo journalctl -u nas-photosync-trigger@* -f

# 定时维护日志（Linux）
sudo journalctl -u nas-photosync-reconcile -n 100 --no-pager
sudo journalctl -u nas-photosync-audit -n 100 --no-pager
```

`status` 会显示：

| 字段 | 含义 |
|---|---|
| `total` | 账本中的内容总数 |
| `processed` | 已处理，不再上传 |
| `forgotten` | 已被显式恢复，允许重新上传 |
| `present` | 已知位置当前在 NAS 上存在 |
| `missing` | 已知位置当前在 NAS 上不存在 |
| `unknown_presence` | 尚未对账的位置 |

`present` / `missing` 只用于报告，不影响「是否上传」的判断；判断依据是账本
中的 `processed` 状态。

---

## 6. 卸载 SD 卡

Linux 无头服务器如果安装时使用了 `system install-udev --automount`，挂载和
卸载由 systemd 服务独占管理：

- 同步前 helper 将候选分区只读挂载到 `/run/nas-photosync/mnt/<设备名>`；
- 无论同步成功、无新照片、非相机卡还是失败，服务退出时都会自动卸载；
- 这种服务侧卸载不经过程序的 `source.eject`，也不由程序发送“SD 卡已自动
  卸载”通知；建议配置 `source.eject: "never"` 避免重复尝试；
- 若希望同步后保留挂载，不要使用 `--automount`。

不使用 automount 时由程序按 `source.eject` 卸载。默认 `auto`：

- Linux 桌面：尝试 `udisksctl unmount`；
- Linux 无头：卡由 fstab/systemd mount 或 udisks 挂载，若没有可用 udisks2 则
  `auto` 可能失败，建议设为 `never` 或使用 `--automount`；
- Windows：不执行卸载。

如果要保留挂载：

```yaml
source:
  eject: "never"
```

或本次运行：

```bash
nasphotosync watch --no-eject
```

由程序实际卸载后，如果 `notify_ejected` 为 `true`，会发送一条通知说明如何
关闭该行为；automount 服务自动清理挂载时不会发送此通知。

---

## 7. 并发与多卡

当前版本**不支持多卡队列或并发**：

- 已有同步任务运行时，新的 udev 触发会输出 WARNING 后退出，不排队；
- 手动 `sync` 遇到锁被占用会返回 1；
- `watch` 遇到锁被占用会输出警告并返回 1；
- 同时插入多张有效卡时，`watch` 只处理路径排序第一张，其余记录日志后忽略。

维护命令（`status`、`reconcile`、`audit` 等）会等待当前同步结束后执行，
不会和上传争抢 I/O。

多台电脑共用同一个 NAS 时，每台机器使用自己的 `host_id`，可以同时运行。
当前没有跨主机锁：不同电脑同时同步不同的卡时，如果处理了相同内容，可能
重复传输并多写一条账本事件；同一张卡在上一台电脑的账本还没同步到 NAS 时
换到另一台电脑，也可能被重复处理。并发写入不会覆盖已有最终文件，配置一致
时相同内容会复用已有文件；同名但内容不同时会生成带内容哈希后缀的新文件名。
这些情况只增加读取和传输耗时，不影响数据安全，通常不需要刻意错开。

当前版本未实现多卡队列，请不要依赖。

---

## 8. 失败与重试

常见失败：

- NAS 不可达，或 SSH/WebDAV 认证、TLS 证书校验失败；
- SFTP 的 `known_hosts` 缺少主机密钥；
- 上传中断；
- 本地缓存空间不足。

处理建议：

1. 先看日志和通知中的原因；
2. 用 `nasphotosync status` 确认账本状态；
3. 修复网络、密钥或空间问题；
4. 重新运行同样的命令；已经成功上传的照片不会重复上传。

中断后重跑是安全的：已经改名的文件按内容哈希复用，已经写账本的照片直接
跳过，残留的 `.temp` 临时文件会被自动清理。上传失败时不要急于删除本地缓存
或账本；缓存保留有助于重试。账本和恢复的详细说明见
[`ledger-and-recovery.md`](ledger-and-recovery.md)。

---

## 9. 常见操作速查

```bash
# 等待一张卡并同步
nasphotosync watch

# 自动枚举并同步
nasphotosync sync

# 指定挂载点
nasphotosync watch --mount-point /media/user/SD_CARD

# 只诊断识别
nasphotosync inspect

# 本地只读预览（不访问 NAS）
nasphotosync preview

# 在线只读预演（读取 NAS 最新账本但不写入）
nasphotosync sync --dry-run

# 全量哈希
nasphotosync sync --full-hash

# 滚动校验 200 张
nasphotosync sync --verify-sample 200

# 查看账本状态
nasphotosync status

# 恢复某张照片
nasphotosync restore HASH

# 忽略某张照片
nasphotosync ignore --path /path/to/photo.jpg
```

---

**相关**：[用户文档入口](README.md) · [命令参考](commands.md) · [配置参考](configuration.md) · [故障排查](troubleshooting.md)
