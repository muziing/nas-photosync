# 声音与桌面通知

> 文档类型：使用指南
> 状态：当前
> 适用平台：Linux / Windows
> 最后更新：2027-01-01

NAS PhotoSync 通过声音和桌面通知告诉你同步结果。它们都是辅助反馈：即使音频服务或通知守护不可用，同步也会正常完成，只在日志中记录降级原因。本页适合配置或排查声音、桌面通知和外部命令钩子时查阅；只想快速完成首次同步可先跳过声音与通知设置。

配置字段、默认值与取值范围见 [`configuration.md`](configuration.md) 第 9.2 节。通知标题和正文跟随界面语言（`language`、`--lang` 或环境变量），本文示例为中文。

---

## 1. 声音提示

### 1.1 触发时机

| 事件 | 行为 |
|---|---|
| 上传全部成功 | 播放成功音 |
| 上传失败或同步异常 | 播放失败音 |
| 普通 U 盘等良性跳过 | 不播放 |
| 空卡 / 无照片 | 不保证播放成功音；以通知为准 |

### 1.2 音调模式

| 模式 | 音调 |
|---|---|
| `rising` | 800 → 1000 → 1200 → 1500 Hz |
| `falling` | 1200 → 1000 → 800 → 600 Hz |
| `double` | 两声短音 |
| `none` | 不播放 |

### 1.3 后端选择

| `feedback.sound.mode` | Linux | Windows |
|---|---|---|
| `auto` | 有桌面会话时优先桌面音频，失败后回退蜂鸣器 | `winsound.Beep` |
| `desktop` | 只用桌面音频；不可用时静音 | 不播放 |
| `buzzer` | 只用 `beep` / `/dev/console` | `winsound.Beep` |
| `off` | 静音 | 静音 |

Linux 桌面音频命令按优先级尝试：

```text
pw-play → paplay → aplay
```

无桌面或命令不可用时回退：

```text
beep → /dev/console
```

### 1.4 Linux 蜂鸣器（`beep`）与系统依赖

主板蜂鸣器（PC speaker / buzzer）和桌面音箱、耳机是两套不同的设备。NAS PhotoSync 不直接操作声卡或内核蜂鸣器接口，而是调用系统已有的外部命令或控制台设备；因此使用前需要由你确认 Linux 发行版已经准备好以下任一后端：

| 后端 | 程序实际使用方式 | 能力 | 前提 |
|---|---|---|---|
| `buzzer:beep`（推荐） | 依次执行 `beep -f <Hz> -l <ms>` | 支持 `rising` / `falling` / `double` 全部音调 | `PATH` 中存在可执行的 `beep`，且运行 NAS PhotoSync 的用户能访问 PC Speaker 设备 |
| `buzzer:console`（回退） | 向 `/dev/console` 写入一个 BEL 字符 `\a` | 只能发出一声，不能区分不同音调或时长 | `/dev/console` 存在且运行用户可写；控制台配置和终端设置也可能影响是否发声 |

程序不会自动安装 `beep`、修改内核模块黑名单，或调整 `/dev/console` 与输入设备权限；这些属于操作系统/基础设施配置，需要用户自行完成。`feedback.sound.mode` 为 `auto` 或 `buzzer` 时会使用蜂鸣器：`auto` 在无桌面会话时直接回退到蜂鸣器，`buzzer` 只使用蜂鸣器，`off` 完全静音。

udev / systemd 触发服务以安装时的普通用户身份运行（通常与交互用户相同，见 [`install-linux-headless.md`](install-linux-headless.md)），所以必须让**实际运行 NAS PhotoSync 的服务用户**具备权限，不能只保证 root 能发声。

#### 1.4.1 先确认当前状态

在运行 NAS PhotoSync 的用户下执行：

```bash
# 检查 beep 是否在 PATH 中；没有输出错误行才表示找到
command -v beep || echo "beep not found"
# 查看 /dev/console 的属主和读写权限
ls -l /dev/console
# 测试当前服务用户是否可写 /dev/console（仅用于回退路径）
test -w /dev/console && echo "/dev/console writable" || echo "/dev/console not writable"
```

把配置中的 `feedback.sound.mode` 设为 `"buzzer"`（或桌面环境使用 `"auto"`），再运行：

```bash
# 只探测配置、桌面会话和 beep/控制台是否可用，不实际发声
nasphotosync feedback-test --sound --check-only --json
```

