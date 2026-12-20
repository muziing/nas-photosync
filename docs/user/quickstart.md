# 快速上手

> 文档类型：快速上手指南
> 状态：当前
> 适用平台：Linux / Windows / NAS Docker
> 最后更新：2026-12-20

本页给第一次使用 NAS PhotoSync 的你：按顺序完成安装、配置、预检和第一次同步。
开始前，使用 SSH/SFTP 请先按 [`install-nas.md`](install-nas.md) 准备 NAS 账号、
目录、SSH 密钥与 `known_hosts`；其他平台的准备工作见
[`install-linux-desktop.md`](install-linux-desktop.md)、
[`install-linux-headless.md`](install-linux-headless.md)、
[`install-windows.md`](install-windows.md) 和
[`install-nas-docker.md`](install-nas-docker.md)。

---

## 1. 安装程序

需要 Python 3.12 或更高版本，以及 [uv](https://docs.astral.sh/uv/) 或
[pipx](https://pipx.pypa.io/)。复制其中一条命令即可：

```bash
uv tool install nas-photosync
# 或者
pipx install nas-photosync
```

使用原生 WebDAV 后端时安装可选依赖（升级时也要保留 `[webdav]`）：

```bash
uv tool install 'nas-photosync[webdav]'
# 或者
pipx install 'nas-photosync[webdav]'
```

Linux udev/systemd 集成需要 systemd；SFTP 后端需要系统 OpenSSH Client。使用
`backend: webdav` 前，请先按 [`configuration.md`](configuration.md) 第 4.3 节
准备单行密码文件（POSIX 下 `chmod 600`）。

---

## 2. 交互式配置（推荐）

在交互式终端中运行：

```bash
nasphotosync config init --interactive
```

向导只询问所选后端**必须由你填写**的项目和时区，校验失败会重新询问；输入完成
后会做一次**只读**连通性检查（SFTP 执行 SSH echo 测试，WebDAV 发送
`PROPFIND Depth: 0`，不创建目录、不上传、不写入），然后保存配置。若连通性检查
失败，向导会给出警告但仍保存配置，之后可运行 `nasphotosync doctor` 排障。

向导会问什么：

- **目标后端**：从菜单选择 `sftp`（SSH/SFTP，推荐）、`local`（本地目录或已挂载
  的 NAS 共享）或 `webdav`（原生 WebDAV）；
- **SSH/SFTP**：NAS 主机名或 IP、SSH 用户名、私钥路径（默认
  `~/.ssh/id_ed25519`，需存在、可读，POSIX 下权限不宽于 `0600`）、NAS 照片目录
  和 NAS 账本目录（都是绝对路径）；
- **本地目录**：本地照片目录和本地账本目录（绝对路径；最近的已存在上级目录需
  可写，目录本身可以尚不存在）；
- **WebDAV**：WebDAV URL、用户名、**你自行准备的**密码文件路径、照片目录和账本
  目录（提示默认值分别为 `/Photos` 与 `/.nas-photosync/ledger`，可直接回车接受）。
  密码文件必须是单行密码；POSIX 下需 `chmod 600`，向导会拒绝符号链接、属主不符
  或权限过宽的文件。**为了隐私与安全，向导不会询问、回显或写入密码本身**，只
  校验你准备好的文件路径；
- **时区**：默认使用检测到的系统 IANA 时区，回车接受，也可以输入其他 IANA
  时区名（例如 `Asia/Shanghai`）。

已有配置文件时，向导会加载并原地编辑：当前值作为默认值（回车保留），只修改
向导负责的字段，其他设置保持不变；旧版占位符会视为未配置。保存前会显示变更
摘要并询问 `Y/n`；没有变化就不重写文件；`Ctrl+C` 或输入结束（EOF）会取消且
不写入配置。退出码与完整行为见 [`commands.md`](commands.md) 第 15 节。

> **NAS Docker 用户**：容器内的 `/config` 是只读挂载，不能使用交互式向导。
> 请在 NAS 宿主机上用 `nasphotosync config init --profile nas-docker` 生成模板
> 并编辑后放入 `config/config.yaml`，详见
> [`install-nas-docker.md`](install-nas-docker.md) 第 3 节。

---

## 3. 预检、首次同步与核验

```bash
nasphotosync doctor          # 配置与目标端预检（在线会测试 NAS 连接）
nasphotosync inspect         # 只读检查相机卡是否会被识别，不访问 NAS
nasphotosync preview         # 完全离线预览目标文件名与候选数量
nasphotosync watch           # 等待一张卡，同步一次后退出
nasphotosync verify-card     # 同步成功后只读核验卡片是否已安全备份
```

`doctor` 报告必填项未配置或连接失败时，先按提示修复配置、网络或 SSH 密钥，再
重新运行。`watch` 完成一次同步后即可插入同一张卡验证不会重复上传；确认
`verify-card` 给出安全结论后再自行决定是否格式化卡片，细节见
[`ledger-and-recovery.md`](ledger-and-recovery.md)。

---

## 4. 继续探索

完成本页就足够开始第一次同步了。想进一步了解高级设置和日常使用：

- **配置字段、默认值与修改示例**：[`configuration.md`](configuration.md)。配置
  文件默认位于 `~/.config/nas-photosync/config.yaml`（Windows 为
  `C:\Users\<用户名>\.config\nas-photosync\config.yaml`）；可以直接编辑字段，
  也可以再次运行 `nasphotosync config init --interactive` 原地修改，改完运行
  `nasphotosync doctor` 验证；
- **全部命令、参数与退出码**：[`commands.md`](commands.md)；
- **声音、桌面通知与无头推送**：[`notifications.md`](notifications.md)；
- **日常操作、日志与卸载**：[`daily-use.md`](daily-use.md)；
- **遇到问题**：[`troubleshooting.md`](troubleshooting.md)。

---

**相关**：[用户文档入口](README.md) · [配置参考](configuration.md) · [命令参考](commands.md) · [故障排查](troubleshooting.md)
