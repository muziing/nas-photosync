# 在 NAS 上使用 Docker 运行

> 文档类型：安装指南
> 状态：当前（2026-12-14 已在 fnOS 实机验收）
> 适用平台：支持 Docker 的 NAS（fnOS / Synology / QNAP 等）
> 最后更新：2027-01-01

本页说明如何把 USB 读卡器插在 NAS 上，并让 NAS PhotoSync 在容器中直接读取卡、写入 NAS 本地照片目录与账本目录。该场景使用 `backend: local`，不需要 SSH。

---

## 1. 适用场景与限制

适用：

- NAS 能把 USB 存储自动挂载到某个目录；
- 该目录可以只读 bind mount 到容器；
- 照片与账本目录位于 NAS 持久存储，可以 bind mount 或使用命名卷；
- 镜像构建一次即可复用：NAS 只需拉取或离线导入，运行期不需要外网。

限制：

- 容器不负责挂载/卸载 SD 卡，也不运行 udev；
- 不要在容器内执行 `sudo`、`udisksctl` 或 `umount`；
- 不保证容器能看到宿主块设备，卡片稳定标识可能退化为全量哈希；
- 默认镜像为基础安装（不含 WebDAV 所需的 `httpx` extra，也不含可选的 `[timezone]` 扩展，使用内置后备偏移来源），可使用 `backend: local` 与 `sftp`；GHCR 同时发布带 `[timezone]` 扩展的官方 Timezone 变体（tag 追加 `-timezone`）；在容器内使用原生 `backend: webdav` 需自行使用 `--build-arg WITH_WEBDAV=1` 构建镜像，项目不发布官方 `-webdav` tag；两个构建参数可同时用于本地构建；容器在 NAS 本机运行时仍优先使用 `backend: local`；不提供原生 SMB/FTP 后端；
- 不自动擦卡、不自动弹出。

已验证环境：飞牛 fnOS（Debian 12）、Docker 28.5.2、Compose v2.40.3、x86_64、exfat 卡。其他 NAS 厂商与 ARM 架构尚未验证；设计与验收细节见 [`../dev/design/docker-deployment-design.md`](../dev/design/docker-deployment-design.md) 与 [`../dev/test-plans/nas-docker-test-plan.md`](../dev/test-plans/nas-docker-test-plan.md)。

---

## 2. 准备目录与权限

假设 NAS 上：

| 用途 | 宿主路径 | 容器路径 |
|---|---|---|
| 配置 | `./config` | `/config`（只读） |
| 本地状态 | `./state` | `/state` |
| 缓存 | `./cache` | `/cache` |
| 照片 | `/volume1/Photos` | `/photos` |
| 账本 | `/volume1/.nas-photosync/ledger` | `/ledger` |
| USB 卡根 | `/volumeUSB1` | `/cards`（只读） |
| udev 数据库 | `/run/udev` | `/run/udev`（只读） |

容器内用户 UID/GID 默认 `1000:1000`，需要与 NAS 照片目录的属主匹配。可以在 compose 中用 `user:` 覆盖，或在构建时传入 `PUID`/`PGID`。在 NAS 上查看目录属主 UID/GID 与当前用户 ID：

```bash
# 查看照片目录与账本目录的属主和权限；第 1 列是 UID:GID
stat -c '%u:%g %A %n' /volume1/Photos /volume1/.nas-photosync/ledger
# 查看当前登录用户的 UID/GID/组；用于判断 Compose 的 user: 该填什么
id
```

示例 compose 已启用运行期加固：容器根文件系统只读（`read_only: true`）、丢弃全部 Linux capabilities（`cap_drop: ["ALL"]`）、限制容器内进程数为 256（`pids_limit: 256`，降低 fork 炸弹或进程失控风险）、`no-new-privileges:true`；程序目录 `/app` 不可写，`/config` 以只读方式挂载，只有挂载的 `/state`、`/cache`、`/photos`、`/ledger` 与 `/tmp` 可写。`/tmp` 默认是 64 MB 的 tmpfs（`noexec,nosuid,nodev,mode=1777`）；若容器内 WebDAV 导入/校验需要临时保存更大的单个文件，请调大 compose 的 `tmpfs` 大小或改用专用持久卷。`watch` 单进程加少量短时子进程足够使用 `pids_limit: 256`，确有需要时可自行调大。

