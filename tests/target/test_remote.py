"""
远程后端与 SSH 配置测试
"""

from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import nas_photosync.target.local as local_module
import nas_photosync.target.sftp as remote_module
from nas_photosync.target import LocalBackend, SSHConfig, TargetNotFoundError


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

    def test_rejects_disabled_host_key_checking(self):
        """直接构造也拒绝关闭主机密钥校验"""
        with pytest.raises(ValueError, match="strict_host_key_checking must remain"):
            SSHConfig(
                host="nas.local",
                port=2222,
                username="user",
                key_path="~/.ssh/id_ed25519",
                strict_host_key_checking=False,
            )

    def test_rejects_non_bool_security_flags(self):
        """直接构造拒绝非 True 的布尔安全开关"""
        with pytest.raises(ValueError, match="strict_host_key_checking must remain"):
            SSHConfig(
                host="nas.local",
                port=2222,
                username="user",
                key_path="~/.ssh/id_ed25519",
                strict_host_key_checking=1,  # type: ignore[arg-type]
            )
        with pytest.raises(ValueError, match="batch_mode must remain"):
            SSHConfig(
                host="nas.local",
                port=2222,
                username="user",
                key_path="~/.ssh/id_ed25519",
                batch_mode=None,  # type: ignore[arg-type]
            )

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

    def test_control_path_uses_private_xdg_runtime_directory(
        self, monkeypatch, tmp_path
    ):
        """POSIX ControlPath 默认使用 XDG_RUNTIME_DIR 下的 0700 目录并含 %C"""
        runtime = tmp_path / "runtime"
        runtime.mkdir(mode=0o700)
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
        config = SSHConfig(
            host="nas.local",
            port=2222,
            username="user",
            key_path="~/.ssh/id_ed25519",
        )
        expected_dir = runtime / "nas-photosync"
        assert config.control_path == str(expected_dir / "ssh-%C")
        assert "%C" in config.control_path
        assert expected_dir.is_dir()
        if os.name != "nt":
            assert expected_dir.stat().st_mode & 0o777 == 0o700

    def test_control_path_falls_back_to_uid_temp_directory(self, monkeypatch, tmp_path):
        """XDG_RUNTIME_DIR 缺失时回退到按 UID 隔离的 0700 临时目录"""
        monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
        temp_root = tmp_path / "tmp"
        temp_root.mkdir()
        monkeypatch.setattr(
            remote_module.tempfile, "gettempdir", lambda: str(temp_root)
        )
        uid = getattr(os, "getuid", lambda: "user")()
        expected_dir = temp_root / f"nas-photosync-{uid}"
        config = SSHConfig(
            host="nas.local",
            port=2222,
            username="user",
            key_path="~/.ssh/id_ed25519",
        )
        assert config.control_path == str(expected_dir / "ssh-%C")
        assert expected_dir.is_dir()
        if os.name != "nt":
            assert expected_dir.stat().st_mode & 0o777 == 0o700

    def test_control_path_falls_back_when_xdg_directory_unusable(
        self, monkeypatch, tmp_path, caplog
    ):
        """XDG_RUNTIME_DIR 下目标不是目录时告警并回退"""
        runtime = tmp_path / "runtime"
        runtime.mkdir()
        (runtime / "nas-photosync").write_text("not a directory", encoding="utf-8")
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
        temp_root = tmp_path / "tmp"
        temp_root.mkdir()
        monkeypatch.setattr(
            remote_module.tempfile, "gettempdir", lambda: str(temp_root)
        )
        uid = getattr(os, "getuid", lambda: "user")()
        with caplog.at_level(logging.WARNING):
            config = SSHConfig(
                host="nas.local",
                port=2222,
                username="user",
                key_path="~/.ssh/id_ed25519",
            )
        assert config.control_path == str(temp_root / f"nas-photosync-{uid}" / "ssh-%C")
        assert "Cannot use SSH control path directory" in caplog.text

    def test_control_path_ignores_relative_xdg_runtime_dir(
        self, monkeypatch, tmp_path, caplog
    ):
        """非绝对的 XDG_RUNTIME_DIR 被忽略并回退到私有临时目录"""
        monkeypatch.setenv("XDG_RUNTIME_DIR", "relative/runtime")
        temp_root = tmp_path / "tmp"
        temp_root.mkdir()
        monkeypatch.setattr(
            remote_module.tempfile, "gettempdir", lambda: str(temp_root)
        )
        uid = getattr(os, "getuid", lambda: "user")()
        with caplog.at_level(logging.WARNING):
            config = SSHConfig(
                host="nas.local",
                port=2222,
                username="user",
                key_path="~/.ssh/id_ed25519",
            )
        assert config.control_path == str(temp_root / f"nas-photosync-{uid}" / "ssh-%C")
        assert "non-absolute XDG_RUNTIME_DIR" in caplog.text

    def test_control_path_raises_when_no_private_directory_available(
        self, monkeypatch, tmp_path
    ):
        """所有候选目录都无法安全创建时抛出 OSError"""
        monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
        temp_root = tmp_path / "tmp"
        temp_root.mkdir()
        monkeypatch.setattr(
            remote_module.tempfile, "gettempdir", lambda: str(temp_root)
        )
        uid = getattr(os, "getuid", lambda: "user")()
        (temp_root / f"nas-photosync-{uid}").write_text("file", encoding="utf-8")
        with pytest.raises(OSError, match="cannot create private SSH control"):
            SSHConfig(
                host="nas.local",
                port=2222,
                username="user",
                key_path="~/.ssh/id_ed25519",
            )

    @pytest.mark.parametrize(
        ("field", "value", "match"),
        [
            ("host", "-oProxyCommand=evil", "must not start with"),
            ("username", "-oProxyCommand=evil", "must not start with"),
            ("host", "", "must not be empty"),
            ("username", "", "must not be empty"),
            ("host", "nas local", "whitespace or control"),
            ("host", "nas\nlocal", "whitespace or control"),
            ("host", "nas\x1b[31m", "whitespace or control"),
            ("username", "user name", "whitespace or control"),
            ("username", "user\tname", "whitespace or control"),
            ("username", "user\x00name", "whitespace or control"),
            ("host", "user@nas", "forbidden character"),
            ("username", "user@host", "forbidden character"),
            ("host", "nas/path", "forbidden character"),
            ("username", r"domain\user", "forbidden character"),
            ("username", "user:pass", "forbidden character"),
        ],
    )
    def test_rejects_unsafe_host_and_username(self, field, value, match):
        """主机/用户名以 - 开头、含空白/控制字符或分隔符时拒绝"""
        kwargs = {
            "host": "nas.local",
            "port": 22,
            "username": "user",
            "key_path": "~/.ssh/id_ed25519",
        }
        kwargs[field] = value
        with pytest.raises(ValueError, match=match):
            SSHConfig(**kwargs)

    def test_rejects_non_string_host_and_username(self):
        """非字符串主机/用户名直接报错"""
        with pytest.raises(ValueError, match="must be a string"):
            SSHConfig(
                host=123,  # type: ignore[arg-type]
                port=22,
                username="user",
                key_path="~/.ssh/id_ed25519",
            )
        with pytest.raises(ValueError, match="must be a string"):
            SSHConfig(
                host="nas.local",
                port=22,
                username=123,  # type: ignore[arg-type]
                key_path="~/.ssh/id_ed25519",
            )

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

    def test_rejects_disabled_batch_mode(self):
        """直接构造也拒绝关闭 BatchMode"""
        with pytest.raises(ValueError, match="batch_mode must remain"):
            SSHConfig(
                host="nas.local",
                port=22,
                username="user",
                key_path="~/.ssh/id_ed25519",
                batch_mode=False,
            )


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

    def test_download_file(self, tmp_path):
        """下载原语复制文件并返回字节数，缺失文件抛出不存在错误"""
        backend = LocalBackend(tmp_path / "nas")
        backend.ensure_dir("/photos")
        (tmp_path / "nas" / "photos" / "a.JPG").write_bytes(b"hello")
        destination = tmp_path / "dest" / "a.JPG"

        assert backend.download_file("/photos/a.JPG", destination) == 5
        assert destination.read_bytes() == b"hello"
        with pytest.raises(TargetNotFoundError, match="not found"):
            backend.download_file("/photos/missing", tmp_path / "missing")


