# 发布流程

> 文档类型：发布操作手册
> 状态：当前
> 适用平台：Linux / Windows（发布机）
> 最后更新：2027-01-01
> 读者：维护者、发布负责人
>
> 相关文档：
> [`release-setup.md`](release-setup.md)（首次发布、Trusted Publisher 与仓库保护配置）、
> [`security-hardening.md`](security-hardening.md)（安全加固基线与发布安全门禁）、
> [`design/pypi-distribution-design.md`](design/pypi-distribution-design.md)（分发设计理由）、
> [`development.md`](development.md)（开发环境、日常门禁与命令清单）、
> [`../user/install-linux-desktop.md`](../user/install-linux-desktop.md)、[`../user/install-windows.md`](../user/install-windows.md)

本文只描述每次发布的操作步骤。包名、Python 下限、产物内容、Trusted Publishing 与供应链的设计理由见 [`design/pypi-distribution-design.md`](design/pypi-distribution-design.md) 与 [`security-hardening.md`](security-hardening.md)；开发环境初始化与完整质量门禁命令见 [`development.md`](development.md) §2.3；当前发布状态与版本验收记录见 [`roadmap.md`](roadmap.md) 与 `CHANGELOG.md`。示例命令中的 `0.11.0` 是版本示例，实际执行时替换为本次发布版本。

---

## 1. 首次配置

首次发布、迁移发布环境或重建发布配置时，先按 [`release-setup.md`](release-setup.md) 完成：

- PyPI / TestPyPI 账号与 Trusted Publisher；
- GitHub Environment（`pypi` / `testpypi`）、`master` 分支保护与 `v*` tag 保护；
- 本地工具与供应链基线（Action SHA 固定、`uv_build` / `twine` 锁定、Docker digest 流程）。

已配置好的仓库每次发布不需要重复这些步骤。

---

## 2. 版本与变更准备

1. 整理 `CHANGELOG.md`：确认本次发布的版本小节已写清用户可见变化（尚未发布的变更可暂记在 `Unreleased`）；
2. 确认 `docs/user/` 与 `docs/dev/` 中文文档与同目录 `.en.md` 英文镜像已同步；
3. 更新版本号：

   ```bash
   uv version --bump minor     # 例如 0.10.0 -> 0.11.0；按实际变更选择，自动更新 pyproject.toml 与 uv.lock
   $EDITOR src/nas_photosync/core/version.py   # 同步 __version__
   ```

   若手动修改 `pyproject.toml` 的 `version`，必须同时运行 `uv lock` 更新 `uv.lock` 中的项目版本，否则 `uv sync --locked` / `uv lock --check` 会失败。

4. 校验版本一致：

   ```bash
   uv run python devtools/checks/check-version.py
   ```

5. 更新 README 中的版本徽章/状态行（如果写死了版本号）；
6. 确认没有浮动的 Action 引用或 `uvx` 发布工具调用（`tests/test_supply_chain.py` 与 CI 会检查）；
7. 如升级 Docker 基础镜像或 uv 镜像，按 [`release-setup.md`](release-setup.md) §4 的 digest 流程同步更新 `Dockerfile`、测试与设计文档，重新构建默认、WebDAV 与 Timezone 三个镜像变体并运行 `devtools/release/check-docker-image.py`；确认 `docker.yml` 的发布标签规则与 provenance/SBOM 参数未被意外移除（`tests/integration/test_docker_assets.py` 覆盖）。

---

## 3. 发布前门禁

发布前先检查安全加固状态（安全门禁）：

- [ ] 对照 [`security-hardening.md`](security-hardening.md) 确认 S0 项全部已完成；
- [ ] 确认本次发布适用范围内的安全加固项（S1/S2 中与本次变更相关的项）已完成；
- [ ] 如确有原因暂缓，必须在发布记录中写明暂缓项、原因与风险，并同步更新 [`roadmap.md`](roadmap.md) 的安全加固状态与 `CHANGELOG.md` 发布说明。

不得在 S0 项或当前适用安全项未确认的情况下直接发布。

在干净工作区先执行 [`development.md`](development.md) §2.3 的完整质量门禁（含 `uv sync --locked --group docs`、静态检查、全量测试、覆盖率、文档检查、`mkdocs build --strict` 与 `pre-commit run --all-files`），然后再执行以下发布专属步骤：

