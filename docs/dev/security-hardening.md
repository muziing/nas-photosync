# 安全加固完成基线

> 文档类型：安全加固记录 / 已完成基线
> 状态：已完成（SEC-01～SEC-14，S0、S1、S2 全部完成）
> 最后更新：2026-12-20
> 读者：维护者、贡献者、评估安全边界与发布门禁的开发者
>
> 相关文档：
> [`roadmap.md`](roadmap.md)、[`development.md`](development.md)、
> [`release.md`](release.md)、
> [`design/ledger-design.md`](design/ledger-design.md)、
> [`design/backend-architecture.md`](design/backend-architecture.md)、
> [`design/upload-safety-design.md`](design/upload-safety-design.md)、
> [`design/card-detection-design.md`](design/card-detection-design.md)、
> [`design/verify-card-design.md`](design/verify-card-design.md)、
> [`design/fast-skip-design.md`](design/fast-skip-design.md)、
> [`design/pypi-distribution-design.md`](design/pypi-distribution-design.md)

---

## 1. 定位与状态

本文件记录 2026-12-19 本地静态安全审计（原始报告仅保存在本地
`docs/dev/archive/2026-12-19-security-audit-report.md`，不纳入版本控制）对应
工作包的**最终实现与验收结论**。SEC-01～SEC-14 已全部完成；逐轮评审过程不在
本文件展开，历史过程记录保存在本地 `docs/dev/archive/`，当前行为以本文件、
对应设计文档与用户文档为准。

阶段划分：

- **S0**：直接影响本机执行、本地文件越界、root 信任边界或发布供应链；
- **S1**：下一阶段核心加固：中危问题与高频攻击面；
- **S2**：纵深防御与健壮性加固。

威胁模型：SD 卡/本地目录中的文件名、EXIF/容器内容、NAS 上已有文件名、远端
SFTP/WebDAV 服务端响应均视为不可信输入；被攻陷的 NAS 不等于可信备份证明；
本机共享目录、缓存、日志、outbox、配置不能假设单用户安全；错误配置应安全
失败或显式告警，而不是静默降级。

---

## 2. 总览

| ID | 阶段 | 主题 | 状态 | 主要落点 |
|---|---|---|---|---|
| SEC-01 | S0 | SFTP 批处理命令注入与文件名输入校验 | 已完成 | `core/filenames.py`、`media/`、`target/sftp.py`、`sync/cache.py` |
| SEC-02 | S0 | 账本拉取路径穿越、远端列表解析与 `host_id` 校验 | 已完成 | `ledger/client.py`、`target/sftp.py`、`storage/journal.py` |
| SEC-03 | S0 | 自动挂载 root helper 与安装脚本信任边界 | 已完成 | `systemd/`、`app/system.py`、`platforms/mounting.py`、`scripts/` |
| SEC-04 | S0 | CI/发布供应链固定与最小权限 | 已完成 | `.github/workflows/`、`pyproject.toml`、`.pre-commit-config.yaml` |
| SEC-05 | S1 | 账本完整性、事件 schema 与 outbox 原子性 | 已完成 | `ledger/client.py`、`storage/ledger_store.py`、`core/events.py`、`sync/card_verify.py` |
| SEC-06 | S1 | 本地敏感文件权限、配置原子写、锁与临时文件 | 已完成 | `core/fsutil.py`、`storage/`、`app/config.py`、`platforms/locking.py` |
| SEC-07 | S1 | SSH/WebDAV 校验、凭据处理与探测工具 | 已完成 | `app/runtime.py`、`target/sftp.py`、`target/webdav.py`、`devtools/webdav_probe.py` |
| SEC-08 | S1 | 外部命令、挂载与脚本参数加固 | 已完成 | `target/local.py`、`source/detector.py`、`platforms/`、`scripts/` |
| SEC-09 | S1 | Docker 工作流权限、构建上下文与镜像固定 | 已完成 | `Dockerfile`、`.dockerignore`、`.github/workflows/docker.yml`、`docker/` |
| SEC-10 | S1 | 媒体/网络不可信输入资源上限 | 已完成 | `media/exif.py`、`media/heif.py`、`target/webdav.py`、`storage/journal.py` |
| SEC-11 | S1 | 文件名跨平台清洗与终端/日志控制字符转义 | 已完成 | `core/filenames.py`、`cli/`、`app/logging.py`、`platforms/` |
| SEC-12 | S1 | 快速跳过与 `verify-card` 信任边界 | 已完成 | `sync/fastskip*.py`、`storage/sqlite.py`、`storage/manifest.py`、`sync/card_verify.py` |
| SEC-13 | S2 | 数值解析、watch 信号与 Windows 脚本健壮性 | 已完成 | `app/config_parsers.py`、`app/watch*.py`、`cli/parser.py`、`devtools/windows/` |
| SEC-14 | S2 | Docker Compose、发布标签与文档/验收收尾 | 已完成 | `.github/workflows/`、`docker/compose.example.yaml`、`docs/` |

