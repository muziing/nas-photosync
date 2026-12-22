"""
SFTP 批处理命令注入与恶意路径测试

覆盖控制字符、双引号、反斜杠、通配符、``..`` 路径段与恶意文件名，
确认批处理文件只包含预期单条命令，危险路径在构造命令前即被拒绝。
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

import nas_photosync.target.sftp as sftp_module
from nas_photosync.target import TargetUnavailableError
from nas_photosync.target.sftp import SftpPathError, SSHBackend, SSHConfig


def _backend(tmp_path: Path) -> SSHBackend:
    """构造指向测试主机的 SSH 后端"""
    config = SSHConfig(
        host="nas.local",
        port=2222,
        username="user",
        key_path=str(tmp_path / "id_test"),
        known_hosts=str(tmp_path / "known_hosts"),
    )
    return SSHBackend(config)


def _completed_bytes(returncode: int = 0) -> subprocess.CompletedProcess[bytes]:
    """构造 bytes 模式的外部命令结果"""
    return subprocess.CompletedProcess(
        args=[],
        returncode=returncode,
        stdout=b"",
        stderr=b"",
    )


class TestSftpPathRejection:
    """危险 SFTP 路径拒绝测试"""

    @pytest.mark.parametrize(
        "remote_path",
        [
            "",
            "/photos/bad\nname.JPG",
            "/photos/bad\rname.JPG",
            "/photos/bad\x00name.JPG",
            "/photos/bad\x1b[31mname.JPG",
            '/photos/bad"name.JPG',
            "/photos/bad\\name.JPG",
            "/photos/bad*name.JPG",
            "/photos/bad?name.JPG",
            "/photos/bad[name].JPG",
            "/photos/../secret.JPG",
            "..",
        ],
    )
    def test_download_rejects_unsafe_remote_path(
        self, tmp_path: Path, remote_path: str
    ) -> None:
        """危险远端路径在启动 SFTP 前拒绝且不创建本地目录"""
        backend = _backend(tmp_path)
        destination = tmp_path / "out" / "file.JPG"
        with (
            patch.object(backend, "run_sftp_batch") as batch,
            pytest.raises(TargetUnavailableError, match="Unsafe SFTP download path"),
        ):
            backend.download_file(remote_path, destination)
        batch.assert_not_called()
        assert not destination.parent.exists()

    def test_download_rejects_unsafe_local_path(self, tmp_path: Path) -> None:
        """本地目标路径含引号/换行/控制字符时拒绝"""
        backend = _backend(tmp_path)
        with patch.object(backend, "run_sftp_batch") as batch:
            for bad_name in ['bad"out.JPG', "bad\nout.JPG", "bad\x1bout.JPG"]:
                destination = tmp_path / bad_name
                with pytest.raises(TargetUnavailableError, match="Unsafe SFTP"):
                    backend.download_file("/photos/a.JPG", destination)
        batch.assert_not_called()

    def test_error_message_does_not_embed_raw_control_characters(
        self, tmp_path: Path
    ) -> None:
        """拒绝错误信息使用 repr，不把换行/ESC 原样带出"""
        backend = _backend(tmp_path)
        with pytest.raises(TargetUnavailableError) as exc_info:
            backend.download_file("/photos/bad\nname.JPG", tmp_path / "out.JPG")
        message = str(exc_info.value)
        assert "\n" not in message
        assert "\x1b" not in message
        assert "\\n" in message

    @pytest.mark.parametrize(
        "remote_path",
        ["/photos/a\nb.JPG", '/photos/a"b.JPG', "/photos/../evil.JPG"],
    )
    def test_upload_many_and_one_reject_unsafe_remote_path(
        self, tmp_path: Path, remote_path: str
    ) -> None:
        """批量与单文件 SFTP 上传拒绝危险远端路径，不调用 subprocess"""
        backend = _backend(tmp_path)
        local = tmp_path / "src.JPG"
        local.write_bytes(b"data")

        with patch("nas_photosync.target.sftp.subprocess.run") as run:
            ok, error = backend.upload_many([(local, remote_path)], 10)
            assert ok is False
            assert error is not None
            assert "SFTP path" in error or "forbidden" in error

            ok_one, error_one = backend.upload_one_sftp(local, remote_path, 10)
            assert ok_one is False
            assert error_one is not None
            run.assert_not_called()

    def test_upload_rejects_unsafe_local_path(self, tmp_path: Path) -> None:
        """本地源路径含双引号/换行/控制字符时上传失败且不启动命令"""
        backend = _backend(tmp_path)
        # 路径校验在打开源文件之前完成；不实际创建 Windows 非法文件名
        bad_local = tmp_path / 'bad"local.JPG'

        with patch("nas_photosync.target.sftp.subprocess.run") as run:
            ok, error = backend.upload_one_sftp(bad_local, "/photos/indexed.jpg", 10)
        assert ok is False
        assert error is not None
        run.assert_not_called()

    def test_download_rejects_surrogateescape_paths(self, tmp_path: Path) -> None:
        """非法 UTF-8 字节路径映射为 TargetUnavailableError 而非编码异常"""
        backend = _backend(tmp_path)
        remote = "/photos/bad\udcff.JPG"
        local = tmp_path / "out\udcff.JPG"
        with (
            patch.object(backend, "run_sftp_batch") as batch,
            pytest.raises(TargetUnavailableError, match="Unsafe SFTP download path"),
        ):
            backend.download_file(remote, tmp_path / "safe.JPG")
        with (
            patch.object(backend, "run_sftp_batch") as batch,
            pytest.raises(TargetUnavailableError, match="Unsafe SFTP download path"),
        ):
            backend.download_file("/photos/a.JPG", local)
        batch.assert_not_called()

    def test_upload_rejects_surrogateescape_paths(self, tmp_path: Path) -> None:
        """本地/远端代理项路径在上传前拒绝并返回错误信息"""
        backend = _backend(tmp_path)
        local = tmp_path / "src.JPG"
        local.write_bytes(b"data")
        bad_local = tmp_path / "src\udcff.JPG"
        bad_remote = "/photos/bad\udcff.JPG"

        with patch("nas_photosync.target.sftp.subprocess.run") as run:
            ok_many, error_many = backend.upload_many([(local, bad_remote)], 10)
            ok_local, error_local = backend.upload_many([(bad_local, "/photos/a")], 10)
            ok_one, error_one = backend.upload_one_sftp(local, bad_remote, 10)
        assert ok_many is False and error_many
        assert ok_local is False and error_local
        assert ok_one is False and error_one
        run.assert_not_called()


class TestSftpBatchSafety:
    """SFTP 批处理命令构造与执行边界测试"""

    def test_run_sftp_batch_rejects_empty_and_control_commands(
        self, tmp_path: Path
    ) -> None:
        """直接传入空命令或含换行/NUL/ESC 的命令时拒绝执行"""
        backend = _backend(tmp_path)
        with patch("nas_photosync.target.sftp.subprocess.run") as run:
            for commands in (
                [""],
                ['put "/a" "/b"\nrm /etc/passwd'],
                ['put "/a" "/b"\rput "/c" "/d"'],
                ['put "/a" "/b"\x00'],
                ['put "/a" "/b"\x1b'],
            ):
                with pytest.raises(SftpPathError):
                    backend.run_sftp_batch(commands, 10)
        run.assert_not_called()

    def test_run_sftp_batch_rejects_surrogate_command(self, tmp_path: Path) -> None:
        """命令含代理项时抛 SftpPathError，不会在写 UTF-8 批处理文件时崩溃"""
        backend = _backend(tmp_path)
        command = 'put "/tmp/bad\udcff.JPG" "/photos/a.JPG"'
        with (
            patch("nas_photosync.target.sftp.subprocess.run") as run,
            pytest.raises(SftpPathError),
        ):
            backend.run_sftp_batch([command], 10)
        run.assert_not_called()

    def test_valid_batch_contains_single_command_and_removes_temp_file(
        self, tmp_path: Path
    ) -> None:
        """合法命令写入临时批处理文件，内容精确且文件执行后清理"""
        backend = _backend(tmp_path)
        captured: list[tuple[Path, str]] = []

        def fake_run(cmd, **kwargs):
            """读取批处理文件内容并模拟成功执行"""
            batch_path = Path(cmd[cmd.index("-b") + 1])
            captured.append((batch_path, batch_path.read_text(encoding="utf-8")))
            return _completed_bytes()

        with patch("nas_photosync.target.sftp.subprocess.run", side_effect=fake_run):
            result = backend.run_sftp_batch(
                ['put "/tmp/a b.JPG" "/photos/a b.JPG"'], 15
            )

        assert result.returncode == 0
        assert len(captured) == 1
        batch_path, content = captured[0]
        assert content == 'put "/tmp/a b.JPG" "/photos/a b.JPG"'
        assert content.count("\n") == 0
        assert not batch_path.exists()

    def test_batch_file_uses_lf_newlines(self, tmp_path: Path) -> None:
        """批处理临时文件使用 LF 行尾，Windows 下不写 CRLF"""
        backend = _backend(tmp_path)
        captured: list[bytes] = []

        def fake_run(cmd, **kwargs):
            """捕获批处理文件原始字节并模拟成功"""
            batch_path = Path(cmd[cmd.index("-b") + 1])
            captured.append(batch_path.read_bytes())
            return _completed_bytes()

        commands = ['put "/tmp/a" "/photos/a"', 'put "/tmp/b" "/photos/b"']
        with patch("nas_photosync.target.sftp.subprocess.run", side_effect=fake_run):
            result = backend.run_sftp_batch(commands, 15)

        assert result.returncode == 0
        assert captured == [b'put "/tmp/a" "/photos/a"\nput "/tmp/b" "/photos/b"']
        assert b"\r\n" not in captured[0]

    def test_upload_many_single_line_per_item_with_apostrophe(
        self, tmp_path: Path
    ) -> None:
        """含空格与单引号的合法文件名安全引用，批处理行数等于文件数"""
        backend = _backend(tmp_path)
        first = tmp_path / "SD Card" / "it's 01.JPG"
        second = tmp_path / "photo 02.JPG"
        first.parent.mkdir()
        first.write_bytes(b"a")
        second.write_bytes(b"b")
        batches: list[str] = []

        def fake_run(cmd, **kwargs):
            """记录批处理文件内容"""
            batch_path = Path(cmd[cmd.index("-b") + 1])
            batches.append(batch_path.read_text(encoding="utf-8"))
            return _completed_bytes()

        with patch("nas_photosync.target.sftp.subprocess.run", side_effect=fake_run):
            ok, error = backend.upload_many(
                [
                    (first, "/photos/2026/it's 01.JPG"),
                    (second, "/photos/photo 02.JPG"),
                ],
                30,
            )

        assert (ok, error) == (True, None)
        assert len(batches) == 1
        lines = batches[0].split("\n")
        assert len(lines) == 2
        assert lines[0] == (f'put "{first.as_posix()}" "/photos/2026/it\'s 01.JPG"')
        assert lines[1] == f'put "{second.as_posix()}" "/photos/photo 02.JPG"'

    def test_download_file_with_apostrophe_uses_single_get_command(
        self, tmp_path: Path
    ) -> None:
        """含单引号的远端路径被双引号安全引用为单条 get 命令"""
        backend = _backend(tmp_path)
        destination = tmp_path / "out" / "it's.JPG"
        captured: list[str] = []

        def fake_run(cmd, **kwargs):
            """读取批处理文件并模拟下载成功"""
            batch_path = Path(cmd[cmd.index("-b") + 1])
            captured.append(batch_path.read_text(encoding="utf-8"))
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(b"data")
            return _completed_bytes()

        with patch("nas_photosync.target.sftp.subprocess.run", side_effect=fake_run):
            assert backend.download_file("/photos/it's.JPG", destination) == 4

        assert captured == [f'get "/photos/it\'s.JPG" "{destination.as_posix()}"']

    def test_upload_uses_sftp_instead_of_scp_on_posix(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """POSIX 也统一使用 sftp put，不再调用 scp"""
        monkeypatch.setattr(sftp_module, "IS_WINDOWS", False)
        backend = _backend(tmp_path)
        local = tmp_path / "a.JPG"
        local.write_bytes(b"data")
        calls: list[list[str]] = []
        batches: list[str] = []

        def fake_run(cmd, **kwargs):
            """记录命令并读取批处理内容"""
            calls.append([str(part) for part in cmd])
            batch_path = Path(cmd[cmd.index("-b") + 1])
            batches.append(batch_path.read_text(encoding="utf-8"))
            return _completed_bytes()

        with patch("nas_photosync.target.sftp.subprocess.run", side_effect=fake_run):
            ok, error = backend.upload(local, "/photos/a.JPG", 10)

        assert (ok, error) == (True, None)
        assert len(calls) == 1
        assert calls[0][0] == "sftp"
        assert all(call[0] != "scp" for call in calls)
        assert batches == [f'put "{local.as_posix()}" "/photos/a.JPG"']


class TestSftpSourceSecurity:
    """SFTP 上传源符号链接与传输期变化检测"""

    @pytest.mark.skipif(os.name != "posix", reason="POSIX symlink semantics")
    def test_upload_rejects_symlink_source(self, tmp_path: Path) -> None:
        """local 源路径是符号链接时不启动 sftp 且不读目标"""
        backend = _backend(tmp_path)
        real = tmp_path / "real.JPG"
        real.write_bytes(b"data")
        link = tmp_path / "link.JPG"
        link.symlink_to(real)
        with patch("nas_photosync.target.sftp.subprocess.run") as run:
            ok, error = backend.upload(link, "/photos/a.JPG", 10)
        assert ok is False
        assert error is not None
        run.assert_not_called()
        assert real.read_bytes() == b"data"

    def test_upload_detects_source_changed_after_transfer(self, tmp_path: Path) -> None:
        """传输后源文件被改写时返回失败"""
        backend = _backend(tmp_path)
        local = tmp_path / "a.JPG"
        local.write_bytes(b"data")

        def fake_run(cmd, **kwargs):
            local.write_bytes(b"changed")
            return _completed_bytes()

        with patch("nas_photosync.target.sftp.subprocess.run", side_effect=fake_run):
            ok, error = backend.upload_one_sftp(local, "/photos/a.JPG", 10)
        assert ok is False
        assert "changed during upload" in (error or "")

    def test_upload_many_detects_source_changed_after_transfer(
        self, tmp_path: Path
    ) -> None:
        """批量传输后任一源文件变化都返回失败"""
        backend = _backend(tmp_path)
        first = tmp_path / "a.JPG"
        second = tmp_path / "b.JPG"
        first.write_bytes(b"a")
        second.write_bytes(b"b")

        def fake_run(cmd, **kwargs):
            second.write_bytes(b"changed")
            return _completed_bytes()

        with patch("nas_photosync.target.sftp.subprocess.run", side_effect=fake_run):
            ok, error = backend.upload_many(
                [(first, "/photos/a.JPG"), (second, "/photos/b.JPG")], 10
            )
        assert ok is False
        assert "changed during upload" in (error or "")


def test_upload_detects_source_removed_after_transfer(tmp_path: Path) -> None:
    """传输后源文件消失或变为符号链接时无痕返回失败"""
    backend = _backend(tmp_path)
    local = tmp_path / "a.JPG"
    local.write_bytes(b"data")

    def fake_run(cmd, **kwargs):
        local.unlink()
        return _completed_bytes()

    with patch("nas_photosync.target.sftp.subprocess.run", side_effect=fake_run):
        ok, error = backend.upload_one_sftp(local, "/photos/a.JPG", 10)
    assert ok is False
    assert "changed during upload" in (error or "")


class _ChunkedStream:
    """按固定块大小返回数据的伪管道流"""

    def __init__(
        self,
        data: bytes,
        *,
        chunk_size: int = 65536,
        block_event: object | None = None,
    ) -> None:
        """保存数据、块大小与可选超时阻塞事件"""
        self._data = data
        self._pos = 0
        self._chunk_size = chunk_size
        self._block_event = block_event
        self.closed = False

    def read(self, size: int) -> bytes:
        """模拟管道读取，可阻塞等待进程被终止"""
        if self._block_event is not None:
            self._block_event.wait(2)
            return b""
        take = min(size, self._chunk_size, len(self._data) - self._pos)
        if take <= 0:
            return b""
        chunk = self._data[self._pos : self._pos + take]
        self._pos += take
        return chunk

    def close(self) -> None:
        """标记流已关闭"""
        self.closed = True


class _FakeProcess:
    """可注入 stdout/stderr 与终止行为的伪 Popen 进程"""

    def __init__(
        self,
        *,
        stdout: bytes = b"",
        stderr: bytes = b"",
        returncode: int | None = 0,
        stdout_chunk_size: int = 65536,
        block_event: object | None = None,
    ) -> None:
        """构造伪进程及管道"""
        import threading

        event = block_event or threading.Event()
        self.returncode = returncode
        self._event = event
        self.stdout = _ChunkedStream(
            stdout,
            chunk_size=stdout_chunk_size,
            block_event=block_event,
        )
        self.stderr = _ChunkedStream(stderr)
        self.killed = False
        self._blocking = block_event is not None

    def wait(self) -> int:
        """返回退出码"""
        return int(self.returncode or 0)

    def poll(self) -> int | None:
        """返回当前退出状态；阻塞场景返回 None 直到被终止"""
        if self._blocking and not self.killed:
            return None
        return self.returncode

    def kill(self) -> None:
        """标记已终止并解除阻塞读取"""
        self.killed = True
        self.returncode = -9
        if self._event is not None:
            self._event.set()


class TestSftpDownloadSizeLimit:
    """SFTP 下载与文本读取有界流式传输"""

    def test_streaming_download_success(self, tmp_path: Path) -> None:
        """提供 max_bytes 时流式 ssh cat 写入本地文件"""
        import nas_photosync.target.sftp as sftp_module

        backend = _backend(tmp_path)
        destination = tmp_path / "out" / "a.JPG"
        process = _FakeProcess(stdout=b"data")
        with patch.object(
            sftp_module.subprocess, "Popen", return_value=process
        ) as popen:
            assert (
                backend.download_file("/photos/a.JPG", destination, max_bytes=100) == 4
            )
        argv = popen.call_args.args[0]
        assert argv[-1] == "cat -- /photos/a.JPG"
        assert destination.read_bytes() == b"data"

    def test_download_aborts_oversized_before_full_disk_write(
        self, tmp_path: Path
    ) -> None:
        """超过 max_bytes 时立即终止子进程、删除部分文件并安全失败"""
        import nas_photosync.target.sftp as sftp_module

        backend = _backend(tmp_path)
        destination = tmp_path / "out" / "big.JPG"
        process = _FakeProcess(stdout=b"0123456789", stdout_chunk_size=3)
        with patch.object(sftp_module.subprocess, "Popen", return_value=process):
            with pytest.raises(TargetUnavailableError, match="exceeded size limit"):
                backend.download_file("/photos/big.JPG", destination, max_bytes=4)
        assert process.killed is True
        assert not destination.exists()

    def test_streaming_download_error_and_timeout_paths(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """非零退出、Popen 失败与超时均映射为 TargetUnavailableError 并清理"""
        import nas_photosync.target.sftp as sftp_module

        backend = _backend(tmp_path)
        destination = tmp_path / "out" / "a.JPG"

        denied = _FakeProcess(stderr=b"denied\n", returncode=1)
        with patch.object(sftp_module.subprocess, "Popen", return_value=denied):
            with pytest.raises(TargetUnavailableError, match="denied"):
                backend.download_file("/photos/a.JPG", destination, max_bytes=100)
        assert not destination.exists()

        with patch.object(
            sftp_module.subprocess, "Popen", side_effect=OSError("no ssh")
        ):
            with pytest.raises(TargetUnavailableError, match="failed"):
                backend.download_file("/photos/a.JPG", destination, max_bytes=100)

        monkeypatch.setattr(sftp_module, "REMOTE_DOWNLOAD_TIMEOUT_SECONDS", 0.02)
        timeout_process = _FakeProcess(block_event=__import__("threading").Event())
        with patch.object(
            sftp_module.subprocess, "Popen", return_value=timeout_process
        ):
            with pytest.raises(TargetUnavailableError, match="timed out"):
                backend.download_file("/photos/a.JPG", destination, max_bytes=100)
        assert timeout_process.killed is True
        assert not destination.exists()

    def test_download_cleanup_failure_is_ignored(self, tmp_path: Path) -> None:
        """超限后删除部分文件失败时仍抛出大小上限错误"""
        import nas_photosync.target.sftp as sftp_module

        backend = _backend(tmp_path)
        destination = tmp_path / "out" / "big.JPG"
        process = _FakeProcess(stdout=b"0123456789", stdout_chunk_size=3)
        real_unlink = Path.unlink

        def fail_unlink(self: Path, missing_ok: bool = False) -> None:
            """仅让目标部分文件删除失败"""
            if self == destination:
                raise OSError("locked")
            real_unlink(self, missing_ok=missing_ok)

        with (
            patch.object(sftp_module.subprocess, "Popen", return_value=process),
            patch.object(Path, "unlink", fail_unlink),
        ):
            with pytest.raises(TargetUnavailableError, match="exceeded size limit"):
                backend.download_file("/photos/big.JPG", destination, max_bytes=4)
        assert destination.exists()

    def test_read_text_streaming_limits_and_errors(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog
    ) -> None:
        """read_text 使用有界流式读取，覆盖超限、超时、非零与启动失败"""
        import logging

        import nas_photosync.target.sftp as sftp_module

        backend = _backend(tmp_path)

        ok_process = _FakeProcess(stdout=b"content")
        with patch.object(
            sftp_module.subprocess, "Popen", return_value=ok_process
        ) as popen:
            assert backend.read_text("/ledger/a.jsonl") == "content"
        assert popen.call_args.args[0][-1] == "cat -- /ledger/a.jsonl"

        monkeypatch.setattr(sftp_module, "MAX_TEXT_RESPONSE_BYTES", 4)
        over_process = _FakeProcess(stdout=b"0123456789", stdout_chunk_size=3)
        with patch.object(sftp_module.subprocess, "Popen", return_value=over_process):
            with caplog.at_level(logging.ERROR):
                with pytest.raises(TargetUnavailableError, match="size limit"):
                    backend.read_text("/ledger/a.jsonl")
        assert over_process.killed is True
        assert "exceeds size limit" in caplog.text

        monkeypatch.setattr(sftp_module, "MAX_TEXT_RESPONSE_BYTES", 1024)
        with patch.object(
            sftp_module.subprocess, "Popen", side_effect=OSError("no ssh")
        ):
            with pytest.raises(TargetUnavailableError, match="read failed"):
                backend.read_text("/ledger/a.jsonl")

        denied = _FakeProcess(stderr=b"denied\n", returncode=1)
        with patch.object(sftp_module.subprocess, "Popen", return_value=denied):
            with pytest.raises(RuntimeError, match="denied"):
                backend.read_text("/ledger/a.jsonl")

        monkeypatch.setattr(sftp_module, "REMOTE_QUERY_TIMEOUT_SECONDS", 0.02)
        timeout_process = _FakeProcess(block_event=__import__("threading").Event())
        with patch.object(
            sftp_module.subprocess, "Popen", return_value=timeout_process
        ):
            with pytest.raises(TargetUnavailableError, match="timed out"):
                backend.read_text("/ledger/a.jsonl")

    def test_stderr_capture_is_bounded(self) -> None:
        """stderr 排空线程只保留有限字节且不阻塞"""
        import io

        import nas_photosync.target.sftp as sftp_module

        chunks: list[bytes] = []
        sftp_module._read_stderr_bounded(io.BytesIO(b"0123456789"), chunks, max_bytes=4)
        assert chunks == [b"0123"]

        class BrokenStream:
            """读取抛异常的 stderr 流"""

            def read(self, _size: int) -> bytes:
                """模拟管道错误"""
                raise OSError("broken")

        sftp_module._read_stderr_bounded(BrokenStream(), chunks, max_bytes=4)
        assert chunks == [b"0123"]
        sftp_module._read_stderr_bounded(None, chunks, max_bytes=4)
        assert chunks == [b"0123"]


def test_streaming_download_post_transfer_size_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """流式传输后仍按本地文件实际大小做兜底校验"""
    import nas_photosync.target.sftp as sftp_module

    backend = _backend(tmp_path)
    destination = tmp_path / "out" / "fallback.JPG"

    def fake_bounded(argv, *, timeout, max_bytes, sink=None):
        """模拟传输未报告超限但落盘内容超过上限"""
        del argv, timeout, max_bytes
        assert sink is not None
        sink.write(b"0123456789")
        return (0, b"", b"", 1, False, False)

    monkeypatch.setattr(sftp_module, "_run_process_bounded", fake_bounded)
    with pytest.raises(TargetUnavailableError, match="exceeded size limit"):
        backend.download_file("/photos/a.JPG", destination, max_bytes=4)
    assert not destination.exists()


def test_sftp_read_text_uses_smaller_sidecar_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog
) -> None:
    """SFTP `.sha256` 边车读取使用更小的 4 KiB 上限"""
    import logging

    import nas_photosync.target.sftp as sftp_module

    backend = _backend(tmp_path)
    monkeypatch.setattr(sftp_module, "MAX_TEXT_RESPONSE_BYTES", 1024)
    monkeypatch.setattr(sftp_module, "MAX_SIDECAR_RESPONSE_BYTES", 4)
    process = _FakeProcess(stdout=b"0123456789", stdout_chunk_size=3)
    with patch.object(sftp_module.subprocess, "Popen", return_value=process):
        with caplog.at_level(logging.ERROR):
            with pytest.raises(TargetUnavailableError, match="size limit"):
                backend.read_text("/ledger/seg.jsonl.sha256")
    assert process.killed is True
    assert "exceeds size limit" in caplog.text


def test_bounded_process_helper_defensive_branches(tmp_path: Path) -> None:
    """终止/关闭失败、空 stdout 与 sink 写入异常均不会泄漏进程或掩盖错误"""
    import io

    import nas_photosync.target.sftp as sftp_module

    class KillFails:
        """kill 抛 OSError 的进程"""

        def kill(self) -> None:
            """模拟进程已退出"""
            raise OSError("gone")

    sftp_module._terminate_process(KillFails())

    class CloseFails:
        """close 抛 OSError 的流"""

        def close(self) -> None:
            """模拟关闭失败"""
            raise OSError("closed")

    sftp_module._close_stream(CloseFails())
    sftp_module._close_stream(object())

    class NoStdoutProcess:
        """stdout 为 None 的极简进程"""

        stdout = None
        stderr = io.BytesIO(b"")

        def wait(self) -> int:
            """立即成功退出"""
            return 0

    monkeypatch = pytest.MonkeyPatch()
    try:
        monkeypatch.setattr(
            sftp_module.subprocess,
            "Popen",
            lambda *_args, **_kwargs: NoStdoutProcess(),
        )
        assert sftp_module._run_process_bounded(["fake"], timeout=1, max_bytes=4)[
            3:
        ] == (0, False, False)
    finally:
        monkeypatch.undo()

    class SinkFails:
        """写入抛 OSError 的 sink"""

        def write(self, _data: bytes) -> None:
            """模拟本地写盘失败"""
            raise OSError("disk full")

    process = _FakeProcess(stdout=b"data")
    with patch.object(sftp_module.subprocess, "Popen", return_value=process):
        with pytest.raises(OSError, match="disk full"):
            sftp_module._run_process_bounded(
                ["fake"], timeout=1, max_bytes=10, sink=SinkFails()
            )
    assert process.killed is True