class TestLocalBackendEdges:
    """本地后端边界行为测试"""

    def test_list_missing_directory_returns_empty(self, tmp_path):
        backend = LocalBackend(tmp_path / "nas")
        assert backend.list_files("/missing") == []

    def test_run_exiftool_uses_argv_without_shell(self, tmp_path):
        """本地 exiftool 通过 argv 列表调用并使用 -- 结束选项"""
        backend = LocalBackend(tmp_path / "nas")
        completed = MagicMock(returncode=0, stdout="[]", stderr="")

        with patch.object(
            local_module.subprocess, "run", return_value=completed
        ) as run:
            assert backend.run_exiftool("/photos", 12) == "[]"

        argv = run.call_args.args[0]
        assert isinstance(argv, list)
        assert argv[0] == "exiftool"
        assert "-j" in argv
        assert argv[-2:] == ["--", "/photos"]
        assert run.call_args.kwargs["timeout"] == 12
        assert run.call_args.kwargs.get("shell") is False

    @pytest.mark.parametrize("returncode", [0, 1])
    def test_run_exiftool_tolerates_minor_exit_codes(self, tmp_path, returncode):
        """exiftool 返回 0 或 1 时返回 stdout"""
        backend = LocalBackend(tmp_path / "nas")
        completed = MagicMock(returncode=returncode, stdout='[{"a":1}]', stderr="")
        with patch.object(local_module.subprocess, "run", return_value=completed):
            assert backend.run_exiftool("/photos") == '[{"a":1}]'

    def test_run_exiftool_fatal_exit_raises(self, tmp_path):
        """exiftool 返回码大于 1 时抛出运行错误"""
        backend = LocalBackend(tmp_path / "nas")
        completed = MagicMock(returncode=2, stdout="", stderr="bad args")
        with patch.object(local_module.subprocess, "run", return_value=completed):
            with pytest.raises(RuntimeError, match="Local exiftool failed"):
                backend.run_exiftool("/photos")

    @pytest.mark.parametrize(
        "photo_root",
        [
            "",
            "-photos",
            "relative/photos",
            "/photos\nrm -rf /",
            "/photos\x00evil",
            "/photos\x1b",
            "/photos\udcff",
        ],
    )
    def test_run_exiftool_rejects_unsafe_root(self, tmp_path, photo_root):
        """相对路径、- 开头、控制字符/代理项在启动 exiftool 前拒绝"""
        backend = LocalBackend(tmp_path / "nas")
        with patch.object(local_module.subprocess, "run") as run:
            with pytest.raises(ValueError):
                backend.run_exiftool(photo_root)
        run.assert_not_called()

    def test_local_backend_has_no_shell_execution_method(self):
        """本地后端不再暴露 shell=True 的 run_shell 边界"""
        assert not hasattr(LocalBackend, "run_shell")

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


