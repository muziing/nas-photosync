"""
``app.udev_mount`` 命令入口测试

只验证错误输出与退出码转换；底层挂载逻辑由
``tests/platforms/test_mounting.py`` 覆盖。
"""

from __future__ import annotations

from pathlib import Path

from nas_photosync.app import udev_mount
from nas_photosync.platforms import mounting


class TestMountUdevDevice:
    """udev-mount 入口"""

    def test_success(self, monkeypatch, capsys, tmp_path):
        """成功时打印结果并返回 0"""
        captured: dict[str, object] = {}

        def fake_mount(device, **kwargs):
            captured["device"] = device
            captured["kwargs"] = kwargs
            return "Mounted ok"

        monkeypatch.setattr(mounting, "mount_udev_device", fake_mount)
        code = udev_mount.mount_udev_device(
            "sdb1",
            mount_root=tmp_path / "mnt",
            device_root=tmp_path / "dev",
            sys_block_root=tmp_path / "sys",
        )
        assert code == 0
        assert "Mounted ok" in capsys.readouterr().out
        assert captured["device"] == "sdb1"
        assert captured["kwargs"] == {
            "mount_root": tmp_path / "mnt",
            "device_root": tmp_path / "dev",
            "sys_block_root": tmp_path / "sys",
        }

    def test_error(self, monkeypatch, capsys):
        """失败时输出 stderr 并返回 1"""

        def fake_mount(_device, **_kwargs):
            raise mounting.MountHelperError("broken")

        monkeypatch.setattr(mounting, "mount_udev_device", fake_mount)
        assert udev_mount.mount_udev_device("sdb1") == 1
        captured = capsys.readouterr()
        assert "udev-mount: broken" in captured.err
        assert captured.out == ""


class TestUnmountUdevDevice:
    """udev-unmount 入口"""

    def test_success(self, monkeypatch, capsys, tmp_path):
        """成功时打印结果并返回 0"""
        captured: dict[str, object] = {}

        def fake_unmount(device, **kwargs):
            captured["device"] = device
            captured["kwargs"] = kwargs
            return "Unmounted ok"

        monkeypatch.setattr(mounting, "unmount_udev_device", fake_unmount)
        code = udev_mount.unmount_udev_device(
            "sdb1",
            mount_root=tmp_path / "mnt",
            device_root=Path("/tmp/dev"),
        )
        assert code == 0
        assert "Unmounted ok" in capsys.readouterr().out
        assert captured["device"] == "sdb1"
        assert captured["kwargs"] == {
            "mount_root": tmp_path / "mnt",
            "device_root": Path("/tmp/dev"),
        }

    def test_error(self, monkeypatch, capsys):
        """失败时输出 stderr 并返回 1"""

        def fake_unmount(_device, **_kwargs):
            raise mounting.MountHelperError("busy")

        monkeypatch.setattr(mounting, "unmount_udev_device", fake_unmount)
        assert udev_mount.unmount_udev_device("sdb1") == 1
        captured = capsys.readouterr()
        assert "udev-unmount: busy" in captured.err
