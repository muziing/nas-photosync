# 目标后端架构

> 文档类型：设计说明
> 状态：当前（local / SFTP）
> 最后更新：2026-12-15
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
- 未来 `webdav` / `smb` / `ftp` 可按同一契约扩展。

非目标：

- 不在 NAS 上安装 agent；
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
target    → core                   # local/sftp 各自实现文件原语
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
| `contracts.py` | `RemoteFile`、`TargetCapabilities`、异常、`RemoteBackend` / `UploadBackend` / `TargetBackend` |
| `uploader.py` | `UploadEngine`：冲突候选、临时文件、校验、journal 回调、超时 |
| `local.py` | `LocalBackend`：复制、fsync、硬链接不覆盖、哈希、临时清理 |
| `sftp.py` | `SSHConfig` / `SSHBackend`：OpenSSH 命令、SFTP 批量、远端校验 |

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
- 当前两个已实现后端都声明完整能力集，上传引擎直接调用其上传、冲突放置、
  校验与清理原语；
- `transfer.require_atomic_rename` 已由上传引擎消费：流水线预检和上传入口都会
  检查 `TargetCapabilities.atomic_no_overwrite`，强制要求且能力缺失时在开始上传
  前返回 `TARGET_UNSUPPORTED` 拒绝运行；设为 `false` 时允许降级并记录一次
  warning；
- 非 SSH 后端的过期 `.temp` 清理使用目录 mtime，而不是 `find -mmin`。

当前两个后端的能力声明：

| 能力 | `local` | `sftp` |
|---|---|---|
| 原子不覆盖放置 | `os.link`（同文件系统硬链接） | `ln`，回退 `mv -n` |
| 原子替换 | `os.replace` | 远端 `mv -f` |
| 服务端哈希 | 本地 SHA-256 | `sha256sum -z` |
| fsync | 文件 + 目录 | `sync -f` 尽力而为 |
| 递归列目录 / mtime | 直接遍历 / `stat` | `find` / `stat` |
| shell | 本地子进程 | 远端 shell |
| 大小写敏感 | 取决于宿主文件系统 | 恒为 `True` |

未来的 WebDAV/FTP 后端大概率缺失 `remote_hash`、`remote_fsync` 或
`atomic_no_overwrite`，届时必须按上表显式降级。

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
  改名。

`SFTP` 后端：

- 优先 `ln`，回退 `mv -n`；
- `sha256sum -z` 校验；
- `sync -f` 尽力 fsync；
- `sftp -b` 批量，失败逐文件回退。

---

## 5. 路径语义

- 远程后端：`destination.photos_root` / `destination.ledger_root` 是 NAS
  内逻辑绝对路径；
- 本地后端：`destination.local.photos_dir` / `local.ledger_dir` 是本机/
  容器内实际目录；
- 账本事件中的 `name` 始终是相对照片根目录的路径，因此两类后端可以共享
  同一账本。

`LocalBackend(None)` 表示按绝对路径直接访问；传入 `root` 时用于测试隔离。

---

## 6. 配置与装配

只有 `app/runtime.py` 负责选择具体后端：

```text
config.destination.backend
  ├─ local → LocalBackend(None)
  ├─ sftp  → SSHBackend(build_ssh_config(config))
  └─ 其他  → 明确报错（不支持的 backend）
```

`SyncDeps` 持有 `TargetBackend`，不再持有 `ssh_config`；SSH 主机密钥检查
通过 `backend.check_known_host()` 统一调用，本地后端返回 `True`。

---

## 7. 触发与部署

| 部署形态 | 触发 | 目标后端 | 说明 |
|---|---|---|---|
| Linux 桌面 | udev 或手动 `watch` | `sftp` 或 `local` | 卡由桌面自动挂载 |
| Linux 无头 | udev + 系统级挂载 | `sftp` 或 `local` | 见 `install-linux-headless.md` |
| Windows 桌面 | 手动 `watch` | `sftp`（或本地目录 `local`） | 不自动卸载、不开机自启 |
| NAS 本机 | 手动或 systemd timer | `local` | 卡由 NAS 挂载 |
| NAS 容器 | `watch --loop` | `local` | bind mount + 只读卡目录，不使用 privileged |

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
- `tests/target/test_remote_ssh.py`：SSHConfig / SSHBackend 命令构造；
- `tests/target/test_uploader*.py`：UploadEngine 校验、冲突、超时、安全与 journal；
- `tests/integration/test_local_backend.py`：local 后端端到端、不调用 SSH；
- `tests/app/test_watch_loop.py`：常驻循环、信号、锁冲突；
- `tests/cli/test_config_commands.py`：config init/migrate；
- `tests/cli/test_system.py`、`tests/cli/test_cli.py`：doctor 与命令级预检。

---

## 9. 后续扩展

新增 WebDAV/SMB/FTP 时：

1. 实现 `TargetBackend` 契约，声明真实能力；
2. 复用 `UploadEngine`，不复制冲突/校验/临时文件逻辑；
3. 明确 `place_no_overwrite` 的服务端语义与降级策略；
4. 增加契约测试和真实服务器/容器验收；
5. 更新 `configuration.md`、平台矩阵和本页能力表。

当前推荐：SMB/WebDAV/NFS 优先由操作系统挂载后使用 `local`；原生 WebDAV
成本可控，原生 SMB 成本最高，FTP 不作为核心。
