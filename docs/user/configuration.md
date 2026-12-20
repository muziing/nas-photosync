# 配置参考

> 文档类型：配置字段参考
> 状态：当前（v2）
> 适用平台：Linux / Windows
> 最后更新：2026-12-19

本页是 NAS PhotoSync **v2** 配置文件的权威说明。v2 按 `source` /
`destination` / `transfer` / `state` / `cache` / `feedback` / `hooks` 分组；
旧版配置会在内存中迁移，并建议执行 `nasphotosync config migrate --write` 写回。

平台安装步骤见 [`install-nas.md`](install-nas.md)、
[`install-linux-desktop.md`](install-linux-desktop.md)、
[`install-linux-headless.md`](install-linux-headless.md)、
[`install-windows.md`](install-windows.md)。

---

## 1. 配置文件位置

| 平台 | 默认路径 |
|---|---|
| Linux | `~/.config/nas-photosync/config.yaml` |
| Windows | `C:\Users\<用户名>\.config\nas-photosync\config.yaml` |

首次运行会自动创建配置。也可以显式指定：

```bash
nasphotosync --config ~/nas-photosync.yaml watch
nasphotosync watch --config ~/nas-photosync.yaml
```

生成模板：

```bash
nasphotosync config init --profile client-sftp
nasphotosync config init --profile client-local
nasphotosync config init --profile client-webdav
nasphotosync config init --profile nas-docker
```

迁移旧配置：

```bash
nasphotosync config migrate --dry-run
nasphotosync config migrate --write
```

迁移会保留 `config.yaml.bak`。

在 POSIX 下，配置目录会收紧为 `0700`，配置文件与迁移备份为 `0600`；保存配置
使用同目录随机临时文件、`fsync` 与原子替换，`config init --force` 保存失败时
保留原配置，配置路径是符号链接时只替换链接本身而不会写穿目标。状态、缓存、
outbox、journal 与日志目录初始化时也会收紧为 `0700`，其中的 SQLite/WAL/SHM、
manifest、`host_id`、账本段/边车、outbox、journal、缓存照片与日志文件为 `0600`。
已有配置对 group/other 可读时，加载会告警并尽力收紧到 `0600`；只读挂载等无法
收紧的情况只告警并继续加载。Windows 不应用 POSIX 权限位语义。

---

## 2. 最小配置

### 2.1 通过 SSH/SFTP 上传（默认）

```yaml
config_version: 2

destination:
  backend: sftp
  photos_root: "/volume1/Photos"
  ledger_root: "/volume1/.nas-photosync/ledger"
  sftp:
    host: "192.168.1.10"
    port: 22
    username: "photos"
    key_path: "~/.ssh/id_ed25519"
    known_hosts: "~/.ssh/known_hosts"

photos:
  layout: flat

timezone: "Asia/Shanghai"
```

### 2.2 本地目录或已挂载共享目录

```yaml
config_version: 2

destination:
  backend: local
  local:
    photos_dir: "/mnt/nas/Photos"
    ledger_dir: "/mnt/nas/.nas-photosync/ledger"

photos:
  layout: flat
```

`local` 后端适用于：

- 程序直接运行在 NAS 上；
- Docker 把照片/账本目录 bind mount 到容器；
- 操作系统已经挂载的 SMB/WebDAV/NFS 共享目录。

---

## 3. 加载与迁移规则

- 配置文件是 YAML；
- 加载时与内置 v2 默认值深度合并，缺少字段自动补齐；
- 检测到旧版顶层键（`nas`、`photos`、`ledger`、`storage`、`database`、
  `performance`、`upload` 等）时，会在内存中迁移并记录 warning；
- 迁移只发生在内存；需要写回时执行 `nasphotosync config migrate --write`；
- 多数非法值会回退默认值并记录 warning；`watch` 参数非法会报错退出，
  `hooks.commands` 中任意字段非法的条目会被整条禁用并记录 warning；
- 数值字段拒绝 `NaN`/`Infinity`、转换溢出和明显超大值：`watch` 相关秒数配置
  直接报错退出（退出码 2），其他浮点/秒数/音量配置回退默认值并记录 warning；
  整数配置上限为 `2147483647`，浮点秒数上限为 10 年（`315360000` 秒）；
- 修改配置后下一次运行即生效，不需要重新安装。

### 3.1 v1 → v2 迁移表

