# 配置参考

> 文档类型：配置字段参考
> 状态：当前（v2）
> 适用平台：Linux / Windows
> 最后更新：2027-01-01

本页是 NAS PhotoSync **v2** 配置文件的权威说明。v2 按 `source` / `destination` / `transfer` / `state` / `cache` / `feedback` / `hooks` 分组；旧版配置会在内存中迁移，并建议执行 `nasphotosync config migrate` 写回（默认写回；`--write` 为显式写法，`--dry-run` 只预览）。本页适合查字段、默认值和常见改法；第一次配置建议先用 [`quickstart.md`](quickstart.md) 的交互式向导。

## 按任务找配置

| 我想…… | 看这里 |
|---|---|
| 首次配置或编辑现有配置 | 本页第 1.2 节、[`commands.md`](commands.md) 第 15.2 节 |
| 改用本地/已挂载目录 | 本页第 2.2、4.1 节 |
| 改用无 SSH 的 WebDAV | 本页第 4.3 节 |
| 容器内运行（模板） | 本页第 2 节说明、[`install-nas-docker.md`](install-nas-docker.md) 第 3 节 |
| 保留 SD 卡、不自动卸载 | 本页第 5 节 `source.eject` |
| 切换按月目录 | 本页第 8.1 节 |
| 减少通知或调整声音/通知 | 本页第 9.2 节、[`notifications.md`](notifications.md) |
| 无头通知或同步后集成 | 本页第 9.3 节 |
| 慢链路或大视频超时 | 本页第 6 节 `transfer.timeout.*` |
| 更多常见修改 | 本页第 11 节速查表 |

平台安装步骤见 [`install-nas.md`](install-nas.md)、[`install-linux-desktop.md`](install-linux-desktop.md)、[`install-linux-headless.md`](install-linux-headless.md)、[`install-windows.md`](install-windows.md)。

---

## 1. 配置文件位置

| 平台 | 默认路径 |
|---|---|
| Linux | `~/.config/nas-photosync/config.yaml` |
| Windows | `C:\Users\<用户名>\.config\nas-photosync\config.yaml` |

首次运行时程序会在默认路径创建配置骨架，但**必填字段默认为空**，需要先用 `nasphotosync config init --interactive` 填写或手工编辑。也可以在命令中显式指定其他路径：

```bash
# 显式指定配置文件；放在子命令前后均可，watch 两种位置都支持
nasphotosync --config ~/nas-photosync.yaml watch
nasphotosync watch --config ~/nas-photosync.yaml
```

配置文件必须保存为 UTF-8（可带 BOM，推荐无 BOM）；不要保存为 ANSI/GBK 或 UTF-16，Windows 记事本请在“另存为”中选择 UTF-8。编码不正确时，程序会提示另存为 UTF-8 并返回退出码 2，不会打印堆栈或覆盖原文件。

### 1.1 必填项与推荐默认值

> **重要**：默认配置和 `client-sftp` / `client-local` / `client-webdav` 等非容器模板会把所有**必须由你提供**的字段留为空字符串 `""`，不会写入虚构的主机名、用户名或 `/volume1/...` 路径；`nas-docker` 是容器专用预填模板（见第 2 节），会固定填入容器路径。必填项仍为空，或仍保留旧模板占位符（`YOUR_NAS_HOST`、`YOUR_NAS_USER`、`https://YOUR_NAS_HOST:5006`）时，程序会视为未配置：`doctor`、`watch` 与 `sync` 会明确报错并提示运行 `nasphotosync config init --interactive`。

各后端必须由你配置的字段：

| 后端 | 必须由你填写的字段 | 说明 |
|---|---|---|
| `sftp`（默认） | `destination.sftp.host`、`destination.sftp.username`、`destination.photos_root`、`destination.ledger_root` | 主机和用户名不能为空或旧占位符；照片与账本目录必须是绝对路径。`destination.sftp.key_path` 有真实默认值 `~/.ssh/id_ed25519`，但对应私钥文件必须存在、可读，POSIX 下权限不宽于 `0600` |
| `local` | `destination.local.photos_dir`、`destination.local.ledger_dir` | 两者都为空时视为未配置；`local` 只在 `destination.photos_root` / `destination.ledger_root` 已配置时才会回退使用它们（见 4.1 节） |
| `webdav` | `destination.webdav.url`、`destination.webdav.username`、`destination.webdav.password_file`、`destination.photos_root`、`destination.ledger_root` | 密码文件必须由你自行准备，向导只校验路径，不会询问或写入密码 |

以下字段为空表示**自动或派生**，不是未配置，也不会触发错误：

- `source.mount_point`：空表示自动发现相机卡；
- `state.database`、`state.manifest`、`state.ledger_dir`、`state.outbox_dir`、`state.journal_dir`、`state.lock_path`：空表示自动派生。`state.database`、`state.ledger_dir` 与 `state.outbox_dir` 从 `state.dir` 派生；`state.manifest` 默认跟随 `state.database` 同目录下的 `manifest.db`；`state.journal_dir` 与 `state.lock_path` 默认跟随 `state.ledger_dir` 的上级目录（分别为 `journal/` 与 `nas-photosync.lock`）；
- `ledger.host_id`：空表示自动生成；
- `logging.file`：空表示只写 stderr（不写日志文件）；
- `destination.webdav.ca_file`、`destination.webdav.tls_server_name`：空表示不使用额外 CA 或主机名覆盖。

其他设置都有真实的推荐默认值（例如 `destination.sftp.port: 22`、`destination.sftp.key_path: ~/.ssh/id_ed25519`、`destination.sftp.known_hosts: ~/.ssh/known_hosts`、`destination.webdav.verify_tls: true`），通常不需要修改。

### 1.2 交互式配置向导

首次配置以及后续编辑已推荐使用交互式向导：

```bash
# 交互式填写当前后端的必填项和时区；已有配置会原地修改
nasphotosync config init --interactive
```

