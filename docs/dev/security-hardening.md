# 安全加固待办事项

> 文档类型：开发计划 / 安全加固待办
> 状态：已完成（SEC-01～SEC-14 全部完成，S0、S1、S2 阶段完成；根据 2026-12-19 本地安全审计整理）
> 最后更新：2026-12-20
> 读者：维护者、贡献者、负责分批实施安全修复的开发者
>
> 相关文档：
> [`roadmap.md`](roadmap.md)（路线图与阶段状态）、
> [`development.md`](development.md)（开发流程与验证命令）、
> [`design/ledger-design.md`](design/ledger-design.md)、
> [`design/backend-architecture.md`](design/backend-architecture.md)、
> [`design/upload-safety-design.md`](design/upload-safety-design.md)、
> [`design/card-detection-design.md`](design/card-detection-design.md)、
> [`design/verify-card-design.md`](design/verify-card-design.md)、
> [`design/fast-skip-design.md`](design/fast-skip-design.md)、
> [`design/pypi-distribution-design.md`](design/pypi-distribution-design.md)

---

## 1. 定位与使用方式

本文件是 **安全加固主题的受跟踪待办清单**，用于把 2026-12-19 本地静态安全审计的
发现拆成可逐批实施、可独立验证、可逐步勾选的工作包。审计原始报告保存在本地归档
`docs/dev/archive/2026-12-19-security-audit-report.md`（本地过程文档，不纳入版本控制
与 sdist）；本文件只保留可执行的待办、验收要求和状态。

使用约定：

- **每次只做一个工作包或一个明确子项**，代码、测试、文档和设计文档放在同一
  PR/提交中；
- 完成一项后勾选对应复选框，并在该项下补一行实现记录（日期、提交、验证命令/
  结果）；同时更新 `roadmap.md` §4.4 的阶段状态；
- 本文件不是“当前已实现行为”的说明；具体实现完成后，行为细节应写回对应
  `design/*-design.md` 与必要的用户文档（中英）；
- 如果修复改变了用户可见行为（例如拒绝危险文件名、关闭校验的配置被禁止、
  挂载权限变化），必须同步 `docs/user/` 中文与 `.en.md` 镜像；
- 每次完成工作包后至少运行：
  `uv run pytest`、`uv run ruff check .`、`uv run ruff format --check .`、
  `uv run mypy src`、`uv run python devtools/check-docstrings.py`、
  `uv run pytest tests/test_docs_links.py -q --no-cov`、`uv run mkdocs build --strict`。

### 1.1 阶段与状态

为避免与路线图的“功能投入优先级”混淆，安全加固使用 **S0 / S1 / S2** 阶段：

| 阶段 | 含义 | 建议节奏 |
|---|---|---|
| **S0** | 立即处理：直接影响本机执行、本地文件越界、root 信任边界或发布供应链 | 下一版本前完成，不与新功能并行拖延 |
| **S1** | 下一阶段核心加固：中危问题与高频攻击面 | S0 后分批完成 |
| **S2** | 后续纵深防御与健壮性加固 | 按发布节奏穿插 |

单项状态：`待开始` / `进行中` / `已完成` / `已讨论暂缓`。

### 1.2 威胁模型与决策原则

- 不可信输入：SD 卡/本地目录中的文件名、EXIF/容器内容、NAS 上已有文件名、
  远端 SFTP/WebDAV 服务端响应；
- 远端信任边界：被攻陷的 NAS/SFTP/WebDAV 服务端不等于可信备份证明；
- 本机多用户/共享目录：缓存照片、SQLite、日志、outbox、配置默认权限不能
  假设单用户安全；
- 配置默认视为本地用户控制，但错误配置（如 YAML `null`、以 `-` 开头的路径）
  应安全失败或显式告警，而不是静默降级；
- 修复优先选择**拒绝/安全失败（fail-closed）**，而不是静默忽略或自动降级。

---

## 2. 总览表

| ID | 阶段 | 严重度 | 主题 | 主要位置 | 状态 |
|---|---|---|---|---|---|
| SEC-01 | S0 | 高 | SFTP 批处理命令注入与文件名输入校验 | `target/sftp.py`、`media/renamer.py`、`media/scanner.py`、`sync/cache.py` | 已完成 |
| SEC-02 | S0 | 高 | 账本拉取路径穿越、远端列表解析与 `host_id` 校验 | `ledger/client.py`、`target/sftp.py`、`storage/journal.py` | 已完成 |
| SEC-03 | S0 | 高 | 自动挂载 root helper 与安装脚本信任边界 | `systemd/` 模板、`app/system.py`、`platforms/mounting.py`、`scripts/` | 已完成 |
| SEC-04 | S0 | 高 | CI/发布供应链固定与最小权限 | `.github/workflows/`、`pyproject.toml`、`.pre-commit-config.yaml` | 已完成 |
| SEC-05 | S1 | 高/中 | 账本完整性、事件 schema 与 outbox 原子性 | `ledger/client.py`、`storage/ledger_store.py`、`core/events.py`、`sync/card_verify.py` | 已完成 |
| SEC-06 | S1 | 中 | 本地敏感文件权限、配置原子写、锁与临时文件 | `sync/cache.py`、`storage/`、`app/logging.py`、`app/config.py`、`platforms/locking.py`、`cli/commands/ledger.py` | 已完成 |
| SEC-07 | S1 | 中 | SSH/WebDAV 校验、凭据处理与探测工具 | `app/runtime.py`、`target/sftp.py`、`target/webdav.py`、`app/doctor.py`、`devtools/webdav_probe.py` | 已完成 |
| SEC-08 | S1 | 中 | 外部命令、挂载与脚本参数加固 | `target/local.py`、`sync/import_nas.py`、`source/detector.py`、`platforms/`、`scripts/`、`app/system.py` | 已完成 |
| SEC-09 | S1 | 中 | Docker 工作流权限、构建上下文与镜像固定 | `.github/workflows/docker.yml`、`.dockerignore`、`Dockerfile`、`devtools/check-docker-image.py` | 已完成 |
| SEC-10 | S1 | 中 | 媒体/网络不可信输入资源上限 | `media/exif.py`、`media/heif.py`、`target/webdav.py`、`storage/journal.py` | 已完成 |
| SEC-11 | S1 | 中 | 文件名跨平台清洗与终端/日志控制字符转义 | `media/renamer.py`、`media/scanner.py`、`cli/output.py`、`cli/commands/`、`app/logging.py` | 已完成 |
| SEC-12 | S1 | 中 | 快速跳过与 `verify-card` 信任边界 | `sync/fastskip.py`、`sync/card_verify.py`、`storage/manifest.py`、`docs/user/` | 已完成 |
| SEC-13 | S2 | 低/中 | 数值解析、watch 信号与 Windows 开发脚本健壮性 | `app/config_parsers.py`、`cli/parser.py`、`app/watch_loop.py`、`devtools/windows/` | 已完成 |
| SEC-14 | S2 | 低 | Docker Compose、发布标签与文档/验收收尾 | `docker/compose.example.yaml`、`.github/workflows/`、`docs/` | 已完成 |

---

## 3. 详细待办

### SEC-01 [S0 / 高] SFTP 批处理命令注入与文件名输入校验

**来源**：审计 H-1、M-5（输入部分）
**问题摘要**：`put`/`get` 批处理行用双引号直接拼接，原始文件名可含换行、双引号
或控制字符，导致额外 SFTP 命令（上传/下载/删除/改名等）。

**修复提案**
- [x] 先在测试中固定行为：对来自卡片/本地/远端的文件名做统一规范化与安全校验，
  明确拒绝或替换的字符集合（至少拒绝 `\r`、`\n`、NUL、控制字符；对 `"`、`\`、
  `/`、路径分隔符做拒绝或安全替换）；
- [x] 处理 Windows 兼容问题（`: `、尾随空格/点、保留设备名、超长文件名），避免
  生成无法在目标文件系统落盘或语义异常的路径；
- [x] 重写 `target/sftp.py` 的 `upload_many`、`upload_one_sftp`、`download_file`
  参数构造：不直接拼接未转义的批处理行；对路径做严格验证/安全引用，拒绝换行与
  引号；必要时调整 `run_sftp_batch` 接口；
- [x] 在 `media/scanner.py`、`media/renamer.py`、`sync/cache.py` 的入口做防御性
  校验，确保暂存路径与远端相对路径不携带控制字符；
- [x] 评估 POSIX `scp` 路径（`target/sftp.py:1077-1080`）在旧版 OpenSSH 下的
  远端 shell 解释风险，必要时限制字符集或显式使用 SFTP 传输。

**验收**
- [x] 新增恶意文件名测试：`\n`、`\r`、`"`、`'`、`\`、`..`、NUL、ANSI ESC、
  Windows 保留名、超长名；
- [x] 测试确认批处理文件中只会出现预期的单条命令，本地/远端不会产生越界读写；
- [x] 若用户可见行为变化（拒绝/重命名文件），同步 `docs/user/` 中英与相关设计
  文档。

**实现记录（2026-12-19）**
- 提交：`0bfedbf` `fix(security): 修复 SFTP 批处理命令注入与文件名校验`
- 实现：新增 `core/filenames.py` 统一规范化（拒绝控制字符/路径分隔符；替换
  Windows 非法可打印字符；清理尾随空格/点；Windows 保留设备名前加 `_`；按
  UTF-8 字节截断并保留扩展名）。扫描、重命名、暂存与 SFTP 边界均使用统一校验；
  暂存名预留序号前缀与 `.part` 后缀，最终文件名 ≤255 字节。`target/sftp.py`
  批处理 put/get 路径严格校验并双引号引用，拒绝控制字符、双引号、反斜杠、
  glob 通配符与 `..`；`run_sftp_batch` 拒绝空命令/控制字符命令。所有平台上传
  统一改用 `sftp put`，移除旧版 OpenSSH `scp` 的远端 shell 路径风险。
- 验证：`uv run pytest`（2084 passed, 5 skipped；行覆盖 99.70%、分支覆盖 99.33%，
  新增/修改模块覆盖率 100%）、`uv run ruff check .`、`uv run ruff format --check .`、
  `uv run mypy src`、`uv run python devtools/check-docstrings.py`、
  `uv run pytest tests/test_docs_links.py -q --no-cov`、`uv run mkdocs build --strict`、
  `pre-commit run`（含 pytest/coverage）全部通过。
- 文档：同步 `docs/user/troubleshooting.md` / `troubleshooting.en.md` 与
  `docs/dev/design/backend-architecture.md`、`upload-safety-design.md`、
  `watch-mode-design.md`、`docs/dev/development.md`。
- 审查修复（2026-12-19）：提交 `ea64891`
  `fix(security): 加固非法 UTF-8 文件名与 SFTP 路径校验`
  - 拒绝 surrogateescape 代理项字符（`U+D800`–`U+DFFF`），扫描器按约定跳过并
    告警，修复非法 UTF-8 文件名导致的 `UnicodeEncodeError` 与整卡扫描中断；
  - SFTP 批处理路径与命令行复用同一非法字符校验并抛出 `SftpPathError`，
    `download_file` 映射为 `TargetUnavailableError`，补充非法字节回归测试；
  - 统一 `[`、`]` glob 通配符清洗规则，修正恒真测试断言并清理过时 `scp`
    测试描述；
  - 验证：`uv run pytest`（2097 passed, 5 skipped；行覆盖 99.70%、分支覆盖
    99.33%）、`ruff check`、`ruff format --check`、`mypy src`、
    `check-docstrings.py`、`docs_links`、`mkdocs build --strict`、
    `pre-commit run` 全部通过。

---

### SEC-02 [S0 / 高] 账本拉取路径穿越、远端列表解析与 `host_id` 校验

**来源**：审计 H-2
**问题摘要**：`LedgerClient.local_path/remote_path` 直接拼接远端 `RemoteFile.path`；
SFTP `list_files` 以换行/制表符解析 `find` 输出；`host_id` 可含路径穿越字符。

**修复提案**
- [x] 在 `ledger/client.py` 增加集中路径校验函数：仅接受规范化 POSIX 相对路径，
  拒绝绝对路径、空段、`.`、`..`、NUL、反斜杠；校验结果必须形如
  `<host_id>/<segment>.jsonl`，并在拼接本地路径后做 `resolve().is_relative_to`
  包含性检查；
- [x] `pull()` 与 `_pull_strict()`（含 `read_only` 分支）所有远端列表项都通过上述
  校验；普通 `pull` 至少强制 `.jsonl` 后缀；
- [x] `target/sftp.py:list_files` 改用 NUL 分隔输出（如 `find ... -printf
  '%P\0%s\0%T@\0'`）并严格解析，拒绝越界/异常路径条目；
- [x] 校验 `host_id`（配置与本地 `host_id` 文件）符合 `[A-Za-z0-9._-]{1,64}` 且
  非 `.`/`..`；不合法时配置报错/重新生成并记录告警；
- [x] 检查 `storage/journal.py` 的 `host_dir`、`ledger/client.py` 的 outbox 与
  远端 `relative` 拼接、`target/uploader.py` 的 `.temp` 前缀均使用校验后的
  `host_id`。

**验收**
- [x] 单元测试覆盖伪造 SFTP `find` 输出（绝对路径、`../`、含换行/制表符文件名）、
  WebDAV/Local 越界路径、非法 `host_id` 配置；
- [x] 测试确认越界请求被拒绝且本地镜像/outbox 之外文件不会被写入/移动；
- [x] 更新 `design/ledger-design.md` 中路径与信任边界说明。

**实现记录（2026-12-19）**
- 提交：`82006da` `fix(security): 加固账本路径校验、SFTP 列表解析与 host_id`
- 实现：`core/filenames.py` 新增 `validate_host_id`（`[A-Za-z0-9._-]{1,64}`、
  非 `.`/`..`）；`ledger/client.py` 新增 `validate_ledger_relative_path` 与
  `LedgerPathError`，所有远端列表项在普通/严格/只读拉取中均校验，普通拉取对
  非法项记录 ERROR 并跳过、严格模式抛出 `LedgerPullError`；本地镜像、临时文件、
  outbox 与推送目标均做 `resolve().is_relative_to` 包含性检查；`host_id` 配置
  非法直接报错，本地文件非法/为空/不可读时告警并重新生成，主机名生成时清洗；
  `storage/journal.py`、`ledger` outbox、`target/uploader.py` 临时前缀统一使用
  校验后的 `host_id`；SFTP `list_files` 改用 `%P\0%s\0%T@\0` 并严格解析三元组，
  拒绝绝对路径、`..`、反斜杠、控制字符与越界路径；`LocalBackend` 拒绝越出
  root 的路径；`doctor` 校验配置的 `host_id`，CLI 将非法 host_id 作为用户
  错误返回 2。
- 验证：`uv run pytest`（2172 passed, 5 skipped；行/分支覆盖均达到门禁）、
  `uv run ruff check .`、`uv run ruff format --check .`、`uv run mypy src`、
  `uv run python devtools/check-docstrings.py`、
  `uv run pytest tests/test_docs_links.py -q --no-cov`、
  `uv run mkdocs build --strict`、`pre-commit run --all-files` 全部通过。
- 文档：同步 `docs/dev/design/ledger-design.md`、
  `docs/dev/design/backend-architecture.md` 与
  `docs/user/configuration.md` / `configuration.en.md`、
  `docs/user/ledger-and-recovery.md` / `ledger-and-recovery.en.md`。