class TestLocalBackendTransport:
    """本地后端上传传输原语"""

    def test_upload_and_place_new(self, tmp_path):
        """复制到临时文件后用硬链接放到最终路径"""
        backend = LocalBackend(tmp_path / "nas")
        source = tmp_path / "src.JPG"
        source.write_bytes(b"payload")

        ok, error = backend.upload(source, "/photos/.temp/a.JPG", 10)
        assert (ok, error) == (True, None)
        status, place_error = backend.place_no_overwrite(
            "/photos/.temp/a.JPG", "/photos/a.JPG"
        )
        assert (status, place_error) == ("new", None)
        assert (backend.root / "photos" / "a.JPG").read_bytes() == b"payload"

    def test_upload_missing_source_and_many(self, tmp_path):
        """源文件缺失返回错误；批量遇到失败即停止"""
        backend = LocalBackend(tmp_path / "nas")
        missing = tmp_path / "missing.JPG"
        source = tmp_path / "ok.JPG"
        source.write_bytes(b"ok")

        ok, error = backend.upload(missing, "/photos/.temp/a.JPG", 10)
        assert ok is False
        assert error

        ok, error = backend.upload_many(
            [(source, "/photos/.temp/ok.JPG"), (missing, "/photos/.temp/x.JPG")],
            10,
        )
        assert ok is False
        assert error

    def test_place_existing_and_error(self, tmp_path, monkeypatch):
        """目标存在返回 exists；硬链接失败返回 error"""
        backend = LocalBackend(tmp_path / "nas")
        temp = backend.root / "photos" / ".temp" / "a.JPG"
        temp.parent.mkdir(parents=True)
        temp.write_bytes(b"new")
        final = backend.root / "photos" / "a.JPG"
        final.write_bytes(b"old")

        assert backend.place_no_overwrite("/photos/.temp/a.JPG", "/photos/a.JPG") == (
            "exists",
            None,
        )

        monkeypatch.setattr(
            "os.link",
            lambda *args, **kwargs: (_ for _ in ()).throw(OSError("no link")),
        )
        status, error = backend.place_no_overwrite(
            "/photos/.temp/a.JPG", "/photos/b.JPG"
        )
        assert status == "error"
        assert error is not None

    def test_size_sha256_and_file_exists(self, tmp_path):
        """本地大小、哈希与存在性查询"""
        backend = LocalBackend(tmp_path / "nas")
        path = backend.root / "photos" / "a.JPG"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"hello")

        assert backend.file_exists("/photos/a.JPG") is True
        assert backend.remote_size("/photos/a.JPG") == 5
        assert backend.sha256("/photos/a.JPG") == hashlib.sha256(b"hello").hexdigest()
        assert backend.remote_size("/photos/missing") is None
        assert backend.sha256("/photos/missing") is None

    def test_sync_paths_and_run_sync(self, tmp_path):
        """fsync 成功与缺失路径都只记录日志；run_sync 为空操作"""
        backend = LocalBackend(tmp_path / "nas")
        path = backend.root / "photos" / "a.JPG"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"a")

        backend.sync_paths(["/photos/a.JPG", "/photos/missing.JPG"])
        backend.run_sync(["/photos/a.JPG"])
        assert backend.run_script("echo hi", 1) is None

    def test_remove_temp_files_and_chunks(self, tmp_path):
        """删除合法临时文件，忽略越界名称"""
        backend = LocalBackend(tmp_path / "nas")
        temp_dir = backend.root / "photos" / ".temp"
        temp_dir.mkdir(parents=True)
        (temp_dir / "a.JPG").write_bytes(b"a")
        (temp_dir / "b.JPG").write_bytes(b"b")
        backend.temp_dir = "/photos/.temp"

        assert backend.remove_temp_files(["a.JPG", "../x", "", "."]) == 1
        assert backend.remove_temp_chunk(["'/photos/.temp/b.JPG'"]) == 1
        assert backend.remove_temp_files(["missing.JPG"]) == 0

    def test_cleanup_stale_temp(self, tmp_path):
        """按 mtime 清理旧临时文件；关闭阈值与缺失目录返回 0"""
        backend = LocalBackend(tmp_path / "nas")
        temp_dir = backend.root / "photos" / ".temp"
        temp_dir.mkdir(parents=True)
        old = temp_dir / "old.JPG"
        new = temp_dir / "new.JPG"
        old.write_bytes(b"old")
        new.write_bytes(b"new")
        old_time = 1_600_000_000
        os.utime(old, (old_time, old_time))

        assert backend.cleanup_stale_temp("/photos/.temp", 0) == 0
        assert backend.cleanup_stale_temp("/photos/missing", 1) == 0
        assert backend.cleanup_stale_temp("/photos/.temp", 1) == 1
        assert not old.exists()
        assert new.exists()

    def test_probe_writable_and_connection(self, tmp_path, monkeypatch):
        """可写性检查覆盖祖先目录、不可写与未知状态"""
        backend = LocalBackend(tmp_path / "nas")
        assert backend.test_connection() is True
        assert backend.probe_writable("/photos/2026-12") == "writable"

        monkeypatch.setattr("os.access", lambda *args: False)
        assert backend.probe_writable("/photos") == "unwritable"

        monkeypatch.setattr(
            "os.access", lambda *args: (_ for _ in ()).throw(OSError("x"))
        )
        assert backend.probe_writable("/photos") == "unknown"

    def test_rootless_identity_paths_and_unsupported_sftp(self, tmp_path):
        """root=None 时按绝对路径访问；SFTP 批处理明确报错"""
        backend = LocalBackend(None)
        source = tmp_path / "src.JPG"
        source.write_bytes(b"data")
        target = tmp_path / "out" / "a.JPG"

        assert backend.test_connection() is True
        ok, error = backend.upload_many([(source, str(target))], 10)
        assert (ok, error) == (True, None)
        assert target.read_bytes() == b"data"
        assert backend.upload_one_sftp(source, str(target), 10) == (True, None)

        with pytest.raises(Exception, match="does not support SFTP"):
            backend.run_sftp_batch(["put a b"], 10)

    def test_missing_root_connection(self, tmp_path):
        """root 不存在时连接检查失败"""
        backend = LocalBackend(tmp_path / "missing")
        backend.root = tmp_path / "gone"
        assert backend.test_connection() is False


