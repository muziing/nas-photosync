# 命令参考

> 文档类型：命令参考
> 状态：当前
> 适用平台：Linux / Windows
> 最后更新：2027-01-01

NAS PhotoSync 的命令入口是 `nasphotosync`。从 PyPI 安装后可以直接运行；在源码目录中则使用 `uv run nasphotosync ...` 或先激活虚拟环境。本页适合在已安装后查询命令、参数、输出与退出码；第一次使用请先按 [`quickstart.md`](quickstart.md) 走一遍安装、配置和预检。

## 按任务找命令

| 我想…… | 先用这个 | 详见 |
|---|---|---|
| 检查配置和 NAS 连接 | `nasphotosync doctor` | 第 16 节 |
| 看相机卡是否会被识别（不访问 NAS） | `nasphotosync inspect` | 第 4 节 |
| 离线预览目标文件名和候选数量 | `nasphotosync preview` | 第 19 节 |
| 等待插卡并同步一次 | `nasphotosync watch` | 第 3 节 |
| 手动立即同步一次 | `nasphotosync sync` | 第 2 节 |
| 先在线只读预演，不上传 | `nasphotosync sync --dry-run` | 第 2 节 |
| 判断卡片能否安全格式化 | `nasphotosync verify-card` | 第 17 节 |
| 查看账本状态或修复本地缓存 | `status` / `ledger pull` / `rebuild` | 第 5～8 节 |
| 允许删除过的照片重新上传 | `nasphotosync restore` | 第 10 节 |
| 安装 udev/systemd 集成 | `nasphotosync system ...` | 第 18 节 |
| 测试声音或桌面通知 | `nasphotosync feedback-test` | 第 20 节 |

```bash
# 查看顶层命令与全局参数；加上 --lang en 可切换帮助语言
nasphotosync --help
```

查看具体子命令的帮助时，请将 `--help` 放在子命令后面，例如 `nasphotosync sync --help` 或 `nasphotosync ledger pull --help`；`nasphotosync --help sync` 只会显示顶层帮助，后面的 `sync` 不会被解析。

各级帮助末尾都会显示项目在线文档、开源地址与许可证标识：中文界面指向 <https://nas-photosync.muzing.top/>，英文界面指向 <https://nas-photosync.muzing.top/en/>，开源地址为 <https://github.com/muziing/nas-photosync>，许可证标识为 `GPL-3.0-or-later`。

没有子命令时等价于 `sync`：

```bash
# 不带子命令时默认执行 sync；只读查看状态请用 status
nasphotosync          # 等价于 nasphotosync sync
```

---

## 1. 全局参数

| 参数 | 说明 |
|---|---|
| `--version` | 显示程序版本、版权、许可证标识与免责声明并退出；第一行固定为 `nasphotosync X.Y.Z` |
| `--license` | 显示许可证摘要、版权声明、GPL 简短声明与完整许可证链接并退出 |
| `--config PATH` | 指定配置文件；默认 `~/.config/nas-photosync/config.yaml` |
| `--lang LANG` | 界面语言：`auto` 跟随环境/系统，`en` 英文，`zh-Hans` 简体中文 |

`--config` 对 `watch` 可以放在子命令之前或之后，其他命令放在子命令之前：

```bash
# --config 放在子命令前；适用于所有命令
nasphotosync --config ~/nas-photosync.yaml status
# watch 支持前后两种写法，按习惯选择即可
nasphotosync --config ~/nas-photosync.yaml watch
nasphotosync watch --config ~/nas-photosync.yaml
```

`--lang` 必须放在子命令之前。语言优先级为：`--lang` > `NASPHOTOSYNC_LANG` > 配置 `language` > 环境 locale > 系统语言 > 英文。`--help` 不读取配置文件，如需切换帮助语言可以用 `--lang` 或环境变量：

```bash
# --lang 必须放在子命令之前；不读取配置文件也能切换帮助语言
nasphotosync --lang en --help
```

`--version` 与 `--license` 在参数解析阶段直接输出并退出，与 `--lang` 一样必须放在子命令之前；二者不读取配置文件、不访问 NAS、不触发默认 `sync`；`--license` 输出的许可证法律声明保持英文规范措辞，完整条款以仓库 `LICENSE` 与 <https://www.gnu.org/licenses/gpl-3.0.html> 为准。

```bash
# 查看版本、版权与免责声明
nasphotosync --version
# 查看 GPL 简短声明与完整许可证链接
nasphotosync --license
```

使用 `--json` 的命令在正常输出结果时，stdout 只包含一个 JSON 对象（日志仍写 stderr 与日志文件）；若参数解析失败、配置加载失败或阻塞锁获取失败等发生在命令输出之前，错误只写 stderr，stdout 可能为空。`sync --json` 的锁冲突是例外，会输出 `status: lock_busy` 的 JSON。

---

## 2. `sync`：同步一次

```bash
nasphotosync sync [DEVICE] [选项]
nasphotosync [选项]              # 等价于 sync
```

不指定设备时自动枚举候选卷并识别相机卡。

| 参数 | 说明 |
|---|---|
| `DEVICE` | 设备名称，如 `sda1`、`mmcblk0p1` |
| `--mount-point PATH` | 显式指定挂载点，跳过卷枚举 |
| `--full-hash` | 强制对所有照片计算完整 SHA-256 |
| `--no-fast-path` | 等价于 `--full-hash` |
| `--verify-sample N` | 本次滚动校验的 trusted 照片数量，0 表示关闭；必须是非负整数，最大 `2147483647` |
| `--dry-run` | 在线只读预演：读取 NAS 最新账本并检查目标可写性，预览 source → target；不哈希、不上传、不写清单，也不向 NAS 写入（不推送 outbox、不创建远端目录）。完全离线预览请用 `preview` |
| `--json` | 在 stdout 输出机器可读 JSON；日志仍写 stderr 和日志文件 |

示例：

```bash
# 自动识别相机卡并同步；等价于不带子命令的 nasphotosync
nasphotosync sync

# 指定设备名（Linux 示例）；适合已知磁盘分区名时
nasphotosync sync sda1

# 指定挂载点，跳过自动枚举；Linux 与 Windows 路径写法不同
nasphotosync sync --mount-point /media/user/SD_CARD
nasphotosync sync --mount-point E:\

# 强制所有照片计算完整 SHA-256；--no-fast-path 是同义别名
nasphotosync sync --full-hash
# 本次额外滚动校验 200 个可信条目；0 表示关闭，默认值见 configuration.md 第 8.3 节
nasphotosync sync --verify-sample 200
# 在线只读预演：读取 NAS 最新账本并检查目标可写；不哈希、不上传、不写清单或 NAS
nasphotosync sync --dry-run
```

