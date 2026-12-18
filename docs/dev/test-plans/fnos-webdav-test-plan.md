# fnOS WebDAV 实机验收测试计划

> 文档类型：实机验收测试计划
> 状态：已执行（2026-12-16 fnOS 隔离测试目录；已补充真实 SD 卡 L0/L1 快速跳过、错误凭据与 21 GiB 级测试；第 3 节已勾选实测通过项，少量条件性未覆盖项见第 5.2 节，部署说明见第 5.3 节）；2026-12-18 客户端导入/采纳路径变更由自动化覆盖，fnOS 实机复测待补（见第 5.2 节）
> 最后更新：2026-12-18
> 读者：执行 fnOS WebDAV 验收的维护者
> 相关文档：
> [`../design/webdav-backend-design.md`](../design/webdav-backend-design.md)（设计与已知限制）、
> [`../design/backend-architecture.md`](../design/backend-architecture.md)（能力模型）、
> [`../../user/configuration.md`](../../user/configuration.md)（用户配置）、
> [`../../user/commands.md`](../../user/commands.md)（命令与退出码）、
> [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)（文档索引）

---

## 1. 目的与范围

在 fnOS 实机上验证原生 WebDAV 后端（`nas-photosync[webdav]`）的照片上传、
校验、不覆盖冲突处理、账本同步、审计、诊断与错误安全失败，并确认与既有
`local` / `sftp` 行为兼容。

本测试计划只记录通用步骤与脱敏结论；不得把真实 NAS IP、用户名、密码、
测试根路径、证书指纹/私钥或本地配置写入仓库、日志或提交历史。文档示例
统一使用 `192.168.1.10`、`nas-host`、`your-nas-user` 等占位值。

---

## 2. 前置条件与隔离约束

- 使用 `nas-photosync[webdav]` 安装；另准备一个未安装 extra 的基础环境做对照；
- 由用户在 fnOS 上限制 WebDAV 暴露范围，验收只使用明确指定的专用测试目录，
  例如逻辑路径 `/WebDAVTest/Photos` 与 `/WebDAVTest/Ledger`；
- 不操作既有照片库或其他目录，不删除测试脚本未创建的文件；
- 密码文件本地创建并以 `0600` 权限保存，输入密码时不回显、不写入配置；
- 默认使用证书方案 A：`verify_tls: true` + `ca_file`（导出的 PEM）+
  `tls_server_name: "nas-host"`（设置为证书 SAN 中的 NAS 主机名）；
- WebDAV 入口 URL 可以是 `https://192.168.1.10:5006` 或带路径前缀的形式，
  以实际暴露地址为准；明文 `http://192.168.1.10:5005` 仅用于显式开启
  `allow_insecure_http: true` 的降级验证；
- 实机期间不修改 NAS 挂载配置、WebDAV 暴露范围或系统证书。

配置模板可先通过以下命令生成，再填写占位值：

```bash
nasphotosync config init --profile client-webdav
chmod 600 ~/.config/nas-photosync/webdav.pass
```

关键配置项：

```yaml
destination:
  backend: webdav
  photos_root: "/WebDAVTest/Photos"
  ledger_root: "/WebDAVTest/Ledger"
  webdav:
    url: "https://192.168.1.10:5006"
    username: "your-nas-user"
    password_file: "~/.config/nas-photosync/webdav.pass"
    verify_tls: true
    ca_file: "~/.config/nas-photosync/nas-root.pem"
    tls_server_name: "nas-host"
    allow_insecure_http: false
    auth: "auto"
    case_sensitive: true
    use_env_proxy: false
```

---

## 3. 验收检查清单

执行时逐项记录：命令、预期、实际结果（脱敏）、是否通过、备注。每项完成后
清理自己创建的测试文件，除非该项明确要求保留以验证恢复。

已执行的实机结果见第 5 节；`[x]` 表示已在 fnOS 实机验证通过，`[ ]` 表示受
现有实机条件限制、未能直接在实机复现，已由自动化测试覆盖并在条目内注明。

