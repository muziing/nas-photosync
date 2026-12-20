# 命令参考

> 文档类型：命令参考
> 状态：当前
> 适用平台：Linux / Windows
> 最后更新：2026-12-19

NAS PhotoSync 的命令入口是 `nasphotosync`。从 PyPI 安装后可以直接运行；在源码
目录中则使用 `uv run nasphotosync ...` 或先激活虚拟环境。

```bash
nasphotosync --help
```

没有子命令时等价于 `sync`：

```bash
nasphotosync          # 等价于 nasphotosync sync
```

---

## 1. 全局参数

| 参数 | 说明 |
|---|---|
| `--version` | 显示程序版本并退出 |
| `--config PATH` | 指定配置文件；默认 `~/.config/nas-photosync/config.yaml` |
| `--lang LANG` | 界面语言：`auto` 跟随环境/系统，`en` 英文，`zh-Hans` 简体中文 |

`--config` 对 `watch` 可以放在子命令之前或之后，其他命令放在子命令之前：

```bash
nasphotosync --config ~/nas-photosync.yaml status
nasphotosync --config ~/nas-photosync.yaml watch
nasphotosync watch --config ~/nas-photosync.yaml
```

`--lang` 必须放在子命令之前。语言优先级为：
`--lang` > `NASPHOTOSYNC_LANG` > 配置 `language` > 环境 locale > 系统语言 > 英文。
`--help` 不读取配置文件，如需切换帮助语言可以用 `--lang` 或环境变量：

```bash
nasphotosync --lang en --help
```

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
# 自动识别
nasphotosync sync

# 指定设备
nasphotosync sync sda1

# 指定挂载点
nasphotosync sync --mount-point /media/user/SD_CARD
nasphotosync sync --mount-point E:\

