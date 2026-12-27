"""
Docker 镜像资产与导出脚本契约检查

覆盖：

- Dockerfile 的默认基础安装与 ``WITH_WEBDAV=1`` / ``WITH_TIMEZONE=1`` 可选构建分支；
- 基础镜像 digest 固定、``uv sync --locked`` 与 ``/app`` 只读属主；
- ``.dockerignore`` 与 ``.gitignore`` 的敏感/开发产物排除对齐；
- Compose 示例默认仍使用 ``local`` 场景镜像，不启用 WebDAV 或 Timezone 变体，
  并启用只读根文件系统、丢弃 capability、tmpfs 与进程数限制；
- Docker 发布 workflow 权限拆分、无凭据 smoke（含默认、WebDAV、Timezone 变体）、
  官方发布默认与 Timezone 变体，以及不新增官方 ``-webdav`` tag；
- Docker 发布标签使用 PEP 440 规则且仅稳定版本移动 ``latest``，预发布只
  发布明确预发布 tag；仅 tag push 发布，并在登录/推送前校验 tag 属于
  ``master`` 历史且与项目版本一致；附带 provenance/SBOM attestation；
- ``export-image.sh`` 默认输出文件名保留完整 tag；
- 镜像内容校验脚本的隔离参数、变体检查与失败处理。
"""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = PROJECT_ROOT / "Dockerfile"
DOCKERIGNORE = PROJECT_ROOT / ".dockerignore"
GITIGNORE = PROJECT_ROOT / ".gitignore"
COMPOSE_EXAMPLE = PROJECT_ROOT / "docker" / "compose.example.yaml"
DOCKER_WORKFLOW = PROJECT_ROOT / ".github" / "workflows" / "docker.yml"
EXPORT_SCRIPT = PROJECT_ROOT / "scripts" / "export-image.sh"
CHECK_DOCKER_IMAGE = PROJECT_ROOT / "devtools" / "release" / "check-docker-image.py"


def _ignore_patterns(path: Path) -> set[str]:
    """
    读取忽略文件中的非注释模式

    Args:
        path: ``.gitignore`` 或 ``.dockerignore`` 路径

    Returns:
        去除空白与注释后的模式集合
    """
    patterns: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        patterns.add(stripped)
    return patterns


