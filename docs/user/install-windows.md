# Windows 桌面安装与使用

> 文档类型：平台安装指南
> 状态：当前
> 适用平台：Windows 10/11
> 最后更新：2026-12-20

Windows 上使用本地 `watch` 模式：运行一次命令，等待一张卡并同步一次后退出
（单次模式）。Windows 不提供内置的自动触发、自动卸载和开机自启；需要长期
无人值守时，可用 Windows 任务计划在登录时或按设定周期重复运行单次
`nasphotosync watch`（每次只处理一张卡），不建议依赖常驻循环 `--loop`。

---

## 1. 准备软件

- Python 3.12 或更高版本（安装时勾选 “Add python.exe to PATH”）；
- [uv](https://docs.astral.sh/uv/) 或 [pipx](https://pipx.pypa.io/)；
- 使用 `backend: sftp` 时需要 “OpenSSH Client” 可选功能（包含 `ssh`、`sftp`、
  `ssh-keygen`），可在“设置 → 系统 → 可选功能”中安装。`backend: local` 与
  `backend: webdav` 不需要 OpenSSH；若使用 `backend: local` 执行
  `ledger import --from-nas` 或 `audit --hash --adopt`，还需本机 `exiftool`。

在 PowerShell 中验证：

```powershell
python --version
uv --version
ssh -V
```

---

## 2. 安装程序

```powershell
uv tool install nas-photosync
# 或：pipx install nas-photosync
nasphotosync --version

# 使用 WebDAV 时安装可选依赖
# uv tool install 'nas-photosync[webdav]'
# pipx install 'nas-photosync[webdav]'
```

如果提示 `nasphotosync: command not found`，把
`%USERPROFILE%\.local\bin` 加入 `PATH`，或执行 `uv tool update-shell` 后重开
PowerShell。

---

## 3. 准备 SSH 与主机密钥（仅 `backend: sftp`）

按 [`install-nas.md`](install-nas.md) 的 “SSH 密钥” 与 “写入 known_hosts” 章节
准备 Windows 密钥与 `known_hosts`（文档内含 PowerShell 命令）。完成后验证：

```powershell
ssh -p 22 -i "$env:USERPROFILE\.ssh\id_ed25519" YOUR_NAS_USER@YOUR_NAS_HOST "echo ok"
```

`backend: local` 或 `backend: webdav` 可以跳过本节；WebDAV 只需准备 URL、用户名、
密码文件与证书配置，见 [`configuration.md`](configuration.md) 第 4.3 节。

---

## 4. 生成配置

```powershell
nasphotosync config init --interactive
nasphotosync doctor --offline
```

在 PowerShell 中运行 `nasphotosync config init --interactive`，按提示选择目标
后端（SSH/SFTP、本地目录或 WebDAV）、填写必填项和时区；向导会做只读连通性
检查并保存到 `C:\Users\<用户名>\.config\nas-photosync\config.yaml`。完整流程见
[`quickstart.md`](quickstart.md)。

非交互环境也可以生成模板后手工填写（模板中的必填项默认为空），例如
`nasphotosync config init --profile client-local` 或
`nasphotosync config init --profile client-webdav`；最小配置示例和全部字段见
[`configuration.md`](configuration.md)。

---

## 5. 第一次同步

先只读确认识别和目标路径，不上传、不写数据库或业务状态：

```powershell
nasphotosync inspect
nasphotosync preview
```

正式等待相机卡并同步一次：

```powershell
nasphotosync watch
nasphotosync watch --mount-point E:\
nasphotosync watch --timeout 600
```

常用选项：

```powershell
nasphotosync watch --no-eject            # 本次不卸载（Windows 默认也不卸载）
nasphotosync watch --full-hash           # 强制完整 SHA-256
nasphotosync watch --verify-sample 200   # 本次额外滚动校验 200 张
```

其他参数和退出码见 [`commands.md`](commands.md)；日常使用与重复插卡见
[`daily-use.md`](daily-use.md)。

---

## 6. Windows 平台行为

- 不自动触发、不自动卸载、不开机自启、不支持 PTP/MTP；
- 自动枚举时读取盘符；使用 `--mount-point E:\` 可显式指定；
- 路径与配置默认位于 `%USERPROFILE%` 下，日志默认在
  `%USERPROFILE%\.local\share\nas-photosync\logs\nasphotosync.log`；
- 文件名中 Windows 不允许的字符会被替换为 `_`，保留设备名会加前缀；
- 使用 `backend: sftp` 时需要系统 `ssh`/`sftp`；使用 `backend: webdav` 时需要
  `nas-photosync[webdav]` 可选依赖。

---

## 7. 日志与状态

```powershell
nasphotosync status
Get-Content "$env:USERPROFILE\.local\share\nas-photosync\logs\nasphotosync.log" -Tail 50
```

日志主体以英文为主；`status` 字段和日志含义见 [`daily-use.md`](daily-use.md)。

---

## 8. 安装后确认

- [ ] `nasphotosync inspect` 能识别相机卡；
- [ ] `nasphotosync watch` 能上传照片并退出 0；
- [ ] 同一张卡重复插入不会重复上传；
- [ ] 普通 U 盘被静默忽略，不上传、不响铃；
- [ ] 提示音和通知符合预期；
- [ ] `nasphotosync status` 能看到 processed / present 状态。

常见问题见 [`troubleshooting.md`](troubleshooting.md)。

---

**相关**：[用户文档入口](README.md) · [命令参考](commands.md) · [配置参考](configuration.md) · [故障排查](troubleshooting.md)
