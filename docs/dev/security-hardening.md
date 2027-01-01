# 安全加固完成基线

> 文档类型：安全加固记录 / 已完成基线
> 状态：已完成（SEC-01～SEC-14，S0/S1/S2 全部完成，发布链已随 0.8.0 / 0.9.0 / 0.9.1 / 0.10.0 / 0.11.0 完成线上验证）
> 最后更新：2027-01-01
> 读者：维护者、贡献者、评估安全边界与发布门禁的开发者
>
> 相关文档：
> [`roadmap.md`](roadmap.md)、[`development.md`](development.md)、[`release.md`](release.md)、[`release-setup.md`](release-setup.md)、
> [`design/ledger-design.md`](design/ledger-design.md)、[`design/backend-architecture.md`](design/backend-architecture.md)、
> [`design/upload-safety-design.md`](design/upload-safety-design.md)、[`design/card-detection-design.md`](design/card-detection-design.md)、
> [`design/fast-skip-design.md`](design/fast-skip-design.md)、[`design/verify-card-design.md`](design/verify-card-design.md)、
> [`design/webdav-backend-design.md`](design/webdav-backend-design.md)、[`design/docker-deployment-design.md`](design/docker-deployment-design.md)、
> [`design/pypi-distribution-design.md`](design/pypi-distribution-design.md)

---

## 1. 定位与威胁模型

本文件是 2026-12-19 本地静态安全审计对应工作包的**最终安全基线**：SEC-01～SEC-14 已全部完成，S0/S1/S2 全部收尾。审计原始报告与逐轮评审过程记录仅保存在本地 `docs/dev/archive/`，不纳入版本控制，也不作为当前验收证据；当前行为与安全边界以本文件、对应设计文档与用户文档为准。

阶段划分：

- **S0**：直接影响本机执行、本地文件越界、root 信任边界或发布供应链（SEC-01～SEC-04）；
- **S1**：核心加固，中危问题与高频攻击面（SEC-05～SEC-12）；
- **S2**：纵深防御与健壮性加固（SEC-13、SEC-14）。

威胁模型：SD 卡/本地目录中的文件名、EXIF/容器内容、NAS 上已有文件名、远端 SFTP/WebDAV 服务端响应均视为不可信输入；被攻陷的 NAS 不等于可信备份证明；本机共享目录、缓存、日志、outbox、配置不能假设单用户安全；错误配置应安全失败或显式告警，而不是静默降级。

---

## 2. 总览

各项均已完成；「主要落点」为代码位置，实现细节与验收记录见对应设计文档和 [`test-plans/`](test-plans/README.md)。

| ID | 阶段 | 主题 | 主要落点 |
|---|---|---|---|
| SEC-01 | S0 | SFTP 批处理命令注入与文件名输入校验 | `core/filenames.py`、`media/`、`target/sftp.py`、`sync/cache.py` |
| SEC-02 | S0 | 账本拉取路径穿越、远端列表解析与 `host_id` 校验 | `ledger/client.py`、`target/sftp.py`、`storage/journal.py` |
| SEC-03 | S0 | 自动挂载 root helper 与安装脚本信任边界 | `systemd/`、`app/system.py`、`platforms/mounting.py`、`scripts/` |
| SEC-04 | S0 | CI/发布供应链固定与最小权限 | `.github/workflows/`、`pyproject.toml`、`.pre-commit-config.yaml` |
| SEC-05 | S1 | 账本完整性、事件 schema 与 outbox 原子性 | `ledger/client.py`、`storage/ledger_store.py`、`core/events.py`、`sync/card_verify.py` |
| SEC-06 | S1 | 本地敏感文件权限、配置原子写、锁与临时文件 | `core/fsutil.py`、`storage/`、`app/config.py`、`platforms/locking.py` |
| SEC-07 | S1 | SSH/WebDAV 校验、凭据处理与探测工具 | `app/runtime.py`、`target/sftp.py`、`target/webdav.py`、`devtools/probes/webdav_probe.py` |
| SEC-08 | S1 | 外部命令、挂载与脚本参数加固 | `target/local.py`、`source/detector.py`、`platforms/`、`scripts/` |
| SEC-09 | S1 | Docker 工作流权限、构建上下文与镜像固定 | `Dockerfile`、`.dockerignore`、`.github/workflows/docker.yml`、`docker/` |
| SEC-10 | S1 | 媒体/网络不可信输入资源上限 | `media/exif.py`、`media/heif.py`、`target/webdav.py`、`storage/journal.py` |
| SEC-11 | S1 | 文件名跨平台清洗与终端/日志控制字符转义 | `core/filenames.py`、`cli/`、`app/logging.py`、`platforms/` |
| SEC-12 | S1 | 快速跳过与 `verify-card` 信任边界 | `sync/fastskip*.py`、`storage/sqlite.py`、`storage/manifest.py`、`sync/card_verify.py` |
| SEC-13 | S2 | 数值解析、watch 信号与 Windows 脚本健壮性 | `app/config_parsers.py`、`app/watch*.py`、`cli/parser_common.py`、`devtools/smoke/windows/` |
| SEC-14 | S2 | Docker Compose、发布标签与文档/验收收尾 | `.github/workflows/`、`docker/compose.example.yaml`、`docs/` |