`--mount-point` 与 `DEVICE` 不能同时指定。

### 2.1 机器可读输出（`sync --json`）

```bash
# 输出单行 JSON；适合脚本或任务计划解析，日志仍在 stderr 和日志文件
nasphotosync sync --json
# 指定挂载点并输出 JSON；--mount-point 与 DEVICE 不能同时指定
nasphotosync sync --mount-point /media/user/SD_CARD --json
```

命令正常返回结果时，stdout 只输出一个 JSON 对象，日志仍写 stderr 和日志文件；`--json` 不改变退出码和账本行为：

```json
{
  "status": "success",
  "uploaded": 3,
  "failed": 0,
  "verified": 3,
  "size_only": 0,
  "mount_point": "/media/user/SD_CARD",
  "detail": "",
  "exit_code": 0
}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `status` | string | 同步状态枚举，见下表 |
| `uploaded` | int | 成功上传数量 |
| `failed` | int | 失败数量（含哈希失败、暂存、源卡变化和上传失败） |
| `verified` | int | 通过 SHA-256 校验的数量 |
| `size_only` | int | 仅通过大小校验的数量 |
| `mount_point` | string \| null | 实际处理的挂载点；未识别到卡时为 `null` |
| `detail` | string | 英文技术细节，可能为空 |
| `exit_code` | int | 与实际进程退出码一致 |

`status` 取值：`success`、`no_photos`、`not_camera_card`、`mount_not_found`、`nas_unreachable`、`host_key_missing`、`target_unwritable`、`target_unsupported`、`local_cache_full`、`source_changed`、`upload_failed`、`error`、`lock_busy`。

锁冲突时同样输出上述字段，`status` 为 `lock_busy`：手动模式 `exit_code` 为 1，udev 模式为 0（良性跳过）。JSON 字段名和退出码永不翻译；字符串中的非 ASCII 字符使用 `\uXXXX` 转义，解析后仍是原始文本。

---

## 3. `watch`：等待一张卡并同步一次

```bash
# 推荐用 watch --help 查看当前版本的全部选项
nasphotosync watch --help
```

| 参数 | 说明 |
|---|---|
| `--timeout SEC` | 等待超时；0 表示无限；必须是有限非负数（最大 `315360000` 秒）；默认使用 `source.watch.timeout_sec` |
| `--interval SEC` | 轮询间隔；必须是有限正数（最大 `315360000` 秒）；默认使用 `source.watch.poll_interval_sec` |
| `--mount-point PATH` | 只检查指定挂载点，不做平台枚举 |
| `--no-eject` | 本次运行不卸载 SD 卡 |
| `--full-hash` | 强制完整 SHA-256 |
| `--no-fast-path` | 等价于 `--full-hash` |
| `--verify-sample N` | 本次滚动校验数量；必须是非负整数，最大 `2147483647` |
| `--dry-run` | 在线只读预演：读取 NAS 最新账本并检查目标可写性，预览 source → target；不哈希、不上传、不写清单，也不向 NAS 写入。完全离线预览请用 `preview` |
| `--loop` | 常驻循环：同步后等待卡片移除，再等待下一张卡（容器/NAS 模式） |
| `--config PATH` | 配置文件，可放在 `watch` 前或后 |

示例：

```bash
# 等待一张卡，同步一次后退出；启动前已插卡也会处理
nasphotosync watch
# 最多等待 600 秒；超时返回退出码 3
nasphotosync watch --timeout 600
# 只检查指定挂载点，不做平台枚举
nasphotosync watch --mount-point /media/user/SD_CARD
nasphotosync watch --mount-point E:\
# 本次同步后不卸载 SD 卡；覆盖 source.eject 配置
nasphotosync watch --no-eject
# 在线只读预演，不哈希、不上传、不写清单；完全离线请用 preview
nasphotosync watch --dry-run
# 常驻循环：每次同步后等待卡片移除，再等待下一张卡（容器/NAS 场景）
nasphotosync watch --loop --mount-point /cards
```

`--loop` 会在同步完成后等待卡片移除，再继续等待下一张卡；适合 NAS 本机或 Docker 容器。卡一直插着时不会重复同步，拔出后重新插入才会再次处理。

行为要点：

- 空闲等待不持有操作锁；
- 默认（单次模式）同步一次后退出；`--loop` 会持续等待下一张卡；
- 真正同步时使用本地锁；单次模式锁被占用时退出码 1，`--loop` 会记录警告并等待下一轮；
- 多张有效卡只处理路径排序第一张；
- `--loop` 收到 `SIGTERM` 返回 0，`SIGINT` 返回 130；信号处理器只设置停止标志，等待阶段使用短分段休眠以尽快响应信号。

`--timeout` / `--interval` / `--verify-sample` 的 `NaN`、`Infinity`、非法字符、负数、0 间隔或超大值会由参数解析直接报错（退出码 2）。

---

## 4. `inspect`：只读识别诊断

```bash
# 查看 inspect 选项；PATH 为挂载点或盘符，省略时自动枚举
nasphotosync inspect --help
```

不访问 NAS、不上传、不写数据库。不指定 `PATH` 时枚举系统候选卷，不读取配置中的 `source.scan_roots` / `source.discovery` / `source.mount_point`；容器或自定义扫描根目录场景请显式传入路径。

| 参数 | 说明 |
|---|---|
| `PATH` | 挂载点或盘符；不指定则枚举系统候选卷 |
| `--json` | 输出机器可读 JSON |
| `--verbose` | 输出更多诊断信息，如卡片标识、卷标、卷标识、只读状态、系统盘判断与发现来源 |

示例：

```bash
# 自动枚举候选卷并显示 strict / balanced / manual 判定
nasphotosync inspect
# 只检查指定挂载点或 Windows 盘符
nasphotosync inspect /media/user/SD_CARD
nasphotosync inspect E:\
# 机器可读 JSON；--verbose 额外显示卷标、卷标识、只读和发现来源
nasphotosync inspect --json
nasphotosync inspect /media/user/SD_CARD --json --verbose
```

`inspect` 退出码 1 表示“没有识别到相机卡”，不是程序崩溃；退出码 2 才表示路径或配置错误。退出码按 `balanced` 判定：即使 `manual` 为真，只要 `balanced` 为否也返回 1。

输出会给出 strict / balanced / manual 三种识别判定、`balanced` 的拒绝原因，并统计 jpg / raw / heif / video / 侧车文件数量；`media.include_videos: false` 时会显示视频已被配置关闭。`Volume:` 后默认显示设备、传输类型与文件系统等简要卷信息，`--verbose` 额外显示卡片标识与卷标、卷标识、只读状态、系统盘判断与发现来源，但不会展开 strict / manual 各自的 reason；完整三种策略的拒绝原因请用 `--json`。这些元数据以只读、best-effort 方式读取（Linux 使用 `lsblk`，Windows 使用系统只读 API），无法获取的字段显示 `-`，查询失败不会让命令失败，也不会访问 NAS。识别规则与设备范围见 [`supported-cards.md`](supported-cards.md)。

`--json` 在 stdout 输出单个对象 `{"volumes": [...]}`；每个卷包含 `mount_point`、顶层 `volume` 对象与 `strict` / `balanced` / `manual` 三个判定对象。`volume` 对象固定包含 `discovery`（`lsblk` / `fs` / `windows` / `manual`）、`device`、`transport`、`filesystem`、`label`、`volume_id`、`volume_id_kind`（`uuid` / `serial` / `null`）、`read_only` 与 `system_disk`，字段缺失统一输出 `null` 且不省略 key。判定对象包含 `policy`、`is_camera`、`reason`、`has_dcim`、`dcf_dirs`、`media_total`、`jpg_count`、`raw_count`、`heif_count`、`video_count`、`sidecar_count`、`videos_enabled`、`raw_fallback`、`exif`（`make` / `model` / `datetime_original` 或 `null`）、`card_id`、`card_id_source`、`card_id_reliable`、`total_bytes` 和 `free_bytes`；JSON 字段名与状态值永不翻译。

`volume` 对象示例：

```json
{
  "mount_point": "/media/user/SD_CARD",
  "volume": {
    "discovery": "lsblk",
    "device": "/dev/sda1",
    "transport": "usb",
    "filesystem": "exfat",
    "label": "EOS_DIGITAL",
    "volume_id": "ABCD-1234",
    "volume_id_kind": "uuid",
    "read_only": false,
    "system_disk": false
  },
  "strict": { "...": "..." },
  "balanced": { "...": "..." },
  "manual": { "...": "..." }
}
```

---

## 5. `status`：查看账本状态

```bash
# 先推送本地 outbox、拉取 NAS 账本，再显示总数与最近 10 条记录
nasphotosync status
```

会先推送本地 outbox、拉取 NAS 账本，然后打印：

- `total`、`processed`、`forgotten`；
- `present`、`missing`、`unknown_presence`；
- 段数量；
- 最近 10 条记录。

需要 NAS 可达；使用 SFTP 后端时还需要 `known_hosts` 中有主机密钥。

### 5.1 机器可读输出（`status --json`）

```bash
# 以固定字段输出状态 JSON；NAS 不可达时 status 为 error、退出码 1
nasphotosync status --json
```

命令正常返回结果时，stdout 只输出一个 JSON 对象：

```json
{
  "status": "ok",
  "counts": {
    "total": 10,
    "processed": 8,
    "forgotten": 2,
    "present": 7,
    "missing": 1,
    "unknown_presence": 2
  },
  "segments": 3,
  "recent": [
    {
      "event": "uploaded",
      "time": "2026-12-01T09:12:30Z",
      "utc_offset": "+08:00",
      "name": "2026-12/20261201_171230_000_DSC_0001.JPG"
    }
  ],
  "detail": ""
}
```

- `status`：`ok` 或 `error`；
- `counts`：与人类可读输出相同的六个计数；
- `segments`：本地账本镜像段数量；
- `recent`：最近 10 条记录，`event` 为账本事件名，`time` 优先使用拍摄时间，缺失时回退事件时间，`utc_offset`/`name` 可能为 `null`；
- `detail`：错误描述，成功时为空字符串。

SFTP 主机密钥缺失时仍输出 JSON：`status` 为 `error`，`detail` 说明原因，退出码为 1；`counts`/`segments`/`recent` 来自本地缓存，未访问 NAS。

---

## 6. `ledger`：账本操作

### `ledger pull`

```bash
# 拉取 NAS 账本到本地镜像并推送本地 outbox；--force 重新下载全部远端段以修复镜像
nasphotosync ledger pull
nasphotosync ledger pull --force
```

拉取 NAS 账本到本地镜像，并推送本地 outbox。`--force` 会重新下载所有远端段，用于修复本地镜像。

### `ledger import`

```bash
# 扫描 NAS 现有照片并写入 adopted 事件；首次接管旧照片目录时使用
nasphotosync ledger import --from-nas
```

扫描 NAS 上已有照片，生成 `adopted` 事件，把现有照片纳入账本；当前必须指定 `--from-nas`。适合首次接管已有照片目录。`local` 与 SFTP 在目标端计算哈希和元数据（SFTP 需要 GNU `find`、`sha256sum` 与 `exiftool`；`local` 需要本机 `exiftool`）；`backend: webdav` 无远端 shell，会逐个流式下载到本地临时文件后计算，需要额外下载流量和容纳最大单文件的临时磁盘空间。照片根目录必须是绝对路径，不能以 `-` 开头或包含控制字符。

### `ledger export`

```bash
# 合并导出本地账本镜像到指定文件（权限 0600）；FILE 替换为输出路径
nasphotosync ledger export --out FILE
```

把本地账本镜像的所有 `.jsonl` 段合并导出到一个文件，便于备份或分析；该命令只读取本地镜像，不获取操作锁。输出文件权限为 `0600`，采用安全写入，失败时保留原目标文件。为防止损坏或被放大的本地镜像，单段上限 16 MiB、总量 64 MiB、总行数 1,000,000、单行 1 MiB；超限时返回退出码 1 并清理临时输出。符号链接段会被跳过。

---

## 7. `rebuild`：从本地镜像重建缓存

```bash
# 从本地账本镜像重建 SQLite 缓存，再尝试拉取远端账本并刷新 present
nasphotosync rebuild
```

从本地账本镜像回放并重建 SQLite 缓存，随后尝试从 NAS 拉取并校验远端账本段，列出照片目录并更新 `present`；不做远端文件内容哈希校验。即使远端不可达，本地回放仍会执行。

---

## 8. `reconcile`：目录对账

```bash
# 只列 NAS 目录并更新 present / missing，不读取文件内容，适合每日运行
nasphotosync reconcile
```

扫描 NAS 照片目录，更新本地缓存中的 `present` / `missing` 状态。只列目录，不读取文件内容，适合每天运行。

---

## 9. `audit`：账本审计

```bash
# 查看 audit 选项；无参数时只列出账本段和状态
nasphotosync audit --help
```

| 参数 | 说明 |
|---|---|
| 无参数 | 列出账本段和状态 |
| `--hash` | 校验远端照片 SHA-256，检查缺失、内容变化和未登记文件；支持远端 shell 的后端在目标端计算，WebDAV 流式下载到客户端计算 |
| `--adopt` | 采纳通过过滤的未登记文件；必须与 `--hash` 同时使用，单独指定会报错并返回退出码 2 |
| `--media` | `all`（默认）/ `photos` / `videos`；`photos` 包含 JPG/RAW/HEIF |
| `--since` | 只审计满足时间条件的文件（已登记位置按拍摄时间/文件名时间/事件时间，未登记远端文件按 mtime；支持 `YYYY-MM-DD` 或 ISO8601，无时区按 UTC），例如 `2026-12-01` |
| `--max-size` | 跳过大于该大小的文件，例如 `4G`、`512M` |

过滤尽量在远端枚举/哈希前完成。`--adopt` 只采纳通过过滤的文件，被过滤掉的账本位置会显示数量；元数据解析工具前提同 `ledger import --from-nas`（SFTP 需要 NAS 侧 `exiftool`、`sha256sum`、GNU `find`；`local` 需要本机 `exiftool`；WebDAV 使用客户端内置解析器）。`backend: webdav` 无服务端哈希，`--hash` 会流式下载文件在客户端计算（产生下载流量）；与 `--adopt` 合用时每个候选文件只下载一次（临时磁盘需容纳最大单文件），仅未登记文件额外在本地解析元数据。

示例：

```bash
# 只列出账本段和状态，不读取照片内容
nasphotosync audit
# 重新计算远端照片 SHA-256，检查缺失、内容变化和未登记文件
nasphotosync audit --hash
# 同时把通过过滤的未登记文件纳入账本（会改账本，建议先单独跑 --hash 确认）
nasphotosync audit --hash --adopt
# 只审计视频且跳过大于 4G 的文件
nasphotosync audit --hash --media videos --max-size 4G
# 只审计 2026-12-01 之后的照片
nasphotosync audit --hash --media photos --since 2026-12-01
```

---

## 10. `restore`：允许重新上传

```bash
# 为指定 SHA-256 写入 forgotten 事件，允许下次同步重新上传；HASH 替换为实际哈希
nasphotosync restore HASH
# 批量恢复所有 present=0 的照片；--yes 跳过确认，执行前先用 status/audit 确认范围
nasphotosync restore --missing --yes
```

| 参数 | 说明 |
|---|---|
| `HASH` | 要恢复的 SHA-256 |
| `--missing` | 恢复所有 `present=0` 的照片 |
| `--yes` | 批量恢复确认 |

写入 `forgotten` 事件后，下一次同步会允许该内容重新上传。

---

## 11. `ignore`：忽略照片

```bash
# 忽略指定内容哈希（或本地文件），之后不再上传；忽略不会删除已有照片
nasphotosync ignore HASH
nasphotosync ignore --path FILE
```

| 参数 | 说明 |
|---|---|
| `HASH` | 要忽略的 SHA-256 |
| `--path FILE` | 对本地文件计算 SHA-256 后忽略 |

忽略后该内容不会再次上传。

---

## 12. 退出码

### `sync` / `watch`

| 退出码 | 含义 |
|---|---|
| 0 | 同步完成；包括无新照片、空卡、udev 下的良性跳过 |
| 1 | 同步失败、手动 `sync` 锁被占用，或 `sync` 锁路径不可用 |
| 2 | 参数/配置/环境错误（如目标后端配置非法，`watch` 缺少 OpenSSH 命令、缺少 WebDAV extra 或 WebDAV 离线配置非法，`watch` 锁路径不可用） |
| 3 | `watch --timeout` 到期 |
| 130 | 用户按下 Ctrl+C |

### `inspect`

| 退出码 | 含义 |
|---|---|
| 0 | 至少有一个卷被 `balanced` 识别为相机卡 |
| 1 | 没有识别到相机卡 |
| 2 | 路径不存在或配置加载失败 |

### `preview`

| 退出码 | 含义 |
|---|---|
| 0 | 预览成功，包括空相机卡 |
| 1 | 非相机卡、找不到挂载点或本地读取错误 |
| 2 | 参数冲突（`DEVICE` 与 `--mount-point` 同时指定）或配置加载失败 |

### `feedback-test`

| 退出码 | 含义 |
|---|---|
| 0 | 没有选中的通道处于 `unavailable`/`failed`（允许 `ok`、`disabled`、`not_tested`） |
| 1 | 至少一个选中的通道为 `unavailable` 或 `failed` |
| 2 | 参数错误、配置加载/校验失败或命令级错误 |

### 维护命令

`status`、`ledger`、`rebuild`、`reconcile`、`audit`、`restore`、`ignore` 通常返回：

| 退出码 | 含义 |
|---|---|
| 0 | 成功 |
| 1 | 锁被占用或锁路径不可用、NAS 不可达、SFTP 的 `known_hosts` 缺少主机密钥等运行失败 |
| 2 | 参数错误、目标后端配置非法、缺少 WebDAV extra，或当前后端不支持某项必需能力 |

---

## 13. 锁与并发

- `sync` 使用非阻塞锁：udev 触发遇到其他任务会良性跳过并返回 0；手动运行返回 1；
- `watch` 只在真正同步时加锁；
- 维护命令使用阻塞锁，会等待当前同步结束后执行；只读的 `ledger export` 不获取操作锁；
- 锁文件权限为 `0600`；符号链接或不可用锁路径会安全失败并返回可读错误，不会输出堆栈；
- 当前版本不支持多卡并发或队列。

---

## 14. 日志

- 大多数需要配置的运行命令（如 `sync`、`watch`、`preview`、`verify-card`、`doctor` 与账本/维护命令）在 `logging.file` 非空时写入该日志文件；`logging.file` 为空时控制台日志只写 stderr，stdout 保留给命令输出或 JSON（`--help`、`--version`、`--license` 等不初始化日志的命令除外）；
- 日志文件固定为 UTF-8（无 BOM、LF 行尾），日志主体使用英文，便于跨语言检索；无控制台的任务计划/服务环境同样如此；
- udev 和 systemd timer 同时写入 journal；
- 输出与日志中的控制字符（ESC、换行、制表符、NUL 等）会转义为可见序列，避免污染终端或伪造日志行；
- 日志不会记录 GPS 坐标以及序列号、所有者、作者、版权等敏感 EXIF 字段；
- `--json` 成功输出时为合法 JSON；字段名、状态值和 warning code 不翻译；
- Windows PowerShell 5.1 捕获中文输出若出现乱码，见 [`install-windows.md`](install-windows.md) 第 5.1 节；供程序读取时优先使用 `--json`。

```bash
# 实时跟踪默认日志文件；路径以 logging.file 配置为准
tail -f ~/.local/share/nas-photosync/logs/nasphotosync.log
# 实时查看 udev 触发服务的 journal 日志（systemd 系统）
sudo journalctl -u nas-photosync-trigger@* -f
```

```powershell
# Windows 下跟踪日志并明确指定 UTF-8 编码，避免中文乱码
Get-Content -Encoding UTF8 -Tail 100 -Wait "$env:USERPROFILE\.local\share\nas-photosync\logs\nasphotosync.log"
```

---

## 15. `config`：生成与迁移配置

```bash
# 交互式配置或编辑（推荐）；需要 TTY
nasphotosync config init --interactive
# 非交互生成模板：按目标环境选择 profile；非容器模板必填项留空，nas-docker 预填容器路径，均需按需编辑
nasphotosync config init --profile client-sftp
nasphotosync config init --profile client-local
nasphotosync config init --profile client-webdav
nasphotosync config init --profile nas-docker
# 预览旧配置迁移结果，不修改文件
nasphotosync config migrate --dry-run
# 写回迁移后的 v2 配置，并创建 config.yaml.bak 备份
nasphotosync config migrate
```

### 15.1 模板与非交互模式

`config init`（不带 `--interactive`）生成 v2 模板；已有文件默认不写入并返回 2，加 `--force` 才允许写入。`--force` 会在现有配置基础上应用所选 profile 的字段，未被 profile 覆盖的旧字段会保留，不会把配置完全重置为空白模板；需要彻底重置时请先备份并删除配置文件再执行 `config init`。

模板只决定后端与少数字段：`client-sftp` 使用默认 SFTP 后端，`client-local` 只把后端设为 `local`，`client-webdav` 只把后端设为 `webdav`，这些非容器模板都不预填目录、URL、用户名、密码文件等必填项；`nas-docker` 是容器专用预填模板（见下文）。非容器模板与默认配置的必填项留空规则、旧占位符（`YOUR_NAS_HOST`、`YOUR_NAS_USER`、`https://YOUR_NAS_HOST:5006`）视为未配置、以及保留的真实默认值（端口 `22`、`key_path`、`known_hosts`、`verify_tls: true`）统一见 [`configuration.md`](configuration.md) 第 1.1 节。必填项未填写时，`doctor`、`watch` 和 `sync` 会报未配置错误并提示运行 `nasphotosync config init --interactive`。