`/run/udev` 只读挂载让容器内的 `findmnt` 能读到卡的文件系统 UUID：有了稳定卡片标识，`fast-skip` 才能命中，重复插卡只需几秒。不挂载它时卡片标识会退化为 `unknown`，每次都做全量哈希（15 GB 卡约 3 分钟），并会向 `/cache` 写入一份同等大小的临时数据。如果容器仍读不到 UUID，再把 `source.card_id` 设为 `"off"` 显式跳过（注意 `off` 意味着放弃 fast-skip）。

部分 NAS（例如 fnOS）用附加组控制外接存储访问权限；如果容器读不到卡，可用 `group_add` 追加宿主上对应的组 ID，例如 `group_add: ["1000"]`。此外，外接存储的父目录（如 fnOS 的 `/vol00`）必须对容器用户**可穿越**，必要时执行 `chmod 711 /vol00`（只授予穿越权限，不授予列目录权限）。

---

## 3. 生成配置

容器内的 `/config` 以只读方式挂载，因此**交互式配置向导不适用于容器配置**：既不能在容器内写入 `/config`，`--interactive --profile nas-docker` 也会被拒绝并提示在 NAS 宿主机上生成模板。

请在一台已安装 `nasphotosync` 的机器上（或 NAS 宿主机；PyPI 安装或源码目录均可）生成模板：

```bash
# 在已安装 nasphotosync 的机器上生成容器模板；不会连接 NAS，也不会写入容器内 /config
nasphotosync config init --profile nas-docker
```

`nas-docker` 模板已固定使用容器路径 `/photos`、`/ledger`、`/state`、`/cache`、`/cards`，其余字段按需编辑。交互式向导与字段校验见 [`configuration.md`](configuration.md) 第 1.2 节，模板生成规则见 [`commands.md`](commands.md) 第 15 节。把生成的 `config.yaml` 放到宿主机的 `config/config.yaml`，按需在宿主机上编辑并重点检查：

```yaml
config_version: 2

source:
  scan_roots: ["/cards"]      # 容器内只扫描挂载进来的 USB 卡根目录
  discovery: fs               # 不依赖容器内 lsblk，只按 scan_roots 查找候选
  eject: never                # 不尝试卸载宿主卡，容器没有挂载/卸载权限
  card_id: auto               # 有 /run/udev 时可读到卡片 UUID；读不到才考虑 "off"
  watch:
    loop: true                # 常驻等待下一张卡；单次容器可改为 false

destination:
  backend: local              # 直接写容器内挂载的照片目录与账本目录
  local:
    photos_dir: /photos       # 对应宿主机 /volume1/Photos 的挂载点
    ledger_dir: /ledger       # 对应宿主机账本目录的挂载点，建议与照片目录分开

state:
  dir: /state                 # 必须持久化：SQLite、清单、账本镜像和 outbox 都在这里

cache:
  dir: /cache                 # 暂存缓存目录，需可写并挂载持久卷

logging:
  file: ""                    # 空字符串表示不写日志文件，只写 stderr（由 docker logs 收集）

feedback:
  sound:
    mode: "off"               # 容器/无头环境默认关闭声音
  notifications:
    mode: "off"               # 容器/无头环境默认关闭桌面通知
```

说明：

- `discovery: fs` 只扫描 `scan_roots`，不依赖容器内 `lsblk`；
- `eject: never` 保证容器不会尝试卸载宿主卡；
- `logging.file: ""` 让日志不写文件，只写 stderr（由 docker logs 收集）；
- `feedback` 关闭声音与通知（无桌面环境；完整行为见 [`notifications.md`](notifications.md)）。

---

## 4. 获取镜像并启动容器

镜像只需要构建一次：NAS 上既不需要构建，运行期也不需要联网（Python、venv 和依赖都已打进镜像）。拿到镜像有三种方式。

### 4.1 从 GHCR 拉取（推荐）