```bash
uv lock --check
uv run --locked pytest tests/test_supply_chain.py -q --no-cov
# 修改 Docker 相关文件时额外执行（需要本机 Docker daemon；tag 按本次版本替换）
uv run --locked pytest tests/integration/test_docker_assets.py -q --no-cov
docker build -t nas-photosync:<version>-local .
docker build --build-arg WITH_WEBDAV=1 -t nas-photosync:<version>-local-webdav .
docker build --build-arg WITH_TIMEZONE=1 -t nas-photosync:<version>-local-timezone .
python3 devtools/release/check-docker-image.py --variant default nas-photosync:<version>-local
python3 devtools/release/check-docker-image.py --variant webdav nas-photosync:<version>-local-webdav
python3 devtools/release/check-docker-image.py --variant timezone nas-photosync:<version>-local-timezone
docker compose -f docker/compose.example.yaml config --quiet
uv build --no-build-isolation
uv run --locked python devtools/release/check-wheel.py dist/*.whl
uv run --locked python devtools/release/check-sdist.py dist/*.tar.gz
uv run --locked twine check dist/*
sha256sum dist/*.whl dist/*.tar.gz > SHA256SUMS
```

`devtools/release/check-wheel.py` 检查 wheel 的必需数据、禁止内容和 metadata（名称、Python 下限、版本，以及 `webdav` / `timezone` 可选依赖的 `Provides-Extra` / `Requires-Dist` 与基础依赖隔离）；`devtools/release/check-sdist.py` 检查 sdist 的必需用户脚本，并拒绝个人笔记、`docs/dev/archive/` 过程文档、`devtools/` 开发脚本、缓存、覆盖率与数据库文件。需要人工复核时：

```bash
unzip -l dist/nas_photosync-*.whl | grep -E 'locales/zh-Hans.json|py.typed|systemd/|udev/'
unzip -l dist/nas_photosync-*.whl | grep -E 'tests/|docs/|scripts/' && exit 1
tar tzf dist/nas_photosync-*.tar.gz | grep -E 'scripts/install-udev.sh|docs/README.md|tests/conftest.py|docker/compose.example.yaml'
tar tzf dist/nas_photosync-*.tar.gz | grep -E 'devtools/' && exit 1
```

干净安装冒烟：

```bash
TMP_HOME="$(mktemp -d)"
mkdir -p "$TMP_HOME/photos" "$TMP_HOME/ledger"
HOME="$TMP_HOME" uv tool install --force dist/nas_photosync-*.whl
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" --version
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" --lang zh-Hans --help
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" config init --profile client-local
CONFIG="$TMP_HOME/.config/nas-photosync/config.yaml"
sed -i "s|^    photos_dir: ''\$|    photos_dir: '$TMP_HOME/photos'|" "$CONFIG"
sed -i "s|^    ledger_dir: ''\$|    ledger_dir: '$TMP_HOME/ledger'|" "$CONFIG"
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" doctor --offline
```

基础安装冒烟应确认候选 wheel 正常运行，且对应工具环境没有安装 `httpx` 或 `timezonefinder`。`webdav` 与 `timezone` 是可选 extra：发布时必须再在另一个干净环境从候选 `dist/` 中的 wheel 分别安装 `[webdav]` 与 `[timezone]` extra（不能只从已发布版本安装），确认对应依赖已安装且命令可正常执行：

```bash
WHEEL="$(ls dist/nas_photosync-*.whl)"
TMP_HOME="$(mktemp -d)"
HOME="$TMP_HOME" uv tool install --force "$WHEEL"
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" --version
HOME="$TMP_HOME" "$TMP_HOME/.local/share/uv/tools/nas-photosync/bin/python" \
  -c "import httpx"   # 基础安装缺少 httpx，导入应失败
HOME="$TMP_HOME" "$TMP_HOME/.local/share/uv/tools/nas-photosync/bin/python" \
  -c "import timezonefinder"   # 基础安装缺少 timezonefinder，导入应失败
HOME="$TMP_HOME" uv tool install --force "${WHEEL}[webdav]"
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" --version
HOME="$TMP_HOME" "$TMP_HOME/.local/share/uv/tools/nas-photosync/bin/python" \
  -c "import httpx"
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" config init --profile client-webdav
HOME="$TMP_HOME" uv tool install --force "${WHEEL}[timezone]"
HOME="$TMP_HOME" "$TMP_HOME/.local/bin/nasphotosync" --version
HOME="$TMP_HOME" "$TMP_HOME/.local/share/uv/tools/nas-photosync/bin/python" \
  -c "import timezonefinder; from nas_photosync.media.timezone import timezonefinder_available; raise SystemExit(0 if timezonefinder_available() else 1)"
```