---

## 3. 各项最终实现与边界

### SEC-01 SFTP 批处理命令注入与文件名输入校验

- 新增统一文件名校验：拒绝控制字符、代理项、路径分隔符、双引号、反斜杠、glob
  通配符与 `..` 段；Windows 非法可打印字符替换 `_`，保留设备名前加 `_`，清理
  尾随空格/点，按 UTF-8 字节截断并保留扩展名；扫描、重命名、缓存与 SFTP 入口
  统一复用。
- SFTP 上传全部使用 `sftp put`，批处理路径严格校验并引用，移除远端 shell
  `scp` 路径；`list_files` 使用 NUL 分隔严格解析。
- 用户可见行为已同步到 `docs/user/troubleshooting.md` 与后端/上传安全设计文档；
  旧版含不安全路径的事件属于兼容边界，见 SEC-05。

### SEC-02 账本路径穿越、远端列表解析与 `host_id` 校验

- 账本路径统一校验为规范 POSIX 相对路径：拒绝绝对路径、空段、`.`/`..`、NUL、
  反斜杠与控制字符/代理项，段名 ≤255 字节；普通/严格/只读拉取一致执行，本地
  镜像、临时文件、outbox 与推送目标做包含性检查。
- SFTP `list_files` 严格解析 NUL 分隔三元组并拒绝非法路径/字节/U+FFFD；
  `host_id` 限制为 `[A-Za-z0-9._-]{1,64}` 且非 `.`/`..`，配置、本地文件、
  journal、outbox、上传临时前缀与 run_id 均防御性校验。
- 非法旧 `host_id` 重新生成时明确告警，旧镜像/outbox/journal 不自动迁移。

### SEC-03 自动挂载 root helper 与安装脚本信任边界

- root helper 安装为 `/usr/libexec/nas-photosync/nas-photosync-udev-helper`
  （root 所有 0755，系统 Python 隔离执行），drop-in 使用干净 PATH，不再执行
  用户可写 venv/项目目录代码。
- 系统命令使用绝对路径与最小环境；模板渲染拒绝控制字符、转义 `%`，临时文件
  使用 `mkstemp` 并原子替换；安装/卸载/诊断脚本校验脚本目录与父目录链属主/
  写权限，特权命令使用绝对路径。
- 旧不安全 drop-in 自动迁移并保留 `.bak.<时间戳>`，安全自定义保留。挂载目录
  与卸载候选校验在 SEC-08 进一步收紧。
- 2026-12-20 已在无头 Ubuntu 26.04（`muzing-pc4`）用当前 HEAD 构建的候选
  wheel 完成 SEC-03/SEC-08 加固后的真实 root 安装/挂载复验：helper 属主/权限
  与内容、drop-in 干净前缀、安全拒绝路径、真实相机卡只读挂载与权限选项、
  udev 触发完整服务生命周期、`uninstall-udev` 清理与系统/用户状态完整恢复均
  通过；详见
  [`design/card-detection-design.md`](design/card-detection-design.md) 第 18.9 节。
  旧 drop-in 自动迁移与源码 `scripts/install-udev.sh` 路径本次未再实机覆盖，
  继续由自动化测试保证。

### SEC-04 CI/发布供应链固定与最小权限

- 所有 GitHub Actions `uses:` 固定 40 位 commit SHA 并保留版本注释；Dependabot
  每周检查 github-actions 与 uv；`twine` 纳入锁定 dev 依赖；`uv_build` 精确
  固定，CI/发布统一 `--locked` 与 `uv build --no-build-isolation`。
- 运行时依赖补齐兼容上界并同步 `uv.lock`；release 工作流限制发布事件、tag
  祖先与版本一致性，SHA256SUMS 独立产物并在上传前复核。
- environment 审批、分支/tag 保护与签名属于仓库外部设置，操作要求固化在
  [`release.md`](release.md)；SEC-04 加固后的发布 workflow 已于 2026-12-20
  随 0.8.0 的 TestPyPI 演练、正式 PyPI 发布、SSH 签名 tag `v0.8.0`（GitHub
  验证为 verified）与 GHCR 镜像发布完成线上验证。

### SEC-05 账本完整性、事件 schema 与 outbox 原子性

- `LedgerEvent` 严格校验字段类型/范围/路径与事件一致性；存储层跳过非法事件并
  汇总告警，严格模式失败；`next_rev` 达到上限抛出 `RevisionLimitError` 并由
  调用方安全处理。
