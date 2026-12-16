# fnOS WebDAV 实机验收测试计划

> 文档类型：实机验收测试计划
> 状态：待执行（Phase 0 探测已完成，Phase 2–4 已通过本地 fake 服务端测试）
> 最后更新：2026-12-16
> 读者：执行 fnOS WebDAV 验收的维护者
> 相关文档：
> [`../design/webdav-backend-design.md`](../design/webdav-backend-design.md)（设计与已知限制）、
> [`../design/backend-architecture.md`](../design/backend-architecture.md)（能力模型）、
> [`../../user/configuration.md`](../../user/configuration.md)（用户配置）、
> [`../../user/commands.md`](../../user/commands.md)（命令与退出码）、
> [`../../README.md`](../../README.md)（文档索引）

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

### A. 安装与基础诊断

- [ ] A1. 基础安装（无 extra）运行 `--help`、`config init --profile client-webdav`、
      `doctor --offline` 正常；使用 WebDAV 后端执行命令时提示安装
      `nas-photosync[webdav]` 且退出码非零、无 traceback。
- [ ] A2. 安装 `nas-photosync[webdav]` 后 `httpx` 可用；`config init` 模板可生成。
- [ ] A3. `doctor --offline` 检查 `destination_backend`、`webdav_config`、
      `webdav_extra`、`webdav_tls` 均符合预期；错误密码文件权限或缺失
      `ca_file` 时给出 error/warning。
- [ ] A4. 在线 `doctor` 返回可达；故意使用错误密码时返回不可达/认证原因
      （包含脱敏状态码，不泄露密码），退出码非零。

### B. 首次同步与快速跳过

- [ ] B1. 在隔离测试目录准备小批量 JPG / RAW / 视频（建议 2–3 张），执行
      `watch` 或 `sync`，首次同步成功，照片落在 `/WebDAVTest/Photos`，账本段
      落在 `/WebDAVTest/Ledger/<host_id>/`，`.temp` 无残留。
- [ ] B2. 对同一张卡再次同步，快速跳过生效，无重复上传和重复账本事件。
- [ ] B3. 分别验证 `transfer.verify.mode: size` 与 `hash`：`hash` 会额外
      流式下载临时文件计算 SHA-256；校验失败不产生最终照片或账本事件。

### C. 冲突与不覆盖

- [ ] C1. 预先在最终路径放入相同内容，再上传同名同内容照片：复用已有文件
      （`existing`），不覆盖，临时文件被删除。
- [ ] C2. 预先放入同名但内容不同（优先使用相同大小不同内容）的照片：生成
      `__<hash8>` 后缀新文件，原文件字节与大小保持不变。
- [ ] C3. 服务端 `MOVE Overwrite: F` 目标存在返回 412 的行为符合预期（Phase 0
      已探测）；确认放置前存在性预检查生效，任何路径都不使用覆盖式放置最终照片。
- [ ] C4. 检查最终目录无 `.temp` 残留；临时文件名包含 `<host_id>-<run_id>-`
      前缀且不跟随月度子目录。

### D. 中断、清理与恢复

- [ ] D1. 模拟上传中断（断网、取消进程或断开 WebDAV 会话），确认最终目录没有
      半成品文件，账本未写入该照片。
- [ ] D2. 重新同步，确认 journal 精确清理或 `.temp` 过期清理生效；`cleanup_stale_temp`
      只删除有可解析 mtime 且超过阈值的旧临时文件。
- [ ] D3. 上传中途改变本地文件（或模拟本地快照变化）时，最终放置前失败并清理
      临时文件。

### E. 账本、核验与对账

- [ ] E1. `ledger pull` / `status` 推送与拉取账本，`.sha256` 边车校验通过；
      父目录 `<host_id>` 自动创建。
- [ ] E2. 严格拉取（`verify_segments: true`）成功；人工破坏测试目录中的边车
      或段内容后严格拉取失败且明确报错（测试后恢复测试数据或清理测试目录）。
