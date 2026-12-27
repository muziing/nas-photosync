"""隔离测试根目录、合成卡片与配置生成。"""

from __future__ import annotations

import calendar
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

from .models import (
    HOOK_HELPER_NAME,
    LOCK_HELPER_NAME,
    MARKER_NAME,
    BackendEnv,
    SftpSettings,
    SmokeError,
    WebDavSettings,
)
from .platform import ensure_private_dir, set_private_mode

JPEG_TEMPLATE = (
    b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    b"NAS PhotoSync smoke JPEG: "
)
NEF_TEMPLATE = b"II*\x00\x08\x00\x00\x00NAS PhotoSync smoke NEF: "
HEIF_TEMPLATE = (
    b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heicNAS PhotoSync smoke HEIF: "
)
MP4_TEMPLATE = (
    b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isomNAS PhotoSync smoke MP4: "
)

_HOOK_HELPER_SOURCE = '''"""捕获 NAS PhotoSync 外部钩子标准输入的测试助手。"""

from __future__ import annotations

import sys
from pathlib import Path


def main() -> int:
    """把 stdin 字节原样追加到指定 JSONL 文件。"""
    if len(sys.argv) != 2:
        return 2
    data = sys.stdin.buffer.read()
    if not data.endswith(b"\\n"):
        data += b"\\n"
    with Path(sys.argv[1]).open("ab") as handle:
        handle.write(data)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''

_LOCK_HELPER_SOURCE = '''"""持有 NAS PhotoSync 本地操作锁的测试助手。"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from nas_photosync.platforms.locking import operation_lock


def main() -> int:
    """持有指定锁文件直到停止文件出现或超过等待上限。"""
    if len(sys.argv) != 4:
        return 2
    lock_path, ready_path, stop_path = (Path(item) for item in sys.argv[1:4])
    with operation_lock(lock_path, blocking=False):
        ready_path.write_text(str(os.getpid()), encoding="utf-8")
        deadline = time.monotonic() + 30.0
        while not stop_path.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


def yaml_value(value: object) -> str:
    """把值编码为可读的 YAML 标量（用于测试配置生成辅助）。"""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    return json.dumps(str(value), ensure_ascii=False)


def validate_text(value: str, name: str) -> str:
    """拒绝空值、换行与控制字符，返回去首尾空白的文本。"""
    text = value.strip()
    if not text:
        raise SmokeError(f"{name} 不能为空")
    for char in text:
        code = ord(char)
        if code < 0x20 or code == 0x7F:
            raise SmokeError(f"{name} 不能包含换行或控制字符")
    return text


def validate_local_root_text(value: str, name: str) -> str:
    """校验本地临时根路径文本。"""
    return validate_text(value, name)


def prepare_test_root(value: str | None) -> Path:
    """创建并标记互不污染的本地测试根目录，并生成跨平台钩子助手。"""
    if value is None:
        root = Path(tempfile.mkdtemp(prefix="nas-photosync-smoke-"))
    else:
        text = validate_local_root_text(value, "--test-root")
        root = Path(text).expanduser()
        if root.exists():
            if not root.is_dir():
                raise SmokeError(f"--test-root 不是目录: {root}")
            if any(root.iterdir()):
                raise SmokeError(
                    f"--test-root 必须为空目录或不存在，拒绝清理已有内容: {root}"
                )
        else:
            root.mkdir(parents=True)
    ensure_private_dir(root)
    marker = root / MARKER_NAME
    marker.write_text("nas-photosync-smoke\n", encoding="utf-8")
    set_private_mode(marker, 0o600)
    for helper_name, helper_source in (
        (HOOK_HELPER_NAME, _HOOK_HELPER_SOURCE),
        (LOCK_HELPER_NAME, _LOCK_HELPER_SOURCE),
    ):
        helper = root / helper_name
        helper.write_text(helper_source, encoding="utf-8", newline="\n")
        set_private_mode(helper, 0o600)
    return root


def _write_fixture_file(path: Path, content: bytes, timestamp: float) -> None:
    """写入合成媒体文件并固定修改时间。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    os.utime(path, (timestamp, timestamp))