- 审查修复（2026-12-19）：提交 `144fe82`
  `fix(security): 修复 SEC-02 审查发现的边界问题`
  - 本地 `host_id` 文件存在但为空时同样记录告警；账本段名限制 ≤255 UTF-8 字节并复用
    `sanitize_filename` 跨平台文件名规则；普通拉取捕获本地写入/替换 `OSError` 并告警
    跳过、严格拉取转换为 `LedgerPullError`，同时尽力清理失败临时文件；
  - SFTP `list_files` 使用 `surrogateescape` 解码，拒绝代理项/非法字节与 `U+FFFD`，
    同时保持合法 UTF-8 文件名可解析；`ledger.host_id` 统一为字符串或 `null`
    （`null` 自动生成、其他非字符串类型报错），`run_id` 与 `CardVerifier` 的
    `host_id` 增加防御性校验；旧 `host_id` 非法重新生成时告警说明旧镜像/outbox/
    journal 目录不会自动迁移或清理；
  - 修正任务来源为审计 H-2；
  - 验证：`uv run pytest`（2193 passed, 5 skipped；总覆盖 99.64%）、
    `ruff check`、`ruff format --check`、`mypy src`、`check-docstrings.py`、
    `docs_links`、`mkdocs build --strict`、`pre-commit run --all-files` 全部通过。

---

### SEC-03 [S0 / 高] 自动挂载 root helper 与安装脚本信任边界

**来源**：审计 H-3、低危项 2
**问题摘要**：`--automount` drop-in 的 `+` 命令以 root 执行用户可写 venv/项目中的
Python；单元 `PATH` 把 `@CLI_BIN_DIR@` 放在首位；root 安装脚本 `source` 用户可写
仓库文件并依赖 PATH。

**修复提案**（先做设计决策：安装路径/helper 形态）
- [x] 评估并选定方案：root helper 改为 root 所有的独立可执行文件（如
  `/usr/libexec/nas-photosync/`）或 systemd mount unit/受限 helper；**禁止 root
  执行用户可写 venv/项目目录**；
- [x] 修改 `systemd/nas-photosync-trigger@.service` 与
  `50-automount.conf` 模板：root 前缀使用干净 PATH（不含用户可写目录），
  `ExecStartPre`/`ExecStopPost` 调用受保护的 helper；
- [x] `platforms/mounting.py` 使用绝对路径调用 `mount`/`umount`/`findmnt`/`lsblk`/
  `udevadm`，避免 PATH 查找；`app/system.py` 渲染时转义/拒绝换行与 `%`，临时文件
  使用 `mkstemp`/`O_EXCL`；
- [x] `scripts/install-udev.sh`、`install-timers.sh`、`_install-common.sh`、
  `diagnose-udev.sh` 校验模板与 `source` 文件的所有者/权限，特权命令使用绝对路径；
- [x] 更新安装/卸载逻辑与测试（含无头 Ubuntu 实机验收计划；不执行真实系统修改的
  单元测试覆盖渲染与命令构造）。

**验收**
- [x] 静态/单元测试断言 root 前缀中不存在用户可写路径、PATH 不包含
  `@CLI_BIN_DIR@`；
- [x] 渲染模板拒绝含换行/NUL/`%` 的路径或正确转义；
- [x] 文档明确 `--automount` 的安全前提、安装目录权限与卸载行为；如需实机验收，
  更新 `design/card-detection-design.md` 验收章节与测试计划。

**实现记录（2026-12-19）**
- 提交：`55492cb` `fix(security): 加固 udev 自动挂载 helper 与安装脚本信任边界`
- 设计决策：选用 root 所有的独立可执行 helper
  `/usr/libexec/nas-photosync/nas-photosync-udev-helper`（目录/文件 0755、属主
  root）。安装时复制包内 `platforms/mounting.py`（自包含、仅标准库），首行为
  `#!/usr/bin/python3 -I`，由系统 Python 隔离执行；不导入用户可写 venv/项目
  代码。`--automount` drop-in 的 `ExecStartPre`/`ExecStopPost` 使用
  `/usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin` 调用 helper；触发服务模板
  `PATH` 固定为系统目录并移除 `@CLI_BIN_DIR@`。`system udev-mount` /
  `udev-unmount` CLI 保留为内部兼容/手工诊断入口但 drop-in 不再调用；
  `uninstall-udev` 同时移除 helper 与空目录。源码脚本属主/权限策略为 root 或
  `SUDO_USER`/当前用户所有、拒绝符号链接与世界可写，组可写仅在私有主组
  （组名等于属主且无成员）时兼容。
- 实现：`platforms/mounting.py` 固定 `/usr/bin/{mount,umount,findmnt,lsblk,udevadm}`
  绝对路径、拒绝相对命令并传入最小干净子进程环境，新增独立 `main()`；
  `app/system.py` 渲染拒绝 ASCII/C1 控制字符（含换行/NUL）、`%` 转义为 `%%`，
  临时文件改用 `mkstemp`+fsync+原子替换，校验/收紧 helper 目录与目标属主/权限；
  Shell 渲染器同样拒绝控制字符、转义 `%`、使用 `mktemp`；`_install-common.sh`、
  安装/卸载/诊断脚本在 `source` 前校验脚本目录/公共文件/消息目录/模板属主与
  权限，设置干净 `PATH` 并使用 `/usr/bin/...` 绝对特权命令；补全中英文 shell
  消息目录与新测试。
- 验证：`uv run pytest`（2242 collected，2237 passed、5 skipped；总行覆盖
  99.73%、分支覆盖 99.35%，`app/system.py` 与 `platforms/mounting.py` 100%）、
  `uv run ruff check .`、`uv run ruff format --check .`、`uv run mypy src`、
  `uv run python devtools/check-docstrings.py`、
  `uv run pytest tests/test_docs_links.py -q --no-cov`、
  `uv run mkdocs build --strict`、`shellcheck -S warning scripts/*.sh scripts/i18n/*.sh`、
  `pre-commit run`（含 pytest/coverage）全部通过；`tests/integration/test_scripts.py`
  的 mount namespace 冒烟在本机因环境不支持 user namespace 跳过。
- 文档：同步 `docs/dev/design/card-detection-design.md`（含 18.6.5/18.7）、
  `architecture.md`、`development.md`、`pypi-distribution-design.md`、
  `scripts/README.md` 与用户文档 `install-linux-headless` / `install-linux-desktop` /
  `commands` / `troubleshooting` 中英镜像。
- 风险/遗留：本次未做真实系统安装或真实挂载，无头实机升级时建议按设计文档
  18.7 与用户无头验收清单复核 helper 权限及挂载/卸载日志；手工以 sudo 运行
  用户可写源码目录中的脚本仍是用户主动授权行为，权限校验用于阻止共享/被其他
  用户篡改的源文件。
- 审查修复（2026-12-19）：提交 `b31f852`
  `fix(security): 修复 SEC-03 审查发现的升级迁移与信任链问题`
  - 不带 `--automount` 的升级重装也会检查受管 drop-in：包含旧
    `system udev-mount`/`udev-unmount` 或用户可写 CLI 路径时自动安装受保护
    helper 并重写 drop-in（CLI 记录英文告警，Python 与 Shell 均保留
    `.bak.<时间戳>` 备份），安全的自定义 drop-in 保持不变；补充中英升级说明
    与回归测试；
  - `platforms/systemd.py` 固定 `/usr/bin/systemctl`、`/usr/bin/udevadm` 绝对
    路径，拒绝相对命令并传入最小干净环境；`app/system.py` 的
    `InstallReport.commands` 展示命令同步为绝对路径；
  - Shell 安装/卸载/诊断脚本在 `source` 前校验脚本目录及全部父目录链到 `/`
    （含项目根目录）的属主/写权限，拒绝非私有组/他人可写；残余竞态窗口仅限
    root 或主动 sudo 的授权安装用户（已写入设计/开发文档）；
  - Shell 渲染显式检查 ASCII/C1 控制字符（不依赖 locale `[:cntrl:]`），渲染/
    `sed` 失败通过子 shell `EXIT` trap 清理临时文件；SEC-03 来源按审计修正为
    H-3、低危项 2；
  - 验证：`uv run pytest`（2257 collected，2252 passed、5 skipped；总行覆盖
    99.73%、分支覆盖 99.35%，`app/system.py`、`platforms/systemd.py`、
    `platforms/mounting.py` 100%）、`ruff check`、`ruff format --check`、
    `mypy src`、`check-docstrings.py`、`shellcheck -S warning`、
    `tests/test_docs_links.py`、`mkdocs build --strict`、`pre-commit run`
    （含 pytest/coverage）全部通过；mount namespace 冒烟仍因环境不支持
    user namespace 跳过。
- 复审修复（2026-12-19）：提交 `300abf6`
  `fix(security): 修复 SEC-03 复审的 drop-in 迁移误判与脚本转义`
  - `_dropin_needs_migration` 改为识别全部 `Exec[A-Za-z]*=` 指令并按首命令
    token 精确匹配当前 CLI 路径，移除 `executable_dir` 子串检查；保留
    `system udev-mount/udev-unmount` 与用户可写目录标记判定，避免
    `/usr/bin/nasphotosync` 误迁移新格式 `/usr/bin/env` drop-in 或安全
    `/usr/bin/*` 自定义指令；已补对应回归测试；
  - 恢复 5 个脚本中被写成单引号内真实换行的 `printf '...%s\n'` 格式串；
  - Shell 旧 drop-in 自动迁移补齐与 Python 一致的 `.bak.<时间戳>` 备份，
    中英文升级说明与设计文档同步；
  - 验证：`uv run pytest`（2260 collected，2255 passed、5 skipped；总行覆盖
    99.73%、分支覆盖 99.35%，`app/system.py`、`platforms/systemd.py`、
    `platforms/mounting.py` 100%）、`ruff check`、`ruff format --check`、
    `mypy src`、`check-docstrings.py`、`shellcheck -S warning`、
    `tests/test_docs_links.py`、`mkdocs build --strict`、`pre-commit run`
    （含 pytest/coverage）全部通过；mount namespace 冒烟仍因环境不支持
    user namespace 跳过。

---

### SEC-04 [S0 / 高] CI/发布供应链固定与最小权限

**来源**：审计 H-4、低危项 11/12
**问题摘要**：所有 GitHub Actions 使用可变 tag/分支；发布构建 job 用 `uvx` 临时
执行 `twine`；`uv_build` 为版本范围；release 工作流权限/标签保护不足。

**修复提案**
- [x] 将 `.github/workflows/ci.yml`、`docker.yml`、`release.yml` 中所有 `uses:`
  固定到完整 40 位 commit SHA，并在注释中保留版本号；启用 Dependabot/Renovate
  定期更新（更新需人工审核 diff）；
- [x] 把 `twine` 加入 `pyproject.toml` 的锁定 `dev` 依赖组，发布与 CI 改用
  `uv run --locked twine check`；移除 `uvx twine`；
- [x] 固定 `[build-system]` 中 `uv_build` 为精确版本并在锁文件中约束；记录 Python
  工具链版本/校验策略；
- [x] 收紧发布工作流：限制 `pypi`/`testpypi` environment 审批与 tag 保护；发布前
  校验 tag 源自受保护分支/签名策略（在 `release.md` 固化操作要求）；
- [x] 评估是否为 `dist/` 制品生成并在 publish job 前复核 SHA-256；
- [x] `.pre-commit-config.yaml` 的 hook `rev` 固定 commit SHA，`additional_dependencies`
  使用精确版本，避免本地执行 mutable 供应链代码。

**验收**
- [x] 审核 workflow 文件不存在浮动 `@vN`/`@release/...` 引用（或明确记录例外与
  理由）；
- [x] release/CI 门禁命令改为锁定依赖后全部通过；
- [x] 更新 `docs/dev/release.md` 与 `design/pypi-distribution-design.md` 的发布
  门禁/供应链说明。

**实现记录（2026-12-19）**
- 提交：`522230d` `fix(security): 固定 CI 与发布供应链并收紧发布权限`
- 实现：所有 workflow `uses:` 固定 40 位 commit SHA（通过 `git ls-remote` 核实
  上游 tag/branch 实际提交）并保留版本注释；新增 `.github/dependabot.yml` 每周
  检查 `github-actions` 与 `uv` 更新并要求人工审核；`setup-uv` 固定
  `version: "0.13.14"`。`twine>=7.0.0` 加入 `dev` 组并由 `uv.lock` 锁定 7.0.0，
  CI/发布改为 `uv run --locked twine check`，移除 `uvx twine`。`[build-system]`
  精确固定 `uv_build==0.13.14`，`dev` 组加入 `uv-build==0.13.14`，
  `uv.lock` 记录 0.13.14 与哈希；release 使用 `fetch-depth: 0` 校验 tag 提交
  是 `origin/master` 祖先且 tag 与版本一致；构建后生成 `SHA256SUMS` 作为独立
  artifact（不放入 `dist/`，避免被 PyPI action 上传），`publish-*` 在发布前
  `sha256sum -c` 复核；`build` 保持 `contents: read`，`publish-*` 仅
  `id-token: write`；`release.md` 固化 environment 人工审批、`master` 分支保护、
  `v*` tag 保护与签名 tag、Dependabot/人工审核操作要求。pre-commit hook `rev`
  固定 commit SHA 并保留版本注释，mypy `additional_dependencies` 固定为
  `uv.lock` 中的精确版本（`types-pyyaml==6.0.12.20261206`、`exifread==3.5.1`、
  `timezonefinder==9.2.0`）。新增 `tests/test_supply_chain.py` 覆盖 SHA 固定、
  锁定工具、checksum/tag 校验、pre-commit 与 Dependabot 契约。
- 验证：`uv lock --check`、`uv sync --locked --python 3.14`（含 docs 组）、
  `uv run --locked pytest`（2268 passed, 5 skipped；总覆盖率 99.64%，行
  99.73%、分支 99.35%）、`ruff check .`、`ruff format --check .`、`mypy src`、
  `devtools/check-docstrings.py`、`devtools/check-version.py`、
  `tests/test_docs_links.py` + `test_architecture.py` + `test_supply_chain.py`、
  `mkdocs build --strict`、`pre-commit run --all-files`（含 pytest/coverage）全部
  通过；`uv build` + `check-wheel.py` + `check-sdist.py` +
  `uv run --locked twine check` 通过；workflow/dependabot YAML 语法与所有
  `uses:` 40 位 SHA 格式已用 PyYAML 与测试校验。
- 文档：同步 `docs/dev/release.md`、`docs/dev/development.md`、
  `docs/dev/design/pypi-distribution-design.md`（§3.5/§3.5.1/§5.4/§6）、
  `docs/dev/design/docker-deployment-design.md`、`AGENTS.md` 与
  `docs/dev/security-hardening.md`、`docs/dev/roadmap.md` §4.4。
- 决策/风险：GitHub 仓库侧的 environment required reviewers、`master` 分支保护、
  `v*` tag 保护与签名/GPG 校验属于仓库设置，无法由代码直接强制，已在
  `release.md` 固化操作要求并由 workflow 校验 tag 祖先/版本与 checksum 作为
  技术兜底；Dependabot 不支持 pre-commit hook 更新，需人工定期检查（已在
  `.github/dependabot.yml` 注释说明）；Docker `latest`/预发布 tag 语义与 workflow
  权限进一步拆分保留给 SEC-09/SEC-14，未在本次重复修改。本次未实际触发线上
  GitHub Actions 发布演练；首次发布时需按 `release.md` 复核 environment 审批与
  checksum artifact 行为。