| 旧字段 | 新字段 |
|---|---|
| `nas.*` | `destination.sftp.*` |
| `photos.root` | `destination.photos_root` |
| `photos.layout` | `photos.layout` |
| `ledger.remote_path` | `destination.ledger_root` |
| `ledger.local_dir` | `state.ledger_dir` |
| `ledger.outbox_dir` | `state.outbox_dir` |
| `ledger.host_id` / `verify_segments` / `segment_max_events` | `ledger.*` |
| `storage.eject_after_sync` | `source.eject` |
| `watch.*` | `source.watch.*` |
| `performance.use_local_cache` | `transfer.strategy`（`stage` / `direct`） |
| `performance.cache_*` | `cache.*` |
| `database.path` | `state.database` |
| `database.manifest_path` | `state.manifest` |
| `upload.*` | `transfer.*` |
| `sound.*` / `notifications.*` | `feedback.sound.*` / `feedback.notifications.*` |
| — | `config_version: 2` |

---

## 4. `destination`：目标端

| 字段 | 默认值 | 说明 |
|---|---|---|
| `destination.backend` | `sftp` | `sftp` / `local` / `webdav`（WebDAV 需安装 `nas-photosync[webdav]`）；不支持原生 `smb` / `ftp` |
| `destination.photos_root` | `/volume1/Photos` | 远程后端使用的 NAS 照片根目录 |
| `destination.ledger_root` | `/volume1/.nas-photosync/ledger` | 远程后端使用的 NAS 账本目录 |

### 4.1 `destination.local`

| 字段 | 默认值 | 说明 |
|---|---|---|
| `destination.local.photos_dir` | `""` | 本地/容器内照片目录 |
| `destination.local.ledger_dir` | `""` | 本地/容器内账本目录 |

`backend: local` 时优先使用这两个目录；为空时回退到 `photos_root` /
`ledger_root`。建议显式填写，避免容器路径与 NAS 逻辑路径混淆。

`destination.photos_root`（远程后端）与 `destination.local.photos_dir`
（`local` 后端）在 `ledger import --from-nas` 与 `audit --hash --adopt` 中必须
是绝对路径（POSIX `/...` 或本地绝对路径），不能以 `-` 开头或包含控制字符/
NUL；`local` 的 `exiftool` 通过 argv 列表调用且路径前带 `--`，SFTP 的远端
shell 命令同样要求绝对 POSIX 路径并使用 `--`。

### 4.2 `destination.sftp`

| 字段 | 默认值 | 说明 |
|---|---|---|
| `destination.sftp.host` | `YOUR_NAS_HOST` | NAS 主机名或 IP；不能以 `-` 开头，不能含空白、控制字符或 `/`、`\`、`@` |
| `destination.sftp.port` | `22` | SSH 端口；必须是 1–65535 的整数（拒绝布尔、浮点、字符串、越界值与空值） |
| `destination.sftp.username` | `YOUR_NAS_USER` | SSH 用户名；不能以 `-` 开头，不能含空白、控制字符或 `/`、`\`、`@`、`:` |
| `destination.sftp.key_path` | `~/.ssh/id_ed25519` | 私钥路径 |
| `destination.sftp.known_hosts` | `~/.ssh/known_hosts` | 主机密钥文件 |
| `destination.sftp.strict_host_key_checking` | `true` | 必须保持 `true`；显式 `false` 会被拒绝（`doctor` 与 `watch` 预检报错），非布尔值或空值回退 `true` 并告警 |
| `destination.sftp.batch_mode` | `true` | 必须保持 `true`（禁止交互式密码提示）；显式 `false` 会被拒绝，非布尔值或空值回退 `true` 并告警 |

POSIX 下 SSH 连接复用的控制套接字默认放在 `$XDG_RUNTIME_DIR/nas-photosync`
（权限 `0700`，路径含 `%C`）；目录缺失或不可用时回退到临时目录下按用户 UID
隔离的 `0700` 目录。Windows 不使用 SSH 连接复用。

### 4.3 `destination.webdav`

原生 WebDAV 后端通过 HTTP/HTTPS 直接上传照片并同步账本，适合只开放 WebDAV
而不开放 SSH/SFTP 的 NAS。需要安装可选依赖 `nas-photosync[webdav]`：

```bash
uv tool install 'nas-photosync[webdav]'
pipx install 'nas-photosync[webdav]'
pip install 'nas-photosync[webdav]'
```

升级时请继续使用带 `[webdav]` 的安装命令（或 `--force` 重新安装），避免可选
依赖被移除。容器内使用该后端需用 `--build-arg WITH_WEBDAV=1` 自行构建镜像，
见 [`install-nas-docker.md`](install-nas-docker.md) 第 4.3 节。基础安装不包含
`httpx`，仍可正常使用 `sftp` / `local`、
`--help`、`config init` 与 `doctor --offline`；缺失 extra 时 WebDAV 命令会给出
安装提示并退出。

最小配置示例（也可用 `config init --profile client-webdav` 生成）：

```yaml
destination:
  backend: webdav
  photos_root: "/Photos"
  ledger_root: "/.nas-photosync/ledger"
  webdav:
    url: "https://192.168.1.10:5006"
    username: "your-nas-user"
    password_file: "~/.config/nas-photosync/webdav.pass"
    verify_tls: true
    ca_file: ""
    tls_server_name: ""
    allow_insecure_http: false
    auth: "auto"
    case_sensitive: true
    use_env_proxy: false