class TestLocalBackendErrorBranches:
    """本地后端的错误与平台分支"""

    def test_probe_unknown_when_no_ancestor_exists(self, tmp_path, monkeypatch):
        """所有祖先都不存在时返回 unknown"""
        backend = LocalBackend(None)
        monkeypatch.setattr(Path, "exists", lambda self: False)
        assert backend.probe_writable("/missing/a") == "unknown"

    def test_upload_cleanup_failure_is_ignored(self, tmp_path, monkeypatch):
        """上传失败后清理临时文件也失败时不抛出"""
        backend = LocalBackend(tmp_path / "nas")
        missing = tmp_path / "missing.JPG"
        real_unlink = Path.unlink

        def fail_unlink(self, *args, **kwargs):
            raise OSError("unlink failed")

        monkeypatch.setattr(Path, "unlink", fail_unlink)
        ok, error = backend.upload(missing, "/photos/.temp/a.JPG", 10)
        assert ok is False
        assert error
        monkeypatch.setattr(Path, "unlink", real_unlink)

    def test_place_unlink_failure_is_logged(self, tmp_path, monkeypatch):
        """硬链接成功后删除临时文件失败只记录日志"""
        backend = LocalBackend(tmp_path / "nas")
        temp = backend.root / "photos" / ".temp" / "a.JPG"
        temp.parent.mkdir(parents=True)
        temp.write_bytes(b"payload")
        final = backend.root / "photos" / "a.JPG"

        def fail_unlink(self, *args, **kwargs):
            raise OSError("unlink failed")

        monkeypatch.setattr(Path, "unlink", fail_unlink)
        status, error = backend.place_no_overwrite(
            "/photos/.temp/a.JPG", "/photos/a.JPG"
        )
        assert (status, error) == ("new", None)
        assert final.exists()

    def test_sync_paths_windows_and_directory_fsync_failure(
        self, tmp_path, monkeypatch
    ):
        """Windows 跳过目录 fsync；目录 fsync 失败只记录日志"""
        backend = LocalBackend(tmp_path / "nas")
        path = backend.root / "photos" / "a.JPG"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"a")

        monkeypatch.setattr("os.name", "nt")
        backend.sync_paths(["/photos/a.JPG"])

        monkeypatch.setattr("os.name", "posix")
        monkeypatch.setattr(
            "os.open", lambda *args: (_ for _ in ()).throw(OSError("x"))
        )
        backend.sync_paths(["/photos/a.JPG"])

    def test_remove_temp_failures_and_missing_chunk(self, tmp_path, monkeypatch):
        """删除临时文件失败与缺失 chunk 都被安全忽略"""
        backend = LocalBackend(tmp_path / "nas")
        temp_dir = backend.root / "photos" / ".temp"
        temp_dir.mkdir(parents=True)
        (temp_dir / "a.JPG").write_bytes(b"a")
        backend.temp_dir = "/photos/.temp"

        real_unlink = local_module.os.unlink

        def fail_unlink(*args, **kwargs):
            raise OSError("x")

        monkeypatch.setattr(local_module.os, "unlink", fail_unlink)
        assert backend.remove_temp_files(["a.JPG"]) == 0

        assert backend.remove_temp_chunk(["/photos/.temp/missing.JPG"]) == 0
        assert backend.remove_temp_chunk(["/photos/.temp/a.JPG"]) == 0
        monkeypatch.setattr(local_module.os, "unlink", real_unlink)

    def test_cleanup_stale_temp_stat_failure(self, tmp_path, monkeypatch):
        """扫描临时文件时 lstat 或 os.stat(dir_fd) 失败不中断清理"""
        backend = LocalBackend(tmp_path / "nas")
        temp_dir = backend.root / "photos" / ".temp"
        temp_dir.mkdir(parents=True)
        stale = temp_dir / "a.JPG"
        stale.write_bytes(b"a")
        real_lstat = Path.lstat
        real_stat = local_module.os.stat

        def fail_lstat(self: Path):
            if self == stale:
                raise OSError("lstat failed")
            return real_lstat(self)

        def fail_stat(path, *args, **kwargs):
            if path == stale.name and kwargs.get("dir_fd") is not None:
                raise OSError("dirfd stat failed")
            return real_stat(path, *args, **kwargs)

        monkeypatch.setattr(Path, "lstat", fail_lstat)
        monkeypatch.setattr(local_module.os, "stat", fail_stat)
        assert backend.cleanup_stale_temp("/photos/.temp", 1) == 0
        assert stale.exists()


