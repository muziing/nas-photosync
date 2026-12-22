# 原生 WebDAV 后端设计

> 文档类型：功能设计
> 状态：已实现
> 最后更新：2026-12-20
> 读者：实现、测试、文档与验收原生 WebDAV 后端的维护者
>
> 相关文档：
> [`backend-architecture.md`](backend-architecture.md)（后端契约与能力模型）、
> [`upload-safety-design.md`](upload-safety-design.md)（不覆盖与校验语义）、
> [`ledger-design.md`](ledger-design.md)（账本不变量）、
> [`pypi-distribution-design.md`](pypi-distribution-design.md)（可选依赖与分发）、
> [`../security-hardening.md`](../security-hardening.md)（SEC-07/SEC-10 安全边界）、
> [`../test-plans/fnos-webdav-test-plan.md`](../test-plans/fnos-webdav-test-plan.md)（实机验收）、
> [`../../user/configuration.md`](../../user/configuration.md)（配置字段）

---

## 1. 背景与目标

已有目标后端为 `local` 与 `sftp`。部分 NAS（尤其是家用 NAS 和 fnOS）提供 WebDAV 入口，但没有开放 SSH/SFTP，或者在客户端上配置系统挂载不方便。本设计新增第三个原生后端 `webdav`，直接通过 HTTP/HTTPS 使用 NAS 的 WebDAV 服务完成照片上传、账本同步、核验与审计。

WebDAV 已覆盖“NAS 不支持或不想开启 SSH”的使用场景；原生 SMB/FTP 后端经评估不再开发，SMB/NFS 继续由操作系统挂载后使用 `local`。

目标：完整实现现有 `TargetBackend` 契约并如实声明能力；作为可选扩展分发，基础安装不引入 HTTP 客户端依赖；默认强制 HTTPS 与证书校验，支持自签证书的显式信任配置；大文件上传、下载哈希均采用流式处理，不把整文件读入内存；无远端 shell 时，导入与采纳通过客户端流式扫描完成；与 local/SFTP 共用相同的照片布局、账本格式与账本语义。

非目标：不做 WebDAV 挂载、FUSE 或把 WebDAV 伪装成本地目录；不做多卡并发、跨主机锁或 claim；不依赖 WebDAV 私有扩展（Nextcloud chunked upload、`OC-Checksum` 等）；不支持远端 shell、远端 `exiftool` 或远端 `sha256sum`；不拆独立发行包；不改变 local/SFTP 既有行为，也不在默认 Docker 镜像中启用额外依赖。

---

## 2. 已确认决策

| 决策项 | 结论 |
|---|---|
| 依赖分发方式 | 可选依赖 `nas-photosync[webdav]`，不拆独立包；可选依赖为 `httpx` |
| HTTP 客户端 | `httpx`（BSD 许可，与项目 GPL-3.0-or-later 兼容） |
| 密码存储 | 仅从 `password_file` 读取，不把密码写入 YAML；安全打开并校验普通文件、属主与权限，拒绝符号链接与过宽权限 |
| 明文 HTTP | 默认拒绝 `http://`；必须显式 `allow_insecure_http: true` 才允许运行 |
| 环境代理 | 默认 `use_env_proxy: false`，避免局域网 NAS 请求误走系统代理 |
| 冲突复用 | 通过流式 GET 下载目标文件并本地计算 SHA-256，保持上传引擎现有语义 |
| 审计与导入 | `audit --hash` 支持流式下载计算；`audit --hash --adopt` 与 `ledger import --from-nas` 采用客户端扫描：单次下载计算哈希并解析元数据，需要本地临时磁盘空间 |
| 原子不覆盖 | 实机确认 `MOVE Overwrite: F` 目标存在返回 412 且原文件不变；放置前增加存在性预检查；声明 `atomic_no_overwrite=true`，保留服务端 MOVE 原子性的已知限制 |
| 认证方式 | 实机只声明 Basic；`auth: auto` 协商兼容 Basic/Digest |
| 自签证书 | 采用 `verify_tls: true` + `ca_file` + `tls_server_name`（证书 SAN/CN 中的主机名）；若证书 SAN 包含当前访问地址，可省略 `tls_server_name` |
| 实机测试隔离 | 探测与验收只操作显式指定的测试目录，不触碰既有照片库 |

