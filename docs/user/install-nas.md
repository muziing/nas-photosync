# 准备 NAS 与 SSH

> 文档类型：安装前置条件
> 状态：当前
> 适用平台：Linux / Windows
> 最后更新：2027-01-01

本页说明使用 `backend: sftp`（SSH/SFTP）时 NAS 侧的准备。NAS PhotoSync 不在 NAS 上安装 Python 或 agent。使用 `backend: local` 直接写入本地或已挂载目录，配置见 [`configuration.md`](configuration.md) 第 2.2 节；使用 `backend: webdav` 需安装可选 extra `nas-photosync[webdav]`，配置见同一文档第 4.3 节；两者都不需要 SSH。

无论使用 Linux 桌面、Linux 无头还是 Windows，通过 SSH 上传时都需要先完成本页准备。

---

## 1. 确认 NAS 侧条件

你需要：

- 一台可通过网络访问的 NAS，已开启 SSH 服务；
- 一个可用的 NAS 用户（下文记作 `YOUR_NAS_USER`）；
- 该用户对照片目录有写权限；
- 一个用于保存账本的持久目录，且该用户对它也有写权限；
- NAS 与本机之间网络稳定，能完成长时间上传。

工具前提：NAS PhotoSync 不在 NAS 上安装 Python 或 agent，但 SFTP 后端依赖 NAS 上的常规命令：

- SFTP 正常同步需要 `ssh`、`sftp`、`find`、`mkdir`、`cat`、`mv` 等基础命令；
- SFTP `reconcile` 需要 GNU `find` 进行目录/文件列举；`audit --hash` 还需要 `sha256sum`（二者可选使用 `nice`、`ionice`）；
- SFTP `ledger import --from-nas` / `audit --hash --adopt` 额外需要 `exiftool`。

完成本页后，按 [`quickstart.md`](quickstart.md) 运行交互式向导填写主机、用户名、私钥、照片目录和账本目录；配置字段与目录约定见 [`configuration.md`](configuration.md) 第 4.2 节。

---

## 2. 准备 SSH 密钥

SFTP 后端只使用密钥认证，不保存密码。推荐使用 Ed25519 密钥。

### Linux / macOS

```bash
# 已有 ~/.ssh/id_ed25519 可跳过；-t 指定密钥类型，-f 指定私钥输出路径（会同时生成 .pub 公钥）
ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519

# 把公钥追加到 NAS 用户的 authorized_keys；替换 YOUR_NAS_USER、YOUR_NAS_HOST，-p 为 SSH 端口
ssh-copy-id -i ~/.ssh/id_ed25519.pub -p 22 YOUR_NAS_USER@YOUR_NAS_HOST
```

如果 NAS 的 SSH 端口不是 22，`ssh-copy-id` 使用 `-p`：

```bash
# 仅把 -p 改成你的 NAS SSH 端口（示例为 2222）；其他参数与上面相同
ssh-copy-id -i ~/.ssh/id_ed25519.pub -p 2222 YOUR_NAS_USER@YOUR_NAS_HOST
```

### Windows PowerShell

```powershell
# 已有密钥可跳过；密钥保存到当前用户的 .ssh 目录
ssh-keygen -t ed25519 -f "$env:USERPROFILE\.ssh\id_ed25519"

# 查看公钥内容，手工追加到 NAS 上的 ~/.ssh/authorized_keys（只复制一行公钥）
Get-Content "$env:USERPROFILE\.ssh\id_ed25519.pub"
```

也可以在 PowerShell 中直接追加：

```powershell
# 直接追加公钥到 NAS；把 22、用户名和主机替换为你的实际值
type "$env:USERPROFILE\.ssh\id_ed25519.pub" |
  ssh -p 22 YOUR_NAS_USER@YOUR_NAS_HOST "mkdir -p ~/.ssh && cat >> ~/.ssh/authorized_keys"
```

NAS 侧权限建议：

```bash
# 在 NAS 上执行：目录只允许属主进入，authorized_keys 只允许属主读写
chmod 700 ~/.ssh
chmod 600 ~/.ssh/authorized_keys
```

---

## 3. 写入 known_hosts

NAS PhotoSync 始终校验 NAS 主机密钥，不会关闭 `StrictHostKeyChecking`。配置中 `strict_host_key_checking: false` 或 `batch_mode: false` 会被配置校验直接拒绝，非布尔值或空值会回退为 `true` 并记录告警。首次连接时需要人工核对指纹并写入 `known_hosts`。

```bash
# 默认端口：替换主机和用户名；首次连接会显示主机指纹，核对无误后输入 yes
ssh -p 22 YOUR_NAS_USER@YOUR_NAS_HOST

# 登录成功后，主机密钥会写入 ~/.ssh/known_hosts 的 [host]:22 或 host 条目
```

非默认端口在 `known_hosts` 中使用 `[host]:port` 形式：

```bash
# 首次连接非默认端口的 NAS，确认指纹后写回 known_hosts
ssh -p 2222 YOUR_NAS_USER@YOUR_NAS_HOST
# 查找是否已记录 [host]:port 形式的主机密钥；找到会打印一行，找不到返回非零
ssh-keygen -F "[YOUR_NAS_HOST]:2222"
```

默认端口检查：

```bash
# 默认端口查找主机密钥；找不到时说明尚未完成首次 ssh 登录或 known_hosts 路径不同
ssh-keygen -F "YOUR_NAS_HOST"
```

如果文件不存在或查不到主机密钥，先完成上面的首次 `ssh` 登录，或在 NAS 控制台确认主机指纹后手工写入。不要为了省事关闭主机密钥校验。

---

## 4. 验证连通性

在运行 NAS PhotoSync 的机器上执行：

```bash
# 1. 密钥登录：成功时只输出一行 ok；-i 指定私钥，端口非 22 时替换 -p
ssh -p 22 -i ~/.ssh/id_ed25519 YOUR_NAS_USER@YOUR_NAS_HOST "echo ok"

# 2. 确认照片目录可写：创建目录、写测试文件再删除；替换为实际照片路径
ssh -p 22 -i ~/.ssh/id_ed25519 YOUR_NAS_USER@YOUR_NAS_HOST \
  "mkdir -p /volume1/Photos && touch /volume1/Photos/.nas-photosync-write-test && rm /volume1/Photos/.nas-photosync-write-test"

# 3. 确认账本目录可写：同上，替换为实际账本路径
ssh -p 22 -i ~/.ssh/id_ed25519 YOUR_NAS_USER@YOUR_NAS_HOST \
  "mkdir -p /volume1/.nas-photosync/ledger && touch /volume1/.nas-photosync/ledger/.nas-photosync-write-test && rm /volume1/.nas-photosync/ledger/.nas-photosync-write-test"
```

三条命令都没有额外输出或只输出 `ok` 通常表示通过；如果出现 `Permission denied`、`Host key verification failed` 或 `No such file or directory`，先按第 3 节和第 5 节处理。

Windows 上路径中的 `~` 建议换成实际路径，例如：

```powershell
# Windows 下用 %USERPROFILE% 展开私钥路径；非默认端口替换 -p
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

- Linux 桌面：[`install-linux-desktop.md`](install-linux-desktop.md)
- Linux 无头：[`install-linux-headless.md`](install-linux-headless.md)
- Windows：[`install-windows.md`](install-windows.md)
- NAS 上 Docker + USB 读卡器：[`install-nas-docker.md`](install-nas-docker.md)（不需要 SSH）

---

**相关**：[用户文档入口](README.md) · [命令参考](commands.md) · [配置参考](configuration.md) · [故障排查](troubleshooting.md)