### A. 安装与基础诊断

- [x] A1. 基础安装（无 extra）运行 `--help`、`config init --profile client-webdav`、
      `doctor --offline` 正常；使用 WebDAV 后端执行命令时提示安装
      `nas-photosync[webdav]` 且退出码非零、无 traceback。
- [x] A2. 安装 `nas-photosync[webdav]` 后 `httpx` 可用；`config init` 模板可生成。
- [x] A3. `doctor --offline` 检查 `destination_backend`、`webdav_config`、
      `webdav_extra`、`webdav_tls` 均符合预期；错误密码文件权限或缺失
      `ca_file` 时给出 error/warning。
- [x] A4. 在线 `doctor` 返回可达；故意使用错误密码时返回不可达/认证原因
      （包含脱敏状态码，不泄露密码），退出码非零。

### B. 首次同步与快速跳过

- [x] B1. 在隔离测试目录准备小批量 JPG / RAW / 视频（建议 2–3 张），执行
      `watch` 或 `sync`，首次同步成功，照片落在 `/WebDAVTest/Photos`，账本段
      落在 `/WebDAVTest/Ledger/<host_id>/`，`.temp` 无残留。
- [x] B2. 对同一张卡再次同步，快速跳过生效，无重复上传和重复账本事件。
- [x] B3. 分别验证 `transfer.verify.mode: size` 与 `hash`：`hash` 会额外
      流式下载临时文件计算 SHA-256；校验失败不产生最终照片或账本事件。

### C. 冲突与不覆盖

- [x] C1. 预先在最终路径放入相同内容，再上传同名同内容照片：复用已有文件
      （`existing`），不覆盖，临时文件被删除。
- [x] C2. 预先放入同名但内容不同（优先使用相同大小不同内容）的照片：生成
      `__<hash8>` 后缀新文件，原文件字节与大小保持不变。
- [x] C3. 服务端 `MOVE Overwrite: F` 目标存在返回 412 的行为符合预期（Phase 0
      已探测）；确认放置前存在性预检查生效，任何路径都不使用覆盖式放置最终照片。
- [x] C4. 检查最终目录无 `.temp` 残留；临时文件名包含 `<host_id>-<run_id>-`
      前缀且不跟随月度子目录。

### D. 中断、清理与恢复

- [x] D1. 模拟上传中断（断网、取消进程或断开 WebDAV 会话），确认最终目录没有
      半成品文件，账本未写入该照片。
- [x] D2. 重新同步，确认 journal 精确清理或 `.temp` 过期清理生效；`cleanup_stale_temp`
      只删除有可解析 mtime 且超过阈值的旧临时文件。
- [x] D3. 上传中途改变本地文件（或模拟本地快照变化）时，最终放置前失败并清理
      临时文件。

### E. 账本、核验与对账

- [x] E1. `ledger pull` / `status` 推送与拉取账本，`.sha256` 边车校验通过；
      父目录 `<host_id>` 自动创建。
- [x] E2. 严格拉取（`verify_segments: true`）成功；人工破坏测试目录中的边车
      或段内容后严格拉取失败且明确报错（测试后恢复测试数据或清理测试目录）。
- [x] E3. `verify-card` 与 `reconcile` 正常使用递归 `PROPFIND Depth: 1`
      列目录并跳过顶层 `.temp`。
- [x] E4. 将同一组照片/账本目录由 `sftp` 与 `webdav` 交替访问，确认账本格式
      与照片布局兼容，无重复上传或账本损坏。

### F. 审计、导入与采纳

- [x] F1. `audit`（不带 `--hash`）正常输出。
- [x] F2. `audit --hash` 通过流式 GET 计算远端照片 SHA-256，缺失/内容变化/
      未登记统计正确；记录带宽代价与耗时轮廓（脱敏）。