```

| 字段 | 默认值 | 说明 |
|---|---|---|
| `destination.webdav.url` | `""` | WebDAV 根地址，必须是 `https://`；可带路径前缀；`http://` 需显式开启 `allow_insecure_http` |
| `destination.webdav.username` | `""` | WebDAV 用户名 |
| `destination.webdav.password_file` | `""` | 密码文件路径；只保存单行密码，POSIX 下必须 `chmod 600`；拒绝符号链接、属主不符与权限过宽的文件 |
| `destination.webdav.verify_tls` | `true` | 校验服务端 TLS 证书与主机名；关闭会产生告警，不推荐 |
| `destination.webdav.ca_file` | `""` | 可选：自签证书或私有 CA 的 PEM 文件路径 |
| `destination.webdav.tls_server_name` | `""` | 可选：证书 SAN 与访问地址不一致时指定校验与 SNI 主机名；仅 `verify_tls: true` 时允许设置 |
| `destination.webdav.allow_insecure_http` | `false` | 是否显式允许明文 HTTP |
| `destination.webdav.auth` | `auto` | `auto` / `basic` / `digest`；`auto` 根据 401 挑战协商并缓存 |
| `destination.webdav.case_sensitive` | `true` | 目标路径是否大小写敏感 |
| `destination.webdav.use_env_proxy` | `false` | 是否使用环境变量代理 |

安全配置要点：

- 密码只放在 `password_file`，不要写进 YAML、命令行或日志。文件内容为单行
  密码，POSIX 下权限包含 group/other 位会直接报错，请执行 `chmod 600`；
  Windows 跳过权限位检查，只需创建单行密码文件。POSIX 下可这样生成：

  ```bash
  mkdir -p ~/.config/nas-photosync
  read -rsp 'WebDAV password: ' WEBDAV_PASSWORD; echo
  (umask 077; printf '%s\n' "$WEBDAV_PASSWORD" \
    > ~/.config/nas-photosync/webdav.pass)
  unset WEBDAV_PASSWORD
  chmod 600 ~/.config/nas-photosync/webdav.pass
  ```
- 推荐保持 `verify_tls: true`。自签证书可导出 PEM 填到 `ca_file`。如果证书
  SAN 只包含 NAS 主机名（例如 `nas-host`），而 `url` 使用 IP（例如
  `https://192.168.1.10:5006`），同时设置 `tls_server_name: "nas-host"`：
  TCP 仍连接 IP，证书校验与 SNI 使用该主机名，不需要修改系统 `hosts`。证书
  续期后请更新 `ca_file`。
- `verify_tls: false` 会跳过证书校验并在运行时告警，仅作为显式降级；明文
  `http://`（例如 `http://192.168.1.10:5005`）默认拒绝，必须显式设置
  `allow_insecure_http: true`，密码会明文传输，不推荐。
- `use_env_proxy` 默认为 `false`，避免局域网 NAS 请求误走系统或 Clash 代理；
  只有确实需要 HTTP 代理时才开启。
- `url` 可包含路径前缀，`photos_root` / `ledger_root` 是相对该 URL 根的逻辑
  绝对路径；路径按段进行 UTF-8 URL 编码，包含 `.` / `..` 的路径会被拒绝。
- 与 `sftp` / `local` 使用相同的照片布局与账本格式，可以共用同一组照片和
  账本目录。

能力与限制：

- WebDAV 没有服务端 SHA-256：同名冲突复用、`transfer.verify.mode: hash/sample`
  与 `audit --hash` 会在客户端流式下载文件计算哈希，产生额外下载流量；
  默认的 `size` 校验只查询远端大小。
- WebDAV 没有远端 fsync，落盘持久性由服务端负责。
- WebDAV 不支持远端 shell：`ledger import --from-nas` 与
  `audit --hash --adopt` 由客户端逐个流式下载文件计算哈希并解析元数据，
  需要额外下载流量和足以容纳最大单文件的本地临时磁盘空间。
- 原子不覆盖依赖服务端 `MOVE Overwrite: F`（放置前还会先检查目标是否存在）；
  服务端不支持 MOVE 时上传会安全失败，不会回退为覆盖写。当前为单连接顺序
  上传，不承诺并行吞吐。