- 需要标准输入和标准输出都是交互式终端（TTY）；非交互环境会报错并提示改用 `nasphotosync config init --profile <name>`（退出码 2）；
- 只询问所选后端的必填字段和时区；可通过 `--profile` 预选后端。`--profile nas-docker` 会被拒绝：容器内的 `/config` 是只读挂载，请在 NAS 宿主机上用 `nasphotosync config init --profile nas-docker` 生成模板后编辑；
- 新配置：后端通过菜单选择 `sftp` / `local` / `webdav`；必填项不会预填虚构值，每项校验失败会重新询问，输入完成后还会做一次最终离线校验；
- 已有配置：原地编辑，当前值作为默认值（回车保留），只修改向导负责的字段，其他设置保持不变；旧版占位符视为未配置；已有非法值必须重新输入；
- 字段校验：
  - SFTP 主机/用户名拒绝空白、控制字符和非法字符；私钥路径默认 `~/.ssh/id_ed25519`，校验文件存在、为普通文件、可读且 POSIX 权限为 `0600`（不能有 group/other 权限）；远端目录必须是 `/` 开头的绝对路径；
  - 本地目录展开 `~` 后必须是绝对路径，最近的已存在上级目录必须可写；目录本身可以尚不存在；
  - WebDAV URL 默认要求 `https://`（除非已有配置显式允许明文 HTTP）、用户名和密码文件必填。**密码文件必须由用户提前自行创建**：内容为单行密码，POSIX 下 `chmod 600`；向导会拒绝不存在的文件、符号链接、属主不符与权限过宽的文件。
    **出于隐私与安全设计，向导不会询问、回显或写入密码本身**，只询问并校验文件
    路径；照片目录和账本目录的提示默认值分别为 `/Photos` 和
    `/.nas-photosync/ledger`；
  - 时区默认使用检测到的系统 IANA 时区（无法检测时回退 `Asia/Shanghai`），回车接受，也可输入其他合法的 IANA 时区名；
- 输入完成后执行**只读**连通性探测：SFTP 做 SSH echo 测试，WebDAV 发送 `PROPFIND Depth: 0`；不创建目录、不上传、不写入。探测失败时只打印警告，**仍会保存配置**，并提示运行 `nasphotosync doctor` 排障；
- 保存前显示变更摘要；编辑已有配置时询问 `Y/n` 确认保存。没有任何变化时提示配置未变且不重写文件；`Ctrl+C` 或输入结束（EOF）会取消且不写入配置。编辑旧版 v1 或含已废弃字段的配置时，保存前会创建 `config.yaml.bak` 备份；
- 保存完整默认配置并写入输入值，采用原子替换，POSIX 下配置文件为 `0600`；保存后打印下一步提示：`doctor`、`inspect`、`watch`；
- 退出码：`0` 已保存或无需修改；`1` 用户取消或拒绝保存；`2` 错误或不支持的 profile。命令标志与退出码总览见 [`commands.md`](commands.md) 第 15 节。

### 1.3 生成模板与迁移旧配置

非交互生成模板（`nasphotosync config init --profile ...`）与迁移旧配置（`nasphotosync config migrate`）的 CLI 用法、profile 模板内容、`--force`、`--dry-run`/`--write` 与备份行为统一见 [`commands.md`](commands.md) 第 15 节；加载与迁移规则见本页第 3 节。

POSIX 下配置目录为 `0700`，配置文件与迁移备份为 `0600`；保存配置采用原子替换，失败时保留原配置。已有宽松权限的配置会在加载时告警并尽力收紧；只读挂载等无法收紧的情况仍会继续加载。Windows 不应用 POSIX 权限位语义。

---

## 2. 最小配置

> 下面示例中的 `/volume1/Photos`、`192.168.1.10`、`photos`、`/mnt/nas/...` 等都是**示例值**，不是默认配置自动生成的值。默认配置与模板中的必填项为空字符串；请按你的 NAS 实际情况填写，或直接用 `nasphotosync config init --interactive` 逐步生成。

### 2.1 通过 SSH/SFTP 上传（默认）

```yaml
config_version: 2

destination:
  backend: sftp                    # 默认后端；本地/已挂载目录改 local，无 SSH 改 webdav
  photos_root: "/volume1/Photos"   # NAS 照片根目录，必须是绝对路径，按实际路径替换
  ledger_root: "/volume1/.nas-photosync/ledger"  # NAS 账本目录，建议与照片目录分开
  sftp:
    host: "192.168.1.10"           # 替换为你的 NAS 地址或主机名
    port: 22                       # SSH 端口，非 22 时修改；known_hosts 也要对应 [host]:port
    username: "photos"             # 建议使用专用普通用户，不要用 root
    key_path: "~/.ssh/id_ed25519"  # 私钥路径；POSIX 权限需为 600
    known_hosts: "~/.ssh/known_hosts"  # 首次 ssh 登录确认指纹后写入

photos:
  layout: flat                     # flat=平铺；monthly=按拍摄月份分目录，仅影响以后上传

timezone: "Asia/Shanghai"          # 缺少其他偏移来源时使用的 IANA 默认时区
```

### 2.2 本地目录或已挂载共享目录

```yaml
config_version: 2

destination:
  backend: local
  local:
    photos_dir: "/mnt/nas/Photos"                  # 本机或容器内可写的照片目录
    ledger_dir: "/mnt/nas/.nas-photosync/ledger"   # 本机或容器内可写的账本目录，不要与照片目录共用

photos:
  layout: flat                                       # 可改为 monthly 按 YYYY-MM 分目录
```

`local` 后端适用于：

- 程序直接运行在 NAS 上；
- Docker 把照片/账本目录 bind mount 到容器；
- 操作系统已经挂载的 SMB/WebDAV/NFS 共享目录。

---

## 3. 加载与迁移规则

