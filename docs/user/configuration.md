# 配置参考

> 文档类型：配置字段参考
> 状态：当前
> 适用平台：Linux / Windows
> 最后更新：2026-12-13

**简体中文** | [English](en/configuration.md)

本页是 NAS PhotoSync 配置文件的权威说明。平台安装步骤见
[`install-linux-desktop.md`](install-linux-desktop.md)、
[`install-linux-headless.md`](install-linux-headless.md)、
[`install-windows.md`](install-windows.md)。

---

## 1. 配置文件位置

| 平台 | 默认路径 |
|---|---|
| Linux | `~/.config/nas-photosync/config.yaml` |
| Windows | `C:\Users\<用户名>\.config\nasphotosync\config.yaml` |

首次运行会自动创建配置文件。也可以显式指定：

```bash
nasphotosync --config ~/nas-photosync.yaml watch
nasphotosync watch --config ~/nas-photosync.yaml
```

`--config` 可以放在子命令之前或之后；`watch` 两种位置都支持。

---

## 2. 最小可用配置

大多数用户只需要改 `nas` 段和账本路径：

```yaml
nas:
  host: "192.168.1.10"
  port: 22
  username: "photos"
  key_path: "~/.ssh/id_ed25519"
  known_hosts: "~/.ssh/known_hosts"

photos:
  root: "/volume1/Photos"
  layout: flat          # flat | monthly

ledger:
  remote_path: "/volume1/.nas-photosync/ledger"

timezone: "Asia/Shanghai"
```

其余字段保持默认即可。完整默认值见第 7 节。

---

## 3. 加载与合并规则

- 配置文件是 YAML；
- 加载时会与内置默认值深度合并，缺少的新字段会自动补齐；
- 部分字段有取值校验，非法值会回退默认值并记录 warning；
- 没有显式校验的字段会按代码逻辑使用；
- 修改配置后不需要重新安装，下一次运行即生效。

**0.3.0 配置迁移**：照片目标目录从 `nas` 段移到新的 `photos` 段，并新增
目录布局：

| 旧字段 | 新字段 |
|---|---|
| `nas.remote_path` | `photos.root` |
| — | `photos.layout`（`flat` 或 `monthly`） |

`nas.remote_path` 不再读取，也不会自动迁移。升级后请把本地配置改成：

```yaml
photos:
  root: "/volume1/Photos"
  layout: flat
```

`photos.layout: monthly` 会把新照片放入 `YYYY-MM` 目录，例如
`/volume1/Photos/2026-12/`。旧平铺文件不会被自动移动。

**0.2.0 配置迁移**：快速跳过相关字段已从 `performance` 移到 `fast_skip`：

| 旧字段 | 新字段 |
|---|---|
| `performance.fast_skip_known` | `fast_skip.known` |
| `performance.verify_sample` | `fast_skip.verify_sample` |
| `performance.full_hash_interval_days` | `fast_skip.full_hash_interval_days` |

旧字段不再读取；如果没有自定义过这些值，删除旧字段即可。

**0.3.0 配置迁移**：`performance.parallel_uploads` 已删除。该字段从未生效
（SFTP 批量上传始终串行调度），不需要替代配置；旧配置中的该键会被忽略。

---

## 4. 必改与常用字段

### 4.1 `nas`：NAS 与 SSH

| 字段 | 默认值 | 说明 | 是否必改 |
|---|---|---|---|
| `nas.host` | `YOUR_NAS_HOST` | NAS 主机名或 IP | 是 |
| `nas.port` | `22` | SSH 端口 | 非 22 端口时改 |
| `nas.username` | `YOUR_NAS_USER` | SSH 用户名 | 是 |
| `nas.key_path` | `~/.ssh/id_ed25519` | 私钥路径 | 路径不同时改 |
| `nas.known_hosts` | `~/.ssh/known_hosts` | 主机密钥文件 | 自定义时改 |
| `nas.strict_host_key_checking` | `true` | 是否严格校验主机密钥 | 不建议关闭 |
| `nas.batch_mode` | `true` | 禁止交互式密码提示 | 保持 `true` |