```bash
# 复制示例文件后编辑；不要直接修改示例，升级时可保留自己的 compose.yaml
cp docker/compose.example.yaml docker/compose.yaml
# 修改 compose.yaml 中的 NAS 路径、UID/GID（见第 2 节）和镜像 tag
docker compose -f docker/compose.yaml up -d
# 查看状态与最近日志，确认容器为 healthy 且没有配置错误
docker compose -f docker/compose.yaml ps
docker compose -f docker/compose.yaml logs --tail 50
```

GHCR 预构建两类镜像：默认基础镜像（不含 WebDAV 与 Timezone extra），以及启用 `[timezone]` 扩展的 Timezone 变体。稳定版本会发布：

- 默认镜像：`:<version>`、`:<major>.<minor>`、`:latest`；
- Timezone 变体：`:<version>-timezone`、`:<major>.<minor>-timezone`、`:latest-timezone`。

预发布版本（例如 `0.9.0rc1`）只发布明确的 `:<version>` 与 `:<version>-timezone`，不会移动 `:latest`、`:<major>.<minor>` 及其 `-timezone` tag。`latest` / `latest-timezone` 只跟随稳定版本；需要可复现部署时可把 `image` 或 `NAS_PHOTOSYNC_IMAGE` 固定到具体版本 tag。使用 Timezone 变体时，例如在启动时指定：

```bash
NAS_PHOTOSYNC_IMAGE=ghcr.io/muziing/nas-photosync:latest-timezone \
  docker compose -f docker/compose.yaml up -d
```

需要 WebDAV 或 WebDAV+Timezone 组合时，按第 4.2、4.3 节自行构建。

`ghcr.io` 无法直连时，可以先经镜像站拉取再重新打 tag（tag 必须与 compose 的 `image` 一致）：

```bash
# 先经镜像站拉取，再打回 compose 中使用的 ghcr.io 名称；两处 tag 必须一致
docker pull ghcr.m.daocloud.io/muziing/nas-photosync:latest
docker tag ghcr.m.daocloud.io/muziing/nas-photosync:latest \
  ghcr.io/muziing/nas-photosync:latest
```

### 4.2 从源码构建

```bash
# 在仓库根目录构建本地镜像；-t 指定本地 tag，升级/重建时覆盖同一个 tag
docker build -t nas-photosync:local .
# 用环境变量把 compose 的镜像名指向刚构建的本地镜像，然后启动
NAS_PHOTOSYNC_IMAGE=nas-photosync:local \
  docker compose -f docker/compose.yaml up -d
```

需要改镜像内的默认用户时，构建时追加 `--build-arg PUID=... --build-arg PGID=...`。

需要启用可选的 Timezone Finder（`[timezone]` extra，仅凭 GPS 坐标查询所在地时区）时，可直接使用 GHCR 的 `-timezone` 变体；需要自定义 PUID/PGID 或本地补丁时，也可用 `WITH_TIMEZONE=1` 构建本地镜像：

```bash
# WITH_TIMEZONE=1 在镜像内安装 timezone extra；使用本地 tag，避免与官方发布 tag 混淆
docker build --build-arg WITH_TIMEZONE=1 \
  -t nas-photosync:local-timezone .
# 把 compose 指向带 Timezone 支持的本地镜像
NAS_PHOTOSYNC_IMAGE=nas-photosync:local-timezone \
  docker compose -f docker/compose.yaml up -d
```

`WITH_TIMEZONE=1` 与 `WITH_WEBDAV=1` 相互独立，可单独使用也可同时传入。默认镜像不包含 `timezonefinder`；未启用该扩展时仍会按 EXIF 偏移、GPS 时钟差、同相机会话与配置默认时区解析拍摄时间偏移，`doctor --offline` 的 `timezone_extra` 会提示使用后备来源。需要同时启用 WebDAV 与 Timezone 时：

```bash
docker build --build-arg WITH_WEBDAV=1 --build-arg WITH_TIMEZONE=1 \
  -t nas-photosync:local-webdav-timezone .
```

### 4.3 可选：在容器内使用原生 WebDAV

容器运行在 NAS 本机时仍优先使用 `backend: local`。只有在容器不在 NAS 本机，或无法方便地把目标照片/账本目录 bind mount 进容器时，才需要考虑这条路径。项目不发布官方 `-webdav` 镜像 tag，需要自行构建：