def prepare_cards(cards_dir: Path) -> dict[str, Path]:
    """创建相机卡、空卡、普通 U 盘与重复内容卡目录。"""
    camera = cards_dir / "camera"
    dcf = camera / "DCIM" / "100NZ502"
    dcf.mkdir(parents=True, exist_ok=True)
    base_ts = float(calendar.timegm((2025, 1, 2, 3, 4, 5)))
    _write_fixture_file(
        dcf / "DSC_0001.JPG",
        JPEG_TEMPLATE + b"DSC_0001\n\xff\xd9",
        base_ts,
    )
    _write_fixture_file(
        dcf / "DSC_0002.JPG",
        JPEG_TEMPLATE + b"DSC_0002\n\xff\xd9",
        base_ts + 60,
    )
    _write_fixture_file(
        dcf / "DSC_0003.NEF",
        NEF_TEMPLATE + b"DSC_0003\n",
        base_ts + 120,
    )
    (camera / "NIKON001.DSC").write_bytes(b"Nikon smoke fixture\n")
    (dcf / "NC_FLLST.DAT").write_bytes(b"auxiliary fixture\n")

    empty = cards_dir / "empty"
    (empty / "DCIM" / "100NZ502").mkdir(parents=True, exist_ok=True)

    usb = cards_dir / "usb"
    (usb / "Documents").mkdir(parents=True, exist_ok=True)
    (usb / "Documents" / "readme.txt").write_text(
        "普通 U 盘模拟目录，不含 DCIM\n", encoding="utf-8"
    )

    duplicate = cards_dir / "duplicate"
    dup_dcf = duplicate / "DCIM" / "100NZ502"
    _write_fixture_file(
        dup_dcf / "DSC_9001.JPG",
        JPEG_TEMPLATE + b"DSC_0001\n\xff\xd9",
        base_ts + 300,
    )

    # 混合媒体卡：同时覆盖 JPG、HEIF、视频与侧车文件，供媒体格式与视频开关检查。
    rich = cards_dir / "rich"
    rich_dcf = rich / "DCIM" / "100NZ502"
    _write_fixture_file(
        rich_dcf / "IMG_0001.JPG",
        JPEG_TEMPLATE + b"IMG_0001\n\xff\xd9",
        base_ts + 600,
    )
    _write_fixture_file(
        rich_dcf / "IMG_0002.HEIC",
        HEIF_TEMPLATE + b"IMG_0002\n",
        base_ts + 660,
    )
    _write_fixture_file(
        rich_dcf / "CLIP_0001.MP4",
        MP4_TEMPLATE + b"CLIP_0001\n",
        base_ts + 720,
    )
    (rich_dcf / "IMG_0002.XMP").write_bytes(b"<x:xmpmeta>smoke sidecar</x:xmpmeta>\n")

    # DCIM 外仍有受支持视频，verify-card 必须报告 out_of_scope 而不是静默安全。
    outside = cards_dir / "outside"
    outside_dcf = outside / "DCIM" / "100NZ502"
    _write_fixture_file(
        outside_dcf / "DSC_1001.JPG",
        JPEG_TEMPLATE + b"DSC_1001\n\xff\xd9",
        base_ts + 900,
    )
    _write_fixture_file(
        outside / "PRIVATE" / "M4ROOT" / "CLIP" / "CLIP_0002.MP4",
        MP4_TEMPLATE + b"CLIP_0002\n",
        base_ts + 960,
    )
    return {
        "camera": camera,
        "empty": empty,
        "usb": usb,
        "duplicate": duplicate,
        "rich": rich,
        "outside": outside,
    }


