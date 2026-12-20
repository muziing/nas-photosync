# 目标后端架构

> 文档类型：设计说明
> 状态：当前（local / SFTP / WebDAV）
> 最后更新：2026-12-20
> 读者：需要新增目标后端、调整上传流程或部署到 NAS/容器的开发者
>
> 相关文档：
> [`../../architecture.md`](../architecture.md)、
> [`upload-safety-design.md`](upload-safety-design.md)、
> [`watch-mode-design.md`](watch-mode-design.md)、
> [`card-detection-design.md`](card-detection-design.md)

---

## 1. 目标

把“目标端”从 SSH 专用逻辑中抽出来，使同步流水线只依赖一组能力契约：

- `local`：NAS 本机目录、Docker bind mount、OS 已挂载的 SMB/WebDAV/NFS；
- `sftp`：现有 SSH/SFTP 后端；
- `webdav`：原生 HTTP/HTTPS WebDAV 后端（可选依赖 `nas-photosync[webdav]`）。

非目标：

- 不在 NAS 上安装 agent；
- 不做原生 `smb` / `ftp` 后端：WebDAV 已覆盖 NAS 不支持或不想开启 SSH 的
  场景，SMB/NFS 由操作系统挂载后使用 `local`，单独实现协议成本高、收益低；
- 不做多目标/第二份副本；
- 不引入并行上传；
- 不把协议差异泄漏到 `sync/`。

---

## 2. 分层

```text
core
  ↑
platforms → core
storage   → core
target    → core                   # local/sftp/webdav 各自实现文件原语
media     → core
source    → media
ledger    → core, target, storage
sync      → core, platforms, media, source, storage, target, ledger
app       → 以上全部（组合根）
cli       → app, core
```

`target/` 包含：

| 模块 | 职责 |
|---|---|
| `contracts.py` | `RemoteFile`、`TargetCapabilities`、异常（含 `TargetNotFoundError`）、`RemoteBackend` / `UploadBackend` / `TargetBackend`、`download_file` 契约 |
| `uploader.py` | `UploadEngine`：冲突候选、临时文件、校验、journal 回调、超时 |
| `local.py` | `LocalBackend`：复制、fsync、硬链接不覆盖、哈希、临时清理 |
| `sftp.py` | `SSHConfig` / `SSHBackend`：OpenSSH 命令、SFTP 批量、远端校验 |
| `webdav.py` | `WebDAVConfig` / `WebDAVClient` / `WebDAVBackend`：隔离 `httpx`、流式 PUT/GET、PROPFIND、MOVE 不覆盖、MOVE 替换、临时清理 |

---

## 3. 能力模型

`TargetCapabilities` 显式声明：

- `atomic_no_overwrite`：能否“目标不存在才放置”；
- `atomic_replace`：能否临时文件原子替换；
- `remote_hash`：能否服务端 SHA-256；
- `remote_fsync`：能否 fsync；
- `recursive_list` / `mtime`：目录与清理能力；
- `remote_shell`：是否支持远端 shell；
- `case_sensitive` / `max_path_chars`。

能力声明描述后端的真实契约；新增后端时必须如实声明，能力缺失必须显式降级
或失败，不能静默改变安全语义。当前实现中：

- `verify-card` 消费 `case_sensitive` 做远端位置大小写匹配；
- `local` / `sftp` 声明完整能力集，`webdav` 如实声明缺失的服务端哈希、
  fsync 与远端 shell；上传引擎直接调用各后端的上传、冲突放置、校验与清理
  原语；
- `transfer.require_atomic_rename` 已由上传引擎消费：流水线预检和上传入口都会
  检查 `TargetCapabilities.atomic_no_overwrite`，强制要求且能力缺失时在开始上传
  前返回 `TARGET_UNSUPPORTED` 拒绝运行；设为 `false` 时允许降级并记录一次
  warning；