- 单文件上传沿用 `transfer.timeout.*`；元数据查询与流式下载使用客户端内置的
  连接/读空闲超时，不限制持续有数据进展的长传输。

### 4.4 不支持的 SMB/FTP 后端

NAS PhotoSync 不提供原生 SMB/FTP 后端，也不再保留配置占位；`destination.backend`
写 `smb` 或 `ftp` 会明确报错。需要 SMB/NFS 时，在操作系统层挂载共享目录后
使用 `backend: local`；NAS 不支持或不想开启 SSH 时，优先使用原生
`backend: webdav`，它已覆盖绝大多数 NAS 的无 SSH 场景。

---

## 5. `source`：相机卡与触发

| 字段 | 默认值 | 说明 |
|---|---|---|
| `source.mount_point` | `""` | 显式挂载点；空表示自动发现 |
| `source.scan_roots` | `[]` | 额外扫描根目录，例如 `["/cards"]` |
| `source.discovery` | `auto` | `auto` / `lsblk` / `fs` |
| `source.eject` | `auto` | `auto` / `always` / `never` |
| `source.card_id` | `auto` | `auto` / `off` |

`source.discovery`：

- `auto`：优先块设备枚举，失败时回退默认目录；
- `lsblk`：只使用 Linux 块设备枚举；
- `fs`：只扫描 `scan_roots` 与平台默认目录，适合容器/NAS。

`source.scan_roots` 与 `source.discovery` 用于容器/NAS 场景；`source.watch.loop`
启用后，`watch` 会在每次同步后等待卡片移除并继续等待下一张卡。

> 识别策略由命令入口决定：udev 使用 `strict`，`watch` 自动枚举使用
> `balanced`，显式 `--mount-point` 使用 `manual`，`sync` 无设备时使用
> `strict`、显式设备使用 `balanced`。历史配置中的 `source.policy` 已废弃并会
> 被忽略，加载时记录告警，可用 `nasphotosync config migrate --write` 清理。
> 详见 [`supported-cards.md`](supported-cards.md)。

`source.eject`：容器、NAS 本机和网络共享场景建议设为 `never`。无头服务器
使用 `system install-udev --automount` 时也建议设为 `never`，因为挂载和卸载
由 systemd 服务生命周期负责；即使 `source.eject` 为 `never`，服务仍会在退出时
卸载 helper 自己创建的挂载。程序不访问 NAS 的非相机卡和空卡同样会由服务清理
自动挂载。

`source.card_id: off` 会跳过块设备 UUID 读取，代价是快速跳过完全失效、
每次插卡都全量哈希。容器场景应优先只读挂载 `/run/udev` 以保留卡片标识；
只有在容器完全读不到 UUID 时才使用 `off`（详见
[`install-nas-docker.md`](install-nas-docker.md) 第 2 节）。

> YAML 1.1 会把未加引号的 `off` / `no` 解析成布尔值。配置解析器会把
> `False` 当作 `off`、`True` 当作 `on` 处理，所以 `card_id: off` 与
> `card_id: "off"` 等价；对 `feedback.sound.mode`、
> `feedback.notifications.mode`、`transfer.verify.mode`、
> `transfer.remote_fsync` 等取值含 `off` 的字段同样适用。

### 5.1 `source.watch`

| 字段 | 默认值 | 说明 |
|---|---|---|
| `source.watch.poll_interval_sec` | `1.0` | 轮询间隔 |
| `source.watch.settle_sec` | `2.0` | 识别到卡后的稳定等待 |
| `source.watch.timeout_sec` | `0` | 等待超时；`0` 表示无限 |
| `source.watch.loop` | `false` | 是否常驻循环（容器推荐 `true`） |
| `source.watch.loop_interval_sec` | `10.0` | 循环空闲间隔 |
| `source.watch.removed_settle_sec` | `5.0` | 卡移除确认时间 |

`source.watch.*` 的秒数字段必须是有限数值且不超过 10 年（`315360000` 秒）；
`poll_interval_sec` 必须大于 0，其余字段不得为负。`NaN`、`Infinity`、非法
字符串、负数或超大值会使 `watch` 在启动前报错并以退出码 2 结束，不会静默接受
异常间隔。

---

## 6. `transfer`：上传与校验