- [x] F3（历史，2026-12-16）：`audit --hash --adopt` 与 `ledger import --from-nas`
      曾在入口直接拒绝并返回非零退出码；2026-12-18 已改为客户端流式扫描，
      原拒绝检查由下面的 F4/F5 取代。
- [ ] F4. `audit --hash --adopt` 在 fnOS 隔离测试目录单次下载候选文件，仅未登记
      路径解析元数据并生成 adopted 事件，审计统计正确（自动化 fake 已覆盖；
      实机待补）。
- [ ] F5. `ledger import --from-nas` 在 WebDAV 下流式下载并生成 adopted 事件；
      403/断连失败不写账本；本地临时文件逐文件清理（自动化 fake 已覆盖；
      实机待补）。

### G. 安全失败与错误处理

- [x] G1. 错误密码：认证失败映射为认证错误，不写账本，不泄露密码。
- [x] G2. 错误 URL / 端口 / 路径前缀：连接失败或重定向被拒绝，不静默成功。
- [x] G3. 证书错误：
      - 未信任 `ca_file` 时 TLS 校验失败；
      - 信任 `ca_file` 但未设置匹配的 `tls_server_name`（证书 SAN 不含 URL IP）
        时主机名校验失败；
      - 方案 A（`ca_file` + `tls_server_name`）成功；
      - `verify_tls: false` 可用但产生告警（仅验证降级行为）。
- [x] G4. 明文 HTTP：未设置 `allow_insecure_http: true` 时配置阶段拒绝；
      显式开启后可运行并产生告警（仅测试目录）。
- [ ] G5. 向无权限目录写入：403 映射为权限错误，上传安全失败，不写账本。
      （现有 fnOS 配置下无法通过 POSIX 权限位诱导 403，由 fake WebDAV 服务端
      自动化测试覆盖，见第 5.2 节）
- [x] G6. 不使用 `OPTIONS Allow` 头推断能力；确认服务端未声明的方法不影响实际
      PUT/MKCOL/GET/HEAD/MOVE 行为。

### H. 大文件与资源表现

- [x] H1. 上传较大视频（例如数百 MiB 至 21 GiB 级），观察客户端内存保持有界、
      上传成功后远端大小与 SHA-256 一致。
- [x] H2. 对该大文件执行 `verify.mode: hash`、冲突复用或 `audit --hash`，
      确认下载哈希也采用流式处理，内存无线性增长。
- [ ] H3. 上传超时/失败后临时文件清理符合预期；超时结果不误报成功。
      （失败清理已由实机 D1/D2/B3 覆盖，超时映射与结果语义由自动化测试覆盖，
      未在实机单独构造网络超时，见第 5.2 节）

### I. CLI 与退出码

- [x] I1. 缺少 `webdav` extra 时各命令无 traceback：`sync`、`watch`、`status`、
      `ledger pull`、`audit` 等返回 2；`doctor` 按既有约定返回 1 并报告
      `webdav_extra` error。
- [x] I2. `watch` 预检在缺少 extra 或 WebDAV 离线配置非法（如密码文件缺失）
      时拒绝启动并返回 2。
- [x] I3. 在线 `doctor --json` 输出合法 JSON，状态与脱敏原因正确。

---

## 4. 记录模板

```text
日期：YYYY-MM-DD
环境：fnOS 版本（脱敏）、Python 版本、nas-photosync 版本、httpx 版本
入口形式：根 URL / 带路径前缀（勾选）
证书方案：方案 A（ca_file + tls_server_name） / 其他
结果：
  A1 ... A4:
  B1 ... B3:
  C1 ... C4:
  D1 ... D3:
  E1 ... E4:
  F1 ... F5:
  G1 ... G6:
  H1 ... H3:
  I1 ... I3:
未通过项与修复：
已知限制与备注：
```

---

## 5. 验收结论（2026-12-16 执行）

- 执行状态：已在 fnOS 实机上执行；使用 WebDAV 暴露的隔离测试根目录，未触碰
  既有照片目录，测试完成后已清理全部远程测试文件和目录并确认测试根目录消失。
