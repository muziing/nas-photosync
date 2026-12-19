# Windows 桌面安装与使用

> 文档类型：平台安装指南
> 状态：当前
> 适用平台：Windows 10 / 11 桌面
> 最后更新：2026-12-18

Windows 上 NAS PhotoSync 只支持本地 `watch` 模式：

- 需要先手动启动命令，再插入相机卡；
- 同步一次后退出，不会常驻，也不会开机自启；
- 不自动卸载或弹出 SD 卡；
- 不支持 PTP/MTP，只支持以磁盘形式挂载的读卡器。

> 使用 SSH/SFTP 时先完成 NAS 与 SSH 准备：[`install-nas.md`](install-nas.md)；
> 使用 `backend: webdav` 时见 [`configuration.md`](configuration.md) 第 4.3 节，
> 不需要 SSH。

---

## 1. 准备软件

### 1.1 Python 3.12+

从 <https://www.python.org/downloads/windows/> 下载安装，安装时勾选
「Add python.exe to PATH」。安装完成后在 PowerShell 中确认：

```powershell
python --version
```

### 1.2 uv

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

重新打开终端后确认：

```powershell
uv --version
```

### 1.3 OpenSSH Client

（仅 `backend: sftp` 需要；只使用 `backend: webdav` 或 `local` 时可跳过本小节。）

打开「设置 → 应用 → 可选功能 → 添加可选功能」，搜索并安装
「OpenSSH Client」。确认三个命令都可用：

```powershell
ssh -V
where ssh sftp ssh-keygen
```

NAS PhotoSync 的单文件上传使用 `sftp put`，不依赖 `scp`，避免 `C:\...` 被误判为
远程主机。

---

## 2. 安装程序

从 PyPI 安装（推荐）：

```powershell
uv tool install nas-photosync
# 或者
pipx install nas-photosync

nasphotosync --version
```

使用 `backend: webdav` 时请安装 `'nas-photosync[webdav]'`（`uv tool` 与
`pipx` 同理），并按 [`configuration.md`](configuration.md) 第 4.3 节配置。

如果提示找不到 `nasphotosync`，执行 `uv tool update-shell` 后重新打开终端，
或把 `%USERPROFILE%\.local\bin` 加入 `PATH`。

从源码运行（开发者）：

```powershell
git clone https://github.com/muziing/nas-photosync.git C:\path\to\nas-photosync
cd C:\path\to\nas-photosync
uv sync
uv run nasphotosync --version
```

---

## 3. 准备 SSH 密钥与 known_hosts（仅 `backend: sftp` 需要）

### 3.1 生成密钥

```powershell
ssh-keygen -t ed25519 -f "$env:USERPROFILE\.ssh\id_ed25519"
```

把生成的 `.pub` 文件内容加入 NAS 的 `~/.ssh/authorized_keys`。

### 3.2 首次连接并写入 known_hosts

```powershell
ssh -p 22 YOUR_NAS_USER@YOUR_NAS_HOST
```

核对 NAS 主机指纹后输入 `yes`。确认主机密钥已写入：

```powershell
# 默认端口
ssh-keygen -F "YOUR_NAS_HOST"

# 非默认端口
ssh-keygen -F "[YOUR_NAS_HOST]:2222"
```

NAS PhotoSync 始终使用 `StrictHostKeyChecking=yes` 和 `BatchMode=yes`，不会关闭
主机密钥校验，也不会交互式询问密码。配置中 `strict_host_key_checking: false` 或
`batch_mode: false` 会被配置校验直接拒绝；非布尔值或空值会回退为 `true` 并记录
告警。

### 3.3 验证

```powershell
ssh -p 22 -i "$env:USERPROFILE\.ssh\id_ed25519" YOUR_NAS_USER@YOUR_NAS_HOST "echo ok"
```

---

## 4. 配置文件

首次运行会自动生成：

```text
C:\Users\<用户名>\.config\nas-photosync\config.yaml
```

也可以使用 `--config` 指定其他路径。YAML 中建议使用正斜杠或单引号路径：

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
    key_path: 'C:/Users/you/.ssh/id_ed25519'
    known_hosts: 'C:/Users/you/.ssh/known_hosts'
    strict_host_key_checking: true
    batch_mode: true

photos:
  layout: flat
```

Windows 路径包含反斜杠时，YAML 中要使用单引号或双反斜杠：

```yaml
destination:
  sftp:
    key_path: 'C:\Users\you\.ssh\id_ed25519'