| 字段 | 默认值 | 说明 |
|---|---|---|
| `transfer.strategy` | `auto` | `auto` / `stage` / `direct` |
| `transfer.verify.mode` | `size` | `off` / `size` / `hash` / `sample` |
| `transfer.verify.sample_percent` | `10` | `sample` 模式的哈希百分比 |
| `transfer.timeout.mode` | `auto` | `auto` / `fixed` |
| `transfer.timeout.base_sec` | `300` | 基础预算或固定超时 |
| `transfer.timeout.min_speed_mib_s` | `2.0` | 自动模式的吞吐下限 |
| `transfer.timeout.max_sec` | `21600` | 自动模式的单文件上限 |
| `transfer.rename.timeout_sec` | `60` | 单次远端最终放置/改名尝试的超时（秒）；必须为正数 |
| `transfer.rename.retries` | `1` | 改名失败后的额外重试次数；非负整数，`0` 表示不重试 |
| `transfer.rename.retry_backoff_sec` | `1.0` | 每次改名重试前的固定等待（秒）；非负，`0` 表示立即重试 |
| `transfer.temp.max_age_hours` | `72` | 远端 `.temp` 清理阈值 |
| `transfer.remote_fsync` | `auto` | `auto` / `off` |
| `transfer.require_atomic_rename` | `true` | 要求目标端原子不覆盖放置；不满足时拒绝运行 |

> `transfer.verify.mode: auto` 已废弃，不再按 `off` 静默处理；配置为 `auto`
> 时加载会告警并回退到默认的 `size` 校验。需要其他校验强度时请明确写
> `off`、`size`、`hash` 或 `sample`。

说明：

- `strategy: stage`：先复制到本地 SSD 缓存，再上传；
- `strategy: direct`：在卡上计算哈希后直接上传；
- `strategy: auto`：当前等同于 `stage`；单个候选文件超过本地缓存有效上限时，
  本次运行会自动切换为直传；
- 所有目标后端都支持 `verify.mode: hash` 与 `sample`：`local` 与 SFTP 在目标端
  计算 SHA-256，WebDAV 通过流式下载到客户端计算（会产生额外下载流量与耗时）；
- `verify.mode: size` 只能发现截断或空文件；
- `require_atomic_rename: true` 时，目标端不支持原子不覆盖会拒绝运行并返回
  `target_unsupported`，避免退化为可能覆盖的安全语义；设为 `false` 时允许
  降级继续上传，并在日志中记录告警（现有 `local`、`sftp`、`webdav` 后端
  均支持）；
- `transfer.rename.*` 控制照片最终放置（SFTP `ln`/`mv -n`、WebDAV
  `MOVE Overwrite: F`）的超时与重试；`local` 后端是本地文件系统硬链接，
  不受该策略影响。SFTP 超时/非零退出、WebDAV 超时/断连/408/429/5xx 后先探测
  最终与临时文件的状态，只有确认临时文件仍在且最终文件不存在时才重试；
  最终文件已存在时绝不覆盖，继续走冲突复用或哈希后缀。重试耗尽会尽力清理
  临时文件并让该照片失败（不写账本），下次同步重新上传；若最终文件实际已
  存在，则通过冲突复用或哈希后缀恢复。非法取值会告警并回退默认值。
  账本段写入（覆盖式替换）不适用该重试策略。

校验方式：

| 取值 | 行为 | 成本 |
|---|---|---|
| `off` | 只看传输命令退出码 | 最低 |
| `size` | 比较目标文件大小（默认） | 低 |
| `hash` | 校验远端文件 SHA-256：`local`/SFTP 在目标端计算，WebDAV 流式下载到客户端计算 | 最高 |
| `sample` | 全部比大小，按比例哈希 | 中 |

---

## 7. `ledger`、`state` 与 `cache`

### 7.1 `ledger`

| 字段 | 默认值 | 说明 |
|---|---|---|
| `ledger.host_id` | `""` | 主机标识；空则自动生成；非空必须匹配 `[A-Za-z0-9._-]{1,64}` 且不能为 `.`/`..` |
| `ledger.verify_segments` | `true` | 普通拉取时校验 `.sha256`；严格拉取（如 `verify-card`）始终强制校验并忽略 `false` |
| `ledger.segment_max_events` | `500` | 单段最大事件数 |

非空的 `ledger.host_id` 会用作 outbox、journal、远端账本子目录和临时文件
前缀的路径组件，只接受 1–64 位字母、数字、`.`、`_`、`-`，不能是 `.` 或
`..`；非法配置会直接报错，YAML `null` 视为未配置（自动生成），其他非字符串
类型会报错。已有本地 `host_id` 文件内容非法、为空或不可读时会记录告警并重新
生成合法标识；重新生成后旧标识对应的本地镜像、outbox 和 journal 目录不会
自动迁移或删除，需要按告警人工确认或清理。

NAS 账本根目录由 `destination.ledger_root`（远程）或
`destination.local.ledger_dir`（本地）决定。`ledger.verify_segments: false`
只影响普通拉取并会记录告警；严格拉取（`verify-card` 等）始终校验段摘要，
缺边车或摘要不一致会按不完整/失败处理。账本事件字段与路径会严格校验，
outbox 原子落盘并在推送前整段校验；截断/非法的 outbox 段会保留并报错。