`--profile nas-docker` 是容器专用模板：固定使用 `backend: local` 和容器路径 `/photos`、`/ledger`、`/state`、`/cache`、`/cards`，并启用 `watch.loop`、关闭 eject 与桌面反馈。容器内 `/config` 是只读挂载，不能在容器内使用交互式向导；请在 NAS 宿主机上执行 `config init --profile nas-docker` 生成模板后编辑，再放到 `config/config.yaml`。

配置以原子方式保存，POSIX 下配置文件为 `0600`、配置目录为 `0700`；保存失败时保留原配置。`config migrate` 默认写回迁移后的 v2 配置（`--write` 是显式等价写法），并清理已废弃字段，同时保留 `0600` 的 `config.yaml.bak`；加 `--dry-run` 只检查是否需要迁移，不修改文件。配置文件不是合法 UTF-8（例如保存为 GBK/ANSI 或 UTF-16）时，`config init --force` 与 `config migrate` 会报告编码错误并返回退出码 2、不覆盖原文件；请先另存为 UTF-8（可带 BOM，推荐无 BOM）或备份后删除旧文件。v1 → v2 迁移表与加载规则见 [`configuration.md`](configuration.md) 第 3 节。

### 15.2 交互式配置向导（`--interactive`）

```bash
# 交互式配置向导；Ctrl+C 或 EOF 取消且不写入配置
nasphotosync config init --interactive
```