- 审查修复（2026-12-19）：提交 `51a16a4`
  `fix(security): 修复 SEC-04 审查发现的依赖上界与发布隔离问题`
  - 审计低危项 12 运行时依赖上界补齐：`exifread>=3.5.1,<4`、`pyyaml>=6.0,<7`、
    `timezonefinder>=9.0.0,<10`、`watchdog>=3.0.0,<8`、
    `tzdata>=2024.1,<2027; sys_platform == 'win32'`，WebDAV extra 维持
    `httpx>=0.29,<1`；`uv.lock` 同步记录新约束，已锁定版本均满足；策略写入
    `release.md` 与 `design/pypi-distribution-design.md`；
  - 发布事件隔离：`publish-pypi` 仅允许
    `github.event_name == 'push' && startsWith(github.ref, 'refs/tags/v')`，
    `publish-testpypi` 限制
    `github.event_name == 'workflow_dispatch' && github.event.inputs.target == 'testpypi'`，
    消除手动触发 tag ref 时同时发布 TestPyPI 与正式 PyPI 的路径；
  - CI/发布所有 `uv run` 统一使用 `--locked`；修正 PEP 517 后端约束表述：
    `uv build` 的隔离构建不读取 `uv.lock`，CI/发布改为
    `uv build --no-build-isolation`，实际复用 `uv sync --locked` 按锁文件哈希
    安装的 dev 组 `uv-build==0.13.14`；
  - release `build` 将 tag 祖先校验前移到依赖同步/测试之前，`SHA256SUMS`
    移到 wheel 冒烟之后、上传之前最后生成；Action 版本注释改为包含完整仓库名
    （如 `# pypa/gh-action-pypi-publish release/v1`）；
  - 测试补充运行时依赖上界、发布事件隔离、CI `--locked`/非隔离构建、同仓库
    多文件 SHA 一致性、步骤顺序与注释可追溯性断言；
  - 验证：`uv lock --check`、`uv sync --locked --python 3.14`（含 docs 组）、
    `uv run --locked pytest`（2269 passed, 5 skipped；总覆盖 99.64%，行 99.73%、
    分支 99.35%）、`ruff check .`、`ruff format --check .`、`mypy src`、
    `devtools/check-docstrings.py`、`devtools/check-version.py`、
    `tests/test_docs_links.py` + `tests/test_architecture.py` +
    `tests/test_supply_chain.py`、`mkdocs build --strict`、
    `pre-commit run --all-files` 全部通过；`uv build --no-build-isolation` +
    `check-wheel.py` + `check-sdist.py` + `uv run --locked twine check` 通过；
    workflow/dependabot YAML 语法与 40 位 SHA 格式校验通过。
  - 文档：同步 `docs/dev/release.md`、`docs/dev/development.md`、
    `docs/dev/design/pypi-distribution-design.md` 与
    `docs/dev/security-hardening.md`。

---

### SEC-05 [S1 / 高-中] 账本完整性、事件 schema 与 outbox 原子性

**来源**：审计 M-1、M-2
**问题摘要**：边车与段同目录可同时被替换；`verify_segments: false`/本地镜像/
`rebuild` 校验不足；账本事件字段类型/路径校验不足；outbox 非原子写，截断段会被
推送并移出 outbox；`verify-card` 仅依赖远端列表大小。

**修复提案**（先做信任边界决策：是否引入签名/哈希链，或明确共享账本写入者可信）
- [x] `LedgerEvent` 严格校验字段类型与范围：`size` 非负 `int`（排除 `bool`）、
  `name` 为规范相对 POSIX 路径且拒绝 `..`/绝对路径/NUL、`src`/`exif_time`/
  `taken_at`/`tz` 类型与长度校验、`rev` 上界与一致约束；
- [x] `storage/ledger_store.py:apply_events` / `apply_segment_file` 对非法事件
  不再导致 SQLite 绑定崩溃；非 strict 跳过时汇总可见告警/错误；
- [x] outbox 改为同目录临时文件 + fsync + `os.replace` 原子落盘；
  `flush_outbox` 推送前严格整段解析校验，截断/非法段保留并报错，不推送、不移出；
- [x] 普通 `pull` 校验失败/缺失边车时显式告警或失败；`_apply_local_mirror` 与
  `rebuild_from_mirror` 回放前校验已记录摘要/边车；严格模式忽略
  `verify_segments: false` 或明确拒绝该组合；
- [x] 评估账本段哈希链/签名/HMAC 方案（多主机共享时至少隔离每主机写入权限），
  将结论写入 `design/ledger-design.md`；
- [x] `verify-card` 文档明确被攻陷 NAS 不提供可信备份证明；可选增加内容抽样/
  全量哈希校验模式并明确代价。

**验收**
- [x] 新增损坏/恶意账本事件、截断 outbox、并发/崩溃模拟测试；
- [x] 测试确认坏段不会被静默消费、截断段不会覆盖/移动已有事件；
- [x] 更新 `design/ledger-design.md`、`design/verify-card-design.md` 与
  `docs/user/ledger-and-recovery.md`（中英，如用户可见行为变化）。

**实现记录（2026-12-19）**
- 提交：`da6da17` `fix(security): 加固账本事件校验、outbox 原子性与镜像完整性`
- 实现：
  - `core/events.py`：`LedgerEvent` 严格校验字段类型（排除 `bool` 整数）、范围
    （`size` 非负且 ≤`2^63-1`、`rev` 1..1_000_000、字符串长度/控制字符）、
    `name` 规范相对 POSIX 路径（拒绝绝对/`..`/空段/反斜杠/冒号/NUL/控制字符/
    代理项，组件 ≤255 字节、总长 ≤1024 字节）、`src`/`exif_time`/`taken_at`/
    `tz`/`kind`/`host`/`note` 类型与格式校验以及事件一致性（`forgotten` 禁止
    `name`、上传事件必填字段）；`from_dict` 不做隐式类型转换，兼容既有合法 v1
    事件；
  - `storage/ledger_store.py`：`apply_events` 写 SQLite 前重新校验事件，非法事件
    跳过并汇总 ERROR 告警、严格模式抛 `ValueError`，不再触发绑定崩溃；
    `apply_segment_file` 跳过非法行/非 UTF-8 段并记录逐行与汇总告警，严格模式
    失败；`rebuild_from_mirror` 清空前保存已记录摘要，逐段校验摘要与 `.sha256`
    边车，坏段不进入缓存（旧镜像无摘要/边车时告警后兼容回放并补记摘要）；
  - `ledger/client.py`：outbox 改为同目录独占临时文件 + `fsync` +
    `os.replace` + 尽力目录 fsync；`flush_outbox` 推送前严格整段解析
    （非空、结尾换行、逐行 schema 校验），截断/非法段保留并报错，不应用、不
    推送、不移出/覆盖远端段；普通 `pull` 边车缺失/非法/不一致时 ERROR +
    跳过汇总，不再静默；严格拉取始终校验边车（忽略 `verify_segments: false`
    并告警）；本地镜像回放前校验 SQLite 记录摘要与本地边车，`pull` 不一致时
    重新下载校验；写入/拉取维护本地 `.jsonl.sha256` 边车；`_push_file` 只允许
    写本机 `host_id` 目录；
  - `sync/card_verify.py` / `cli/commands/verify.py`：在线核验新增稳定警告
    `remote_content_not_hashed` 与中英文人类可读提示，明确未重新计算 NAS 内容
    哈希及被攻陷 NAS 可伪造账本与文件；未新增远端内容哈希模式（`audit --hash`
    成本与信任边界相同）；
  - 新增测试：`tests/core/test_events_strict.py`、
    `tests/storage/test_ledger_store_security.py`、
    `tests/ledger/test_ledger_integrity.py`，覆盖损坏/恶意事件、字段类型与路径、
    截断/非法 outbox、崩溃/替换失败模拟、不覆盖远端已有段、普通/严格拉取校验、
    `verify_segments=false` 严格模式、本地镜像/`rebuild` 摘要与边车校验、越界
    与本地写入失败路径；更新既有测试适配严格校验与边车要求。
- 设计决策：不引入账本哈希链/签名/HMAC（会破坏现有 v1 段兼容性与多主机写入
  设计，且同目录边车在拥有账本写权限的攻击者面前无法提供密码学证明）；采用
  “分段 `.sha256` + 本地记录摘要/边车 + 严格模式强制校验 + 每主机目录写入
  隔离”的最小方案，威胁边界与多主机 NAS ACL 建议写入
  `docs/dev/design/ledger-design.md` §4.5；`verify-card` 文档明确被攻陷 NAS
  不提供可信备份证明并修改 `docs/dev/design/verify-card-design.md`。
- 验证：`uv run pytest`（2427 passed、5 skipped；总行覆盖 99.74%、分支覆盖
  99.39%，`core/events.py`、`storage/ledger_store.py`、`ledger/client.py`、
  `sync/card_verify.py`、`cli/commands/verify.py` 均 100%）、`uv run ruff check .`、
  `uv run ruff format --check .`、`uv run mypy src`、
  `uv run python devtools/check-docstrings.py`、
  `uv run pytest tests/test_docs_links.py -q --no-cov`、
  `uv run mkdocs build --strict`、`pre-commit run --all-files`（含 pytest/coverage）
  全部通过；未访问真实 NAS/SD 卡或执行系统安装。
- 文档：同步 `docs/dev/design/ledger-design.md`（§4.3/§4.5/§5.2/§11.2/§12/§13/§14）、
  `docs/dev/design/verify-card-design.md`（§3.4/§7.2/§8.3/§9/§10.3/§15/§18）、
  `docs/user/configuration.md` / `configuration.en.md`、
  `docs/user/commands.md` / `commands.en.md`、
  `docs/user/ledger-and-recovery.md` / `ledger-and-recovery.en.md`。
- 审查修复（2026-12-19）：提交 `f3d7c2e`
  `fix(security): 修复 SEC-05 审查发现的换行、rev 上限与 outbox 校验`
  - 本地镜像段/边车与 `LocalBackend` 文本读写统一 `newline=""`，确保 Windows
    不把 LF 转成 CRLF；摘要校验接受原始字节/LF 规范化/CRLF 候选摘要，覆盖
    pull、严格拉取、`_verify_local_segment`、`rebuild_from_mirror` 与 CRLF
    回归测试；
  - `LedgerStore.next_rev` 在 `rev >= MAX_REV` 时抛出 `RevisionLimitError`；
    同步批次记录错误并跳过，`restore` / `ignore` 与 `import --from-nas` /
    `audit --adopt` 安全失败且不构造非法事件，补边界测试；
  - `flush_outbox` 在读取/应用前校验 outbox 主机目录与段路径/符号链接/常规
    文件，`append` 写入 outbox 与推送前复核序列化 JSONL；补并发写入与并发
    flush 测试；文档补充 SEC-01 前含冒号等旧 `name`/`src` 事件的兼容边界；
  - 验证：`uv run pytest`（2449 passed、5 skipped；总行覆盖 99.74%、分支覆盖
    99.39%，修改的核心模块 100%）、`ruff check` / `ruff format --check` /
    `mypy src` / `check-docstrings.py`、`tests/test_docs_links.py`、
    `mkdocs build --strict`、`pre-commit run --all-files` 全部通过。
- 复审修复（2026-12-19）：提交 `c3b1c18`
  `fix(security): 修复 SEC-05 复审的候选摘要与跨平台测试兼容`
  - `_verify_local_segment` 返回可接受候选摘要集合，`pull` 复用本地镜像时按
    候选集合匹配远端边车（不再直接比较原始摘要），补“CRLF 本地镜像 + LF
    远端边车复用成功”回归测试；
  - 账本/存储相关测试统一精确字节写入（`write_bytes`/`_write_exact`），避免
    Windows 默认文本模式写 CRLF 导致 LF 摘要断言失败；
  - `cmd_restore` 上限错误改为报告当前触发哈希；`ledger-design.md` §4.5 记录
    账本段/outbox 当前整段读入内存的边界，流式读取与行/段大小上限由 SEC-10
    跟进确认；
  - 验证：`uv run pytest`（2450 passed、5 skipped；总行覆盖 99.74%、分支覆盖
    99.39%，`core/events.py`、`storage/ledger_store.py`、`ledger/client.py`、
    `sync/batch.py`、`sync/import_nas.py`、`cli/commands/maintenance.py` 均
    100%）、`ruff check` / `ruff format --check` / `mypy src` /
    `check-docstrings.py`、`tests/test_docs_links.py`、`mkdocs build --strict`、
    `pre-commit run --all-files` 全部通过。

---

### SEC-06 [S1 / 中] 本地敏感文件权限、配置原子写、锁与临时文件

**来源**：审计 M-4、低危项 7/8/9
**问题摘要**：缓存照片、SQLite、journal、outbox、日志、配置通常按 umask 创建；
锁/临时文件存在符号链接与 TOCTOU；`config init --force` 先删后写；`LocalBackend`
与源文件读取存在符号链接跟随边界。

**修复提案**
- [x] 状态/缓存/日志/outbox 目录初始化强制 `0o700`（已有目录检查并修正/告警），
  文件使用 `os.open(..., O_CREAT|O_EXCL|O_NOFOLLOW, 0o600)` 或 `mkstemp` 后保留权限；
- [x] `app/logging.py` 日志 handler 使用自定义 `opener` 创建 0600 文件；`doctor`
  检查配置/状态/缓存目录权限与所有者；
- [x] `app/config.py` 配置保存改为同目录临时文件 + fsync + `os.replace`；`config
  init --force` 先写临时文件成功后再替换，不预先 unlink；
- [x] `platforms/locking.py` 使用 `O_NOFOLLOW`（及 `O_CLOEXEC`）+ `fstat` 校验
  普通文件/属主 + `fchmod(fd, 0o600)`，避免对路径二次解析；
- [x] 账本拉取临时文件、`LocalBackend.write_text_atomic`、缓存 `.part`、安装临时
  文件改用随机名/`mkstemp`/`O_EXCL`；清理前确认普通文件；
- [x] `LocalBackend(root=...)` 增加 `resolve().is_relative_to(root)` 约束，目录枚举
  使用 `lstat`/`scandir(follow_symlinks=False)` 跳过符号链接文件；
- [x] 源文件扫描后复制/哈希前使用 `O_NOFOLLOW` 打开并校验 `fstat` inode/size/
  mtime 与扫描记录一致；
- [x] journal/账本导出采用流式读取、行数/大小上限，导出使用 0600 + 原子替换。
  （本次已完成 `ledger export` 流式读取、0600 原子替换与符号链接防护；journal
  与单段/总行数、字节上限按 SEC-10 边界统一实现，见下）

**验收**
- [x] 测试在严格 umask（022/002）和多用户临时目录下验证新建文件/目录权限；
- [x] 测试符号链接预置场景（锁文件、配置、临时文件、缓存 `.part`）不会写穿
  目标文件；
- [x] 测试 `config init --force` 在保存失败时保留原配置。