def _load_check_docker_image_module():
    """按路径加载镜像内容校验脚本模块"""
    spec = importlib.util.spec_from_file_location(
        "check_docker_image", CHECK_DOCKER_IMAGE
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_dockerfile_webdav_build_arg_is_opt_in() -> None:
    """默认构建不安装 extra，仅显式 build-arg 分支安装对应可选依赖"""
    text = DOCKERFILE.read_text(encoding="utf-8")

    assert re.search(r"^ARG WITH_WEBDAV=0$", text, re.MULTILINE)
    assert re.search(r"^ARG WITH_TIMEZONE=0$", text, re.MULTILINE)
    assert 'case "${WITH_WEBDAV}:${WITH_TIMEZONE}" in' in text
    assert text.count("--extra webdav") == 2
    assert text.count("--extra timezone") == 2
    assert re.search(
        r"0:0\)\s+uv sync --locked --no-dev --no-editable --no-cache ;;", text
    )
    assert re.search(
        r"1:0\)\s+uv sync --locked --no-dev --no-editable --no-cache "
        r"--extra webdav ;;",
        text,
    )
    assert re.search(
        r"0:1\)\s+uv sync --locked --no-dev --no-editable --no-cache "
        r"--extra timezone ;;",
        text,
    )
    assert re.search(
        r"1:1\)\s+uv sync --locked --no-dev --no-editable --no-cache "
        r"--extra webdav --extra timezone ;;",
        text,
    )
    assert re.search(
        r'\*\)\s+echo "WITH_WEBDAV and WITH_TIMEZONE must be 0 or 1" >&2; '
        r"exit 2 ;;",
        text,
    )
    # --locked 校验 pyproject.toml 与 uv.lock 一致；镜像构建不再使用较弱的 --frozen
    assert "--frozen" not in text
    assert text.count("uv sync --locked --no-dev --no-editable --no-cache") == 4


def test_dockerfile_build_stage_keeps_build_artifacts_out_of_runtime() -> None:
    """builder 阶段使用 uv 安装依赖，runtime 只复制 venv 与 LICENSE"""
    text = DOCKERFILE.read_text(encoding="utf-8")
    builder = text.split("FROM ${PYTHON_IMAGE} AS builder", 1)[1].split(
        "FROM ${PYTHON_IMAGE} AS runtime", 1
    )[0]
    runtime = text.split("FROM ${PYTHON_IMAGE} AS runtime", 1)[1]

    # 构建工具与源码只进入 builder，且不在最终镜像中留下 uv 缓存或字节码
    assert "COPY --from=uv /uv /uvx /bin/" in builder
    assert "COPY src ./src" in builder
    assert "UV_COMPILE_BYTECODE=0" in builder
    assert "--no-cache" in builder
    assert "COPY --from=uv /uv /uvx /bin/" not in runtime
    assert "COPY src ./src" not in runtime
    assert "uv sync" not in runtime
    assert "COPY --from=builder /app/.venv /app/.venv" in runtime
    assert "COPY LICENSE /app/LICENSE" in runtime
    assert "UV_COMPILE_BYTECODE" not in runtime
    assert "PYTHONDONTWRITEBYTECODE=1" in runtime
    assert 'PATH="/app/.venv/bin:${PATH}"' in runtime


def test_dockerfile_pins_base_images_and_protects_app() -> None:
    """基础镜像固定 tag 与 digest，镜像内 /app 不归运行用户可写"""
    text = DOCKERFILE.read_text(encoding="utf-8")
    digest_re = re.compile(r"^ARG (?P<name>PYTHON_IMAGE|UV_IMAGE)=(?P<ref>\S+)$")

    refs: dict[str, str] = {}
    for line in text.splitlines():
        match = digest_re.match(line)
        if match is not None:
            refs[match.group("name")] = match.group("ref")
    assert set(refs) == {"PYTHON_IMAGE", "UV_IMAGE"}
    for name, ref in refs.items():
        assert "@sha256:" in ref, f"{name} must be pinned by digest: {ref}"
        image_and_tag, digest = ref.rsplit("@", 1)
        assert ":" in image_and_tag, f"{name} must keep an explicit tag: {ref}"
        assert re.fullmatch(r"sha256:[0-9a-f]{64}", digest), ref
    assert refs["PYTHON_IMAGE"] == (
        "python:3.14-slim@sha256:"
        "f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76"
    )
    assert refs["UV_IMAGE"] == (
        "ghcr.io/astral-sh/uv:0.13.14@sha256:"
        "c27ad011934a5ce853963fef628d402706dac38f6621bf9ccdae416e8fb225e8"
    )
    # /app 保持 root 所有，运行用户只能写显式挂载的持久化目录
    chown_lines = [line for line in text.splitlines() if "chown" in line]
    assert chown_lines
    assert all("/app" not in line for line in chown_lines)
    assert "/config /state /cache /photos /ledger /cards" in "\n".join(chown_lines)


def test_dockerignore_excludes_sensitive_and_dev_artifacts() -> None:
    """.dockerignore 补齐敏感文件与开发产物，并与 .gitignore 的关键安全项对齐"""
    dockerignore = _ignore_patterns(DOCKERIGNORE)
    gitignore = _ignore_patterns(GITIGNORE)
    required = {
        ".local-notes/",
        ".env*",
        ".vscode/",
        ".idea/",
        "config/",
        "*.db*",
        "*.sqlite*",
        "__pycache__/",
        "*.pyc",
        "*.pem",
        "*.key",
        "*.log",
    }
    assert required <= dockerignore
    assert required <= gitignore
    # 运行镜像只需要项目元数据、锁文件、README/LICENSE 与源码
    assert {"pyproject.toml", "uv.lock", "README.md", "LICENSE", "src"}.isdisjoint(
        dockerignore
    )


def test_compose_example_keeps_default_local_image() -> None:
    """Compose 示例默认仍使用精简镜像且不包含 build 段"""
    data = yaml.safe_load(COMPOSE_EXAMPLE.read_text(encoding="utf-8"))
    service = data["services"]["nas-photosync"]

    assert service["image"] == (
        "${NAS_PHOTOSYNC_IMAGE:-ghcr.io/muziing/nas-photosync:latest}"
    )
    assert "build" not in service
    assert "webdav" not in str(service["image"]).lower()
    assert "timezone" not in str(service["image"]).lower()
    # 运行期加固：只读根文件系统、丢弃全部 capability、限制提权、tmpfs 与进程数
    assert service["read_only"] is True
    assert service["cap_drop"] == ["ALL"]
    assert service["security_opt"] == ["no-new-privileges:true"]
    assert service["user"] == "1000:1000"
    assert service["pids_limit"] == 256
    assert not service.get("privileged", False)
    assert all("docker.sock" not in str(volume) for volume in service["volumes"])
    tmpfs = service["tmpfs"]
    assert isinstance(tmpfs, list)
    assert any(str(entry).startswith("/tmp:") for entry in tmpfs)
    assert any("mode=1777" in str(entry) for entry in tmpfs)


def test_docker_workflow_publishes_timezone_variant_without_webdav() -> None:
    """发布 workflow 同时发布默认与 Timezone 变体，不新增官方 -webdav tag"""
    data = yaml.safe_load(DOCKER_WORKFLOW.read_text(encoding="utf-8"))
    jobs = data["jobs"]

    publish_steps = jobs["publish"]["steps"]
    publish_text = yaml.safe_dump(publish_steps)
    assert "webdav" not in publish_text.lower()
    assert not re.search(r"pattern=\{\{version\}\}-webdav", publish_text)

    meta_timezone = next(
        step for step in publish_steps if step.get("id") == "meta-timezone"
    )
    timezone_with = meta_timezone["with"]
    timezone_tags = str(timezone_with["tags"])
    assert "type=pep440,pattern={{version}}" in timezone_tags
    assert "type=pep440,pattern={{major}}.{{minor}}" in timezone_tags
    timezone_flavor = str(timezone_with["flavor"])
    assert "latest=auto" in timezone_flavor
    assert "suffix=-timezone" in timezone_flavor
    assert "onlatest=true" in timezone_flavor

    build_steps = [
        step
        for step in publish_steps
        if str(step.get("uses", "")).startswith("docker/build-push-action@")
    ]
    assert len(build_steps) == 2
    build_by_name = {str(step.get("name")): step for step in build_steps}
    default_build = build_by_name["Build and push default image"]["with"]
    timezone_build = build_by_name["Build and push Timezone image"]["with"]
    assert default_build["tags"] == "${{ steps.meta.outputs.tags }}"
    assert default_build["labels"] == "${{ steps.meta.outputs.labels }}"
    assert timezone_build["tags"] == "${{ steps.meta-timezone.outputs.tags }}"
    assert timezone_build["labels"] == "${{ steps.meta-timezone.outputs.labels }}"
    assert "WITH_TIMEZONE=1" in str(timezone_build["build-args"])

    smoke_text = yaml.safe_dump(jobs["smoke"]["steps"])
    assert "WITH_WEBDAV=1" in smoke_text
    assert "WITH_TIMEZONE=1" in smoke_text
    assert "--variant default" in smoke_text
    assert "--variant webdav" in smoke_text
    assert "--variant timezone" in smoke_text


def test_docker_workflow_pr_check_always_reports_and_filters_builds() -> None:
    """Docker smoke 在所有 PR 上报告必需检查，仅相关变更实际构建镜像"""
    data = yaml.safe_load(DOCKER_WORKFLOW.read_text(encoding="utf-8"))
    triggers = data.get("on", data.get(True))
    assert isinstance(triggers, dict)
    pull_request = triggers["pull_request"]
    assert not isinstance(pull_request, dict) or "paths" not in pull_request

    smoke_steps = data["jobs"]["smoke"]["steps"]
    checkout = next(
        step
        for step in smoke_steps
        if str(step.get("uses", "")).startswith("actions/checkout@")
    )
    assert checkout["with"]["fetch-depth"] == 0
    steps_by_name = {str(step.get("name")): step for step in smoke_steps}
    detect_run = str(steps_by_name["Detect Docker-related changes"]["run"])
    assert "git diff --name-only" in detect_run
    assert "Dockerfile" in detect_run and "uv.lock" in detect_run
    assert "relevant=true" in detect_run

    build_and_check_names = [
        "Set up Docker Buildx",
        "Build default image",
        "Check default image contents",
        "Build WebDAV variant image",
        "Check WebDAV variant image contents",
        "Build Timezone variant image",
        "Check Timezone variant image contents",
    ]
    for name in build_and_check_names:
        assert steps_by_name[name]["if"] == "steps.changes.outputs.relevant == 'true'"


def test_docker_workflow_restricts_latest_and_publishes_attestations() -> None:
    """latest 仅稳定版本移动，预发布使用明确 tag；发布 job 附带 provenance/SBOM"""
    data = yaml.safe_load(DOCKER_WORKFLOW.read_text(encoding="utf-8"))
    publish = data["jobs"]["publish"]

    # 只有推送 v* tag 才发布镜像；手动触发与 PR 仅运行无凭据 smoke。
    assert publish["if"] == (
        "github.event_name == 'push' && startsWith(github.ref, 'refs/tags/v')"
    )

    meta_steps = {
        str(step.get("id")): step
        for step in publish["steps"]
        if step.get("id") in ("meta", "meta-timezone")
    }
    assert set(meta_steps) == {"meta", "meta-timezone"}
    for meta_step in meta_steps.values():
        meta_with = meta_step["with"]
        tags = str(meta_with["tags"])
        # 项目版本遵循 PEP 440（例如 0.9.0rc1），不能用 semver 类型解析。
        assert "type=pep440,pattern={{version}}" in tags
        assert "type=pep440,pattern={{major}}.{{minor}}" in tags
        assert "type=semver" not in tags
        assert "type=raw,value=latest" not in tags
        assert "value=latest" not in tags
        assert "latest=auto" in str(meta_with["flavor"])

    build_steps = [
        step
        for step in publish["steps"]
        if str(step.get("uses", "")).startswith("docker/build-push-action@")
    ]
    assert len(build_steps) == 2
    for build_push in build_steps:
        build_with = build_push["with"]
        assert build_with["push"] is True
        assert build_with["provenance"] == "mode=max"
        assert build_with["sbom"] is True


def test_docker_workflow_verifies_tag_before_publish() -> None:
    """publish 在登录/推送前校验 tag 属于 master 历史并与项目版本一致"""
    data = yaml.safe_load(DOCKER_WORKFLOW.read_text(encoding="utf-8"))
    publish = data["jobs"]["publish"]
    steps = publish["steps"]

    checkout = next(
        step
        for step in steps
        if str(step.get("uses", "")).startswith("actions/checkout@")
    )
    assert checkout["with"]["fetch-depth"] == 0
    assert checkout["with"]["persist-credentials"] is False

    setup_uv = next(
        step
        for step in steps
        if str(step.get("uses", "")).startswith("astral-sh/setup-uv@")
    )
    assert str(setup_uv["with"]["version"]) == "0.13.14"

    steps_by_name = {str(step.get("name")): step for step in steps}
    ancestry_run = str(steps_by_name["Verify tag commit is on master"]["run"])
    assert (
        "git fetch --no-tags origin master:refs/remotes/origin/master" in ancestry_run
    )
    assert 'TAG_COMMIT="refs/tags/${GITHUB_REF_NAME}^{commit}"' in ancestry_run
    assert 'git merge-base --is-ancestor "${TAG_COMMIT}" origin/master' in ancestry_run

    version_run = str(steps_by_name["Check tag matches version"]["run"])
    expected_version_cmd = (
        "uv run --locked python devtools/checks/check-version.py "
        '--expect "${GITHUB_REF_NAME#v}"'
    )
    assert expected_version_cmd in version_run

    names = [str(step.get("name")) for step in steps]
    for later in (
        "Log in to GHCR",
        "Extract default image metadata",
        "Extract Timezone image metadata",
        "Build and push default image",
        "Build and push Timezone image",
    ):
        assert names.index("Verify tag commit is on master") < names.index(later)
        assert names.index("Check tag matches version") < names.index(later)


def test_docker_workflow_uses_minimal_permissions_and_isolated_smoke() -> None:
    """顶层只读权限；仅 publish 可写 packages；smoke 无凭据且不持久化 checkout 凭据"""
    data = yaml.safe_load(DOCKER_WORKFLOW.read_text(encoding="utf-8"))
    jobs = data["jobs"]

    assert data["permissions"] == {"contents": "read"}
    assert jobs["smoke"]["permissions"] == {"contents": "read"}
    assert jobs["publish"]["permissions"] == {
        "contents": "read",
        "packages": "write",
    }
    assert jobs["publish"]["needs"] == ["smoke"]
    assert "pull_request" not in str(jobs["publish"]["if"])
    assert "startsWith(github.ref, 'refs/tags/v')" in str(jobs["publish"]["if"])

    smoke_steps = jobs["smoke"]["steps"]
    smoke_text = yaml.safe_dump(smoke_steps, allow_unicode=True)
    assert "secrets." not in smoke_text
    assert "docker/login-action" not in smoke_text
    assert "push: true" not in smoke_text
    smoke_checkout = next(
        step
        for step in smoke_steps
        if str(step.get("uses", "")).startswith("actions/checkout@")
    )
    assert smoke_checkout["with"]["persist-credentials"] is False
    publish_checkout = next(
        step
        for step in jobs["publish"]["steps"]
        if str(step.get("uses", "")).startswith("actions/checkout@")
    )
    assert publish_checkout["with"]["persist-credentials"] is False
    assert "--variant default" in smoke_text
    assert "--variant webdav" in smoke_text
    assert "--variant timezone" in smoke_text


def test_check_docker_image_variants(monkeypatch: pytest.MonkeyPatch) -> None:
    """校验脚本按变体检查可选依赖的存在性与隔离，并转换失败消息"""
    if not CHECK_DOCKER_IMAGE.is_file():
        pytest.skip("devtools 不随 sdist 分发")

    module = _load_check_docker_image_module()
    calls: list[list[str]] = []

    def fake_run(args: list[str]):
        """记录 docker 参数并模拟全部成功"""
        calls.append(args)
        return SimpleNamespace(returncode=0, stdout="ok", stderr="")

    monkeypatch.setattr(module, "_run_docker", fake_run)
    assert module.check_image("example:default", "default") == []
    default_checks = [arg for args in calls for arg in args if "find_spec" in arg]
    assert any("find_spec('httpx')" in item for item in default_checks)
    assert any("find_spec('timezonefinder')" in item for item in default_checks)

    start = len(calls)
    assert module.check_image("example:webdav", "webdav") == []
    webdav_args = [arg for args in calls[start:] for arg in args]
    assert any("httpx_available" in arg for arg in webdav_args)
    assert any("find_spec('timezonefinder')" in arg for arg in webdav_args)

    start = len(calls)
    assert module.check_image("example:timezone", "timezone") == []
    timezone_args = [arg for args in calls[start:] for arg in args]
    assert any("timezonefinder_available" in arg for arg in timezone_args)
    assert any("find_spec('httpx')" in arg for arg in timezone_args)

    assert calls
    for args in calls:
        assert args[:2] == ["run", "--rm"]
        assert args[args.index("--network") + 1] == "none"
        assert args[args.index("--cap-drop") + 1] == "ALL"
        assert "--read-only" in args
        assert args[args.index("--security-opt") + 1] == "no-new-privileges:true"
        tmpfs_value = args[args.index("--tmpfs") + 1]
        assert tmpfs_value.startswith("/tmp:")
        assert "mode=1777" in tmpfs_value

    def failing_run(args: list[str]):
        """模拟指定命令失败"""
        return SimpleNamespace(returncode=1, stdout="", stderr="boom")

    monkeypatch.setattr(module, "_run_docker", failing_run)
    errors = module.check_image("example:default", "default")
    assert errors
    assert any("default image must not contain httpx" in item for item in errors)
    assert any(
        "default image must not contain timezonefinder" in item for item in errors
    )
    errors = module.check_image("example:timezone", "timezone")
    assert any("timezone image must expose timezonefinder" in item for item in errors)
    assert any("timezone image must not contain httpx" in item for item in errors)

    with pytest.raises(ValueError, match="unknown variant"):
        module.check_image("example:default", "other")


@pytest.mark.parametrize(
    ("image", "expected_name"),
    [
        ("nas-photosync:0.6.0", "nas-photosync-0.6.0.tar.gz"),
        ("nas-photosync:0.6.0-local", "nas-photosync-0.6.0-local.tar.gz"),
        (
            "nas-photosync:0.6.0-local-webdav",
            "nas-photosync-0.6.0-local-webdav.tar.gz",
        ),
        (
            "nas-photosync:0.6.0-local-timezone",
            "nas-photosync-0.6.0-local-timezone.tar.gz",
        ),
        (
            "ghcr.io/muziing/nas-photosync:latest",
            "nas-photosync-latest.tar.gz",
        ),
    ],
)
def test_export_image_default_output_name(
    tmp_path: Path,
    image: str,
    expected_name: str,
) -> None:
    """离线导出脚本默认文件名保留完整 tag，且不同变体互不碰撞"""
    if sys.platform == "win32":
        pytest.skip("部署 shell 脚本仅适用于 Linux")
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("未找到 bash")

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_docker = fake_bin / "docker"
    fake_docker.write_text(
        textwrap.dedent(
            """\
            #!/bin/bash
            if [ "$1" = "image" ] && [ "$2" = "inspect" ]; then
                exit 0
            fi
            if [ "$1" = "save" ]; then
                printf 'fake-image-layer'
                exit 0
            fi
            exit 0
            """
        ),
        encoding="utf-8",
    )
    fake_docker.chmod(0o755)

    environment = os.environ.copy()
    environment["PATH"] = f"{fake_bin}:{environment['PATH']}"
    result = subprocess.run(
        [bash, str(EXPORT_SCRIPT), "-t", image],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / expected_name).is_file()


def _install_fake_docker(tmp_path: Path, body: str) -> Path:
    """写入可执行的假 docker 命令并返回 PATH 前缀目录"""
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_docker = fake_bin / "docker"
    fake_docker.write_text(body, encoding="utf-8")
    fake_docker.chmod(0o755)
    return fake_bin


def _run_export(
    tmp_path: Path,
    fake_bin: Path,
    *args: str,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """运行离线导出脚本并返回结果"""
    bash = shutil.which("bash")
    assert bash is not None
    environment = os.environ.copy()
    environment["PATH"] = f"{fake_bin}:{environment['PATH']}"
    if extra_env:
        environment.update(extra_env)
    return subprocess.run(
        [bash, str(EXPORT_SCRIPT), *args],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=30,
    )


_FAKE_DOCKER_BODY = """\
#!/bin/bash
printf '%s\\n' "$*" >> "$DOCKER_LOG"
if [ "$1" = "image" ] && [ "$2" = "inspect" ]; then
    exit 0
fi
if [ "$1" = "save" ]; then
    printf 'fake-image-layer'
    exit 0
fi
exit 1
"""


@pytest.mark.skipif(sys.platform == "win32", reason="部署 shell 脚本仅适用于 Linux")
def test_export_image_trap_does_not_execute_output_metacharacters(
    tmp_path: Path,
) -> None:
    """输出路径含单引号/分号不会通过 trap 字符串执行任意命令"""
    fake_bin = _install_fake_docker(tmp_path, _FAKE_DOCKER_BODY)
    log = tmp_path / "docker.log"
    output = tmp_path / "evil'; touch pwned; echo '.tar.gz"
    result = _run_export(
        tmp_path,
        fake_bin,
        "-t",
        "nas-photosync:latest",
        "-o",
        str(output),
        extra_env={"DOCKER_LOG": str(log)},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert output.is_file()
    assert not (tmp_path / "pwned").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="部署 shell 脚本仅适用于 Linux")
def test_export_image_uses_random_partial_and_ignores_predicted_symlink(
    tmp_path: Path,
) -> None:
    """随机临时文件不会写穿预置的 .part 符号链接"""
    fake_bin = _install_fake_docker(tmp_path, _FAKE_DOCKER_BODY)
    log = tmp_path / "docker.log"
    output = tmp_path / "export.tar.gz"
    victim = tmp_path / "victim.bin"
    victim.write_bytes(b"keep")
    (tmp_path / "export.tar.gz.part").symlink_to(victim)

    result = _run_export(
        tmp_path,
        fake_bin,
        "-t",
        "nas-photosync:latest",
        "-o",
        str(output),
        extra_env={"DOCKER_LOG": str(log)},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert victim.read_bytes() == b"keep"
    assert output.is_file()


@pytest.mark.skipif(sys.platform == "win32", reason="部署 shell 脚本仅适用于 Linux")
def test_export_image_passes_double_dash_to_docker(tmp_path: Path) -> None:
    """docker inspect/save 均使用 -- 结束选项解析"""
    fake_bin = _install_fake_docker(tmp_path, _FAKE_DOCKER_BODY)
    log = tmp_path / "docker.log"
    output = tmp_path / "export.tar.gz"
    result = _run_export(
        tmp_path,
        fake_bin,
        "-t",
        "nas-photosync:latest",
        "-o",
        str(output),
        extra_env={"DOCKER_LOG": str(log)},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    lines = log.read_text(encoding="utf-8").splitlines()
    assert "image inspect -- nas-photosync:latest" in lines
    assert "save -- nas-photosync:latest" in lines


@pytest.mark.skipif(sys.platform == "win32", reason="部署 shell 脚本仅适用于 Linux")
def test_export_image_cleans_random_partial_on_failure(tmp_path: Path) -> None:
    """导出失败时清理随机临时文件且不生成目标产物"""
    body = """\
#!/bin/bash
if [ "$1" = "image" ] && [ "$2" = "inspect" ]; then
    exit 0
fi
echo "save failed" >&2
exit 1
"""
    fake_bin = _install_fake_docker(tmp_path, body)
    output = tmp_path / "export.tar.gz"
    result = _run_export(
        tmp_path, fake_bin, "-t", "nas-photosync:latest", "-o", str(output)
    )
    assert result.returncode != 0
    assert not output.exists()
    assert list(tmp_path.glob("export.tar.gz.part.*")) == []


def test_export_image_script_uses_fixed_cleanup_and_double_dash() -> None:
    """导出脚本使用固定 cleanup 函数、mktemp 与 -- 操作数"""
    text = EXPORT_SCRIPT.read_text(encoding="utf-8")
    assert "trap cleanup EXIT" in text
    assert 'trap "rm' not in text
    assert 'PARTIAL="$(mktemp -- "${OUTPUT}.part.XXXXXX")"' in text
    assert 'mkdir -p -- "$(dirname -- "$OUTPUT")"' in text
    assert 'mv -f -- "$PARTIAL" "$OUTPUT"' in text
