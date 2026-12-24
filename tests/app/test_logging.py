"""日志初始化测试"""

from __future__ import annotations

import argparse
import logging
import os
import stat
import sys
from contextlib import contextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path

import pytest

import nas_photosync.app.logging as logging_module
import nas_photosync.cli.commands.config as config_command
from nas_photosync.app.config import Config
from nas_photosync.app.doctor import (
    DOCTOR_OK,
    DOCTOR_WARNING,
    _check_private_path,
    run_doctor,
)
from nas_photosync.app.logging import (
    ExifGpsFilter,
    PrivateRotatingFileHandler,
    SafeFormatter,
    setup_logging,
)


class TestSetupLogging:
    """日志设置测试"""

    def test_setup_logging_creates_log_file(self, tmp_path):
        """测试日志设置创建日志文件"""
        config_path = tmp_path / "config.yaml"
        log_file = tmp_path / "logs" / "test.log"

        config = Config(config_path=str(config_path))
        config._config["logging"]["file"] = str(log_file)
        config._config["logging"]["level"] = "DEBUG"
        config._config["logging"]["max_size_mb"] = 1
        config._config["logging"]["backup_count"] = 1

        setup_logging(config)

        assert log_file.parent.exists()

    def test_empty_log_file_disables_file_handler(self, tmp_path):
        """空字符串表示只写控制台，适合容器"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["logging"]["file"] = ""

        setup_logging(config)

        assert not any(
            isinstance(handler, RotatingFileHandler)
            for handler in logging.getLogger().handlers
        )

    def test_setup_logging_with_different_levels(self, tmp_path):
        """测试不同日志级别"""
        config_path = tmp_path / "config.yaml"
        log_file = tmp_path / "logs" / "test.log"

        config = Config(config_path=str(config_path))
        config._config["logging"]["file"] = str(log_file)
        config._config["logging"]["level"] = "INFO"

        setup_logging(config)
        assert logging.getLogger().level == logging.INFO

        config._config["logging"]["level"] = "WARNING"
        setup_logging(config)
        assert logging.getLogger().level == logging.WARNING

    def test_log_file_uses_lf_newlines(self, tmp_path):
        """日志文件使用 LF 行尾，Windows 下不写入 CRLF"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        log_file = tmp_path / "logs" / "lf.log"
        config._config["logging"]["file"] = str(log_file)
        config._config["logging"]["level"] = "INFO"
        setup_logging(config)

        logging.getLogger("nas_photosync.test.line").info("line")
        for handler in logging.getLogger().handlers:
            handler.flush()

        raw = log_file.read_bytes()
        assert b"\n" in raw
        assert b"\r\n" not in raw

    def test_setup_logging_closes_previous_file_handler(self, tmp_path):
        """重复初始化时关闭旧的日志文件句柄"""
        config_path = tmp_path / "config.yaml"
        log_file = tmp_path / "logs" / "test.log"

        config = Config(config_path=str(config_path))
        config._config["logging"]["file"] = str(log_file)

        setup_logging(config)
        logger = logging.getLogger()
        old_handlers = list(logger.handlers)

        setup_logging(config)

        for handler in old_handlers:
            assert handler not in logger.handlers
            if isinstance(handler, RotatingFileHandler):
                assert handler.stream is None


