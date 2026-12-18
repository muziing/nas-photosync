"""
本地目标后端端到端测试

使用真实临时目录模拟相机卡与 NAS，验证 ``destination.backend: local``
不依赖 SSH、SFTP 或远端 shell 即可完成扫描、哈希、上传、校验和记账。
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from nas_photosync.app.config import Config
from nas_photosync.app.runner import run
from nas_photosync.core.results import SyncStatus


def make_card(root: Path) -> Path:
    """创建包含两张 JPG 的模拟相机卡"""
    card = root / "card"
    dcim = card / "DCIM" / "100NIKON"
    dcim.mkdir(parents=True)
    (dcim / "DSC_0001.JPG").write_bytes(b"\xff\xd8\xff\xe0" + b"photo-one" * 20)
    (dcim / "DSC_0002.JPG").write_bytes(b"\xff\xd8\xff\xe0" + b"photo-two" * 20)
    return card


def make_config(tmp_path: Path) -> Config:
    """构造 local 后端配置"""
    config = Config(config_path=str(tmp_path / "config.yaml"))
    state_dir = tmp_path / "state"
    photos_dir = tmp_path / "nas" / "photos"
    ledger_dir = tmp_path / "nas" / "ledger"
    config._config["destination"].update(
        {
            "backend": "local",
            "local": {
                "photos_dir": str(photos_dir),
                "ledger_dir": str(ledger_dir),
            },
        }
    )
    config._config["source"]["eject"] = "never"
    config._config["state"]["dir"] = str(state_dir)
    config._config["cache"]["dir"] = str(tmp_path / "cache")
    config._config["transfer"]["strategy"] = "stage"
    config._config["transfer"]["verify"]["mode"] = "hash"
    config._config["feedback"]["sound"]["mode"] = "off"
    config._config["feedback"]["notifications"]["mode"] = "off"
    config._config["logging"]["file"] = str(tmp_path / "logs" / "test.log")
    return config


def _no_ssh(*args: object, **kwargs: object) -> None:
    """任何 SSH/SFTP 子进程调用都应使测试失败"""
    raise AssertionError(f"unexpected subprocess call: {args} {kwargs}")


class TestLocalBackendEndToEnd:
    """本地目标端完整同步"""

    def test_syncs_without_ssh(self, tmp_path):
        """照片与账本写入本地目录，且不调用 SSH/SFTP"""
        card = make_card(tmp_path)
        config = make_config(tmp_path)

        with (
            patch("nas_photosync.target.sftp.subprocess.run", side_effect=_no_ssh),
            patch("nas_photosync.source.cardid._run_command", return_value=None),
        ):
            result = run(mount_point=card, config=config)

        assert result.status is SyncStatus.SUCCESS
        assert result.uploaded == 2

        photos_dir = Path(config.photo_root)
        uploaded = sorted(
            path.relative_to(photos_dir).as_posix()
            for path in photos_dir.rglob("*")
            if path.is_file()
        )
        assert len(uploaded) == 2
        assert all(name.endswith(".JPG") for name in uploaded)
        assert not (photos_dir / ".temp").exists() or not list(
            (photos_dir / ".temp").iterdir()
        )

        ledger_dir = Path(config.ledger_root)
        segments = sorted(ledger_dir.rglob("*.jsonl"))
        assert segments
        assert "uploaded" in segments[0].read_text(encoding="utf-8")

    def test_second_run_skips_processed_photos(self, tmp_path):
        """重复运行同一张卡不重复上传"""
        card = make_card(tmp_path)
        config = make_config(tmp_path)

        first = run(mount_point=card, config=config)
        second = run(mount_point=card, config=config)

        assert first.status is SyncStatus.SUCCESS
        assert second.status is SyncStatus.SUCCESS
        assert second.uploaded == 0

    def test_unsupported_backend_fails_fast(self, tmp_path):
        """不支持的 SMB/FTP 后端在装配时给出明确错误"""
        config = make_config(tmp_path)
        config._config["destination"]["backend"] = "smb"

        with pytest.raises(ValueError, match="not supported"):
            run(mount_point=make_card(tmp_path), config=config)