`--interactive` 运行配置向导，适用于首次配置和编辑已有配置：

- 要求标准输入与标准输出都是交互式 TTY；非交互环境会报错并提示改用 `nasphotosync config init --profile <name>`；
- `--profile <name>` 可预选后端，未指定时通过菜单选择 `sftp` / `local` /
  `webdav`；`--profile nas-docker` 会被拒绝（`/config` 在容器内是只读挂载，请在 NAS 宿主机上用 `config init --profile nas-docker` 生成模板）；
- 字段询问、校验规则、已有配置原地编辑、保存前摘要与备份、只读连通性探测及保存后提示等完整行为见 [`configuration.md`](configuration.md) 第 1.2 节。

退出码：`0` 保存成功或无需修改；`1` 用户取消或拒绝保存；`2` 错误、非 TTY 或不支持的 profile（包括 `--profile nas-docker`）。

---

## 16. `doctor`：配置与目标端预检

```bash
# 配置与目标端预检；在线模式会测试 NAS 连接，退出码 0 表示无 error（允许 warning）
nasphotosync doctor
# 输出机器可读 JSON，适合脚本或健康检查
nasphotosync doctor --json
# 不连接目标端，只检查本地配置、目录和权限；适合容器健康检查
nasphotosync doctor --offline
```

