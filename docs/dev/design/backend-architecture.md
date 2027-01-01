# 目标后端架构

> 文档类型：设计说明
> 状态：当前（local / SFTP / WebDAV）
> 最后更新：2027-01-01
> 读者：需要新增目标后端、调整上传流程或理解后端能力差异的开发者
>
> 相关文档：
> [`upload-safety-design.md`](upload-safety-design.md)（落盘、不覆盖与校验）、
> [`webdav-backend-design.md`](webdav-backend-design.md)（WebDAV 协议与已知限制）、
> [`ledger-design.md`](ledger-design.md)（账本路径与完整性边界）、
> [`docker-deployment-design.md`](docker-deployment-design.md)（容器部署）、
> [`../security-hardening.md`](../security-hardening.md)（命令与路径安全基线）、
> [`../architecture.md`](../architecture.md)（包结构与依赖方向）

---

## 1. 目标

把“目标端”从 SSH 专用逻辑中抽出来，使同步流水线只依赖一组能力契约：

- `local`：NAS 本机目录、Docker bind mount、OS 已挂载的 SMB/WebDAV/NFS。
- `sftp`：现有 SSH/SFTP 后端。
- `webdav`：原生 HTTP/HTTPS WebDAV 后端（可选依赖 `nas-photosync[webdav]`）。

非目标：不在 NAS 上安装 agent；不做原生 `smb` / `ftp` 后端（WebDAV 已覆盖 NAS 不支持或不想开启 SSH 的场景，SMB/NFS 由操作系统挂载后使用 `local`，单独实现协议成本高、收益低）；不做多目标/第二份副本；不引入并行上传；不把协议差异泄漏到 `sync/`。

---

## 2. 分层与模块职责

`target/` 只依赖 `core/` 与可选第三方库，不导入 `media/`、`source/`、`sync/`、`app/`。模块职责：

| 模块 | 职责 |
|---|---|
| `contracts.py` | `RemoteFile`、`TargetCapabilities`、异常、协议中立的 `RemoteBackend` / `UploadBackend` 契约、二者组合的 `TargetBackend` 协议与 `download_file` 契约 |
| `uploader.py` | `UploadEngine`：冲突候选、临时文件、校验、journal 回调、超时与改名重试；只依赖 `target.contracts`，不导入任何具体后端 |
| `local.py` | `LocalBackend`：复制、fsync、硬链接不覆盖、哈希、临时清理 |
| `sftp.py` | `SSHConfig` / `SSHBackend`：OpenSSH 命令、SFTP 批量、远端校验 |
| `webdav.py` | `WebDAVConfig` / `WebDAVClient` / `WebDAVBackend`：隔离 `httpx`、流式 PUT/GET、PROPFIND、MOVE 不覆盖/替换、临时清理 |

完整依赖方向见 [`../architecture.md`](../architecture.md)。上传引擎直接调用各后端的上传、冲突放置、校验与清理原语；新增后端必须复用 `UploadEngine`，不复制冲突/校验/临时文件逻辑。

`UploadBackend` 只包含协议中立原语：能力声明、连接检查、目录、上传/批量上传、不覆盖放置、远端大小/哈希、持久化提示、删除和临时文件清理。`remove_temp_files(names, *, temp_dir=...)` 由引擎显式传入临时目录，后端不再保存或接收引擎状态。`run_script`、`run_sync`、`remove_temp_chunk`、`run_sftp_batch`、`upload_one_sftp` 等 SSH/SFTP 专属方法只属于 `SSHBackend`，`LocalBackend` 与 `WebDAVBackend` 不实现兼容桩。`target/__init__.py` 只重导出契约成员，具体后端类由 `app/runtime.py` 或测试直接从各自子模块导入。

---

## 3. 能力模型

`TargetCapabilities` 显式声明：`atomic_no_overwrite`（能否“目标不存在才放置”）、`atomic_replace`（能否临时文件原子替换）、`remote_hash`（能否服务端 SHA-256）、`remote_fsync`（能否 fsync）、`recursive_list` / `mtime`（目录与清理能力）、`remote_shell`（是否支持远端 shell）、`case_sensitive` / `max_path_chars`。

能力声明描述后端的真实契约；新增后端时必须如实声明，能力缺失必须显式降级或失败，不能静默改变安全语义。当前消费点：