### 7.2 `state`

| 字段 | 默认值 | 说明 |
|---|---|---|
| `state.dir` | `~/.local/share/nas-photosync` | 本地状态根目录 |
| `state.database` | `""` | SQLite 覆盖路径 |
| `state.manifest` | `""` | 卡片清单覆盖路径 |
| `state.ledger_dir` | `""` | 本地账本镜像覆盖路径 |
| `state.outbox_dir` | `""` | outbox 覆盖路径 |
| `state.journal_dir` | `""` | journal 覆盖路径 |
| `state.lock_path` | `""` | 操作锁覆盖路径 |

为空时从 `state.dir` 派生；`outbox` 保存尚未推送的账本事件，**不要随意
删除**。POSIX 下状态目录及其中的本地镜像/outbox/journal 目录会收紧为 `0700`，
内部敏感文件为 `0600`；`doctor` 会检查配置、状态与缓存路径的权限过宽、属主
不匹配或符号链接并报告 warning（Windows 跳过权限位检查）。

### 7.3 `cache`

| 字段 | 默认值 | 说明 |
|---|---|---|
| `cache.dir` | `~/.cache/nas-photosync` | 本地缓存目录 |
| `cache.max_size_gb` | `20` | 缓存上限 |
| `cache.min_free_gb` | `5` | 必须保留的可用空间 |
| `cache.retention_days` | `7` | 旧缓存保留天数；`0` 关闭 |
| `cache.cleanup_on_success` | `true` | 成功后清理本次暂存 |

有效缓存上限：

```text
min(max_size_gb, 可用空间 - min_free_gb)
```

结果不大于 0 时会在复制前失败，不会写满磁盘。

---

## 8. `photos`、`media`、`fast_skip` 与 `audit`

### 8.1 `photos`

| 字段 | 默认值 | 取值 | 说明 |
|---|---|---|---|
| `photos.layout` | `flat` | `flat` / `monthly` | 目标目录布局 |

`monthly` 使用拍摄月份生成 `YYYY-MM` 子目录。`photos.layout` 只影响以后上传：
切换不会移动已有文件，也不提供存量布局迁移或重排能力；`flat` 与 `monthly`
可以长期混存且不影响同步、对账、审计和恢复。建议首次使用时确定布局，避免
频繁切换；不要手工移动 NAS 文件来模拟迁移。

### 8.2 `media`

| 字段 | 默认值 | 取值 | 说明 |
|---|---|---|---|
| `media.include_videos` | `true` | `true` / `false` | 是否扫描和识别 `DCIM` 内视频 |

关闭后视频既不扫描，也不作为相机卡识别证据；纯视频 DCF 目录会按空卡处理。
HEIF/HEIC/HIF 始终作为照片处理，不受该开关影响。视频专用目录
（`PRIVATE/M4ROOT`、AVCHD、`MP_ROOT`）当前不支持。

### 8.3 `fast_skip`

| 字段 | 默认值 | 说明 |
|---|---|---|
| `fast_skip.known` | `auto` | `auto` 启用，`off` 关闭（全部走完整 SHA-256） |
| `fast_skip.verify_sample` | `50` | 每次滚动校验数量；0 关闭 |
| `fast_skip.full_hash_interval_days` | `0` | 全量哈希提醒间隔；0 关闭 |
| `fast_skip.verified_ttl_days` | `0` | 仅信任最近 N 天内完整确认过的清单条目；0 关闭时间窗口 |

快速跳过只信任本地清单中曾完整计算 SHA-256（`verified_ts` 有效）的条目；
`verified_ttl_days` 可进一步限制其有效期，过期或明显超前当前时间的条目不会
走 L0，`verify-card --quick` 也会将其记为 `unverified`。该值必须为非负整数，
超过 36500 天（约 100 年）会按 36500 天处理并记录告警；`0` 表示不检查时间
窗口。该配置不改变 `--full-hash` / `--no-fast-path` 的即时全量哈希语义。
清单与账本缓存数据库、WAL/SHM 边车与父目录在 POSIX 下应保持
`0600`/`0700`、属主为当前用户且不是符号链接；检测到任一权限异常时会告警、
收紧，同步时清空不可信账本缓存并从 NAS 严格账本重建，同时当次运行降级为
全量哈希且不把暂存哈希写入清单验证标记。完整信任边界见
[`daily-use.md`](daily-use.md) 第 3 节。

### 8.4 `audit`

| 字段 | 默认值 | 说明 |
|---|---|---|
| `audit.nice` | `19` | 远端哈希的 nice 值 |
| `audit.ionice_class` | `3` | 远端哈希的 ionice 等级 |