`doctor` 检查配置版本、目标后端字段与能力、本地（`backend: local`）照片/账本目录、状态与缓存目录、源设备路径、主机标识和 `hooks.commands` 配置。`backend: local` 会检查照片/账本目录是否存在与可写；SFTP/WebDAV 在线模式只检查连接与认证，不验证远端目录是否存在或可写。POSIX 下还会检查配置、状态/缓存目录与数据库/清单文件的权限、属主和符号链接，异常报告 warning。`backend: webdav` 还会检查 WebDAV 配置、密码文件、TLS 组合、可选依赖与安全开关；在线模式再报告脱敏后的可达性或认证原因。`--offline` 不连接目标端，适合容器健康检查。人类可读输出按界面语言显示状态与检查说明；检查项名称、JSON 字段与 JSON 状态值保持英文稳定标识。

退出码：`0` 表示无 error（允许 warning），`1` 表示存在 error。

---

## 17. `verify-card`：只读核验卡片备份

```bash
# 查看 verify-card 选项；PATH 省略时只处理唯一一张相机卡
nasphotosync verify-card --help
```

不指定路径时自动枚举系统候选卷/挂载点（不读取配置中的 `source.scan_roots` / `source.discovery` / `source.mount_point`；容器或自定义根目录场景请显式传入路径）；只有恰好一张相机卡时才继续，多张卡会要求显式指定。命令不修改卡片、不修改 NAS 账本、不上传、不删除、不格式化、不卸载；本地日志、操作锁、SQLite 缓存及缓存权限异常标记（以及缺失配置时生成的配置骨架）可能被创建或更新。