基础安装的 `import httpx` 与 `import timezonefinder` 应失败（对应依赖未安装），安装对应 extra 后应成功。不得回退为从 PyPI 安装最新版本。

Windows 至少要验证：

```powershell
uv tool install nas-photosync
nasphotosync --version
nasphotosync --help
nasphotosync watch --timeout 1
```

> 真实 udev / 读卡器 / NAS 验收仍按 `test-plans/` 执行，不要在发布前临时修改系统挂载或运行破坏性命令。

---

## 4. TestPyPI 演练

1. 在 GitHub Actions 手动运行 `Release`，目标选择 `testpypi`；
2. workflow 会构建、校验并发布到 TestPyPI；
3. 在干净环境验证：

   ```bash
   uv tool install --default-index https://test.pypi.org/simple/ \
     --index https://pypi.org/simple/ --index-strategy unsafe-best-match \
     --force nas-photosync==0.11.0
   nasphotosync --version
   nasphotosync --help
   ```

4. 检查 TestPyPI 页面：README 链接、许可证、Python 版本、分类、文件列表；
5. 发现元数据问题先修代码，重新 bump 一个预发布版本（如 `0.11.0rc2`），不要覆盖已上传文件。

---

## 5. 正式发布

1. 确认 `master` 上所有 CI 通过，工作区干净；
2. 打 tag 并推送（需要当次明确授权）：

   ```bash
   git tag -s v0.11.0 -m "NAS PhotoSync 0.11.0"
   git tag -v v0.11.0   # 验证签名
   git push origin v0.11.0
   ```

   如本机未配置签名密钥，可临时使用 `git tag -a`，但应尽快补齐签名策略并在发布记录中注明；tag 保护规则与 environment 审批仍必须生效。

3. `release.yml` 仅在 `push` `v*` tag 事件触发正式 PyPI 发布，`workflow_dispatch`（`target=testpypi`）只用于演练；构建前校验 tag 提交位于 `master` 历史且与版本一致，构建 → `twine check` → 冒烟后生成 `SHA256SUMS`，经 `pypi` environment 人工审批、发布前 `sha256sum -c` 复核后发布 PyPI；
4. `docker.yml` 的 smoke job 在修改 Docker 相关文件的 PR、手动触发与推送 `v*` tag 时构建并校验默认、WebDAV、Timezone 三个变体镜像；其他 PR 仅快速报告成功以满足分支保护必需检查；publish job 校验 tag 属于 `origin/master` 历史且版本一致后登录 GHCR 并同时构建默认镜像与 Timezone 变体：稳定版本默认镜像发布 `<version>`、`<major>.<minor>`、`:latest`，Timezone 变体发布 `<version>-timezone`、`<major>.<minor>-timezone`、`:latest-timezone`，两者都附带 provenance（`mode=max`）与 SBOM attestation；预发布版本（如 `v0.11.0rc1`）只发布明确的 `:<version>` 与 `:<version>-timezone` 预发布 tag，不移动 `:latest`、`:<major>.<minor>` 及其 `-timezone` tag；不发布官方 `-webdav` tag，WebDAV extra 仅通过本地 `WITH_WEBDAV=1` 构建启用；
5. 在 GitHub Releases 中根据 `CHANGELOG.md` 写发布说明；确认发布前后的 `SHA256SUMS` 与 PyPI JSON API 中的 `digests.sha256` 一致；
6. 发布后验证：

   ```bash
   uv tool install --force nas-photosync==0.11.0
   pipx install --force nas-photosync==0.11.0
   nasphotosync --version
   ```

7. 在 Linux 桌面执行一次 `sudo "$(command -v nasphotosync)" system install-udev` + 插卡同步；在无头 Linux 上先用 `nasphotosync system install-udev --automount --dry-run` 预览，再以 root 安装并实机验证插卡自动只读挂载与自动卸载；在 Windows 执行一次 `watch`。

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

- 更新 README 的当前版本/状态说明、[`roadmap.md`](roadmap.md) 第 1 节和 PyPI 设计文档状态；
- 确认 `CHANGELOG.md` 已保留新版本小节并更新底部 compare 链接（如有 `Unreleased` 小节，清空或移除）；
- 关闭相关 issue / PR，删除已合并的本地分支；
- 记录发布结果：PyPI 版本、日期、TestPyPI 演练结果、实机验收范围。
