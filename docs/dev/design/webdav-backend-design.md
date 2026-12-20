# 原生 WebDAV 后端设计

> 文档类型：功能设计
> 状态：已实现并完成 fnOS 实机验收（2026-12-16）；客户端导入/采纳于 2026-12-18 补齐，2026-12-19 完成 F4/F5 与路径前缀、并发 MOVE、上传超时、容器 WebDAV、403 权限拒绝补充实机复测（少量条件性未覆盖项与部署注意事项见测试计划）
> 最后更新：2026-12-20
> 读者：实现、测试、文档与验收原生 WebDAV 后端的维护者
> 相关文档：
> [`backend-architecture.md`](backend-architecture.md)（后端契约与能力模型）、
> [`upload-safety-design.md`](upload-safety-design.md)（不覆盖与校验语义）、
> [`ledger-design.md`](ledger-design.md)（账本不变量）、
> [`pypi-distribution-design.md`](pypi-distribution-design.md)（可选依赖与分发）、
> [`../architecture.md`](../architecture.md)（分层与依赖方向）、
> [`../development.md`](../development.md)（开发与测试约定）、
> [`docs/README.md`](https://github.com/muziing/nas-photosync/blob/master/docs/README.md)（文档索引）

---

## 1. 背景与目标

已有目标后端为 `local` 与 `sftp`。部分 NAS（尤其是家用 NAS 和 fnOS）提供
WebDAV 入口，但没有开放 SSH/SFTP，或者在客户端上配置系统挂载不方便。本设计
新增第三个原生后端 `webdav`，直接通过 HTTP/HTTPS 使用 NAS 的 WebDAV 服务
完成照片上传、账本同步、核验与审计。

WebDAV 已覆盖“NAS 不支持或不想开启 SSH”的使用场景；原生 SMB/FTP 后端经评估
不再开发（成本高、收益低），SMB/NFS 继续由操作系统挂载后使用 `local`。

目标：

- 完整实现现有 `TargetBackend` 契约，并如实声明能力；
- 作为可选扩展分发：`nas-photosync[webdav]`，基础安装不引入 HTTP 客户端
  依赖；
- 默认强制 HTTPS 与证书校验，支持自签证书的显式信任配置；
- 大文件上传、下载哈希均采用流式处理，不把整文件读入内存；
- 无远端 shell 时，`ledger import --from-nas` 与 `audit --hash --adopt` 通过
  `list_files` + 流式下载到本地临时文件完成客户端哈希与元数据解析；
- 与 `local` / `sftp` 共用相同的照片布局、账本格式与账本语义；
- 在 fnOS（`http://192.168.1.10:5005` / `https://192.168.1.10:5006`）
  上完成实机探测与验收。

非目标：

- 不做 WebDAV 挂载、FUSE 或把 WebDAV 伪装成本地目录；
- 不做多卡并发、跨主机锁或 claim；
- 不依赖 WebDAV 私有扩展（Nextcloud chunked upload、`OC-Checksum` 等）；
- 不支持远端 shell、远端 `exiftool` 或远端 `sha256sum`；
- 不拆独立发行包；
- 不改变 `local` 与 `sftp` 的既有行为，也不在默认 Docker 镜像中启用额外依赖。

---

## 2. 已确认决策

| 决策项 | 结论 |
|---|---|
| 依赖分发方式 | 使用可选依赖 `nas-photosync[webdav]`，不拆独立包；可选依赖为 `httpx` |
| HTTP 客户端 | 使用 `httpx`（BSD 许可，与项目 GPL-3.0-or-later 兼容） |
| 密码存储 | 仅从 `password_file` 读取，不把密码写入 YAML；使用 `O_NOFOLLOW` + `fstat` 安全打开并校验普通文件、属主与权限，POSIX 下文件权限包含 group/other 位（非 `0600`）或属主不符时直接报错，要求 `chmod 600`；拒绝符号链接；Windows 跳过 POSIX 权限位检查 |
| 明文 HTTP | 默认拒绝 `http://`；必须显式配置 `allow_insecure_http: true` 才允许运行 |
| 环境代理 | 默认 `use_env_proxy: false`，避免局域网 NAS 请求误走系统/Clash 代理 |
| 冲突复用 | 接受通过流式 `GET` 下载目标文件并本地计算 SHA-256；保持上传引擎现有语义 |
| 审计与导入 | `audit --hash` 支持流式下载计算；`audit --hash --adopt` 与 `ledger import --from-nas` 采用客户端扫描：单次下载计算哈希并解析元数据，需要本地临时磁盘空间 |
| 原子不覆盖 | 实机实测 `MOVE Overwrite: F` 通过后声明 `atomic_no_overwrite=true`；放置前增加存在性预检查；保留服务端 MOVE 原子性的已知限制说明 |
| 认证方式 | 实机只声明 Basic；`auth: auto` 协商兼容 Basic/Digest（Phase 0 实测为 Basic） |
| 原子移动 | 实机实测 `MOVE Overwrite: F` 目标存在返回 412 且原文件不变，`Overwrite: T` 返回 204；确认声明 `atomic_no_overwrite=true` |
| 自签证书 | 已确认采用方案 A：`verify_tls: true` + `ca_file` + `tls_server_name`（证书 SAN/CN 中的 NAS 主机名，示例 `nas-host`）；若后续导入 SAN 包含当前 IP 的证书，可省略 `tls_server_name` 并仍使用 `ca_file` |
| 实机测试隔离 | 实机环境无专用测试路径；由用户限制 WebDAV 暴露范围，探测与验收只操作显式指定的测试目录，不触碰既有照片库 |

---

## 3. 现有契约与消费点

新增后端不能只实现上传函数。当前代码中与目标端相关的真实消费点如下：

| 消费点 | 使用的方法/能力 | WebDAV 实现要点 |
|---|---|---|
| `UploadEngine` 上传 | `ensure_dir`、`upload`、`remote_size`、`sha256`、`place_no_overwrite`、`delete_file`、`cleanup_stale_temp` | 流式 PUT、临时文件、MOVE 不覆盖、下载回算哈希 |
| `UploadEngine` 冲突复用 | 最终名已存在时始终调用 `sha256` 比较内容 | 无服务端哈希，必须流式下载目标文件 |
| `UploadEngine` 能力预检 | `capabilities.atomic_no_overwrite`、`probe_writable`、`check_known_host` | 能力如实声明；可写性通过 WebDAV 权限集推断 |
| 账本 `LedgerClient` | `ensure_dir`、`exists`、`list_files(suffix=".jsonl")`、`read_text`、`write_text_atomic`、`.sha256` 边车 | 递归列目录；PUT 临时文件 + `MOVE Overwrite: T`；自动创建父子目录 |
| `verify-card` / `reconcile` | 递归 `list_files`、`capabilities.case_sensitive` | `PROPFIND Depth: 1` 逐层遍历；大小写能力可配置 |
| `audit --hash` | `hash_files` | 支持：流式 GET 逐文件计算；先按元数据过滤再下载 |
| `audit --hash --adopt` / `ledger import --from-nas` | `list_files`、`download_file`、媒体解析 | 无远端 shell：逐个流式下载到本地临时文件，客户端计算 SHA-256 并解析 EXIF/容器时间；`audit --hash --adopt` 仅对未知路径解析元数据且单次下载 |
| `doctor` | `test_connection`、配置与路径检查 | 增加 WebDAV 配置、密码文件、证书与在线连接检查 |
| 上传预检 | `transfer.require_atomic_rename` 与 `TargetCapabilities` | WebDAV 依赖服务端 MOVE 支持；不支持时安全失败 |

---

## 4. 可选依赖与打包设计

### 4.1 依赖声明

在 `pyproject.toml` 中增加：

```toml
[project.optional-dependencies]
webdav = ["httpx>=0.29,<1"]
```

开发与测试环境把 `httpx` 放入 dev dependency group（或使用
`uv sync --extra webdav`），`uv.lock` 同步更新。CI 至少包含两类验证：

1. 基础安装（不装 extra）可正常运行 `--help`、`config init`、`doctor --offline`、
   `sftp`/`local` 流程；
2. 安装 `nas-photosync[webdav]` 后运行完整测试与 fake WebDAV 集成测试。

用户安装命令：

```bash
pip install 'nas-photosync[webdav]'
pipx install 'nas-photosync[webdav]'
uv tool install 'nas-photosync[webdav]'
```

> 可选依赖只减少第三方依赖（httpx 及其传递依赖）的安装体积；本项目自身的
> `webdav` 源码仍随基础 wheel 分发，体积只有几十 KB 量级，不单独拆包。

### 4.2 延迟导入与缺失依赖处理

必须保证基础安装永远不会因为导入 WebDAV 模块而加载 `httpx`：

- `target/webdav.py` 顶层只导入标准库与 `nas_photosync` 内部模块；
- `httpx` 的导入放在创建客户端或首次请求前的内部加载函数中，使用
  `TYPE_CHECKING` 满足 mypy 类型标注；
- `target/__init__.py` 可以导出 `WebDAVBackend`，但不得在导入阶段执行
  `import httpx`；更稳妥的做法是在 `app/runtime.py` 的 `backend == "webdav"`
  分支内局部导入 WebDAV 模块；
- 加载失败时抛出明确的内部错误（例如 `WebDAVExtraMissingError`，消息包含
  `pip install 'nas-photosync[webdav]'`），不能把原始 `ModuleNotFoundError`
  堆栈暴露给用户；
- `sync`、`watch`、`status`、`ledger`、`audit`、`doctor` 等命令边界需要把该
  错误转换为可读输出与正确退出码（配置/环境错误沿用现有退出码约定）；
- `doctor --offline` 在 `backend: webdav` 时检查 httpx 是否可用并报告 error，
  而不是在配置检查阶段崩溃；
- `config init --profile client-webdav` 只生成配置模板，未安装 extra 时也应可用；
- 缺失依赖分支必须有单元测试覆盖，可通过测试注入/可替换的加载函数模拟，
  或在不装 extra 的干净环境中做安装冒烟。

### 4.3 打包与发布检查

- 扩展 `devtools/check-wheel.py`：检查 `METADATA` 中存在
  `Provides-Extra: webdav` 与带 `extra == "webdav"` marker 的
  `Requires-Dist`；同时确认基础依赖不包含 `httpx`；
- `docs/dev/release.md` 增加 `nas-photosync[webdav]` 的构建与干净安装冒烟；
- `docs/dev/design/pypi-distribution-design.md` 记录可选依赖策略；
- 默认 Docker 镜像保持基础安装，不自动装 extra；容器内使用 WebDAV 时通过
  `docker build --build-arg WITH_WEBDAV=1` 自行构建可选镜像（tag 使用
  `-local-webdav` 等后缀），不发布官方 `-webdav` tag；容器在 NAS 本机运行时
  仍优先使用 `backend: local`；
- 用户文档（中英）补充 extra 安装、升级时保留 extra 的命令与说明。

---

## 5. 配置设计

### 5.1 配置块

沿用现有 `destination.webdav` 占位并扩展：

```yaml
destination:
  backend: webdav
  photos_root: "/Photos"
  ledger_root: "/.nas-photosync/ledger"
  webdav:
    url: "https://192.168.1.10:5006"
    username: "your-nas-user"
    password_file: "~/.config/nas-photosync/webdav.pass"
    verify_tls: true
    ca_file: ""
    tls_server_name: ""
    allow_insecure_http: false
    auth: "auto"
    case_sensitive: true
    use_env_proxy: false
```

### 5.2 字段语义

| 字段 | 默认值 | 校验与说明 |
|---|---|---|
| `url` | `""` | 必填；默认必须是绝对 `https://` URL，`http://` 仅在显式 `allow_insecure_http: true` 时允许；禁止 userinfo、query、fragment；去掉末尾多余 `/`，保留路径前缀 |
| `username` | `""` | 必填非空字符串 |
| `password_file` | `""` | 必填；展开 `~`；以 `O_NOFOLLOW` + `fstat` 安全打开并校验普通文件、属主（POSIX）与权限后再读取 UTF-8 文本，仅去掉末尾一个换行；内容为空报错；拒绝符号链接；POSIX 下 `mode & 0o077 != 0` 直接报错并要求 `chmod 600`；Windows 跳过权限检查 |
| `verify_tls` | `true` | `true` 时校验服务端证书与主机名；设为 `false` 时输出 warning，文档标注不推荐 |
| `ca_file` | `""` | 可选；指向 PEM 证书/CA；加载到 SSL 上下文（与系统信任库合并）；文件不存在或解析失败给出明确错误 |
| `tls_server_name` | `""` | 可选；连接地址是 IP 但证书 SAN/CN 是其他主机名时，显式指定校验与 SNI 使用的主机名（例如证书 SAN 中的 `nas-host`）；只能用于 `verify_tls: true`；实现上通过 httpx/httpcore 的 `sni_hostname` 请求扩展传入，TCP 仍连接 `url` 的主机 |
| `allow_insecure_http` | `false` | 默认拒绝 `http://`；仅当显式为 `true` 时允许，运行时输出 warning（密码仅明文传输保护弱） |
| `auth` | `"auto"` | `auto` / `basic` / `digest`；非法值回退 `auto` 并 warning；`auto` 根据 401 响应的 `WWW-Authenticate` 协商并缓存到客户端会话 |
| `case_sensitive` | `true` | 映射到 `TargetCapabilities.case_sensitive`；Linux NAS 预期为 `true`，底层文件系统大小写不敏感时可设为 `false` |
| `use_env_proxy` | `false` | 传给 httpx 的 `trust_env`；默认 `false` 避免环境代理影响局域网 NAS |

不新增独立的 WebDAV 超时配置：单文件上传超时沿用 `transfer.timeout.*`；
最终放置改名超时与重试统一沿用 `transfer.rename.*`（见
[`upload-safety-design.md`](upload-safety-design.md) 第 3.8 节）；元数据查询与
默认流式读取使用客户端内的固定合理超时（连接超时和单次读空闲超时，不限制
持续有数据进展的长传输）。

### 5.3 路径语义

- `destination.webdav.url` 表示 WebDAV 根地址，可以包含路径前缀；
- `destination.photos_root` / `destination.ledger_root` 继续使用逻辑绝对路径，
  相对于 `url` 拼接；
- 路径按段进行 UTF-8 URL 编码（保留 `/`），禁止 `.` / `..` 段逃逸根路径；
- 账本事件中的 `name` 仍为相对照片根目录的 POSIX 路径，与 `local` / `sftp`
  共享同一账本格式；
- 拒绝 `url` 中携带凭据；日志中的 URL 与请求路径不得包含密码或 Authorization。

### 5.3.1 不可信响应资源上限（SEC-10）

远端 WebDAV 服务端响应视为不可信输入，客户端设置以下硬上限（模块级常量，
测试可注入小阈值）：

| 项目 | 默认上限 | 行为 |
|---|---|---|
| 所有请求响应（默认非 PROPFIND） | 64 KiB 小上限 | `request()` 默认走流式有界读取（不再用 `httpx.request()` 全量读入/自动解压）；客户端发送 `Accept-Encoding: identity`，遇到非 identity `Content-Encoding` 直接拒绝；`iter_raw()` 计入原始字节，超限即失败 |
| PROPFIND XML 字节数 | 2 MiB | 网络层按 `Content-Length` 与累计原始读取字节校验，超限即失败；`_parse_dav_xml` 也独立校验字节上限 |
| PROPFIND 单响应条目数 | 10000 | 超过时抛出 `TargetUnavailableError`，不返回截断结果 |
| 目录遍历深度 / 总条目数 | 64 / 100000 | BFS 队列记录深度并累计条目；超限安全失败 |
| XML 嵌套深度 / 元素数 | 64 / 100000 | 用显式栈迭代校验，防御深度/元素数量放大 |
| XML 编码 | 仅 UTF-8 | 解析前拒绝 UTF-8/UTF-16/UTF-32 BOM、NUL 字节与非 UTF-8 声明；`encoding` 只接受 `utf-8`，避免 UTF-16 等换编码绕过 DTD 检测后触发实体展开 |
| DTD/ENTITY 声明 | 拒绝 | UTF-8 解码后检测 `<!DOCTYPE` / `<!ENTITY`（忽略大小写）；标准库 `ElementTree` 不解析外部实体，但显式拒绝配合大小/深度/元素/条目上限已能防御实体/深度/条目放大，因此不引入 `defusedxml` 额外运行时依赖 |
| 文本响应 (`read_text`) | 16 MiB（`.sha256` 边车 4 KiB） | 用于账本段与 `.sha256` 边车，与账本段读取上限对齐；流式读取累计超限即失败，不回显内容 |
| 下载临时文件 (`download_file`) / 所有 GET 流 | 32 GiB 硬上限 | 逐块累计实际读取字节并在写入前拒绝超限块；`Content-Length` 仅用于提前拒绝、不能替代实际计数；调用方可传更小 `max_bytes` |
| 客户端远端扫描下载 | 32 GiB 硬上限 | `sync/remote_scan.py` 不依赖 `RemoteFile.size`：支持的后端传递 `max_bytes` 提前失败，后端不支持时在下载后按本地临时文件实际大小和读取预算再次拒绝 |

非法 XML、超限响应、DTD/实体声明与超限下载均抛出 `TargetUnavailableError`
并记录英文 ERROR 日志；`list_files` 不把空/截断结果当作空目录，避免账本误判。

兼容性说明：WebDAV XML 响应必须是无 BOM、无 NUL 的 UTF-8（可在声明中写
`encoding="utf-8"`）；非 UTF-8 或带 BOM 的 XML 会被拒绝而不是猜测编码或
自动转换。HEAD 请求没有响应体，其 `Content-Length` 表示目标文件大小，因此
不套用非 HEAD 默认 64 KiB 响应体上限。

### 5.4 模板与诊断

- 新增 `config init --profile client-webdav` 模板，填入 `backend: webdav`、
  占位 URL/用户名/密码文件路径与默认安全开关；
- `doctor` 离线检查：配置字段合法性、密码文件存在与权限、`ca_file` 可读性、
  `allow_insecure_http` / `verify_tls: false` 风险警告、httpx extra 是否可用；
- `doctor` 在线检查：`test_connection()` 成功/失败与脱敏后的错误原因；
  不主动写入照片目录做破坏性探测。

---

## 6. HTTPS 与自签证书说明

本节同时面向实现者和不熟悉 TLS 的用户；证书路线已在 Phase 0 后确定。

### 6.1 基本概念

- **HTTPS**：HTTP 外面套一层 TLS 加密，用户名和密码不会明文经过局域网；
- **证书**：服务端在 TLS 握手时出示的“身份证明”，客户端用它确认连接的
  确实是目标 NAS；
- **自签证书**：NAS 自己签发的证书，不是由系统默认信任的公共 CA 签发，
  所以客户端默认会拒绝；
- **CA 文件（`ca_file`）**：把这张自签证书交给程序，明确告诉它“信任这张
  证书”。这比关闭校验安全得多；
- **SAN / 主机名匹配**：证书里写有它对应的 IP 或域名（Subject Alternative
  Name）。如果自签证书没有写当前访问地址（例如示例 IP `192.168.1.10`），
  那么使用该地址访问时，即使配置了 `ca_file`，主机名校验仍会失败；
- **`verify_tls: false`**：完全跳过证书与主机名校验。链路仍有加密，但无法
  防止中间人冒充 NAS；只作为显式降级，运行时必须打 warning。

### 6.2 Phase 0 探测后的决策表

| 探测结果 | 推荐配置 |
|---|---|
| 证书 SAN 包含 `url` 的主机名/IP | `verify_tls: true` + `ca_file` 指向从 NAS 导出的证书 |
| 证书 SAN 只包含另一个名字（例如 `DNS:nas-host`），`url` 使用 IP | `verify_tls: true` + `ca_file` + `tls_server_name: "nas-host"`（推荐优先评估；TCP 仍连接 IP，校验与 SNI 使用证书中的主机名） |
| 证书 SAN 只包含另一个名字且该名字可解析 | 也可直接用该主机名的 HTTPS URL + `verify_tls: true` + `ca_file`，无需 `tls_server_name` |
| 无法或不愿维护 `ca_file`（例如自签证书续期频繁） | 显式 `verify_tls: false` 并保留 warning；仍使用 HTTPS 加密，但不校验服务端身份，弱于证书固定 |
| 只能使用明文 HTTP 端口 | 必须显式设置 `allow_insecure_http: true`；强烈不推荐，文档需提示密码明文风险 |

**当前决策**：对默认自签证书采用 `verify_tls: true` + `ca_file` +
`tls_server_name`（设为证书 SAN/CN 中的主机名，方案 A）。如果后续在 NAS
系统设置中导入一张 SAN 包含当前访问 IP/域名且有效期更长的证书并指定
WebDAV 使用，则可省略 `tls_server_name`；`tls_server_name` 能力仍保留给
其他 SAN 与访问地址不一致的通用 WebDAV 服务端。

探测脚本只读取证书信息并输出主题、SAN、有效期等，不修改证书。

探测脚本的安全行为（SEC-07）：

- TLS 证书校验失败时标记 `FAIL` 并立即停止后续 HTTP 请求，不向未验证的连接
  发送用户名/密码；只有显式 `--insecure` 才允许跳过证书校验并产生明确告警；
- 明文 `http://` 默认拒绝发送凭据并标记 `FAIL`，只有显式
  `--allow-insecure-http` 才允许继续诊断并产生告警；
- 打印服务端响应头/状态以及证书主题、颁发者、有效期、SAN 等字段前转义
  控制字符，错误 URL 展示与错误信息使用固定脱敏文案，不输出 userinfo 凭据
  或底层解析异常文本；
- 密码文件使用与后端相同的安全打开方式（`O_NOFOLLOW` + `fstat`，校验权限与
  属主，拒绝符号链接）。

### 6.3 实机证书情况（2026-12-16 Phase 0，脱敏）

- 实机默认证书为自签叶证书，SAN 仅包含 NAS 主机名，不包含局域网 IP，
  因此直接使用 IP 访问时主机名校验失败；
- 证书有效期较短，续期或重新生成后固定的 `ca_file` 需要同步更新；
- 已验证（仅只读 TLS 握手）：将证书导出为 PEM 作为 `ca_file`，并把校验
  主机名指定为证书 SAN 中的主机名时，Python/httpx 校验可以通过；仅把该
  主机名写入客户端 hosts 也能让 URL 主机名匹配，但需要修改客户端系统
  配置，因此优先采用 `tls_server_name` 配置项，避免修改系统 hosts；
- 已确认采用方案 A：`ca_file` + `tls_server_name`（更安全，证书续期后
  更新 `ca_file` 文件即可）；不采用明文 HTTP 作为推荐方案；
- 部分 NAS 支持导入证书并指定 WebDAV 使用哪张已有证书，这是一项可选的
  长期优化：可导入一张自签证书，其 SAN 同时包含当前 LAN IP 与主机名、
  有效期更长（例如数年），从而消除 `tls_server_name` 需求和频繁续期成本；
  证书导入/替换后仍需重新导出 PEM 更新 `ca_file`。该机制属于部署可选项，
  不改变后端实现契约。

---

## 7. 能力模型

| 能力 | WebDAV 声明 | 说明 |
|---|---|---|
| `atomic_no_overwrite` | `true`（实机已实测通过） | 放置前查询目标存在；不存在才 `MOVE` + `Overwrite: F`；412 视为 `exists` |
| `atomic_replace` | `true` | 账本写入：同目录临时文件 PUT + `MOVE Overwrite: T` |
| `remote_hash` | `false` | 服务端无 SHA-256；`sha256()` / `hash_files()` 为客户端流式下载回算 |
| `remote_fsync` | `false` | 无 fsync；`sync_paths()` 空操作并记录 debug 日志 |
| `recursive_list` | `true` | `PROPFIND Depth: 1` 逐层递归 |
| `mtime` | `true`（允许缺失） | 解析 `getlastmodified`；缺失时 `RemoteFile.mtime=None` |
| `remote_shell` | `false` | `run_shell()` 抛 `TargetUnsupportedError` |
| `case_sensitive` | 由 `webdav.case_sensitive` 决定，默认 `true` | 供 `verify-card` 使用 |
| `max_path_chars` | `None` | 不硬编码服务端路径长度限制 |

说明：`remote_hash=false` 描述的是“服务端不能直接计算哈希”这一事实；
WebDAV 后端仍实现 `sha256()` 与 `hash_files()`，但通过下载内容在客户端计算。
`remote_shell=false` 只表示不能在服务端执行命令，不再阻止导入/采纳：无远端
shell 时由 `sync/remote_scan.py` 通过 `list_files` 与 `download_file` 完成客户端
扫描，能力声明保持不变（不伪造服务端哈希或 fsync）。该能力表已同步到
[`backend-architecture.md`](backend-architecture.md)。

---

## 8. 协议与后端操作语义

### 8.1 HTTP 客户端

- 使用 `httpx.Client` 同步客户端，每个后端实例复用一个客户端，串行复用连接；
- `follow_redirects=False`：WebDAV 的 PUT/MOVE 被重定向可能错误地改变方法或
  丢失请求体，遇到重定向直接报明确错误要求修正 URL；
- `trust_env=use_env_proxy`，默认 `False`；
- TLS：默认 `verify` 使用系统信任库并追加 `ca_file`；`verify_tls: false` 时
  使用不校验的 SSL 上下文并 warning；
- 认证：Basic 使用 `httpx.BasicAuth`，Digest 使用 `httpx.DigestAuth`；
  `auto` 根据首次 401 的 `WWW-Authenticate` 选择方式并缓存，避免每个文件
  重复协商；密码只存在于内存，不写日志；
- `tls_server_name` 非空时，在每个请求的 httpx `extensions` 中传入
  `sni_hostname`（已在 httpx 0.29 上验证可生效），连接目标仍由 `url`
  决定；该能力需要对 httpx 版本下限做验证或约束；
- 不使用 `OPTIONS Allow` 头推断能力：实机服务的 `Allow` 头未列出 `PUT`、
  `MKCOL`、`GET`、`HEAD`，但这些方法实际均可用；能力以真实请求结果为准；
- 上传超时使用上传引擎传入的单文件超时；流式上传时在读取本地文件的过程中
  检查总耗时预算，防止慢速卡死超出超时；
- 默认不对失败请求做隐式重试：PUT 虽可覆盖临时路径，但超时/断连的结果不
  确定；由 journal 与下一次幂等同步恢复，避免重复流量和错误状态判断。

### 8.2 错误映射

| 情况 | 映射与处理 |
|---|---|
| DNS 失败、连接失败、超时、5xx | `TargetUnavailableError`（或返回结构化失败与明确错误文本） |
| HTTP 401、TLS 证书/主机名校验失败 | `TargetAuthError`，错误信息说明认证或证书问题，不输出密码 |
| HTTP 403 | `TargetPermissionError` |
| HTTP 404 | 按操作语义处理：`exists` 返回 `False`；`list_files` 返回空；`delete_file` 视为成功；读取/上传返回不存在错误 |
| HTTP 405 / 501（方法不支持） | `TargetUnsupportedError`，上传安全失败，不退化为覆盖写 |
| HTTP 412 | `place_no_overwrite` 映射为 `exists` |
| HTTP 409 / 400 | 返回带状态码与路径的明确错误 |
| HTTP 413 / 507 | 分别提示请求过大/服务端空间不足，不记录为成功 |
| 畸形 XML 响应 | 明确错误，不把空结果当成目录为空导致账本误判 |

`exists`、`list_files` 等方法必须区分“404 不存在”和认证/权限/网络错误，
后者绝不能伪装成不存在或空目录。

### 8.3 目录、读取与哈希

- **`ensure_dir(remote_dir)`**：按路径段递归发 `MKCOL`；`405 Method Not
  Allowed` 视为已存在；进程内缓存已确认目录；并发创建冲突时视为成功；
- **`exists(remote_path)`**：`PROPFIND Depth: 0` 判断文件或集合；返回
  200/207 为存在，404 为不存在，其他状态按错误映射；必要时对 405/501
  回退 `HEAD`；
- **`list_files(remote_dir, suffix="")`**：
  - 用 `Depth: 1` 逐层 BFS，不依赖 `Depth: infinity`；
  - 解析 `DAV: multistatus`/`response`/`href`/`propstat`/`getcontentlength`/
    `getlastmodified`/`resourcetype`；
  - `href` 做百分号解码并正确剥离请求路径前缀，兼容服务端返回绝对 URL 或
    相对路径；
  - 跳过目录自身、非文件资源和相对于 `remote_dir` 顶层为 `.temp` 的目录；
  - `suffix` 过滤按完整相对路径后缀执行；
  - `mtime` 解析失败或缺失为 `None`；
  - 404 根目录返回空列表，认证/网络错误抛出；
- **`read_text(remote_path)`**：流式 GET 并按 16 MiB 文本响应上限（`.sha256`
  边车 4 KiB）累计字节，严格 UTF-8 解码；超限、失败时按错误映射抛出；
- **`download_file(remote_path, local_path, max_bytes=None)`**：通过 `GET`
  流式写入本地文件，逐块处理不整文件入内存，返回实际写入字节数；实际累计
  字节受 32 GiB 硬上限（或调用方更小的 `max_bytes`）约束，不依赖服务端自报
  大小或 HTTP Range；本地写入失败抛出 `OSError`，部分文件由调用方清理；
  认证/权限/404/网络错误/超限沿用统一错误映射；
- **`write_text_atomic(remote_path, content)`**：
  1. 递归确保父目录存在；
  2. PUT 到同目录临时路径（唯一名，不匹配 `.jsonl` 后缀）；
  3. `MOVE` 到最终路径，`Overwrite: T`；
  4. 任一步失败尽力删除临时文件并抛出错误；
  5. 用于账本段与 `.sha256` 边车；不额外回读校验，严格拉取时仍会校验内容；
- **`delete_file(remote_path)`**：DELETE；2xx 与 404 视为成功，其余抛出；
- **`hash_files(remote_dir, ..., extensions, since, max_size)`**：
  - 通过 `list_files` 枚举并跳过 `.temp`；
  - 先按 `extensions`、`mtime`、`size` 过滤，只下载符合条件的文件；
  - 流式计算 SHA-256，返回 `相对路径 -> 小写十六进制摘要`；
  - `nice` / `ionice` 无法作用于远端，忽略并记录 debug；
  - 单文件 404 可跳过并记录；认证失败、网络中断、5xx 必须中止并抛出，
    不能静默跳过导致审计把剩余文件误报为缺失；
  - 开始前记录说明日志，提示无服务端哈希、将下载 N 个文件计算；
- **`run_shell(command)`**：抛 `TargetUnsupportedError`，绝不在本机执行；
- **`run_script(script, timeout)`**：与 `LocalBackend` 一致记录 debug 并返回
  `None`（非 shell 后端不被依赖此方法的路径调用）；
- **`test_connection()`**：对 WebDAV 根 URL 发 `PROPFIND Depth: 0`（或等效
  轻量认证请求）判断可达与认证成功，不要求 `photos_root` 已存在；错误只输出
  脱敏原因并返回 `False`；
- **`probe_writable(remote_path)`**：对最近存在的祖先目录发
  `PROPFIND` 请求 `current-user-privilege-set`，包含 `write` /
  `write-content` 返回 `writable`，明确无写权限返回 `unwritable`，服务端
  不返回权限信息时返回 `unknown`（沿用现有“warning 后继续”语义）。正常同步
  预检不主动写入目标，避免 dry-run 产生副作用；
- **`check_known_host()`**：返回 `True`，信任由 TLS 证书校验承担；证书错误
  通过错误映射反馈，不静默降级。

### 8.4 上传与放置

- **`upload(local_path, temp_path, timeout)`**：
  - 以流式文件对象 PUT，显式携带 `Content-Length`（字符串或已知文件大小），
    不使用分块传输，兼容更多服务端/反代；
  - 2xx（200/201/204）视为成功；失败返回 `(False, 明确错误)`，尽力清理
    临时路径；不把整个文件读入内存；
- **`upload_many(items, timeout)`**：顺序逐个调用 `upload`，复用连接；首个
  失败即返回失败（语义与现有后端一致）；
- **`place_no_overwrite(temp_path, final_path, timeout=None)`**：
  1. 先用 `exists(final_path)` 检查；已存在直接返回 `("exists", None)`，
     避免服务端忽略 `Overwrite: F` 时覆盖已有文件；
  2. 不存在则发 `MOVE`，带 `Destination: <最终路径绝对 URL>`、`Overwrite: F`
     与传入的单次超时；
  3. 2xx 返回 `("new", None)`；412 返回 `("exists", None)`；401/403、
     405/501、400/409、413/507、重定向等明确响应返回 `error` 或 `exists`，
     不探测不重试；
  4. 超时、断连（`TargetUnavailableError`）或 HTTP 408/429/5xx 时使用 10 秒级
     短超时 `PROPFIND` 探测最终/临时文件：最终存在且临时消失返回 `new`；两者
     都存在返回 `exists`；最终不存在且临时存在返回 `retry`（由上传引擎按
     `transfer.rename.*` 重试）；两者都不存在或探测失败返回 `error`；
  5. 任何情况下都不使用 `Overwrite: T` 做最终照片放置；
- **`remote_size(remote_path)`**：HEAD 读取 `Content-Length`，缺失或无效时
  回退 `PROPFIND Depth: 0` 的 `getcontentlength`；无法读取返回 `None`；
- **`sha256(remote_path, timeout=None)`**：流式 GET 计算 SHA-256，返回小写
  十六进制；失败记录日志并返回 `None`（上传引擎会按校验失败处理，冲突复用
  拒绝复用）；
- **`sync_paths(paths)`**：空操作，首次调用记录 debug，说明 WebDAV 无 fsync；
- **`run_sync(quoted_paths)`**：空操作（兼容接口）；
- **`run_sftp_batch(...)`**：抛 `TargetUnsupportedError`；
- **`upload_one_sftp(...)`**：委托给 `upload`（保持接口兼容）；
- **`remove_temp_files(names, chunk_chars=...)`**：校验每个 name 仅为合法
  basename，拒绝路径分隔符与 `.`/`..`；批量 DELETE `.temp/<name>`，404 忽略，
  返回成功删除数量；
- **`remove_temp_chunk(quoted_paths)`**：与 `LocalBackend` 对齐解析引号内路径
  后逐个删除并计数；
- **`cleanup_stale_temp(temp_dir, max_age_hours)`**：
  - `max_age_hours <= 0` 返回 0；
  - `PROPFIND Depth: 1` 列出 `.temp` 直接子文件；404 返回 0；
  - 仅删除 mtime 可解析且早于阈值的文件；mtime 缺失跳过，不冒险删除；
  - 单文件删除失败记录 debug 并继续，返回成功数量。

### 8.5 上传安全与校验语义

- 最终文件不覆盖：预检查 + `Overwrite: F` + 412；服务端不支持 MOVE 时失败，
  不回退为 PUT 直接写最终路径或覆盖式 MOVE；
- 上传后校验沿用 `UploadEngine`：`verify.mode` 默认 `size` 使用 `remote_size`；
  `hash`/`sample` 会流式 GET 临时文件计算 SHA-256，产生额外下载流量，文档
  需明确说明；
- 同名冲突复用始终下载目标文件计算完整 SHA-256，保持“同大小不同内容不误
  复用”的既有安全不变量；
- 上传失败、校验失败、MOVE 失败时清理临时文件；中断残留由 journal 与过期
  清理处理；
- WebDAV 无 fsync，断电/服务端崩溃时的持久性由服务端保证，属于已知能力差异。

### 8.6 账本语义与限制

- 账本段格式、事件内容、`host_id` 目录结构、`.sha256` 边车与现有后端完全
  一致，切换 `sftp` / `webdav` 指向同一目录时账本可共享；
- `write_text_atomic` 使用 `MOVE Overwrite: T` 替换，段文件发布前先写临时
  文件；`.sha256` 在段之后写，二者之间的崩溃窗口与现有 SFTP 语义一致；
- `ensure_dir` 对 `ledger_root/<host_id>` 自动递归创建，不能假设
  `write_text_atomic` 的父目录已存在；
- 账本与照片的严格拉取、校验和恢复不依赖远端 shell；
- `import-nas` / `audit --hash --adopt` 不需要 `run_shell`：无远端 shell 时改走客户端
  流式扫描路径；`sftp` 保留远端 `exiftool` 路径，`local` 通过 `run_exiftool`
  以 argv 列表调用本机 `exiftool`（无 shell、路径前 `--`）。

### 8.7 审计、导入与能力降级

- `audit`（不带 `--hash`）：正常支持，只拉取账本并列出段与本地状态；
- `audit --hash`：支持，但会流式下载全部（或过滤后的）远端照片计算哈希，
  文档和日志需提示带宽代价；
- `ledger import --from-nas`：无远端 shell 时用 `sync/remote_scan.py` 的客户端
  扫描路径，逐个流式下载候选文件到本地临时文件，计算哈希并按 `media` 模块
  解析 EXIF/GPS/HEIF/视频容器时间；元数据解析失败回退 mtime，全部成功后才
  追加 adopted 事件；`local` 在进程内哈希并以 argv 调用本机 `exiftool`，`sftp`
  使用远端 `sha256sum` 与 `exiftool`（绝对路径 + `--`）；
- `audit --hash --adopt`：无远端 shell 时使用单次组合扫描，每个候选文件只下载
  一次，所有文件算 SHA-256，仅账本未知路径额外解析元数据，同时产出审计统计
  与 adopted 事件；`audit --hash` 不带 `--adopt` 保持纯哈希路径；超时/断连/
  认证/权限错误中止且不写事件，列举后消失的 404 单文件跳过并记录 warning；
  本地临时文件在单个文件处理后删除，峰值空间约为最大单文件；
- `verify-card` / `reconcile`：正常支持，依赖递归 `list_files`；
- CLI 需要捕获 `TargetUnsupportedError` 等目标端错误，避免 traceback 直接
  暴露给用户。

### 8.8 安全与日志红线

- 密码仅存在内存与权限为 `0600` 的 `password_file`；不在 YAML、命令行参数、
  日志、异常、`doctor --json` 中输出；读取密码文件使用 `O_NOFOLLOW` + `fstat`
  安全打开，拒绝符号链接、属主不符与过宽权限；
- 拒绝 `url` 内嵌凭据；URL 解析/校验错误使用固定脱敏文案，不回显原始 URL、
  userinfo 凭据或底层解析异常文本（例如误漏 `@` 时被当作端口的内容），避免
  凭据泄露到异常、日志或 `doctor` 输出；HTTP 明文默认拒绝，显式开启时 warning；
- `verify_tls: false` 必须 warning，文档不推荐；
- 不记录 GPS 或照片内容；错误信息中保留方法、脱敏路径、HTTP 状态码，便于
  排障但不泄露凭据；
- 日志固定英文，用户可见提示走 `tr()`。

---

## 9. 模块与代码结构

### 9.1 新增模块

`src/nas_photosync/target/webdav.py`：

- `WebDAVConfig`：不可变配置数据类（URL、用户名、密码、TLS/CA、认证方式、
  `case_sensitive`、`use_env_proxy` 等）；
- `WebDAVBackend`：实现 `TargetBackend` 全部契约方法；
- 内部 `WebDAVClient`（或等价私有类）：封装 httpx 客户端、URL 拼接、认证、
  PROPFIND XML 解析、状态码映射、流式 PUT/GET；
- 可选依赖加载与缺失错误类型；
- 顶层只导入标准库与内部模块；`httpx` 延迟导入；
- 所有类/方法/内部嵌套函数必须有中文 docstring，类型注解满足 `mypy strict`。

### 9.2 需要修改的现有模块

| 文件 | 修改内容 |
|---|---|
| `pyproject.toml` / `uv.lock` | 增加 `[project.optional-dependencies] webdav = ["httpx..."]`；dev 依赖加入 httpx |
| `src/nas_photosync/app/config_defaults.py` | 补充 `ca_file`、`allow_insecure_http`、`auth`、`case_sensitive`、`use_env_proxy` 默认值 |
| `src/nas_photosync/app/config.py` | 解析/校验 WebDAV 配置属性；密码文件读取与权限校验的装配入口 |
| `src/nas_photosync/app/runtime.py` | `build_backend` 增加 `webdav` 分支并局部导入；处理缺失依赖错误 |
| `src/nas_photosync/app/doctor.py` | 允许 webdav 后端；增加配置/密码文件/证书/extra/在线连接检查 |
| `src/nas_photosync/cli/commands/config.py`、`cli/parser.py` | 新增 `client-webdav` 模板与 profile 选项 |
| `src/nas_photosync/cli/commands/ledger.py`、`maintenance.py` | 移除 `remote_shell` 入口拒绝；`audit --hash --adopt` 在无远端 shell 时走单次组合扫描；捕获目标端错误 |
| `src/nas_photosync/sync/import_nas.py` | 按 `remote_shell` 选择远端 `exiftool` 或客户端扫描；新增未知路径批量采纳入口 |
| `src/nas_photosync/sync/remote_scan.py` | 新增无远端 shell 客户端扫描：`list_files` 过滤、单次流式下载、本地哈希、客户端 EXIF/GPS/HEIF/视频元数据解析、临时文件清理 |
| `src/nas_photosync/target/contracts.py`、各后端 | 增加 `TargetNotFoundError` 与 `download_file(remote_path, local_path)` 流式下载原语 |
| `src/nas_photosync/cli` 公共错误处理位置 | 缺失 extra、目标端不支持/不可达/认证等错误转可读输出与退出码（按现有命令约定） |
| `devtools/check-wheel.py` | 校验 extra metadata 与基础依赖不含 httpx |
| 文档与测试 | 新增设计与验收文档、用户文档中英、发布文档与测试 |

依赖方向保持：`target/webdav.py` 只依赖 `core`/`target` 标准库与可选第三方库，
不导入 `media`、`source`、`sync`、`app`。

---

## 10. 测试策略

### 10.1 Fake WebDAV 服务端

新增仅测试使用的 fake WebDAV HTTP 服务端（位于 `tests/target/`，不进入
生产 wheel），基于标准库 `http.server`，支持：

- Basic Auth（401 挑战）、可选的 Digest 或认证失败注入；
- `PROPFIND`（Depth 0/1，可配置 XML 返回、`getcontentlength`、
  `getlastmodified`、`current-user-privilege-set`、畸形 XML、省略字段）；
- `MKCOL`、`PUT`、`GET`、`HEAD`、`DELETE`、`MOVE`；
- 可注入错误：403、404、405、409、412、413、500、501、507、重定向、
  超时/连接中断；
- 可模拟忽略 `Overwrite: F` 的非合规服务端，验证预检查能阻止覆盖。

### 10.2 单元与集成测试

- **配置**：默认值、合法值、非法值回退、缺失 URL/用户名/密码文件、密码
  文件权限过宽/符号链接/属主不符报错、非法 URL 错误脱敏、`ca_file` 缺失、
  HTTP 默认拒绝与显式允许；
- **客户端协议**：URL 编码与路径前缀、Basic/Digest 协商、代理开关、TLS
  配置构造、XML 解析与 404/403 区分、畸形 XML、重定向拒绝；
- **契约方法**：`ensure_dir` 幂等/405、`list_files` 递归与 `.temp` 跳过、
  `exists`、`read_text`、`write_text_atomic`（PUT+MOVE+失败清理）、
  `delete_file`、`hash_files` 过滤/流式/网络中断中止、临时清理与 basename
  校验；
- **上传引擎集成**：用 fake server 驱动完整 `UploadEngine`：首次上传、
  校验 size/hash、同名冲突相同内容复用、不同内容哈希后缀、不覆盖已有目标、
  服务端忽略 `Overwrite: F` 时不覆盖、MOVE 超时/断连/5xx 后探测分类与
  可配置超时/重试；
- **账本集成**：`LedgerClient` 推/拉、`.sha256` 校验、父目录自动创建、严格
  拉取、`verify-card` 与 `reconcile` 依赖的递归列目录；
- **能力与 CLI**：`audit --hash` 成功路径、`audit --hash --adopt` 与
  `ledger import --from-nas` 通过 fake WebDAV 单次下载完成（每个文件一次 GET、
  未知路径才解析元数据、过滤文件不下载、403 失败不写账本）、`doctor --offline`
  检查项、`client-webdav` 模板；
- **客户端扫描**：JPEG EXIF+GPS、HEIF、MP4 `moov` 在尾部、MTS/mtime 回退、
  元数据解析失败降级、404 跳过、网络/本地错误中止与临时文件清理；
- **可选依赖**：未安装/模拟缺失 httpx 时各命令的可读错误；`--help`、
  `config init`、`doctor --offline` 在基础安装下正常；
- **打包**：wheel metadata extra 校验、基础安装干净环境冒烟、安装 extra 后
  的冒烟与测试；
- 覆盖率保持行/分支均 ≥ 99%，docstring 检查 100%。

### 10.3 实机验收

fnOS 实机验收结果记录在单独的
`docs/dev/test-plans/fnos-webdav-test-plan.md` 第 5 节；本节只规定探测与验收
范围。详见第 11 节。

---

## 11. fnOS 探测与实机验收计划

### 11.1 Phase 0：探测脚本

探测脚本为仅依赖标准库的 `devtools/webdav_probe.py`，用于在 fnOS 实机确认
兼容性。脚本要求显式指定测试根路径，只在该目录下创建唯一命名的临时子目录
（例如 `.nasphotosync-probe-<uuid>`），结束时删除自己创建的内容，不扫描或
修改其他路径，不打印密码或 Authorization。典型运行方式（地址与测试目录按
实际环境替换）：

```bash
chmod 600 ~/.config/nas-photosync/webdav.pass
uv run python devtools/webdav_probe.py \
  --url https://192.168.1.10:5006 \
  --username your-nas-user \
  --password-file ~/.config/nas-photosync/webdav.pass \
  --test-root /WebDAVTest
```

探测内容：

1. `http://192.168.1.10:5005` 与 `https://192.168.1.10:5006` 的可用性；
2. HTTPS 证书主题、SAN、有效期、自签信息与指纹（输出脱敏，供决定
   `ca_file` 路线）；
3. 401 响应的 `WWW-Authenticate`，确认 Basic / Digest；
4. WebDAV 根 URL 形式与路径前缀，`PROPFIND Depth: 0/1/infinity` 支持情况；
5. `getlastmodified`、`getcontentlength`、`resourcetype` 是否完整；
6. 测试目录内 `MKCOL`、`PUT`、`HEAD`、`GET`、`DELETE` 行为；
7. 目标已存在时 `MOVE Overwrite: F` 的状态码与原文件内容是否保持不变；
   `MOVE Overwrite: T` 是否正常替换；
8. 中文、空格、特殊字符文件名与路径编码；
9. 较大测试文件（由脚本在测试目录生成）的上传限制、超时与吞吐轮廓；
10. 未认证请求的 401 挑战与不存在路径的 404 行为；不主动尝试错误密码，避免
    触发 NAS 管理员账号锁定；
11. 环境代理变量存在时请求是否正确绕过（验证默认
    `use_env_proxy: false` 的必要性）。

探测默认校验证书且校验失败即停止后续请求、不发送凭据；只有显式 `--insecure`
才允许跳过校验。若需探测明文 HTTP 端口，必须显式传入 `--allow-insecure-http`，
否则脚本拒绝发送凭据并返回失败。

探测结果确定认证方式默认值、证书配置路线、MOVE 能力与上传限制后，回写
本文档第 2、5、6、7 节并冻结实现范围。

### 11.2 实机隔离约束

- 用户通过限制 WebDAV 实际暴露目录范围实现隔离；探测与验收的
  `photos_root` / `ledger_root` 必须位于暴露范围内的专用测试目录，例如
  `/WebDAVTest/Photos`、`/WebDAVTest/Ledger`；
- 不操作既有照片库；不删除未由测试脚本创建的文件；
- 密码文件由用户本地以 `0600` 权限创建，不粘贴到对话、配置、日志或仓库；
- 实机测试期间不修改 WebDAV 暴露范围或 NAS 系统挂载配置。

### 11.3 验收场景

实机验收已按以下场景执行并记录结果（详见测试计划第 5 节）：

1. 基础安装（无 extra）与安装 `[webdav]` 后的命令/诊断行为；
2. `doctor --offline` 与在线 `doctor`；
3. 首次同步小批量 JPG/RAW/视频，二次同步快速跳过且无重复上传；
4. 同名冲突：相同内容复用、不同内容生成哈希后缀、原文件不被覆盖；
5. 上传中断/断网后无最终半成品，`.temp` 残留由下次清理；
6. 账本推送/拉取、严格校验、`verify-card`、`reconcile`；
7. `audit --hash` 流式下载审计；`audit --hash --adopt` 与 `import-nas`
   通过客户端流式扫描完成，每个文件只下载一次，断连失败不写账本，临时文件
   清理干净（2026-12-19 fnOS 实机复测通过；403 映射由 fake 自动化覆盖）；
8. 错误密码、错误 URL、无权限目录、证书错误时的明确失败且不写账本；
9. 大视频流式上传与哈希，内存占用保持有界；
10. 与 SFTP 共享同一组照片/账本目录时的兼容性；
11. 证书路线（方案 A：`ca_file` + `tls_server_name`；若导入新证书则
    验证 SAN 匹配并可省略 `tls_server_name`）与明文 HTTP 开关的预期行为。

---

## 12. 开发阶段与完成定义

| 阶段 | 内容 | 交付物 | 依赖/退出条件 |
|---|---|---|---|
| 0 | 已完成：运行 `devtools/webdav_probe.py` 并确认认证、证书路线（方案 A）、MOVE 行为与上传限制 | 探测结果、已更新的设计决策 | 已完成（2026-12-16） |
| 1 | 已完成：可选依赖打包（pyproject extra、延迟导入、缺失错误路径）、配置解析与校验、`client-webdav` 模板、`doctor` 离线检查、打包元数据校验与基础安装冒烟测试 | 打包与配置骨架、测试 | 已完成（2026-12-16）：基础安装无 httpx 正常；extra 安装可导入 |
| 2 | 已完成（2026-12-16）：`WebDAVClient` / `WebDAVBackend` 认证/TLS、路径编码、`ensure_dir`、`exists`、`list_files`、`read_text`、`write_text_atomic`、`delete_file`、`hash_files`、`run_shell` 拒绝、`test_connection`、`probe_writable` | 后端模块与单元/集成测试 | fake server 覆盖契约、错误分支与畸形 XML，模块覆盖率 100% |
| 3 | 已完成（2026-12-16）：流式 PUT、`place_no_overwrite`、`remote_size`、`sha256`、临时清理、上传引擎集成测试 | 上传路径与安全测试 | 不覆盖、冲突复用、哈希后缀、失败清理通过 |
| 4 | 已完成（2026-12-16；历史：当时 `--adopt` / `import --from-nas` 提前拒绝，已被 2026-12-18 阶段 6 客户端扫描取代）：CLI/审计/诊断整合（`audit --hash` 流式、doctor 在线原因、watch 预检）、用户与开发文档（中英）、设计文档状态更新 | 完整实现与文档 | 文档链接检查与双语配对通过 |
| 5 | 已完成（2026-12-16）：fnOS 实机验收（隔离测试目录已清理）、兼容性确认、全量门禁 | 验收记录、可合并分支 | 结果见 [`../test-plans/fnos-webdav-test-plan.md`](../test-plans/fnos-webdav-test-plan.md) 第 5 节；ruff/mypy/docstrings/pytest/coverage/pre-commit 全通过 |
| 6 | 已完成（2026-12-18；2026-12-19 fnOS 实机复测）：新增流式 `download_file` 原语与客户端扫描；`ledger import --from-nas`、`audit --hash --adopt` 支持 WebDAV 单次下载采纳；文档与 fake 自动化测试同步 | 客户端导入/采纳路径 | 自动化门禁通过；F4/F5 实机复测通过，断连失败与临时清理已验证（见测试计划 5.4 节） |

完成定义：

- 所有新增代码有中文 docstring 与完整类型注解，`mypy src` 通过；
- 行/分支覆盖率均 ≥ 99%，`devtools/check-docstrings.py` 通过；
- 基础安装与 `[webdav]` 安装两种环境的冒烟均通过；
- wheel metadata 校验、sdist 校验与 `twine check` 通过；
- fnOS 实机验收记录完成，未覆盖项和已知限制写入设计/测试文档；
- 用户文档中英文同步更新；
- 提交使用约定式提交；不 push、不合并，除非用户当次明确授权。

---

## 13. 待探测后确认与已知限制

### 13.1 Phase 0 已确认与部署注意事项

已由 2026-12-16 实机探测确认（脱敏记录）：

- 认证方式为 Basic，`auth: auto` 可工作；
- WebDAV 根与专用测试根可用；`PROPFIND Depth: 0/1/infinity`、
  `MKCOL`、`PUT`、`HEAD`、`GET`、`DELETE` 均正常；
- 重复 `MKCOL` 返回 405；`MOVE Overwrite: F` 目标存在返回 412 且原文件
  不变；`MOVE Overwrite: T` 返回 204；均符合后端设计；
- `PROPFIND` 返回 `getcontentlength` 与 `getlastmodified`；
- 大文件 PUT/GET 成功，SHA-256 一致，吞吐满足局域网使用；
- 中文/空格/`#` 文件名可用；探测目录清理可验证；
- `OPTIONS Allow` 头不完整，不能用于能力推断。

部署注意事项（非实现前置条件，不阻塞验收）：

- WebDAV 入口 URL 是否带路径前缀取决于实际部署；后端支持路径前缀且自动化
  测试已覆盖，2026-12-16 探测与首轮验收使用根 URL，2026-12-19 补充实机验证
  带路径前缀入口的 doctor、sync、`audit --hash --adopt` 与 status；
- 默认自签证书续期或重新生成后需重新导出 PEM 并更新 `ca_file`，用户文档已
  给出维护说明；
- 导入 SAN 包含当前访问主机名/IP 的自定义证书是可选的部署优化，不属于实现
  前置条件；`verify_tls: false` 是显式降级备选。

### 13.2 已知限制（实现时写入文档）

- WebDAV 无服务端 SHA-256：冲突复用、`verify.mode: hash/sample` 与
  `audit --hash` 需要下载内容，存在带宽代价；
- WebDAV 无 fsync：落盘持久性依赖服务端；
- WebDAV 无远端 shell：`import-nas` 与 `audit --hash --adopt` 需要客户端逐个
  流式下载全部候选文件（哈希本身所需），产生与 `audit --hash` 同级的全量
  下载流量；本地临时磁盘需容纳最大单文件；元数据解析使用客户端 `media`
  模块，覆盖 JPEG/RAW EXIF、HEIF、MP4/MOV 与 MTS mtime 回退，部分 exiftool
  可读的额外标签不在客户端解析范围内；
- `atomic_no_overwrite` 依赖服务端 MOVE 语义：单机顺序场景由存在性预检查
  与 `Overwrite: F` 保护；多主机并发向同一最终路径放置不同内容时，极端
  竞态仍依赖服务端 MOVE 的原子性；
- 明文 HTTP 与 `verify_tls: false` 属于显式降级，会降低凭据与传输安全；
- 响应资源上限（非 PROPFIND 默认 64 KiB、PROPFIND XML 2 MiB/10000 条目/
  深度 64、文本 16 MiB/边车 4 KiB、单文件下载 32 GiB）用于防御不可信服务端/
  损坏响应与解压放大；超过上限时安全失败而不是截断继续，合法超大视频可使用
  SFTP/local 或按需调整代码常量；
- 当前单连接串行上传，不承诺并行吞吐。

---

## 14. 实现与本地验证记录（2026-12-16，历史过程记录，非当前实现依据）

> 本节保留当时实现与验证记录；当前实现与验收结论以本文第 1–13 节和
> [`../test-plans/fnos-webdav-test-plan.md`](../test-plans/fnos-webdav-test-plan.md)
> 第 5 节为准。

Phase 0–4 已在本地完成，覆盖范围如下：

- 协议实现集中在 `src/nas_photosync/target/webdav.py`：`WebDAVClient` 延迟加载
  `httpx`，负责认证协商、TLS 上下文与 `sni_hostname`、路径编码、状态码映射、
  流式 PUT/GET；`WebDAVBackend` 实现完整 `TargetBackend` 契约与临时清理。
- 上传与放置：流式 PUT 显式携带 `Content-Length`；放置前 `PROPFIND` 预检查 +
  `MOVE Overwrite: F`；`412` 映射为 `exists`；超时/断连/5xx 后短超时探测
  最终与临时文件并返回 `new`/`exists`/`retry`/`error`，由上传引擎按
  `transfer.rename.*` 策略安全重试且绝不覆盖；`write_text_atomic` 使用临时
  文件 + `MOVE Overwrite: T` 并在失败时清理（不纳入改名重试策略）。
- 客户端哈希：`sha256()` / `hash_files()` / 冲突复用与 `audit --hash` 均流式
  GET 计算；`hash_files` 先按扩展名、mtime、size 过滤，单文件 404 跳过，
  认证/网络/5xx/断连中止。
- CLI/诊断（2026-12-16）：`audit --hash --adopt` 与 `ledger import --from-nas`
  最初按 `remote_shell=false` 提前拒绝；`doctor` 在线检查返回脱敏原因并关闭
  客户端；`watch` 预检校验 WebDAV 配置与可选依赖。
- 客户端导入/采纳（2026-12-18）：新增 `RemoteBackend.download_file()` 与
  `sync/remote_scan.py`；`import_from_nas` 按 `remote_shell` 选择远端 `exiftool`
  或客户端扫描；`audit --hash --adopt` 在无远端 shell 时合并为单次下载扫描，
  仅未知路径解析元数据；失败不写事件、临时文件逐个清理；fake WebDAV 集成测试
  覆盖单次 GET、403 失败不落账本与账本 adopted 事件。
- 测试：`tests/target/webdav_fake.py` 提供仅标准库的内存 fake WebDAV 服务端；
  `tests/target/test_webdav_protocol.py` 覆盖协议、契约、错误与上传引擎集成；
  `tests/integration/test_webdav_backend.py` 覆盖账本往返、单次下载的审计
  采纳/导入、失败不写账本、CLI 目标端错误捕获、doctor 与 watch 预检；
  `tests/app/test_webdav_config.py` 覆盖配置与可选依赖。
- 用户文档（中英）、[`backend-architecture.md`](backend-architecture.md)、
  `docs/dev/release.md` 与 [`pypi-distribution-design.md`](pypi-distribution-design.md)
  已同步。

Phase 5 实机验收已于 2026-12-16 在 fnOS 隔离测试目录完成并清理全部测试文件；
安装/诊断、首次与二次同步、校验、冲突复用与哈希后缀、不覆盖放置、进程中断与
journal 恢复、过期临时清理、账本拉取/严格校验、verify-card、reconcile、
audit --hash、不支持命令拒绝、证书/明文 HTTP/错误 URL/认证失败安全失败、
流式大文件内存表现及 SFTP 双向共享目录兼容性均通过。补充验收还覆盖了本机
读卡器内真实相机 SD 卡（可靠 `card_id` 下 L0 快速跳过 1790/1790、0 上传；
隔离清单副本强制 L0 未命中时 L1 账本元数据 + EXIF 头匹配 1790/1790、0 上传）、
真实用户名错误密码与不存在用户名（90 秒间隔、401 安全失败、未泄露密码且未
锁定账号），以及 21 GiB 级大文件的流式上传、哈希校验、远端复核与
`audit --hash`（内存保持有界、临时文件已清理）。大文件验证以 21 GiB 级为
上限视为通过，更大文件与小时级持续传输复用同一流式路径，不单独执行。2026-12-19
补充实机验证已覆盖真实 PUT 403 权限拒绝、真实 PUT 超时故障注入与开发机 Docker
容器内 WebDAV 同步/采纳（见测试计划第 5.4、5.5 节）；目前仅 F5 导入/采纳 GET 403
映射与非合规服务端忽略 `Overwrite: F` 仍由自动化 fake 覆盖，其余部署注意事项
记录在
[`../test-plans/fnos-webdav-test-plan.md`](../test-plans/fnos-webdav-test-plan.md)
第 5.2、5.3 节。
