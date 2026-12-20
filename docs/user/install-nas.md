# 准备 NAS 与 SSH

> 文档类型：安装前置条件
> 状态：当前
> 适用平台：Linux / Windows
> 最后更新：2026-12-20

NAS PhotoSync 支持三种目标端：

- `backend: sftp`：通过 SSH/SFTP 访问 NAS，不要求 NAS 安装 Python；
- `backend: local`：直接写入 NAS 本机目录或操作系统已挂载的共享目录；
- `backend: webdav`：通过原生 WebDAV（HTTP/HTTPS）访问 NAS，需要可选依赖
  `nas-photosync[webdav]`，适合没有开放 SSH 的 NAS。

本页以 SSH/SFTP 为例；`local` 目标端的配置见
[`configuration.md`](configuration.md) 第 2.2 节，原生 `webdav` 目标端的
安装与配置见同一文档第 4.3 节。无论使用 Linux 桌面、Linux 无头还是
Windows，通过 SSH 上传时都需要先完成本页准备。

完成后，进入对应平台文档：

- Linux 桌面：[`install-linux-desktop.md`](install-linux-desktop.md)
- Linux 无头：[`install-linux-headless.md`](install-linux-headless.md)
- Windows：[`install-windows.md`](install-windows.md)
- NAS 上 Docker + USB：[`install-nas-docker.md`](install-nas-docker.md)

---

## 1. 确认 NAS 侧条件

你需要：

- 一台可通过网络访问的 NAS，已开启 SSH 服务；
- 一个可用的 NAS 用户（下文记作 `YOUR_NAS_USER`）；
- 该用户对照片目录有写权限；
- 一个用于保存账本的持久目录，且该用户对它也有写权限；
- NAS 与本机之间网络稳定，能完成长时间上传。

工具前提：NAS PhotoSync 不在 NAS 上安装 Python 或 agent，但 SFTP 后端依赖 NAS
上的常规命令：

- SFTP 正常同步需要 `ssh`、`sftp`、`find`、`mkdir`、`cat`、`mv` 等基础命令；
- SFTP `reconcile` / `audit --hash` 需要 GNU `find` 与 `sha256sum`（可选
  `nice`、`ionice`）；
- SFTP `ledger import --from-nas` / `audit --hash --adopt` 额外需要 `exiftool`；
- `backend: local` 在运行机器上调用 `exiftool` 完成导入/采纳（Docker 镜像已内置）；
- `backend: webdav` 由客户端流式下载并使用内置解析器，不依赖 `exiftool`。

配置示例（以下主机、用户名和路径都是**示例值**，不是默认自动生成的值；实际
配置推荐在完成本页准备后运行 `nasphotosync config init --interactive`，向导会
询问主机、用户名、私钥、照片目录和账本目录，并做只读连通性检查，详见
[`quickstart.md`](quickstart.md)）：

```yaml
config_version: 2

destination:
  backend: sftp
  photos_root: "/volume1/Photos"
  ledger_root: "/volume1/.nas-photosync/ledger"
  sftp:
    host: "YOUR_NAS_HOST"
    port: 22
    username: "YOUR_NAS_USER"
    key_path: "~/.ssh/id_ed25519"
    known_hosts: "~/.ssh/known_hosts"

photos:
  layout: flat
```

默认配置与 `config init --profile ...` 模板中的必填项（`photos_root`、
`ledger_root`、`sftp.host`、`sftp.username`）默认为空字符串；旧模板遗留的
`YOUR_NAS_HOST` / `YOUR_NAS_USER` 占位符会被视为未配置。请按你的 NAS 实际
情况通过向导或手工填写。注意：

- `destination.photos_root` 是**照片上传目录**；
- `photos.layout` 控制平铺或 `YYYY-MM` 月度目录；
- `destination.ledger_root` 是**账本目录**，建议放在照片目录之外的隐藏目录；
- 两个目录都必须位于 NAS 的持久存储上，不能放在临时目录；
- NAS PhotoSync 会尝试自动创建缺失的远端目录；只需保证目标文件系统可写、
  SSH 用户有权限。

---

## 2. 准备 SSH 密钥

SFTP 后端只使用密钥认证，不保存密码。推荐使用 Ed25519 密钥。

### Linux / macOS

```bash
# 已有 ~/.ssh/id_ed25519 可跳过
ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519

# 把公钥追加到 NAS 用户
ssh-copy-id -i ~/.ssh/id_ed25519.pub -p 22 YOUR_NAS_USER@YOUR_NAS_HOST
```

如果 NAS 的 SSH 端口不是 22，`ssh-copy-id` 使用 `-p`：

```bash
ssh-copy-id -i ~/.ssh/id_ed25519.pub -p 2222 YOUR_NAS_USER@YOUR_NAS_HOST
```