说明：

- `nas` 段只描述连接方式，不再包含照片目录；
- `strict_host_key_checking: false` 会降低安全性，不建议在自动同步中使用；
- `batch_mode: false` 可能导致服务或后台任务卡在密码提示，不建议修改；
- Windows 上路径建议使用 `C:/Users/...` 或单引号包裹的 `C:\Users\...`。

### 4.2 `photos`：照片目标目录与布局

| 字段 | 默认值 | 取值 | 说明 |
|---|---|---|---|
| `photos.root` | `/volume1/Photos` | NAS 上的 POSIX 路径 | 照片上传根目录 |
| `photos.layout` | `flat` | `flat` / `monthly` | 目标目录布局 |

`photos.root` 是 NAS 上的 POSIX 路径，不是本地路径。NAS PhotoSync 会尝试
自动创建缺失的目标目录；只需保证文件系统可写、SSH 用户有权限。

`photos.layout` 的取值：

| 取值 | 目标路径 | 说明 |
|---|---|---|
| `flat` | `.../20261201_171230_000_DSC_1607.JPG` | 默认，保持旧行为 |
| `monthly` | `.../2026-12/20261201_171230_000_DSC_1607.JPG` | 按拍摄月份分目录 |

`monthly` 使用照片的本地拍摄时间分组：

- 优先 EXIF 时间，缺失时回退文件 mtime；
- 不使用账本中的 UTC 时间，避免月初凌晨被分到上个月；
- 月份目录固定为 `YYYY-MM`，目前不提供自定义模板。

切换布局只影响以后上传的照片。旧平铺文件不会自动移动，允许与月度目录
长期混存；账本按内容哈希判断是否处理过，因此不会重复上传。

### 4.3 `storage`：同步后卸载

| 字段 | 默认值 | 取值 | 说明 |
|---|---|---|---|
| `storage.eject_after_sync` | `auto` | `auto` / `always` / `never` | 同步完成后是否卸载 SD 卡 |

| 取值 | Linux 行为 | Windows 行为 |
|---|---|---|
| `auto` | 只尝试 `udisksctl unmount` | 不卸载 |
| `always` | 按平台能力尝试，Linux 可回退 `sudo umount` | 不卸载 |
| `never` | 不卸载 | 不卸载 |

`watch --no-eject` 可以只覆盖当前运行，不修改配置文件。

---

## 5. 运行模式与反馈

### 5.1 `watch`：本地等待模式

| 字段 | 默认值 | 取值 | 说明 |
|---|---|---|---|
| `watch.poll_interval_sec` | `1.0` | 大于 0 的秒数 | 轮询候选挂载点的间隔 |
| `watch.settle_sec` | `2.0` | 大于等于 0 的秒数 | 识别到卡后等待挂载稳定的时间 |
| `watch.timeout_sec` | `0` | 大于等于 0 的秒数 | 等待有效卡的超时；0 表示无限 |

命令行 `--interval`、`--timeout` 可以覆盖本次运行。`watch` 只同步一次，
不会常驻。

### 5.2 `logging`：日志

| 字段 | 默认值 | 说明 |
|---|---|---|
| `logging.level` | `INFO` | 日志级别，可用 `DEBUG` / `INFO` / `WARNING` / `ERROR` |
| `logging.file` | `~/.local/share/nas-photosync/logs/nasphotosync.log` | 日志文件 |
| `logging.max_size_mb` | `10` | 单个日志文件最大 MB |
| `logging.backup_count` | `5` | 保留的历史日志数量 |

`DEBUG` 会输出更多识别和上传细节，适合排查问题，不建议长期开启。

### 5.3 `sound`：声音提示

| 字段 | 默认值 | 取值 | 说明 |
|---|---|---|---|
| `sound.mode` | `auto` | `auto` / `desktop` / `buzzer` / `off` | 声音后端 |
| `sound.volume` | `0.8` | `0.0`–`1.0` | 桌面音频音量 |
| `sound.success_pattern` | `rising` | `rising` / `falling` / `double` / `none` | 成功提示音 |
| `sound.failure_pattern` | `falling` | `rising` / `falling` / `double` / `none` | 失败提示音 |