- [ ] E3. `verify-card` 与 `reconcile` 正常使用递归 `PROPFIND Depth: 1`
      列目录并跳过顶层 `.temp`。
- [ ] E4. 将同一组照片/账本目录由 `sftp` 与 `webdav` 交替访问，确认账本格式
      与照片布局兼容，无重复上传或账本损坏。

### F. 审计与不支持能力

- [ ] F1. `audit`（不带 `--hash`）正常输出。
- [ ] F2. `audit --hash` 通过流式 GET 计算远端照片 SHA-256，缺失/内容变化/
      未登记统计正确；记录带宽代价与耗时轮廓（脱敏）。
- [ ] F3. `audit --hash --adopt` 在 WebDAV 后端下入口直接拒绝，打印清晰错误
      （提示使用 `local` 或 `sftp`）并返回非零退出码，不访问 NAS。
- [ ] F4. `ledger import --from-nas` 同样在入口被拒绝并返回非零退出码；不产生
      任何远端写操作。

### G. 安全失败与错误处理

- [ ] G1. 错误密码：认证失败映射为认证错误，不写账本，不泄露密码。
- [ ] G2. 错误 URL / 端口 / 路径前缀：连接失败或重定向被拒绝，不静默成功。
- [ ] G3. 证书错误：
      - 未信任 `ca_file` 时 TLS 校验失败；
      - 信任 `ca_file` 但未设置匹配的 `tls_server_name`（证书 SAN 不含 URL IP）
        时主机名校验失败；
      - 方案 A（`ca_file` + `tls_server_name`）成功；
      - `verify_tls: false` 可用但产生告警（仅验证降级行为）。
- [ ] G4. 明文 HTTP：未设置 `allow_insecure_http: true` 时配置阶段拒绝；
      显式开启后可运行并产生告警（仅测试目录）。
- [ ] G5. 向无权限目录写入：403 映射为权限错误，上传安全失败，不写账本。
- [ ] G6. 不使用 `OPTIONS Allow` 头推断能力；确认服务端未声明的方法不影响实际
      PUT/MKCOL/GET/HEAD/MOVE 行为。

### H. 大文件与资源表现

- [ ] H1. 上传较大视频（例如数百 MiB–数 GiB），观察客户端内存保持有界、
      上传成功后远端大小与 SHA-256 一致。
- [ ] H2. 对该大文件执行 `verify.mode: hash`、冲突复用或 `audit --hash`，
      确认下载哈希也采用流式处理，内存无线性增长。
- [ ] H3. 上传超时/失败后临时文件清理符合预期；超时结果不误报成功。

### I. CLI 与退出码

- [ ] I1. 缺少 `webdav` extra 时各命令返回 2 且无 traceback（`sync`、`watch`、
      `status`、`ledger pull`、`audit`、`doctor` 等）。
- [ ] I2. `watch` 预检在缺少 extra 或 WebDAV 离线配置非法（如密码文件缺失）
      时拒绝启动并返回 2。
- [ ] I3. 在线 `doctor --json` 输出合法 JSON，状态与脱敏原因正确。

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
  F1 ... F4:
  G1 ... G6:
  H1 ... H3:
  I1 ... I3:
未通过项与修复：
已知限制与备注：
```

---

## 5. 验收结论（待实机执行后回填）

- 执行状态：待执行（2026-12-16 仅完成 Phase 0 探测与本地 fake 服务端验证）。
- 已确认项：见设计文档 [`../design/webdav-backend-design.md`](../design/webdav-backend-design.md)
  第 2、6、7、13 节的 Phase 0 脱敏探测记录。
- 待确认项：实际入口 URL 是否带路径前缀、自签证书续期/更新后的 `ca_file`
  维护流程、大文件实机吞吐轮廓。
- 未通过项：暂无（尚未执行）。