def write_backend_config(
    *,
    config_path: Path,
    backend: str,
    base_dir: Path,
    shot_root: Path,
    mount_point: Path,
    hook_log: Path,
    host_id: str,
    sftp: SftpSettings | None,
    sftp_remote_root: str | None,
    webdav: WebDavSettings | None,
    webdav_remote_root: str | None,
    include_videos: bool = True,
) -> None:
    """生成完全隔离的 v2 测试配置（POSIX 下权限 0600）。"""
    try:
        import yaml
    except ImportError as exc:  # pragma: no cover - 正常通过 uv 运行时不会发生
        raise SmokeError("生成测试配置需要 PyYAML，请通过 uv run 执行脚本") from exc
    ensure_private_dir(config_path.parent)
    hook_helper = shot_root / HOOK_HELPER_NAME
    hook_log.write_text("", encoding="utf-8", newline="\n")
    set_private_mode(hook_log, 0o600)
    destination: dict[str, Any] = {"backend": backend}
    if backend == "local":
        destination["local"] = {
            "photos_dir": str(base_dir / "photos"),
            "ledger_dir": str(base_dir / "ledger"),
        }
    elif backend == "sftp":
        assert sftp is not None and sftp_remote_root is not None
        destination.update(
            {
                "photos_root": sftp_remote_root + "/photos",
                "ledger_root": sftp_remote_root + "/ledger",
                "sftp": {
                    "host": sftp.host,
                    "port": sftp.port,
                    "username": sftp.username,
                    "key_path": sftp.key_path,
                    "known_hosts": sftp.known_hosts,
                    "strict_host_key_checking": True,
                    "batch_mode": True,
                },
            }
        )
    elif backend == "webdav":
        assert webdav is not None and webdav_remote_root is not None
        destination.update(
            {
                "photos_root": webdav_remote_root + "/photos",
                "ledger_root": webdav_remote_root + "/ledger",
                "webdav": {
                    "url": webdav.url,
                    "username": webdav.username,
                    "password_file": webdav.password_file,
                    "verify_tls": webdav.verify_tls,
                    "ca_file": webdav.ca_file,
                    "tls_server_name": webdav.tls_server_name,
                    "allow_insecure_http": webdav.allow_insecure_http,
                    "auth": webdav.auth,
                    "case_sensitive": webdav.case_sensitive,
                    "use_env_proxy": webdav.use_env_proxy,
                },
            }
        )
    else:  # pragma: no cover - 参数解析已限制后端集合
        raise SmokeError(f"不支持的后端: {backend}")

    config: dict[str, Any] = {
        "config_version": 2,
        "source": {
            "mount_point": str(mount_point),
            "scan_roots": [],
            "discovery": "auto",
            "eject": "never",
            "card_id": "auto",
            "watch": {
                "poll_interval_sec": 0.1,
                "settle_sec": 0.1,
                "timeout_sec": 0,
                "loop": False,
                "loop_interval_sec": 1.0,
                "removed_settle_sec": 0.1,
            },
        },
        "destination": destination,
        "photos": {"layout": "monthly"},
        "media": {"include_videos": include_videos},
        "ledger": {
            "host_id": host_id,
            "verify_segments": True,
            "segment_max_events": 100,
        },
        "transfer": {
            "strategy": "stage",
            "verify": {"mode": "hash"},
            "rename": {
                "timeout_sec": 10,
                "retries": 1,
                "retry_backoff_sec": 0.2,
            },
        },
        "state": {"dir": str(base_dir / "state")},
        "cache": {
            "dir": str(base_dir / "cache"),
            "max_size_gb": 5,
            "min_free_gb": 1,
            "retention_days": 7,
            "cleanup_on_success": True,
        },
        "logging": {
            "level": "INFO",
            "file": str(base_dir / "logs" / "nasphotosync.log"),
            "max_size_mb": 10,
            "backup_count": 3,
        },
        "feedback": {
            "sound": {"mode": "off"},
            "notifications": {"mode": "off"},
        },
        "hooks": {
            "commands": [
                {
                    "command": [sys.executable, str(hook_helper), str(hook_log)],
                    "events": ["started", "success", "no_photos"],
                    "timeout_sec": 5,
                }
            ]
        },
        "timezone": "Asia/Shanghai",
        "language": "en",
    }
    text = yaml.safe_dump(
        config,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
        width=10000,
    )
    if not text.endswith("\n"):
        text += "\n"
    config_path.write_text(text, encoding="utf-8", newline="\n")
    set_private_mode(config_path, 0o600)