# 全量哈希 / 滚动校验 / 只扫描
nasphotosync sync --full-hash
nasphotosync sync --verify-sample 200
nasphotosync sync --dry-run
```

`--mount-point` 与 `DEVICE` 不能同时指定。

### 2.1 机器可读输出（`sync --json`）

```bash
nasphotosync sync --json
nasphotosync sync --mount-point /media/user/SD_CARD --json
```

stdout 只输出一个 JSON 对象，日志仍写 stderr 和日志文件；`--json` 不改变
退出码和账本行为：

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

`status` 取值：`success`、`no_photos`、`not_camera_card`、`mount_not_found`、
`nas_unreachable`、`host_key_missing`、`target_unwritable`、
`target_unsupported`、`local_cache_full`、`source_changed`、`upload_failed`、
`error`、`lock_busy`。

锁冲突时同样输出上述字段，`status` 为 `lock_busy`：手动模式 `exit_code`
为 1，udev 模式为 0（良性跳过）。JSON 字段名和退出码永不翻译；字符串中的
非 ASCII 字符使用 `\uXXXX` 转义，解析后仍是原始文本。

---

## 3. `watch`：等待一张卡并同步一次

```bash
nasphotosync watch [选项]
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
nasphotosync watch
nasphotosync watch --timeout 600
nasphotosync watch --mount-point /media/user/SD_CARD
nasphotosync watch --mount-point E:\
nasphotosync watch --no-eject
nasphotosync watch --dry-run
nasphotosync watch --loop --mount-point /cards
```

`--loop` 会在同步完成后等待卡片移除，再继续等待下一张卡；适合 NAS 本机
或 Docker 容器。卡一直插着时不会重复同步，拔出后重新插入才会再次处理。

行为要点：

- 空闲等待不持有操作锁；
- 默认（单次模式）同步一次后退出；`--loop` 会持续等待下一张卡；
- 真正同步时使用本地锁；单次模式锁被占用时退出码 1，
  `--loop` 会记录警告并等待下一轮；
- 多张有效卡只处理路径排序第一张；
- `--loop` 收到 `SIGTERM` 返回 0，`SIGINT` 返回 130；信号处理器只设置停止标志，
  等待阶段使用短分段休眠以尽快响应信号。

`--timeout` / `--interval` / `--verify-sample` 的 `NaN`、`Infinity`、非法字符、
负数、0 间隔或超大值会由参数解析直接报错（退出码 2）。

---

## 4. `inspect`：只读识别诊断

```bash
nasphotosync inspect [PATH] [--json] [--verbose]
```

不访问 NAS、不上传、不写数据库。

| 参数 | 说明 |
|---|---|
| `PATH` | 挂载点或盘符；不指定则枚举候选卷 |
| `--json` | 输出机器可读 JSON |
| `--verbose` | 输出更多诊断信息，如卡片标识 |

示例：

```bash
nasphotosync inspect
nasphotosync inspect /media/user/SD_CARD
nasphotosync inspect E:\
nasphotosync inspect --json
nasphotosync inspect /media/user/SD_CARD --json --verbose
```

输出会给出 strict / balanced / manual 三种识别结果和拒绝原因，并统计
jpg / raw / heif / video / 侧车文件数量；`media.include_videos: false` 时会
显示视频已被配置关闭。

---

## 5. `status`：查看账本状态

```bash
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
nasphotosync status --json
```

stdout 只输出一个 JSON 对象：

```json
{
  "status": "ok",
  "counts": {
    "total": 10,
    "processed": 8,
    "forgotten": 0,
    "present": 7,
    "missing": 1,
    "unknown_presence": 2
  },
  "segments": 3,
  "recent": [
    {
      "event": "uploaded",
      "time": "2026-12-01T09:12:30Z",
      "tz": "Asia/Shanghai",
      "name": "2026-12/20261201_171230_000_DSC_0001.JPG"
    }
  ],
  "detail": ""
}
```

- `status`：`ok` 或 `error`；
- `counts`：与人类可读输出相同的六个计数；
- `segments`：本地账本镜像段数量；
- `recent`：最近 10 条记录，`event` 为账本事件名，`time` 优先使用拍摄时间，
  缺失时回退事件时间，`tz`/`name` 可能为 `null`；
- `detail`：错误描述，成功时为空字符串。

SFTP 主机密钥缺失时仍输出 JSON：`status` 为 `error`，`detail` 说明原因，
退出码为 1；`counts`/`segments`/`recent` 来自本地缓存，未访问 NAS。

---

## 6. `ledger`：账本操作

### `ledger pull`

```bash
nasphotosync ledger pull [--force]
```

拉取 NAS 账本到本地镜像，并推送本地 outbox。`--force` 会重新下载所有远端段，
用于修复本地镜像。

### `ledger import`

```bash
nasphotosync ledger import --from-nas
```

扫描 NAS 上已有照片，生成 `adopted` 事件，把现有照片纳入账本。适合首次接管
一个已有照片目录。`local` 在进程内计算 SHA-256，并以 argv 列表（不经过
shell、路径前加 `--`）调用本机 `exiftool`；SFTP 通过远端 shell 调用
`sha256sum` 与 `exiftool`（远端路径必须为绝对 POSIX 路径，命令使用 `--`）；
`backend: webdav` 无远端 shell，会逐个流式下载候选文件到本地临时文件，计算
SHA-256 并用客户端解析 EXIF/容器时间，因此会产生全量下载流量，且本地临时
磁盘空间需足以容纳最大单文件。`ledger import --from-nas` 与
`audit --hash --adopt` 要求照片根目录为绝对路径（POSIX `/...` 或本地绝对
路径），不能以 `-` 开头或含控制字符，否则会拒绝执行。

### `ledger export`

```bash
nasphotosync ledger export --out FILE
```

把本地账本镜像的所有 `.jsonl` 段合并导出到一个文件，便于备份或分析。导出采用
流式读取、随机临时文件 + `fsync` + 原子替换，输出文件权限为 `0600`；符号链接
段会被跳过，输出路径若是符号链接只替换链接本身而不会写穿目标。为防御损坏或
被放大的本地镜像，导出对单段 16 MiB、总量 64 MiB、行数 1,000,000 与单行
1 MiB 设置上限；超限时返回退出码 1、清理临时输出并保留原目标文件，日志中
记录英文错误原因。

---

## 7. `rebuild`：从本地镜像重建缓存

```bash
nasphotosync rebuild
```

从本地账本镜像回放并重建 SQLite 缓存，然后尝试从 NAS 拉取最新段并校验远端
文件。即使远端不可达，本地回放仍会执行。

---

## 8. `reconcile`：目录对账

```bash
nasphotosync reconcile
```

扫描 NAS 照片目录，更新本地缓存中的 `present` / `missing` 状态。只列目录，
不读取文件内容，适合每天运行。

---

## 9. `audit`：账本审计

```bash
nasphotosync audit [--hash] [--adopt] [--media all|photos|videos] \
  [--since DATE] [--max-size SIZE]