### Windows PowerShell

```powershell
# 已有密钥可跳过
ssh-keygen -t ed25519 -f "$env:USERPROFILE\.ssh\id_ed25519"

# 查看公钥内容，手工追加到 NAS 的 ~/.ssh/authorized_keys
Get-Content "$env:USERPROFILE\.ssh\id_ed25519.pub"
```

也可以在 PowerShell 中直接追加：

```powershell
type "$env:USERPROFILE\.ssh\id_ed25519.pub" |
  ssh -p 22 YOUR_NAS_USER@YOUR_NAS_HOST "mkdir -p ~/.ssh && cat >> ~/.ssh/authorized_keys"
```

NAS 侧权限建议：

```bash
chmod 700 ~/.ssh
chmod 600 ~/.ssh/authorized_keys
```

---

## 3. 写入 known_hosts

NAS PhotoSync 始终校验 NAS 主机密钥，不会关闭 `StrictHostKeyChecking`。配置中
`strict_host_key_checking: false` 或 `batch_mode: false` 会被配置校验直接拒绝，
非布尔值或空值会回退为 `true` 并记录告警。首次连接时需要人工核对指纹并写入
`known_hosts`。

```bash
# 默认端口：直接使用主机名
ssh -p 22 YOUR_NAS_USER@YOUR_NAS_HOST

# 首次连接会显示主机指纹，确认无误后输入 yes
```

非默认端口在 `known_hosts` 中使用 `[host]:port` 形式：

```bash
ssh -p 2222 YOUR_NAS_USER@YOUR_NAS_HOST
ssh-keygen -F "[YOUR_NAS_HOST]:2222"
```

默认端口检查：

```bash
ssh-keygen -F "YOUR_NAS_HOST"
```

如果文件不存在或查不到主机密钥，先完成上面的首次 `ssh` 登录，或在 NAS
控制台确认主机指纹后手工写入。不要为了省事关闭主机密钥校验。

---

## 4. 验证连通性

在运行 NAS PhotoSync 的机器上执行：

```bash
# 1. 密钥登录
ssh -p 22 -i ~/.ssh/id_ed25519 YOUR_NAS_USER@YOUR_NAS_HOST "echo ok"

# 2. 确认照片目录可写
ssh -p 22 -i ~/.ssh/id_ed25519 YOUR_NAS_USER@YOUR_NAS_HOST \
  "mkdir -p /volume1/Photos && touch /volume1/Photos/.nas-photosync-write-test && rm /volume1/Photos/.nas-photosync-write-test"

# 3. 确认账本目录可写
ssh -p 22 -i ~/.ssh/id_ed25519 YOUR_NAS_USER@YOUR_NAS_HOST \
  "mkdir -p /volume1/.nas-photosync/ledger && touch /volume1/.nas-photosync/ledger/.nas-photosync-write-test && rm /volume1/.nas-photosync/ledger/.nas-photosync-write-test"
```

Windows 上路径中的 `~` 建议换成实际路径，例如：

```powershell
ssh -p 22 -i "$env:USERPROFILE\.ssh\id_ed25519" YOUR_NAS_USER@YOUR_NAS_HOST "echo ok"
```

如果这里失败，先不要继续安装平台部分；先解决 SSH、权限或路径问题。

---

## 5. 安全注意事项

- 不要把密码写进配置文件；SFTP 后端不读取密码字段（WebDAV 密码保存在独立的 `password_file` 中）；
- 私钥权限应保持仅当前用户可读（Linux 下通常是 `600`）；
- NAS 上建议使用专用用户或受限制账号，不要用 `root`；
- 保持 `strict_host_key_checking: true` 和 `batch_mode: true`（显式 `false` 会被拒绝，`doctor` 与 `watch` 预检会报错）；
- 不要提交 `config.yaml`、私钥或包含敏感路径的文件到版本库。

---

## 下一步

完成本页后：

- Linux 桌面用户继续读 [`install-linux-desktop.md`](install-linux-desktop.md)；
- Linux 无头用户继续读 [`install-linux-headless.md`](install-linux-headless.md)；
- Windows 用户继续读 [`install-windows.md`](install-windows.md)；
- NAS 上 Docker + USB 读卡器直接读 [`install-nas-docker.md`](install-nas-docker.md)（不需要 SSH）；
- 使用 `backend: local` 时不需要 SSH，按 [`configuration.md`](configuration.md) 配置即可；使用 `backend: webdav` 时按同一文档第 4.3 节安装 extra 并配置密码文件、证书与 WebDAV 地址。

配置字段的完整说明见 [`configuration.md`](configuration.md)。

---

**相关**：[用户文档入口](README.md) · [命令参考](commands.md) · [配置参考](configuration.md) · [故障排查](troubleshooting.md)