---

## 3. 现有契约与消费点

新增后端不能只实现上传函数。当前代码中与目标端相关的真实消费点：

| 消费点 | 使用的方法/能力 | WebDAV 实现要点 |
|---|---|---|
| 上传引擎上传 | `ensure_dir`、`upload`、`remote_size`、`sha256`、`place_no_overwrite`、`delete_file`、`cleanup_stale_temp` | 流式 PUT、临时文件、MOVE 不覆盖、下载回算哈希 |
| 上传引擎冲突复用 | 最终名已存在时始终调用 `sha256` 比较内容 | 无服务端哈希，必须流式下载目标文件 |
| 上传引擎能力预检 | `atomic_no_overwrite`、`probe_writable`、`check_known_host` | 能力如实声明；可写性通过 WebDAV 权限集推断 |
| 账本客户端 | `ensure_dir`、`exists`、`list_files`、`read_text`、`write_text_atomic`、边车 | 递归列目录；PUT 临时文件 + MOVE 替换；自动创建父子目录 |
| `verify-card` / `reconcile` | 递归 `list_files`、`case_sensitive` | PROPFIND 逐层遍历；大小写能力可配置 |
| `audit --hash` | `hash_files` | 流式 GET 逐文件计算；先按元数据过滤再下载 |
| `audit --hash --adopt` / `ledger import` | `list_files`、`download_file`、媒体解析 | 无远端 shell：逐个流式下载到本地临时文件，客户端计算哈希并解析媒体时间 |
| `doctor` | `test_connection`、配置与路径检查 | WebDAV 配置、密码文件、证书与在线连接检查 |
| 上传预检 | `transfer.require_atomic_rename` 与能力声明 | 依赖服务端 MOVE 支持；不支持时安全失败 |

能力表唯一权威在 [`backend-architecture.md`](backend-architecture.md)，本文不复制第二份能力模型。

---

## 4. 可选依赖与打包设计摘要

WebDAV 后端使用 `httpx` 作为可选依赖，基础安装不安装 httpx 及其传递依赖；WebDAV 源码仍随基础 wheel 分发，不拆独立发行包。`target/webdav.py` 顶层不导入 httpx，只在构造后端时延迟导入；缺失时抛出带安装提示的错误，由命令边界转换为可读输出与退出码。`doctor --offline` 在 `backend: webdav` 时报告可选依赖缺失，但 `--help`、`config init`、sftp/local 流程不受影响。默认 Docker 镜像保持基础安装；容器内使用原生 WebDAV 通过 `WITH_WEBDAV=1` 自行构建，不发布官方 `-webdav` tag。

打包元数据校验、干净安装冒烟、CI 基础/extra 双环境验证与发布操作见 [`pypi-distribution-design.md`](pypi-distribution-design.md) 和 [`../release.md`](../release.md)。用户安装命令与升级保留 extra 的说明见用户安装/配置文档。

---

## 5. 配置设计边界

完整字段、默认值、取值与示例以 [`../../user/configuration.md`](../../user/configuration.md) 为准。设计需要记住的语义：

- `url` 必填，默认必须是绝对 `https://` URL；`http://` 仅在显式 `allow_insecure_http: true` 时允许；禁止 userinfo、query、fragment；去掉末尾多余 `/`，保留路径前缀。
- `username` 必填；`password_file` 必填，展开 `~`，安全打开并校验普通文件、属主与权限后读取 UTF-8 文本，仅去掉末尾一个换行；内容为空报错；POSIX 下过宽权限直接报错并要求 `chmod 600`；Windows 跳过 POSIX 权限位检查。
- `verify_tls` 默认 true；设为 false 时输出 warning，文档标注不推荐。`ca_file` 可选，指向 PEM 证书/CA，与系统信任库合并；文件不存在或解析失败给出明确错误。
- `tls_server_name` 可选，用于连接地址是 IP 但证书 SAN/CN 是其他主机名的场景；只能用于 `verify_tls: true`；校验与 SNI 使用该主机名，TCP 仍连接 `url` 的主机。
- `auth` 支持 `auto` / `basic` / `digest`；非法值回退 auto 并 warning；auto 根据首次 401 的 `WWW-Authenticate` 协商并缓存。
- `case_sensitive` 映射到后端能力；Linux NAS 预期为 true，底层文件系统大小写不敏感时可设为 false。
- `use_env_proxy` 默认 false，避免环境代理影响局域网 NAS。
- 不新增独立 WebDAV 超时配置：单文件上传超时沿用 `transfer.timeout.*`；最终放置改名超时与重试沿用 `transfer.rename.*`；元数据查询与默认流式读取使用客户端内固定合理超时（连接超时和单次读空闲超时，不限制持续有数据进展的长传输）。