```

| 参数 | 说明 |
|---|---|
| 无参数 | 列出账本段和状态 |
| `--hash` | 校验远端照片 SHA-256，检查缺失、内容变化和未登记文件；支持远端 shell 的后端在目标端计算，WebDAV 流式下载到客户端计算 |
| `--adopt` | 采纳通过过滤的未登记文件（通常与 `--hash` 一起用） |
| `--media` | `all`（默认）/ `photos` / `videos`；`photos` 包含 JPG/RAW/HEIF |
| `--since` | 只审计该日期之后修改的文件，例如 `2026-12-01` |
| `--max-size` | 跳过大于该大小的文件，例如 `4G`、`512M` |

过滤尽量在远端枚举/哈希前完成。`--adopt` 只采纳通过过滤的文件，被过滤
掉的账本位置会显示数量。`backend: webdav` 无服务端哈希，`--hash` 会流式下载
文件在客户端计算（产生下载流量）；与 `--adopt` 合用时每个候选文件只下载一次
（临时磁盘需容纳最大单文件），仅未登记文件额外在本地解析元数据。

示例：

```bash
nasphotosync audit
nasphotosync audit --hash
nasphotosync audit --hash --adopt
nasphotosync audit --hash --media videos --max-size 4G
nasphotosync audit --hash --media photos --since 2026-12-01
```

---

## 10. `restore`：允许重新上传

```bash
nasphotosync restore HASH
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
| 1 | 同步失败、锁被占用或锁路径不可用 |
| 2 | 参数/配置/环境错误（如目标后端配置非法，或 `watch` 缺少 OpenSSH 命令、缺少 WebDAV extra 或 WebDAV 离线配置非法） |
| 3 | `watch --timeout` 到期 |
| 130 | 用户按下 Ctrl+C |

### `inspect`

| 退出码 | 含义 |
|---|---|
| 0 | 至少有一个卷被识别为相机卡 |
| 1 | 没有识别到相机卡 |
| 2 | 路径不存在或配置加载失败 |

### `preview`

| 退出码 | 含义 |
|---|---|
| 0 | 预览成功，包括空相机卡 |
| 1 | 非相机卡、找不到挂载点或本地读取错误 |
| 2 | 参数冲突（`DEVICE` 与 `--mount-point` 同时指定） |

### 维护命令

`status`、`ledger`、`rebuild`、`reconcile`、`audit`、`restore`、`ignore`
通常返回：

| 退出码 | 含义 |
|---|---|
| 0 | 成功 |
| 1 | 锁被占用或锁路径不可用、NAS 不可达、SFTP 的 `known_hosts` 缺少主机密钥等运行失败 |
| 2 | 参数错误、目标后端配置非法、缺少 WebDAV extra，或当前后端不支持某项必需能力 |

---

## 13. 锁与并发

- `sync` 使用非阻塞锁：udev 触发遇到其他任务会良性跳过并返回 0；手动运行
  返回 1；
- `watch` 只在真正同步时加锁；
- 维护命令使用阻塞锁，会等待当前同步结束后执行；
- POSIX 下锁父目录在加锁时收紧为 `0700`；锁文件以 `O_NOFOLLOW` 打开并校验为
  当前用户所有的普通文件，权限为 `0600`；符号链接或不可用锁路径会安全失败，
  以可读错误返回非零状态且不输出堆栈；
- 当前版本不支持多卡并发或队列。

---

## 14. 日志

- `watch` 和手动 `sync` 写入 `logging.file`；
- udev 和 systemd timer 同时写入 journal；
- 人类可读输出与日志中的文件名、路径、EXIF 文本和错误信息会把控制字符
  （ESC、换行、回车、制表符、NUL 等）转义为 `\x1b`、`\n`、`\r`、`\t`、
  `\x00` 等可见序列，普通路径保持可读，避免伪造日志或污染终端；
- exifread 调试日志会过滤 GPS 坐标以及序列号、所有者、作者、版权等敏感
  EXIF 字段；
- `--json` 输出始终是合法 JSON，控制字符使用标准 JSON 转义（如
  `\u001b`、`\n`），解析后恢复原始文本。

```bash
tail -f ~/.local/share/nas-photosync/logs/nasphotosync.log
sudo journalctl -u nas-photosync-trigger@* -f
```

---

## 15. `config`：生成与迁移配置