- 非 SSH 后端的过期 `.temp` 清理使用目录 mtime，而不是 `find -mmin`；
- `webdav` 的 `remote_hash=false` 表示服务端不能直接计算哈希；`sha256()` /
  `hash_files()` 仍实现，但通过流式下载在客户端计算。`remote_shell=false`
  只表示没有远端 shell，不再阻止 `import-nas` 与 `audit --hash --adopt`：
  无 shell 后端通过 `RemoteBackend.download_file()` 流式下载到本地临时文件，
  由 `sync/remote_scan.py` 计算哈希并解析元数据；有 shell 的 `local`/`sftp`
  保留 `exiftool` 路径。

当前三个后端的能力声明：

| 能力 | `local` | `sftp` | `webdav` |
|---|---|---|---|
| 原子不覆盖放置 | `os.link`（同文件系统硬链接） | `ln`，回退 `mv -n` | 预检查 + `MOVE Overwrite: F`（412 视为 exists） |
| 原子替换 | `os.replace` | 远端 `mv -f` | 临时文件 PUT + `MOVE Overwrite: T` |
| 服务端哈希 | 本地 SHA-256 | `sha256sum -z` | 无（流式下载客户端计算） |
| fsync | 文件 + 目录 | `sync -f` 尽力而为 | 无（no-op） |
| 递归列目录 / mtime | 直接遍历 / `stat` | `find` / `stat` | `PROPFIND Depth: 1` BFS / `getlastmodified`（可缺失） |
| shell / 元数据命令 | 本地子进程（仅 argv `exiftool`，无 shell；能力字段 `remote_shell=True` 用于统一选择本机 exiftool 路径） | 远端 shell（绝对路径 + `--`） | 不支持（`TargetUnsupportedError`） |
| 流式下载到本地文件 | 本地复制 | `sftp get` 批处理 | 流式 `GET`（`download_file`，无 Range 依赖） |
| 大小写敏感 | 取决于宿主文件系统 | 恒为 `True` | 由 `destination.webdav.case_sensitive` 配置，默认 `True` |

任何未来新增的后端若缺失能力，必须按上表显式降级或在入口拒绝。

---

## 4. 上传流程

```text
UploadEngine
  ├─ ensure_dir(photo_root/.temp, final dirs)
  ├─ backend.upload_many/upload   → 临时文件
  ├─ backend.remote_size/sha256   → 校验
  ├─ backend.place_no_overwrite   → 最终路径
  ├─ backend.sync_paths           → 尽力 fsync
  └─ journal 更新 / 账本事件
```

`local` 后端：

- 复制到同文件系统的 `.temp`，`fsync` 后 `os.link` 到最终路径；
- 目标已存在返回 `exists`，再由上传器按内容哈希决定复用或改名；
- 不支持硬链接时返回 `error`，上传器按失败处理，不会退化为可能覆盖目标的
  改名；
- 本地 `exiftool` 导入通过 `run_exiftool(photo_root, timeout)` 使用 argv
  列表直接调用且参数前带 `--`，不使用 shell，也不提供 `run_shell`
  （2026-12-19，SEC-08）；路径必须是绝对路径、非 `-` 开头且不含控制字符/
  NUL。

`SFTP` 后端：

- 优先 `ln`，回退 `mv -n`；
- `sha256sum -z` 校验；
- `sync -f` 尽力 fsync；
- `sftp -b` 批量，失败逐文件回退；单文件与批量上传在所有平台统一使用
  `sftp put`，不再走旧版 OpenSSH `scp` 的远端 shell 路径解释；
- 批处理 put/get 路径先经严格校验（拒绝控制字符、双引号、反斜杠、glob
  通配符与 `..` 段）再用双引号引用；`run_sftp_batch` 同时拒绝空命令或含
  控制字符的命令行，避免批处理文件被拆行注入；
- 所有远程 shell 命令（`mkdir -p --`、`find --`、`cat --`、`mv -f --`、
  `rm -f --`、`sha256sum -z --`、`stat -c %s --`、`sync -f --` 等）强制绝对
  POSIX 路径并显式使用 `--` 结束选项解析；配置路径不是绝对路径、含 `..`/
  `.`/空段/控制字符/代理项时拒绝，`run_sync` 与 `remove_temp_chunk` 对已引用
  路径也会解析校验后重新引用（2026-12-19，SEC-08）；远端 `exiftool` 在路径前
  使用 `--`，返回码大于 1 才失败；