- 配置文件是 YAML；
- 加载时与内置 v2 默认值深度合并，缺少字段自动补齐；
- 检测到旧版顶层键（`nas`、`photos`、`ledger`、`storage`、`database`、`performance`、`upload` 等）时，会在内存中迁移并记录 warning；
- 迁移只发生在内存；需要写回时执行 `nasphotosync config migrate`（默认写回，`--write` 为显式等价写法）；
- 多数字段由统一解析器校验：非法值回退默认值并记录 warning。并非所有字段都在加载时强制校验：`logging.level` 非法值静默回退 `INFO`；`logging.max_size_mb` / `backup_count`、`ledger.segment_max_events` 与部分 `cache.*` 字段在运行期直接解析，非法值可能导致运行期错误或回退；`watch` 配置/参数非法会报错退出，`hooks.commands` 中任意字段非法的条目会被整条禁用并记录 warning；
- 由统一解析器处理的数值字段拒绝 `NaN`/`Infinity`、转换溢出和明显超大值：`watch` 相关秒数配置直接报错退出（退出码 2），其他浮点/秒数/音量配置回退默认值并记录 warning；通过统一解析器处理的整数配置上限为 `2147483647`，浮点秒数上限为 10 年（`315360000` 秒）；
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
| `destination.photos_root` | `""` | 远程后端使用的 NAS 照片根目录；必填，为空时 `doctor`/`watch`/`sync` 报错并提示运行交互式配置（不再自动回退 `/volume1/Photos`） |
| `destination.ledger_root` | `""` | 远程后端使用的 NAS 账本目录；必填，为空时同样报未配置错误（不再自动回退 `/volume1/.nas-photosync/ledger`） |

`destination.photos_root` 与 `destination.ledger_root` 是示例和推荐路径 `/volume1/Photos`、`/volume1/.nas-photosync/ledger` 对应的字段，但默认值和模板均为空字符串，必须由你填写。

### 4.1 `destination.local`

| 字段 | 默认值 | 说明 |
|---|---|---|
| `destination.local.photos_dir` | `""` | 本地/容器内照片目录 |
| `destination.local.ledger_dir` | `""` | 本地/容器内账本目录 |

`backend: local` 时优先使用这两个目录；当它们为空且 `destination.photos_root` / `destination.ledger_root` **已配置**时，才回退到后两者。如果对应字段也为空，则视为未配置并报错，不会再静默回退到 `/volume1/...`。建议显式填写，避免容器路径与 NAS 逻辑路径混淆。

`destination.photos_root`（远程后端）与 `destination.local.photos_dir`（`local` 后端）在 `ledger import --from-nas` 与 `audit --hash --adopt` 中必须是绝对路径，不能以 `-` 开头或包含控制字符。

### 4.2 `destination.sftp`

| 字段 | 默认值 | 说明 |
|---|---|---|
| `destination.sftp.host` | `""` | NAS 主机名或 IP；必填，为空或旧占位符 `YOUR_NAS_HOST` 均视为未配置；不能以 `-` 开头，不能含空白、控制字符或 `/`、`\`、`@` |
| `destination.sftp.port` | `22` | SSH 端口；必须是 1–65535 的整数（拒绝布尔、浮点、字符串、越界值与空值） |
| `destination.sftp.username` | `""` | SSH 用户名；必填，为空或旧占位符 `YOUR_NAS_USER` 均视为未配置；不能以 `-` 开头，不能含空白、控制字符或 `/`、`\`、`@`、`:` |
| `destination.sftp.key_path` | `~/.ssh/id_ed25519` | 私钥路径；向导会校验文件存在、可读，POSIX 下权限不宽于 `0600` |
| `destination.sftp.known_hosts` | `~/.ssh/known_hosts` | 主机密钥文件；首次 `ssh` 登录确认 NAS 指纹后写入，见 [`install-nas.md`](install-nas.md) 第 3 节 |
| `destination.sftp.strict_host_key_checking` | `true` | 必须保持 `true`；显式 `false` 会被拒绝（`doctor` 与 `watch` 预检报错），非布尔值或空值回退 `true` 并告警 |
| `destination.sftp.batch_mode` | `true` | 必须保持 `true`（禁止交互式密码提示）；显式 `false` 会被拒绝，非布尔值或空值回退 `true` 并告警 |

POSIX 下 SSH 连接复用使用当前用户私有目录；Windows 不使用 SSH 连接复用。

### 4.3 `destination.webdav`

原生 WebDAV 后端通过 HTTP/HTTPS 直接上传照片并同步账本，适合只开放 WebDAV 而不开放 SSH/SFTP 的 NAS。需要安装可选依赖 `nas-photosync[webdav]`：

```bash
# 安装 WebDAV 可选依赖；以下三选一（uv / pipx / 已有虚拟环境中的 pip）
uv tool install 'nas-photosync[webdav]'
pipx install 'nas-photosync[webdav]'
pip install 'nas-photosync[webdav]'
```

升级时请继续使用带 `[webdav]` 的安装命令（或 `--force` 重新安装），避免可选依赖被移除。容器内使用该后端需用 `--build-arg WITH_WEBDAV=1` 自行构建镜像，见 [`install-nas-docker.md`](install-nas-docker.md) 第 4.3 节。基础安装不包含 `httpx`，仍可正常使用 `sftp` / `local`、`--help`、`config init` 与 `doctor --offline`；缺失 extra 时 WebDAV 命令会给出安装提示并退出。

最小配置示例（推荐用 `config init --interactive` 选择 WebDAV 逐步生成，或先用 `config init --profile client-webdav` 生成模板再填写；示例中的 URL、用户名和密码文件路径需按环境替换，`/Photos` 与 `/.nas-photosync/ledger` 是交互式向导提示的默认路径，也是非交互模板的示例值，如 NAS 实际暴露路径不同请修改）：

```yaml
destination:
  backend: webdav
  photos_root: "/Photos"                  # 相对 WebDAV URL 根的逻辑绝对路径
  ledger_root: "/.nas-photosync/ledger"   # 账本目录，按 NAS WebDAV 暴露的实际路径修改
  webdav:
    url: "https://192.168.1.10:5006"      # WebDAV 根地址；默认必须是 https://
    username: "your-nas-user"             # NAS 上的 WebDAV 用户名
    password_file: "~/.config/nas-photosync/webdav.pass"  # 单行密码文件，需提前创建
    verify_tls: true                      # 保持 true；关闭会告警并降低安全性
    ca_file: ""                           # 自签证书或私有 CA 的 PEM 路径；不需要时留空
    tls_server_name: ""                   # 证书 SAN 只有主机名而 URL 用 IP 时填写主机名
    allow_insecure_http: false            # 仅测试时显式允许明文 HTTP，不推荐
    auth: "auto"                          # auto 按 401 挑战协商；也可用 basic / digest
    case_sensitive: true                  # 目标路径是否区分大小写
    use_env_proxy: false                  # 局域网 NAS 不要误走系统代理；需要代理时改 true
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