```bash
nasphotosync config init --profile client-sftp
nasphotosync config init --profile client-local
nasphotosync config init --profile client-webdav
nasphotosync config init --profile nas-docker
nasphotosync config migrate --dry-run
nasphotosync config migrate --write
```

`config init` 生成 v2 模板；已有文件默认不覆盖，使用 `--force`。配置保存采用
同目录随机临时文件 + `fsync` + 原子替换，POSIX 下配置文件为 `0600`、配置目录为
`0700`；`--force` 保存失败时保留原配置，`config.yaml` 为符号链接时只替换链接
本身。`config migrate` 会把旧版配置写回 v2，并清理已废弃的 `source.policy`、
`audit.hash_mode`、`destination.smb` / `destination.ftp` 占位，同时保留
`0600` 的 `config.yaml.bak`。

---

## 16. `doctor`：配置与目标端预检

```bash
nasphotosync doctor
nasphotosync doctor --json
nasphotosync doctor --offline
```

`doctor` 检查配置版本、目标后端、照片/账本目录、状态与缓存目录、源设备
路径、主机标识和 `hooks.commands` 配置。POSIX 下还会检查配置、配置目录、状态
与缓存目录以及数据库/清单文件（`database_permissions`、
`manifest_permissions`）的权限（文件应无 group/other 位、目录应为 `0700` 或
更严格）、属主是否当前用户、是否为符号链接；过宽权限、属主不匹配或符号链接
报告 warning。
`backend: webdav` 还会检查
`destination.webdav` 配置、用户名/密码文件、CA/TLS 组合、`httpx` extra 与
安全开关（`verify_tls: false` 或明文 HTTP 会报告 warning），在线模式再报告
脱敏后的可达性或认证原因。`--offline` 不连接目标端，适合容器健康检查。

退出码：`0` 表示无 error（允许 warning），`1` 表示存在 error。

---

## 17. `verify-card`：只读核验卡片备份

```bash
nasphotosync verify-card [PATH] [选项]
```

不指定路径时自动枚举候选卷；只有恰好一张相机卡时才继续，多张卡会要求显式
指定。命令只读取卡和账本，不写入、不删除、不格式化、不上传、不卸载。

| 参数 | 说明 |
|---|---|
| `PATH` | 挂载点或盘符；省略时自动识别唯一一张相机卡 |
| `--quick` | 只使用本地清单中曾完整校验且元数据未变的条目；最高只给 `likely_safe` |
| `--offline` | 不访问 NAS，只使用本地账本缓存；最高只给 `likely_safe` |
| `--strict-ignored` | 把显式 `ignore` 的文件也视为未备份；默认放行 |
| `--json` | stdout 输出机器可读 JSON |
| `--verbose` | 人类可读输出列出全部问题条目；默认每类最多 20 条 |

示例：

```bash
nasphotosync verify-card
nasphotosync verify-card /run/media/user/3465-6432
nasphotosync verify-card --json
nasphotosync verify-card --quick
nasphotosync verify-card --offline
nasphotosync verify-card --strict-ignored
```

人类可读输出会给出：

- 同步范围内的照片/视频数量；
- 已备份、未上传、已忘记、已忽略、NAS 上缺失、远端大小不一致、超出范围、
  无法读取等计数；
- 侧车文件、视频配置、未推送 outbox 以及未重新计算 NAS 内容哈希的警告；
- 最终结论：`SAFE TO FORMAT`、`LIKELY SAFE`、`NOT SAFE`、`INCOMPLETE` 或
  `ERROR`。

### 结论与退出码

| 退出码 | 含义 |
|---|---|
| 0 | `safe`：同步范围内的受支持媒体都已按账本存在于 NAS |
| 1 | `likely_safe` / `not_safe` / `incomplete` / `error` |
| 2 | 参数、路径、多卡歧义、目标后端配置非法等用法/配置错误 |

只有 `safe` 返回 0；`--quick` 和 `--offline` 即使没有发现故障也返回 1，
因为它们是有限结论。请把 `safe` 理解为“可以格式化”的唯一自动判定。

范围说明：

- 只覆盖同步扫描范围（通常是 `DCIM`）内的受支持媒体；
- `DCIM` 外的受支持媒体会报 `out_of_scope` 并阻止 `safe`；
- 侧车文件只统计和警告，不阻止 `safe`；
- `ignored` 文件默认视为用户已决定不备份，不阻止 `safe`；需要严格时加
  `--strict-ignored`；