平台行为：

- **Linux**：`auto` 优先桌面音频，失败后回退蜂鸣器；`desktop` 只用桌面音频；
  `buzzer` 只用蜂鸣器；`off` 静音；
- **Windows**：`auto` 和 `buzzer` 使用 `winsound.Beep`；`desktop` 不会播放
  系统提示音，建议使用 `auto` 或 `buzzer`。

提示音模式：

| 模式 | 音调 |
|---|---|
| `rising` | 800 → 1000 → 1200 → 1500 Hz |
| `falling` | 1200 → 1000 → 800 → 600 Hz |
| `double` | 两声短音 |
| `none` | 不播放 |

### 5.4 `notifications`：桌面通知

| 字段 | 默认值 | 说明 |
|---|---|---|
| `notifications.mode` | `auto` | `auto` / `always` / `off` |
| `notifications.timeout_sec` | `6` | 通知停留秒数 |
| `notifications.notify_no_photos` | `true` | 无新照片时是否通知 |
| `notifications.notify_started` | `true` | 开始同步时是否通知 |
| `notifications.notify_ejected` | `true` | 实际卸载卡片后是否通知 |
| `notifications.show_mount_point` | `true` | 通知正文是否包含挂载点 |

平台行为：

- **Linux**：`auto` 只在检测到桌面会话时发送；`always` 强制尝试；`off` 关闭；
- **Windows**：`auto` 和 `always` 都通过 PowerShell 发送；`off` 关闭；
- 普通 U 盘等良性跳过不会发送通知；
- Windows 未注册 AUMID 时 Toast 可能被系统丢弃，程序会回退为气泡通知。

### 5.5 `timezone`：默认时区

| 字段 | 默认值 | 说明 |
|---|---|---|
| `timezone` | `Asia/Shanghai` | 无法从 GPS 或同一天照片推断时使用的 IANA 时区 |

优先级：

1. 照片自带 GPS 坐标时，根据坐标推断拍摄时区；
2. 同一天同一张卡上其他照片的 GPS 时区可作为参考；
3. 都不可用时使用 `timezone`。

GPS 坐标只在内存中使用，不写入账本和日志。

### 5.6 `language`：界面语言

| 字段 | 默认值 | 取值 | 说明 |
|---|---|---|---|
| `language` | `auto` | `auto` / `en` / `zh-Hans` | CLI 帮助、状态输出与通知文案的语言 |

- `auto` 表示不覆盖，按环境与系统语言自动判断；
- 优先级：`--lang` > `NASPHOTOSYNC_LANG` > `language` > `LC_ALL` 等环境变量 >
  系统 UI 语言 > 英文；
- 繁体中文当前回落到简体中文，后续版本再单独提供 `zh-Hant` 翻译；
- 只影响用户可见文案；`--json` 输出、配置键、退出码和账本格式与语言无关。

---

## 6. 性能与高级字段

### 6.1 `performance`：本地缓存与性能

| 字段 | 默认值 | 说明 |
|---|---|---|
| `performance.use_local_cache` | `true` | 是否先把新照片复制到本地 SSD 再上传 |
| `performance.cache_dir` | `~/.cache/nas-photosync` | 本地缓存目录，建议放 SSD |
| `performance.max_cache_size_gb` | `20` | 本地缓存上限，超出时自动分批 |
| `performance.cache_min_free_gb` | `5` | 复制期间必须保留的磁盘可用空间（GB） |
| `performance.cache_retention_days` | `7` | 失败或未校验的旧缓存保留天数；`0` 关闭自动清理 |
| `performance.cleanup_on_success` | `true` | 上传成功后清理本次缓存 |

有效缓存上限按下面公式计算：

```text
min(max_cache_size_gb, 可用空间 - cache_min_free_gb)
```

结果不大于 0 时，本次同步会在复制前失败，不会写满磁盘。

说明：