- 密码只放在 `password_file`，不要写进 YAML、命令行或日志。该文件必须由你
  **提前自行准备**：交互式向导只询问并校验密码文件路径，**不会询问、回显或写入密码本身**（隐私与安全设计），并会拒绝符号链接、属主不符和权限过宽的文件。文件内容为单行密码，POSIX 下权限包含 group/other 位会直接报错，请执行 `chmod 600`；Windows 跳过权限位检查，只需创建单行密码文件。POSIX 下可这样生成：

  ```bash
  # 创建配置目录（若已存在则保持原样）
  mkdir -p ~/.config/nas-photosync
  # 不回显地读取密码到环境变量，避免密码留在 shell 历史中
  read -rsp 'WebDAV password: ' WEBDAV_PASSWORD; echo
  # umask 077 保证新建文件只有属主可读写；写入单行密码
  (umask 077; printf '%s\n' "$WEBDAV_PASSWORD" \
    > ~/.config/nas-photosync/webdav.pass)
  # 从当前 shell 环境清除密码变量
  unset WEBDAV_PASSWORD
  # 再次确认权限为 600（POSIX 下 group/other 可读会被拒绝）
  chmod 600 ~/.config/nas-photosync/webdav.pass
  ```

  Windows 不检查 POSIX 权限位：可用记事本或编辑器新建 UTF-8 文件 `C:\Users\<用户名>\.config\nas-photosync\webdav.pass`，内容只有一行密码即可；注意不要保存为 UTF-16，也不要在文件末尾追加额外空行。
- 推荐保持 `verify_tls: true`。自签证书可导出 PEM 填到 `ca_file`。如果证书 SAN 只包含 NAS 主机名（例如 `nas-host`），而 `url` 使用 IP（例如 `https://192.168.1.10:5006`），同时设置 `tls_server_name: "nas-host"`：TCP 仍连接 IP，证书校验与 SNI 使用该主机名，不需要修改系统 `hosts`。证书续期后请更新 `ca_file`。
- `verify_tls: false` 会跳过证书校验并在运行时告警，仅作为显式降级；明文 `http://`（例如 `http://192.168.1.10:5005`）默认拒绝，必须显式设置 `allow_insecure_http: true`，密码会明文传输，不推荐。
- `use_env_proxy` 默认为 `false`，避免局域网 NAS 请求误走系统或 Clash 代理；只有确实需要 HTTP 代理时才开启。
- `url` 可包含路径前缀，`photos_root` / `ledger_root` 是相对该 URL 根的逻辑绝对路径；路径按段进行 UTF-8 URL 编码，包含 `.` / `..` 的路径会被拒绝。
- 与 `sftp` / `local` 使用相同的照片布局与账本格式，可以共用同一组照片和账本目录。

能力与限制：

- WebDAV 没有服务端 SHA-256：同名冲突复用、`transfer.verify.mode: hash/sample` 与 `audit --hash` 会在客户端流式下载文件计算哈希，产生额外下载流量；默认的 `size` 校验只查询远端大小。
- WebDAV 没有远端 fsync，落盘持久性由服务端负责。
- WebDAV 不支持远端 shell：`ledger import --from-nas` 与 `audit --hash --adopt` 由客户端逐个流式下载文件计算哈希并解析元数据，需要额外下载流量和足以容纳最大单文件的本地临时磁盘空间。
- 原子不覆盖依赖服务端 `MOVE Overwrite: F`（放置前还会先检查目标是否存在）；服务端不支持 MOVE 时上传会安全失败，不会回退为覆盖写。当前为单连接顺序上传，不承诺并行吞吐。
- 单文件上传沿用 `transfer.timeout.*`；元数据查询与流式下载使用客户端内置的连接/读空闲超时，不限制持续有数据进展的长传输。

### 4.4 不支持的 SMB/FTP 后端

NAS PhotoSync 不提供原生 SMB/FTP 后端，也不再保留配置占位；`destination.backend` 写 `smb` 或 `ftp` 会明确报错。需要 SMB/NFS 时，在操作系统层挂载共享目录后使用 `backend: local`；NAS 不支持或不想开启 SSH 时，优先使用原生 `backend: webdav`，它已覆盖绝大多数 NAS 的无 SSH 场景。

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
- `fs`：只扫描 `scan_roots` 与平台默认目录，适合容器/NAS；Windows 上使用 `fs` 时必须配置 `scan_roots`，否则返回空候选而不会回退 Linux 默认目录。

`source.scan_roots` 与 `source.discovery` 用于容器/NAS 场景的 `sync` / `watch` / `preview` 自动发现；`inspect` 与 `verify-card` 的自动枚举固定使用系统候选卷/挂载点，不读取 `source.scan_roots`、`source.discovery` 或 `source.mount_point`，需要时请显式传入路径或盘符。`source.watch.loop` 启用后，`watch` 会在每次同步后等待卡片移除并继续等待下一张卡。

> 识别策略由命令入口决定：udev 使用 `strict`，`watch` 自动枚举使用 `balanced`（配置或传入显式挂载点时使用 `manual`），显式 `--mount-point` 使用 `manual`，`sync` 无设备时使用 `strict`、显式设备使用 `balanced`。配置 `source.mount_point` 时跳过自动发现：`sync` / `preview` 按各自默认策略 `strict` 校验，`watch` / `watch --loop` 使用 `manual` 策略；CLI 的 `DEVICE` / `--mount-point` 优先于配置。历史配置中的 `source.policy` 已废弃并会被忽略，加载时记录告警，可用 `nasphotosync config migrate` 清理。详见 [`supported-cards.md`](supported-cards.md)。

`source.eject`：容器、NAS 本机和网络共享场景建议设为 `never`。无头服务器使用 `system install-udev --automount` 时也建议设为 `never`，因为挂载和卸载由 systemd 服务生命周期负责；即使 `source.eject` 为 `never`，服务仍会在退出时卸载服务自己创建的挂载。程序不访问 NAS 的非相机卡和空卡同样会由服务清理自动挂载。

