# 快速上手

> 文档类型：快速上手指南
> 状态：当前
> 适用平台：Linux / Windows / NAS Docker
> 最后更新：2026-12-24

本页给第一次使用 NAS PhotoSync 的你：按顺序完成安装、配置、预检和第一次同步。开始前，使用 SSH/SFTP 请先按 [`install-nas.md`](install-nas.md) 准备 NAS 账号、目录、SSH 密钥与 `known_hosts`；其他平台的准备工作见 [`install-linux-desktop.md`](install-linux-desktop.md)、[`install-linux-headless.md`](install-linux-headless.md)、[`install-windows.md`](install-windows.md) 和 [`install-nas-docker.md`](install-nas-docker.md)。

---

## 1. 安装程序

需要 Python 3.12 或更高版本，以及 [uv](https://docs.astral.sh/uv/) 或 [pipx](https://pipx.pypa.io/)。复制其中一条命令即可：

```bash
# 安装到独立的工具环境；以下二选一，不要用两种工具重复管理同一份安装
uv tool install nas-photosync
# 或者使用 pipx
pipx install nas-photosync
```

使用原生 WebDAV 后端时安装可选依赖：

```bash
# 需要原生 WebDAV 后端时安装 webdav 可选依赖（extra）；以下二选一
uv tool install 'nas-photosync[webdav]'
# 或者使用 pipx
pipx install 'nas-photosync[webdav]'
```

需要基于 GPS 坐标查询时区时可安装可选时区扩展 `nas-photosync[timezone]`（安装命令把 `[webdav]` 换成 `[timezone]` 即可）；未安装时仍使用 EXIF 偏移、GPS 时钟差、同相机会话和默认时区等内置后备来源，详见 [`configuration.md`](configuration.md) 第 9.4 节。

Linux udev/systemd 集成需要 systemd；SFTP 后端需要系统 OpenSSH Client。在运行机器上使用 `backend: local` 执行 `ledger import --from-nas` 或 `audit --hash --adopt` 时需要本机 `exiftool`。使用 `backend: webdav` 前，请先按 [`configuration.md`](configuration.md) 第 4.3 节准备单行密码文件（POSIX 下 `chmod 600`）。

### 1.1 升级与卸载

升级与卸载不会删除你的照片、NAS 账本、本地缓存或配置文件：

```bash
# 升级：保留配置、状态、缓存和 NAS 账本
uv tool upgrade nas-photosync
# 或使用 pipx 升级
pipx upgrade nas-photosync

# 卸载：只移除程序本身，不删除照片、账本、本地缓存或配置
uv tool uninstall nas-photosync
# 或使用 pipx 卸载
pipx uninstall nas-photosync
```

使用 WebDAV 后端时，升级后请确认仍安装 `[webdav]` extra；必要时用带 extra 的命令重新安装（`uv tool install --force 'nas-photosync[webdav]'`，或 `pipx install --force 'nas-photosync[webdav]'`），详见 [`configuration.md`](configuration.md) 第 4.3 节。

如果安装过 udev/systemd 集成，卸载程序前先移除系统单元（`system` 子命令与选项见 [`commands.md`](commands.md) 第 18 节，平台差异见 Linux 桌面与无头安装文档）：

```bash
# 先移除 udev 规则与触发服务；command -v 取得当前用户的安装路径，避免 sudo 找不到 ~/.local/bin
sudo "$(command -v nasphotosync)" system uninstall-udev
# 如安装过定时维护任务，再移除 timer 与 service（不会删除账本、照片或日志）
sudo "$(command -v nasphotosync)" system uninstall-timers
```

从使用 V1 账本的旧版本升级到 V2 账本版本前，必须先迁移 NAS 账本并重建本地缓存（远程后端需先把账本复制到本机迁移）；步骤见 [`ledger-and-recovery.md`](ledger-and-recovery.md) 第 3.2 节。

源码运行使用 `git pull` + `uv sync`（启用 WebDAV 时用 `uv sync --extra webdav`，启用可选时区查询时用 `uv sync --extra timezone`）；容器镜像升级按 [`install-nas-docker.md`](install-nas-docker.md) 更换镜像标签并重启容器。

---

## 2. 交互式配置（推荐）

在交互式终端中运行：

```bash
# 交互式填写当前后端的必填字段和时区；已有配置会加载后原地修改
nasphotosync config init --interactive
```

向导会询问所选后端（`sftp` / `local` / `webdav`）必须由你填写的字段和时区，做一次只读连通性检查后保存配置；已有配置会加载后原地修改。字段、校验规则与编辑已有配置的完整说明见 [`configuration.md`](configuration.md) 第 1.2 节「交互式配置向导」，退出码见 [`commands.md`](commands.md)。

> **NAS Docker 用户**：容器内的 `/config` 是只读挂载，不能使用交互式向导。请在 NAS 宿主机上用 `nasphotosync config init --profile nas-docker` 生成模板并编辑后放入 `config/config.yaml`，详见 [`install-nas-docker.md`](install-nas-docker.md) 第 3 节。

---

## 3. 预检、首次同步与核验

```bash
# 配置与目标端预检；在线模式会测试 NAS 连接，先用它确认必填项和权限
nasphotosync doctor
# 只读检查相机卡是否会被识别；不访问 NAS，退出码 1 表示没有识别到相机卡
nasphotosync inspect
# 完全离线预览目标文件名、候选数量和当前布局；不访问 NAS、不写清单
nasphotosync preview
# 等待一张卡，同步一次后退出；启动前已插卡也会处理
nasphotosync watch
# 同步成功后只读核验卡片内容是否已安全备份；只有返回 safe 且退出码 0 再考虑格式化
nasphotosync verify-card
```

`doctor` 正常时应看到配置检查与目标端检查均为 `ok`；如果报告必填项未配置或连接失败，先按提示修复配置、网络或 SSH 密钥，再重新运行。`watch` 完成一次同步后即可插入同一张卡验证不会重复上传；确认 `verify-card` 给出安全结论后再自行决定是否格式化卡片，细节见 [`ledger-and-recovery.md`](ledger-and-recovery.md)。

---

## 4. 继续探索

完成本页就足够开始第一次同步了。想进一步了解高级设置和日常使用：

- **配置字段、默认值与修改示例**：[`configuration.md`](configuration.md)。配置文件默认位于 `~/.config/nas-photosync/config.yaml`（Windows 为 `C:\Users\<用户名>\.config\nas-photosync\config.yaml`）；可以直接编辑字段，也可以再次运行 `nasphotosync config init --interactive` 原地修改，改完运行 `nasphotosync doctor` 验证。配置文件必须保存为 UTF-8（可带 BOM，推荐无 BOM），详见 [`configuration.md`](configuration.md) 第 1 节；
- **全部命令、参数与退出码**：[`commands.md`](commands.md)；
- **声音、桌面通知与无头推送**：[`notifications.md`](notifications.md)；
- **日常操作、日志与卸载**：[`daily-use.md`](daily-use.md)；
- **遇到问题**：[`troubleshooting.md`](troubleshooting.md)。

---

**相关**：[用户文档入口](README.md) · [配置参考](configuration.md) · [命令参考](commands.md) · [故障排查](troubleshooting.md)