```bash
# WITH_WEBDAV=1 在镜像内安装 webdav extra；使用本地 tag，避免与官方发布 tag 混淆
docker build --build-arg WITH_WEBDAV=1 \
  -t nas-photosync:local-webdav .
# 把 compose 指向带 WebDAV 支持的本地镜像
NAS_PHOTOSYNC_IMAGE=nas-photosync:local-webdav \
  docker compose -f docker/compose.yaml up -d
```

需要同时启用 Timezone 时区查询功能时，追加 `--build-arg WITH_TIMEZONE=1`，例如使用 tag `nas-photosync:local-webdav-timezone`。

配置与挂载要点：

- 在已安装 `nasphotosync` 的机器上执行 `nasphotosync config init --profile client-webdav` 生成模板（该模板只把后端设为 `webdav`，URL、用户名、密码文件、照片目录和账本目录留空），在宿主机上补全后放到 `config/config.yaml`；不要依赖容器内只读 `/config` 运行交互式向导；
- 密码文件放在宿主 `config/webdav.pass`（容器内 `/config/webdav.pass`），宿主上执行 `chmod 600`，不要写进 YAML；确保运行容器的 UID 能读取该文件；把 `destination.webdav.password_file` 填为 `/config/webdav.pass`；
- 自签证书的 `ca_file` 同样放在 `config/` 下，使用容器内路径 `/config/<证书文件名>`；
- `destination.webdav.url` 使用 NAS 的局域网地址，不能写 `127.0.0.1`（容器内的 `127.0.0.1` 指向容器自己）；
- WebDAV 后端不使用 `/photos`、`/ledger` 目标目录，但 `/config`、`/state`、`/cache` 和只读 `/cards` 仍需按前文挂载；保持 `/config` 只读即可；
- 使用前在容器内检查：

  ```bash
  docker exec nas-photosync nasphotosync --config /config/config.yaml \
    doctor --offline --json
  ```

  `webdav_extra`、`webdav_config` 等检查应为 ok；
- WebDAV 无远端 shell，`ledger import --from-nas` 与 `audit --hash --adopt` 会由客户端流式下载文件计算哈希与元数据，可能产生较大下载流量，并需要 `/tmp`（或系统临时目录）足以容纳最大单文件；compose 示例默认 `/tmp` 为 64 MB tmpfs，按上节说明调大；
- 离线分发同样可执行 `scripts/export-image.sh -t nas-photosync:local-webdav`，默认生成 `nas-photosync-local-webdav.tar.gz`。

### 4.4 离线导入镜像（NAS 不联网）

在任意已构建镜像的机器上导出压缩包：

```bash
# -t 指定要导出的本地镜像 tag；默认输出到当前目录的 nas-photosync-local.tar.gz
scripts/export-image.sh -t nas-photosync:local
# 生成 nas-photosync-local.tar.gz（约 110 MB）
```

拷贝到 NAS 后载入并启动：

```bash
# 解压并导入镜像层；文件名和镜像 tag 要与导出时一致
gunzip -c /tmp/nas-photosync-local.tar.gz | docker load
# 启动容器前把 compose 的镜像名指向导入的本地 tag
NAS_PHOTOSYNC_IMAGE=nas-photosync:local \
  docker compose -f docker/compose.yaml up -d
```

该方式只迁移镜像层：`/config`、`/state`、照片目录和账本目录仍要单独准备。离线导出同样适用于官方 Timezone 变体或本地构建标签（例如 `scripts/export-image.sh -t ghcr.io/muziing/nas-photosync:latest-timezone`）。

### 4.5 直接使用 docker run

```bash
# 多行命令中的反斜杠续行后不能紧跟 # 注释，因此各参数含义见下方列表
docker run -d \
  --name nas-photosync \
  --restart unless-stopped \
  --read-only \
  --cap-drop ALL \
  --pids-limit 256 \
  --security-opt no-new-privileges:true \
  --tmpfs /tmp:rw,nosuid,nodev,noexec,size=64m,mode=1777 \
  --user 1000:1000 \
  -e TZ=Asia/Shanghai \
  -v "$PWD/config:/config:ro" \
  -v "$PWD/state:/state" \
  -v "$PWD/cache:/cache" \
  -v /volume1/Photos:/photos \
  -v /volume1/.nas-photosync/ledger:/ledger \
  -v /volumeUSB1:/cards:ro,rslave \
  -v /run/udev:/run/udev:ro \
  ghcr.io/muziing/nas-photosync:latest
```