**实现记录（2026-12-19）**
- 提交：`dc82cf2` `fix(security): 加固本地敏感文件权限、配置原子写与锁`
- 实现：新增 `core/fsutil.py` 统一私有目录/文件原语（目录默认 `0o700`，
  已存在宽松目录收紧并告警，拒绝符号链接/非目录/非当前用户属主；文件以
  `O_NOFOLLOW|O_CLOEXEC` 打开、校验普通文件并 `fchmod(0o600)`；随机临时文件
  `mkstemp` + `fsync` + `os.replace`；清理前确认普通文件；`os.walk` 不跟随
  符号链接只返回真实普通文件）。
  - 状态/缓存/日志/outbox/journal/镜像目录初始化强制 `0o700`，SQLite（含
    WAL/SHM 边车）、manifest、`host_id`、缓存照片、journal、outbox、日志、
    配置、锁文件为 `0o600`；日志 handler 使用自定义安全 `_open`，拒绝符号链接；
  - `Config` 保存改为同目录随机临时文件 + `fsync` + `os.replace`，`config init
    --force` 不预先 `unlink`，保存失败保留原配置；`config migrate` 备份同样
    `0o600` 原子写入；
  - `platforms/locking.py` 父目录收紧 `0o700`，锁文件 `O_NOFOLLOW`/`O_CLOEXEC`
    打开后 `fstat` 校验普通文件与属主，再对 fd `fchmod(0o600)`，移除路径二次
    `chmod`；
  - 账本拉取/镜像/边车/outbox 写入改用随机临时文件原子写，本地镜像与 outbox
    枚举跳过符号链接；`LocalBackend` 保持 `resolve().is_relative_to(root)`，
    枚举/哈希使用 `lstat`/不跟随符号链接遍历，`write_text_atomic` 改为 `0o600`
    随机临时文件原子替换，上传/下载/读取/哈希使用 `O_NOFOLLOW`，临时清理只删
    普通文件；
  - 扫描记录 `inode`/`device` 快照；`stage_photo`、`PhotoScanner.calculate_hashes`
    与 `card_verify._hash_photo` 复制/哈希前以 `O_NOFOLLOW` 打开并用 `fstat`
    校验 size/mtime/inode/device 及读取前后一致性；
  - `doctor` 增加配置/配置目录/状态/缓存权限、属主与符号链接告警（Windows
    跳过 POSIX 权限位检查）；`ledger export` 改为逐行流式读取、`0o600` 原子
    替换并跳过符号链接段；
  - **与 SEC-10 的边界**：`storage/journal.py` 的整文件读取与 `ledger export`
    的单段/总行数、字节上限仍按 SEC-10（媒体/网络不可信输入资源上限）统一
    实现；SEC-06 已覆盖导出权限、原子替换与符号链接防护，未在本项引入行数/
    大小阈值。
- 补充提交：`3e56c4b` `fix(security): 加固状态目录下日志初始化的状态根权限`
  （默认日志位于 `state.dir` 下时先将状态根目录收紧为 `0o700`，再创建日志目录
  与文件；补充权限测试）。
- 验证：`uv run pytest`（2548 passed, 5 skipped；行覆盖 99.81%、分支覆盖
  99.41%，新增/修改模块覆盖率 100%）、`uv run ruff check .`、`uv run ruff
  format --check .`、`uv run mypy src`、`uv run python devtools/check-docstrings.py`、
  `uv run pytest tests/test_docs_links.py -q --no-cov`、`uv run mkdocs build
  --strict`、`pre-commit run`（含 pytest/coverage）全部通过。
- 审查修复（2026-12-19）：提交 `8f32f0d`
  `fix(security): 修复 SEC-06 审查发现的直传与本地后端边界`
  - 直传源文件：`_source_unchanged` 改用 `O_NOFOLLOW` 打开 + `photo_stat_mismatch`；
    `UploadItem` 增加 inode/device 快照，`_local_file_changed` 用 `O_NOFOLLOW`
    复核；WebDAV 从已校验 fd 流式 PUT 并在请求后复核同一 fd 元数据；SFTP 传输
    前后以 `O_NOFOLLOW` 校验普通文件与快照，拒绝符号链接/传输期替换；
  - 本地后端：`_local_path` 逐段 `lstat` 拒绝中间/最终符号链接与非目录组件
    （含 `root=None`）；`.temp -> photos/database/ledger` 不再被清理、删除、
    上传或硬链接放置；清理/删除使用已校验目录 fd（`O_DIRECTORY|O_NOFOLLOW`），
    `place_no_overwrite` 使用目录 fd + `follow_symlinks=False` 并在放置后校验
    最终 inode/device；
  - 补充加固：`open_regular_file` 加 `O_NONBLOCK` 防止 FIFO 阻塞、拒绝父级
    符号链接并在私有文件场景校验属主；已有配置 0644 加载时告警并尽力收紧
    （只读挂载安全降级）；本地镜像/边车/段读取与只读 SQLite 统一 `O_NOFOLLOW`；
    `app/system.py` 原子写复用 `core.fsutil.atomic_writer`；`doctor` 对
    `--config config.yaml` 规范化路径并跳过 `.` 目录权限误报；补充日志滚动/
    `delay=True` 测试并同步 `roadmap.md` 进展为 SEC-05、SEC-06；
  - 验证：`uv run pytest`（2592 passed, 5 skipped；行覆盖 99.69%、分支覆盖
    99.29%）、`uv run ruff check .`、`uv run ruff format --check .`、
    `uv run mypy src`、`uv run python devtools/check-docstrings.py`、
    `uv run pytest tests/test_docs_links.py -q --no-cov`、`uv run mkdocs build
    --strict`、`pre-commit run`（含 pytest/coverage）全部通过。
- 复审修复（2026-12-19）：提交 `ccf4f8e`
  `fix(security): 修复 SEC-06 复审的跨平台符号链接与路径边界`
  - `core/fsutil.py`：无 `O_NOFOLLOW`（如 Windows）时先 `lstat` 拒绝最终
    符号链接，打开后以 `fstat` 复核 inode/device 身份防止检查后被替换；
    父级符号链接检查保留原始 `..` 组件（不做 `abspath` 词法折叠）并覆盖
    Windows；统一使用导入时 `Path` 实现避免运行期 `os.name` 替换问题；
  - `LocalBackend`：`root=None` 从首组件逐段校验相对/绝对路径（含相对
    `link/.temp` 重定向）；明确 `root` 自身为信任锚允许挂载/符号链接根；
    `upload` 仅在已成功打开目标后失败清理，源文件打开失败不删除既有目标；
    Windows 硬链接不传 `follow_symlinks=False`（仅 POSIX 分支传参）；
    `write_text_atomic` 文档与拒绝符号链接行为同步；
  - `connect_readonly` 复用 `open_regular_file` 校验并改用 `abspath` URI 减少
    `lstat -> resolve` TOCTOU；补充 Windows fallback、`..` 绕过、相对路径
    绕过、上传目标保留、只读 SQLite 父级符号链接、0755 cwd doctor、WebDAV
    毫秒级 mtime 等回归测试；
  - 验证：`uv run pytest`（2599 passed, 5 skipped；行覆盖 99.67%、分支覆盖
    99.29%）、`uv run ruff check .`、`uv run ruff format --check .`、
    `uv run mypy src`、`uv run python devtools/check-docstrings.py`、
    `uv run pytest tests/test_docs_links.py -q --no-cov`、`uv run mkdocs build
    --strict`、`pre-commit run`（含 pytest/coverage）全部通过。
- 三审修复（2026-12-19）：提交 `229a588`
  `fix(security): 支持符号链接根锚点并修正 Windows 测试标记`
  - `open_regular_file`/`_reject_symlink_parents` 增加 `trusted_root` 参数：
    跳过可信根自身及其祖先的符号链接检查，仍逐段拒绝根以下任何符号链接并
    校验词法与解析包含性；
  - `LocalBackend` 对根映射路径（`read_text`、`hash_files`、`sha256`、
    `upload`、`place_no_overwrite`、`download_file`、`sync_paths`）传入
    `trusted_root=self.root`，符号链接根下功能正常且根以下符号链接继续拒绝；
    补充符号链接根下 `read_text`/`upload`/`place_no_overwrite`/
    `write_text_atomic` 与 `trusted_root` 越界/根内符号链接测试；
  - `tests/core/test_fsutil.py` 的 Windows 父级符号链接测试标记
    `@posix_only` 并使用 `target_is_directory=True`，避免 Windows 上直接创建
    目录符号链接失败；
  - 验证：`uv run pytest`（2600 passed, 5 skipped；行覆盖 99.66%、分支覆盖
    99.27%）、`uv run ruff check .`、`uv run ruff format --check .`、
    `uv run mypy src`、`uv run python devtools/check-docstrings.py`、
    `uv run pytest tests/test_docs_links.py -q --no-cov`、`uv run mkdocs build
    --strict`、`pre-commit run`（含 pytest/coverage）全部通过。
- 文档：同步 `docs/dev/architecture.md`、`docs/dev/design/ledger-design.md`、
  `backend-architecture.md`、`upload-safety-design.md`、
  `fast-skip-design.md`、`card-detection-design.md` 与
  `docs/user/configuration.md` / `.en.md`、`docs/user/commands.md` / `.en.md`、
  `docs/user/ledger-and-recovery.md` / `.en.md`。

---

### SEC-07 [S1 / 中] SSH/WebDAV 校验、凭据处理与探测工具

**来源**：审计 M-3、M-8、低危项 5/6
**问题摘要**：SSH `strict_host_key_checking`/`batch_mode` 可被 `false`/`null` 静默
降级且文档称“始终开启”；`username`/`host` 未校验；WebDAV URL 错误信息可能回显
内嵌凭据，密码文件有 TOCTOU；`webdav_probe.py` 校验失败自动关闭 TLS 并发送密码。

**修复提案**（先做决策：保留还是移除关闭主机密钥校验配置）
- [x] `build_ssh_config` 使用 `_parse_bool`：非法/空值回退 `True` 并告警；
  `strict_host_key_checking: false`/`batch_mode: false` 在 `doctor` 与 `watch`
  预检强告警（或按决策直接拒绝）；
- [x] 校验 `host`、`username` 不以 `-` 开头、无空白/控制字符，必要时限制主机名/
  用户名格式；`ControlPath` 改用用户专属 `$XDG_RUNTIME_DIR` 0700 目录并包含 `%C`；
- [x] WebDAV `normalize_webdav_url` 错误信息脱敏，不输出含 userinfo 的原始 URL；
  密码文件使用 `os.open(O_RDONLY|O_NOFOLLOW)` + `fstat` 校验权限/属主后再读取；
- [x] `devtools/webdav_probe.py`：TLS 校验失败标 `FAIL` 并停止发送凭据；只有显式
  `--insecure` 才允许关闭证书校验；`http://` 需显式 `--allow-insecure-http` 或
  拒绝发送凭据；打印响应/证书字段前转义控制字符；密码文件用同一安全打开方式；
- [x] 同步修正 `docs/user/install-*.md`（中英）与 `design/ledger-design.md` 等
  关于 `StrictHostKeyChecking`/`BatchMode` 的措辞。

**验收**
- [x] 配置测试覆盖 `false`、`null`、字符串 `"false"`、非法值、`-` 开头字段；
- [x] 探测工具测试覆盖 TLS 失败不自动降级、HTTP 默认拒绝凭据、错误 URL 脱敏；
- [x] 文档链接检查与 mkdocs strict 构建通过。

**实现记录（2026-12-19）**
- 提交：`d537380` `fix(security): 加固 SSH/WebDAV 校验、凭据处理与探测工具`
- 设计决策：`strict_host_key_checking` / `batch_mode` 选择 fail-closed 直接拒绝
  显式 `false`（而非仅告警），与文档“始终严格校验主机密钥、不交互提示”的承诺
  保持一致；YAML `null`、字符串 `"false"` 与其他非布尔/非法值经 `_parse_bool`
  回退 `true` 并记录告警；`Config` 仍可加载旧配置，由 `build_ssh_config`、
  `doctor` 与 `watch` 预检明确报错。`ControlPath` 采用
  `$XDG_RUNTIME_DIR/nas-photosync/ssh-%C`（0700），缺失/不可用时回退到临时目录
  下按 UID 隔离的 `nas-photosync-<uid>/ssh-%C`（0700），全部失败则报错。
- 实现：`build_ssh_config` 使用 `_parse_bool` 并拒绝显式 `false`、校验 port 为
  整数；`SSHConfig` 校验主机/用户名不以 `-` 开头、无空白/控制字符/代理项与
  分隔符（`/\@`，用户名另含 `:`）；ControlPath 目录通过 `ensure_private_dir`
  校验属主/符号链接/权限；`doctor` 新增 `sftp_config` 检查，`watch` 预检复用同一
  配置校验；`normalize_webdav_url` 所有解析/校验错误使用固定脱敏文案，不回显
  原始 URL、userinfo 或底层异常文本；
  `load_password_file` 复用 `open_regular_file`（`O_NOFOLLOW` + 打开后 `fstat`）
  校验普通文件、POSIX 属主与权限后再读取，拒绝符号链接与符号链接父目录；
  `devtools/webdav_probe.py` TLS 校验失败标记 `FAIL` 并停止全部后续 HTTP 请求，
  仅显式 `--insecure` 可跳过校验；HTTP 默认拒绝发送凭据并新增
  `--allow-insecure-http` 显式开关；URL 展示/错误与服务端响应/证书字段输出前
  转义控制字符；密码文件采用同样的安全打开与属主/权限校验。
- 测试：新增 `tests/app/test_ssh_config_security.py` 覆盖 `false`、`null`、字符串
  `"false"`、非法值、`-` 开头 host/username、空白/控制字符及 `doctor`/`watch`
  预检；`tests/target/test_remote.py` 覆盖 ControlPath XDG/UID 回退、0700 权限与
  全部失败报错；`tests/target/test_webdav.py` 覆盖密码文件符号链接/父级符号链接/
  属主/权限/读取错误与 URL 错误脱敏；`tests/integration/test_webdav_probe.py`
  覆盖 TLS 失败不降级且零请求、HTTP 默认拒绝与显式允许、`--insecure`、错误 URL
  脱敏、密码文件符号链接与控制字符转义。
- 验证：`uv run pytest`（2692 passed, 5 skipped；行覆盖 99.66%、分支覆盖
  99.27%，新增/修改模块 `target/sftp.py`、`target/webdav.py`、`app/runtime.py`
  行/分支覆盖率 100%）、`uv run ruff check .`、`uv run ruff format --check .`、
  `uv run mypy src`、`uv run python devtools/check-docstrings.py`、
  `uv run pytest tests/test_docs_links.py -q --no-cov`、
  `uv run mkdocs build --strict`、`pre-commit run --all-files`（含 pytest/coverage）
  全部通过；未访问真实 NAS/SD 卡或执行系统安装。
- 文档：同步 `docs/user/install-nas.md` / `.en.md`、`install-windows.md` /
  `.en.md`、`configuration.md` / `.en.md`、`troubleshooting.md` / `.en.md`、
  `docs/dev/design/backend-architecture.md`、`webdav-backend-design.md`、
  `ledger-design.md`、`docs/dev/development.md` 与 `devtools/README.md`。
- 审查修复（2026-12-19）：提交 `005a1a9`
  `fix(security): 修复 SEC-07 审查发现的 URL 脱敏与边界问题`
  - `normalize_webdav_url` 与 `webdav_probe._parse_url` 的解析/端口异常改为固定
    脱敏文案并使用 `from None` 避免异常链暴露凭据，覆盖漏写 `@`
    （`https://user:topsecret`）、畸形端口（`https://user:pass@host:bad:pass`）
    等用例；URL 测试同时断言不包含底层 `Port could not...` 文本与异常原因；
  - WebDAV 密码文件打开错误同时识别 `errno.ELOOP`、`symlink` 与 `symbolic link`
    并映射为固定文案 `password file must not be a symlink`；测试改为断言固定
    文案并补充 ELOOP 模拟用例，避免 `tmp_path` 含测试名造成假阳性；探测脚本
    密码文件打开增加 `O_NONBLOCK`（与 `fsutil` 一致）并补 FIFO 非阻塞拒绝测试；
  - `build_ssh_config` 严格校验 `port` 为 1–65535 的非 `bool` 整数（拒绝字符串、
    浮点、越界与空值）；`SSHConfig` 直接构造也拒绝非 `True` 的
    `strict_host_key_checking` / `batch_mode`，命令始终输出
    `StrictHostKeyChecking=yes` 与 `BatchMode=yes`；补端口与直接构造回归测试；
  - 验证：`uv run pytest`（2713 passed, 5 skipped；行覆盖 99.66%、分支覆盖
    99.27%，`target/sftp.py`、`target/webdav.py`、`app/runtime.py` 行/分支覆盖率
    100%）、`uv run ruff check .`、`uv run ruff format --check .`、
    `uv run mypy src`、`uv run python devtools/check-docstrings.py`、
    `uv run pytest tests/test_docs_links.py tests/test_docs_site.py -q --no-cov`、
    `uv run mkdocs build --strict`、`uv run pre-commit run --all-files`（含
    pytest/coverage）全部通过；
  - 文档：同步 `docs/dev/design/backend-architecture.md`、
    `webdav-backend-design.md`、`ledger-design.md` 与 `docs/user/configuration.md`
    / `.en.md` 的 URL 固定脱敏文案、符号链接错误映射、端口与直接构造校验说明。