- 总体结果：验收检查项全部通过或按预期安全失败；以下场景存在未完全覆盖项。

### 5.1 已通过项

- **A 安装与诊断**：基础安装（无 extra，不含 `httpx`）下 `--help`、`config init
  --profile client-webdav`、`inspect` 正常；WebDAV 命令提示安装 extra 且返回 2
  无 traceback；`doctor` 按既有命令约定返回 1 并在 `webdav_extra` 检查项报告
  error（含安装提示），无 traceback。安装 `[webdav]` extra 后 `httpx` 可用，
  离线与在线 `doctor` 均符合预期，`doctor --json` 输出合法。
- **B 首次同步与校验**：包含 JPG、NEF、MP4 的测试卡首次同步成功（3 个文件），
  二次同步 `uploaded=0` 且无重复账本事件；`verify.mode: hash` 通过流式 GET
  校验成功；故意提供错误期望哈希时校验失败，最终文件不存在且临时文件清理。
  另使用本机读卡器内的真实相机 SD 卡（可靠 `card_id`），将既有卡片清单与账本
  数据复制到隔离测试状态/远端目录：dry-run 与实际同步均得到
  `Fast-skip classification: trusted=1790 (L0=1790, L1=0), candidate=0`，
  `uploaded=0`，远端照片目录与账本均无新增，源卡仅只读访问未改动；测试后已
  清理隔离远端目录。L1 单独场景进一步在隔离清单副本中把该卡全部清单条目的
  relpath 改写为不匹配路径（保留 `content_hash`，使 L0 全部未命中并回退 L1），
  保留账本元数据与真实卡 EXIF 头：dry-run 与实际同步均得到
  `Fast-skip classification: trusted=1790 (L0=0, L1=1790), candidate=0`、
  `uploaded=0`，远端照片/账本无新增，源卡未改动。
- **C 冲突与不覆盖**：同名同内容复用已有文件（`verification=hash`、`existing`）；
  同名同大小不同内容生成 `__<hash8>` 后缀且不修改原文件；直接对已存在目标发
  `MOVE Overwrite: F` 返回 412 且目标内容与临时源文件保持不变；最终目录无
  `.temp` 残留。
- **D 中断、清理与恢复**：强杀同步进程后最终目录无半成品、远端账本无对应事件、
  本地 journal 保留批次信息，`.temp` 残留部分临时文件；下一次同步启动时按
  journal 清理残留并成功上传校验。过期 `.temp` 清理只删除旧文件、保留新文件。
  上传期间修改本地文件 mtime 导致快照检查失败，最终文件不生成且临时文件清理。
- **E 账本、核验与对账**：新本地状态 `ledger pull` 拉取全部段并校验 `.sha256`；
  `status` 计数正确；`verify-card` 全量核验通过（4/4 backed up）；`reconcile`
  发现 4 个文件 present=4/missing=0；篡改独立测试账本的 `.sha256` 边车后严格
  拉取失败并明确报告校验错误。SFTP 后端读取同一组目录与账本：`verify-card`
  通过、二次同步 `uploaded=0`；SFTP 新上传 1 张后 WebDAV `reconcile` 拉取新段并
  识别 5/5，验证双向共享目录兼容。
- **F 审计（2026-12-16 记录，2026-12-18 已变更）**：`audit`、`audit --hash`、
  `audit --hash --media photos` 正常，过滤与缺失/变化/未登记统计正确；当时
  `audit --hash --adopt` 与 `ledger import --from-nas` 在入口被拒绝并返回 2，
  无远端写操作。2026-12-18 起两者改为客户端流式扫描：每个候选文件只下载一次，
  未知路径才解析元数据；fake WebDAV 自动化已覆盖单次下载、403 失败不落账本与
  adopted 事件，fnOS 实机复测见 5.2 节待补项。