观察声音通道的 `backend` 与 `detail`：

- `backend: "buzzer:beep"`：已找到 `beep` 命令；但探测只检查命令存在，不能保证当前用户真的能访问蜂鸣器硬件，仍需按 1.4.2～1.4.3 实际测试；
- `backend: "buzzer:console"`：没有找到 `beep`，但 `/dev/console` 可写，只会发出单声回退提示；
- `status: "unavailable"`、`detail: "no buzzer backend available"`：两者都不可用，需要安装 `beep` 或配置 `/dev/console` 写权限。

#### 1.4.2 安装 `beep`（各发行版通用说明）

`beep` 是各发行版通常单独提供的系统工具，不是 NAS PhotoSync 的 Python 依赖。请使用你所在发行版的包管理器安装，包名通常就是 `beep`；下面按常见包管理器给出示例，命令不同不代表程序本身依赖某一个特定发行版。

Debian / Ubuntu 等 APT 系：

```bash
# Debian / Ubuntu：先更新软件包索引，再安装 beep（可选备选：apt install beep 前可先 apt search beep）
sudo apt update
sudo apt install beep
```

Fedora / RHEL / Rocky / Alma 等 RPM 系（旧版本可能使用 `yum`）：

```bash
# Fedora / RHEL / Rocky / Alma：安装 beep；旧版本可把 dnf 换成 yum
sudo dnf install beep
```

如果提示找不到软件包，请确认已启用发行版中提供 `beep` 的软件源（RPM 系可能还需要启用 EPEL 等附加仓库）；也可以按上游项目文档从源码构建。其他发行版请使用其包管理器搜索包名 `beep`。

安装完成后，先以**实际运行 NAS PhotoSync 的普通用户**（不是 root）测试：

```bash
# 以实际服务用户测试：1000 Hz 响 200 毫秒；不要加 sudo
beep -f 1000 -l 200
```

不要使用 `sudo beep` 或 setuid root 方式运行；较新的 `beep` 会主动拒绝以 root 权限运行，且正确做法是只授予所需设备的访问权限。

#### 1.4.3 让服务用户有权限访问 PC Speaker 设备

现代 `beep` 通过内核输入子系统中的 `PC Speaker` 设备发声，通常对应类似 `/dev/input/by-path/platform-pcspkr-event-spkr` 的节点。仅仅安装了 `beep` 可能还不够：

- 一些发行版的 `beep` 包规则只把权限授予**当前登录本地虚拟控制台**的用户（`uaccess`），通过 SSH 登录的用户或后台 systemd 服务不会被自动授权；
- 如果你在本地控制台能响、SSH 或 udev 服务不响，通常就是设备权限问题。

不要把运行用户加入 `input` 组，因为这会额外暴露键盘、鼠标等所有输入设备，存在安全风险。推荐创建独立的 `beep` 组并通过 udev 规则只开放 PC Speaker 设备（以下以常见的 udev 系统为例）：

```bash
# 创建专用 beep 组（已存在则跳过），避免把服务用户加入 input 组
getent group beep >/dev/null || sudo groupadd --system beep
# 将 "$USER" 替换为实际运行 NAS PhotoSync 的服务用户，例如 alice
sudo usermod -aG beep "$USER"

# 写入 udev 规则：只给 PC Speaker 设备 root:beep 0620 权限
sudo tee /etc/udev/rules.d/90-pcspkr-beep.rules >/dev/null <<'EOF'
ACTION=="add", SUBSYSTEM=="input", ATTRS{name}=="PC Speaker", ENV{DEVNAME}!="", GROUP="beep", MODE="0620"
EOF

# 重新加载 udev 规则并触发 input 子系统重新应用权限
sudo udevadm control --reload-rules
sudo udevadm trigger --subsystem-match=input --action=add
```

完成后需要重新登录（或重启），让用户组变更生效；如果只是更新了 udev 规则，重新插拔设备或执行上面的 `udevadm trigger` 即可。然后再次用服务用户验证：

```bash
# 查看 PC Speaker 设备节点及权限；预期为 root:beep 0620
ls -l /dev/input/by-path/*spkr* 2>/dev/null
# 以服务用户实际发一声；能听到且退出码 0 才表示硬件路径通
beep -f 1000 -l 200
# 通过程序实际播放诊断音并输出 JSON
nasphotosync feedback-test --sound --json
```

如果找不到 `*spkr*` 设备或 `beep` 仍然报权限/设备错误，请继续检查：