---

## 3. 各项最终安全边界

### SEC-01 SFTP 批处理命令注入与文件名输入校验

- 统一文件名校验：拒绝控制字符、代理项、路径分隔符、双引号、反斜杠、glob 通配符与 `..` 段；Windows 非法可打印字符替换 `_`、保留设备名前加 `_`、清理尾随空格/点，按 UTF-8 字节截断并保留扩展名；扫描、重命名、缓存与 SFTP 入口统一复用。
- SFTP 上传统一使用 `sftp put`，批处理路径严格校验并引用，移除远端 shell `scp` 路径；`list_files` 使用 NUL 分隔严格解析。
- 设计与用户可见行为见 [`design/upload-safety-design.md`](design/upload-safety-design.md)、[`design/backend-architecture.md`](design/backend-architecture.md) 与 [`../user/troubleshooting.md`](../user/troubleshooting.md)；旧版含不安全路径事件的兼容边界见 SEC-05。

### SEC-02 账本路径穿越、远端列表解析与 `host_id` 校验

- 账本路径统一校验为规范 POSIX 相对路径：拒绝绝对路径、空段、`.`/`..`、NUL、反斜杠与控制字符/代理项，段名 ≤255 字节；普通/严格/只读拉取一致执行，本地镜像、临时文件、outbox 与推送目标做包含性检查。
- SFTP `list_files` 严格解析 NUL 分隔三元组并拒绝非法路径/字节/U+FFFD；`host_id` 限制为 `[A-Za-z0-9._-]{1,64}` 且非 `.`/`..`，配置、本地文件、journal、outbox、上传临时前缀与 run_id 均防御性校验；非法旧 `host_id` 重新生成时明确告警，旧镜像/outbox/journal 不自动迁移。
- 路径校验与信任边界细节见 [`design/ledger-design.md`](design/ledger-design.md)。

### SEC-03 自动挂载 root helper 与安装脚本信任边界

- root helper 安装为 `/usr/libexec/nas-photosync/nas-photosync-udev-helper`（root 所有 0755，系统 Python 隔离执行），drop-in 使用干净 PATH，不再执行用户可写 venv/项目目录代码；系统命令使用绝对路径与最小环境。
- 模板渲染拒绝控制字符、转义 `%`，临时文件使用 `mkstemp` 并原子替换；安装/卸载/诊断脚本校验脚本目录与父目录链属主/写权限，特权命令使用绝对路径；旧不安全 drop-in 自动迁移并保留 `.bak.<时间戳>`，安全自定义保留。
- 加固后已在无头 Linux 实机完成 root 自动挂载复验（安装权限、安全拒绝路径、真实相机卡只读挂载、完整 udev 服务生命周期与卸载清理），结论通过；旧 drop-in 迁移与源码脚本路径由自动化测试保证。automount 设计与验收入口见 [`design/card-detection-design.md`](design/card-detection-design.md) 的 `--automount` 与验收入口章节，`system` 命令设计见 [`design/pypi-distribution-design.md`](design/pypi-distribution-design.md)。

### SEC-04 CI/发布供应链固定与最小权限

- Actions 固定 40 位 commit SHA 并由 Dependabot 人工审核更新；`twine`、`uv_build` 锁定，CI/发布统一 `--locked` 与 `uv build --no-build-isolation`；运行时依赖声明兼容上界并锁定哈希；pre-commit hook `rev` 固定 SHA。
- 发布 workflow 限制发布事件、校验 tag 祖先与版本一致，`SHA256SUMS` 独立产物在上传前复核；构建与发布 job 最小权限分离。
- environment 审批、分支/tag 保护与签名属于仓库外部设置，操作要求见 [`release-setup.md`](release-setup.md) §3，设计理由见 [`design/pypi-distribution-design.md`](design/pypi-distribution-design.md) §6；发布 workflow 已随 0.8.0（2026-12-20）、0.9.0（2026-12-21）、0.9.1（2026-12-22）、0.10.0（2026-12-24）与 0.11.0（2027-01-01）的 TestPyPI 演练、正式 PyPI/GHCR 发布与 SSH 签名 tag 完成线上验证。

### SEC-05 账本完整性、事件 schema 与 outbox 原子性