---

### SEC-08 [S1 / 中] 外部命令、挂载与脚本参数加固

**来源**：审计 M-6、M-7、低危项 1/2/3/4
**问题摘要**：`LocalBackend.run_shell(shell=True)`；`sudo mount/umount` 缺 `--`
且未验证卸载目标；自动挂载点权限过宽；SFTP 远程命令/通知/声音缺 `--`；
`export-image.sh` trap 注入与可预测临时文件；systemd 模板渲染转义不足。

**修复提案**
- [x] 移除 `LocalBackend.run_shell(shell=True)`，本地 `exiftool` 导入改为 argv 列表
  调用并加 `--`，校验 `photo_root` 为绝对路径、非 `-` 开头、无 NUL；
- [x] `source/detector.py` 的 `mount`/`umount` 参数前加 `--`，校验挂载点为绝对路径、
  非 `-` 开头且来自候选设备；删除或加固未使用的 `mount_sd_card`；
- [x] `platforms/mounting.py` 按运行用户设置 `uid/gid/umask=077`（或
  `fmask/dmask`）；审查后采用“挂载根 root/helper 所有 `0711`（仅可遍历）+
  挂载点 helper 所有 `0700` + fd/inode 复核”替代原挂载根 `0700` 设想；评估
  私有 mount namespace 的可行性；
- [x] 远程 shell 命令统一强制绝对 POSIX 路径并加 `--`（`mkdir -p --`、`find --`、
  `rm -f --` 等，注意目标 NAS shell 兼容性）；
- [x] `notify-send`/`gdbus` 与音频播放器参数前加 `--`，音频路径使用绝对路径；
- [x] `scripts/export-image.sh` 改用 `mktemp` + 固定 cleanup 函数，不再把变量拼入
  `trap` 字符串；`docker`/`mkdir`/`mv` 操作数加 `--`；
- [x] `app/system.py` 与 `scripts/_install-common.sh` 模板渲染拒绝换行/NUL/控制
  字符，正确转义 `%`（`%%`）与路径，临时文件用 `mkstemp`/`O_EXCL`。

**验收**
- [x] 单元测试覆盖 `-` 开头路径、含 `&`/引号的 `--mount-point`、`--` 参数断言、
  模板特殊字符拒绝/转义；
- [x] shellcheck 与 `tests/integration/test_scripts.py` 通过；
- [x] 更新相关设计文档与用户安装/配置说明（如挂载权限行为变化）。

**实现记录（2026-12-19）**
- 提交：`651ed78` `fix(security): 加固外部命令、挂载与脚本参数`
- 实现：
  - 移除 `LocalBackend.run_shell` 的 `shell=True` 边界；`RemoteBackend` 改用
    `run_exiftool(photo_root, timeout)`，`LocalBackend` 以 argv 列表调用本机
    `exiftool`（`shell=False`、路径前 `--`），SSH 后端在远端命令中使用 `--`
    并通过 `--` 结束选项解析，WebDAV 明确拒绝；`sync/import_nas.py` 在导入与
    采纳入口校验 `photo_root` 为非空绝对路径、非 `-` 开头且不含控制字符/NUL；
  - `source/detector.py` 的 `mount`/`umount`/`findmnt` 操作数前加 `--`，校验
    挂载点为绝对路径、非 `-` 开头且无控制字符，卸载前必须由 `findmnt` 确认
    `/dev/...` 单行块设备来源，否则不回退 `sudo umount`；加固未使用的
    `mount_sd_card`（校验设备与挂载点、`mount --`）；
  - `platforms/mounting.py` 将 `/run/nas-photosync/mnt` 保持 root/helper 所有
    `0711`（仅可遍历），挂载点收紧为 helper 所有 `0700`（拒绝符号链接/非目录
    并安全失败），挂载选项追加 `uid=<uid>,gid=<gid>,umask=077`，`mount`/`umount`
    使用 `--`；drop-in
    传入 `@RUN_USER@ @RUN_GROUP@`，helper 解析用户名/组名（或数字 ID），
    手工兼容入口依次使用 `SUDO_UID/GID` 与有效 UID/GID；升级重装会迁移
    SEC-03 旧 helper drop-in（缺少运行用户/组）；检查并记录私有 mount
    namespace 可行性（helper 内单独 unshare 无法共享给同步进程，服务级
    `PrivateMounts=` 留作后续实机验证项）；
  - `target/sftp.py` 所有远程 shell 命令强制绝对规范 POSIX 路径并使用 `--`
    （`mkdir -p --`、`find --`、`cat --`、`mv -f --`、`rm -f --`、
    `sha256sum -z --`、`stat -c %s --`、`sync -f --` 等），`run_sync`/
    `remove_temp_chunk` 解析并重新引用已引用路径后校验；`platforms/notify.py`
    的 `notify-send`/`gdbus` 与 `platforms/sound.py` 的
    `pw-play`/`paplay`/`aplay` 参数前加 `--`，音频路径使用绝对路径；
  - `scripts/export-image.sh` 使用固定 `cleanup` 函数与 `mktemp` 随机
    `.part.XXXXXX` 临时文件，不再把变量拼入 `trap` 字符串，`docker`/
    `mkdir`/`mv`/`dirname`/`du`/`basename` 操作数使用 `--`；
  - `app/system.py` 与 `scripts/_install-common.sh` 的模板渲染拒绝控制字符、
    将 `%` 转义为 `%%` 并使用 `mkstemp`/`mktemp` 随机临时文件（SEC-03 已建立，
    本次补充 automount drop-in 用户/组特殊字符测试与旧 helper drop-in 迁移）。
- 测试：新增/扩展 `tests/source/test_detector.py`、`tests/platforms/test_mounting.py`、
  `tests/app/test_system.py`、`tests/integration/test_scripts.py`、
  `tests/target/test_remote.py`、`tests/target/test_remote_ssh.py`、
  `tests/sync/test_import_nas.py`、`tests/platforms/test_notify.py`、
  `tests/platforms/test_sound.py` 与 `tests/integration/test_docker_assets.py`，
  覆盖 `-` 开头/相对/控制字符路径、含 `&`/引号的挂载点、所有命令的 `--`
  参数、挂载根 `0711`/挂载点 `0700`/属主/uid/gid/umask 与 fd/inode 复核、
  旧 drop-in 迁移、本地 argv
  `exiftool`、通知/音频绝对路径、导出脚本 trap 注入/符号链接/失败清理与模板
  特殊字符转义。
- 验证：`uv run pytest`（2834 passed、5 skipped；行覆盖 99.64%、分支覆盖
  99.27%，`devtools/check-coverage.py` 通过）、`uv run ruff check .`、
  `uv run ruff format --check .`、`uv run mypy src`、
  `uv run python devtools/check-docstrings.py`、`shellcheck -S warning
  scripts/*.sh scripts/i18n/*.sh`、`uv run pytest tests/test_docs_links.py -q --no-cov`、
  `uv run mkdocs build --strict`、`pre-commit run --all-files` 通过；未执行真实
  挂载、系统安装或 NAS/SD 卡操作。
- 文档：同步 `docs/dev/design/card-detection-design.md`（§6.7/§18.6.5/§18.7/§18.8）、
  `backend-architecture.md`、`upload-safety-design.md`、`ledger-design.md`、
  `webdav-backend-design.md`、`audio-notification-design.md`、`architecture.md`、
  `development.md` 与用户文档 `install-linux-headless.md/.en.md`、
  `install-linux-desktop.md/.en.md`、`commands.md/.en.md`、
  `configuration.md/.en.md`、`ledger-and-recovery.md/.en.md`。
- 决策/风险：本地 `exiftool` 与远程 shell 路径统一按绝对路径校验（POSIX
  `/...` 或宿主绝对路径），相对 `photos_root` 的配置会被拒绝；挂载根目录归
  root/helper 所有且仅可遍历（`0711`），挂载点归 helper 所有 `0700`，卡内
  文件通过 `uid/gid/umask=077` 授权运行用户，避免运行用户替换挂载点；helper
  拒绝符号链接/非目录并在权限收紧失败时安全失败；未启用服务级
  `PrivateMounts`，结论写入设计文档，后续如需更强隔离需在无头实机验证挂载
  命名空间共享与诊断行为；未执行真实挂载/卸载或系统安装验证。
- 审查修复（2026-12-19）：提交 `a4ae1be`
  `fix(security): 修复 SEC-08 审查发现的挂载竞态与卸载校验`
  - `platforms/mounting.py` 移除基于路径的 `lstat` + `chown`/`chmod`：
    挂载根保持 root/helper 所有 `0711`，挂载点在已打开的挂载根 fd 下创建/打开，
    全部通过 `O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC` fd 的 `fstat`/`fchown`/`fchmod`
    收紧，并在 `mount` 前复核挂载根路径、挂载点目录项与持有序 fd 的
    dev/inode 一致；任一处被替换为符号链接或 inode 变化时在启动 `mount` 前
    安全失败，关闭全部目录 fd；Windows 测试分支保留路径校验回退；
  - `source/detector.py` 的 `_find_mount_source` 改用
    `findmnt --mountpoint <mount_point>` 精确匹配挂载点并核对输出 `TARGET`
    真实路径等于输入挂载点，再通过 `lsblk --json --nodeps` 校验设备属于
    USB/mmc、可移动或热插拔候选卷；子目录（如 `/home/user/subdir`）与非候选
    系统盘设备均拒绝，且不会调用 `udisksctl`/`sudo umount`；卸载候选校验不
    复用 helper 的 `udevadm` `ID_DRIVE_FLASH_SD=1` 回退（差异已记录在
    `card-detection-design.md`，仅暴露该属性的 PCIe 读卡器 fail-closed 拒绝
    自动卸载）；
  - 回归测试补充挂载点预置符号链接、准备后替换竞态、fd 路径属性操作断言、
    挂载根 `0711`/挂载点 `0700`、`findmnt --mountpoint` 子目录/目标不一致、
    非候选设备（sata/nvme）与异常 `lsblk` 输出拒绝；文档同步挂载根
    `0711` 与卸载候选设备校验说明；
  - 验证：`uv run pytest`（2869 passed、5 skipped；行覆盖 99.65%、分支覆盖
    99.27%，`devtools/check-coverage.py` 通过）、`uv run ruff check .`、
    `uv run ruff format --check .`、`uv run mypy src`、
    `uv run python devtools/check-docstrings.py`、`shellcheck -S warning
    scripts/*.sh scripts/i18n/*.sh`、`uv run python devtools/check-windows-compat.py`、
    `uv run pytest tests/test_docs_links.py -q --no-cov`、
    `uv run mkdocs build --strict`、`pre-commit run --all-files` 通过。

---

### SEC-09 [S1 / 中] Docker 工作流权限、构建上下文与镜像固定

**来源**：审计 M-9、低危项 14
**问题摘要**：`docker.yml` 顶层 `packages: write` 被 PR smoke 继承；`docker run`
未隔离网络/能力；`.dockerignore` 漏排除本地笔记与敏感文件；基础镜像/apt 未固定；
使用 `--frozen`。

**修复提案**
- [x] `docker.yml` 顶层只保留 `contents: read`，在 `publish` job 单独声明
  `packages: write`；PR smoke 拆分为无凭据、最小权限 job；
- [x] `smoke` 的 `docker run` 增加 `--network none --cap-drop ALL --read-only
  --security-opt no-new-privileges` 等隔离（按镜像检查需求确认可写临时目录）；
- [x] 补齐 `.dockerignore`（`.local-notes/`、`.env*`、`.vscode/`、`.idea/`、
  `config/`、`*.db*`、`*.sqlite*`、`__pycache__/`、`*.pyc`、`*.pem`、`*.key`、
  `*.log` 等），并与 `.gitignore` 对齐审查；
- [x] 固定基础镜像 digest（通过构建参数便于集中升级），评估 apt 版本固定或可信
  snapshot；
- [x] `Dockerfile` 改用 `uv sync --locked --no-dev --no-editable`；
- [x] 评估 Compose 增加 `read_only: true`、`cap_drop: ["ALL"]` 等运行期加固。

**验收**
- [x] workflow YAML/shellcheck/动作固定 SHA 审核通过；
- [x] `check-docker-image.py` 与镜像冒烟测试通过；
- [x] 更新 `design/docker-deployment-design.md`、`docs/dev/release.md` 与用户
  Docker 文档（如行为变化）。

**实现记录（2026-12-19）**
- 提交：`695f79f` `fix(security): 加固 Docker 工作流权限与镜像固定`
- 实现：
  - `.github/workflows/docker.yml` 顶层权限收紧为仅 `contents: read`；`smoke`
    显式 `contents: read`、不登录任何 registry/不使用 secrets，checkout 设置
    `persist-credentials: false`；`packages: write` 只授予 `publish` job（同样不保留
    checkout 凭据）；
  - `devtools/check-docker-image.py` 所有镜像检查统一使用 `docker run --rm
    --network none --cap-drop ALL --read-only --security-opt
    no-new-privileges:true --tmpfs /tmp:rw,nosuid,nodev,noexec,size=64m,mode=1777`，
    仅开放临时目录；
  - `.dockerignore` 与 `.gitignore` 对齐补齐 `.local-notes/`、`.env*`、`.vscode/`、
    `.idea/`、`config/`、`*.db*`、`*.sqlite*`、`__pycache__/`、`*.pyc`、`*.pem`、
    `*.key`、`*.log` 等敏感/开发产物，并排除 `devtools`、`.github`、`docker` 等
    构建上下文不需要的内容；
  - `Dockerfile` 基础镜像固定为
    `python:3.14-slim@sha256:f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76`
    与 `ghcr.io/astral-sh/uv:0.13.14@sha256:c27ad011934a5ce853963fef628d402706dac38f6621bf9ccdae416e8fb225e8`
    （2026-12-19 通过 `docker buildx imagetools inspect` 核实上游多架构 index
    digest），保留全局 ARG 覆盖但要求同时保留 digest；`uv sync --locked --no-dev
    --no-editable`（默认/WebDAV 分支）；`/app` 保持 root 所有不可写；apt 不精确
    锁 Debian 版本（评估理由见设计文档）；
  - `docker/compose.example.yaml` 增加 `read_only: true`、`cap_drop: ["ALL"]`、
    `/tmp` tmpfs 与已有 `no-new-privileges:true`，文档说明 `/tmp` 大小及 WebDAV
    大文件调整；
  - 测试扩展 `tests/integration/test_docker_assets.py` 覆盖基础镜像 digest/
    `--locked`/`/app` 属主、`.dockerignore` 与 `.gitignore` 对齐、workflow 权限
    拆分、compose 运行期加固与隔离 `docker run` 参数。