- 本地缓存只是加速手段；上传失败时会保留缓存，便于重试；
- 只有本次上传全部成功、且每个文件都通过 `size`/`hash` 校验后才清理暂存；
  `upload.verify.mode: off` 或源卡变化时保留缓存并记录原因；
- 超过 `cache_retention_days` 的旧缓存会在下次同步启动时自动删除，
  当前会话永不删除；
- 关闭 `use_local_cache` 后会直接从 SD 卡读取并上传，速度通常更慢，
  也不会创建缓存目录。

### 6.2 `fast_skip`：快速跳过与源卡滚动校验

| 字段 | 默认值 | 说明 |
|---|---|---|
| `fast_skip.known` | `auto` | `auto` 启用快速跳过，`off` 关闭 |
| `fast_skip.verify_sample` | `50` | 每次滚动校验的 trusted 照片数量 |
| `fast_skip.full_hash_interval_days` | `0` | 超过多少天未全量哈希时提醒；0 表示关闭 |

说明：

- `known: "off"` 等价于每次都走完整 SHA-256；
- `verify_sample` 只影响源卡滚动校验数量，不改变账本语义；
- `full_hash_interval_days` 只是提醒，不会自动触发全量哈希。

快速跳过的原理和边界见
[`../dev/design/fast-skip-design.md`](../dev/design/fast-skip-design.md)。

### 6.3 `upload`：上传安全、超时与临时文件

| 字段 | 默认值 | 取值 | 说明 |
|---|---|---|---|
| `upload.verify.mode` | `size` | `off` / `size` / `hash` / `sample` | 上传后校验方式 |
| `upload.verify.sample_percent` | `10` | 0–100 | `sample` 模式下执行哈希校验的百分比 |
| `upload.timeout.mode` | `auto` | `auto` / `fixed` | 单文件超时计算方式 |
| `upload.timeout.base_sec` | `300` | 大于 0 的秒数 | `auto` 的基础预算，或 `fixed` 的固定超时 |
| `upload.timeout.min_speed_mib_s` | `2.0` | 大于 0 的 MiB/s | `auto` 模式下按文件大小估算吞吐 |
| `upload.timeout.max_sec` | `21600` | 大于 0 的秒数 | `auto` 模式的单文件超时上限 |
| `upload.temp.max_age_hours` | `72` | 大于等于 0 的小时数 | 远端 `.temp` 过期清理；0 表示关闭 |
| `upload.remote_fsync` | `auto` | `auto` / `off` | 是否尝试在远端执行 `sync -f` |

校验方式：

| 取值 | 行为 | 成本 |
|---|---|---|
| `off` | 只看传输命令退出码 | 最低 |
| `size` | 比较远端文件大小（默认） | 低 |
| `hash` | 在 NAS 上计算 SHA-256 并与内容哈希比较 | 最高 |
| `sample` | 全部比较大小，按比例做哈希 | 中 |

说明：

- `size` 只能发现截断或空文件，无法发现“大小相同但内容不同”；需要强一致性时
  使用 `hash`；
- 校验在临时文件改名前完成；校验不通过不会生成最终文件，也不会写 `uploaded` 事件；
- `hash` 依赖 NAS 端的 `sha256sum`，大视频会明显增加 NAS 的 I/O 和耗时；
- `sample` 使用内容哈希做确定性抽样，同一文件重试时抽中结果一致；
- `remote_fsync: auto` 会尝试 `sync -f`，NAS 不支持时自动忽略，不影响同步；
- 最终文件已存在时不会覆盖；内容一致时复用，内容不同时生成带内容哈希后缀
  的新文件名。详见 [`../dev/design/upload-safety-design.md`](../dev/design/upload-safety-design.md)。

超时计算：

- `auto`（默认）按文件大小追加预算：
  `base_sec + 文件大小 / min_speed_mib_s`，并限制在 `base_sec` 与 `max_sec` 之间。
  例如 8 GiB 视频、2 MiB/s 时约为 4396 秒，不会沿用固定的 300 秒；