- **G 安全失败**：真实用户名 + 错误密码与不存在用户名分别经 90 秒间隔各测试
  一次，均返回 401、无 traceback、输出/日志不包含测试密码，失败后正确凭据仍可
  正常访问且未触发账号锁定；错误端口、错误路径前缀分别映射为连接失败/404 且
  无 traceback；未信任 `ca_file` 与缺少 `tls_server_name` 分别触发自签证书/
  主机名校验失败，方案 A（`ca_file` + `tls_server_name`）通过；
  `verify_tls: false` 产生告警并可用；明文 HTTP 未显式允许时配置拒绝，显式允许
  后可用并产生告警。
- **H 大文件与资源表现**：使用合成大视频验证流式上传、远端大小校验、流式 GET
  SHA-256 与 `audit --hash` 一致性；Python 层峰值分配与进程 RSS 均保持有界，
  未随文件大小线性增长。补充使用 2 GiB 与 21 GiB 合成大文件（直接上传策略 +
  `verify.mode: hash`）完成实际上传、流式哈希校验、远端大小与 SHA-256 复核及
  `audit --hash`；21 GiB 测试中同步与审计进程最大 RSS 约 61–65 MiB，临时文件
  清理干净，远端大小与哈希一致，测试完成后已删除全部远端/本地临时测试文件。
  大文件传输以 21 GiB 级为验证上限，视为通过；更大文件与小时级持续传输复用
  同一流式代码路径，不单独执行实机测试。
- **I CLI 与退出码**：缺失 extra 模拟与真实基础安装下各命令无 traceback；
  `watch` 对缺失密码文件的非法离线配置在预检阶段拒绝并返回 2；在线
  `doctor --json` 正常。

### 5.2 条件性未覆盖项与说明

以下项目受 fnOS 现有实机条件限制，未能在实机直接复现或构造，已由自动化测试
覆盖，不阻塞验收：

- **G5 HTTP 403 权限拒绝**：实测将隔离测试目录改为 0555 后 WebDAV 服务仍可
  写入与创建子目录（服务权限较高），现有配置下无法通过普通 POSIX 权限位诱导
  403；403 映射由 fake WebDAV 服务端自动化测试覆盖，未修改 NAS 的 WebDAV
  共享权限设置。
- **C 非合规服务端忽略 `Overwrite: F`**：真实 fnOS 服务端按规范返回 412 且放置
  前预检查生效；模拟服务端忽略 `Overwrite: F` 的场景仅由 fake WebDAV 服务端
  测试覆盖。
- **H3 上传超时故障注入**：失败后临时文件清理与安全失败已由实机 D1/D2/B3
  覆盖；超时映射与不误报成功由 fake WebDAV 服务端自动化测试覆盖，未在实机
  单独构造网络超时。
- **F4/F5 WebDAV 客户端导入/采纳实机复测**：2026-12-18 补齐客户端流式下载
  路径时无法访问 NAS 网络，仅由 fake WebDAV 自动化测试覆盖；恢复 NAS 访问后
  需在隔离测试目录补做 `audit --hash --adopt` 与 `ledger import --from-nas`，
  验证单次下载、元数据解析、403/断连失败不写账本与本地临时文件清理。

### 5.3 部署注意事项（非验收阻断项）

以下事项属于实际部署和运维选择，不影响本次验收结论：

- **入口 URL 路径前缀**：后端与自动化测试已覆盖带路径前缀的 URL；本次探测与
  实机验收使用根 URL。实际部署若采用带路径前缀的入口，按用户配置文档填写
  并参考排障说明即可，无需追加功能验收。
- **自签证书续期后的 `ca_file` 维护**：证书续期或重新生成后需重新导出 PEM 并
  更新 `ca_file`，用户文档已给出运维说明。若使用 SAN 包含当前访问主机名的
  自定义证书可省略 `tls_server_name`；无法维护 `ca_file` 时也可显式使用
  `verify_tls: false`（产生告警、降低安全性）。这些均为可选部署方式，不是
  实现前置条件，也不影响方案 A 的验收结论。