`source.card_id: off` 会跳过块设备 UUID 读取，代价是快速跳过完全失效、每次插卡都全量哈希。容器场景应优先只读挂载 `/run/udev` 以保留卡片标识；只有在容器完全读不到 UUID 时才使用 `off`（详见 [`install-nas-docker.md`](install-nas-docker.md) 第 2 节）。

> YAML 1.1 会把未加引号的 `off` / `no` 解析成布尔值。配置解析器会把 `False` 当作 `off`、`True` 当作 `on` 处理，所以 `card_id: off` 与 `card_id: "off"` 等价；对 `feedback.sound.mode`、`feedback.notifications.mode`、`transfer.verify.mode`、`transfer.remote_fsync` 等取值含 `off` 的字段同样适用。

### 5.1 `source.watch`

| 字段 | 默认值 | 说明 |
|---|---|---|
| `source.watch.poll_interval_sec` | `1.0` | 轮询间隔 |
| `source.watch.settle_sec` | `2.0` | 识别到卡后的稳定等待 |
| `source.watch.timeout_sec` | `0` | 等待超时；`0` 表示无限 |
| `source.watch.loop` | `false` | 是否常驻循环（容器推荐 `true`） |
| `source.watch.loop_interval_sec` | `10.0` | 循环空闲间隔 |
| `source.watch.removed_settle_sec` | `5.0` | 卡移除确认时间 |

`source.watch.*` 的秒数字段必须是有限数值且不超过 10 年（`315360000` 秒）；`poll_interval_sec` 必须大于 0，其余字段不得为负。`NaN`、`Infinity`、非法字符串、负数或超大值会使 `watch` 在启动前报错并以退出码 2 结束，不会静默接受异常间隔。

---

## 6. `transfer`：上传与校验

| 字段 | 默认值 | 说明 |
|---|---|---|
| `transfer.strategy` | `auto` | `auto` / `stage` / `direct` |
| `transfer.verify.mode` | `size` | `off` / `size` / `hash` / `sample` |
| `transfer.verify.sample_percent` | `10` | `sample` 模式的哈希百分比（0–100 整数） |
| `transfer.timeout.mode` | `auto` | `auto` / `fixed` |
| `transfer.timeout.base_sec` | `300` | 基础预算或固定超时 |
| `transfer.timeout.min_speed_mib_s` | `2.0` | 自动模式的吞吐下限 |
| `transfer.timeout.max_sec` | `21600` | 自动模式的单文件上限（实际至少取 `max(base_sec, max_sec)`） |
| `transfer.rename.timeout_sec` | `60` | 单次远端最终放置/改名尝试的超时（秒）；必须为正数 |
| `transfer.rename.retries` | `1` | 改名失败后的额外重试次数；非负整数，`0` 表示不重试 |
| `transfer.rename.retry_backoff_sec` | `1.0` | 每次改名重试前的固定等待（秒）；非负，`0` 表示立即重试 |
| `transfer.temp.max_age_hours` | `72` | 远端 `.temp` 清理阈值 |
| `transfer.remote_fsync` | `auto` | `auto` / `off` |
| `transfer.require_atomic_rename` | `true` | 要求目标端原子不覆盖放置；不满足时拒绝运行 |

> `transfer.verify.mode: auto` 已废弃，不再按 `off` 静默处理；配置为 `auto` 时加载会告警并回退到默认的 `size` 校验。需要其他校验强度时请明确写 `off`、`size`、`hash` 或 `sample`。

说明：

- `strategy: stage`：先复制到本地 SSD 缓存，再上传；
- `strategy: direct`：在卡上计算哈希后直接上传；
- `strategy: auto`：当前等同于 `stage`；单个候选文件超过本地缓存有效上限时，本次运行会自动切换为直传；
- 所有目标后端都支持 `verify.mode: hash` 与 `sample`：`local` 与 SFTP 在目标端计算 SHA-256，WebDAV 通过流式下载到客户端计算（会产生额外下载流量与耗时）；
- `verify.mode: size` 只能发现截断或空文件；
- `require_atomic_rename: true` 时，目标端不支持原子不覆盖会拒绝运行并返回 `target_unsupported`，避免退化为可能覆盖的安全语义；设为 `false` 时允许降级继续上传，并在日志中记录告警（现有 `local`、`sftp`、`webdav` 后端均支持）；
- `transfer.rename.*` 控制照片最终放置（SFTP `ln`/`mv -n`、WebDAV
  `MOVE Overwrite: F`）的超时与重试；`local` 后端是本地文件系统硬链接，不受该策略影响。SFTP 超时/非零退出、WebDAV 超时/断连/408/429/5xx 后先探测最终与临时文件的状态，只有确认临时文件仍在且最终文件不存在时才重试；最终文件已存在时绝不覆盖，继续走冲突复用或哈希后缀。重试耗尽会尽力清理临时文件并让该照片失败（不写账本），下次同步重新上传；若最终文件实际已存在，则通过冲突复用或哈希后缀恢复。非法取值会告警并回退默认值。账本段写入（覆盖式替换）不适用该重试策略。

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
| `ledger.verify_segments` | `true` | 普通拉取时校验 `.sha256`；`false` 时新推送的段不写 `.sha256`，且严格拉取（如 `verify-card`）仍强制要求并校验边车 |
| `ledger.segment_max_events` | `500` | 单段最大事件数（段即账本按批拆分的 `.jsonl` 文件；默认每段带 `.sha256` 校验，`verify_segments: false` 时新段不写边车） |

`ledger.host_id` 只接受 1–64 位字母、数字、`.`、`_`、`-`，不能是 `.` 或 `..`；非法配置会报错，YAML `null` 或空值表示自动生成。已有本地 `host_id` 非法时会告警并重新生成，旧标识对应的本地镜像、outbox 和 journal 目录不会自动迁移，需要按告警人工处理。

NAS 账本根目录由 `destination.ledger_root`（远程）或 `destination.local.ledger_dir`（本地）决定。`ledger.verify_segments: false` 会同时影响推送和普通拉取：新推送的段不写 `.sha256`，普通拉取跳过边车校验并记录告警；`verify-card` 等严格拉取始终要求并校验段摘要，遇到缺失边车会失败并判定 `incomplete`。若需要完整校验链，请保持默认 `true`。账本完整性、损坏处理和 outbox 语义见 [`ledger-and-recovery.md`](ledger-and-recovery.md)。