- **确认强度区分**：默认模式现场对卡上内容计算完整 SHA-256；在线核验对 NAS
  端只做“远端大小确认”（位置存在且大小匹配），不重新计算 NAS 端内容哈希
  （即不做“内容哈希确认”），在线结果会带 `remote_content_not_hashed` 警告，
  JSON 中 `remote.content_hashed` 为 `false`；`--quick` 与在线模式都不会下载
  全部 NAS 内容做内容哈希校验。需要内容一致性检查时可运行
  `nasphotosync audit --hash`（同样需可信 NAS 前提，且不能防御被攻陷 NAS）；
- `--quick` 只使用本地清单中 `verified_ts` 有效（且未超过
  `fast_skip.verified_ttl_days`）的条目；同大小同 mtime 的内容替换可能骗过
  `--quick`，最终确认请运行默认 full 模式；
- `safe` 只表示“与当前 NAS 账本及目录状态一致”，**被攻陷的 NAS 可以同时伪造
  账本、`.sha256` 边车和同大小文件**，因此不提供独立于 NAS 的可信备份证明；
- `--quick` 时若清单数据库/边车/父目录权限或属主异常（可恢复异常会隔离重建
  为全新空清单并作废伪造条目）会拒绝信任清单并给出
  `manifest_permissions_untrusted` 警告；若本地账本缓存（`cache.db`/WAL/SHM）
  权限异常或 schema 非受控则给出 `ledger_cache_permissions_untrusted` 并回退为
  未验证，整体为 `incomplete`/`unverified`；
- 在线核验使用严格拉取：即使配置 `ledger.verify_segments: false` 也强制校验
  账本段边车；缺失或校验失败时返回 `incomplete`。

### 17.1 机器可读输出（`verify-card --json`）

```bash
nasphotosync verify-card --json
```

stdout 只输出一个 JSON 对象，关键字段：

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

`status` 取值：`safe`、`likely_safe`、`not_safe`、`incomplete`、`error`。
`issues` 只包含非 `backed_up` 的文件，字段包括 `path`、`size`、`kind`、
`state`、`hash`、`ledger_state`、`ledger_event`、`nas_names` 和 `detail`。
示例只列出关键字段；实际 JSON 还包含 `card_id`、`identity_source`、
`card_reliable`、`remote_checked`、`offline`、`strict_ignored`、`manifest`、
`sidecars`、`outbox_pending` 等字段；`remote.content_hashed` 固定为 `false`，
表示只做了远端大小确认、没有做远端内容哈希确认。JSON 字段名和状态值永不
翻译。

---

## 18. `system`：Linux 系统集成

在没有仓库目录的 PyPI 安装环境中安装/卸载 udev 规则与 systemd 单元。仅支持
Linux；写操作需要 root，`--dry-run` 允许普通用户预览。

由于 `sudo` 可能重置 `PATH`，建议显式传入当前用户的命令路径：

```bash
sudo "$(command -v nasphotosync)" system install-udev
```

| 子命令 | 作用 |
|---|---|
| `system status` | 显示受管规则/单元、automount helper 与 drop-in 是否已安装，以及可执行文件路径 |
| `system install-udev` | 安装 udev 规则与触发服务；`--automount` 同时启用只读自动挂载和同步后自动卸载 |
| `system uninstall-udev` | 移除 udev 规则、触发服务与 automount drop-in |
| `system install-timers` | 安装并启用每日对账、每周审计 timer |
| `system uninstall-timers` | 停止、禁用并移除 timer |

常用选项：

| 参数 | 说明 |
|---|---|
| `--user USER` | `install-*` 的服务运行用户；默认 `SUDO_USER` |
| `--executable PATH` | `install-*` / `status` 使用的 `nasphotosync` 绝对路径；默认自动查找 |
| `--dry-run` | `install-*` / `uninstall-*` 只显示将写入或移除的文件与命令 |
| `--automount` | 仅 `install-udev`：同时安装 root 所有的受保护 helper 与 `nas-photosync-trigger@.service.d/50-automount.conf` drop-in |

行为：

- 重复安装是幂等的，内容相同的文件不会重写；
- 内容不同时先保存 `<文件名>.bak.<时间戳>` 备份；
- `install-udev --automount` 会安装 root 所有的独立 helper
  `/usr/libexec/nas-photosync/nas-photosync-udev-helper`（目录/文件 0755），并在
  同步前以 root、干净 `PATH=/usr/sbin:/usr/bin:/sbin:/bin` 将候选 USB/mmc 分区
  只读挂载到 `/run/nas-photosync/mnt/<设备名>`，在服务退出时自动卸载；换卡不
  需要改 fstab；drop-in 的 root 前缀不执行用户可写目录中的 Python；