参数说明（按需替换宿主路径、`--user` 和镜像 tag）：

| 参数 | 作用 | 是否可调整 |
|---|---|---|
| `--name nas-photosync` | 容器名，供 `docker logs` / `docker exec` 使用 | 可修改；后续命令保持同名 |
| `--restart unless-stopped` | NAS 重启或容器异常退出后自动重启，手动停止除外 | 建议保留；临时排查可去掉 |
| `--read-only` | 容器根文件系统只读，只有挂载卷和 `/tmp` 可写 | 建议保留 |
| `--cap-drop ALL` | 丢弃全部 Linux capabilities | 建议保留；不需要特权操作 |
| `--pids-limit 256` | 限制容器内进程数，降低 fork 炸弹风险 | 单容器足够；确有需要可调大 |
| `--security-opt no-new-privileges:true` | 禁止进程通过 setuid 等方式提权 | 建议保留 |
| `--tmpfs /tmp:...size=64m,mode=1777` | `/tmp` 为 64 MB 内存盘，noexec/nosuid/nodev；WebDAV 导入/校验大文件时需调大 | 按最大单文件大小调整 |
| `--user 1000:1000` | 容器运行 UID:GID，必须能读写照片和账本目录 | 按 `stat`/`id` 结果修改 |
| `-e TZ=Asia/Shanghai` | 容器时区，影响日志和部分时间显示 | 改为你的 IANA 时区 |
| `-v "$PWD/config:/config:ro"` | 只读挂载配置文件与 WebDAV 密码文件 | 宿主机路径按实际修改，保持 `:ro` |
| `-v "$PWD/state:/state"` | 持久化本地缓存、清单、账本镜像和 outbox | 必须持久化，不要使用临时目录 |
| `-v "$PWD/cache:/cache"` | 上传暂存缓存目录 | 可改到空间充足的磁盘 |
| `-v /volume1/Photos:/photos` | 目标照片目录，对应配置中的 `/photos` | 换成实际照片路径 |
| `-v /volume1/.nas-photosync/ledger:/ledger` | 目标账本目录，对应配置中的 `/ledger` | 换成实际账本路径 |
| `-v /volumeUSB1:/cards:ro,rslave` | 只读挂载 USB 父目录并传播热插拔挂载事件 | 换成 NAS 的 USB 根目录，保持只读 |
| `-v /run/udev:/run/udev:ro` | 让容器读取卡片 UUID 以启用 fast-skip | 能挂载时建议保留；不能挂载时见第 2 节 |

默认命令是：

```text
nasphotosync watch --loop --config /config/config.yaml
```

`--loop` 会在每次同步后等待卡片移除，再等待下一张卡；卡一直插着时不会重复同步。

### 4.6 构建时网络受限

镜像默认使用固定到上游多架构 digest 的基础镜像：

```text
python:3.14-slim@sha256:f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76
ghcr.io/astral-sh/uv:0.13.14@sha256:c27ad011934a5ce853963fef628d402706dac38f6621bf9ccdae416e8fb225e8
```

并且不依赖 BuildKit 的 `docker/dockerfile` frontend 镜像。如果 NAS 或本机无法直连 Docker Hub / ghcr.io，有两种处理方式：

1. **给 Docker daemon 配置代理**（推荐，同时覆盖 `docker.io`、`ghcr.io` 和 Compose 构建）：

   ```bash
   # 为 Docker daemon 创建 systemd drop-in 目录
   sudo mkdir -p /etc/systemd/system/docker.service.d
   # 写入 daemon 代理环境变量；把 7890 换成你的代理端口
   sudo tee /etc/systemd/system/docker.service.d/http-proxy.conf >/dev/null <<'EOF'
   [Service]
   Environment="HTTP_PROXY=http://127.0.0.1:7890"
   Environment="HTTPS_PROXY=http://127.0.0.1:7890"
   Environment="NO_PROXY=localhost,127.0.0.1,::1"
   EOF
   # 重新加载 systemd 配置并重启 Docker 使代理生效（reload 不会重读 Environment=）
   sudo systemctl daemon-reload
   sudo systemctl restart docker
   ```

   修改 `Environment=` 后必须 `systemctl restart docker`，`reload` 不会重新读取。用 `docker info` 确认 `HTTP Proxy` / `HTTPS Proxy` 已生效。