### 7.2 `state`

| 字段 | 默认值 | 说明 |
|---|---|---|
| `state.dir` | `~/.local/share/nas-photosync` | 本地状态根目录 |
| `state.database` | `""` | SQLite 覆盖路径 |
| `state.manifest` | `""` | 卡片清单（`manifest.db`）覆盖路径；可删除重建，下次全量哈希 |
| `state.ledger_dir` | `""` | 本地账本镜像覆盖路径；可重新拉取 |
| `state.outbox_dir` | `""` | 尚未推送账本事件的 outbox 目录覆盖路径；**不要随意删除** |
| `state.journal_dir` | `""` | 上传/改名批次 journal 目录覆盖路径，用于失败恢复与 `.temp` 清理 |
| `state.lock_path` | `""` | 操作锁覆盖路径 |

为空时的派生关系：`state.database` 默认是 `state.dir/cache.db`；`state.manifest` 默认与 `state.database` 同目录的 `manifest.db`；`state.ledger_dir` 默认是 `state.dir/ledger`；`state.outbox_dir` 默认是 `state.dir/outbox`；`state.journal_dir` 与 `state.lock_path` 默认跟随 `state.ledger_dir` 的上级目录（`journal/` 与 `nas-photosync.lock`）。因此覆盖 `state.database` 会联动 `state.manifest` 的默认位置，覆盖 `state.ledger_dir` 会联动 `state.journal_dir` 与 `state.lock_path` 的默认位置。`outbox` 保存尚未推送的账本事件，**不要随意删除**。修改 `state.dir` 只影响状态相关路径，不会自动改变 `logging.file` 和 `cache.dir` 的默认值（它们各自有独立默认路径）。POSIX 下状态目录及本地镜像/outbox/journal 目录为 `0700`，敏感文件为 `0600`；`doctor` 会检查权限、属主和符号链接异常（Windows 跳过权限位检查）。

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

结果不大于 0 时会在复制前失败，不会写满磁盘。POSIX 下缓存目录为 `0700`，其中的缓存照片等敏感文件为 `0600`。

---

## 8. `photos`、`media`、`fast_skip` 与 `audit`

### 8.1 `photos`

| 字段 | 默认值 | 取值 | 说明 |
|---|---|---|---|
| `photos.layout` | `flat` | `flat` / `monthly` | 目标目录布局 |

`flat` 直接放在照片根目录；`monthly` 使用拍摄月份生成 `YYYY-MM` 子目录（例如 `2026-12/`）。`monthly` 按拍摄时间分月：EXIF 优先，缺失时使用文件 mtime。`photos.layout` 只影响以后上传：切换不会移动已有文件，也不提供存量布局迁移或重排能力；`flat` 与 `monthly` 可以长期混存且不影响同步、对账、审计和恢复。建议首次使用时确定布局，避免频繁切换；不要手工移动 NAS 文件来模拟迁移。

### 8.2 `media`

| 字段 | 默认值 | 取值 | 说明 |
|---|---|---|---|
| `media.include_videos` | `true` | `true` / `false` | 是否扫描和识别 `DCIM` 内视频 |

关闭后，`sync` / `watch` / `preview` 既不扫描视频，也不把视频作为相机卡识别证据；纯视频 DCF 目录会按空卡处理。`verify-card` 是例外：它始终扫描视频用于核验整张卡，并通过 `videos_disabled_by_config` 警告提示这些视频不会被同步。HEIF/HEIC/HIF 始终作为照片处理，不受该开关影响。视频专用目录（`PRIVATE/M4ROOT`、AVCHD、`MP_ROOT`）当前不支持。

### 8.3 `fast_skip`

| 字段 | 默认值 | 说明 |
|---|---|---|
| `fast_skip.known` | `auto` | `auto` 启用，`off` 关闭（全部走完整 SHA-256） |
| `fast_skip.verify_sample` | `50` | 每次滚动校验数量；0 关闭 |
| `fast_skip.full_hash_interval_days` | `0` | 全量哈希提醒间隔（天）；只记录提醒日志，不自动触发全量哈希；0 关闭 |
| `fast_skip.verified_ttl_days` | `0` | 仅信任最近 N 天内完整确认过的清单条目；0 关闭时间窗口 |

快速跳过只信任本地清单中曾完整计算 SHA-256 的条目；`verified_ttl_days` 可限制其有效期，过期或明显超前当前时间的条目不会走 L0，`verify-card --quick` 也会将其记为 `unverified`。该值必须为非负整数，超过 36500 天按上限处理并告警；`0` 表示不检查时间窗口。该配置不改变 `--full-hash` / `--no-fast-path` 的语义。本地清单或账本缓存权限/属主异常时会告警、收紧并降级为全量哈希；完整信任边界见 [`daily-use.md`](daily-use.md) 第 2 节。

### 8.4 `audit`

| 字段 | 默认值 | 说明 |
|---|---|---|
| `audit.nice` | `19` | 远端哈希的 nice 值 |
| `audit.ionice_class` | `3` | 远端哈希的 ionice 等级 |

`audit --hash` 始终按目标端能力执行哈希校验，没有额外的模式开关；历史配置中的 `audit.hash_mode` 已废弃并被忽略，加载时记录告警，可用 `nasphotosync config migrate` 清理。

`nice` / `ionice` 只在支持远端 shell 的后端生效；`nice` 必须是 `-20`–`19` 的整数，`ionice_class` 必须是 `0`–`3` 的整数，非法类型或越界值会记录 warning 并忽略。

---

## 9. `logging`、`feedback` 与语言

### 9.1 `logging`

| 字段 | 默认值 | 说明 |
|---|---|---|
| `logging.level` | `INFO` | 日志级别 |
| `logging.file` | `~/.local/share/nas-photosync/logs/nasphotosync.log` | 日志文件；空字符串表示不写日志文件，只写 stderr |
| `logging.max_size_mb` | `10` | 单个日志文件上限 |
| `logging.backup_count` | `5` | 历史日志数量 |

POSIX 下日志目录为 `0700`，日志文件为 `0600`；日志路径是符号链接时拒绝写入。