`audit --hash` 始终按目标端能力执行哈希校验，没有额外的模式开关；历史配置中
的 `audit.hash_mode` 已废弃并被忽略，加载时记录告警，可用
`nasphotosync config migrate --write` 清理。

`nice` / `ionice` 只在支持远端 shell 的后端生效；`nice` 必须是 `-20`–`19` 的
整数，`ionice_class` 必须是 `0`–`3` 的整数，非法类型或越界值会记录 warning 并
忽略。

---

## 9. `logging`、`feedback` 与语言

### 9.1 `logging`

| 字段 | 默认值 | 说明 |
|---|---|---|
| `logging.level` | `INFO` | 日志级别 |
| `logging.file` | `~/.local/share/nas-photosync/logs/nasphotosync.log` | 日志文件；空字符串表示只写 stdout/stderr |
| `logging.max_size_mb` | `10` | 单个日志文件上限 |
| `logging.backup_count` | `5` | 历史日志数量 |

POSIX 下日志目录为 `0700`，日志文件与滚动后的新文件为 `0600`；已有宽松权限的
日志文件会收紧，日志路径是符号链接时拒绝写入。

### 9.2 `feedback`

```yaml
feedback:
  sound:
    mode: auto          # auto | desktop | buzzer | off
    volume: 0.8
    success_pattern: rising
    failure_pattern: falling
  notifications:
    mode: auto          # auto | always | off
    timeout_sec: 6
    notify_no_photos: true
    notify_started: true
    notify_ejected: true
    show_mount_point: true
```

容器、NAS 本机和无头环境建议把声音与通知设为 `"off"`。

### 9.3 `hooks`

外部命令钩子用于无头通知推送或同步后集成（例如触发相册扫描），不内置
任何第三方服务适配器：

```yaml
hooks:
  commands:
    - command: ["/usr/local/bin/nas-photosync-notify"]
      events: ["failure", "partial"]
      timeout_sec: 10
    - command: ["curl", "-fsS", "-X", "POST", "http://immich.local/api/scan"]
      events: ["success", "partial"]
      timeout_sec: 10
```

| 字段 | 默认值 | 说明 |
|---|---|---|
| `hooks.commands` | `[]` | 钩子命令列表；空列表表示关闭 |
| `hooks.commands[].command` | 无（必需） | argv 列表或字符串；字符串用 `shlex.split` 拆分，默认不走 shell |
| `hooks.commands[].events` | 无（必需） | 订阅事件列表：`success` / `no_photos` / `partial` / `failure` / `dry_run` |
| `hooks.commands[].timeout_sec` | `10` | 单条命令超时秒数；必须是有限正数 |

事件说明：

| 事件 | 触发条件 |
|---|---|
| `success` | 同步完成且 `uploaded > 0`、无失败 |
| `no_photos` | 空卡或没有新照片 |
| `partial` | 部分成功：`uploaded > 0` 且存在失败 |
| `failure` | 非良性失败；也包含 `watch` 配置错误、预检失败、等待超时 |
| `dry_run` | `sync/watch --dry-run` 结束；不会被普通 success/failure 订阅收到。`preview` 是本地只读诊断，不触发任何钩子 |

- 普通 U 盘良性跳过、锁冲突不触发钩子；
- 任意字段非法的条目会被禁用并记录 warning；
- 命令通过 stdin 接收 UTF-8 JSON，通过 `NASPHOTOSYNC_*` 环境变量接收字段；
- 超时、非零退出、命令不存在只记录 warning，不影响同步结果和退出码；
- 命令 stdout/stderr 被捕获，不会污染 `sync --json`；
- 推荐使用 argv 列表，尤其在 Windows 上；需要管道/重定向时写包装脚本；
- 不要在命令行参数中写 token 或主题名，由脚本读取环境变量或受保护文件；
- 无头推送示例（ntfy）见 [`notifications.md`](notifications.md)；
- 完整事件载荷与契约见
  [`../dev/design/command-hooks-design.md`](../dev/design/command-hooks-design.md)。

### 9.4 语言与时区

| 字段 | 默认值 | 说明 |
|---|---|---|
| `timezone` | `Asia/Shanghai` | 无法从 GPS 推断时使用的 IANA 时区 |
| `language` | `auto` | `auto` / `en` / `zh-Hans` |

---

## 10. 完整默认配置