2. **不改 daemon，改用构建参数**把基础镜像指向镜像站：

   ```bash
   # 用 --build-arg 把两个基础镜像指向镜像站；必须保留 @sha256 digest
   docker build \
     --build-arg PYTHON_IMAGE=docker.m.daocloud.io/library/python:3.14-slim@sha256:f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76 \
     --build-arg UV_IMAGE=ghcr.m.daocloud.io/astral-sh/uv:0.13.14@sha256:c27ad011934a5ce853963fef628d402706dac38f6621bf9ccdae416e8fb225e8 \
     -t nas-photosync:local .
   ```

   用 Compose 构建时，把同样的参数写进 `build.args`。覆盖镜像地址时应保留 `@sha256:` digest，不要退回到可变 tag；如果镜像站提供的 digest 与上游不同，先用 `docker buildx imagetools inspect <镜像:tag>` 核实后再固定。

注意：

- `registry-mirrors` 只影响 `docker.io`，不会代理 `ghcr.io`；
- 公共镜像站的可用性和速率由第三方维护，仓库默认值保持上游地址，需要时自行覆盖；
- 构建容器内的 `apt-get` 和 `uv sync` 使用容器自身网络，**不受 daemon 代理影响**；确实需要代理时，要同时传 `--network host`（构建容器与宿主共享 loopback）或把地址换成宿主网关 IP，例如：

  ```bash
  # 让构建容器使用宿主网络并传入代理；适用于 apt-get / uv sync 需要联网时
  docker build --network host \
    --build-arg HTTP_PROXY=http://127.0.0.1:7890 \
    --build-arg HTTPS_PROXY=http://127.0.0.1:7890 \
    -t nas-photosync:local .
  ```

---

## 5. USB 热插拔

Docker bind mount 默认不会把宿主后续发生的挂载事件传入容器。可选方案：

1. **推荐**：把 NAS 的 USB 父目录（例如 `/volumeUSB1`）只读 bind 到 `/cards`，并使用 `rslave` 传播；
2. 宿主在卡挂载完成后再启动/重启一次性容器；
3. 由宿主 udev/systemd 触发一次 `docker run --rm`，而不是常驻循环。

不同 NAS 厂商对 bind propagation 的支持不同，需要实机验证。不要为了热插拔给容器 `--privileged`。

---

## 6. 状态、账本与升级

- `/state` 必须持久化：SQLite、manifest、账本镜像、outbox、journal 和 `host_id` 都在这里；
- 不要删除 `/state/outbox`，它保存尚未推送的账本事件；
- NAS 账本仍是唯一真相，`/state` 丢失后可以从账本重建缓存（语义与恢复操作见 [`ledger-and-recovery.md`](ledger-and-recovery.md)）；
- 镜像内置 `exiftool`，可以在容器内直接执行 `nasphotosync --config /config/config.yaml ledger import --from-nas` 把 NAS 上已有照片补成 `adopted` 事件；
- 升级镜像后重启容器即可（更换镜像标签见第 4 节）；配置和 state 不会自动删除；
- 从使用 V1 账本的旧镜像升级到 V2 账本版本前，必须在宿主机上先按 [`ledger-and-recovery.md`](ledger-and-recovery.md) 第 3.2 节迁移账本、重建本地缓存；迁移工具不包含在容器镜像中，容器内也无法执行该工具。

---

## 7. 健康检查与日志

```bash
# 实时查看容器日志（日志文件为空时日志只写 stderr，由 docker logs 收集）
docker logs -f nas-photosync
# 在容器内做离线配置/目录自检；所有检查项应输出 ok，退出码 0
docker exec nas-photosync nasphotosync --config /config/config.yaml doctor --offline --json
# 查看容器内账本状态（需要 /state 已挂载）
docker exec nas-photosync nasphotosync status --json
```