- outbox 采用同目录临时文件 + fsync + replace 原子写入；推送前严格整段解析，
  截断/非法段保留不推送；拉取/镜像/边车校验摘要，普通拉取告警跳过，严格拉取
  （含 `verify-card`）强制校验并忽略 `verify_segments: false`。
- 设计决策：不引入哈希链/签名/HMAC，保持 v1 多主机写入兼容；同目录边车可被
  同一写权限者替换，被攻陷 NAS 不构成可信备份证明，建议 NAS ACL 按 host 隔离。

### SEC-06 本地敏感文件权限、配置原子写、锁与临时文件

- 新增 `core/fsutil.py` 安全原语：私有目录 0700、文件 0600、`O_NOFOLLOW/
  O_CLOEXEC/O_EXCL`、fstat 身份校验、mkstemp 原子写、无符号链接遍历与可信根
  语义；日志、SQLite、manifest、缓存、journal、outbox、配置、锁文件统一收紧。
- 配置 `--force` 先成功写临时文件再替换，失败保留原配置；锁文件 fd 校验与
  `fchmod`；LocalBackend 逐段路径约束、拒绝符号链接与越界；源文件、直传与
  WebDAV 使用已校验 fd 并复核 inode/size/mtime；`ledger export` 流式、0600
  原子写入与符号链接防护。
- Windows 无 `O_NOFOLLOW` 时使用 lstat/fstat 身份复核；exFAT/FAT 无稳定 inode
  时退化为 lstat 预检（已记录为已知边界）。

### SEC-07 SSH/WebDAV 校验、凭据处理与探测工具

- `strict_host_key_checking: false` / `batch_mode: false` 在配置构建、doctor 与
  watch 预检直接拒绝；非法/空值回退 true 并告警；host/username/port 严格校验；
  ControlPath 使用用户私有目录。
- WebDAV URL 错误统一脱敏；密码文件 `O_RDONLY|O_NOFOLLOW|O_NONBLOCK` + fstat
  权限/属主校验；`webdav_probe.py` TLS 校验失败即 FAIL 且不发送凭据，仅显式
  `--insecure` 可跳过，HTTP 需显式 `--allow-insecure-http`，输出控制字符转义。

### SEC-08 外部命令、挂载与脚本参数加固

- 2026-12-20 实机复验确认自动挂载 helper 以 `uid/gid/umask=077` 挂载真实
  exFAT 相机卡后，实际选项包含
  `ro,nosuid,nodev,noexec,uid=1000,gid=1000,fmask=0077,dmask=0077`；
  `/run/nas-photosync/mnt` 保持 `root:root 0711`，运行用户可读取卡片文件且
  写入返回只读错误，服务退出后挂载点自动清理。
- 移除 `LocalBackend.run_shell(shell=True)`；本地/远端 exiftool 使用 argv 列表、
  绝对路径与 `--` 并校验 `photo_root`；挂载/卸载/findmnt/lsblk 固定绝对路径并
  校验挂载点与候选可移动设备，避免误卸系统目录。
- 自动挂载根归 root/helper 所有 0711，挂载点 helper 0700，目录 fd 校验与
  mount 前 inode 复核，挂载选项含 `uid/gid/umask=077`；SFTP 远端 shell 绝对
  POSIX 路径 + `--`；通知/音频命令与导出脚本同步加固。
- 未启用服务级 `PrivateMounts`；detector 卸载候选校验未复用
  `ID_DRIVE_FLASH_SD=1` 回退（fail-closed）。

### SEC-09 Docker 工作流权限、构建上下文与镜像固定

- `docker.yml` 顶层仅 `contents: read`，publish 单独 `packages: write`，smoke
  无凭据；`Dockerfile` 固定 python/uv 多架构 index digest，`uv sync --locked
  --no-dev --no-editable`，`/app` root 不可写。
- `.dockerignore` 对齐 `.gitignore`；Compose 启用 `read_only`、`cap_drop: ALL`、
  tmpfs；`check-docker-image.py` 使用 `--network none --cap-drop ALL --read-only
  --security-opt no-new-privileges`。
- 未触发线上 Actions，未在真实 NAS 复跑只读 Compose 长跑；apt 未引入 snapshot。

### SEC-10 媒体/网络不可信输入资源上限

- EXIF 有界读取（2 MiB）、禁用缩略图并捕获异常；HEIF 限制 Exif item 数量、
  大小预算与 extent 边界；journal、账本导出/本地段、outbox 与边车设置大小/
  行数/行宽上限。
- WebDAV 响应流式有界读取（非流式 64 KiB、PROPFIND 2 MiB、read_text 16 MiB、
  边车 4 KiB、下载 32 GiB 硬上限），拒绝 DTD/ENTITY 且仅接受 UTF-8 XML，GET
  校验编码并使用原始字节计数，HEAD 不读 body；SFTP 有界 `read_text` 与带上限
  的流式 `download_file` 超限即终止子进程。