| 参数 | 说明 |
|---|---|
| `PATH` | 挂载点或盘符；省略时自动识别唯一一张相机卡 |
| `--quick` | 只使用本地清单中曾完整校验且元数据未变的条目；最高只给 `likely_safe` |
| `--offline` | 不访问 NAS，只使用本地账本缓存；最高只给 `likely_safe`。仍会加载并校验目标后端配置（如 WebDAV extra、密码文件），配置非法返回退出码 2，但不发起网络连接 |
| `--strict-ignored` | 把显式 `ignore` 的文件也视为未备份；默认放行 |
| `--json` | stdout 输出机器可读 JSON |
| `--verbose` | 人类可读输出列出全部问题条目；默认每类最多 20 条 |

示例：

```bash
# 完整在线核验：读取卡与 NAS 账本，只有 safe 才返回退出码 0
nasphotosync verify-card
# 指定挂载点；多卡时必须显式指定
nasphotosync verify-card /run/media/user/ABCD-1234
# 机器可读 JSON
nasphotosync verify-card --json
# 快速模式：只信本地清单，最高给 likely_safe，退出码 1
nasphotosync verify-card --quick
# 离线模式：不访问 NAS，只用本地缓存，最高给 likely_safe，退出码 1
nasphotosync verify-card --offline
# 把显式 ignore 的文件也视为未备份，结论更严格
nasphotosync verify-card --strict-ignored
```

人类可读输出会给出：

- 同步范围内的照片/视频数量；
- 已备份、未上传、已忘记、已忽略、NAS 上缺失、远端大小不一致、超出范围、无法读取等计数；
- 侧车文件、视频配置、未推送 outbox 以及未重新计算 NAS 内容哈希的警告；
- 最终结论（人类可读输出随界面语言显示；JSON `status` 始终为英文固定值，对照见下表）。

### 结论与退出码

| 人类结论（中文界面 / 英文界面） | JSON `status` | 退出码 | 含义 |
|---|---|---|---|
| 可以格式化 / `SAFE TO FORMAT` | `safe` | 0 | 同步范围内的受支持媒体都已按账本存在于 NAS |
| 可能安全 / `LIKELY SAFE` | `likely_safe` | 1 | 有限结论，不能作为格式化依据 |
| 不安全 / `NOT SAFE` | `not_safe` | 1 | 存在未备份或阻断性问题 |
| 不完整 / `INCOMPLETE` | `incomplete` | 1 | 存在无法确认或未推送的条目 |
| 错误 / `ERROR` | `error` | 1 | 无法开始或完成核验 |
| — | — | 2 | 参数、路径、多卡歧义、目标后端配置非法等用法/配置错误 |

只有 JSON `status: safe`（人类结论“可以格式化” / `SAFE TO FORMAT`）返回 0；`--quick` 和 `--offline` 即使没有发现故障也返回 1，因为它们是有限结论且不会给出 `safe`。请把 `safe` 理解为“可以格式化”的唯一自动判定。

范围说明：

- 只覆盖同步扫描范围（通常是 `DCIM`）内的受支持媒体；
- `DCIM` 外的受支持媒体会报 `out_of_scope` 并阻止 `safe`；
- 侧车文件只统计和警告，不阻止 `safe`；
- `ignored` 文件默认视为用户已决定不备份，不阻止 `safe`；需要严格时加 `--strict-ignored`；
- **确认强度区分**：默认模式现场对卡上内容计算完整 SHA-256；在线核验对 NAS 端只做“远端大小确认”（位置存在且大小匹配），不重新计算 NAS 端内容哈希（即不做“内容哈希确认”），在线结果会带 `remote_content_not_hashed` 警告，JSON 中 `remote.content_hashed` 为 `false`；`--quick` 与在线模式都不会下载全部 NAS 内容做内容哈希校验。需要内容一致性检查时可运行 `nasphotosync audit --hash`（同样需可信 NAS 前提，且不能防御被攻陷 NAS）；
- `--quick` 只使用本地清单中 `verified_ts` 有效（且未超过 `fast_skip.verified_ttl_days`）的条目；同大小同 mtime 的内容替换可能骗过 `--quick`，最终确认请运行默认 full 模式；
- `safe` 只表示“与当前 NAS 账本及目录状态一致”，**被攻陷的 NAS 可以同时伪造账本、`.sha256` 边车和同大小文件**，因此不提供独立于 NAS 的可信备份证明；
- `--quick` 时若本地清单或账本缓存权限/属主异常，会拒绝信任并分别给出 `manifest_permissions_untrusted` / `ledger_cache_permissions_untrusted` 警告，相关文件回退为 `unverified`，整体为 `incomplete`；
- 在线核验始终严格校验账本段摘要（忽略 `ledger.verify_segments: false`）；缺失或校验失败时返回 `incomplete`。

### 17.1 机器可读输出（`verify-card --json`）

```bash
# 输出固定 schema 的 JSON；status 为 safe 且 exit_code 为 0 才是可格式化结论
nasphotosync verify-card --json
```

命令正常返回结果时，stdout 只输出一个 JSON 对象，关键字段：