```

完整字段见 [`configuration.md`](configuration.md)。

---

## 5. 第一次同步

先插入相机卡，然后在项目目录运行：

```powershell
# 识别诊断，不访问 NAS
nasphotosync inspect

# 等待一张相机卡，同步一次后退出
nasphotosync watch
```

从源码目录运行时，也可以使用 Windows 启动脚本（参数会原样传给
`nasphotosync watch`）：

```powershell
scripts\nas-photosync-watch.cmd
scripts\nas-photosync-watch.cmd --timeout 600
scripts\nas-photosync-watch.cmd --mount-point E:\ --no-eject
```

### 指定盘符

多数读卡器会被识别为可移动磁盘，`watch` 会自动枚举。若 Windows 内置读卡器
被识别为固定盘，或自动枚举不到，显式指定盘符：

```powershell
nasphotosync watch --mount-point E:\
```

源码目录中的脚本方式：

```powershell
scripts\nas-photosync-watch.cmd --mount-point E:\
```

### 常用参数

```powershell
# 最多等待 600 秒；超时退出码为 3
nasphotosync watch --timeout 600

# 本次不卸载卡片（Windows 本来也不卸载）
nasphotosync watch --no-eject

# 强制完整 SHA-256
nasphotosync watch --full-hash

# 本次额外滚动校验 200 张 trusted 照片
nasphotosync watch --verify-sample 200

# 本地只读预览：不访问 NAS、不哈希、不上传、不写状态
nasphotosync preview
```

---

## 6. Windows 平台行为

- **不自动触发**：没有 udev 或等价服务，必须手动运行 `watch`；
- **不自动卸载**：同步完成后卡仍保持挂载，`source.eject` 对 Windows
  不执行卸载；
- **不开启 SSH 连接复用**：不使用 `ControlMaster` / `ControlPath` /
  `ControlPersist`；
- **单文件上传使用 `sftp put`**：避免 `scp` 把 `C:\...` 盘符误判为远程主机；
- **通知**：通过 PowerShell Toast 发送；若 NAS PhotoSync 的 AUMID 未注册，
  Windows 11 会静默丢弃 Toast，程序自动回退为气泡通知；
- **声音**：使用 `winsound.Beep` 播放音调序列；
- **路径**：支持含空格的本地路径和配置路径；
- **单次运行**：`watch` 同步一次后退出，不会常驻。

当前不支持：

- PTP/MTP 相机协议；
- 开机自启；
- 自动弹出 SD 卡；
- 多卡队列或并发处理。

---

## 7. 退出码

`watch` 的退出码与全局约定见 [`commands.md`](commands.md) 第 12 节。

---

## 8. 日志与状态

```powershell
# 查看日志
Get-Content "$env:USERPROFILE\.local\share\nas-photosync\logs\nasphotosync.log" -Wait

# 或者按配置中的 logging.file 找到日志
nasphotosync status
```

默认日志路径：

```text
C:\Users\<用户名>\.local\share\nas-photosync\logs\nasphotosync.log
```

---

## 9. 验证清单

- [ ] `python --version` 为 3.12 或更高；
- [ ] `uv --version` 正常；
- [ ] `where ssh sftp ssh-keygen` 三个命令都能找到；
- [ ] `ssh` 能使用密钥登录 NAS；
- [ ] `ssh-keygen -F` 能找到主机密钥；
- [ ] `nasphotosync inspect` 能识别相机卡；
- [ ] `nasphotosync watch` 能上传并退出 0；
- [ ] 重复插卡不会重复上传；
- [ ] 通知和声音符合预期。

---

## 10. 常见问题

- **`watch` 一直等待**：确认卡已挂载、盘符正确，可加 `--mount-point E:\`；
- **固定盘读卡器**：显式指定盘符；如果仍无法识别，查看日志中的识别原因；
- **认证失败**：检查 `key_path`、`authorized_keys`、`known_hosts` 和非默认端口；
- **没有 Toast**：Windows 11 未注册 AUMID 时会回退气泡通知，这是预期行为；
- **没有声音**：确认 `feedback.sound.mode` 不是 `"off"`；Windows 不使用桌面音频后端。

完整排障见 [`troubleshooting.md`](troubleshooting.md)。

---

**相关**：[用户文档入口](README.md) · [命令参考](commands.md) · [配置参考](configuration.md) · [故障排查](troubleshooting.md)