- `verify-card` 消费 `case_sensitive` 做远端位置大小写匹配。
- `transfer.require_atomic_rename` 由上传引擎消费：流水线预检和上传入口都会检查 `atomic_no_overwrite`，强制要求且能力缺失时返回 `TARGET_UNSUPPORTED` 拒绝运行；设为 false 时允许降级并记录一次 warning。
- 非 SSH 后端的过期临时清理使用目录 mtime，而不是远端 find。
- `webdav` 的 `remote_hash=false` 表示服务端不能直接计算哈希；`sha256()` / `hash_files()` 仍实现，但通过流式下载在客户端计算。`remote_shell=false` 只表示没有远端 shell，不再阻止导入/采纳：无 shell 后端通过 `download_file()` 流式下载到本地临时文件，由 `sync/remote_scan.py` 计算哈希并解析元数据；有 shell 的 local/SFTP 保留 `exiftool` 路径。

当前三个后端的能力声明：

| 能力 | `local` | `sftp` | `webdav` |
|---|---|---|---|
| 原子不覆盖放置 | `os.link`（同文件系统硬链接） | `ln`，回退 `mv -n` | 预检查 + `MOVE Overwrite: F`（412 视为 exists） |
| 原子替换 | `os.replace` | 远端 `mv -f` | 临时文件 PUT + `MOVE Overwrite: T` |
| 服务端哈希 | 本地 SHA-256 | `sha256sum -z` | 无（流式下载客户端计算） |
| fsync | 文件 + 目录 | `sync -f` 尽力而为 | 无（no-op） |
| 递归列目录 / mtime | 直接遍历 / stat | `find` / stat | `PROPFIND Depth: 1` BFS / `getlastmodified`（可缺失） |
| shell / 元数据命令 | 本地子进程（argv `exiftool`，无 shell；`remote_shell=True` 用于统一选择本机 exiftool 路径） | 远端 shell（绝对路径 + `--`） | 不支持 |
| 流式下载到本地文件 | 本地复制 | `sftp get` 批处理 | 流式 GET（无 Range 依赖） |
| 大小写敏感 | 取决于宿主文件系统 | 恒为 True | 由 `destination.webdav.case_sensitive` 配置，默认 True |

任何未来新增后端若缺失能力，必须按上表显式降级或在入口拒绝。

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

上传引擎只通过 `UploadBackend` 协议访问后端，不读取或修改后端的 SSH/SFTP 状态；临时目录由引擎计算并通过 `remove_temp_files`/`cleanup_stale_temp` 参数显式传递。

各后端的关键差异：

- **local**：复制到同文件系统 `.temp`，fsync 后硬链接到最终路径；目标已存在返回 exists，再由上传器按内容哈希决定复用或改名；不支持硬链接时返回 error，不会退化为可能覆盖目标的改名。本地 `exiftool` 导入使用 argv 列表直接调用，不使用 shell。
- **SFTP**：优先 `ln`，回退 `mv -n`；远端哈希校验；尽力 fsync；SFTP 批处理失败逐文件回退；所有平台单文件与批量上传统一使用 `sftp put`，不再走旧版 `scp` 的远端 shell 路径解释。批处理路径与远端 shell 命令经过严格校验、绝对 POSIX 路径与 `--` 选项终止；SSH 安全开关、主机/用户名/端口校验与 ControlPath 私有目录见安全基线 SEC-07/SEC-08。
- **WebDAV**：流式 PUT 上传到 `.temp`，显式 Content-Length；HEAD/PROPFIND 做 size 校验，流式 GET 回算 SHA-256 做 hash 校验与冲突复用；放置前先检查最终路径，再用绝对 Destination + `Overwrite: F` MOVE；412 视为已存在，超时/断连/5xx 后短超时探测最终与临时文件状态，确认可安全重试时返回 retry；任何情况下都不覆盖最终文件。无远端 shell/fsync/服务端哈希；审计、导入/采纳均通过流式下载在客户端计算哈希。协议细节与资源上限见 [`webdav-backend-design.md`](webdav-backend-design.md)。

`place_no_overwrite` 的单次尝试由各后端实现超时与结果分类，返回 `new` / `exists` / `retry` / `error`；重试循环由 `UploadEngine` 按 `transfer.rename.*` 统一执行。账本段 `write_text_atomic` 使用覆盖式替换语义，不纳入该重试策略。完整不覆盖、冲突复用、校验门控与恢复语义见 [`upload-safety-design.md`](upload-safety-design.md)。

---

## 5. 路径语义

