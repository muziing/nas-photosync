"""
SSH 远程后端测试

通过模拟 ``subprocess.run`` 验证命令构造与输出解析，不依赖真实 SSH 服务。
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

import nas_photosync.target.sftp as remote_module
from nas_photosync.target import TargetUnavailableError
from nas_photosync.target.sftp import SSHBackend, SSHConfig


def make_config(tmp_path: Path) -> SSHConfig:
    """构造指向测试主机的 SSH 配置"""
    return SSHConfig(
        host="nas.local",
        port=2222,
        username="user",
        key_path=str(tmp_path / "id_test"),
        known_hosts=str(tmp_path / "known_hosts"),
    )


def completed(
    stdout: str = "",
    returncode: int = 0,
    stderr: str = "",
) -> subprocess.CompletedProcess[str]:
    """构造 subprocess.CompletedProcess 测试对象"""
    return subprocess.CompletedProcess(
        args=[],
        returncode=returncode,
        stdout=stdout,
        stderr=stderr,
    )


class TestSSHBackendCommands:
    """SSHBackend 命令构造测试"""

    @pytest.fixture(autouse=True)
    def posix_platform(self, monkeypatch):
        """固定为 POSIX，确保命令包含连接复用选项"""
        monkeypatch.setattr(remote_module, "IS_WINDOWS", False)

    @pytest.fixture
    def backend(self, tmp_path):
        return SSHBackend(make_config(tmp_path))

    def test_run_success(self, backend):
        """_run 成功时返回完整结果"""
        with patch(
            "nas_photosync.target.sftp.subprocess.run", return_value=completed("ok\n")
        ):
            assert backend.run_shell("echo ok") == "ok\n"

    def test_remote_subprocess_uses_utf8_decoding(self, backend):
        """远端命令输出统一按 UTF-8 解码，不受 Windows 代码页影响"""
        with patch(
            "nas_photosync.target.sftp.subprocess.run", return_value=completed("ok")
        ) as run:
            backend.run_shell("echo ok")
        kwargs = run.call_args.kwargs
        assert kwargs["encoding"] == "utf-8"
        assert kwargs["errors"] == "replace"

        with patch(
            "nas_photosync.target.sftp.subprocess.run",
            return_value=completed("find: \u2018/tmp/x\u2019: No such file\n"),
        ) as run:
            output = backend.run_script("find /tmp/x", 30)
        assert output == "find: \u2018/tmp/x\u2019: No such file\n"
        kwargs = run.call_args.kwargs
        assert kwargs["encoding"] == "utf-8"
        assert kwargs["errors"] == "replace"

    def test_run_failure_raises_with_stderr(self, backend):
        """远程命令非零退出时抛出包含 stderr 的 RuntimeError"""
        with patch(
            "nas_photosync.target.sftp.subprocess.run",
            return_value=completed(returncode=255, stderr="permission denied\n"),
        ):
            with pytest.raises(RuntimeError) as exc_info:
                backend.run_shell("cat /secret")

        assert "255" in str(exc_info.value)
        assert "permission denied" in str(exc_info.value)

    def test_run_check_false_returns_result(self, backend):
        """check=False 时非零退出也返回结果"""
        with patch(
            "nas_photosync.target.sftp.subprocess.run",
            return_value=completed(returncode=1),
        ):
            result = backend._run("test -e /missing", check=False)

        assert result.returncode == 1

    def test_ensure_dir_quotes_path(self, backend):
        """目录路径会被 shlex 引用"""
        with patch(
            "nas_photosync.target.sftp.subprocess.run", return_value=completed()
        ) as run:
            backend.ensure_dir("/photos/My Card")

        command = run.call_args.args[0][-1]
        assert command == "mkdir -p -- '/photos/My Card'"

    def test_capabilities(self, backend):
        """SSH 后端声明原子改名、服务端哈希与 fsync 能力"""
        capabilities = backend.capabilities

        assert capabilities.atomic_no_overwrite is True
        assert capabilities.atomic_replace is True
        assert capabilities.remote_hash is True
        assert capabilities.remote_fsync is True
        assert capabilities.remote_shell is True
        assert capabilities.mtime is True

    def test_list_files_without_suffix(self, backend):
        """未指定后缀时递归查找、使用 NUL 分隔并跳过 .temp"""
        stdout = "a.JPG\x0010\x001700000000.5\x00sub/b.JPG\x0020\x001700000000.25\x00"
        with patch(
            "nas_photosync.target.sftp.subprocess.run",
            return_value=completed(stdout),
        ) as run:
            files = backend.list_files("/photos")

        command = run.call_args.args[0][-1]
        assert "-name" not in command
        assert ".temp" in command
        assert "-prune" in command
        assert "-printf '%P\\0%s\\0%T@\\0'" in command
        assert run.call_args.kwargs["errors"] == "surrogateescape"
        assert [(item.path, item.size, item.mtime) for item in files] == [
            ("a.JPG", 10, 1700000000.5),
            ("sub/b.JPG", 20, 1700000000.25),
        ]

    def test_list_files_accepts_legal_utf8_filename(self, backend):
        """合法 UTF-8（中文）文件名正常返回"""
        stdout = "照片 2026/照片.JPG\x0010\x001700000000\x00"
        with patch(
            "nas_photosync.target.sftp.subprocess.run",
            return_value=completed(stdout),
        ):
            files = backend.list_files("/photos")

        assert [item.path for item in files] == ["照片 2026/照片.JPG"]

    def test_list_files_parses_mtime_and_invalid_mtime(self, backend):
        """第三列是 mtime；无法解析时保留文件但 mtime 为 None"""
        stdout = "a.JPG\x0010\x001700000000.5\x00b.JPG\x0020\x00bad\x00"
        with patch(
            "nas_photosync.target.sftp.subprocess.run", return_value=completed(stdout)
        ):
            files = backend.list_files("/photos")

        assert [(item.path, item.mtime) for item in files] == [
            ("a.JPG", 1700000000.5),
            ("b.JPG", None),
        ]

    def test_list_files_suffix_and_invalid_size_field(self, backend):
        """后缀参数透传；非法大小按 0 容错，分号/特殊字符路径按 NUL 保留"""
        stdout = "no-size\x00not-a-number\x00bad-mtime\x00.limit\x003\x001.5\x00"
        with patch(
            "nas_photosync.target.sftp.subprocess.run", return_value=completed(stdout)
        ) as run:
            files = backend.list_files("/photos", suffix=".JPG")

        command = run.call_args.args[0][-1]
        assert "-name '*.JPG'" in command
        assert [(item.path, item.size, item.mtime) for item in files] == [
            ("no-size", 0, None),
            (".limit", 3, 1.5),
        ]

    def test_list_files_empty_output(self, backend):
        """远端没有匹配文件时返回空列表"""
        with patch(
            "nas_photosync.target.sftp.subprocess.run", return_value=completed("")
        ):
            assert backend.list_files("/photos") == []

    @pytest.mark.parametrize(
        "stdout",
        [
            "a.JPG\t10\t1700000000.5\n",
            "a.JPG\x0010\x001700000000.5",
            "a.JPG\x0010\x00",
            "/etc/passwd\x0010\x001700000000\x00",
            "../evil.jsonl\x0010\x001700000000\x00",
            "host/../../evil\x0010\x001700000000\x00",
            "a/./b\x0010\x001700000000\x00",
            "a//b\x0010\x001700000000\x00",
            "a\\b\x0010\x001700000000\x00",
            "bad\nname\x0010\x001700000000\x00",
            "bad\tname\x0010\x001700000000\x00",
            "bad\udcff.name\x0010\x001700000000\x00",
            "bad\ufffd.name\x0010\x001700000000\x00",
            "\x0010\x001700000000\x00",
            "host/seg.jsonl\x0010\x001700000000\x00incomplete\x00",
        ],
    )
    def test_list_files_rejects_malformed_or_unsafe_output(self, backend, stdout):
        """伪造/越界路径、换行/制表符、非法字节与残缺 NUL 结构整体拒绝"""
        with patch(
            "nas_photosync.target.sftp.subprocess.run",
            return_value=completed(stdout),
        ):
            with pytest.raises(TargetUnavailableError):
                backend.list_files("/photos")

    def test_read_text(self, backend):
        """读取远程文本文件走有界流式命令"""
        with patch.object(
            remote_module,
            "_run_process_bounded",
            return_value=(0, b"content", b"", 7, False, False),
        ) as bounded:
            assert backend.read_text("/ledger/a.jsonl") == "content"
        argv = bounded.call_args.args[0]
        assert argv[-1] == "cat -- /ledger/a.jsonl"
        assert bounded.call_args.kwargs["max_bytes"] == (
            remote_module.MAX_TEXT_RESPONSE_BYTES
        )

    def test_write_text_atomic_creates_parent(self, backend):
        """写入带父目录的远程文件时先创建目录"""
        with patch(
            "nas_photosync.target.sftp.subprocess.run", return_value=completed()
        ) as run:
            backend.write_text_atomic("/ledger/host/a.jsonl", "line\n")

        commands = [call.args[0][-1] for call in run.call_args_list]
        tmp_path = f"/ledger/host/a.jsonl.tmp.{os.getpid()}"
        assert commands == [
            "mkdir -p -- /ledger/host",
            f"cat -- > {tmp_path}",
            f"mv -f -- {tmp_path} /ledger/host/a.jsonl",
        ]
        assert run.call_args_list[1].kwargs["input"] == b"line\n"
        assert "text" not in run.call_args_list[1].kwargs

    def test_run_with_input_uses_bytes_and_decodes_output(self, backend):
        """带 stdin 的远端命令使用 UTF-8 字节输入并解码字节输出"""
        raw_result = subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout="ok 中文\n".encode(),
            stderr=b"warn\n",
        )
        with patch(
            "nas_photosync.target.sftp.subprocess.run", return_value=raw_result
        ) as run:
            result = backend._run("cat > /tmp/a", input_text="line\n")

        assert result.stdout == "ok 中文\n"
        assert result.stderr == "warn\n"
        assert run.call_args.kwargs["input"] == b"line\n"
        assert "text" not in run.call_args.kwargs

    def test_write_text_atomic_without_parent(self, backend):
        """根目录下文件不调用 mkdir"""
        with patch(
            "nas_photosync.target.sftp.subprocess.run", return_value=completed()
        ) as run:
            backend.write_text_atomic("/a.jsonl", "line\n")

        commands = [call.args[0][-1] for call in run.call_args_list]
        assert len(commands) == 2
        assert commands[0].startswith("cat -- > /a.jsonl.tmp.")

    def test_delete_file(self, backend):
        """删除远程文件"""
        with patch(
            "nas_photosync.target.sftp.subprocess.run", return_value=completed()
        ) as run:
            backend.delete_file("/photos/a.JPG")

        assert run.call_args.args[0][-1] == "rm -f -- /photos/a.JPG"

    def test_exists(self, backend):
        """test -e 返回码映射为布尔值"""
        with patch(
            "nas_photosync.target.sftp.subprocess.run",
            return_value=completed(returncode=0),
        ):
            assert backend.exists("/photos/a.JPG") is True

        with patch(
            "nas_photosync.target.sftp.subprocess.run",
            return_value=completed(returncode=1),
        ):
            assert backend.exists("/photos/missing.JPG") is False

    def test_run_exiftool_uses_absolute_path_and_double_dash(self, backend):
        """exiftool 路径前加 --，退出码 1 容错、大于 1 报错"""
        with patch(
            "nas_photosync.target.sftp.subprocess.run",
            return_value=completed('{"a":1}', returncode=1),
        ) as run:
            assert backend.run_exiftool("/photos/My Card", 20) == '{"a":1}'

        script = run.call_args.args[0][-1]
        assert script.startswith("exiftool -j -n ")
        assert "-r -- '/photos/My Card'" in script

        with patch(
            "nas_photosync.target.sftp.subprocess.run",
            return_value=completed(returncode=2, stderr="bad args\n"),
        ):
            with pytest.raises(RuntimeError, match="Remote exiftool failed"):
                backend.run_exiftool("/photos", 20)

    @pytest.mark.parametrize(
        "photo_root", ["", "photos", "-photos", "/photos\nbad", "/photos/../etc"]
    )
    def test_run_exiftool_rejects_unsafe_root(self, backend, photo_root):
        """非绝对、- 开头、控制字符或越界路径在启动前拒绝"""
        with patch("nas_photosync.target.sftp.subprocess.run") as run:
            with pytest.raises(remote_module.SftpPathError):
                backend.run_exiftool(photo_root, 20)
        run.assert_not_called()

    @pytest.mark.parametrize(
        "remote_path",
        ["", "photos", "-photos", "/photos/../etc", "/photos//a", "/photos/./a"],
    )
    def test_remote_shell_commands_reject_non_absolute_or_unsafe_paths(
        self, backend, remote_path
    ):
        """远程 shell 原语统一拒绝相对路径、- 开头与非规范路径"""
        operations = [
            lambda: backend.ensure_dir(remote_path),
            lambda: backend.list_files(remote_path),
            lambda: backend.read_text(remote_path),
            lambda: backend.write_text_atomic(remote_path, "x"),
            lambda: backend.delete_file(remote_path),
            lambda: backend.exists(remote_path),
            lambda: backend.hash_files(remote_path),
            lambda: backend.probe_writable(remote_path),
            lambda: backend.remote_size(remote_path),
            lambda: backend.sha256(remote_path),
            lambda: backend.sync_paths([remote_path]),
            lambda: backend.cleanup_stale_temp(remote_path, 1),
            lambda: backend.place_no_overwrite(remote_path, "/photos/a.JPG"),
        ]
        with patch("nas_photosync.target.sftp.subprocess.run") as run:
            for operation in operations:
                with pytest.raises(remote_module.SftpPathError):
                    operation()
        run.assert_not_called()

    def test_remote_shell_commands_include_double_dash(self, backend):
        """mkdir/find/cat/mv/rm/stat/sha256sum/sync/find 均显式使用 --"""
        stdout = "a.JPG\x0010\x001700000000\x00"
        with patch(
            "nas_photosync.target.sftp.subprocess.run",
            return_value=completed(stdout),
        ) as run:
            backend.list_files("/photos")
            list_cmd = run.call_args.args[0][-1]

        with patch.object(
            remote_module,
            "_run_process_bounded",
            return_value=(0, b"hi", b"", 2, False, False),
        ) as bounded:
            backend.read_text("/photos/a.JPG")
            read_cmd = bounded.call_args.args[0][-1]

        with patch(
            "nas_photosync.target.sftp.subprocess.run",
            return_value=completed("5"),
        ) as run:
            backend.remote_size("/photos/a.JPG")
            size_cmd = run.call_args.args[0][-1]

        with patch(
            "nas_photosync.target.sftp.subprocess.run",
            return_value=completed("a" * 64 + "  /photos/a.JPG\0"),
        ) as run:
            backend.sha256("/photos/a.JPG")
            sha_cmd = run.call_args.args[0][-1]

        assert list_cmd.startswith("find -- ")
        assert read_cmd == "cat -- /photos/a.JPG"
        assert "stat -c %s -- /photos/a.JPG" in size_cmd
        assert sha_cmd == "sha256sum -z -- /photos/a.JPG"

        with patch("nas_photosync.target.sftp.subprocess.run") as run:
            run.return_value = completed("0")
            backend.sync_paths(["/photos/a.JPG"])
            sync_cmd = run.call_args.args[0][-1]
        assert sync_cmd == "sync -f -- /photos/a.JPG"

    def test_remote_shell_quoted_paths_validation(self, backend):
        """run_sync 与 remove_temp_chunk 拒绝非法引用/相对路径并保留安全引用"""
        with (
            patch("nas_photosync.target.sftp.subprocess.run") as run,
            pytest.raises(remote_module.SftpPathError),
        ):
            backend.run_sync(["'unterminated"])
        run.assert_not_called()

        with pytest.raises(remote_module.SftpPathError):
            backend.run_sync(["'/a' '/b'"])
        with pytest.raises(remote_module.SftpPathError):
            backend.remove_temp_chunk([""])
        with pytest.raises(remote_module.SftpPathError):
            backend.remove_temp_chunk(["relative"])

        with patch(
            "nas_photosync.target.sftp.subprocess.run",
            return_value=completed(stdout="1\n"),
        ) as run:
            assert backend.remove_temp_chunk(["'/photos/.temp/a.JPG'"]) == 1
        assert "/photos/.temp/a.JPG" in run.call_args.args[0][-1]

    def test_remove_temp_files_requires_absolute_temp_dir(self, backend):
        """相对临时目录被拒绝，绝对目录可构造命令"""
        with pytest.raises(remote_module.SftpPathError):
            backend.remove_temp_files(["a.JPG"], temp_dir=".temp")
        with patch(
            "nas_photosync.target.sftp.subprocess.run",
            return_value=completed(stdout="1"),
        ) as run:
            assert backend.remove_temp_files(["a.JPG"], temp_dir="/photos/.temp") == 1
        assert "/photos/.temp/a.JPG" in run.call_args.args[0][-1]

    def test_cleanup_stale_temp_uses_find_double_dash(self, backend):
        """过期临时文件清理命令使用绝对路径与 find --"""
        with patch.object(backend, "run_script", return_value="") as run:
            assert backend.cleanup_stale_temp("/photos/.temp", 1) == 0
        script = run.call_args.args[0]
        assert script.startswith("find -- /photos/.temp ")

    def test_hash_files_without_nice(self, backend):
        """默认不添加 nice/ionice 前缀"""
        stdout = "abc  /photos/a.JPG\0def  /photos/sub/b.JPG\0"
        with patch(
            "nas_photosync.target.sftp.subprocess.run",
            return_value=completed(stdout),
        ) as run:
            hashes = backend.hash_files("/photos")

        command = run.call_args.args[0][-1]
        assert not command.startswith("nice")
        assert ".temp" in command
        assert "-prune" in command
        assert hashes == {
            "a.JPG": "abc",
            "sub/b.JPG": "def",
        }

    def test_hash_files_with_priority_and_bad_entries(self, backend):
        """nice/ionice 前缀、无分隔符与空条目都会被正确处理"""
        stdout = "abc  /photos/a.JPG\0garbage\0\n\0def  /photos/b.JPG\n\0"
        with patch(
            "nas_photosync.target.sftp.subprocess.run",
            return_value=completed(stdout),
        ) as run:
            hashes = backend.hash_files(
                "/photos",
                nice=10,
                ionice_class=3,
            )

        command = run.call_args.args[0][-1]
        assert command.startswith("ionice -c 3 nice -n 10 find ")
        assert hashes == {"a.JPG": "abc", "b.JPG": "def"}


def test_run_sync_empty_is_noop(tmp_path):
    """空路径列表不执行 sync -f"""
    backend = SSHBackend(make_config(tmp_path))
    with patch("nas_photosync.target.sftp.subprocess.run") as run:
        backend.run_sync([])
    run.assert_not_called()


def test_hash_files_applies_audit_filters(tmp_path: Path):
    """审计过滤条件写入远端 find 命令"""
    backend = SSHBackend(make_config(tmp_path))
    stdout = "abc  /photos/a.JPG\0"
    with patch(
        "nas_photosync.target.sftp.subprocess.run",
        return_value=completed(stdout),
    ) as run:
        backend.hash_files(
            "/photos",
            extensions={".jpg", ".mp4"},
            since=100,
            max_size=1024,
        )

    command = run.call_args.args[0][-1]
    assert "-iname '*.jpg'" in command
    assert "-iname '*.mp4'" in command
    assert "-size -1025c" in command
    assert "-newermt @100" in command


class TestSSHPlaceNoOverwrite:
    """SFTP 不覆盖放置的超时、探测与重试状态测试"""

    def test_uses_configured_timeout(self, tmp_path: Path) -> None:
        """改名命令使用调用方传入的超时"""
        backend = SSHBackend(make_config(tmp_path))
        with patch(
            "nas_photosync.target.sftp.subprocess.run",
            return_value=completed("NEW"),
        ) as run:
            status, error = backend.place_no_overwrite(
                "/photos/.temp/a.JPG",
                "/photos/a.JPG",
                timeout=12.5,
            )
        assert (status, error) == ("new", None)
        assert run.call_args.kwargs["timeout"] == 12.5

    @pytest.mark.parametrize(
        ("final_exists", "temp_exists", "expected"),
        [
            (True, False, "new"),
            (True, True, "exists"),
            (False, True, "retry"),
            (False, False, "error"),
        ],
    )
    def test_timeout_probe_quadrants(
        self,
        tmp_path: Path,
        final_exists: bool,
        temp_exists: bool,
        expected: str,
    ) -> None:
        """超时后按最终/临时文件存在性分类结果"""
        backend = SSHBackend(make_config(tmp_path))

        def fake_run(cmd, **kwargs):
            """模拟改名超时与后续探测输出"""
            text = " ".join(str(part) for part in cmd)
            if "ln --" in text:
                raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout", 60))
            exists = temp_exists if ".temp" in text else final_exists
            return completed("YES" if exists else "NO")

        with patch(
            "nas_photosync.target.sftp.subprocess.run",
            side_effect=fake_run,
        ):
            status, error = backend.place_no_overwrite(
                "/photos/.temp/a.JPG",
                "/photos/a.JPG",
                timeout=3,
            )

        assert status == expected
        if expected == "error":
            assert error is not None and "超时" in error
        elif expected == "retry":
            assert error is not None and "超时" in error
        else:
            assert error is None

    def test_transport_nonzero_probe_retry(self, tmp_path: Path) -> None:
        """SSH 传输级非零退出经探测确认临时仍在时返回 retry"""
        backend = SSHBackend(make_config(tmp_path))

        def fake_run(cmd, **kwargs):
            """改名命令返回 255，探测显示最终不存在、临时存在"""
            text = " ".join(str(part) for part in cmd)
            if "ln --" in text:
                return completed(returncode=255, stderr="connection lost\n")
            return completed("YES" if ".temp" in text else "NO")

        with patch(
            "nas_photosync.target.sftp.subprocess.run",
            side_effect=fake_run,
        ):
            status, error = backend.place_no_overwrite(
                "/photos/.temp/a.JPG",
                "/photos/a.JPG",
            )
        assert status == "retry"
        assert error == "connection lost"

    def test_probe_failure_returns_error(self, tmp_path: Path) -> None:
        """改名超时后探测失败返回错误且不重试"""
        backend = SSHBackend(make_config(tmp_path))

        def fake_run(cmd, **kwargs):
            """改名超时，后续探测返回失败"""
            text = " ".join(str(part) for part in cmd)
            if "ln --" in text:
                raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout", 60))
            return completed(returncode=1, stderr="probe failed\n")

        with patch(
            "nas_photosync.target.sftp.subprocess.run",
            side_effect=fake_run,
        ):
            status, error = backend.place_no_overwrite(
                "/photos/.temp/a.JPG",
                "/photos/a.JPG",
            )
        assert status == "error"
        assert error is not None
        assert "无法确认" in error
        assert "probe failed" in error

    def test_explicit_script_error_does_not_probe(self, tmp_path: Path) -> None:
        """脚本明确返回 ERROR 时不探测也不返回 retry"""
        backend = SSHBackend(make_config(tmp_path))
        with patch(
            "nas_photosync.target.sftp.subprocess.run",
            return_value=completed("ERROR"),
        ) as run:
            status, error = backend.place_no_overwrite(
                "/photos/.temp/a.JPG",
                "/photos/a.JPG",
            )
        assert status == "error"
        assert error is not None and "无法判断" in error
        assert run.call_count == 1

    def test_probe_exists_errors(self, tmp_path: Path) -> None:
        """严格探测的超时、OSError、非零、空输出与异常输出均抛错"""
        backend = SSHBackend(make_config(tmp_path))
        cases = [
            subprocess.TimeoutExpired("ssh", 10),
            OSError("ssh missing"),
            completed(returncode=1, stderr="denied\n"),
            completed(""),
            completed("MAYBE"),
        ]
        for case in cases:
            with patch(
                "nas_photosync.target.sftp.subprocess.run",
                side_effect=case if isinstance(case, BaseException) else None,
                return_value=case if not isinstance(case, BaseException) else None,
            ):
                with pytest.raises(TargetUnavailableError, match="probe|Unexpected"):
                    backend._probe_exists("/photos/a.JPG")


class TestSSHDownloadFile:
    """SFTP 下载原语测试"""

    def test_download_success(self, tmp_path: Path) -> None:
        """成功下载返回文件大小"""
        backend = SSHBackend(make_config(tmp_path))
        destination = tmp_path / "out" / "a.jpg"

        def fake_batch(
            commands: list[str], timeout: int
        ) -> subprocess.CompletedProcess[bytes]:
            """模拟 SFTP get 写入本地文件"""
            assert commands == [f'get "/photos/a.jpg" "{destination.as_posix()}"']
            assert timeout > 0
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(b"data")
            return subprocess.CompletedProcess(
                args=[], returncode=0, stdout=b"", stderr=b""
            )

        with patch.object(backend, "run_sftp_batch", side_effect=fake_batch):
            assert backend.download_file("/photos/a.jpg", destination) == 4
        assert destination.read_bytes() == b"data"

    def test_download_failure_modes(self, tmp_path: Path) -> None:
        """超时、执行异常与非零退出均映射为目标端不可用"""
        backend = SSHBackend(make_config(tmp_path))
        destination = tmp_path / "a.jpg"

        with patch.object(
            backend,
            "run_sftp_batch",
            side_effect=subprocess.TimeoutExpired("sftp", 1),
        ):
            with pytest.raises(TargetUnavailableError, match="timed out"):
                backend.download_file("/photos/a.jpg", destination)

        with patch.object(backend, "run_sftp_batch", side_effect=OSError("missing")):
            with pytest.raises(TargetUnavailableError, match="failed"):
                backend.download_file("/photos/a.jpg", destination)

        bytes_error = subprocess.CompletedProcess(
            args=[], returncode=1, stdout=b"", stderr=b"denied\n"
        )
        with patch.object(backend, "run_sftp_batch", return_value=bytes_error):
            with pytest.raises(TargetUnavailableError, match="denied"):
                backend.download_file("/photos/a.jpg", destination)

        str_error = completed(returncode=1, stderr="text error\n")
        with patch.object(backend, "run_sftp_batch", return_value=str_error):
            with pytest.raises(TargetUnavailableError, match="text error"):
                backend.download_file("/photos/a.jpg", destination)