路径语义：`destination.webdav.url` 表示 WebDAV 根地址，可以包含路径前缀；`destination.photos_root` / `ledger_root` 继续使用逻辑绝对路径，相对于 url 拼接；路径按段进行 UTF-8 URL 编码，禁止 `.` / `..` 段逃逸根路径；账本事件中的 `name` 仍为相对照片根目录的 POSIX 路径，与 local/SFTP 共享同一账本格式；拒绝 url 中携带凭据，日志中的 URL 与请求路径不得包含密码或 Authorization。

模板与诊断：`config init --profile client-webdav` 生成占位模板；`doctor` 离线检查配置字段、密码文件存在与权限、CA 可读性、风险开关与 extra 是否可用；在线检查连接成功/失败与脱敏原因，不主动写入照片目录做破坏性探测。

---

## 6. HTTPS 与自签证书

HTTPS 在 HTTP 外套一层 TLS 加密，用户名和密码不会明文经过局域网。证书是服务端在 TLS 握手时出示的“身份证明”；自签证书不是由系统默认信任的公共 CA 签发，客户端默认会拒绝。`ca_file` 把这张自签证书交给程序，明确信任它，比关闭校验安全得多。证书 SAN/CN 必须与访问主机名匹配；如果自签证书没有写当前访问地址，即使配置了 `ca_file`，主机名校验仍会失败。`verify_tls: false` 完全跳过证书与主机名校验，链路仍有加密，但无法防止中间人冒充 NAS，只作为显式降级并必须 warning。

决策表：

| 探测结果 | 推荐配置 |
|---|---|
| 证书 SAN 包含 url 的主机名/IP | `verify_tls: true` + `ca_file` |
| 证书 SAN 只包含另一个名字，url 使用 IP | `verify_tls: true` + `ca_file` + `tls_server_name`（推荐） |
| 证书 SAN 只包含另一个名字且该名字可解析 | 也可直接用该主机名的 HTTPS URL + `ca_file` |
| 无法或不愿维护 `ca_file` | 显式 `verify_tls: false` 并保留 warning；仍加密但不校验身份 |
| 只能使用明文 HTTP 端口 | 必须显式 `allow_insecure_http: true`；强烈不推荐 |

当前决策：对默认自签证书采用 `verify_tls: true` + `ca_file` + `tls_server_name`。如果后续在 NAS 系统设置中导入一张 SAN 包含当前访问 IP/域名且有效期更长的证书并指定 WebDAV 使用，则可省略 `tls_server_name`；该能力仍保留给其他 SAN 与访问地址不一致的通用 WebDAV 服务端。证书续期或重新生成后需重新导出 PEM 并更新 `ca_file`；这是部署运维事项，不改变后端实现契约。

探测脚本 `devtools/webdav_probe.py` 仅依赖标准库，要求显式指定测试根路径，只在该目录下创建唯一命名临时子目录，结束时删除自己创建的内容，不扫描或修改其他路径，不打印密码或 Authorization。默认严格校验 TLS，校验失败即 FAIL 且不发送凭据；URL 使用 IP 而证书 SAN 为主机名时可用 `--tls-server-name` 指定校验与 SNI 主机名（TCP 仍连接 URL 主机，与后端 `tls_server_name` 语义一致）；只有显式 `--insecure` 才允许跳过证书校验；明文 HTTP 必须显式 `--allow-insecure-http`。探测内容覆盖可用性、证书信息、认证挑战、PROPFIND/MKCOL/PUT/GET/DELETE/MOVE 行为、路径编码、大文件轮廓与代理开关。实机探测与验收结果见 [`../test-plans/fnos-webdav-test-plan.md`](../test-plans/fnos-webdav-test-plan.md)。