def test_hash_files_applies_audit_filters(tmp_path):
    """本地后端在哈希前应用扩展名/时间/大小过滤"""
    import os

    backend = LocalBackend(tmp_path / "nas")
    photos = backend.root / "photos"
    photos.mkdir(parents=True)
    (photos / "a.JPG").write_bytes(b"a")
    (photos / "b.MP4").write_bytes(b"b")
    old = photos / "old.JPG"
    old.write_bytes(b"old")
    os.utime(old, (1, 1))

    hashes = backend.hash_files(
        "/photos",
        extensions={".jpg"},
        since=100,
        max_size=10,
    )
    assert set(hashes) == {"a.JPG"}


def test_hash_files_skips_large_files(tmp_path):
    """max_size 过滤掉超过阈值的文件"""
    backend = LocalBackend(tmp_path / "nas")
    photos = backend.root / "photos"
    photos.mkdir(parents=True)
    (photos / "small.JPG").write_bytes(b"a")
    (photos / "large.JPG").write_bytes(b"a" * 100)

    hashes = backend.hash_files("/photos", max_size=10)
    assert set(hashes) == {"small.JPG"}


def test_local_backend_preserves_crlf_text(tmp_path):
    """LocalBackend 读写文本保留原始换行，不做 CRLF 转换"""
    backend = LocalBackend(tmp_path)
    content = '{"a":1}\r\n{"b":2}\r\n'
    backend.write_text_atomic("/ledger/host/seg.jsonl", content)
    assert (tmp_path / "ledger" / "host" / "seg.jsonl").read_bytes() == (
        content.encode("utf-8")
    )
    assert backend.read_text("/ledger/host/seg.jsonl") == content