- SSH 参数安全：`build_ssh_config` 用 `_parse_bool` 解析
  `strict_host_key_checking` / `batch_mode`，YAML `null`、字符串或非法值回退
  `true` 并告警；显式 `false` 按 fail-closed 拒绝（`doctor` 与 `watch` 预检
  报错），`SSHConfig` 直接构造也拒绝非 `True` 的开关作为纵深防御，命令参数
  始终包含 `StrictHostKeyChecking=yes` 与 `BatchMode=yes`；`host` /
  `username` 禁止以 `-` 开头、空白/控制字符及分隔符，避免被 OpenSSH 当作
  选项；端口严格校验为 1–65535 的整数（拒绝布尔、浮点、字符串与越界值）；
  POSIX `ControlPath` 默认位于用户专属 `$XDG_RUNTIME_DIR/nas-photosync`
  私有目录（`0700`，包含 `%C`），缺失或不可用时回退到临时目录下按 UID 隔离
  的 `0700` 目录。

`WebDAV` 后端配置安全：`normalize_webdav_url` 的解析/校验错误使用固定脱敏
文案，不回显原始 URL、userinfo 凭据或底层解析异常文本，避免凭据进入异常/
日志/`doctor` 输出；`load_password_file` 通过 `open_regular_file`
（`O_NOFOLLOW` + `fstat`）打开后再校验 POSIX 属主与权限（`chmod 600`），
符号链接错误（含 `ELOOP` / `symbolic link`）映射为固定文案，拒绝符号链接与
过宽权限，Windows 跳过权限位检查。

`WebDAV` 后端：

- 流式 PUT 上传到 `.temp`，显式 `Content-Length`，不整文件入内存；
- `HEAD Content-Length`（回退 `PROPFIND`）做 size 校验，`GET` 流式下载回算
  SHA-256 做 hash 校验与冲突复用；
- 放置前先 `PROPFIND` 检查最终路径，再用绝对 `Destination` + `Overwrite: F`
  发 `MOVE`；`412` 视为已存在，超时/断连/5xx 后短超时探测最终与临时文件
  状态，确认可安全重试时返回 `retry`，由上传引擎按 `transfer.rename.*`
  策略重试；任何情况下都不覆盖最终文件；
- 临时文件删除失败不影响主结果，过期清理只删除有可解析 mtime 的旧文件；
- 无远端 shell / fsync / 服务端哈希；上传校验、`audit --hash` 与账本导入/采纳
  均通过流式下载在客户端计算哈希，导入/采纳的临时文件占用最大单文件空间。

`place_no_overwrite(temp_path, final_path, *, timeout=None)` 的单次尝试由各后端
实现超时与结果分类，返回 `new` / `exists` / `retry` / `error`；重试循环由
`UploadEngine` 按 `RenamePolicy`（`transfer.rename.*`）统一执行。账本段
`write_text_atomic` 使用覆盖式替换语义，不纳入该重试策略。

SFTP `list_files` 改用以 NUL 分隔的 `find` 输出，避免恶意远端文件名中的换行或
制表符伪造多行条目；任何越界或含控制字符的条目都会触发错误而不是被解析为合法
文件。账本路径校验和本地包含性边界见 `ledger-design.md` §4.4。

---

## 5. 路径语义

- 远程后端：`destination.photos_root` / `destination.ledger_root` 是 NAS
  内逻辑绝对路径；
- 本地后端：`destination.local.photos_dir` / `local.ledger_dir` 是本机/
  容器内实际目录；
- 账本事件中的 `name` 始终是相对照片根目录的路径，因此两类后端可以共享
  同一账本；
- 来自卡片、本地或远端的文件名经过 `core/filenames.py` 统一规范化：扫描器
  拒绝控制字符、非法 UTF-8 字节（surrogateescape 代理项）/路径分隔符，重命名器
  替换 Windows 非法可打印字符与 glob 方括号、去掉尾随空格/点、处理保留设备名
  并按 UTF-8 字节截断（保留扩展名，最终不超过 255 字节）；本地缓存暂存路径
  同样经过规范化并预留 `.part` 后缀长度；
