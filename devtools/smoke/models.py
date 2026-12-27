"""冒烟测试共享数据模型与常量。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MARKER_NAME = ".nas-photosync-smoke-marker"
REMOTE_ROOT_TOKEN = "smoke"
HOOK_HELPER_NAME = "hook_capture.py"
LOCK_HELPER_NAME = "lock_holder.py"


class SmokeError(RuntimeError):
    """冒烟流程中的可预期失败。"""


@dataclass(frozen=True)
class SftpSettings:
    """SFTP 连接参数。"""

    host: str
    port: int
    username: str
    key_path: str
    known_hosts: str


@dataclass(frozen=True)
class WebDavSettings:
    """WebDAV 连接参数。"""

    url: str
    username: str
    password_file: str
    verify_tls: bool = True
    ca_file: str = ""
    tls_server_name: str = ""
    allow_insecure_http: bool = False
    auth: str = "auto"
    case_sensitive: bool = True
    use_env_proxy: bool = False


@dataclass
class CommandResult:
    """一次子进程命令执行结果。"""

    name: str
    returncode: int
    stdout: str
    stderr: str
    data: Any = None


@dataclass
class BackendEnv:
    """单个后端的测试环境。"""

    name: str
    base_dir: Path
    config_path: Path
    hook_log: Path
    cards_dir: Path
    photos_dir: Path | None = None
    ledger_dir: Path | None = None
    remote_root: str | None = None


@dataclass
class CleanupAction:
    """退出前需要执行的清理动作。"""

    name: str
    action: Callable[[], bool]