---

## 7. 协议与后端操作语义

本节只保留设计必须遵守的契约和权衡；逐方法实现细节以代码 docstring 为准。

### 7.1 HTTP 客户端

使用同步 HTTP 客户端，每个后端实例复用一个客户端，串行复用连接。不跟随重定向：WebDAV 的 PUT/MOVE 被重定向可能错误地改变方法或丢失请求体，遇到重定向直接报明确错误要求修正 URL。默认不信任环境代理。TLS 默认使用系统信任库并追加 `ca_file`；`verify_tls: false` 时使用不校验的 SSL 上下文并 warning。认证支持 Basic/Digest，auto 根据首次 401 协商并缓存，避免每个文件重复协商；密码只存在于内存，不写日志。`tls_server_name` 通过请求扩展传入 SNI/校验主机名，连接目标仍由 url 决定。

不使用 `OPTIONS Allow` 头推断能力：实机服务的 Allow 头可能不完整，但方法实际可用；能力以真实请求结果为准。上传超时使用上传引擎传入的单文件超时；流式上传在读取本地文件过程中检查总耗时预算，防止慢速卡死超出超时。默认不对失败请求做隐式重试：PUT 虽可覆盖临时路径，但超时/断连结果不确定；由 journal 与下一次幂等同步恢复，避免重复流量和错误状态判断。

### 7.2 错误映射原则

| 情况 | 映射与处理 |
|---|---|
| DNS 失败、连接失败、超时、5xx | 目标不可达错误，或结构化失败与明确错误文本 |
| 401、TLS 证书/主机名校验失败 | 认证错误，说明认证或证书问题，不输出密码 |
| 403 | 权限错误 |
| 404 | 按操作语义处理：exists 返回 false；list 返回空；delete 视为成功；读取/上传返回不存在错误 |
| 405 / 501 | 目标不支持错误，上传安全失败，不退化为覆盖写 |
| 412 | 不覆盖放置映射为 exists |
| 409 / 400 | 带状态码与路径的明确错误 |
| 413 / 507 | 请求过大/服务端空间不足，不记录为成功 |
| 畸形 XML 响应 | 明确错误，不把空结果当成目录为空导致账本误判 |

`exists`、`list_files` 等方法必须区分“404 不存在”和认证/权限/网络错误，后者绝不能伪装成不存在或空目录。

### 7.3 目录、读取与哈希

目录创建按路径段递归 MKCOL，重复创建视为已存在；进程内缓存已确认目录；并发创建冲突视为成功。目录列举使用 `Depth: 1` 逐层 BFS，不依赖 `Depth: infinity`；解析 multistatus 中的 href、大小、修改时间、资源类型；href 做百分号解码并正确剥离请求路径前缀，兼容绝对 URL 或相对路径；跳过目录自身、非文件资源和顶层 `.temp`；mtime 缺失为 None；404 根目录返回空列表，认证/网络错误抛出。

文本读取流式累计并严格 UTF-8 解码，账本段与边车有大小上限。`download_file` 通过 GET 流式写入本地文件，逐块处理不整文件入内存，返回实际写入字节数；实际累计字节受硬上限约束，不依赖服务端自报大小或 HTTP Range；本地写入失败抛出 OSError，部分文件由调用方清理。账本段写入使用同目录临时文件 PUT + MOVE 替换，失败尽力删除临时文件；不额外回读校验，严格拉取时仍会校验内容。删除操作 2xx 与 404 视为成功，其余抛出。

哈希枚举先按扩展名、mtime、size 过滤，只下载符合条件的文件；流式计算 SHA-256；单文件 404 可跳过并记录，认证失败、网络中断、5xx 必须中止并抛出，不能静默跳过导致审计把剩余文件误报为缺失。远端 shell 方法抛出不支持错误，绝不在本机执行。连接测试对根 URL 发轻量 PROPFIND 判断可达与认证成功，不要求照片根已存在。可写性探测请求最近存在祖先目录的当前用户权限集：包含写权限返回 writable，明确无写权限返回 unwritable，服务端不返回权限信息时返回 unknown（沿用 warning 后继续语义）；正常同步预检不主动写入目标，避免 dry-run 产生副作用。主机密钥检查返回 true，信任由 TLS 证书校验承担。