- SFTP 批处理参数携带 `/` 作为路径分隔符，但拒绝控制字符、代理项、引号、
  反斜杠、通配符与 `..` 段，远端下载路径和本地临时目标都受同样约束；
- SFTP `list_files` 使用 NUL 分隔的 `find -printf '%P\0%s\0%T@\0'` 输出并以
  `surrogateescape` 解码、严格解析三元组，拒绝残缺输出、绝对路径、`..`、反斜杠、
  控制字符、代理项/非法字节与 `U+FFFD` 条目（合法 UTF-8 文件名保持可解析）；
- 账本客户端对所有后端的远端列表项统一校验 `<host_id>/<segment>.jsonl` 规范
  相对路径，并在拼接本地镜像/outbox 后做包含性检查；`LocalBackend(root=...)`
  也拒绝解析后越出配置根目录的路径；
- `LocalBackend` 的 `list_files`/`hash_files` 使用不跟随符号链接的遍历（跳过
  符号链接目录/文件与非普通文件，且始终限制在 `root` 内）；`_local_path`
  逐段 `lstat` 拒绝中间/最终符号链接与非目录组件，避免根内 `.temp -> photos`
  等重定向。`root` 自身作为信任锚（允许把根目录指向挂载目录或符号链接目录，
  不检查根自身），只检查根以下的路径组件，并在调用 `open_regular_file` 时
  传入可信根前缀以免误拒符号链接根；`root=None` 时对绝对/相对路径分别从
  文件系统根或当前目录逐段校验（含首个相对组件）；`read_text`、
  `sha256`、`sync_paths`、`download_file` 与 `upload` 以 `O_NOFOLLOW` 打开并
  校验普通文件，临时清理只删除普通文件；`cleanup_stale_temp`/
  `remove_temp_files`/`remove_temp_chunk` 在 POSIX 下通过已校验的目录 fd
  （`O_DIRECTORY|O_NOFOLLOW`）枚举与删除，并拒绝解析后偏离预期临时目录的
  路径；`place_no_overwrite` 通过已校验 fd、目录 fd 与
  `os.link(..., follow_symlinks=False)` 创建硬链接，放置后校验最终 inode/
  device 与临时 fd 一致；`write_text_atomic` 使用同目录随机临时文件 + `fsync`
  + `os.replace` 原子替换，文件权限为 `0o600`（`_local_path` 预先拒绝符号链接
  目标）；上传临时文件仍保留目标端默认权限，避免改变 NAS 上照片的共享权限。

`LocalBackend(None)` 表示按绝对路径直接访问；传入 `root` 时用于测试隔离。

---

## 6. 配置与装配

只有 `app/runtime.py` 负责选择具体后端：

```text
config.destination.backend
  ├─ local  → LocalBackend(None)
  ├─ sftp   → SSHBackend(build_ssh_config(config))
  ├─ webdav → WebDAVBackend(build_webdav_config(config))
  └─ 其他   → 明确报错（不支持的 backend）
```

`WebDAVBackend` 构造时延迟导入 `httpx`，缺失时由 CLI/doctor/watch 转换为安装
提示，不在基础安装中引入第三方 HTTP 依赖。`SyncDeps` 持有 `TargetBackend`，
不再持有 `ssh_config`；SSH 主机密钥检查通过 `backend.check_known_host()`
统一调用，本地与 WebDAV 后端返回 `True`。

---

## 7. 触发与部署

| 部署形态 | 触发 | 目标后端 | 说明 |
|---|---|---|---|
| Linux 桌面 | udev 或手动 `watch` | `sftp`、`local` 或 `webdav` | 卡由桌面自动挂载；WebDAV 需安装 `[webdav]` extra |
| Linux 无头 | udev（可加 `--automount` 自动只读挂载/卸载）或系统级挂载 | `sftp`、`local` 或 `webdav` | 见 `install-linux-headless.md`；WebDAV 需安装 `[webdav]` extra |
| Windows 桌面 | 手动 `watch` | `sftp`、`local` 或 `webdav` | 不自动卸载、不开机自启；WebDAV 需安装 `[webdav]` extra |
| NAS 本机 | 手动或 systemd timer | `local` | 卡由 NAS 挂载 |
| NAS 容器 | `watch --loop` | `local`（默认镜像；不内置 WebDAV extra） | bind mount + 只读卡目录，不使用 privileged |