### 9.2 `feedback`

| 字段 | 默认值 | 说明 |
|---|---|---|
| `feedback.sound.mode` | `auto` | `auto` / `desktop` / `buzzer` / `off` |
| `feedback.sound.volume` | `0.8` | 音量（0–1，仅桌面音频生效） |
| `feedback.sound.success_pattern` | `rising` | 成功音调：`rising` / `falling` / `double` / `none` |
| `feedback.sound.failure_pattern` | `falling` | 失败音调：取值同成功音调 |
| `feedback.notifications.mode` | `auto` | `auto` / `always` / `off` |
| `feedback.notifications.timeout_sec` | `6` | 桌面通知超时秒数；必须为非负数 |
| `feedback.notifications.notify_no_photos` | `true` | 无新照片时是否通知 |
| `feedback.notifications.notify_started` | `true` | 识别到相机卡开始同步时是否通知 |
| `feedback.notifications.notify_ejected` | `true` | 程序自动卸载卡片后是否通知 |
| `feedback.notifications.show_mount_point` | `true` | 通知中是否显示挂载点 |

触发时机、平台后端选择、通知事件与推荐组合示例见 [`notifications.md`](notifications.md)；容器、NAS 本机和无头环境的常见组合（例如把声音与通知设为 `"off"`）也在该文档中给出。Linux 蜂鸣器不是 Python 依赖：`buzzer` / `auto` 模式依赖系统 `beep` 命令或可写的 `/dev/console`，各发行版的安装、设备权限与验证步骤见 [`notifications.md`](notifications.md) 第 1.4 节。

### 9.3 `hooks`

外部命令钩子用于无头通知推送或同步后集成（例如触发相册扫描），不内置任何第三方服务适配器：

```yaml
hooks:
  commands:
    # 第一个钩子：本地通知脚本，仅在失败或部分成功时运行
    - command: ["/usr/local/bin/nas-photosync-notify"]  # argv 列表，不经过 shell
      events: ["failure", "partial"]                    # 订阅事件，见下方事件表
      timeout_sec: 10                                   # 单条命令超时秒数，必须为有限正数
    # 第二个钩子：同步后触发相册扫描（示例 HTTP 请求）
    - command: ["curl", "-fsS", "-X", "POST", "http://immich.local/api/scan"]
      events: ["success", "partial"]
      timeout_sec: 10
```

| 字段 | 默认值 | 说明 |
|---|---|---|
| `hooks.commands` | `[]` | 钩子命令列表；空列表表示关闭 |
| `hooks.commands[].command` | 无（必需） | argv 列表或字符串；字符串用 `shlex.split` 拆分，默认不走 shell |
| `hooks.commands[].events` | 无（必需） | 订阅事件列表：`success` / `no_photos` / `partial` / `failure` / `dry_run` / `started` / `ejected` |
| `hooks.commands[].timeout_sec` | `10` | 单条命令超时秒数；必须是有限正数 |

事件说明：

| 事件 | 触发条件 |
|---|---|
| `success` | 同步完成且 `uploaded > 0`、无失败 |
| `no_photos` | 空卡或没有新照片 |
| `partial` | 部分成功：`uploaded > 0` 且存在失败 |
| `failure` | 非良性失败；也包含 `watch` 配置错误、预检失败、等待超时 |
| `dry_run` | `sync/watch --dry-run` 结束；不会被普通 success/failure 订阅收到。`preview` 是本地只读诊断，不触发任何钩子 |
| `started` | 已识别到相机卡、取得同步执行权后、开始扫描前；空卡也触发，`watch` / `watch --loop` / `sync --udev` 同样适用；dry-run、非相机卡、锁冲突与 watch 控制流失败不触发 |
| `ejected` | 程序实际成功自动卸载相机卡之后；`source.eject: never` / `--no-eject`、dry-run、卸载失败、Windows 与无头 `--automount` 服务退出后的清理不触发 |

- 每次同步最多触发一次 `started`、最多一次 `ejected`；顺序固定为 `started` → 同步结果事件 → `ejected`（仅实际卸载成功时）；
- `started` 与 `ejected` 沿用同步结果事件的完整载荷字段集合：`event` 与 `status` 同为 `started` / `ejected`，`exit_code` 为 0，计数为 0，`verification_mode` 为 `off`，`dry_run` / `benign` 为 false，`device` 在显式提供设备名时填充、否则为 `null`；
- `started` 钩子在持有同步操作锁时同步执行，最坏耗时为匹配命令超时之和，会推迟扫描开始；建议为 `started` 订阅使用较短超时或快速脚本；
- 普通 U 盘良性跳过、锁冲突不触发钩子；
- 任意字段非法的条目会被禁用并记录 warning；
- 命令通过 stdin 接收 UTF-8 JSON 对象（含中文时兼容 Windows PowerShell 5.1 等宿主），通过 `NASPHOTOSYNC_*` 环境变量接收字段；脚本必须使用标准 JSON 解析器（如 `ConvertFrom-Json` 或 `json.load`），不要用字符串切片；
- 超时、非零退出、命令不存在只记录 warning，不影响同步结果和退出码，也不阻断后续结果或 `ejected` 事件；
- 命令 stdout/stderr 被捕获，不会污染 `sync --json`；hook 脚本输出诊断或日志时建议使用 UTF-8；
- 推荐使用 argv 列表，尤其在 Windows 上；需要管道/重定向时写包装脚本；
- 不要在命令行参数中写 token 或主题名，由脚本读取环境变量或受保护文件；
- 无头推送示例（ntfy）见 [`notifications.md`](notifications.md)；
- 完整事件载荷与契约见 [`../dev/design/command-hooks-design.md`](../dev/design/command-hooks-design.md)。

命令继承进程原有环境变量；`NASPHOTOSYNC_*` 环境变量映射 stdin JSON 的常用字段（布尔为小写字符串、数值为十进制字符串）：

```text
NASPHOTOSYNC_EVENT        NASPHOTOSYNC_STATUS       NASPHOTOSYNC_EXIT_CODE
NASPHOTOSYNC_DRY_RUN      NASPHOTOSYNC_BENIGN       NASPHOTOSYNC_UPLOADED
NASPHOTOSYNC_FAILED       NASPHOTOSYNC_MOUNT_POINT  NASPHOTOSYNC_HOST_ID
NASPHOTOSYNC_VERSION
```