- 远程后端：`destination.photos_root` / `destination.ledger_root` 是 NAS 内逻辑绝对路径。
- 本地后端：`destination.local.photos_dir` / `ledger_dir` 是本机/容器内实际目录。
- 账本事件中的 `name` 始终是相对照片根目录的路径，因此两类后端可以共享同一账本。
- 来自卡片、本地或远端的文件名经过统一规范化；扫描器拒绝控制字符、非法 UTF-8 字节/路径分隔符，重命名器处理 Windows 非法字符、保留设备名、尾随空格/点与超长截断。具体规则见安全基线 SEC-01/SEC-11。
- SFTP 批处理参数与远端列表输出严格校验，拒绝控制字符、引号、反斜杠、通配符、`..` 段与非法字节；账本客户端对所有后端的远端列表项统一校验规范相对路径，并在拼接本地镜像/outbox 后做包含性检查。账本路径边界见 [`ledger-design.md`](ledger-design.md)。
- `LocalBackend` 的遍历与文件操作不跟随符号链接，始终限制在配置根内；根自身作为信任锚，只检查根以下路径组件。上传临时文件保留目标端默认权限，避免改变 NAS 上照片的共享权限；账本段与敏感本地文件使用私有权限原子写。

---

## 6. 配置与装配

只有 `app/runtime.py` 负责选择并构造具体后端（`doctor` 的在线检查与配置向导的连通性探测也统一调用 `runtime.build_backend`，不直接实例化后端类；`doctor` 会传入预检阶段已校验的 SSH/WebDAV 配置避免重复解析和告警）：

```text
config.destination.backend
  ├─ local  → LocalBackend
  ├─ sftp   → SSHBackend(build_ssh_config(config))
  ├─ webdav → WebDAVBackend(build_webdav_config(config))
  └─ 其他   → 明确报错（不支持的 backend）
```

`WebDAVBackend` 构造时延迟导入 `httpx`，缺失时由 CLI/doctor/watch 转换为安装提示，不在基础安装中引入第三方 HTTP 依赖。`SyncDeps` 持有 `TargetBackend`，不再持有 `ssh_config`；SSH 主机密钥检查通过 `backend.check_known_host()` 统一调用，本地与 WebDAV 后端返回 True。除 `app/runtime.py` 外，`app/config_validation.py`、`app/doctor.py`、`app/watch.py` 仅按白名单调用 `target.webdav` 的纯校验函数、异常或可选依赖探测辅助，不直接构造具体后端（白名单见 `tests/test_architecture.py` 与 [`../architecture.md`](../architecture.md) 第 3 节）。

---

## 7. 触发与部署摘要

| 部署形态 | 触发 | 目标后端 | 说明 |
|---|---|---|---|
| Linux 桌面 | udev 或手动 `watch` | sftp / local / webdav | 卡由桌面自动挂载；WebDAV 需 extra |
| Linux 无头 | udev（可加 `--automount`）或系统级挂载 | sftp / local / webdav | 见用户无头安装文档 |
| Windows 桌面 | 手动 `watch` | sftp / local / webdav | 不自动卸载、不开机自启 |
| NAS 本机 | 手动或 systemd timer | local | 卡由 NAS 挂载 |
| NAS 容器 | `watch --loop` | local（默认镜像不内置 WebDAV extra） | bind mount + 只读卡目录，不使用 privileged |

容器部署的镜像结构、挂载契约、权限模型、卡片标识与分发方式见 [`docker-deployment-design.md`](docker-deployment-design.md)；用户步骤见 [`../../user/install-nas-docker.md`](../../user/install-nas-docker.md)；实机结论见 [`../test-plans/nas-docker-test-plan.md`](../test-plans/nas-docker-test-plan.md)。容器内有两个与环境相关的前提：卡目录必须由宿主挂载后只读 bind 进来；稳定卡片标识依赖 `/run/udev` 只读挂载，读不到 UUID 时 fast-skip 退化为全量哈希。

---

## 8. 后续扩展与协议决策

当前目标后端为 `local`、`sftp` 与原生 `webdav`。原生 SMB/FTP 后端已明确不做：WebDAV 已覆盖“NAS 不支持或不想开启 SSH”的场景，SMB/NFS 可继续由操作系统挂载后使用 `local`；再实现原生 SMB/FTP 的原子不覆盖、校验、权限与测试成本远高于实际收益，因此不再保留配置占位，也不作为待实现功能。

若确有新的目标协议需求，先重新评估需求与安全语义，再按以下步骤扩展：

1. 实现 `RemoteBackend` 与 `UploadBackend` 契约（组合为 `TargetBackend`），声明真实能力。
2. 复用 `UploadEngine`，不复制冲突/校验/临时文件逻辑。
3. 明确 `place_no_overwrite` 的服务端语义与降级策略。
4. 增加契约测试和真实服务器/容器验收。
5. 更新用户配置文档、平台矩阵和本页能力表。

原生 WebDAV 已按同一契约实现，既可直连 NAS 的 WebDAV 入口，也可继续由操作系统挂载后使用 `local`。测试分层与门禁见 [`../testing.md`](../testing.md)；本文不维护测试文件清单。
