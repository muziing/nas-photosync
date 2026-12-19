# 发布流程

> 文档类型：发布操作手册
> 状态：当前
> 适用平台：Linux / Windows（发布机）
> 最后更新：2026-12-19
> 读者：维护者、发布负责人
>
> 相关文档：
> [`security-hardening.md`](security-hardening.md)（安全加固待办与发布安全门禁）、
> [`design/pypi-distribution-design.md`](design/pypi-distribution-design.md)、
> [`development.md`](development.md)、
> [`../user/install-linux-desktop.md`](../user/install-linux-desktop.md)、
> [`../user/install-windows.md`](../user/install-windows.md)

本文只描述发布操作。包名、Python 下限、产物内容和 trusted publishing 的
设计理由见 [`design/pypi-distribution-design.md`](design/pypi-distribution-design.md)。

> 当前状态：0.5.1 已于 2026-12-15、0.5.2 已于 2026-12-16、0.6.0 与 0.7.0 已于
> 2026-12-18 发布到 PyPI（0.7.0 已完成 TestPyPI 演练、GitHub Release 与 GHCR
> 镜像发布）。下面的首次发布配置步骤保留给后续维护者或重建发布环境时参考；
> 后续实机验收缺口见 [`roadmap.md`](roadmap.md) 第 4 节。

---

## 1. 发布前一次性配置

### 1.1 账号与项目名

- PyPI 账号：在 <https://pypi.org/account/register/> 注册，或在
  <https://pypi.org/account/login/> 登录；必须启用 2FA 并完成邮箱验证；
- TestPyPI 是独立账号：在 <https://test.pypi.org/account/register/> 注册；
- 发布使用 Trusted Publishing，**不需要在终端登录 PyPI**，也不需要保存
  API token；
- 首次发布前确认 `nas-photosync` 仍未被占用：

  ```bash
  curl -sS -o /dev/null -w '%{http_code}\n' \
    https://pypi.org/pypi/nas-photosync/json
  ```

  返回 `404` 表示名称可用。

### 1.2 PyPI / TestPyPI Trusted Publisher

登录 PyPI 后打开 <https://pypi.org/manage/account/publishing/>，选择
“Add a new pending publisher”（项目尚不存在时），填写：

| 字段 | 值 |
|---|---|
| PyPI Project Name | `nas-photosync` |
| Owner | `muziing` |
| Repository name | `nas-photosync` |
| Workflow name | `release.yml` |
| Environment name | `pypi` |

然后登录 <https://test.pypi.org/>，打开
<https://test.pypi.org/manage/account/publishing/>，用同样的项目名、Owner、
Repository 和 Workflow，Environment 填 `testpypi`。

说明：

- Workflow name 必须是 `.github/workflows/release.yml` 中的 `release.yml`，
  不能带路径；
- 首次成功上传后，pending publisher 会自动变成项目的 Trusted Publisher，
  不需要再创建 token；
- 如果改用 API token 手工上传，登录方式是在 `twine upload` 提示用户名时输入
  `__token__`，密码输入 PyPI token；这不是本项目的默认流程。

### 1.3 GitHub Environment

在仓库 Settings → Environments 中创建两个 environment：

- `pypi`：在 “Deployment branches and tags” 中选择
  “Selected branches and tags”，只添加 tag 规则 `v*`；
- `testpypi`：允许 `master` 分支或手动触发。

environment 名称必须与 PyPI/TestPyPI 页面填写的完全一致（区分大小写）。
不需要在 GitHub 保存 PyPI API token；workflow 使用 OIDC 临时凭据。

### 1.4 本地工具

```bash
uv --version
uvx twine --version
gh --version          # 可选，用于查看 workflow 运行
```

---

## 2. 版本与变更准备

1. 确认 `CHANGELOG.md` 的 `Unreleased` 已整理，写清用户可见变化；
2. 确认 `docs/user/` 中文文档与同目录 `.en.md` 英文镜像已同步；
3. 更新版本号：

   ```bash
   uv version --bump minor     # 例如 0.7.0 -> 0.8.0；按实际变更选择
   $EDITOR src/nas_photosync/core/version.py   # 同步 __version__
   ```

4. 校验版本一致：

   ```bash
   uv run python devtools/check-version.py
   ```

5. 更新 README 中的版本徽章/状态行（如果写死了版本号）。

---

## 3. 发布前门禁

发布前先检查安全加固状态：对照 [`security-hardening.md`](security-hardening.md)
确认 S0 项已完成；如确有原因暂缓，必须在发布记录中写明暂缓项、原因与风险，
并同步更新 [`roadmap.md`](roadmap.md) §4.4 和本文件日志。不得在 S0 项未确认的
情况下直接发布。

在干净工作区执行：

```bash
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run python devtools/check-docstrings.py
uv run python devtools/check-version.py
uv run pytest
uv run python devtools/check-coverage.py
uv run pytest tests/test_docs_links.py -q --no-cov
uv run pre-commit run --all-files
uv build
uv run python devtools/check-wheel.py dist/*.whl
uv run python devtools/check-sdist.py dist/*.tar.gz
uvx twine check dist/*
```