1. **PC Speaker 驱动模块未加载**：许多发行版默认把 `pcspkr` 列入黑名单（例如 Ubuntu/Debian 的 `kmod` 包在 `/etc/modprobe.d/blacklist.conf` 中配置 `blacklist pcspkr`）。确认硬件确实有蜂鸣器后，建议先用 `sudo modprobe pcspkr` 在当前启动临时验证；确认确实使用主板蜂鸣器且能接受提示音后，按 1.4.4 节持久化。仅添加 `/etc/modules-load.d/` 配置往往仍会被 kmod 判定为 deny-listed（可用 `journalctl -u systemd-modules-load.service` 检查），无法真正实现开机自动加载。不要删除整份黑名单文件，也不要改动 `snd_pcsp`（它是另一个有已知兼容问题的声卡驱动）。
2. **权限规则未命中**：`udevadm info --query=all --name=<设备路径>` 或 `/usr/share/doc/beep/` 中的发行版说明可帮助确认设备名称和既有规则；不同发行版可能已经自带 `beep` 组或 udev 规则，不要重复冲突配置。
3. **硬件或环境不提供蜂鸣器**：部分虚拟机、容器、笔记本或 BIOS 禁用了 PC Speaker；这种情况下软件无法通过 `beep` 驱动它，请改用外部通知钩子（见第 3 节）或关闭声音。

#### 1.4.4 让 `pcspkr` 开机自动加载（持久化）

如果当前启动中 `sudo modprobe pcspkr` 和 `beep` 已实际验证可用，可以按下面方式让蜂鸣器在每次开机后自动可用。

对于无头服务器，推荐**保留发行版的黑名单文件不动**，新增一个独立的 systemd oneshot 服务，在开机时显式加载 `pcspkr`：

- 不修改 `kmod` 包管理的 `/etc/modprobe.d/blacklist.conf`，避免系统升级时 conffile 冲突或被覆盖；
- 只针对 `pcspkr` 一个模块生效，不影响其他黑名单规则，也不触碰 `snd_pcsp`；
- 关闭或卸载该服务即可恢复系统默认行为。

创建并启用服务（需要 sudo）：

```ini
# /etc/systemd/system/nas-photosync-pcspkr.service
# 开机加载 pcspkr 驱动，供 beep 使用；不修改发行版黑名单文件
[Unit]
Description=Load PC Speaker driver for NAS PhotoSync buzzer
# 在模块加载和 udev 启动后执行
After=systemd-modules-load.service systemd-udevd.service
# 只有硬件存在 pcspkr 平台设备时才运行
ConditionPathExists=/sys/bus/platform/devices/pcspkr

[Service]
# 一次性执行完即退出，但保留成功状态
Type=oneshot
# 显式加载 pcspkr 模块；路径按发行版确认，通常在 /usr/sbin
ExecStart=/usr/sbin/modprobe pcspkr
RemainAfterExit=yes

[Install]
# 在多用户目标启动时启用
WantedBy=multi-user.target
```

```bash
# 写入上面的 systemd 服务文件（覆盖同名受管文件；如已存在可先备份）
sudo tee /etc/systemd/system/nas-photosync-pcspkr.service >/dev/null <<'EOF'
[Unit]
Description=Load PC Speaker driver for NAS PhotoSync buzzer
After=systemd-modules-load.service systemd-udevd.service
ConditionPathExists=/sys/bus/platform/devices/pcspkr

[Service]
Type=oneshot
ExecStart=/usr/sbin/modprobe pcspkr
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
EOF

# 重新加载 systemd 单元并立即启用（开机自启）
sudo systemctl daemon-reload
sudo systemctl enable --now nas-photosync-pcspkr.service
```

如果之前按错误示例创建过 `/etc/modules-load.d/nas-photosync-pcspkr.conf`，它会被黑名单拒绝并在启动日志中产生 `deny-listed` 提示；可以移除或重命名该文件，保留发行版的 `blacklist.conf` 原样即可。

验证服务状态，并建议重启一次确认开机自动加载：

```bash
# 预期输出 enabled / active；若为 disabled 或 inactive，检查 systemctl status 与 journal
systemctl is-enabled nas-photosync-pcspkr.service
systemctl is-active nas-photosync-pcspkr.service
# 确认 pcspkr 内核模块已加载；无输出说明模块未加载
lsmod | grep '^pcspkr'
# 确认设备权限为 root:beep 0620
ls -l /dev/input/by-path/*spkr* 2>/dev/null
# 以服务用户实际发一声；能听到且退出码 0 为通过
beep -f 1000 -l 200
# 通过程序实际播放诊断音并输出 JSON
nasphotosync feedback-test --sound --json
```