### 7.4 上传与放置

上传以流式文件对象 PUT，显式携带 Content-Length，不使用分块传输，兼容更多服务端/反代；2xx 视为成功，失败返回明确错误并尽力清理临时路径；不把整个文件读入内存。批量上传顺序逐个调用，复用连接，首个失败即返回失败。

不覆盖放置：先检查最终路径是否存在，已存在直接返回 exists，避免服务端忽略 `Overwrite: F` 时覆盖已有文件；不存在则发 MOVE，带绝对 Destination、`Overwrite: F` 与单次超时；2xx 返回 new，412 返回 exists；明确错误响应返回 error 或 exists，不探测不重试；超时、断连或 HTTP 408/429/5xx 时短超时探测最终/临时文件状态，按上传安全设计的四象限分类返回 new/exists/retry/error。任何情况下都不使用 `Overwrite: T` 做最终照片放置。

远端大小读取 HEAD Content-Length，缺失或无效时回退 PROPFIND；无法读取返回 None。远端哈希流式 GET 计算，失败返回 None，上传引擎按校验失败处理，冲突复用拒绝复用。fsync 为空操作并记录 debug。临时清理只接受合法 basename，拒绝路径分隔符与 `.`/`..`；过期清理只删除 mtime 可解析且早于阈值的文件，mtime 缺失跳过，不冒险删除；单文件删除失败记录 debug 并继续。

### 7.5 上传安全、账本与审计语义

最终文件不覆盖：预检查 + `Overwrite: F` + 412；服务端不支持 MOVE 时失败，不回退为 PUT 直接写最终路径或覆盖式 MOVE。上传后校验沿用上传引擎：默认 size 使用远端大小；hash/sample 会流式 GET 临时文件计算 SHA-256，产生额外下载流量。同名冲突复用始终下载目标文件计算完整 SHA-256，保持“同大小不同内容不误复用”的既有安全不变量。上传失败、校验失败、MOVE 失败时清理临时文件；中断残留由 journal 与过期清理处理。WebDAV 无 fsync，断电/服务端崩溃时的持久性由服务端保证，属于已知能力差异。

账本段格式、事件内容、`host_id` 目录结构、边车与现有后端完全一致，切换 SFTP/WebDAV 指向同一目录时账本可共享。账本段发布前先写临时文件，边车在段之后写，二者之间的崩溃窗口与现有 SFTP 语义一致。账本根/主机目录自动递归创建，不能假设父目录已存在。严格拉取、校验和恢复不依赖远端 shell。

审计与导入：不带 `--hash` 的审计正常支持；`audit --hash` 会流式下载全部或过滤后的远端照片计算哈希，文档和日志需提示带宽代价；`ledger import --from-nas` 与 `audit --hash --adopt` 在无远端 shell 时走客户端扫描，每个候选文件只下载一次，所有文件计算 SHA-256，仅账本未知路径额外解析元数据并生成 adopted 事件；认证/权限/网络错误中止且不写事件，列举后消失的 404 单文件跳过并记录 warning；本地临时文件逐个删除，峰值空间约为最大单文件。`verify-card` / `reconcile` 正常支持，依赖递归列目录。CLI 需要捕获目标端错误，避免 traceback 直接暴露给用户。

### 7.6 安全与日志红线

密码仅存在内存与权限受限的 `password_file`；不在 YAML、命令行参数、日志、异常、doctor JSON 中输出。拒绝 url 内嵌凭据；URL 解析/校验错误使用固定脱敏文案，不回显原始 URL、userinfo 凭据或底层解析异常文本。HTTP 明文默认拒绝，显式开启时 warning；`verify_tls: false` 必须 warning，文档不推荐。不记录 GPS 或照片内容；错误信息保留方法、脱敏路径、HTTP 状态码，便于排障但不泄露凭据。日志固定英文，用户可见提示走翻译。完整安全控制见 [`../security-hardening.md`](../security-hardening.md) SEC-07/SEC-10/SEC-11。