- `fixed` 对每个文件使用 `base_sec`，忽略 `min_speed_mib_s` 和 `max_sec`；
- 批量上传的总超时由逐文件预算汇总并留出余量，不需要单独配置；
- `max_sec` 小于 `base_sec` 时自动抬高到 `base_sec`；
- 链路很慢时，可同时调低 `min_speed_mib_s` 并调高 `max_sec`。

临时文件与中断恢复：

- 上传先写入 NAS 的 `.temp` 目录，校验通过后才改名为最终文件；
- 上传、校验或改名失败时会尽力删除临时文件；上次中断残留的临时文件会在
  下一次同步开始时清理；
- `upload.temp.max_age_hours` 控制按修改时间清理的阈值，只影响 `.temp` 中的
  文件；NAS 不支持 `find -mmin` 时自动跳过；
- 正常完成的上传不会留下批次 journal；失败批次的本地 journal 保留约 14 天，
  用于精确清理和排障；
- 中断后重新运行即可：已改名的文件会按内容哈希复用，已写账本的照片会跳过，
  不会产生重复最终文件。

### 6.4 `ledger`：NAS 账本

| 字段 | 默认值 | 说明 |
|---|---|---|
| `ledger.remote_path` | `/volume1/.nas-photosync/ledger` | NAS 账本根目录 |
| `ledger.local_dir` | `~/.local/share/nas-photosync/ledger` | 本地账本镜像 |
| `ledger.outbox_dir` | `~/.local/share/nas-photosync/outbox` | 尚未推送到 NAS 的段 |
| `ledger.host_id` | `""` | 主机标识；空则自动生成 |
| `ledger.verify_segments` | `true` | 拉取时校验段文件 `.sha256` |
| `ledger.segment_max_events` | `500` | 单个账本段最大事件数 |

说明：

- `remote_path` 建议放在照片目录之外的隐藏目录，例如 `.nas-photosync/ledger`；
- `local_dir` 是 NAS 账本的本地镜像，可以重新拉取；
- `outbox_dir` 保存尚未推送成功的事件，**不要随意删除**；
- `host_id` 只在多台机器共用同一个账本时才需要关注，通常留空自动生成；
- 两个段相关字段属于高级配置，保持默认即可。

账本语义和恢复方法见 [`ledger-and-recovery.md`](ledger-and-recovery.md)。

### 6.5 `database`：本地 SQLite 缓存

| 字段 | 默认值 | 说明 |
|---|---|---|
| `database.path` | `~/.local/share/nas-photosync/cache.db` | 本地 SQLite 缓存 |
| `database.manifest_path` | `""` | 卡片清单路径；空则使用缓存同目录的 `manifest.db` |

说明：

- SQLite 缓存不是真相来源，可以删除后从账本重建；
- 卡片清单用于快速跳过；删除后下次插入会重新全量哈希一次；
- 自定义 `database.path` 时，清单默认也跟着放到同目录。

### 6.6 `audit`：NAS 端审计

| 字段 | 默认值 | 说明 |
|---|---|---|
| `audit.nice` | `19` | 在 NAS 上执行哈希时的 `nice` 值 |
| `audit.ionice_class` | `3` | 在 NAS 上执行哈希时的 `ionice` 等级 |

这两个值只在 `nasphotosync audit --hash` 时传给 NAS 端命令，用于降低对 NAS
其他服务的影响。Linux 无头环境推荐保持默认。

---

## 7. 完整默认配置

以下内容与代码默认值一致，供查阅；日常使用不需要整段复制。

