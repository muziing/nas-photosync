"""
Docker 镜像资产与导出脚本契约检查

覆盖：

- Dockerfile 的默认基础安装与 ``WITH_WEBDAV=1`` 可选构建分支；
- Compose 示例默认仍使用 ``local`` 场景镜像，不启用 WebDAV 变体；
- Docker 发布 workflow 不新增官方 ``-webdav`` tag；
- ``export-image.sh`` 默认输出文件名保留完整 tag；
- 镜像内容校验脚本的变体检查与失败处理。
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
COMPOSE_EXAMPLE = PROJECT_ROOT / "docker" / "compose.example.yaml"
DOCKER_WORKFLOW = PROJECT_ROOT / ".github" / "workflows" / "docker.yml"
EXPORT_SCRIPT = PROJECT_ROOT / "scripts" / "export-image.sh"
CHECK_DOCKER_IMAGE = PROJECT_ROOT / "devtools" / "check-docker-image.py"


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
    """默认构建不安装 extra，仅 WITH_WEBDAV=1 分支安装 httpx"""
    text = DOCKERFILE.read_text(encoding="utf-8")

    assert re.search(r"^ARG WITH_WEBDAV=0$", text, re.MULTILINE)
    assert text.count("--extra webdav") == 1
    assert re.search(r"0\)\s+uv sync --frozen --no-dev --no-editable ;;", text)
    assert re.search(
        r"1\)\s+uv sync --frozen --no-dev --no-editable --extra webdav ;;",
        text,
    )
    assert re.search(
        r'\*\)\s+echo "WITH_WEBDAV must be 0 or 1" >&2; exit 2 ;;',
        text,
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


def test_docker_workflow_publishes_only_default_tags() -> None:
    """发布 workflow 不新增官方 -webdav tag，同时保留 PR 冒烟检查"""
    data = yaml.safe_load(DOCKER_WORKFLOW.read_text(encoding="utf-8"))
    jobs = data["jobs"]

    publish_steps = jobs["publish"]["steps"]
    publish_text = yaml.safe_dump(publish_steps)
    assert "webdav" not in publish_text.lower()
    assert "type=raw,value=latest" in publish_text
    assert not re.search(r"pattern=\{\{version\}\}-webdav", publish_text)

    smoke_text = yaml.safe_dump(jobs["smoke"]["steps"])
    assert "WITH_WEBDAV=1" in smoke_text
    assert "--variant default" in smoke_text
    assert "--variant webdav" in smoke_text


def test_check_docker_image_variants(monkeypatch: pytest.MonkeyPatch) -> None:
    """校验脚本按变体检查 httpx，并把失败转换为错误消息"""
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
    assert any("find_spec('httpx')" in arg for arg in calls[-1])
    assert module.check_image("example:webdav", "webdav") == []
    assert any("httpx_available" in arg for arg in calls[-1])

    def failing_run(args: list[str]):
        """模拟指定命令失败"""
        return SimpleNamespace(returncode=1, stdout="", stderr="boom")

    monkeypatch.setattr(module, "_run_docker", failing_run)
    errors = module.check_image("example:default", "default")
    assert errors
    assert any("default image must not contain httpx" in item for item in errors)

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