重启后重复上述验证，预期 `pcspkr` 仍已加载、设备权限为 `root:beep 0620`，并且实际测试退出码为 0。若不再需要蜂鸣器，执行：

```bash
# 停止并取消开机自启，然后删除服务文件并重新加载 systemd
sudo systemctl disable --now nas-photosync-pcspkr.service
sudo rm /etc/systemd/system/nas-photosync-pcspkr.service
sudo systemctl daemon-reload
```

当前启动中已加载的模块会保留到重启；重启后恢复发行版默认黑名单行为。

如果选择直接修改 `/etc/modprobe.d/blacklist.conf` 注释 `blacklist pcspkr`，也可以实现开机自动加载，但该文件属于发行版包管理，升级时可能出现配置文件提示或被覆盖；务必保留备份，只改 `pcspkr` 一行，不要改动 `snd_pcsp`，升级后应重新确认模块是否仍能加载。

#### 1.4.5 不安装 `beep`：使用 `/dev/console` 回退

没有 `beep` 时，程序会尝试向 `/dev/console` 写入 BEL 字符。这条路径只能发出单声，无法播放 `rising` / `falling` / `double` 的音调序列。多数系统默认 `/dev/console` 是 `root:tty` 且只有所有者可写，普通服务用户没有权限；程序不会自动修改该权限。如果确实要走回退路径，需要自行按发行版的 udev/ACL 机制只授予服务用户写权限，不建议使用 `chmod 666` 放宽到所有用户，也不建议为了让声音生效而把服务改成 root 运行。若需要区分成功与失败音调，仍建议安装 `beep`。

#### 1.4.6 配置与验证

推荐配置（无头服务器）：

```yaml
feedback:
  sound:
    mode: "buzzer"               # 只用主板蜂鸣器；没有 beep 时回退 /dev/console 单声
    success_pattern: "rising"    # 成功音调；可改为 falling / double / none
    failure_pattern: "falling"   # 失败音调
  notifications:
    mode: "off"                  # 无头服务器关闭桌面通知；可改为 auto / always
```

桌面环境希望优先使用桌面音频时可保持 `feedback.sound.mode: "auto"`；`auto` 在桌面音频不可用或没有桌面会话时会尝试蜂鸣器。然后执行：

```bash
# 只检查配置和 beep/控制台是否存在，不发声
nasphotosync feedback-test --sound --check-only --json
# 实际播放测试音，并输出 JSON 结果与退出码
nasphotosync feedback-test --sound --json
```

预期 `check-only` 输出 `"status": "ok"`、`"backend": "buzzer:beep"`；实际测试能听到声音且退出码为 0。若使用 systemd 服务，确认 `beep` 位于服务 `PATH` 中（标准包安装到 `/usr/bin/beep` 通常已包含）；修改权限、用户组或模块后重新登录或重启，再插卡测试一次。

---

## 2. 桌面通知

### 2.1 通知事件

| 事件 | 标题 | 说明 |
|---|---|---|
| 识别到相机卡 | `NAS PhotoSync：开始同步` | 由 `notify_started` 控制，处理前发送 |
| 上传成功 | `NAS PhotoSync：同步完成` | 显示上传数量 |
| 没有新照片 | `NAS PhotoSync：没有新照片` | 由 `notify_no_photos` 控制 |
| 同步失败 | `NAS PhotoSync：同步失败` | 使用 `critical` 紧急度，带原因和日志路径 |
| 自动卸载卡片 | `NAS PhotoSync：SD 卡已自动卸载` | 仅程序按 `source.eject` 实际卸载后发送，由 `notify_ejected` 控制；无头 `--automount` 由服务在进程退出后清理挂载，不触发此通知 |
| `watch` 预检失败 | `NAS PhotoSync：watch 启动预检失败` | 缺少 OpenSSH 或环境不完整 |
| `watch` 配置错误 | `NAS PhotoSync：watch 配置错误` | `config.watch_settings()` 校验失败（如非法秒数）；使用 `critical` 紧急度，由 `feedback.notifications.mode` 控制是否发送 |
| `watch` 参数错误 | `NAS PhotoSync：watch 参数错误` | 命令行参数非法（如 `--timeout` / `--interval` / `--no-eject` 组合）；使用 `critical` 紧急度，由 `feedback.notifications.mode` 控制是否发送 |
| `watch` 等待超时 | `NAS PhotoSync：等待超时` | `--timeout` 到期 |
| `dry-run` 完成 | `NAS PhotoSync：[dry-run] 扫描完成` | `sync/watch --dry-run` 在线只读预演完成；`preview` 不发送通知也不播放声音 |

