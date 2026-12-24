"""doctor 命令测试"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from nas_photosync.app.config import Config
from nas_photosync.cli.commands.config import (
    PROFILE_NAS_DOCKER,
    cmd_config_init,
)
from nas_photosync.cli.commands.doctor import cmd_doctor


def _args(path: Path, **kwargs: object) -> argparse.Namespace:
    """构造命令参数"""
    return argparse.Namespace(config=str(path), lang="en", **kwargs)


class TestDoctor:
    """doctor 预检"""

    def test_local_backend_json(self, tmp_path, capsys):
        """local 后端预检输出 JSON 并返回 0"""
        path = tmp_path / "config.yaml"
        assert (
            cmd_config_init(_args(path, profile=PROFILE_NAS_DOCKER, force=False)) == 0
        )
        # 容器路径不存在时只应告警，不应崩溃
        capsys.readouterr()

        code = cmd_doctor(_args(path, json=True, offline=True))
        payload = json.loads(capsys.readouterr().out)

        assert code in {0, 1}
        assert payload["backend"] == "local"
        assert payload["checks"]

    def test_unimplemented_backend_is_error(self, tmp_path, capsys):
        """未实现后端在 doctor 中明确报错"""
        path = tmp_path / "config.yaml"
        config = Config(str(path))
        config._config["destination"]["backend"] = "smb"
        config.save()
        capsys.readouterr()

        assert cmd_doctor(_args(path, json=True, offline=True)) == 1
        payload = json.loads(capsys.readouterr().out)
        names = {check["name"]: check for check in payload["checks"]}
        assert names["destination_backend"]["status"] == "error"


class TestDoctorBranches:
    """doctor 的人类输出、在线检查与错误分支"""

    def test_human_output(self, tmp_path, capsys):
        """非 JSON 输出包含状态与检查项"""
        path = tmp_path / "config.yaml"
        cmd_config_init(_args(path, profile="nas-docker", force=False))
        capsys.readouterr()

        code = cmd_doctor(_args(path, json=False, offline=True))
        output = capsys.readouterr().out
        assert code in {0, 1}
        assert "Doctor:" in output or "诊断：" in output
        assert "Backend:" in output or "后端：" in output
        assert "destination_backend" in output

    def test_mount_point_and_online_error(self, tmp_path, capsys, monkeypatch):
        """显式挂载点分支与在线连接失败分支"""
        path = tmp_path / "config.yaml"
        config = Config(str(path))
        config._config["source"]["mount_point"] = str(tmp_path / "card")
        config._config["destination"]["backend"] = "sftp"
        config.save()
        capsys.readouterr()

        monkeypatch.setattr(
            "nas_photosync.target.sftp.SSHBackend.test_connection",
            lambda self: False,
        )
        assert cmd_doctor(_args(path, json=True, offline=False)) == 1
        payload = json.loads(capsys.readouterr().out)
        names = {check["name"]: check for check in payload["checks"]}
        assert names["source_mount_point"]["status"] == "error"
        assert names["destination_connection"]["status"] == "error"

    def test_unwritable_directory_and_online_exception(
        self, tmp_path, capsys, monkeypatch
    ):
        """目录不可写与在线预检异常都返回 error"""
        path = tmp_path / "config.yaml"
        config = Config(str(path))
        config._config["destination"]["backend"] = "smb"
        config._config["source"]["scan_roots"] = [str(tmp_path)]
        config.save()
        capsys.readouterr()

        monkeypatch.setattr("os.access", lambda *args: False)
        assert cmd_doctor(_args(path, json=True, offline=False)) == 1
        payload = json.loads(capsys.readouterr().out)
        names = {check["name"]: check for check in payload["checks"]}
        assert names["state_dir"]["status"] == "error"
        assert names["destination_connection"]["status"] == "error"

    def test_all_directories_writable(self, tmp_path, capsys):
        """全部目录可写时 doctor 返回 ok/warning 而非 error"""
        path = tmp_path / "config.yaml"
        config = Config(str(path))
        (tmp_path / "photos").mkdir()
        (tmp_path / "ledger").mkdir()
        (tmp_path / "state").mkdir()
        (tmp_path / "cache").mkdir()
        config._config["destination"].update(
            {
                "backend": "local",
                "local": {
                    "photos_dir": str(tmp_path / "photos"),
                    "ledger_dir": str(tmp_path / "ledger"),
                },
            }
        )
        config._config["state"]["dir"] = str(tmp_path / "state")
        config._config["cache"]["dir"] = str(tmp_path / "cache")
        config._config["source"]["scan_roots"] = [str(tmp_path)]
        config.save()
        capsys.readouterr()

        assert cmd_doctor(_args(path, json=True, offline=True)) == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["status"] in {"ok", "warning"}

    def test_directory_errors(self, tmp_path, capsys, monkeypatch):
        """不存在祖先与 os.access 异常都标记 error"""
        path = tmp_path / "config.yaml"
        config = Config(str(path))
        config.save()
        capsys.readouterr()

        monkeypatch.setattr(Path, "exists", lambda self: False)
        assert cmd_doctor(_args(path, json=True, offline=True)) == 1

        monkeypatch.undo()
        monkeypatch.setattr(
            "os.access", lambda *args: (_ for _ in ()).throw(OSError("denied"))
        )
        assert cmd_doctor(_args(path, json=True, offline=True)) == 1
        capsys.readouterr()