- 验证：`uv run pytest`（2872 passed、5 skipped；总覆盖 99.56%，行 99.65%、
  分支 99.27%，`devtools/check-coverage.py` 通过）、`uv run ruff check .`、
  `uv run ruff format --check .`、`uv run mypy src`、
  `uv run python devtools/check-docstrings.py`、
  `devtools/check-windows-compat.py`、
  `shellcheck -S warning scripts/*.sh scripts/i18n/*.sh`、
  `tests/test_docs_links.py`、`mkdocs build --strict`、
  `docker compose -f docker/compose.example.yaml config --quiet`、
  `pre-commit run --all-files` 全部通过；本机 Docker 实际构建默认与
  `WITH_WEBDAV=1` 镜像（固定 digest、`uv sync --locked`）并通过隔离模式
  `check-docker-image.py` 两个变体；只读 + `cap_drop ALL` + `/tmp` tmpfs +
  `no-new-privileges` 容器内 `doctor --offline --json` 返回 `ok`（退出码 0），
  `/app` 为 root:root 755 不可写，默认镜像无 `httpx`、WebDAV 镜像 `httpx 0.29.0`。
- 文档：同步 `docs/dev/design/docker-deployment-design.md`（§2/§3.1/§4/§6/§9/§10）、
  `docs/dev/release.md`（§1.4/§2/§3）、`docs/dev/development.md`、
  `docs/dev/test-plans/nas-docker-test-plan.md`（D-05c）、`devtools/README.md`
  与用户文档 `docs/user/install-nas-docker.md` / `.en.md`，以及
  `docs/dev/security-hardening.md`、`docs/dev/roadmap.md` §4.4。
- 决策/风险：基础镜像 digest 为 2026-12-19 核实的上游多架构 index digest，升级需
  同步更新 Dockerfile 与测试，镜像站覆盖时保留 digest；apt 选择不精确固定 Debian
  版本（仓库不保留旧版本，安全更新随签名仓库分发，基础镜像已由 digest 固定），
  未引入 Debian snapshot；Compose 运行期加固已在本项实现，预发布 `latest` 语义与
  SBOM 仍由 SEC-14 跟进；开发机 Docker 29 的 BuildKit 在本机代理下拉取 digest
  元数据超时，实际镜像构建使用 `DOCKER_BUILDKIT=0` + daemon 代理完成，未触发线上
  GitHub Actions，也未在真实 NAS 上复跑只读 Compose 长跑。

---

### SEC-10 [S1 / 中] 媒体/网络不可信输入资源上限

**来源**：审计 M-10、低危项 9
**问题摘要**：EXIF 读取整文件无上限；HEIF 可遍历大量 Exif item 放大读取；WebDAV
XML/账本段/下载无大小上限；journal 全量读入内存。备注：SEC-05 已记录账本段/
outbox 当前整段读入内存边界，其流式读取与行/段大小上限由本项一并跟进确认。

**修复提案**
- [x] `media/exif.py` 所有 EXIF 路径统一读取固定上限文件头到 `BytesIO`，显式
  `extract_thumbnail=False`，并捕获解析异常；
- [x] `media/heif.py` 限制检查的 Exif item 数量（如 1–4 个）与累计读取字节预算，
  校验 `iloc` extent 边界/重叠，尽早停止；
- [x] WebDAV 响应设置最大字节数/条目数/深度上限（PROPFIND XML、账本段 `read_text`、
  下载临时文件硬上限）；必要时评估 `defusedxml` 但新增依赖前先说明理由；
- [x] `storage/journal.py` 与 `ledger export` 改用流式逐行读取并设置行数/文件大小
  限制；
- [x] `sync/remote_scan.py` 对下载大小设置硬上限（不仅依赖服务端自报大小）。

**验收**
- [x] 新增畸形/超大 EXIF、HEIF 多 item、超大 XML/账本段/下载、巨大 journal 测试
  （用小型阈值注入，不生成真实大文件）；
- [x] 测试确认在预算耗尽时安全失败/跳过并记录英文日志；
- [x] 更新 `design/media-support.md`、`design/webdav-backend-design.md` 中的边界
  说明。

**实现记录（2026-12-19）**
- 提交：`177de23` `fix(security): 限制媒体与网络不可信输入资源消耗`
- 实现：
  - `media/exif.py` 三个读取路径统一经 `_read_exif_tags` 只读取前
    `MAX_EXIF_BYTES`（2 MiB）到 `io.BytesIO`，显式 `details=False`、
    `extract_thumbnail=False`，捕获打开/解析异常并降级为 `None`/空元组；
  - `media/heif.py` 最多检查 `MAX_EXIF_ITEMS_TO_INSPECT`（4）个 Exif item，
    `iinf`/`iloc` 条目上限 10000，单 item 4 MiB、累计读取预算 8 MiB；`iloc`
    只接受单 extent 与 construction 0/1，校验文件/`idat` 负载边界并拒绝重叠
    extent，预算耗尽或重叠时提前停止并记录英文 debug 日志；
  - `target/webdav.py` PROPFIND 改为流式有界读取（Content-Length 提前拒绝 +
    累计实际字节 2 MiB），XML 解析前拒绝 DTD/`<!ENTITY`，并校验字节上限、
    嵌套深度 64、元素数 100000、单响应条目 10000；经显式栈迭代避免递归；
    `list_files` 增加目录深度 64 与总条目 100000 上限；`read_text` 流式读取
    上限（审查后统一为 16 MiB、`.sha256` 边车 4 KiB）；`iter_content`/
    `download_file` 对实际读取字节施加 32 GiB 硬上限并支持调用方更小
    `max_bytes`；超限均记录英文 ERROR 并抛出 `TargetUnavailableError`。
    **defusedxml 评估**：标准库 `ElementTree` 不解析外部实体，显式拒绝
    DTD/实体声明并叠加字节/深度/元素/条目上限已能防御实体/深度/条目放大，
    避免新增运行时依赖，因此本次不引入 `defusedxml`；
  - `storage/journal.py` 改为流式逐行读取并限制文件 16 MiB、100000 行，超限
    跳过/停止并记录英文告警；`cli/commands/ledger.py` 的 `ledger export`
    流式逐行读取并限制单段 16 MiB、总量 64 MiB、行数 1,000,000、单行 1 MiB，
    超限返回退出码 1、清理临时输出并保留原目标文件；同时按 SEC-05 记录的边界
    补齐 `storage/ledger_store.py`、`ledger/client.py` 对本地账本段/outbox 的
    读取前大小、行数与单行上限（超限严格模式失败、非严格/outbox 保留并告警）；
  - `sync/remote_scan.py` 增加单文件 32 GiB 实际下载硬上限：支持的后端传递
    `max_bytes` 提前失败，不支持的后端在下载后按本地临时文件实际大小与哈希
    读取预算二次拒绝，不依赖服务端自报 `RemoteFile.size`；`LocalBackend`、
    `SSHBackend`、`WebDAVBackend` 的 `download_file` 均支持 `max_bytes` 并按
    上限校验/清理部分文件；
  - 所有阈值均为模块级常量，测试以小型阈值注入；日志为英文，不生成真实大文件。
- 验证：`uv run pytest`（2906 collected，2901 passed、5 skipped；总行覆盖率
  99.69%、分支覆盖率 99.35%，`devtools/check-coverage.py` 通过；
  `media/exif.py`、`storage/journal.py`、`ledger/client.py`、
  `sync/remote_scan.py`、`target/contracts.py`、`target/webdav.py`、
  `target/sftp.py` 均 100%，其余修改模块新增上限逻辑均被覆盖）、
  `uv run ruff check .`、`uv run ruff format --check .`、`uv run mypy src`、
  `uv run python devtools/check-docstrings.py`、
  `uv run python devtools/check-windows-compat.py`、
  `uv run pytest tests/test_docs_links.py tests/test_docs_site.py -q --no-cov`、
  `uv run mkdocs build --strict`、`pre-commit run`（含 pytest/coverage）全部通过。
- 文档：同步 `docs/dev/design/media-support.md`、`webdav-backend-design.md`、
  `ledger-design.md` 与 `docs/user/commands.md` / `commands.en.md`，并更新
  `docs/dev/security-hardening.md` 与 `docs/dev/roadmap.md` §4.4。
- 决策/风险：WebDAV 与远端扫描默认单文件硬上限为 32 GiB，超过上限安全失败而
  非截断（SFTP/local 仍可用；如需更大文件需调整常量）；XML 采用标准库安全解析
  加 DTD/实体拒绝与大小/深度/元素/条目限制，未引入 `defusedxml`；本次未执行
  真实 NAS/SD 卡大文件或恶意样本实测。
- 审查修复（2026-12-19）：提交 `1bc1b51`
  `fix(security): 修复 SEC-10 审查发现的响应与读取边界`
  - WebDAV 非流式请求（MKCOL/PUT/MOVE/DELETE/HEAD 等）默认也走
    `_request_bounded` 流式有界读取（默认 64 KiB），不再使用
    `httpx.request()` 全量读入/自动解压；客户端发送 `Accept-Encoding: identity`、
    拒绝非 identity `Content-Encoding` 并优先用 `iter_raw()` 按原始字节计数；
  - `_parse_dav_xml` 在 DTD/ENTITY 检测前校验编码：拒绝 UTF-8/UTF-16/UTF-32
    BOM、NUL 字节与非 UTF-8 编码声明，仅接受 UTF-8（可带 `utf-8` 声明），
    防止 UTF-16 等换编码绕过检测后由解析器展开内部实体；
  - 所有后端 `read_text` 按统一 16 MiB 账本段上限限流（WebDAV/SFTP/Local
    对齐 WebDAV 原 4 MiB 与账本 16 MiB 的不一致；`.sha256` 边车使用 4 KiB
    更小上限），`LedgerClient` 在校验/哈希/写盘前再按段 16 MiB、边车 4 KiB
    校验远端结果；`LedgerStore._read_mirror_sidecar` 读取前以 `fstat` 限制
    边车 4 KiB；
  - SFTP `read_text` 与带 `max_bytes` 的 `download_file` 改为有界流式
    `ssh cat`：逐块累计实际字节并在写入本地文件前超限终止子进程、看门狗
    超时终止、后台有界排空 stderr；保留落盘后本地大小兜底与部分文件清理，
    使“支持的后端提前失败”对 WebDAV/SFTP/Local 均成立；
  - 顺带修复 `media/exif.py` 读取与标签后处理全部包在异常处理内、
    `ledger/client.py` 的 `host_id` 文件加 1 KiB 读取上限；
  - 验证：`uv run pytest`（2923 collected，2918 passed、5 skipped；总行覆盖率
    99.66%、分支覆盖率 99.23%，`devtools/check-coverage.py` 通过）、
    `uv run ruff check .`、`uv run ruff format --check .`、`uv run mypy src`、
    `uv run python devtools/check-docstrings.py`、
    `uv run python devtools/check-windows-compat.py`、
    `tests/test_docs_links.py` + `tests/test_docs_site.py`、
    `uv run mkdocs build --strict`、`pre-commit run`（含 pytest/coverage）全部通过；
  - 文档：同步 `docs/dev/design/webdav-backend-design.md` 与
    `ledger-design.md` 的上限/编码/读取边界说明。
- 复审修复（2026-12-19）：提交 `008db58`
  `fix(security): 修复 SEC-10 复审发现的 GET 编码与 HEAD 边界`
  - `WebDAVClient.iter_content()`（覆盖 `read_text`、`download_file`、
    `sha256` 哈希等所有 GET 流）同样先校验 `_response_encoding` 并拒绝非
    `identity` 的 `Content-Encoding`，改用 `iter_raw()`（兼容测试桩回退
    `iter_bytes`）按原始字节计数，杜绝服务端忽略 `Accept-Encoding: identity`
    时自动解压膨胀；
  - `_request_bounded` 对 `HEAD` 请求忽略响应体与 `Content-Length` 大小限制
    且不读取 body，避免大文件 HEAD 的 `Content-Length` 被误当响应体超限导致
    `remote_size()`、上传校验与 `exists()` 的 PROPFIND 405/501 HEAD 回退失败；
  - 新增 GET+gzip 拒绝/原始流优先、超过 64 KiB 文件的 HEAD/`remote_size`/
    `exists` 回退与 fake server `Content-Encoding` 注入回归测试，并补充设计
    文档中 XML 仅 UTF-8 的兼容性与 HEAD 语义说明；
  - 验证：`uv run pytest`（2926 collected，2921 passed、5 skipped；总行覆盖率
    99.66%、分支覆盖率 99.24%，`devtools/check-coverage.py` 通过）、
    `ruff check` / `ruff format --check` / `mypy src` / `check-docstrings.py` /
    `check-windows-compat.py`、`tests/test_docs_links.py`、`mkdocs build --strict`、
    `pre-commit run`（含 pytest/coverage）全部通过。

---

### SEC-11 [S1 / 中] 文件名跨平台清洗与终端/日志控制字符转义

**来源**：审计 M-5、低危项 1/5
**问题摘要**：原始文件名直接进入路径与日志/终端输出；控制字符可伪造日志或终端
输出，Windows/NTFS 存在 ADS/保留名/尾随字符问题。

**修复提案**
- [x] 与 SEC-01 共用统一文件名清洗函数：拒绝/替换控制字符、路径分隔符、ADS
  冒号，处理保留设备名、尾随空格/点、按字节长度截断并保留扩展名；
- [x] 人类可读输出（`preview`、`verify-card`、`inspect`、`status`、`reconcile`、
  `audit`、`system` 等）与日志 formatter 对文件名/路径/EXIF/错误文本做控制字符
  转义或 `repr`；保留正常路径可读性；
- [x] 审查 JSON 输出保持转义安全，补充控制字符样例测试；
- [x] 复核 `ExifGpsFilter` 覆盖范围，避免异常文本/第三方日志带出 GPS 或敏感信息。

**验收**
- [x] 测试文件名含 `\x1b`、`\r`、`\n` 时人类可读输出与日志不产生原始控制字符；
- [x] 测试 Windows 保留名/ADS/尾随点文件名按既定策略处理；
- [x] 文档说明文件名清洗策略与用户可见影响。

**实现记录（2026-12-19）**
- 提交：`2fed2fa` `fix(security): 加固文件名清洗与终端/日志控制字符转义`
- 实现：
  - 复用 SEC-01 的 `core/filenames.py` 统一清洗（控制字符/分隔符拒绝、ADS 冒号与
    Windows 非法字符替换、保留设备名、尾随空格/点、UTF-8 字节截断并保留扩展名），
    补齐多字节扩展名硬截断结果严格不超过 `max_bytes` 的边界；新增
    `escape_control_characters` 把 `\n`/`\r`/`\t` 转义为可见序列，把其他 C0/C1、
    Unicode 行分隔符、代理项与 `Cf` 格式控制字符转义为 `\xNN`/`\uNNNN`/
    `\UNNNNNNNN`，普通中文/Windows 路径保持可读；
  - `app/logging.py` 新增 `SafeFormatter`，对消息参数、异常与堆栈文本统一转义控制
    字符；CLI 入口在配置加载前为 `logging.lastResort` 安装同一格式化器，覆盖锁冲突
    等早期错误日志；`ExifGpsFilter` 改为大小写不敏感并覆盖参数插值后的消息，除 GPS
    外还过滤序列号、所有者、作者、版权与唯一标识等敏感 EXIF 字段；
  - CLI 人类可读输出（`preview`、`verify-card`、`inspect`、`status`、`reconcile`、
    `audit`、`restore`、`ignore`、`system`、`doctor`、`config`、`ledger`、`sync`
    错误与锁装饰器）、`app/udev_mount.py` 与独立 `platforms/mounting.py` helper 输出
    边界统一转义文件名、路径、DCF/EXIF、卡标识与错误文本；`inspect --json` 改用
    统一 `_print_json`（`ensure_ascii=True`），所有机器输出继续以标准 JSON 转义；
  - `media/exif.py`、`media/heif.py`、`media/timezone.py` 以及扫描/预览中的
    EXIF/GPS/HEIF 异常日志只记录异常类型，不再拼接第三方异常文本，避免异常信息带出
    坐标或敏感标签。