不会发送通知的情况：

- 普通 U 盘等良性跳过；
- 用户按 Ctrl+C 中断；
- 通知后端不可用或发送失败（只记录日志）。

### 2.2 模式

| `feedback.notifications.mode` | 行为 |
|---|---|
| `auto` | Linux：有桌面会话才发送；Windows：通过 PowerShell 发送 |
| `always` | 强制尝试发送 |
| `off` | 不发送 |

### 2.3 平台差异

**Linux**：

- 优先 `notify-send`，不可用时回退 `gdbus`；
- 没有桌面会话时，`auto` 跳过；
- 失败通知使用 `critical` 紧急度。

**Windows**：

- 通过 PowerShell 发送 WinRT Toast，优先使用 Windows PowerShell 5.1，找不到时尝试 `pwsh`；PowerShell 7 下 WinRT Toast 类型可能不可用，会自动回退气泡通知；
- 标题/正文支持中文、多行文本与 emoji，不依赖控制台代码页；异常控制字符会被安全清理，不会导致通知丢失；终端乱码不代表通知文字损坏；
- 如果 NAS PhotoSync 的 AUMID 未注册（例如没有开始菜单快捷方式），Windows 11 会静默丢弃 Toast，程序自动回退为气泡通知，系统里可能显示为「Windows PowerShell 5.1」；
- 不依赖 D-Bus；
- Windows 不自动卸载卡片，因此不会出现卸载通知；
- Linux 无头的 `--automount` 由 systemd 服务在程序退出后卸载挂载，程序已退出，不会发送卸载通知。

只想减少通知条数或完全关闭通知时，见第 4 节常见组合；各开关默认值见 [`configuration.md`](configuration.md) 第 9.2 节。

---

## 3. 外部命令钩子（无头通知）

没有桌面会话、或希望把结果推送到手机/其他系统时，使用顶层 `hooks.commands` 调用外部命令。它与声音、桌面通知相互独立；关闭桌面通知不会关闭钩子。把包装脚本配置为 `hooks.commands` 中的一条 argv 列表并订阅需要的事件即可；配置块、字段取值、校验规则与命令执行语义见 [`configuration.md`](configuration.md) 第 9.3 节，完整 JSON 契约见 [`../dev/design/command-hooks-design.md`](../dev/design/command-hooks-design.md)。

### 3.1 事件与载荷

`hooks.commands` 支持同步结果事件 `success`、`no_photos`、`partial`、`failure`，在线预演事件 `dry_run`，以及生命周期事件 `started`（已识别相机卡、开始扫描前）和 `ejected`（程序实际成功自动卸载后）。`started` 也适用于空卡、`sync --udev`、`watch` 与 `watch --loop`；dry-run、非相机卡、普通 U 盘良性跳过、锁冲突、`source.eject: never` / `--no-eject`、卸载失败、Windows 与无头 `--automount` 服务退出后的清理都不会触发对应生命周期事件。`preview` 不触发任何钩子。每次匹配时命令从 stdin 收到一个 UTF-8 JSON 对象，并带有 `NASPHOTOSYNC_*` 环境变量；事件名、JSON 字段和环境变量名不随界面语言翻译，适合脚本稳定解析。同一同步的钩子顺序为 `started` → 同步结果事件 → `ejected`（仅实际卸载成功时），`started` 钩子持锁执行，过长脚本会推迟扫描开始。完整事件条件、载荷字段、环境变量列表与执行语义见 [`configuration.md`](configuration.md) 第 9.3 节和 [`../dev/design/command-hooks-design.md`](../dev/design/command-hooks-design.md)。

### 3.2 ntfy 接入示例

先在手机安装 ntfy App，并订阅一个**随机长主题**（公共 `ntfy.sh` 上主题名视同凭据；也可在 NAS Docker 中自建 ntfy 后替换 URL）。

创建包装脚本，例如 `/usr/local/bin/nas-photosync-notify`：