```json
{
  "schema_version": 1,
  "status": "safe",
  "exit_code": 0,
  "mode": "full",
  "mount_point": "/run/media/user/SD_CARD",
  "counts": {"total": 1, "backed_up": 1},
  "media": {"total": 1, "jpg": 1, "raw": 0, "heif": 0, "video": 0},
  "remote": {"checked": true, "present": 1, "missing": 0, "size_mismatch": 0, "content_hashed": false},
  "warnings": ["remote_content_not_hashed"],
  "issues": [],
  "detail": ""
}
```

`status` 取值：`safe`、`likely_safe`、`not_safe`、`incomplete`、`error`。`issues` 只包含非 `backed_up` 的文件，字段包括 `path`、`size`、`kind`、`state`、`hash`、`ledger_state`、`ledger_event`、`nas_names` 和 `detail`。示例只列出关键字段；实际 JSON 还包含 `card_id`、`identity_source`、`card_reliable`、`remote_checked`、`offline`、`strict_ignored`、`manifest`、`sidecars`、`outbox_pending` 等字段；`remote.content_hashed` 固定为 `false`，表示只做了远端大小确认、没有做远端内容哈希确认。JSON 字段名和状态值永不翻译。

---

## 18. `system`：Linux 系统集成

在没有仓库目录的 PyPI 安装环境中安装/卸载 udev 规则与 systemd 单元。仅支持 Linux；写操作需要 root，`--dry-run` 允许普通用户预览。完整的安装、升级与卸载流程见 [`install-linux-desktop.md`](install-linux-desktop.md) 和 [`install-linux-headless.md`](install-linux-headless.md)；定时维护 timer 的使用见 [`ledger-and-recovery.md`](ledger-and-recovery.md)。

由于 `sudo` 可能重置 `PATH`，建议显式传入当前用户的命令路径：

```bash
# 安装 udev 规则与触发服务；必须通过 sudo 以 root 写入系统目录
sudo "$(command -v nasphotosync)" system install-udev
```

| 子命令 | 作用 |
|---|---|
| `system status` | 显示受管 udev 规则、触发服务、automount drop-in、受保护 helper 与 timer 文件是否已安装，以及可执行文件路径 |
| `system install-udev` | 安装 udev 规则与触发服务；`--automount` 同时启用只读自动挂载/卸载并安装受保护 helper |
| `system uninstall-udev` | 移除 udev 规则、触发服务、automount drop-in 与受保护 helper（不删除 timer；timer 由 `system uninstall-timers` 管理） |
| `system install-timers` | 安装并启用每日对账、每周审计 timer |
| `system uninstall-timers` | 停止、禁用并移除 timer |

常用选项：

| 参数 | 说明 |
|---|---|
| `--user USER` | `install-*` 的服务运行用户；默认 `SUDO_USER` |
| `--executable PATH` | `install-*` / `status` 使用的 `nasphotosync` 绝对路径；默认自动查找 |
| `--dry-run` | `install-*` / `uninstall-*` 只显示将写入或移除的文件与命令 |
| `--automount` | 仅 `install-udev`：同时启用只读自动挂载与同步后自动卸载 |

行为：

- 重复安装是幂等的，内容相同的文件不会重写；内容变化时先保存 `<文件名>.bak.<时间戳>` 备份；
- `install-udev --automount` 会在同步前只读挂载候选卡到 `/run/nas-photosync/mnt/<设备名>`，服务退出时自动卸载；换卡不需要修改 fstab。具体行为与升级迁移见 [`install-linux-headless.md`](install-linux-headless.md)；
- 旧版本安装的受管自动挂载配置会在重装或升级时自动迁移并保留备份，安全的自定义配置保持不变；
- automount 模式下建议配置 `source.eject: never`，卸载由服务生命周期负责；
- 卸载只删除本工具管理的路径，不删除配置、账本或照片；
- 失败返回 1；平台、权限或参数错误返回 2。

---

## 19. `preview`：本地目标路径预览

```bash
# 查看 preview 选项；DEVICE 可省略，自动枚举候选卷
nasphotosync preview --help
```

完全离线的本地预览：不访问 NAS、不构建目标后端、不要求 OpenSSH 或 WebDAV extra/密码文件/host key；不哈希、不上传、不修改清单/账本/outbox 等业务状态，不卸载卡片，也不播放声音、发送通知或触发外部钩子；缺失配置时可能生成默认配置骨架，本地操作锁、日志与缓存权限异常标记可能被创建或更新；运行时持有本地阻塞操作锁，与同步或维护任务串行。

| 参数 | 说明 |
|---|---|
| `DEVICE` | 设备名称，如 `sda1`；使用 balanced 识别，只处理该设备 |
| `--mount-point PATH` | 显式指定挂载点（manual 策略），跳过卷枚举 |
| `--full-hash` | 忽略本地快速跳过，把所有照片作为候选预览（不计算哈希） |
| `--no-fast-path` | 等价于 `--full-hash` |
| `--limit N` | 人类可读输出中最多逐条展示的候选数量；默认 `100`，`0` 表示不展示逐条、只显示剩余数量与汇总；必须是非负整数（最大 `2147483647`）；仅影响人类输出，`--json` 忽略该参数 |
| `--verbose` | 在人类可读输出中追加按 key 排序的分类原因统计；仅影响人类输出，不影响 JSON |
| `--json` | stdout 输出机器可读 JSON；日志仍写 stderr 和日志文件 |

不指定设备或挂载点时自动枚举候选卷并使用 strict 策略，与 `sync` 一致。`DEVICE` 与 `--mount-point` 不能同时指定。

示例：

```bash
# 自动枚举并离线预览目标路径和候选数量
nasphotosync preview
# 只预览指定设备
nasphotosync preview sda1
# 指定挂载点（Linux / Windows）；跳过卷枚举
nasphotosync preview --mount-point /media/user/SD_CARD
nasphotosync preview --mount-point E:\
# 人类可读输出最多显示 20 条候选，并追加分类原因统计
nasphotosync preview --mount-point /media/user/SD_CARD --limit 20 --verbose
# 机器可读 JSON（忽略 --limit）
nasphotosync preview --json
```

输出包含挂载点、卡片标识、本地缓存/清单是否可用、快速跳过分类统计、source → target 预览（默认最多显示 100 条，可由 `--limit` 调整）和目标目录汇总。达到展示上限时仍会显示剩余未展示的候选数量。`--verbose` 额外打印按键排序的分类原因统计（`code=count`，code 不翻译）；该统计是诊断性计数，不保证各项互斥，也不保证求和等于媒体总数，例如 L0 未命中后进入 L1 时可能同时计入多个原因；真正的总量以 `total`/`trusted`/`candidate`/`l0`/`l1` 计数为准。它只读取本地已有的 `cache.db` 与 `manifest.db`；两者缺失或损坏时不会创建或修复，而是降级为“全部候选”并给出 warning。由于没有拉取 NAS 最新账本，分类结果只是本地状态估计，候选数量可能比在线同步时更多。