- 测试：扩展 `tests/core/test_filenames.py`、`tests/app/test_logging.py`、
  `tests/media/test_exif_edge.py`、`tests/media/test_timezone_edge.py`，新增
  `tests/cli/test_output_escaping.py`，覆盖人类可读/JSON 输出的 `\x1b`、`\r`、`\n`、
  代理项与格式控制字符转义、日志文件/控制台与早期错误日志转义、GPS/敏感 EXIF 过滤、
  Windows 保留名/ADS/尾随点策略及异常文本不回显。
- 验证：`uv run pytest`（2966 passed、5 skipped；行覆盖率 99.66%、分支覆盖率
  99.22%，`devtools/check-coverage.py` 通过；新增/修改的 `core/filenames.py`、
  `app/logging.py`、CLI 输出/命令与 `platforms/mounting.py` 均 100%）、
  `uv run ruff check .`、`uv run ruff format --check .`、`uv run mypy src`、
  `uv run python devtools/check-docstrings.py`、
  `uv run python devtools/check-windows-compat.py`、
  `uv run pytest tests/test_docs_links.py tests/test_docs_site.py -q --no-cov`、
  `uv run mkdocs build --strict`、`pre-commit run --all-files`（含 pytest/coverage）
  全部通过；未访问真实 NAS/SD 卡或执行系统安装。
- 文档：同步 `docs/user/troubleshooting.md` / `.en.md`、`docs/user/commands.md` /
  `.en.md`、`docs/dev/architecture.md`、`docs/dev/development.md`、
  `docs/dev/design/upload-safety-design.md`、`media-support.md`，并更新
  `docs/dev/security-hardening.md` 与 `docs/dev/roadmap.md` §4.4。

---

### SEC-12 [S1 / 中] 快速跳过与 `verify-card` 信任边界

**来源**：审计 M-11、M-1（verify-card 部分）
**问题摘要**：L0/L1 依赖本地清单元数据或大小/mtime；`verify-card` 依赖远端列表
与账本；需明确信任边界并收紧本地篡改面。

**修复提案**
- [x] 明确并文档化快速跳过 L0/L1 的信任边界：适用场景、被篡改卡/本地清单的
  风险、如何强制全量哈希（配置/命令）；
- [x] 评估并实现提高可信度的低成本改进（如仅信任近期 verified 条目、更多元数据、
  可配置抽样比例、检测 manifest 权限异常）；
- [x] `verify-card` 输出/文档区分“远端大小确认”与“内容哈希确认”，明确被攻陷
  NAS 场景下的限制；
- [x] 收紧 manifest/SQLite 权限（与 SEC-06 联动）；
- [x] 同步更新 `docs/user/verify-card` 相关说明（`docs/user/ledger-and-recovery.md`
  或 `commands.md`）与设计文档。

**验收**
- [x] 测试覆盖同大小同 mtime 替换后的行为与用户选择全量哈希的路径；
- [x] 文档明确 `verify-card --quick`/在线模式不会下载全部内容校验；
- [x] 更新 `design/fast-skip-design.md`、`design/verify-card-design.md`。

**实现记录（2026-12-19）**
- 提交：`f6bf8c4` `fix(security): 明确快速跳过与 verify-card 信任边界`
- 实现：
  - `sync/fastskip.py` / `sync/fastskip_models.py`：L0 条目必须带合法
    `verified_ts`（缺失/非法/过期分别统计 `manifest_unverified` /
    `manifest_verified_invalid` / `manifest_verified_stale`，继续尝试 L1 或
    回退 L2）；新增 `fast_skip.verified_ttl_days`（默认 `0` 关闭，保持既有
    兼容；非负整数校验），pipeline/preview/`verify-card --quick` 统一遵循；
    L1 元数据推断条目不再在下次被 L0 直接信任；
  - `storage/sqlite.py` / `manifest.py` / `ledger_store.py`：新增 SQLite
    数据库/边车/父目录权限、属主、类型检查（`database_permission_problems`），
    连接前发现历史宽松权限会告警并收紧；manifest 记录
    `permission_anomalies`/`trusted_permissions`，异常时本次快速跳过回退全量
    哈希；`preview` 等只读路径拒绝权限/属主/符号链接异常并降级为无清单；
    `doctor` 新增 `database_permissions` 与 `manifest_permissions` 检查；
  - `sync/card_verify.py` / `core/verify.py` / `cli/commands/verify.py`：
    quick 模式增加清单权限异常降级与稳定警告
    `manifest_permissions_untrusted`，并按 `verified_ts` 有效性与 TTL 过滤；
    JSON 增加 `remote.content_hashed: false`，人类输出明确区分“远端大小
    确认”与“内容哈希确认”，沿用 SEC-05 `remote_content_not_hashed` 语义；
  - 新增 `tests/sync/test_fastskip_security.py` 及既有测试扩展：覆盖同大小
    同 mtime 替换（L0 残余风险、滚动校验发现、`--full-hash` 重算新哈希、
    `verify-card --quick` 与 full 差异）、verified 缺失/非法/TTL、清单权限
    异常降级与只读拒绝、SQLite 权限收紧告警、`verified_ts` 解析与配置校验。
- 设计决策：不新增清单 inode/额外元数据（FAT/exFAT 上不稳定）、不引入文件头
  内容指纹（破坏零内容读取性能）、不新增抽样比例配置（已有可配置绝对数量
  `verify_sample`，比例在小卡上易退化为 0）；强制全量继续复用既有
  `--full-hash` / `--no-fast-path` / `fast_skip.known: off`，不引入迁移。
  `verified_ttl_days` 默认 `0` 以不改变既有用户性能，推荐敏感场景设为
  30–90 天；完整适用场景与残余风险写入 `design/fast-skip-design.md` §7.4。
- 验证：`uv run pytest`（2984 passed, 5 skipped；总行覆盖 99.67%、分支覆盖
  99.25%，`storage/sqlite.py`、`storage/manifest.py`、`storage/ledger_store.py`、
  `sync/fastskip.py`、`sync/fastskip_models.py`、`sync/card_verify.py`、
  `core/verify.py`、`cli/commands/verify.py` 均 100%）、`uv run ruff check .`、
  `uv run ruff format --check .`、`uv run mypy src`、
  `uv run python devtools/check-docstrings.py`、
  `uv run python devtools/check-windows-compat.py`、
  `uv run pytest tests/test_docs_links.py tests/test_docs_site.py
  tests/test_i18n_catalog.py tests/test_log_language.py -q --no-cov`、
  `uv run mkdocs build --strict`、`pre-commit run`（含 pytest/coverage）全部
  通过；未访问真实 NAS/SD 卡或执行系统安装。
- 文档：同步 `docs/dev/design/fast-skip-design.md`、`verify-card-design.md`、
  `docs/user/daily-use.md` / `.en.md`、`configuration.md` / `.en.md`、
  `commands.md` / `.en.md`、`ledger-and-recovery.md` / `.en.md` 与
  `docs/dev/roadmap.md` §4.4。
- 审查修复（2026-12-19）：提交 `d79a50f`
  `fix(security): 修复 SEC-12 审查发现的缓存权限与未来时间戳边界`
  - `LedgerStore` 新增 `trusted_permissions`；pipeline 在账本缓存
    （`cache.db`/WAL/SHM/父目录）权限异常时回退 L2（即使 `manifest.db` 正常
    或 `state.manifest` 指向其他目录），`verify-card --quick` 回退
    `unverified` 并新增稳定警告 `ledger_cache_permissions_untrusted`；
  - `verified_ts_problem` 将明显超前当前时间（超过 5 分钟时钟偏差容忍）的
    时间戳判为 `invalid`，防止未来时间戳绕过 `verified_ttl_days`；TTL 设
    36500 天上限避免 `timedelta` 溢出；`_parse_non_negative_int` 捕获
    `OverflowError` 并支持上限回退告警，`fast_skip.verified_ttl_days` 超大/
    溢出值回退默认值并记录警告；
  - 修正 `commands.md` / `commands.en.md` 与 `verify-card-design.md` 在线
    JSON 示例的 warnings（包含 `remote_content_not_hashed`）；
  - 补充回归测试：清单正常但 `cache.db` 0644、`state.manifest` 在其他目录
    且 `cache.db` 权限异常、quick 缓存权限异常、未来 `verified_ts` 在 L0 与
    quick 的拒绝、TTL 溢出与超大配置回退；
  - 验证：`uv run pytest`（2991 passed, 5 skipped；行覆盖 99.67%、分支覆盖
    99.25%，修改模块 100%）、`ruff check` / `ruff format --check` /
    `mypy src` / `check-docstrings.py` / `check-windows-compat.py`、
    `tests/test_architecture.py`、`tests/test_docs_links.py`、
    `tests/test_docs_site.py`、`tests/test_i18n_catalog.py`、
    `tests/test_log_language.py`、`mkdocs build --strict`、`pre-commit run`
    （含 pytest/coverage）全部通过。
- 第二轮审查修复（2026-12-20）：提交 `5899414`
  `fix(security): 缓存权限异常时丢弃不可信账本缓存并避免写入已验证清单`
  - `LedgerStore.clear_cache()` 支持清空本地缓存表；pipeline 在
    `trusted_permissions is False` 且非 dry-run 时清空 `cache.db` 并从 NAS
    严格账本重建（`pull(strict=True)`），严格拉取/重建失败即按
    `NAS_UNREACHABLE` 失败关闭；dry-run 时同样先清空再使用严格拉取
    （`read_only=True` 仅跳过远端目录创建）；
  - 本地不可信 `processed` 集合不再用于 L2 去重跳过上传；staging/hashing
    在缓存不可信时跳过把本轮 `staged.hashed`/候选哈希写入清单
    `verified_ts`，避免伪造命中结果持久化为已验证；
  - `fast_skip.verified_ttl_days` 超上限时夹到 36500 天并告警（不再回退为
    禁用窗口的 `0`），同步更新 `fast-skip-design.md` §4.2/§7.4 与中英文
    用户文档；
  - 新增回归测试：注入 processed 行在缓存权限异常时不会跳过上传、缓存重建
    后注入行消失且清单不写入条目、staging `record_manifest_hashes=False`
    抑制、dry-run 不可信缓存忽略本地 processed；
  - 验证：`uv run pytest`（2994 passed, 5 skipped；行覆盖 99.67%、分支覆盖
    99.25%，修改模块 100%）、`ruff check` / `ruff format --check` /
    `mypy src` / `check-docstrings.py` / `check-windows-compat.py`、
    `tests/test_architecture.py`、`tests/test_docs_links.py`、
    `tests/test_docs_site.py`、`tests/test_i18n_catalog.py`、
    `tests/test_log_language.py`、`mkdocs build --strict`、`pre-commit run`
    （含 pytest/coverage）全部通过。
- 第三轮审查修复（2026-12-20）：提交 `56d305a`
  `fix(security): 持久化账本缓存不可信标记并在严格重建后清除`
  - `storage/sqlite.py` 新增持久化不可信标记原语
    （`cache.db.untrusted`、0600、仅删除真实普通文件）；`LedgerStore`
    检测到权限/属主/类型异常或已有标记时立即清空缓存并写入标记，跨进程
    重开后 `trusted_permissions` 仍为 `False`，只有显式
    `mark_strict_rebuild_complete()`（严格拉取/重建成功后调用）才清除标记；
  - 只读打开（`preview`）、dry-run、`verify-card`（quick 回退
    `unverified`；full 在线严格拉取成功后恢复信任，offline 使用已清空缓存
    安全失败）及其他可写打开命令全部检查/复用该机制；
  - pipeline dry-run 与普通同步统一先在不可信缓存上清空再严格拉取
    （`read_only=True` 仍会写本地镜像/缓存，因此不能应用到未清理缓存），
    严格拉取失败时保留标记并失败关闭；本次运行仍禁用快速跳过且不写清单
    `verified_ts`；
  - 修正文档中“严格只读拉取”等不准确表述（`read_only=True` 仅跳过远端
    目录创建，本地镜像/缓存仍更新），同步更新设计/用户文档中英镜像与
    `cache.db.untrusted` 隔离说明；
  - 新增回归测试：先打开收紧后重开 sync 仍不信任注入行、只读异常持久化
    标记、标记清除失败保持不可信、dry-run 失败保留标记、verify-card full
    严格拉取成功后清除标记、标记/连接异常分支；修改模块覆盖率 100%；
  - 验证：`uv run pytest`（3002 passed, 5 skipped；行覆盖 99.67%、分支覆盖
    99.25%，修改模块 100%）、`ruff check` / `ruff format --check` /
    `mypy src` / `check-docstrings.py` / `check-windows-compat.py`、
    `tests/test_architecture.py`、`tests/test_docs_links.py`、
    `tests/test_docs_site.py`、`tests/test_i18n_catalog.py`、
    `tests/test_log_language.py`、`mkdocs build --strict`、`pre-commit run`
    （含 pytest/coverage）全部通过。
- SEC-12-B 修复（2026-12-20）：提交 `a7c305c`
  `fix(security): 隔离重建不可信缓存 schema 与清单信任状态`
  - `storage/sqlite.py` 新增 `database_hard_problems`、
    `discard_database_files` 与 `sqlite_schema_problems`；不可信标记改为
    经 `open_regular_file` 安全写入（拒绝父目录符号链接与特殊目标），
    持久化标记前不跟随链接；
  - `LedgerStore` 不可信打开时删除旧 `cache.db`+WAL/SHM 并重建全新受控
    schema，拒绝/清理预置 trigger/view/未知对象；`mark_strict_rebuild_complete`
    清除标记前复核 schema；属主/非普通文件/父目录异常等硬问题在 connect
    抛错前先尝试写不可信标记；只读打开同样拒绝带标记、权限异常或非受控
    schema 的缓存；
  - `ManifestStore` 增加同类标记/隔离重建：权限/属主/schema 异常时删除旧
    manifest 与边车并重建全新空清单，作废注入的 card/entry/trigger；当前
    实例保持 `trusted_permissions=False`，pipeline/staging/hashing 与
    `manifest_sync` 的 `record_manifest_hashes`/写入均受 manifest 信任状态
    约束；跨进程重开后不会恢复伪造的 `verified_ts`/hash 条目；
  - 补充恶意 trigger 回归、schema 复核、只读异常标记不跟随父目录符号链接、
    硬路径异常先写标记、manifest 伪造条目跨进程重开与各失败分支测试；
    修改模块覆盖率 100%；
  - 验证：`uv run pytest`（3019 passed, 5 skipped；行覆盖 99.68%、分支覆盖
    99.27%，修改模块 100%）、`ruff check` / `ruff format --check` /
    `mypy src` / `check-docstrings.py` / `check-windows-compat.py`、
    `tests/test_architecture.py`、`tests/test_docs_links.py`、
    `tests/test_docs_site.py`、`tests/test_i18n_catalog.py`、
    `tests/test_log_language.py`、`mkdocs build --strict`、`pre-commit run`
    （含 pytest/coverage）全部通过。