def prepare_backend_env(
    *,
    name: str,
    root: Path,
    host_id: str,
    backend: str,
    sftp: SftpSettings | None,
    sftp_remote_root: str | None,
    webdav: WebDavSettings | None,
    webdav_remote_root: str | None,
    include_videos: bool = True,
) -> BackendEnv:
    """创建单个后端的隔离目录、配置与卡片夹具。"""
    base_dir = root / name
    ensure_private_dir(base_dir)
    cards_dir = base_dir / "cards"
    cards = prepare_cards(cards_dir)
    photos_dir = base_dir / "photos" if backend == "local" else None
    ledger_dir = base_dir / "ledger" if backend == "local" else None
    if photos_dir is not None:
        ensure_private_dir(photos_dir)
        assert ledger_dir is not None
        ensure_private_dir(ledger_dir)
    hook_log = base_dir / "hook-events.jsonl"
    config_path = base_dir / "config" / "config.yaml"
    write_backend_config(
        config_path=config_path,
        backend=backend,
        base_dir=base_dir,
        shot_root=root,
        mount_point=cards["camera"],
        hook_log=hook_log,
        host_id=host_id,
        sftp=sftp,
        sftp_remote_root=sftp_remote_root,
        webdav=webdav,
        webdav_remote_root=webdav_remote_root,
        include_videos=include_videos,
    )
    remote_root = {
        "sftp": sftp_remote_root,
        "webdav": webdav_remote_root,
    }.get(backend)
    return BackendEnv(
        name=name,
        base_dir=base_dir,
        config_path=config_path,
        hook_log=hook_log,
        cards_dir=cards_dir,
        photos_dir=photos_dir,
        ledger_dir=ledger_dir,
        remote_root=remote_root,
    )


def mutate_conflict_photo(camera_dir: Path) -> None:
    """保留文件名与修改时间，只改变一个媒体文件内容以触发哈希后缀冲突。"""
    target = camera_dir / "DCIM" / "100NZ502" / "DSC_0001.JPG"
    info = target.stat()
    content = target.read_bytes() + b"conflict-content-v2\n"
    target.write_bytes(content)
    os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns))


def add_card_photo(
    camera_dir: Path,
    filename: str = "DSC_0004.JPG",
    payload: bytes = b"DSC_0004\n",
) -> Path:
    """向模拟相机卡新增一张待上传照片并返回其路径。"""
    target = camera_dir / "DCIM" / "100NZ502" / filename
    if target.exists():
        raise SmokeError(f"模拟卡照片已存在，拒绝覆盖: {target}")
    base_ts = float(calendar.timegm((2025, 1, 2, 4, 4, 5)))
    _write_fixture_file(target, JPEG_TEMPLATE + payload + b"\xff\xd9", base_ts)
    return target


def write_config_variant(
    source_config: Path,
    dest_config: Path,
    *,
    include_videos: bool | None = None,
    photos_dir: str | None = None,
) -> None:
    """
    基于已有隔离配置生成变体配置。

    Args:
        source_config: 原始隔离配置路径
        dest_config: 变体配置输出路径
        include_videos: 非空时覆盖 media.include_videos
        photos_dir: 非空时覆盖 destination.local.photos_dir
    """
    try:
        import yaml
    except ImportError as exc:  # pragma: no cover - 正常通过 uv 运行不会发生
        raise SmokeError("生成变体配置需要 PyYAML，请通过 uv run 执行脚本") from exc
    data = yaml.safe_load(source_config.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise SmokeError(f"隔离配置不是映射: {source_config}")
    if include_videos is not None:
        media = data.setdefault("media", {})
        if not isinstance(media, dict):
            raise SmokeError(f"隔离配置 media 段不是映射: {source_config}")
        media["include_videos"] = include_videos
    if photos_dir is not None:
        destination = data.setdefault("destination", {})
        if not isinstance(destination, dict):
            raise SmokeError(f"隔离配置 destination 段不是映射: {source_config}")
        local = destination.setdefault("local", {})
        if not isinstance(local, dict):
            raise SmokeError(f"隔离配置 destination.local 段不是映射: {source_config}")
        local["photos_dir"] = photos_dir
    ensure_private_dir(dest_config.parent)
    text = yaml.safe_dump(
        data,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
        width=10000,
    )
    if not text.endswith("\n"):
        text += "\n"
    dest_config.write_text(text, encoding="utf-8", newline="\n")
    set_private_mode(dest_config, 0o600)
