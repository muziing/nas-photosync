"""
远程后端与 SSH 配置测试
"""

from __future__ import annotations

import hashlib
from unittest.mock import patch

from snapsync.remote import LocalBackend, SSHConfig


class TestSSHConfig:
    """SSH 配置测试"""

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


class TestLocalBackend:
    """本地后端测试"""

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