- SEC-12-B 终审修复（2026-12-20）：提交 `89be312`
  `fix(security): 精确校验 SQLite schema 内部对象前缀并处理 journal 边车`
  - `sqlite_schema_problems` 改为读取全部 `sqlite_master` 对象后在 Python 端
    精确跳过大小写不敏感的 `sqlite_` 内部前缀，修复 `LIKE 'sqlite_%'` 中 `_`
    通配符导致 `sqliteXtr`/`sqliteXv`/`sqliteXtable`/`sqliteXidx` 绕过校验的
    问题；
  - 补充 `sqliteX*` trigger/view/table/index 回归测试、LedgerStore 严格重建
    后 trigger 注入验证、ManifestStore 跨进程重开 trigger 注入验证；
  - 顺带将 `-journal` 边车纳入权限/类型检查、隔离删除与损坏清理；清单不可信
    时 `ManifestStore.mark_verified` 拒绝写入验证时间；更新设计文档日期与
    schema 说明；
  - 验证：`uv run pytest`（3020 passed, 5 skipped；行覆盖 99.68%、分支覆盖
    99.27%，修改模块 100%）、`ruff check` / `ruff format --check` /
    `mypy src` / `check-docstrings.py` / `check-windows-compat.py`、
    `tests/test_architecture.py`、`tests/test_docs_links.py`、
    `tests/test_docs_site.py`、`tests/test_i18n_catalog.py`、
    `tests/test_log_language.py`、`mkdocs build --strict`、`pre-commit run`
    （含 pytest/coverage）全部通过。
- SEC-12-B 终审二轮修复（2026-12-20）：提交 `75205d5`
  `fix(security): 白名单放行真实 SQLite 内部对象并完善只读 journal 校验`
  - `sqlite_schema_problems` 改为白名单：仅放行 `sqlite_sequence`、
    `sqlite_stat1`–`sqlite_stat4` 与 `sqlite_autoindex_` 前缀索引（精确小写），
    其他 `sqlite_evil`/`SQLITE_evil` 等对象（包括通过 `PRAGMA
    writable_schema=ON` 预置的 trigger/view/table/index）全部记为
    unexpected，阻止绕过校验注入伪造行；
  - `connect_readonly` 将 `-journal` 纳入只读边车符号链接/类型校验；
  - 回归测试：`writable_schema` 构造 `sqlite_evil`/`SQLITE_evil` 各类对象
    返回 problems、LedgerStore 与 ManifestStore 注入隔离及跨进程重开验证、
    真实内部对象白名单放行、只读 `-journal` 符号链接拒绝；更新设计文档；
  - 验证：`uv run pytest`（3021 passed, 5 skipped；行覆盖 99.68%、分支覆盖
    99.27%，修改模块 100%）、`ruff check` / `ruff format --check` /
    `mypy src` / `check-docstrings.py` / `check-windows-compat.py`、
    `tests/test_architecture.py`、`tests/test_docs_links.py`、
    `tests/test_docs_site.py`、`tests/test_i18n_catalog.py`、
    `tests/test_log_language.py`、`mkdocs build --strict`、`pre-commit run`
    （含 pytest/coverage）全部通过。

---

### SEC-13 [S2 / 低-中] 数值解析、watch 信号与 Windows 开发脚本健壮性

**来源**：审计低危项 10/13
**问题摘要**：配置/CLI 数值解析接受 `NaN`/`Infinity`、异常未捕获；信号处理器内
写日志、长 sleep 不响应 SIGTERM；Windows setup 脚本直接向 YAML 替换参数。

**修复提案**
- [x] `app/config_parsers.py`、`cli/parser.py`、`cli/commands/maintenance.py`（及
  `_parse_size` 等）统一使用 `math.isfinite` 与合理范围校验，捕获 `OverflowError`；
- [x] `app/watch_loop.py` 对 `loop_interval_sec`/`removed_settle_sec` 等做安全解析；
  信号处理器只设置停止标志，不在信号处理器内记录日志；评估可中断等待/分段 sleep；
- [x] `devtools/windows/setup-win-e2e.ps1` 校验参数拒绝换行/控制字符，或改用安全
  YAML 序列化方式生成测试配置；
- [x] 补充异常配置与信号处理回归测试。

**验收**
- [x] `nan`/`inf`/非法字符串/负数/超大值测试覆盖配置与 CLI 入口；
- [x] Windows 脚本参数含换行/引号时拒绝或安全转义；
- [x] 相关文档/开发脚本说明同步。

**实现记录（2026-12-20）**
- 提交：`76dfeaa` `fix(security): 加固数值解析与 watch 信号及 Windows 脚本参数`
- 实现：`config_parsers.py` 统一有限浮点转换（拒绝布尔值、`NaN`/`Infinity`、
  `OverflowError`，秒数上限 10 年 / `315360000` 秒，整数上限 `2147483647`），
  `watch_settings` 纳入 `loop_interval_sec`/`removed_settle_sec` 校验，其余浮点/
  秒数/音量配置非法/超大回退默认并告警，`verified_ttl_days` 保留既有裁剪语义；
  `cli/parser.py` 的 `--timeout`/`--interval`/`--verify-sample` 在参数解析阶段拒绝
  非有限、负数、0 间隔、非法字符串与超大值；`maintenance.py` 的 `_parse_size`
  拒绝溢出/超大值（上限 2^63-1 字节），`audit.nice`/`ionice_class` 严格整数范围
  校验并告警忽略非法值；`watch.py`/`watch_loop.py` 增加最长 0.25 秒分段可中断
  休眠，信号处理器只设置停止标志与退出码，信号日志移到处理器之外；Windows
  `setup-win-e2e.ps1` 在创建任何目录前拒绝换行/控制字符并校验端口 1–65535，
  写入双引号 YAML 前转义反斜杠与双引号。
- 测试：新增配置/CLI `nan`/`inf`/非法字符串/负数/布尔/溢出/超大值与超限回归、
  `_parse_size` 溢出边界、watch 可中断等待与信号处理器不写日志/分段响应、Windows
  脚本静态断言与有 PowerShell 时的实际参数校验/引号转义测试。
- 验证：`uv run pytest`（3136 passed, 6 skipped；行覆盖 99.71%、分支覆盖 99.30%，
  修改模块 `config_parsers.py`/`config_models.py`/`cli/parser.py`/
  `cli/commands/maintenance.py` 100%）、`uv run ruff check .`、
  `uv run ruff format --check .`、`uv run mypy src`、
  `uv run python devtools/check-docstrings.py`、
  `uv run python devtools/check-windows-compat.py`、
  `uv run pytest tests/test_docs_links.py -q --no-cov`、
  `uv run mkdocs build --strict`、`pre-commit run`（含 pytest/coverage）全部通过。
- 文档：同步 `docs/user/configuration.md` / `.en.md`、`docs/user/commands.md` /
  `.en.md`、`docs/dev/design/watch-mode-design.md`、`docs/dev/development.md`、
  `docs/dev/test-plans/windows-test-plan.md`、`devtools/README.md`。

---

### SEC-14 [S2 / 低] Docker Compose、发布标签与文档/验收收尾

**来源**：审计低危项 11/14、总体收尾建议
**问题摘要**：预发布 tag 可能覆盖 `latest`；Compose 可进一步只读/降权；各工作包
完成后需要统一更新文档、状态与验收记录。

**修复提案**
- [x] Docker `metadata-action` 限制 `latest` 仅在稳定 semver 生成，预发布使用明确
  的预发布 tag；评估镜像 provenance/SBOM 输出；
- [x] `docker/compose.example.yaml` 增加 `read_only: true`、`cap_drop: ["ALL"]` 等
  可行加固，同步用户 Docker 文档与验收结论；
- [x] 每次完成 SEC 工作包后：勾选本文件项、补实现记录、更新 `roadmap.md` §4.4
  阶段状态、更新对应 `design/*-design.md`/用户文档（中英）；
- [x] 在 `docs/dev/release.md` 发布门禁中加入“确认 S0 安全项已完成或明确暂缓”，
  避免带阻断项发布。

**验收**
- [x] 发布文档、路线图、文档索引与 mkdocs 导航一致且链接检查通过；
- [x] Compose 变更后按需重新执行 `docs/dev/test-plans/nas-docker-test-plan.md`；
- [x] 本地归档报告保留（不入库），不把过程日志提交到仓库。

**实现记录（2026-12-20）**
- 主提交：`511da80` `fix(security): 收紧 Docker 发布标签并启用 attestation 与 Compose 进程限制`
- 实现：
  - `.github/workflows/docker.yml`：`metadata-action` 改用 `type=pep440`
    （与 PyPI 的 PEP 440 版本规则一致，可解析 `v0.8.0rc1` 等预发布 tag）并
    配置 `flavor: latest=auto`，移除无条件 `type=raw,value=latest`；稳定版本
    生成 `<version>`、`<major>.<minor>` 与 `latest`，预发布版本只生成明确的
    `<version>` 预发布 tag，不移动 `latest`/`<major>.<minor>`。`publish` job
    仅允许 `push` `v*` tag 触发（`pull_request` 与 `workflow_dispatch` 仅运行
    无凭据最小权限 smoke，避免手动/分支事件绕过发布语义）；发布 push 启用
    BuildKit provenance（`provenance: mode=max`）与 `sbom: true` attestation，
    保留原有顶层 `contents: read`、`publish` 独占 `packages: write`、固定 40 位
    Action SHA 与 smoke 隔离参数。
  - `docker/compose.example.yaml`：在 SEC-09 已加入的 `read_only: true`、
    `cap_drop: ["ALL"]`、`/tmp` tmpfs 与 `no-new-privileges` 基础上补充
    `pids_limit: 256` 限制容器内进程数；保留非 root、只读 `/config`、只读卡
    挂载、无 privileged、无 docker socket 与日志轮转。
  - `docs/dev/release.md`：发布前门禁改为勾选式安全门禁（确认 S0 全部完成、
    当前适用范围 S1/S2 项完成，或记录暂缓项/原因/风险并同步 roadmap/发布记录），
    补充 Docker 标签与 attestation 发布检查及
    `tests/integration/test_docker_assets.py` 门禁命令。
  - 文档状态收尾（随本状态文档提交）：同步 `docs/dev/roadmap.md` §4.4
    （S0/S1/S2 与 SEC-01～SEC-14 全部完成）、`docs/dev/security-hardening.md`
    顶部状态/总览表、`docs/README.md` 文档状态与最后更新日期、
    `docs/dev/README.md` 更新日期；确认 `docs/dev/archive/**` 仍被 `.gitignore`
    排除且未被 git 跟踪，未提交本地归档或敏感产物。
- 测试：扩展 `tests/integration/test_docker_assets.py`，断言 compose 的
  `pids_limit: 256`/无 docker socket，`docker.yml` 仅 tag push 发布、
  `type=pep440` + `latest=auto` 且无 `raw latest`、`publish` 启用
  `provenance: mode=max` 与 `sbom: true`，并保持无官方 `-webdav` tag 与
  smoke 契约。
- 验证：`uv run pytest`（3137 passed, 6 skipped；总覆盖率 99.61%，行/分支
  覆盖率均达到门禁）、`uv run ruff check .`、`uv run ruff format --check .`、
  `uv run mypy src`、`uv run python devtools/check-docstrings.py`、
  `uv run python devtools/check-windows-compat.py`、
  `uv run pytest tests/test_docs_links.py tests/test_docs_site.py -q --no-cov`、
  `uv run mkdocs build --strict`、`docker compose -f docker/compose.example.yaml
  config --quiet`、`pre-commit run --all-files` 全部通过；未触发线上 GitHub
  Actions 发布或 GHCR 推送，未操作真实 NAS/SD 卡。
- 决策/风险：项目版本与 Git tag 遵循 PEP 440，因此 `metadata-action` 使用
  `type=pep440`（semver 类型无法解析 `v0.8.0rc1`）；`workflow_dispatch` 改为
  仅冒烟、不发布镜像，保持 `latest` 只由稳定 `v*` tag 更新；provenance/SBOM
  在本机仅通过 workflow 静态契约与 compose 配置验证，首次线上发布后仍需用
  `docker buildx imagetools inspect` 复核 GHCR 上的 attestation 与 `latest`
  移动行为。历史记录：SEC-09 已完成的 Compose 只读/cap_drop 加固不重复修改。
- 文档：主提交同步 `docs/dev/design/docker-deployment-design.md`（§4/§6/§9/§10）、
  `docs/dev/test-plans/nas-docker-test-plan.md`（D-05d 与复现检查表）、
  `docs/user/install-nas-docker.md` / `.en.md` 与 `docs/dev/release.md`；
  状态文档提交同步 `docs/dev/security-hardening.md`、`docs/dev/roadmap.md`、
  `docs/README.md` 与 `docs/dev/README.md`。
- 审查修复（2026-12-20）：提交 `d8bfb28`
  `fix(security): 为 Docker 发布增加 tag 祖先与版本一致性校验`
  - `.github/workflows/docker.yml` 的 `publish` checkout 改为 `fetch-depth: 0`；
    在登录 GHCR、生成镜像 metadata 与构建推送之前新增固定 SHA 的 setup-uv
    （`version: "0.13.14"`）、`git fetch --no-tags origin
    master:refs/remotes/origin/master` 与 `git merge-base --is-ancestor
    refs/tags/${GITHUB_REF_NAME}^{commit} origin/master` 校验 tag 提交属于
    `origin/master` 历史，以及 `uv run --locked python
    devtools/check-version.py --expect "${GITHUB_REF_NAME#v}"` 校验 tag 与
    `pyproject.toml`/`core/version.py` 版本一致（与 `release.yml` 等效）；
    校验失败时不会登录或推送镜像，避免任意稳定 `v*` tag 更新 GHCR `latest`；
  - `tests/integration/test_docker_assets.py` 新增契约测试，断言 `publish`
    `fetch-depth: 0`、setup-uv 固定版本、tag 祖先/版本校验命令及步骤顺序均在
    登录 registry、metadata 与 build-push 之前；同步更新
    `docs/dev/design/docker-deployment-design.md`、
    `docs/dev/test-plans/nas-docker-test-plan.md`（D-05d/复现检查表）与
    `docs/dev/release.md`；
  - 验证：定向 `tests/integration/test_docker_assets.py` +
    `tests/test_supply_chain.py`（32 passed）、`uv run ruff check .`、
    `uv run ruff format --check .`、`devtools/check-docstrings.py`、
    `devtools/check-windows-compat.py`、`tests/test_docs_links.py` +
    `tests/test_docs_site.py`、`mkdocs build --strict`、
    `docker compose -f docker/compose.example.yaml config --quiet`、
    `pre-commit run --all-files`（含全量 pytest/coverage）全部通过；未触发
    线上 GitHub Actions 或 GHCR 发布。

---

## 4. 建议执行顺序与检查点

1. **第一批（S0）**：SEC-01 → SEC-02 → SEC-03 → SEC-04。
   - 这四项完成后在 `roadmap.md` §4.4 标记 S0 阶段完成，再考虑新功能开发。
2. **第二批（S1）**：SEC-05、SEC-06、SEC-07、SEC-08 可与 SEC-09、SEC-10 并行
   拆分 PR；SEC-11 与 SEC-12 依赖 SEC-01 的清洗函数与文档口径，放其后。
3. **第三批（S2）**：SEC-13、SEC-14 与发布前检查、文档收尾一起完成。

每完成一个工作包，检查（SEC-01～SEC-14 全部完成后已统一复核）：

- [x] 对应审计发现是否全部覆盖，且没有引入用户可见行为与文档不一致；
- [x] 新增/修改代码有中文 docstring 与类型注解；
- [x] 定向测试 + 全量测试、ruff、mypy、docstring、覆盖率、docs links、mkdocs
      strict 全部通过；
- [x] 设计文档/用户文档（中英）/路线图状态已同步；
- [x] 未提交真实 NAS 地址、私钥、日志、数据库或本地归档文件。