- `LedgerEvent` 严格校验字段类型/范围/路径与事件一致性；存储层跳过非法事件并汇总告警，严格模式失败；`next_rev` 达到上限抛出 `RevisionLimitError` 由调用方安全处理。
- outbox 采用同目录临时文件 + fsync + replace 原子写入；推送前严格整段解析，截断/非法段保留不推送；拉取/镜像/边车校验摘要，普通拉取告警跳过，严格拉取（含 `verify-card`）强制校验并忽略 `verify_segments: false`。
- 决策：不引入哈希链/签名/HMAC，保持 V2 多主机写入兼容；同目录边车可被同一写权限者替换，被攻陷 NAS 不构成可信备份证明，建议 NAS ACL 按 host 隔离。见 [`design/ledger-design.md`](design/ledger-design.md)。

### SEC-06 本地敏感文件权限、配置原子写、锁与临时文件

- `core/fsutil.py` 提供安全原语：私有目录 0700、文件 0600、`O_NOFOLLOW`/`O_CLOEXEC`/`O_EXCL`、fstat 身份校验、mkstemp 原子写、无符号链接遍历与可信根语义；日志、SQLite、manifest、缓存、journal、outbox、配置、锁文件统一收紧。
- 配置 `--force` 先成功写临时文件再替换，失败保留原配置；锁文件 fd 校验与 `fchmod`；LocalBackend 逐段路径约束、拒绝符号链接与越界；源文件、直传与 WebDAV 使用已校验 fd 并复核 inode/size/mtime；`ledger export` 流式、0600 原子写入与符号链接防护。
- 已知边界：Windows 无 `O_NOFOLLOW` 时使用 lstat/fstat 身份复核；exFAT/FAT 无稳定 inode 时退化为 lstat 预检。见 [`design/upload-safety-design.md`](design/upload-safety-design.md)、[`design/ledger-design.md`](design/ledger-design.md)。

### SEC-07 SSH/WebDAV 校验、凭据处理与探测工具

- `strict_host_key_checking: false` / `batch_mode: false` 在配置构建、doctor 与 watch 预检直接拒绝；非法/空值回退 true 并告警；host/username/port 严格校验；ControlPath 使用用户私有目录。
- WebDAV URL 错误统一脱敏；密码文件以 `O_RDONLY|O_NOFOLLOW|O_NONBLOCK` 打开并做 fstat 权限/属主校验；`webdav_probe.py` TLS 校验失败即 FAIL 且不发送凭据，仅显式 `--insecure` 可跳过，HTTP 需显式 `--allow-insecure-http`，输出控制字符转义。
- 见 [`design/backend-architecture.md`](design/backend-architecture.md)、[`design/webdav-backend-design.md`](design/webdav-backend-design.md)。

### SEC-08 外部命令、挂载与脚本参数加固

- 移除 `LocalBackend.run_shell(shell=True)`；本地/远端 exiftool 使用 argv 列表、绝对路径与 `--` 并校验 `photo_root`；挂载/卸载/findmnt/lsblk 固定绝对路径并校验挂载点与候选可移动设备，避免误卸系统目录；SFTP 远端 shell 使用绝对 POSIX 路径 + `--`；通知/音频命令与导出脚本同步加固。
- 自动挂载根归 root/helper 所有 0711，挂载点 helper 0700，目录 fd 校验与 mount 前 inode 复核，挂载选项含 `uid/gid/umask=077`，服务退出后自动清理 helper 创建的挂载点。
- 已知边界：未启用服务级 `PrivateMounts`；detector 卸载候选校验不复用 `ID_DRIVE_FLASH_SD=1` 回退（fail-closed）。加固后实机复验结论见 SEC-03，设计与边界见 [`design/card-detection-design.md`](design/card-detection-design.md) 的 `--automount` 章节。

### SEC-09 Docker 工作流权限、构建上下文与镜像固定

- `docker.yml` 顶层仅 `contents: read`，publish 单独 `packages: write`，smoke 无凭据；`Dockerfile` 固定 python/uv 多架构 index digest，`uv sync --locked --no-dev --no-editable`，`/app` root 不可写；`.dockerignore` 对齐 `.gitignore`。
- Compose 启用 `read_only`、`cap_drop: ALL`、tmpfs；`check-docker-image.py` 在无网络、丢弃全部 capability、只读根文件系统与 `no-new-privileges` 的隔离容器中检查镜像。
- 已知边界：未触发线上 Actions 长跑，未在真实 NAS 复跑只读 Compose 长跑；apt 未引入 snapshot。见 [`design/docker-deployment-design.md`](design/docker-deployment-design.md)。

### SEC-10 媒体/网络不可信输入资源上限