与 `sync --dry-run` / `watch --dry-run` 的区别：两者都是只读预演，不哈希、不上传、不写清单；区别在于是否访问 NAS 并读取最新账本。

| 命令 | 访问 NAS | 说明 |
|---|---|---|
| `preview` | 否 | 完全本地，不读取远端；修改面仅限本地锁、日志、配置骨架或缓存权限异常标记；离线或 NAS 不可达时使用 |
| `sync --dry-run` / `watch --dry-run` | 是（只读） | 在线只读预演：读取最新账本并检查目标可写；不向 NAS 写入，不哈希/上传/写清单 |

### 19.1 机器可读输出（`preview --json`）

命令正常返回结果时，stdout 只输出一个 JSON 对象：

```json
{
  "schema_version": 1,
  "status": "success",
  "exit_code": 0,
  "mount_point": "/run/media/user/SD_CARD",
  "card_id": "linux-uuid:ABCD-1234",
  "card_identity_source": "linux_uuid",
  "card_reliable": true,
  "offline": true,
  "layout": "monthly",
  "local_state": {
    "cache_available": true,
    "processed_hashes": 120,
    "manifest_available": true,
    "manifest_initialized": true
  },
  "counts": {"total": 24, "trusted": 24, "candidate": 0, "l0": 24, "l1": 0},
  "classification": {
    "reasons": {
      "l0": 24
    }
  },
  "candidates": [],
  "warnings": [],
  "detail": ""
}
```

`status` 取值：`success`、`no_photos`、`not_camera_card`、`mount_not_found`、`error`。`warnings` 是稳定英文 code（如 `local_cache_missing`、`manifest_missing`、`manifest_uninitialized`），永不翻译；`classification.reasons` 是按键排序的分类原因诊断计数（`schema_version` 保持 `1`，只追加字段），错误、空卡、非相机卡等早返回场景也会输出空对象 `{}`；原因计数不保证互斥，也不保证求和等于总数，真正总量以 `counts` 为准。`candidates` 包含全部候选（不受 `--limit` 或 `--verbose` 影响，不按人类输出截断），字段为 `source`、`target`、`size`。JSON 字段名、状态值、warning code、原因 code 与退出码永不翻译。

---

## 20. `feedback-test`：本地反馈诊断

```bash
# 查看反馈诊断选项；不带通道开关时同时测试声音与通知
nasphotosync feedback-test --help
```

完全本地的反馈诊断命令，用于现场确认声音或桌面通知为何不工作：不访问 NAS、不读写账本、不扫描卡片、不获取操作锁、不触发外部钩子；只能手动运行，不接入 udev、`watch` 或同步自动流程。

| 参数 | 说明 |
|---|---|
| 无通道开关 | 同时测试声音与桌面通知 |
| `--sound` | 只测试声音通道 |
| `--notification` | 只测试桌面通知通道；与 `--sound` 同时指定时两个都测试 |
| `--check-only` | 只检查配置、桌面会话与后端命令/设备可用性；不播放、不发送、不生成 WAV 缓存 |
| `--json` | stdout 输出固定 schema JSON；日志仍写 stderr 和日志文件 |

- 声音诊断使用配置的 `success_pattern`；`feedback.sound.mode: off` 或音调模式为 `none` 标记为 `disabled`；复用桌面音频 → 蜂鸣器/控制台的现有降级链与 Windows `winsound` 逻辑。
- 通知诊断发送一条标题以 `NAS PhotoSync` 开头的测试通知，不复用同步结果，也不含挂载点或照片隐私信息；复用 Linux `notify-send` → `gdbus` 与 Windows Toast → 气泡通知回退。
- `--check-only` 只探测配置/会话/命令/设备存在性，不生成 WAV、不播放、不发送；探测到命令不等于用户一定能听到或看到提示。Windows 下只检查 PowerShell 可用性；Toast 需要已注册 AUMID，实际测试可能回退为气泡通知，`detail` 会提示这一可能。
- 实际测试成功只表示测试已交给所选后端（命令成功或后端已启动），不能保证用户实际看见通知，尤其是 Windows Toast/通知中心。

退出码：`0` 表示没有选中的通道处于 `unavailable`/`failed`（允许 `ok`、`disabled`、`not_tested`）；`1` 表示至少一个选中通道为 `unavailable`/`failed`；`2` 表示参数错误、配置加载/校验失败或命令级错误。所有异常都转为结构化结果，不输出 traceback。

### 20.1 机器可读输出（`feedback-test --json`）

命令正常返回结果时，stdout 只输出一个 JSON 对象，使用固定 schema：

```json
{
  "schema_version": 1,
  "status": "ok",
  "exit_code": 0,
  "check_only": false,
  "channels": {
    "sound": {
      "selected": true,
      "mode": "auto",
      "status": "ok",
      "backend": "buzzer:beep",
      "detail": ""
    },
    "notifications": {
      "selected": true,
      "mode": "auto",
      "status": "unavailable",
      "backend": null,
      "detail": "no desktop session"
    }
  }
}
```

- `status`：`ok`、`failed` 或 `error`；`exit_code` 与实际进程退出码一致；
- 每个通道固定包含 `selected`、`mode`、`status`、`backend`、`detail`；通道状态为 `ok`、`disabled`、`unavailable`、`failed`、`not_tested`；
- 未选中的通道仍出现在 `channels` 中，`selected` 为 `false`、`status` 为 `not_tested`；配置加载失败等错误也输出同样的固定结构，`status` 为 `error`、`exit_code` 为 `2`；
- `backend` 是稳定英文标识（如 `desktop:pw-play`、`buzzer:beep`、`buzzer:console`、`windows:winsound`、`notify-send`、`gdbus`、`windows-toast`、`windows-balloon`），不可用时为 `null`；`detail` 为英文技术细节，成功时为空字符串；
- JSON 字段名、状态值、通道名与后端标识永不翻译；人类可读输出跟随界面语言。

---

**相关**：[用户文档入口](README.md) · [配置参考](configuration.md) · [故障排查](troubleshooting.md)