```yaml
nas:
  host: "YOUR_NAS_HOST"
  port: 22
  username: "YOUR_NAS_USER"
  key_path: "~/.ssh/id_ed25519"
  known_hosts: "~/.ssh/known_hosts"
  strict_host_key_checking: true
  batch_mode: true

photos:
  root: "/volume1/Photos"
  layout: "flat"

ledger:
  remote_path: "/volume1/.nas-photosync/ledger"
  local_dir: "~/.local/share/nas-photosync/ledger"
  outbox_dir: "~/.local/share/nas-photosync/outbox"
  host_id: ""
  verify_segments: true
  segment_max_events: 500

storage:
  eject_after_sync: "auto"

database:
  path: "~/.local/share/nas-photosync/cache.db"
  manifest_path: ""

logging:
  level: "INFO"
  file: "~/.local/share/nas-photosync/logs/nasphotosync.log"
  max_size_mb: 10
  backup_count: 5

watch:
  poll_interval_sec: 1.0
  settle_sec: 2.0
  timeout_sec: 0

sound:
  mode: "auto"
  volume: 0.8
  success_pattern: "rising"
  failure_pattern: "falling"

notifications:
  mode: "auto"
  timeout_sec: 6
  notify_no_photos: true
  notify_started: true
  notify_ejected: true
  show_mount_point: true

timezone: "Asia/Shanghai"

upload:
  verify:
    mode: "size"
    sample_percent: 10
  timeout:
    mode: "auto"
    base_sec: 300
    min_speed_mib_s: 2.0
    max_sec: 21600
  temp:
    max_age_hours: 72
  remote_fsync: "auto"

fast_skip:
  known: "auto"
  verify_sample: 50
  full_hash_interval_days: 0

performance:
  use_local_cache: true
  cache_dir: "~/.cache/nas-photosync"
  max_cache_size_gb: 20
  cache_min_free_gb: 5
  cache_retention_days: 7
  cleanup_on_success: true

audit:
  nice: 19
  ionice_class: 3
```

---

## 8. 常见修改场景

### 想保留 SD 卡，不自动卸载

```yaml
storage:
  eject_after_sync: "never"
```

### 只保留失败提示音

```yaml
sound:
  success_pattern: "none"
  failure_pattern: "falling"
```

### 完全静音 / 关闭通知

```yaml
sound:
  mode: "off"

notifications:
  mode: "off"
```

### 减少插卡时的通知条数

```yaml
notifications:
  notify_started: false
  notify_ejected: false
```

### 把缓存放到另一块 SSD

```yaml
performance:
  cache_dir: "/mnt/ssd/nas-photosync-cache"
```

### 换 NAS 照片目录

修改 `photos.root`。账本目录 `ledger.remote_path` 通常不需要跟着改；
如果确实要换，建议先备份旧账本并阅读
[`ledger-and-recovery.md`](ledger-and-recovery.md)。

### 切换为按月目录

```yaml
photos:
  root: "/volume1/Photos"
  layout: monthly
```

之后上传的新照片会进入 `YYYY-MM` 子目录。旧平铺文件不会被自动移动；
需要一次性整理时，先停止同步、备份账本，再使用迁移脚本或手工移动并修复
账本位置。

### 关闭快速跳过

```yaml
fast_skip:
  known: "off"
```

这样每次都会计算完整 SHA-256，速度更慢但校验更严格。

### 链路慢或要传大视频

```yaml
upload:
  timeout:
    min_speed_mib_s: 1.0
    max_sec: 28800
```

按 1 MiB/s 估算并允许单文件最长 8 小时。若希望每批都使用固定超时：

```yaml
upload:
  timeout:
    mode: "fixed"
    base_sec: 1800
```

### 缩短远端临时文件保留时间

```yaml
upload:
  temp:
    max_age_hours: 24
```

设为 `0` 可以关闭按时间清理；失败批次的 journal 仍会在下次同步时触发精确清理。

---

## 9. YAML 常见坑

- **`off` 会被解析成布尔值**：`mode: off` 可能变成 `false`，建议写 `mode: "off"`；
- **Windows 反斜杠**：使用正斜杠 `C:/Users/...`，或单引号 `'C:\Users\...'`；
- **`~` 展开**：配置中的 `~` 会展开为当前用户主目录；
- **缩进使用空格**：不要用 Tab；
- **不要提交敏感配置**：`config.yaml` 包含 NAS 地址、用户名和路径。

---

## 10. 修改后验证

```bash
# 查看配置是否可加载、账本状态是否正常
nasphotosync status

# 只读检查卡识别
nasphotosync inspect

# 只扫描、不上传，验证配置和识别
nasphotosync watch --dry-run
```

如果命令报配置错误，先检查 YAML 缩进、引号和路径是否存在。