```sh
#!/bin/sh
# 读取配置的钩子事件，把结果推送到 ntfy；主题通过环境变量 NTFY_TOPIC 提供
set -eu
# 未设置 NTFY_TOPIC 时立即报错退出；不要硬编码主题到脚本
topic="${NTFY_TOPIC:?set NTFY_TOPIC}"
# 失败事件用 high 优先级，其余用 default
level="default"
[ "$NASPHOTOSYNC_EVENT" = "failure" ] && level="high"
# 组装简短文本；避免包含挂载点等敏感信息
body="event=$NASPHOTOSYNC_EVENT status=$NASPHOTOSYNC_STATUS \
uploaded=$NASPHOTOSYNC_UPLOADED failed=$NASPHOTOSYNC_FAILED"
# -f 失败即非零退出，-sS 静默进度但保留错误，-X POST 发送文本
curl -fsS \
  -H "Priority: $level" \
  -H "Title: NAS PhotoSync $NASPHOTOSYNC_EVENT" \
  -d "$body" \
  "https://ntfy.sh/$topic"
```

```bash
# 确保脚本属主是服务运行用户，并具有可执行权限（例如 700）
sudo chown "$USER:$(id -gn)" /usr/local/bin/nas-photosync-notify
chmod 700 /usr/local/bin/nas-photosync-notify
```

在交互终端测试时可直接 `export NTFY_TOPIC='替换为随机长主题'`；但如果要在 udev 触发服务里使用，systemd 不会继承 shell 配置，需要把环境变量写入受保护的环境文件并在 drop-in 中引用，例如：

```ini
# /etc/systemd/system/nas-photosync-trigger@.service.d/10-notify-env.conf
# 让 udev 触发服务读取受保护环境文件中的 NTFY_TOPIC
[Service]
EnvironmentFile=/etc/nas-photosync/notify.env
```

```bash
# 创建仅 root 可访问的环境目录
sudo install -d -m 700 /etc/nas-photosync
# 以 600 权限写入主题；替换为你的随机长主题
(umask 077; printf 'NTFY_TOPIC=%s\n' '替换为随机长主题' | sudo tee /etc/nas-photosync/notify.env >/dev/null)
# 确认属主为 root，避免普通用户读取主题
sudo chown root:root /etc/nas-photosync/notify.env
# 重新加载 systemd 让 drop-in 生效
sudo systemctl daemon-reload
```

**不要**把 token/主题直接写进 `hooks.commands[].command` 参数，避免出现在进程列表和日志里。脚本可以只读取需要的字段；不希望外部服务看到挂载点时不要发送 `NASPHOTOSYNC_MOUNT_POINT`。

自建 ntfy 时把脚本中的 `https://ntfy.sh` 换成自己的服务地址，并按需要配置访问令牌（同样通过环境变量或受保护配置文件提供）。

其他服务（Home Assistant webhook、Discord webhook、Bark、邮件等）都可以用同样的包装脚本方式接入；本项目不内置第三方服务适配器。

---

## 4. 常见组合

### 桌面用户：有声音、有通知，但只在成功和失败时提醒

```yaml
feedback:
  sound:
    mode: "auto"              # 桌面会话优先桌面音频；失效时回退蜂鸣器
  notifications:
    mode: "auto"              # 有桌面会话时发送桌面通知
    notify_started: false     # 开始同步时不通知
    notify_ejected: false     # 自动卸载后不通知
    notify_no_photos: false   # 没有新照片时不通知
```

### 只在失败时响铃

```yaml
feedback:
  sound:
    mode: "auto"              # 使用系统可用的声音后端
    success_pattern: "none"   # 成功时静音
    failure_pattern: "falling" # 失败时播放下行音
```

### 无头服务器：只用蜂鸣器，不发桌面通知

```yaml
feedback:
  sound:
    mode: "buzzer"            # 只用主板蜂鸣器
  notifications:
    mode: "off"               # 无桌面环境，关闭桌面通知
```

### 完全静音

```yaml
feedback:
  sound:
    mode: "off"               # 完全静音
  notifications:
    mode: "off"               # 不发送桌面通知
```

---

## 5. 排查

声音或通知没有反应时，先运行本地诊断命令（不访问 NAS、不读写账本、不扫描卡片、不获取操作锁、不触发外部钩子）：