- 不新增 `defusedxml`；默认远端单文件 32 GiB 硬上限超限安全失败不截断。

### SEC-11 文件名跨平台清洗与终端/日志控制字符转义

- 统一文件名清洗与多字节扩展名截断；新增控制字符/代理项/格式字符转义，覆盖
  CLI 人类与 JSON 输出、udev/mounting helper 与日志；`SafeFormatter` 转义异常
  与堆栈，EXIF/GPS 敏感字段过滤且异常日志只记录类型。
- 日志异常换行转义为可见 `\n`（可读性权衡已文档化）；独立 mounting helper 因
  不可导入包模块保留最小转义实现。

### SEC-12 快速跳过与 `verify-card` 信任边界

- L0/quick 仅信任带合法 `verified_ts` 的清单条目；新增
  `fast_skip.verified_ttl_days`（默认 0，非负/上限 36500 天，未来时间无效）；
  清单/SQLite/边车/父目录权限属主异常检测、告警与降级。
- 不可信缓存持久化标记并隔离重建：删除旧数据库/WAL/SHM/-journal，按受控
  schema 重建，核对 SQLite 内部对象精确白名单（放行 `sqlite_sequence`、
  `sqlite_stat1-4` 与 `sqlite_autoindex_` 前缀，其余 `sqlite_` 对象视为异常）；
  不可信清单隔离重建为空清单并持久化状态，同步/暂存/哈希/清单同步受信任约束。
- `verify-card` 输出 `remote_content_not_hashed` 区分远端大小确认与内容哈希
  确认，新增 `manifest_permissions_untrusted` /
  `ledger_cache_permissions_untrusted`；`--quick`/`--offline` 最高
  `likely_safe`。同用户或被攻陷 NAS 仍为已知边界，由滚动校验、全量哈希与
  full `verify-card` 兜底。

### SEC-13 数值解析、watch 信号与 Windows 脚本健壮性

- 配置与 CLI 数值统一有限值/溢出/布尔/范围校验（10 年秒数、32 位整数上限），
  watch 配置纳入 `loop_interval_sec` / `removed_settle_sec`；`_parse_size`、
  audit nice/ionice 安全解析。
- watch 等待改为最长 0.25 秒分段可中断休眠，信号处理器仅设停止标志，日志移出
  处理器；SIGTERM 退出 0、SIGINT 退出 130。
- Windows setup 脚本拒绝换行/控制字符并校验端口、转义 YAML 参数；PowerShell
  动态测试在无 pwsh 环境跳过，静态契约由测试覆盖。

### SEC-14 Docker Compose、发布标签与文档/验收收尾

- Docker 标签使用 `type=pep440` + `flavor: latest=auto`，预发布只发布明确
  tag；publish 启用 provenance(`mode=max`) 与 SBOM；Compose 增加
  `pids_limit: 256`。
- publish 增加 `fetch-depth: 0`、`origin/master` 祖先校验与
  `check-version.py --expect`；`release.md` 纳入 S0/适用安全项发布门禁；
  完成安全加固、路线图、文档索引与 Docker 验收记录收尾。

---

## 4. 最终验收与维护要求

- 全量门禁：`uv run --locked pytest`（3140 passed / 6 skipped，总覆盖率
  99.61%，行 99.71%、分支 99.30%）、`ruff check` / `ruff format --check`、
  `mypy src`、`check-docstrings.py`、`check-windows-compat.py`、文档链接、
  `mkdocs build --strict`、pre-commit（全 hook）、shellcheck、脚本/供应链/
  Docker 资产测试、`docker compose config --quiet` 与版本一致性检查均通过。
- 安全加固后的功能冒烟（真实 SD 卡 + NAS 隔离目录）：SFTP 全量同步、快速
  跳过、`verify-card`、`audit --hash`、篡改边车检测、不可信缓存降级、Local
  与 WebDAV 后端、watch 信号与锁行为均通过；详见本地归档记录。
- SEC-03/SEC-08 加固后的真实 root 自动挂载复验（2026-12-20，`muzing-pc4`，
  Ubuntu 26.04.1）：使用当前 HEAD 候选 wheel 完成安装权限、安全拒绝、真实
  卡片只读挂载、完整 udev 服务挂载/同步/自动卸载、卸载清理与系统/用户状态
  恢复，全部通过；详见
  [`design/card-detection-design.md`](design/card-detection-design.md) 第 18.9 节。
- 维护要求：修改安全边界、用户可见拒绝/权限行为或发布流程时，同步更新对应
  `design/*-design.md`、`docs/user/` 中英镜像与 [`release.md`](release.md)；
  Windows 实机 PowerShell 脚本等未覆盖边界保持透明记录。