---

## 8. 不可信响应资源上限

远端 WebDAV 服务端响应视为不可信输入，客户端设置硬上限（模块级常量，测试可注入小阈值）：

| 项目 | 默认上限 | 行为 |
|---|---|---|
| 非 PROPFIND 响应体 | 64 KiB | 流式有界读取，拒绝非 identity 内容编码，按原始字节计数，超限失败 |
| PROPFIND XML 字节数 | 2 MiB | 网络层与解析层独立校验，超限失败 |
| PROPFIND 单响应条目数 | 10000 | 超限失败，不返回截断结果 |
| 目录遍历深度 / 总条目数 | 64 / 100000 | BFS 记录深度并累计条目，超限安全失败 |
| XML 嵌套深度 / 元素数 | 64 / 100000 | 显式栈迭代校验，防御深度/元素放大 |
| XML 编码 | 仅 UTF-8 | 拒绝 BOM、NUL 与非 UTF-8 声明，避免换编码绕过 DTD 检测 |
| DTD/ENTITY 声明 | 拒绝 | 标准库解析器不解析外部实体，显式拒绝配合大小/深度/条目上限防御放大 |
| 文本响应 | 16 MiB（边车 4 KiB） | 与账本段读取上限对齐，超限失败，不回显内容 |
| 下载临时文件 / GET 流 | 32 GiB 硬上限 | 逐块累计实际读取字节，Content-Length 仅用于提前拒绝，不能替代实际计数 |

非法 XML、超限响应、DTD/实体声明与超限下载均安全失败并记录英文 ERROR；`list_files` 不把空/截断结果当作空目录，避免账本误判。HEAD 请求没有响应体，其 Content-Length 表示目标文件大小，不套用非 HEAD 默认响应体上限。合法超大视频可使用 SFTP/local 或按需调整代码常量；当前单连接串行上传，不承诺并行吞吐。

---

## 9. 已知限制

- WebDAV 无服务端 SHA-256：冲突复用、hash/sample 校验与 `audit --hash` 需要下载内容，存在带宽代价。
- WebDAV 无 fsync：落盘持久性依赖服务端。
- WebDAV 无远端 shell：导入与采纳需要客户端逐个流式下载候选文件，本地临时磁盘需容纳最大单文件；元数据解析使用客户端媒体模块，部分 exiftool 可读的额外标签不在客户端解析范围内。
- `atomic_no_overwrite` 依赖服务端 MOVE 语义：单机顺序场景由存在性预检查与 `Overwrite: F` 保护；多主机并发向同一最终路径放置不同内容时，极端竞态仍依赖服务端 MOVE 的原子性。
- 明文 HTTP 与 `verify_tls: false` 属于显式降级，会降低凭据与传输安全。
- 响应资源上限用于防御不可信服务端/损坏响应与解压放大；超过上限时安全失败而不是截断继续。
- 当前单连接串行上传，不承诺并行吞吐。

---

## 10. 测试与验收入口

自动化测试使用仅标准库的内存 fake WebDAV 服务端，覆盖配置、认证/TLS、路径编码、PROPFIND、错误映射、上传引擎集成、账本往返、客户端导入/采纳、可选依赖与打包契约；不访问真实 NAS。测试分层与门禁见 [`../development.md`](../development.md)，本文不维护测试文件清单或测试数量。

fnOS 实机验收已完成，覆盖安装/诊断、首次与二次同步、校验、冲突复用与哈希后缀、不覆盖放置、中断与 journal 恢复、过期临时清理、账本拉取/严格校验、verify-card、reconcile、audit、客户端导入/采纳、安全失败、流式大文件与 SFTP 共享目录兼容性。少量条件性未覆盖项（导入/采纳 GET 403 分支、非合规服务端忽略 `Overwrite: F`）由 fake 自动化覆盖；部署注意事项与详细结果见 [`../test-plans/fnos-webdav-test-plan.md`](../test-plans/fnos-webdav-test-plan.md)。后续硬件/环境缺口见 [`../roadmap.md`](../roadmap.md)。