```bash
# 实际测试声音与桌面通知；不带通道开关时两者都测试
nasphotosync feedback-test
# 只检查配置、会话与后端可用性，不发声、不发送
nasphotosync feedback-test --check-only
# 只测试声音通道并使用机器可读输出
nasphotosync feedback-test --sound --json
# 只测试桌面通知通道并使用机器可读输出
nasphotosync feedback-test --notification --json
```

`--check-only` 不播放、不发送、不生成 WAV 缓存，只探测配置、桌面会话、命令/设备是否存在。实际测试或探测成功只表示测试已交给所选后端（或后端看起来可用），**不能保证你一定听到或看到了提示**，尤其是 Windows Toast/通知中心；仍应以实际听感/屏幕和日志为准。参数、退出码 0/1/2 与固定 JSON schema 见 [`commands.md`](commands.md) 第 20 节。

### 没有声音

1. 运行 `nasphotosync feedback-test --sound --check-only --json` 与 `nasphotosync feedback-test --sound --json`，查看声音通道的 `mode`、`status`、`backend` 与 `detail`（`disabled` 表示配置为 `off` 或 `success_pattern` 为 `none`）；
2. 检查 `feedback.sound.mode` 是否被设为 `"off"` 或 `"desktop"`；`desktop` 模式在无桌面会话或播放器不可用时不会回退蜂鸣器；
3. Linux 桌面确认命令存在：`command -v pw-play paplay aplay beep`；无桌面或桌面失败时按第 1.4 节检查 `beep` 安装、PC Speaker 设备权限和内核模块，或确认 `/dev/console` 对服务用户可写；
4. 如果 `feedback-test --check-only` 报告 `buzzer:beep` 但实际没有声音，直接以服务用户执行 `beep -f 1000 -l 200`，检查 `/dev/input/by-path/*spkr*` 权限、`pcspkr` 模块是否加载以及发行版黑名单；`--check-only` 只检查命令存在，不会验证硬件能否发声；
5. 如果在 SSH 终端执行 `printf '\a'` 听到声音，通常只是本地终端程序的响铃，不代表远端主板蜂鸣器可用；`sudo echo -e '\a' > /dev/console` 的重定向也不会以 root 打开设备，正确测试需使用 `sudo sh -c "printf '\a' > /dev/console"`（仅用于手动确认控制台回退）；
6. 如果只有 `buzzer:console`，说明程序走了 `/dev/console` 单声回退；需要音调序列请按第 1.4 节安装并授权 `beep`；
7. Windows 确认使用 `auto` 或 `buzzer`，`desktop` 在 Windows 下不播放；确认 `winsound` 可用；
8. 查看日志中的音频失败或降级信息。

### 没有通知

1. 运行 `nasphotosync feedback-test --notification`，查看通知通道的 `mode`、`status`、`backend` 与 `detail`（例如 Linux `auto` 且无桌面会话会报告 `unavailable` / `no desktop session`）；
2. 检查 `feedback.notifications.mode` 是否为 `"off"`；
3. Linux 确认桌面通知守护正在运行，`notify-send "test" "hello"` 可测试；`notify-send` 不可用时程序会尝试 `gdbus`；
4. 检查对应事件开关，例如 `notify_started`、`notify_no_photos`；
5. Windows 11 未注册 AUMID 时 Toast 会回退气泡（可能显示为 PowerShell），属于已知行为；`feedback-test` 报告成功后仍以屏幕实际显示为准；
6. 普通 U 盘和 Ctrl+C 不会发送通知，这是预期行为。

### 外部命令钩子没有执行

1. 运行 `nasphotosync doctor` 查看 `hooks` 检查项；非法条目会被禁用并给出 warning；
2. 确认配置里订阅了对应事件，例如 `dry_run` 必须显式订阅，良性跳过不会触发；`started` 不会在 dry-run/非相机卡/锁冲突时触发，`ejected` 只在实际卸载成功后触发；
3. 检查日志中是否有 `Hook #...` 的 warning（超时、非零退出、命令不存在等）；
4. 手动执行包装脚本并检查权限，确保命令位于 udev/systemd 服务的 `PATH` 中；
5. 需要调试输出时把日志级别临时调为 `DEBUG`，但仍不要向 stdout 打印 token。

其他同步、NAS 或卡识别问题见 [`troubleshooting.md`](troubleshooting.md)。

---

**相关**：[用户文档入口](README.md) · [命令参考](commands.md) · [配置参考](configuration.md) · [故障排查](troubleshooting.md)