- 不带 `--automount` 重装会保留已有安全 drop-in 与 helper；若检测到旧版
  `system udev-mount`/`udev-unmount` 或用户可写 CLI 路径的 drop-in，会自动安装
  受保护 helper 并重写 drop-in（旧内容备份为 `.bak.<时间戳>`）；安全的自定义
  drop-in 保持不变；`uninstall-udev` 会清理它们（以及空目录）；
- 模板渲染拒绝换行/NUL/控制字符并把 `%` 转义为 `%%`；渲染和写入使用随机临时
  文件原子替换；
- automount 模式下建议配置 `source.eject: never`，卸载由服务生命周期负责；
- 卸载只删除本工具管理的固定路径，不删除配置、账本或照片；
- 渲染后的服务使用已安装命令的绝对路径，不依赖仓库或 `.venv`；
- 失败返回 1；平台、权限或参数错误返回 2。

---

## 19. `preview`：本地目标路径预览

```bash
nasphotosync preview [DEVICE] [选项]
```

完全离线的本地预览：不访问 NAS、不构建目标后端、不要求 OpenSSH 或 WebDAV
extra/密码文件/host key；不哈希、不上传、不写清单、账本、outbox 或缓存业务
数据（发现缓存权限异常时仅写入内部不可信隔离标记并降级为不使用该缓存），
不卸载卡片，也不播放声音、发送通知或触发外部钩子。

| 参数 | 说明 |
|---|---|
| `DEVICE` | 设备名称，如 `sda1`；使用 balanced 识别，只处理该设备 |
| `--mount-point PATH` | 显式指定挂载点（manual 策略），跳过卷枚举 |
| `--full-hash` | 忽略本地快速跳过，把所有照片作为候选预览（不计算哈希） |
| `--no-fast-path` | 等价于 `--full-hash` |
| `--json` | stdout 输出机器可读 JSON；日志仍写 stderr 和日志文件 |

不指定设备或挂载点时自动枚举候选卷并使用 strict 策略，与 `sync` 一致。
`DEVICE` 与 `--mount-point` 不能同时指定。

示例：

```bash
nasphotosync preview
nasphotosync preview sda1
nasphotosync preview --mount-point /media/user/SD_CARD
nasphotosync preview --mount-point E:\
nasphotosync preview --json
```

输出包含挂载点、卡片标识、本地缓存/清单是否可用、快速跳过分类统计、
source → target 预览（默认最多显示 100 条）和目标目录汇总。它只读取本地
已有的 `cache.db` 与 `manifest.db`；两者缺失或损坏时不会创建或修复，而是
降级为“全部候选”并给出 warning。由于没有拉取 NAS 最新账本，分类结果只是
本地状态估计，候选数量可能比在线同步时更多。

与 `sync --dry-run` / `watch --dry-run` 的区别：

| 命令 | 访问 NAS | 说明 |
|---|---|---|
| `preview` | 否 | 完全本地、只读；离线或 NAS 不可达时使用 |
| `sync --dry-run` / `watch --dry-run` | 是（只读） | 在线预演：读取最新账本并检查目标可写；不向 NAS 写入，不哈希/上传/写清单 |

### 19.1 机器可读输出（`preview --json`）

stdout 只输出一个 JSON 对象：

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
    "processed_hashes": 1790,
    "manifest_available": true,
    "manifest_initialized": true
  },
  "counts": {"total": 737, "trusted": 737, "candidate": 0, "l0": 737, "l1": 0},
  "candidates": [],
  "warnings": [],
  "detail": ""
}
```

`status` 取值：`success`、`no_photos`、`not_camera_card`、`mount_not_found`、
`error`。`warnings` 是稳定英文 code（如 `local_cache_missing`、
`manifest_missing`、`manifest_uninitialized`），永不翻译；`candidates` 包含
全部候选（不按人类输出的 100 条截断），字段为 `source`、`target`、`size`。
JSON 字段名、状态值、warning code 与退出码永不翻译。

---

**相关**：[用户文档入口](README.md) · [命令参考](commands.md) · [配置参考](configuration.md) · [故障排查](troubleshooting.md)
