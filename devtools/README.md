# 开发工具目录说明

本目录位于项目根目录，存放仅本地开发、CI、发布校验和 Windows 实机验收使用的工具脚本。`devtools/**` 不随 sdist、wheel 或容器镜像分发；面向用户的脚本在 [`../scripts/`](../scripts/README.md)。

---

## 1. 工具清单

| 文件 | 作用 |
|---|---|
| `check-docstrings.py` | 检查 `src/nas_photosync` 模块/类/函数 docstring 覆盖率 |
| `check-version.py` | 校验 `pyproject.toml`、`core/version.py` 与期望 tag 版本一致 |
| `check-coverage.py` | 读取 `.coverage`，分别检查行/分支覆盖率门禁 |
| `check-wheel.py` | 检查 wheel 必需运行数据、禁止内容与 metadata（含 `webdav` extra 与基础依赖隔离） |
| `check-sdist.py` | 检查 sdist 必需用户脚本，拒绝个人笔记、过程文档与 `devtools/` |
| `check-docker-image.py` | 在无网络、丢弃全部 capability、只读根文件系统与 `no-new-privileges` 的隔离容器中校验默认镜像不含 httpx、`WITH_WEBDAV=1` 镜像可导入 httpx |
| `check-windows-compat.py` | 静态检查测试中的 Windows 不兼容模式（非法 UTF-8 `os.fsdecode`、未保护的符号链接/FIFO、控制字符路径、本地路径校验中的 POSIX 根路径字面量） |
| `webdav_probe.py` | 原生 WebDAV 实机探测：TLS/认证/PROPFIND/MOVE 语义与上传限制，只操作指定测试根目录；TLS 校验失败即标 FAIL 停止发送凭据（仅 `--insecure` 跳过校验），明文 HTTP 需显式 `--allow-insecure-http` |
| `windows/setup-win-e2e.ps1` | 创建 Windows 实机验收的隔离目录与测试配置 |
| `windows/run-win-smoke.ps1` | Windows 自动化冒烟检查（不访问真实 NAS/读卡器） |
| `windows/config.win-e2e.example.yaml` | Windows 实机验收配置模板 |

这些脚本通过 `.pre-commit-config.yaml`、`.github/workflows/` 和`docs/dev/development.md` 中的命令统一调用。新增开发脚本时放到本目录，并在此表登记，不要放到 `scripts/` 用户脚本目录。

---

## 2. 常用入口

```bash
# 本地质量门禁
uv run python devtools/check-docstrings.py
uv run python devtools/check-version.py
uv run python devtools/check-windows-compat.py
uv run pytest
uv run python devtools/check-coverage.py

# 构建产物校验（先 uv sync --locked 安装锁定的 uv-build 后端）
uv build --no-build-isolation
uv run --locked python devtools/check-wheel.py dist/*.whl
uv run --locked python devtools/check-sdist.py dist/*.tar.gz

# 本地镜像内容校验（需要 Docker）
python3 devtools/check-docker-image.py --variant default nas-photosync:local
python3 devtools/check-docker-image.py --variant webdav nas-photosync:local-webdav
```

`windows/setup-win-e2e.ps1` 会先校验会写入配置或作为路径使用的参数，拒绝换行与控制字符并校验 `-NasPort` 在 1–65535 之间；写入模板的双引号 YAML 字符串前会转义反斜杠与双引号，避免参数值改写配置结构。校验失败时不会创建测试目录或配置文件。

Windows 验收工具的使用步骤见[`docs/dev/test-plans/windows-test-plan.md`](../docs/dev/test-plans/windows-test-plan.md)。