容器部署的镜像结构、挂载契约、权限模型、卡片标识与分发方式见
[`docker-deployment-design.md`](docker-deployment-design.md)；用户步骤见
[`../../user/install-nas-docker.md`](../../user/install-nas-docker.md)；
实机结论见 [`../test-plans/nas-docker-test-plan.md`](../test-plans/nas-docker-test-plan.md)。
本页只描述与后端契约相关的部分。

容器内有两个与环境相关的前提，不属于后端契约：

- 卡目录必须由宿主挂载后只读 bind 进来；
- 稳定卡片标识依赖 `/run/udev` 只读挂载（详见 Docker 设计文档第 5.2 节）；
  读不到 UUID 时 fast-skip 会退化为全量哈希。

---

## 8. 测试

- `tests/target/test_remote.py`：LocalBackend 文件、传输、清理与错误分支；
- `tests/target/test_local_security.py`：LocalBackend 符号链接跳过、根目录
  包含性、原子写 `0o600` 与敏感清理分支；
- `tests/target/test_remote_ssh.py`：SSHConfig / SSHBackend 命令构造；
- `tests/app/test_ssh_config_security.py`：SSH 安全开关、主机/用户名校验、
  `doctor` 与 `watch` 预检拒绝非法 SFTP 配置；
- `tests/target/test_remote.py`：ControlPath 用户专属目录/回退与权限、SSH 字段校验；
- `tests/target/test_sftp_safety.py`：恶意/畸形文件名的 SFTP 批处理注入拒绝、
  单条命令断言与 POSIX 上传统一走 `sftp put`；
- `tests/target/test_webdav.py`、`test_webdav_protocol.py`：WebDAV 配置、认证、
  TLS、路径编码、PROPFIND、哈希、上传引擎集成与错误映射；
- `tests/target/webdav_fake.py`：仅标准库的内存 fake WebDAV 服务端，不访问真实
  NAS；`tests/integration/test_webdav_packaging.py` 覆盖可选依赖与 wheel 契约，
  `tests/integration/test_webdav_probe.py` 覆盖实机探测脚本；
- `tests/target/test_uploader*.py`：UploadEngine 校验、冲突、超时、安全与 journal；
- `tests/integration/test_local_backend.py`：local 后端端到端、不调用 SSH；
- `tests/sync/test_remote_scan.py`：无远端 shell 客户端扫描、过滤、元数据解析与
  临时文件清理；
- `tests/integration/test_webdav_backend.py`：WebDAV 账本往返、单次下载审计采纳/
  导入、失败不写账本、doctor 与 watch 预检；
- `tests/app/test_watch_loop.py`：常驻循环、信号、锁冲突；
- `tests/cli/test_config_commands.py`：config init/migrate；
- `tests/cli/test_system.py`、`tests/cli/test_cli.py`：doctor 与命令级预检。

---

## 9. 后续扩展与协议决策

当前目标后端为 `local`、`sftp` 与原生 `webdav`。原生 SMB/FTP 后端已明确不做：
WebDAV 已经覆盖“NAS 不支持或不想开启 SSH”的场景，几乎所有 NAS 都提供
WebDAV；SMB/NFS 可以继续由操作系统挂载后使用 `local`。再实现原生 SMB/FTP
协议的原子不覆盖、校验、权限与测试成本远高于实际收益，因此不再保留配置占位，
也不作为待实现功能。若确有新的目标协议需求，先重新评估需求与安全语义，再按
以下步骤扩展：

1. 实现 `TargetBackend` 契约，声明真实能力；
2. 复用 `UploadEngine`，不复制冲突/校验/临时文件逻辑；
3. 明确 `place_no_overwrite` 的服务端语义与降级策略；
4. 增加契约测试和真实服务器/容器验收；
5. 更新 `configuration.md`、平台矩阵和本页能力表。

原生 WebDAV 已按同一契约实现（见
[`webdav-backend-design.md`](webdav-backend-design.md)），既可直连 NAS 的
WebDAV 入口，也可继续由操作系统挂载后使用 `local`。