class TestExifGpsFilter:
    """exifread GPS 与敏感 EXIF 日志过滤测试"""

    @staticmethod
    def _record(
        name: str,
        message: str,
        args: tuple[object, ...] = (),
    ) -> logging.LogRecord:
        """构造一条 DEBUG 级别日志记录"""
        return logging.LogRecord(name, logging.DEBUG, __file__, 1, message, args, None)

    def test_drops_exifread_gps_records(self):
        """exifread 及其子 logger 的 GPS 字段记录被丢弃"""
        log_filter = ExifGpsFilter()
        assert not log_filter.filter(
            self._record("exifread", "GPSLatitude: (0x0002) Ratio=[39, 1, 0]")
        )
        assert not log_filter.filter(
            self._record("exifread.tags", "GPS SubIFD at offset 250352:")
        )

    def test_drops_mixed_case_and_arg_gps_records(self):
        """大小写不敏感并检查参数插值后的 GPS 文本"""
        log_filter = ExifGpsFilter()
        assert not log_filter.filter(self._record("EXIFREAD", "gpslatitude: 39.9042"))
        assert not log_filter.filter(
            self._record("exifread.tags", "%s at %s", ("GpsPosition", "x"))
        )

    def test_drops_sensitive_exif_metadata_records(self):
        """序列号、所有者、作者、版权与唯一标识日志被丢弃"""
        log_filter = ExifGpsFilter()
        for message in (
            "SerialNumber: 1234567",
            "Image OwnerName: Alice",
            "Image Artist: Bob",
            "Image Copyright: ACME",
            "ImageUniqueID: 00112233",
        ):
            assert not log_filter.filter(self._record("exifread", message))

    def test_keeps_non_sensitive_and_other_loggers(self):
        """非敏感 exifread 记录与其他 logger 的文本保留"""
        log_filter = ExifGpsFilter()
        assert log_filter.filter(
            self._record("exifread", "Make: (0x010F) ASCII=NIKON CORPORATION")
        )
        assert log_filter.filter(
            self._record("exifread", "Model: (0x0110) ASCII=NIKON Z50_2")
        )
        assert log_filter.filter(
            self._record("nas_photosync.sync", "GPS coordinates are never logged")
        )

    def test_setup_logging_filters_gps_from_file(self, tmp_path):
        """setup_logging 后 DEBUG 日志文件不含 exifread GPS 记录"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        log_file = tmp_path / "logs" / "gps.log"
        config._config["logging"]["file"] = str(log_file)
        config._config["logging"]["level"] = "DEBUG"
        setup_logging(config)

        logging.getLogger("exifread").debug("GPSLatitude: (0x0002) Ratio=[39, 1, 0]")
        logging.getLogger("exifread").debug("Model: (0x0110) ASCII=NIKON Z50_2")
        for handler in logging.getLogger().handlers:
            handler.flush()

        content = log_file.read_text(encoding="utf-8")
        assert "GPSLatitude" not in content
        assert "NIKON Z50_2" in content


class TestSafeFormatter:
    """日志控制字符转义测试"""

    def test_escapes_message_and_arguments(self):
        """消息与参数中的控制字符转义，正常文本保持可读"""
        formatter = SafeFormatter("%(levelname)s %(message)s")
        record = logging.LogRecord(
            "nas_photosync.test",
            logging.INFO,
            __file__,
            1,
            "path=%s",
            ("evil\x1b[31m\r\nname\t.JPG",),
            None,
        )
        output = formatter.format(record)
        assert output == ("INFO path=evil\\x1b[31m\\r\\nname\\t.JPG")
        assert "\x1b" not in output
        assert "\r" not in output
        assert "\t" not in output

    def test_escapes_exception_and_stack_control_characters(self):
        """异常与堆栈文本中的控制字符转义，不产生伪造日志行"""
        formatter = SafeFormatter("%(levelname)s %(message)s")
        try:
            raise RuntimeError("bad\n\x1b[0m")
        except RuntimeError:
            exc_info = sys.exc_info()
        record = logging.LogRecord(
            "nas_photosync.test",
            logging.ERROR,
            __file__,
            1,
            "failed %s",
            ("a\rb",),
            exc_info,
        )
        record.stack_info = "stack line\n\x1b[0m"

        output = formatter.format(record)
        assert "\x1b" not in output
        assert "\r" not in output
        # 只保留 logging 自身拼接消息/异常/堆栈的结构换行，不保留文本内换行
        assert output.count("\n") == 2
        assert "failed a\\rb" in output
        assert "RuntimeError: bad\\n\\x1b[0m" in output
        assert "stack line\\n\\x1b[0m" in output

    def test_setup_logging_escapes_file_and_console_output(self, tmp_path, capsys):
        """setup_logging 的 handler 输出不含原始控制字符"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        log_file = tmp_path / "logs" / "escape.log"
        config._config["logging"]["file"] = str(log_file)
        config._config["logging"]["level"] = "DEBUG"
        setup_logging(config)

        logger = logging.getLogger("nas_photosync.test.escape")
        logger.warning("dish %s", "evil\n\x1b[31mname")
        try:
            raise ValueError("secret\r\n\x1b[0m")
        except ValueError:
            logger.exception("boom %s", "a\tb")
        for handler in logging.getLogger().handlers:
            handler.flush()

        content = log_file.read_text(encoding="utf-8")
        assert "\x1b" not in content
        assert "\r" not in content
        assert "\t" not in content
        assert "dish evil\\n\\x1b[31mname" in content
        assert "boom a\\tb" in content
        assert "ValueError: secret\\r\\n\\x1b[0m" in content
        stderr = capsys.readouterr().err
        assert "\x1b" not in stderr
        assert "\r" not in stderr
        assert "dish evil\\n\\x1b[31mname" in stderr

    def test_setup_logging_filters_gps_from_file(self, tmp_path):
        """setup_logging 后 DEBUG 日志文件不含 exifread GPS 记录"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        log_file = tmp_path / "logs" / "gps.log"
        config._config["logging"]["file"] = str(log_file)
        config._config["logging"]["level"] = "DEBUG"
        setup_logging(config)

        logging.getLogger("exifread").debug("GPSLatitude: (0x0002) Ratio=[39, 1, 0]")
        logging.getLogger("exifread").debug("Model: (0x0110) ASCII=NIKON Z50_2")
        for handler in logging.getLogger().handlers:
            handler.flush()

        content = log_file.read_text(encoding="utf-8")
        assert "GPSLatitude" not in content
        assert "NIKON Z50_2" in content


class TestConsoleStream:
    """控制台日志流向"""

    def test_console_handler_uses_stderr(self, tmp_path):
        """控制台日志写 stderr，stdout 留给命令输出"""
        config = Config(config_path=str(tmp_path / "config.yaml"))
        config._config["logging"]["file"] = str(tmp_path / "logs" / "test.log")

        setup_logging(config)

        streams = [
            handler.stream
            for handler in logging.getLogger().handlers
            if isinstance(handler, logging.StreamHandler)
            and not isinstance(handler, RotatingFileHandler)
        ]
        assert streams == [sys.stderr]


posix_only = pytest.mark.skipif(
    os.name != "posix",
    reason="POSIX permission and symlink semantics are required",
)


@contextmanager
def _umask(value: int):
    """临时设置进程 umask 并在退出时恢复"""
    previous = os.umask(value)
    try:
        yield
    finally:
        os.umask(previous)


def _init_args(path: Path, *, force: bool) -> argparse.Namespace:
    """构造 config init 参数"""
    return argparse.Namespace(
        config=str(path),
        profile=config_command.PROFILE_CLIENT_SFTP,
        force=force,
        lang="en",
    )


@posix_only
@pytest.mark.parametrize("mask", [0o022, 0o002])
def test_config_save_sets_private_permissions(tmp_path: Path, mask: int) -> None:
    """配置目录 0700、配置文件 0600，且不受宽松 umask 影响"""
    path = tmp_path / f"cfg-{mask:o}" / "config.yaml"
    with _umask(mask):
        config = Config(str(path))
        config._config["destination"]["sftp"]["host"] = "nas.example"
        config.save()

    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


@posix_only
def test_config_save_replaces_symlink_without_touching_target(
    tmp_path: Path,
) -> None:
    """配置路径是符号链接时只替换链接本身，不写穿目标文件"""
    outside = tmp_path / "outside.yaml"
    outside.write_text("config_version: 2\n", encoding="utf-8")
    link = tmp_path / "config.yaml"
    link.symlink_to(outside)

    config = Config(str(link))
    config._config["destination"]["sftp"]["host"] = "new.example"
    config.save()

    assert outside.read_text(encoding="utf-8") == "config_version: 2\n"
    assert not link.is_symlink()
    assert "new.example" in link.read_text(encoding="utf-8")
    assert stat.S_IMODE(link.stat().st_mode) == 0o600


@posix_only
def test_config_relative_path_does_not_tighten_cwd(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    """相对配置路径的父目录 '.' 不被收紧，文件仍原子写入 0600"""
    workdir = tmp_path / "cwd"
    workdir.mkdir(mode=0o755)
    os.chmod(workdir, 0o755)
    monkeypatch.chdir(workdir)

    config = Config("config.yaml")
    config.save()

    assert (workdir / "config.yaml").exists()
    assert stat.S_IMODE((workdir / "config.yaml").stat().st_mode) == 0o600
    if os.name == "posix":
        assert stat.S_IMODE(workdir.stat().st_mode) == 0o755


@posix_only
def test_config_init_force_save_failure_preserves_original(
    tmp_path: Path, monkeypatch
) -> None:
    """--force 保存失败时原配置保持不变且不留下临时文件"""
    path = tmp_path / "config.yaml"
    original = "config_version: 2\nsource:\n  mount_point: /original\n"
    path.write_text(original, encoding="utf-8")

    def fail_replace(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr("os.replace", fail_replace)
    with pytest.raises(OSError, match="disk full"):
        config_command.cmd_config_init(_init_args(path, force=True))

    assert path.read_text(encoding="utf-8") == original
    assert [p.name for p in tmp_path.iterdir() if p.name != "config.yaml"] == []


@posix_only
def test_config_init_force_success_is_private_and_atomic(tmp_path: Path) -> None:
    """--force 成功覆盖后配置为 0600，父目录为 0700"""
    path = tmp_path / "nested" / "config.yaml"
    with _umask(0o022):
        assert config_command.cmd_config_init(_init_args(path, force=True)) == 0
    assert "source" in path.read_text(encoding="utf-8")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700


@posix_only
def test_config_migrate_backup_is_private(tmp_path: Path) -> None:
    """迁移备份同样为 0600 原子写入"""
    path = tmp_path / "config.yaml"
    path.write_text("nas:\n  host: legacy.host\n", encoding="utf-8")
    args = argparse.Namespace(config=str(path), dry_run=False, lang="en")

    assert config_command.cmd_config_migrate(args) == 0
    backup = tmp_path / "config.yaml.bak"
    assert backup.exists()
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    assert "legacy.host" in backup.read_text(encoding="utf-8")


@posix_only
@pytest.mark.parametrize("mask", [0o022, 0o002])
def test_logging_creates_private_dir_and_file(tmp_path: Path, mask: int) -> None:
    """日志目录 0700、日志文件 0600，且已有宽松文件会被收紧"""
    config = Config(str(tmp_path / "cfg" / "config.yaml"))
    log_file = tmp_path / f"logs-{mask:o}" / "nasphotosync.log"
    config._config["logging"]["file"] = str(log_file)
    config._config["logging"]["level"] = "INFO"

    with _umask(mask):
        setup_logging(config)
        logging.getLogger("nas_photosync.test").info("hello")
        for handler in logging.getLogger().handlers:
            handler.flush()

    assert stat.S_IMODE(log_file.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(log_file.stat().st_mode) == 0o600
    assert "hello" in log_file.read_text(encoding="utf-8")


@posix_only
def test_logging_tightens_existing_file_and_rejects_symlink(
    tmp_path: Path,
) -> None:
    """已有日志文件收紧到 0600；预置符号链接日志被拒绝且不写穿目标"""
    config = Config(str(tmp_path / "cfg" / "config.yaml"))
    log_file = tmp_path / "logs" / "test.log"
    log_file.parent.mkdir(mode=0o755)
    log_file.write_text("old\n", encoding="utf-8")
    os.chmod(log_file, 0o644)
    config._config["logging"]["file"] = str(log_file)
    setup_logging(config)
    assert stat.S_IMODE(log_file.stat().st_mode) == 0o600

    outside = tmp_path / "outside.log"
    outside.write_text("keep\n", encoding="utf-8")
    link = tmp_path / "logs" / "link.log"
    link.symlink_to(outside)
    config._config["logging"]["file"] = str(link)
    with pytest.raises(OSError):
        setup_logging(config)
    assert outside.read_text(encoding="utf-8") == "keep\n"


def test_logging_handler_fdopen_error_closes_fd(tmp_path: Path, monkeypatch) -> None:
    """fdopen 失败时关闭已打开日志 fd 并向上抛出异常"""
    log_file = tmp_path / "logs" / "test.log"
    log_file.parent.mkdir()
    real_fdopen = os.fdopen

    def fail_fdopen(fd: int, *args, **kwargs):
        raise OSError("fdopen failed")

    monkeypatch.setattr(logging_module.os, "fdopen", fail_fdopen)
    with pytest.raises(OSError, match="fdopen failed"):
        PrivateRotatingFileHandler(log_file, maxBytes=1000, backupCount=1)

    # 恢复后仍可正常打开
    monkeypatch.setattr(logging_module.os, "fdopen", real_fdopen)
    handler = PrivateRotatingFileHandler(log_file, maxBytes=1000, backupCount=1)
    handler.close()


@posix_only
def test_doctor_reports_private_permission_problems(tmp_path: Path) -> None:
    """doctor 对配置/状态/缓存目录的过宽权限与属主不匹配给出告警"""
    config_path = tmp_path / "config" / "config.yaml"
    config = Config(str(config_path))
    photos = tmp_path / "photos"
    ledger = tmp_path / "ledger"
    state = tmp_path / "state"
    cache = tmp_path / "cache"
    for directory in (photos, ledger, state, cache):
        directory.mkdir(mode=0o755)
        os.chmod(directory, 0o755)
    os.chmod(config_path.parent, 0o755)
    os.chmod(config_path, 0o644)
    config._config["destination"].update(
        {
            "backend": "local",
            "local": {
                "photos_dir": str(photos),
                "ledger_dir": str(ledger),
            },
        }
    )
    config._config["state"]["dir"] = str(state)
    config._config["cache"]["dir"] = str(cache)
    config._config["source"]["scan_roots"] = [str(tmp_path)]
    db_file = state / "cache.db"
    manifest_file = state / "manifest.db"
    db_file.write_bytes(b"")
    manifest_file.write_bytes(b"")
    os.chmod(db_file, 0o644)
    os.chmod(manifest_file, 0o644)

    report = run_doctor(config, online=False)
    checks = {item["name"]: item for item in report["checks"]}
    assert checks["config_permissions"]["status"] == DOCTOR_WARNING
    assert "broader than 0600" in checks["config_permissions"]["detail"]
    assert checks["config_dir_permissions"]["status"] == DOCTOR_WARNING
    assert checks["state_dir_permissions"]["status"] == DOCTOR_WARNING
    assert checks["cache_dir_permissions"]["status"] == DOCTOR_WARNING
    assert checks["database_permissions"]["status"] == DOCTOR_WARNING
    assert checks["manifest_permissions"]["status"] == DOCTOR_WARNING
    assert report["status"] == DOCTOR_WARNING

    os.chmod(config_path, 0o600)
    os.chmod(config_path.parent, 0o700)
    for directory in (state, cache):
        os.chmod(directory, 0o700)
    os.chmod(db_file, 0o600)
    os.chmod(manifest_file, 0o600)
    report = run_doctor(config, online=False)
    checks = {item["name"]: item for item in report["checks"]}
    assert checks["config_permissions"]["status"] == DOCTOR_OK
    assert checks["config_dir_permissions"]["status"] == DOCTOR_OK
    assert checks["state_dir_permissions"]["status"] == DOCTOR_OK
    assert checks["cache_dir_permissions"]["status"] == DOCTOR_OK
    assert checks["database_permissions"]["status"] == DOCTOR_OK
    assert checks["manifest_permissions"]["status"] == DOCTOR_OK


@posix_only
def test_doctor_permission_check_branches(tmp_path: Path, monkeypatch) -> None:
    """覆盖缺失路径、符号链接、类型错误、属主不匹配与 lstat 失败"""
    missing = tmp_path / "missing"
    assert _check_private_path(missing, "missing", directory=True).status == DOCTOR_OK

    target_file = tmp_path / "file"
    target_file.write_text("x", encoding="utf-8")
    assert (
        _check_private_path(target_file, "as_dir", directory=True).status
        == DOCTOR_WARNING
    )
    link = tmp_path / "link"
    link.symlink_to(target_file)
    assert _check_private_path(link, "link", directory=False).status == DOCTOR_WARNING

    monkeypatch.setattr(os, "geteuid", lambda: os.getuid() + 1)
    result = _check_private_path(target_file, "owner", directory=False)
    assert result.status == DOCTOR_WARNING
    assert "owner uid" in result.detail
    monkeypatch.undo()

    directory = tmp_path / "dir"
    directory.mkdir()
    assert (
        _check_private_path(directory, "not_file", directory=False).status
        == DOCTOR_WARNING
    )

    real_lstat = Path.lstat

    def fail_lstat(self: Path):
        if self == target_file:
            raise OSError("lstat failed")
        return real_lstat(self)

    monkeypatch.setattr(Path, "lstat", fail_lstat)
    result = _check_private_path(target_file, "broken", directory=False)
    assert result.status == "error"
    assert "lstat failed" in result.detail
    monkeypatch.undo()

    monkeypatch.setattr("nas_photosync.app.doctor.os.name", "nt")
    assert _check_private_path(target_file, "win", directory=False).status == DOCTOR_OK


@posix_only
def test_logging_under_state_dir_tightens_state_root(tmp_path: Path) -> None:
    """日志位于状态目录下时同时收紧状态根目录为 0700"""
    config = Config(str(tmp_path / "cfg" / "config.yaml"))
    state = tmp_path / "state"
    log_file = state / "logs" / "nasphotosync.log"
    config._config["state"]["dir"] = str(state)
    config._config["logging"]["file"] = str(log_file)

    setup_logging(config)

    assert stat.S_IMODE(state.stat().st_mode) == 0o700
    assert stat.S_IMODE(log_file.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(log_file.stat().st_mode) == 0o600


@posix_only
def test_config_load_tightens_loose_permissions(tmp_path: Path, caplog) -> None:
    """已有 0644 配置加载时告警并收紧到 0600"""
    path = tmp_path / "cfgdir" / "config.yaml"
    path.parent.mkdir(mode=0o700)
    path.write_text("config_version: 2\n", encoding="utf-8")
    os.chmod(path, 0o644)

    with caplog.at_level("WARNING"):
        config = Config(str(path))

    assert config.config_version == 2
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert "Tightened config file permissions" in caplog.text


@posix_only
def test_config_load_handles_readonly_tighten_failure(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    """只读挂载导致无法收紧权限时只告警并继续加载"""
    path = tmp_path / "config.yaml"
    path.write_text("config_version: 2\n", encoding="utf-8")
    os.chmod(path, 0o644)

    def fail_open(*args, **kwargs):
        raise OSError("read-only file system")

    monkeypatch.setattr("nas_photosync.app.config.open_regular_file", fail_open)
    with caplog.at_level("WARNING"):
        config = Config(str(path))

    assert config.config_version == 2
    assert "could not be tightened" in caplog.text
    assert stat.S_IMODE(path.stat().st_mode) == 0o644


@posix_only
def test_doctor_relative_config_skips_cwd_dir_check(
    tmp_path: Path, monkeypatch
) -> None:
    """--config config.yaml 时规范化路径且不把 0755 cwd 误报为配置目录过宽"""
    workdir = tmp_path / "work"
    workdir.mkdir()
    state = tmp_path / "state"
    cache = tmp_path / "cache"
    state.mkdir(mode=0o700)
    cache.mkdir(mode=0o700)
    config = Config(str(tmp_path / "seed" / "config.yaml"))
    config._config["state"]["dir"] = str(state)
    config._config["cache"]["dir"] = str(cache)
    config._config["source"]["scan_roots"] = [str(workdir)]
    config.save()
    config_path = workdir / "config.yaml"
    config_path.write_bytes(config.config_path.read_bytes())
    os.chmod(config_path, 0o600)
    os.chmod(workdir, 0o755)

    monkeypatch.chdir(workdir)
    relative_config = Config("config.yaml")
    report = run_doctor(relative_config, online=False)
    checks = {item["name"]: item for item in report["checks"]}
    assert stat.S_IMODE(workdir.stat().st_mode) == 0o755
    assert checks["config_permissions"]["status"] == DOCTOR_OK
    assert checks["config_dir_permissions"]["status"] == DOCTOR_OK
    assert "not checked" in checks["config_dir_permissions"]["detail"]


@posix_only
def test_logging_rotation_and_delay_preserve_private_mode(tmp_path: Path) -> None:
    """delay=True 延迟创建日志文件；滚动后的日志与新文件均保持 0600"""
    log_file = tmp_path / "logs" / "rotate.log"
    log_file.parent.mkdir()
    handler = PrivateRotatingFileHandler(
        log_file,
        maxBytes=20,
        backupCount=2,
        encoding="utf-8",
        delay=True,
    )
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger = logging.getLogger("nas_photosync.test_rotation")
    logger.handlers = []
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    try:
        assert not log_file.exists()
        for _ in range(5):
            logger.info("x" * 12)
        handler.flush()
    finally:
        logger.removeHandler(handler)
        handler.close()

    assert log_file.exists()
    assert stat.S_IMODE(log_file.stat().st_mode) == 0o600
    backups = list(log_file.parent.glob("rotate.log.*"))
    assert backups
    for backup in backups:
        assert stat.S_IMODE(backup.stat().st_mode) == 0o600