```yaml
config_version: 2

source:
  mount_point: ""
  scan_roots: []
  discovery: auto
  eject: auto
  card_id: auto
  watch:
    poll_interval_sec: 1.0
    settle_sec: 2.0
    timeout_sec: 0
    loop: false
    loop_interval_sec: 10.0
    removed_settle_sec: 5.0

destination:
  backend: sftp
  photos_root: /volume1/Photos
  ledger_root: /volume1/.nas-photosync/ledger
  local:
    photos_dir: ""
    ledger_dir: ""
  sftp:
    host: YOUR_NAS_HOST
    port: 22
    username: YOUR_NAS_USER
    key_path: ~/.ssh/id_ed25519
    known_hosts: ~/.ssh/known_hosts
    strict_host_key_checking: true
    batch_mode: true
  webdav:
    url: ""
    username: ""
    password_file: ""
    verify_tls: true
    ca_file: ""
    tls_server_name: ""
    allow_insecure_http: false
    auth: auto
    case_sensitive: true
    use_env_proxy: false

photos:
  layout: flat

media:
  include_videos: true

ledger:
  host_id: ""
  verify_segments: true
  segment_max_events: 500

transfer:
  strategy: auto
  verify:
    mode: size
    sample_percent: 10
  timeout:
    mode: auto
    base_sec: 300
    min_speed_mib_s: 2.0
    max_sec: 21600
  rename:
    timeout_sec: 60
    retries: 1
    retry_backoff_sec: 1.0
  temp:
    max_age_hours: 72
  remote_fsync: auto
  require_atomic_rename: true

state:
  dir: ~/.local/share/nas-photosync
  database: ""
  manifest: ""
  ledger_dir: ""
  outbox_dir: ""
  journal_dir: ""
  lock_path: ""

cache:
  dir: ~/.cache/nas-photosync
  max_size_gb: 20
  min_free_gb: 5
  retention_days: 7
  cleanup_on_success: true

fast_skip:
  known: auto
  verify_sample: 50
  full_hash_interval_days: 0
  verified_ttl_days: 0

audit:
  nice: 19
  ionice_class: 3

logging:
  level: INFO
  file: ~/.local/share/nas-photosync/logs/nasphotosync.log
  max_size_mb: 10
  backup_count: 5

feedback:
  sound:
    mode: auto
    volume: 0.8
    success_pattern: rising
    failure_pattern: falling
  notifications:
    mode: auto
    timeout_sec: 6
    notify_no_photos: true
    notify_started: true
    notify_ejected: true
    show_mount_point: true

hooks:
  commands: []

timezone: Asia/Shanghai
language: auto
```

---

## 11. 常见修改场景

### 使用本地目录或已挂载共享

```yaml
destination:
  backend: local
  local:
    photos_dir: /mnt/nas/Photos
    ledger_dir: /mnt/nas/.nas-photosync/ledger
```

### 容器内运行（模板）

```bash
nasphotosync config init --profile nas-docker
```

该模板使用 `backend: local`、`/photos`、`/ledger`、`/state`、`/cache`、
`/cards`，并启用 `watch.loop`、关闭 eject 与桌面反馈。

### 保留 SD 卡，不自动卸载

```yaml
source:
  eject: never
```

注意：无头环境使用 `system install-udev --automount` 时，挂载由服务生命周期
独占管理，即使 `source.eject` 为 `never` 也会在服务退出时卸载；要保留挂载请
不要启用 `--automount`，改用 fstab/udisks 或手工挂载。

### 减少插卡通知

```yaml
feedback:
  notifications:
    notify_started: false
    notify_ejected: false
```

### 无头通知或同步后集成

```yaml
hooks:
  commands:
    - command: ["/usr/local/bin/nas-photosync-notify"]
      events: ["failure", "partial"]
      timeout_sec: 10
```

包装脚本写法与 ntfy 示例见 [`notifications.md`](notifications.md)。

### 切换按月目录

```yaml
photos:
  layout: monthly
```

> 注意：切换只影响之后上传的照片，已有文件不会移动，也没有布局迁移工具。
> 新旧布局会长期混存；如果希望目录统一，建议首次使用时就选定布局。

### 链路慢或传大视频

```yaml
transfer:
  timeout:
    min_speed_mib_s: 1.0
    max_sec: 28800
```

---

## 12. 修改后验证

```bash
# 配置与目标端预检
nasphotosync doctor

# 机器可读
nasphotosync doctor --json

# 账本状态
nasphotosync status

# 只读检查卡识别
nasphotosync inspect

# 本地只读预览（不访问 NAS、不写状态）
nasphotosync preview
```

如果命令报配置错误，先检查 YAML 缩进、引号和路径是否存在；旧配置可以
先运行 `nasphotosync config migrate --dry-run` 查看迁移结果。

---

**相关**：[用户文档入口](README.md) · [命令参考](commands.md) · [配置参考](configuration.md) · [故障排查](troubleshooting.md)
