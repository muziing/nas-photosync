"""
远程后端与 SSH 配置测试
"""

from __future__ import annotations

import hashlib
import logging
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

import nas_photosync.target.sftp as remote_module
from nas_photosync.target import LocalBackend, SSHConfig


class TestSSHConfig:
    """SSH 配置测试"""

    @pytest.fixture(autouse=True)
    def posix_platform(self, monkeypatch):
        """默认显式测试 POSIX 连接复用分支"""
        monkeypatch.setattr(remote_module, "IS_WINDOWS", False)

    def test_secure_defaults(self):
        """默认启用主机密钥校验和 BatchMode"""
        config = SSHConfig(
            host="nas.local",
            port=2222,
            username="user",
            key_path="~/.ssh/id_ed25519",
        )
        cmd = config.ssh_base_cmd()

        assert "StrictHostKeyChecking=yes" in cmd
        assert "BatchMode=yes" in cmd
        assert all("/dev/null" not in part for part in cmd)
        assert any("UserKnownHostsFile=" in part for part in cmd)
        assert any("ControlMaster=auto" in part for part in cmd)
        assert "ServerAliveInterval=15" in cmd
        assert "ServerAliveCountMax=4" in cmd

    def test_scp_and_sftp_ports(self):
        """scp/sftp 使用 -P 指定端口"""
        config = SSHConfig(
            host="nas.local",
            port=2222,
            username="user",
            key_path="~/.ssh/id_ed25519",
        )
        assert config.scp_base_cmd()[:3] == ["scp", "-P", "2222"]
        assert config.sftp_base_cmd()[:3] == ["sftp", "-P", "2222"]

    def test_check_known_host_found(self):
        """known_hosts 中存在主机密钥"""
        config = SSHConfig(
            host="nas.local",
            port=2222,
            username="user",
            key_path="~/.ssh/id_ed25519",
        )
        with patch("subprocess.run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = "host key"
            assert config.check_known_host() is True
            # 非默认端口必须使用 [host]:port 形式
            assert "[nas.local]:2222" in run.call_args.args[0]

    def test_check_known_host_default_port_uses_plain_host(self):
        """22 端口使用 OpenSSH 的纯主机名 known_hosts 记录"""
        config = SSHConfig(
            host="nas.local",
            port=22,
            username="user",
            key_path="~/.ssh/id_ed25519",
        )
        with patch("subprocess.run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = "host key"
            assert config.check_known_host() is True
            assert "nas.local" in run.call_args.args[0]
            assert "[nas.local]:22" not in run.call_args.args[0]

    def test_check_known_host_missing(self):
        """known_hosts 中缺少主机密钥"""
        config = SSHConfig(
            host="nas.local",
            port=2222,
            username="user",
            key_path="~/.ssh/id_ed25519",
        )
        with patch("subprocess.run") as run:
            run.return_value.returncode = 1
            run.return_value.stdout = ""
            assert config.check_known_host() is False

    def test_check_known_host_disabled(self):
        """关闭校验时直接通过"""
        config = SSHConfig(
            host="nas.local",
            port=2222,
            username="user",
            key_path="~/.ssh/id_ed25519",
            strict_host_key_checking=False,
        )
        assert config.check_known_host() is True

    def test_windows_disables_connection_multiplexing(self, monkeypatch):
        """Windows 平台不生成 ControlMaster/ControlPath/ControlPersist"""
        monkeypatch.setattr(remote_module, "IS_WINDOWS", True)
        config = SSHConfig(
            host="nas.local",
            port=2222,
            username="user",
            key_path="~/.ssh/id_ed25519",
        )

        for cmd in (
            config.ssh_base_cmd(),
            config.scp_base_cmd(),
            config.sftp_base_cmd(),
        ):
            assert not any("Control" in part for part in cmd)
            # 安全相关选项必须保留
            assert "StrictHostKeyChecking=yes" in cmd
            assert "BatchMode=yes" in cmd

    def test_control_path_uses_temp_directory(self, monkeypatch):
        """ControlPath 默认基于跨平台临时目录，而非硬编码 /tmp"""
        monkeypatch.setattr(remote_module.tempfile, "gettempdir", lambda: "/custom/tmp")
        config = SSHConfig(
            host="nas.local",
            port=2222,
            username="user",
            key_path="~/.ssh/id_ed25519",
        )
        expected = str(Path("/custom/tmp") / "nas-photosync-ssh-%r@%h:%p")
        assert config.control_path == expected

    def test_check_known_host_ssh_keygen_missing(self, caplog):
        """ssh-keygen 缺失时返回 False 并给出明确安装提示"""
        config = SSHConfig(
            host="nas.local",
            port=2222,
            username="user",
            key_path="~/.ssh/id_ed25519",
        )
        with patch("subprocess.run", side_effect=FileNotFoundError("ssh-keygen")):
            with caplog.at_level(logging.ERROR):
                assert config.check_known_host() is False

        assert "ssh-keygen" in caplog.text
        assert "OpenSSH" in caplog.text

    def test_batch_mode_can_be_disabled(self):
        """batch_mode=False 时不添加 BatchMode 选项"""
        config = SSHConfig(
            host="nas.local",
            port=22,
            username="user",
            key_path="~/.ssh/id_ed25519",
            batch_mode=False,
        )

        assert not any("BatchMode" in part for part in config.ssh_base_cmd())


class TestLocalBackend:
    """本地后端测试"""

    def test_capabilities(self, tmp_path):
        """本地后端声明完整的文件与哈希能力"""
        backend = LocalBackend(tmp_path / "nas")

        assert backend.capabilities.atomic_no_overwrite is True
        assert backend.capabilities.atomic_replace is True
        assert backend.capabilities.remote_hash is True
        assert backend.capabilities.remote_fsync is True
        assert backend.capabilities.mtime is True

    def test_file_operations(self, tmp_path):
        """读写、列表、删除"""
        backend = LocalBackend(tmp_path / "nas")
        backend.ensure_dir("/ledger/host")
        backend.write_text_atomic("/ledger/host/a.jsonl", '{"a":1}\n')
        backend.write_text_atomic("/ledger/host/b.jsonl", '{"b":2}\n')

        assert backend.exists("/ledger/host/a.jsonl")
        assert backend.read_text("/ledger/host/a.jsonl") == '{"a":1}\n'
        files = backend.list_files("/ledger", suffix=".jsonl")
        assert {item.path for item in files} == {
            "host/a.jsonl",
            "host/b.jsonl",
        }

        backend.delete_file("/ledger/host/a.jsonl")
        assert not backend.exists("/ledger/host/a.jsonl")

    def test_hash_files(self, tmp_path):
        """本地哈希计算"""
        backend = LocalBackend(tmp_path / "nas")
        backend.ensure_dir("/photos")
        path = tmp_path / "nas" / "photos" / "a.JPG"
        path.write_bytes(b"hello")

        hashes = backend.hash_files("/photos")
        assert hashes == {"a.JPG": hashlib.sha256(b"hello").hexdigest()}


class TestLocalBackendEdges:
    """本地后端边界行为测试"""

    def test_list_missing_directory_returns_empty(self, tmp_path):
        backend = LocalBackend(tmp_path / "nas")
        assert backend.list_files("/missing") == []

    def test_run_shell_success_and_failure(self, tmp_path):
        backend = LocalBackend(tmp_path / "nas")
        probe = "echo hello" if sys.platform == "win32" else "printf hello"
        assert backend.run_shell(probe).strip() == "hello"

        with pytest.raises(RuntimeError, match="Local command failed"):
            backend.run_shell("exit 3")

    def test_hash_files_ignores_directories(self, tmp_path):
        backend = LocalBackend(tmp_path / "nas")
        backend.ensure_dir("/photos/subdir")
        (backend.root / "photos" / "a.JPG").write_bytes(b"a")

        hashes = backend.hash_files("/photos")

        assert set(hashes) == {"a.JPG"}

    def test_recursive_paths_exclude_temp_dir(self, tmp_path):
        """递归返回相对路径，同时跳过内部 .temp 目录"""
        backend = LocalBackend(tmp_path / "nas")
        photo_root = backend.root / "photos"
        (photo_root / "2026-12").mkdir(parents=True)
        (photo_root / "2026-12" / "a.JPG").write_bytes(b"a")
        (photo_root / ".temp").mkdir()
        (photo_root / ".temp" / "a.JPG").write_bytes(b"temp")

        files = backend.list_files("/photos")
        hashes = backend.hash_files("/photos")

        assert [item.path for item in files] == ["2026-12/a.JPG"]
        assert set(hashes) == {"2026-12/a.JPG"}