stdin JSON 另含 `verified`、`size_only`、`verification_mode`、`device`、`detail`、`time` 等字段，这些字段不提供对应环境变量；`mount_point` / `device` 可能为 `null`，无挂载点时 `NASPHOTOSYNC_MOUNT_POINT` 为空字符串。载荷不含逐文件路径、文件名或 GPS。

### 9.4 语言与时区

| 字段 | 默认值 | 说明 |
|---|---|---|
| `timezone` | `Asia/Shanghai` | 缺少其他 UTC 偏移来源时使用的 IANA 默认时区；交互式向导默认使用检测到的系统 IANA 时区，回车接受或输入其他合法时区名 |
| `language` | `auto` | `auto` / `en` / `zh-Hans` |

拍摄时间偏移解析默认使用 EXIF 显式 `OffsetTime*`、GPS UTC 时间与本地时钟差、同相机相邻会话继承和这里的默认时区，不依赖可选扩展。若希望仅凭 GPS 坐标判断所在地时区，可额外安装 `nas-photosync[timezone]`；未安装时仍可正常同步，并在 `doctor` 中显示使用后备偏移来源。可选扩展只影响账本中的 UTC 偏移、绝对拍摄时刻和缺失时间时的本地显示，不会把 IANA 时区名写入账本。Docker 默认镜像同样使用内置后备偏移来源，不包含该可选扩展；需要启用时可直接使用 GHCR 的 `-timezone` 变体（如 `:latest-timezone`），或用 `--build-arg WITH_TIMEZONE=1` 自行构建，见 [`install-nas-docker.md`](install-nas-docker.md) 第 4.1、4.2 节。

---

## 10. 完整默认配置

下面按配置分组列出全部默认值，便于对照和复制；字段含义、取值范围和常见改法见上文各节，示例性路径（如 `/volume1/...`、`~/.ssh/id_ed25519`）应按你的环境替换。

```yaml
config_version: 2

source:                    # 相机卡发现、触发与卸载策略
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

destination:               # 目标后端：sftp / local / webdav
  backend: sftp
  photos_root: ""
  ledger_root: ""
  local:
    photos_dir: ""
    ledger_dir: ""
  sftp:
    host: ""
    port: 22
    username: ""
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

photos:                    # 目标目录布局
  layout: flat

media:                     # 媒体类型开关
  include_videos: true

ledger:                    # NAS 账本格式与校验
  host_id: ""
  verify_segments: true
  segment_max_events: 500

transfer:                  # 上传策略、校验、超时与重试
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

state:                     # 本地持久状态（缓存数据库、清单、镜像、outbox、日志）
  dir: ~/.local/share/nas-photosync
  database: ""
  manifest: ""
  ledger_dir: ""
  outbox_dir: ""
  journal_dir: ""
  lock_path: ""

cache:                     # 本地暂存缓存上限与清理
  dir: ~/.cache/nas-photosync
  max_size_gb: 20
  min_free_gb: 5
  retention_days: 7
  cleanup_on_success: true

fast_skip:                 # 快速跳过与滚动校验
  known: auto
  verify_sample: 50
  full_hash_interval_days: 0
  verified_ttl_days: 0

audit:                     # 远端哈希审计的 nice/ionice
  nice: 19
  ionice_class: 3

logging:                   # 日志级别、位置与轮转
  level: INFO
  file: ~/.local/share/nas-photosync/logs/nasphotosync.log
  max_size_mb: 10
  backup_count: 5

feedback:                  # 声音与桌面通知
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

hooks:                     # 外部命令钩子
  commands: []

timezone: Asia/Shanghai    # 缺少其他偏移来源时使用的默认时区
language: auto             # auto / en / zh-Hans
```

---

## 11. 常见修改场景速查

| 目标 | 要改的字段 / 命令 | 参见 |
|---|---|---|
| 使用本地目录或已挂载共享 | `destination.backend: local`、`destination.local.*` | 本页第 2.2、4.1 节 |
| 使用无 SSH 的原生 WebDAV | `destination.backend: webdav`、`destination.webdav.*` | 本页第 4.3 节 |
| 首次配置或编辑已有配置 | `nasphotosync config init --interactive` | 本页第 1.2 节、[`commands.md`](commands.md) 第 15.2 节 |
| 容器内运行（模板） | `nasphotosync config init --profile nas-docker` | [`commands.md`](commands.md) 第 15.1 节、[`install-nas-docker.md`](install-nas-docker.md) |
| 保留 SD 卡，不自动卸载 | `source.eject: never` | 本页第 5 节、[`install-linux-headless.md`](install-linux-headless.md) |
| 减少通知或调整声音/通知组合 | `feedback.sound.*`、`feedback.notifications.*` | 本页第 9.2 节、[`notifications.md`](notifications.md) |
| 无头通知或同步后集成 | `hooks.commands` | 本页第 9.3 节、[`notifications.md`](notifications.md) |
| 切换按月目录 | `photos.layout: monthly` | 本页第 8.1 节 |
| 链路慢或传大视频 | `transfer.timeout.*` | 本页第 6 节 |

---

## 12. 修改后验证

修改配置后运行 `nasphotosync doctor` 检查配置与目标端（`--json` 输出机器可读结果，容器健康检查可用 `--offline`；选项与退出码见 [`commands.md`](commands.md) 第 16 节，完整首次核验流程见 [`quickstart.md`](quickstart.md)）。如果命令报配置错误，先检查 YAML 缩进、引号和路径是否存在；旧配置可先用 `nasphotosync config migrate --dry-run` 查看迁移结果。若提示某个必填项 `is not configured`，或旧模板里仍有 `YOUR_NAS_HOST` / `YOUR_NAS_USER` 等占位符，运行 `nasphotosync config init --interactive` 重新填写（或编辑 `~/.config/nas-photosync/config.yaml`），再执行 `nasphotosync doctor` 验证。

---

**相关**：[用户文档入口](README.md) · [命令参考](commands.md) · [故障排查](troubleshooting.md)