`devtools/check-wheel.py` 会检查 wheel 的必需数据、禁止内容和 metadata
（名称、Python 下限、版本，以及 `webdav` 可选依赖的 `Provides-Extra` /
`Requires-Dist` 与基础依赖隔离）；`devtools/check-sdist.py` 会检查 sdist 的必需用户
脚本，并拒绝个人笔记、`docs/dev/archive/` 过程文档、`devtools/` 开发脚本、
缓存、覆盖率与数据库文件。
需要人工复核时：

```bash
# wheel 必须包含的数据
unzip -l dist/nas_photosync-*.whl | grep -E 'locales/zh-Hans.json|py.typed|systemd/|udev/'

# wheel 不得包含仓库内容
unzip -l dist/nas_photosync-*.whl | grep -E 'tests/|docs/|scripts/' && exit 1

# sdist 必须包含用户脚本、文档、测试和 Docker 示例
tar tzf dist/nas_photosync-*.tar.gz | grep -E 'scripts/install-udev.sh|docs/README.md|tests/conftest.py|docker/compose.example.yaml'

# sdist 不得包含开发/验证脚本
tar tzf dist/nas_photosync-*.tar.gz | grep -E 'devtools/' && exit 1
```

干净安装冒烟：

```bash
TMP_HOME="$(mktemp -d)"
HOME="$TMP_HOME" uv tool install --force dist/nas_photosync-*.whl
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" --version
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" --lang zh-Hans --help
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" config init
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" doctor --offline
```

基础安装冒烟应确认环境中没有安装 `httpx`，且 `nasphotosync` 可正常运行。
WebDAV 后端已作为可选 extra 实现；发布时必须再在另一个干净环境安装 extra，
安装日志应包含 `httpx`，命令可正常执行：

```bash
TMP_HOME="$(mktemp -d)"
HOME="$TMP_HOME" uv tool install --force 'nas-photosync[webdav]'
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" --version
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" config init --profile client-webdav
```

Windows 至少要验证：

```powershell
uv tool install nas-photosync
nasphotosync --version
nasphotosync --help
nasphotosync watch --timeout 1
```

> 真实 udev / 读卡器 / NAS 验收仍按 `test-plans/` 执行，不要在发布前临时
> 修改系统挂载或运行破坏性命令。

---

## 4. TestPyPI 演练

1. 在 GitHub Actions 手动运行 `Release`，目标选择 `testpypi`；
2. workflow 会构建、校验并发布到 TestPyPI；
3. 在干净环境验证：

   ```bash
   uv tool install --default-index https://test.pypi.org/simple/ \
     --index https://pypi.org/simple/ --index-strategy unsafe-best-match \
     --force nas-photosync==0.7.0
   nasphotosync --version
   nasphotosync --help
   ```

4. 检查 TestPyPI 页面：README 链接、许可证、Python 版本、分类、文件列表；
5. 发现元数据问题先修代码，重新 bump 一个预发布版本（如 `0.7.0rc2`），
   不要覆盖已上传文件。

---

## 5. 正式发布

1. 确认 `master` 上所有 CI 通过，工作区干净；
2. 打 tag 并推送（需要当次明确授权）：

   ```bash
   git tag -a v0.7.0 -m "NAS PhotoSync 0.7.0"
   git push origin v0.7.0
   ```

3. `release.yml` 会构建 → 校验 → 发布 PyPI；`docker.yml` 同时构建默认 GHCR
   镜像（仍只发布 `<version>`、`<major>.<minor>`、`:latest`，不发布官方
   `-webdav` tag；WebDAV extra 仅通过本地 `WITH_WEBDAV=1` 构建启用）；
4. 在 GitHub Releases 中根据 `CHANGELOG.md` 写发布说明；
5. 发布后验证：

   ```bash
   uv tool install --force nas-photosync==0.7.0
   pipx install --force nas-photosync==0.7.0
   nasphotosync --version
   ```

6. 在 Linux 桌面执行一次 `sudo nasphotosync system install-udev` +
   插卡同步；在无头 Linux 上执行 `sudo nasphotosync system install-udev
   --automount --dry-run` 并在实机验证插卡自动只读挂载与自动卸载；在 Windows
   执行一次 `watch`。

---

## 6. 发布失败与回滚

| 情况 | 处理 |
|---|---|
| 构建失败 | 修代码，删除本地 tag，重新打 tag；不要修改已发布版本 |
| 上传失败、产物未出现在 PyPI | 重新运行 workflow；若文件名已存在，PyPI 会拒绝，需要 bump 版本 |
| metadata/README 有误 | 修代码并发布 patch 版本；必要时在 PyPI yank 旧版本 |
| 安装后命令不可用 | 检查 `[project.scripts]`、wheel 内容和 PATH；发布 patch |
| 系统模板错误 | 修模板并补测试；已安装用户重新运行 `system install-*` |

PyPI 不允许覆盖已上传文件名。任何内容变化都必须使用新版本号。

---

## 7. 发布后维护

- 更新 README 的当前版本说明（去掉“首次发布准备中”）、`docs/dev/roadmap.md`
  第 1 节和 PyPI 设计文档状态；
- 把 `CHANGELOG.md` 的 `Unreleased` 清空，保留新版本小节；
- 关闭相关 issue / PR，删除已合并的本地分支；
- 记录发布结果：PyPI 版本、日期、TestPyPI 演练结果、实机验收范围。