- EXIF 有界读取（2 MiB）、禁用缩略图并捕获异常；HEIF 限制 Exif item 数量、大小预算与 extent 边界；journal、账本导出/本地段、outbox 与边车设置大小/行数/行宽上限。
- WebDAV 响应流式有界读取，拒绝 DTD/ENTITY 且仅接受 UTF-8 XML，GET 校验编码并使用原始字节计数，HEAD 不读 body；SFTP 有界 `read_text` 与带上限的流式 `download_file` 超限即终止子进程；远端单文件 32 GiB 硬上限超限安全失败不截断。
- 不新增 `defusedxml`。见 [`design/media-support.md`](design/media-support.md)、[`design/webdav-backend-design.md`](design/webdav-backend-design.md)。

### SEC-11 文件名跨平台清洗与终端/日志控制字符转义

- 统一文件名清洗与多字节扩展名截断；控制字符/代理项/格式字符转义覆盖 CLI 人类与 JSON 输出、udev/mounting helper 与日志；`SafeFormatter` 转义异常与堆栈，EXIF/GPS 敏感字段过滤且异常日志只记录类型。
- 日志异常换行转义为可见 `\n`（可读性权衡已文档化）；独立 mounting helper 因不可导入包模块保留最小转义实现。见 [`design/upload-safety-design.md`](design/upload-safety-design.md)、[`design/media-support.md`](design/media-support.md)。

### SEC-12 快速跳过与 `verify-card` 信任边界

- L0/quick 仅信任带合法 `verified_ts` 的清单条目；`fast_skip.verified_ttl_days` 默认 0、非负、上限 36500 天，未来时间无效；清单/SQLite/边车/父目录权限属主异常检测、告警与降级。
- 不可信缓存持久化标记并隔离重建：删除旧数据库/WAL/SHM/-journal，按受控 schema 重建并核对 SQLite 内部对象精确白名单；不可信清单隔离重建为空清单并持久化状态，同步/暂存/哈希/清单同步受信任约束。
- `verify-card` 输出 `remote_content_not_hashed` 区分远端大小确认与内容哈希确认，新增 `manifest_permissions_untrusted` / `ledger_cache_permissions_untrusted`；`--quick`/`--offline` 最高 `likely_safe`。同用户或被攻陷 NAS 仍为已知边界，由滚动校验、全量哈希与 full `verify-card` 兜底。见 [`design/fast-skip-design.md`](design/fast-skip-design.md)、[`design/verify-card-design.md`](design/verify-card-design.md)。

### SEC-13 数值解析、watch 信号与 Windows 脚本健壮性

- 配置与 CLI 数值统一有限值/溢出/布尔/范围校验（10 年秒数、32 位整数上限），watch 配置纳入 `loop_interval_sec` / `removed_settle_sec`；`_parse_size`、audit nice/ionice 安全解析。
- watch 等待改为最长 0.25 秒分段可中断休眠，信号处理器仅设停止标志，日志移出处理器；SIGTERM 退出 0、SIGINT 退出 130。
- Windows setup 脚本拒绝换行/控制字符并校验端口、转义 YAML 参数；PowerShell 动态测试在无 pwsh 环境跳过，静态契约由测试覆盖。见 [`design/watch-mode-design.md`](design/watch-mode-design.md)。

### SEC-14 Docker Compose、发布标签与文档/验收收尾

- Docker 标签使用 `type=pep440` + `flavor: latest=auto`，预发布只发布明确 tag；publish 启用 provenance（`mode=max`）与 SBOM；Compose 增加 `pids_limit: 256`。
- publish 增加 `fetch-depth: 0`、`origin/master` 祖先校验与 `check-version.py --expect`；[`release.md`](release.md) 纳入 S0/适用安全项发布门禁。见 [`design/docker-deployment-design.md`](design/docker-deployment-design.md)。

---

## 4. 验收与维护要求

- 全量门禁通过：测试与行/分支覆盖率门禁、ruff check / format、mypy、docstrings、Windows 兼容性静态检查、文档链接与元数据/路径引用检查、`mkdocs build --strict`、pre-commit 全 hook、shellcheck、脚本/供应链/Docker 资产测试、`docker compose config --quiet` 与版本一致性检查；命令见 [`development.md`](development.md) §2.3 与 [`release.md`](release.md) §3，本文件不记录具体测试数量与覆盖率数字。
- 加固后功能冒烟（真实 SD 卡 + NAS 隔离目录）已完成：SFTP 全量同步、快速跳过、`verify-card`、`audit --hash`、篡改边车检测、不可信缓存降级、Local 与 WebDAV 后端、watch 信号与锁行为；SEC-03/SEC-08 加固后的 root 自动挂载实机复验通过（见 SEC-03）。实机验收步骤与结果见 [`test-plans/`](test-plans/README.md)，历史过程记录保存在本地 `docs/dev/archive/`。
- 维护要求：修改安全边界、用户可见拒绝/权限行为或发布流程时，同步更新对应 `design/*-design.md`、`docs/user/` 中英镜像与 [`release.md`](release.md)；Windows 实机 PowerShell 脚本等未覆盖边界保持透明记录。
