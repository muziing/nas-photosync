# Windows 桌面安装与使用

> 文档类型：平台安装指南
> 状态：当前
> 适用平台：Windows 10/11
> 最后更新：2027-01-01

Windows 上使用本地 `watch` 模式：运行一次命令，等待一张卡并同步一次后退出（单次模式）。Windows 不提供内置的自动触发、自动卸载和开机自启；需要长期无人值守时，可用 Windows 任务计划在登录时或按设定周期重复运行单次 `nasphotosync watch`（每次只处理一张卡），不建议依赖常驻循环 `--loop`。

---

## 1. 准备软件

- Python 3.12 或更高版本（安装时勾选 “Add python.exe to PATH”）；
- [uv](https://docs.astral.sh/uv/) 或 [pipx](https://pipx.pypa.io/)；
- 使用 `backend: sftp` 时需要 “OpenSSH Client” 可选功能（包含 `ssh`、`sftp`、`ssh-keygen`），可在“设置 → 系统 → 可选功能”中安装。`backend: local` 与 `backend: webdav` 不需要 OpenSSH；若使用 `backend: local` 执行 `ledger import --from-nas` 或 `audit --hash --adopt`，还需本机 `exiftool`。

在 PowerShell 中验证：

```powershell
python --version
uv --version
ssh -V
```

---

## 2. 安装与配置

安装、升级与卸载命令见 [`quickstart.md`](quickstart.md) 第 1 节（WebDAV extra 见同一节）；在 PowerShell 中运行交互式配置向导、预检与第一次同步见同一页第 2、3 节，字段说明见 [`configuration.md`](configuration.md) 第 1.2 节。

如果提示 `nasphotosync: command not found` 或安装失败，见 [`troubleshooting.md`](troubleshooting.md) 第 16 节。

---

## 3. 准备 SSH 与主机密钥（仅 `backend: sftp`）

按 [`install-nas.md`](install-nas.md) 的第 2 节“准备 SSH 密钥”与第 3 节“写入 known_hosts”准备 Windows 密钥与 `known_hosts`（文档内含 PowerShell 命令）。完成后验证：

```powershell
ssh -p 22 -i "$env:USERPROFILE\.ssh\id_ed25519" YOUR_NAS_USER@YOUR_NAS_HOST "echo ok"
```

`backend: local` 或 `backend: webdav` 可以跳过本节；WebDAV 只需准备 URL、用户名、密码文件与证书配置，见 [`configuration.md`](configuration.md) 第 4.3 节。

---

## 4. 第一次同步

按 [`quickstart.md`](quickstart.md) 第 3 节执行预检、首次同步与核验。Windows 上自动枚举盘符，也可以用 `nasphotosync watch --mount-point E:\` 显式指定；全部 `watch` 参数与退出码见 [`commands.md`](commands.md) 第 3 节与第 12 节。

---

## 5. Windows 平台行为

- 配置、状态和缓存默认位于 `%USERPROFILE%` 下：配置为 `%USERPROFILE%\.config\nas-photosync\config.yaml`，日志为 `%USERPROFILE%\.local\share\nas-photosync\logs\nasphotosync.log`，日志主体以英文为主；
- 配置文件必须保存为 UTF-8（可带 BOM，推荐无 BOM）；不要保存为 ANSI/GBK 或 UTF-16，加载失败时会提示另存为 UTF-8 并返回退出码 2，详见 [`configuration.md`](configuration.md) 第 1 节；
- 文件名中 Windows 不允许的字符会被替换为 `_`，保留设备名会加前缀；
- 使用 `backend: sftp` 时需要系统 `ssh`/`sftp`；使用 `backend: webdav` 时需要 `nas-photosync[webdav]` 可选依赖（安装命令见 [`quickstart.md`](quickstart.md)）。

### 5.1 Windows 终端与编码

- 在普通 Windows 控制台中直接运行 `nasphotosync` 通常可正常显示中文；启动脚本 `scripts\nas-photosync-watch.cmd` 不会改变当前会话代码页；
- 在 Windows PowerShell 5.1 中重定向或通过管道捕获中文输出可能出现乱码。推荐使用 PowerShell 7，或在运行前设置 UTF-8 编码：

  ```powershell
  $env:PYTHONUTF8 = '1'
  [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
  [Console]::InputEncoding = New-Object System.Text.UTF8Encoding($false)
  $OutputEncoding = New-Object System.Text.UTF8Encoding($false)
  nasphotosync watch --help
  ```

  供程序读取结果时优先使用 `--json`，不受控制台代码页影响；
- 日志文件为 UTF-8，查看时请显式指定编码：

  ```powershell
  Get-Content -Encoding UTF8 -Tail 100 -Wait "$env:USERPROFILE\.local\share\nas-photosync\logs\nasphotosync.log"
  ```

- 通知中的中文、多行与 emoji 不受终端编码影响；终端乱码不代表通知内容损坏。

不自动触发、不自动卸载、不开机自启与不支持 PTP/MTP 的限制及任务计划用法见本文开头；盘符自动枚举与 `--mount-point E:\` 显式指定见第 4 节。

---

## 6. 后续与排障

日志查看、`status` 字段、日常使用与通用验收见 [`daily-use.md`](daily-use.md)；声音与通知见 [`notifications.md`](notifications.md)；全部命令与退出码见 [`commands.md`](commands.md)；常见问题（含 PATH 与安装问题）见 [`troubleshooting.md`](troubleshooting.md)。

---

**相关**：[用户文档入口](README.md) · [命令参考](commands.md) · [配置参考](configuration.md) · [故障排查](troubleshooting.md)