镜像自带 `HEALTHCHECK`，默认执行 `doctor --offline`。`doctor` 发现配置或目录错误时返回 1，Docker 会标记容器不健康。

---

## 8. 故障排查

| 现象 | 检查 |
|---|---|
| 容器看不到卡 | 宿主是否已挂载；bind propagation 是否生效 |
| 一直显示等待卡 | `source.scan_roots` 是否指向宿主挂载父目录 |
| 每次都全量哈希 | 是否挂载了 `/run/udev`（只读）；否则卡片标识为 `unknown` |
| 容器读不到卡 | `/vol00` 等父目录权限；fnOS 用 `group_add` 追加 `Administrators` 组 |
| 文件写入失败 | 容器 UID/GID 是否对 `/photos`、`/ledger` 有写权限 |
| 账本推送失败 | `/state` 是否持久化；outbox 是否保留 |
| 构建时拉取基础镜像超时 | 给 daemon 配代理，或用 `--build-arg PYTHON_IMAGE=docker.m.daocloud.io/library/python:3.14-slim@sha256:...` 指向镜像站（保留 digest） |
| `ghcr.io` 不可达 | `--build-arg UV_IMAGE=ghcr.m.daocloud.io/astral-sh/uv:0.13.14@sha256:...`，或走 daemon 代理 |
| 容器内写入报错 `Read-only file system` | 只允许挂载的 `/state`、`/cache`、`/photos`、`/ledger` 与 `/tmp`；确认这些挂载存在且可写，必要时调大 `/tmp` tmpfs |
| 拉取预发布版本后 `latest` 没变化 | 预发布只发布明确的预发布 tag，不更新 `latest`；使用 `NAS_PHOTOSYNC_IMAGE=...:<版本>` 指定 |
| 容器反复 unhealthy | `doctor --offline --json` 的具体 check |
| WebDAV 配置下 `webdav_extra` 报错 | 是否误用了默认精简镜像；需使用 `WITH_WEBDAV=1` 自行构建的镜像 |
| 希望启用基于 GPS 坐标的时区查询 | 默认镜像不包含 `timezonefinder`；可改用 GHCR 的 `:latest-timezone` 变体，或用 `WITH_TIMEZONE=1` 自行构建；在 `doctor --offline` 查看 `timezone_extra` 是否提示使用后备来源 |
| WebDAV 密码文件权限错误 | 宿主 `config/webdav.pass` 是否为 `600` 且容器 UID 可读 |
| 容器内无法运行 `config init --interactive`，或提示 profile 不支持 | 容器 `/config` 只读，向导不适用于容器；在 NAS 宿主机用 `config init --profile nas-docker` 生成模板并编辑宿主机 `config/config.yaml` |
| WebDAV 下 `ledger import --from-nas` / `audit --hash --adopt` 很慢或临时空间不足 | WebDAV 无远端 shell，需逐个流式下载文件；检查网络带宽与容器 `/tmp` tmpfs 空间，或改用 `local` / SSH |

容器相关问题见本页第 8 节；WebDAV 连接/证书问题、必填项为空、升级与 PATH 等通用问题见 [`troubleshooting.md`](troubleshooting.md)。

---

## 下一步

- 首次安装、交互式配置与首次同步（非容器场景）见 [`quickstart.md`](quickstart.md)；
- 配置字段、交互式向导与 WebDAV 字段见 [`configuration.md`](configuration.md)（第 1.2、4.3 节）；
- 命令、退出码与系统集成见 [`commands.md`](commands.md)；
- 声音与通知见 [`notifications.md`](notifications.md)；
- 账本语义与定时维护见 [`ledger-and-recovery.md`](ledger-and-recovery.md)；
- 容器内只读诊断：显式指定挂载路径，例如 `nasphotosync inspect /cards/<卡挂载目录>`；`inspect` 与 `verify-card` 的自动枚举不读取 `source.scan_roots` / `source.discovery`，容器内必须显式传入路径；
- 完整排障见 [`troubleshooting.md`](troubleshooting.md)。

---

**相关**：[用户文档入口](README.md) · [命令参考](commands.md) · [配置参考](configuration.md) · [故障排查](troubleshooting.md)
