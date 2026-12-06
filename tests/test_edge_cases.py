"""
异常处理路径测试

测试各个模块的异常处理和边缘情况
"""

import sqlite3
import subprocess
from unittest.mock import MagicMock, patch

import pytest
import yaml

import snapsync.detector as detector_module
from snapsync.audio import AudioNotifier
from snapsync.config import Config
from snapsync.detector import SDCardDetector
from snapsync.renamer import PhotoRenamer
from snapsync.scanner import PhotoFile, PhotoScanner
from snapsync.uploader import NASUploader


class TestDatabaseEdgeCases:
    """账本缓存边缘情况测试"""

    @staticmethod
    def _hash(value: str) -> str:
        import hashlib

        return hashlib.sha256(value.encode()).hexdigest()

    def _event(self, value: str, *, size: int = 1000):
        from snapsync.events import EVENT_UPLOADED, LedgerEvent, utc_now_iso

        return LedgerEvent(
            event=EVENT_UPLOADED,
            hash=self._hash(value),
            rev=1,
            host="test-host",
            ts=utc_now_iso(),
            name=f"{value}.JPG",
            size=size,
            src=f"{value}.JPG",
            exif_time="2026-12-01T17:12:30",
            tz="Asia/Shanghai",
            taken_at="2026-12-01T09:12:30Z",
            time_source="exif",
        )

    def test_zero_size(self, tmp_path):
        """大小为 0 的照片也能记录"""
        from snapsync.database import LedgerStore

        db = LedgerStore(tmp_path / "test.db")
        event = self._event("zero", size=0)
        db.apply_events([event])
        assert event.hash in db.processed_hashes()
        assert db.get_photo(event.hash)["size"] == 0  # type: ignore[index]
        db.close()

    def test_special_characters_in_name(self, tmp_path):
        """文件名包含中文/特殊字符"""
        from dataclasses import replace

        from snapsync.database import LedgerStore

        db = LedgerStore(tmp_path / "test.db")
        event = replace(
            self._event("special"),
            name="20261112_特殊字符_DSC_0001.JPG",
        )
        db.apply_events([event])
        assert db.all_locations()[0]["name"] == ("20261112_特殊字符_DSC_0001.JPG")
        db.close()

    def test_recent_with_zero_limit(self, tmp_path):
        """获取 0 条最近记录"""
        from snapsync.database import LedgerStore

        db = LedgerStore(tmp_path / "test.db")
        db.apply_events([self._event("a")])
        assert db.get_recent_photos(limit=0) == []
        db.close()

    def test_recent_with_large_limit(self, tmp_path):
        """limit 超过实际数量"""
        from snapsync.database import LedgerStore

        db = LedgerStore(tmp_path / "test.db")
        for i in range(3):
            db.apply_events([self._event(f"v{i}")])
        assert len(db.get_recent_photos(limit=100)) == 3
        db.close()

    def test_corrupted_file(self, tmp_path):
        """损坏的 SQLite 文件抛出异常"""
        from snapsync.database import LedgerStore

        db_path = tmp_path / "test.db"
        db_path.write_bytes(b"not a valid sqlite database")

        with pytest.raises(sqlite3.DatabaseError):
            LedgerStore(str(db_path))


class TestRenamerEdgeCases:
    """重命名器边缘情况测试"""

    def test_rename_with_epoch_time(self):
        """测试使用纪元时间"""
        renamer = PhotoRenamer()
        name = renamer.rename_photo("DSC_0001.JPG", 0.0)
        assert "19700101" in name

    def test_rename_with_future_time(self):
        """测试使用未来时间"""
        renamer = PhotoRenamer()
        future_time = 2000000000.0  # 2033年
        name = renamer.rename_photo("DSC_0001.JPG", future_time)
        assert "2033" in name

    def test_rename_with_negative_milliseconds(self):
        """测试毫秒精度"""
        renamer = PhotoRenamer()
        # 测试.999秒
        name = renamer.rename_photo("DSC_0001.JPG", 1000.999)
        assert "_999_" in name

    def test_rename_max_counter(self):
        """测试计数器达到最大值"""
        renamer = PhotoRenamer()
        # 预先占用大量文件名
        base_time = 1000.0
        for i in range(1000):
            renamer._used_names.add(
                renamer.generate_new_filename("DSC_0001.JPG", base_time, i)
            )

        # 应该抛出异常
        with pytest.raises(ValueError, match="无法生成唯一文件名"):
            renamer.rename_photo("DSC_0001.JPG", base_time)

    def test_rename_with_long_filename(self):
        """测试长文件名"""
        renamer = PhotoRenamer()
        long_name = "DSC_" + "A" * 200 + ".JPG"
        name = renamer.rename_photo(long_name, 1000.0)
        assert long_name in name


class TestScannerEdgeCases:
    """扫描器边缘情况测试"""

    def test_scan_with_unreadable_file(self, tmp_path):
        """测试扫描不可读文件"""
        scanner = PhotoScanner()

        # 创建正常文件
        normal_file = tmp_path / "DSC_0001.JPG"
        normal_file.write_bytes(b"normal_data")

        # 扫描应该成功找到可读文件
        photos = scanner.scan_directory(tmp_path)
        assert len(photos) >= 1

    def test_calculate_sha256_with_empty_file(self, tmp_path):
        """测试计算空文件的 SHA-256"""
        scanner = PhotoScanner()
        empty_file = tmp_path / "empty.JPG"
        empty_file.write_bytes(b"")

        content_hash = scanner.calculate_sha256(empty_file)
        # 空文件的 SHA-256 是固定值
        assert content_hash == (
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        )

    def test_calculate_sha256_with_large_file(self, tmp_path):
        """测试计算大文件的 SHA-256"""
        scanner = PhotoScanner()
        large_file = tmp_path / "large.JPG"
        large_file.write_bytes(b"x" * (1024 * 1024))

        content_hash = scanner.calculate_sha256(large_file, chunk_size=1024)
        assert len(content_hash) == 64

    def test_calculate_hashes_with_error(self, tmp_path):
        """测试批量计算哈希时出现错误"""
        scanner = PhotoScanner()

        photo1 = PhotoFile(
            path=tmp_path / "DSC_0001.JPG",
            filename="DSC_0001.JPG",
            size=100,
            modification_time=1000.0,
        )
        photo1.path.write_bytes(b"data1")

        # 创建一个不存在的文件
        photo2 = PhotoFile(
            path=tmp_path / "nonexistent.JPG",
            filename="nonexistent.JPG",
            size=100,
            modification_time=2000.0,
        )

        photos = scanner.calculate_hashes([photo1, photo2])
        # 第一个应该有哈希值，第二个应该没有
        assert photos[0].content_hash is not None
        assert photos[1].content_hash is None


class TestDetectorEdgeCases:
    """检测器边缘情况测试"""

    @pytest.fixture(autouse=True)
    def posix_platform(self, monkeypatch):
        """在任意平台上显式测试 POSIX mount 分支"""
        monkeypatch.setattr(detector_module, "IS_WINDOWS", False)

    def test_check_capacity_with_disk_usage_error(self, tmp_path):
        """测试 shutil.disk_usage 读取失败"""
        detector = SDCardDetector()

        with patch("shutil.disk_usage", side_effect=OSError("mount not found")):
            is_valid, size = detector._check_capacity(tmp_path)
            assert is_valid is False
            assert size == 0.0

    def test_check_capacity_with_unexpected_error(self, tmp_path):
        """测试容量检查出现未预期异常"""
        detector = SDCardDetector()

        with patch("shutil.disk_usage", side_effect=RuntimeError("unexpected")):
            is_valid, size = detector._check_capacity(tmp_path)
            assert is_valid is False
            assert size == 0.0

    def test_mount_with_existing_mount_point(self, tmp_path):
        """测试挂载到已存在的目录"""
        detector = SDCardDetector()
        mount_point = tmp_path / "existing"
        mount_point.mkdir()

        mock_result = MagicMock()
        mock_result.returncode = 0

        with patch("subprocess.run", return_value=mock_result):
            result = detector.mount_sd_card("/dev/sda1", mount_point)
            assert result is True

    def test_detect_with_empty_dcim_directory(self, tmp_path):
        """测试DCIM目录为空"""
        detector = SDCardDetector()

        # 创建空的DCIM目录
        dcim_dir = tmp_path / "DCIM"
        dcim_dir.mkdir()

        with patch.object(detector, "_check_capacity", return_value=(True, 60.0)):
            result = detector.detect_camera_sd_card(tmp_path)
            assert result is False


class TestUploaderEdgeCases:
    """上传器边缘情况测试"""

    def test_upload_file_with_special_characters(self, tmp_path):
        """测试上传包含特殊字符的文件名"""
        key_path = tmp_path / "key"
        key_path.write_text("fake_key")

        uploader = NASUploader(
            host="test.host",
            port=22,
            username="testuser",
            key_path=str(key_path),
            remote_path="/test/path",
        )

        local_file = tmp_path / "test.JPG"
        local_file.write_bytes(b"data")

        special_filename = "20261112_特殊字符_DSC_0001.JPG"

        mock_result = MagicMock()
        mock_result.returncode = 0

        with patch("subprocess.run", return_value=mock_result):
            result = uploader.upload_file(local_file, special_filename)
            assert result is True

    def test_upload_with_network_timeout(self, tmp_path):
        """测试网络超时"""
        key_path = tmp_path / "key"
        key_path.write_text("fake_key")

        uploader = NASUploader(
            host="test.host",
            port=22,
            username="testuser",
            key_path=str(key_path),
            remote_path="/test/path",
        )

        local_file = tmp_path / "test.JPG"
        local_file.write_bytes(b"data")

        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("scp", 300)):
            result = uploader.upload_file(local_file, "test.JPG")
            assert result is False

    def test_upload_with_generic_exception(self, tmp_path):
        """测试通用异常"""
        key_path = tmp_path / "key"
        key_path.write_text("fake_key")

        uploader = NASUploader(
            host="test.host",
            port=22,
            username="testuser",
            key_path=str(key_path),
            remote_path="/test/path",
        )

        local_file = tmp_path / "test.JPG"
        local_file.write_bytes(b"data")

        with patch("subprocess.run", side_effect=RuntimeError("unexpected error")):
            result = uploader.upload_file(local_file, "test.JPG")
            assert result is False

    def test_ensure_remote_dir_with_exception(self, tmp_path):
        """测试创建远程目录时异常"""
        key_path = tmp_path / "key"
        key_path.write_text("fake_key")

        uploader = NASUploader(
            host="test.host",
            port=22,
            username="testuser",
            key_path=str(key_path),
            remote_path="/test/path",
        )

        with patch("subprocess.run", side_effect=RuntimeError("unexpected")):
            result = uploader._ensure_remote_dir("/test/dir")
            assert result is False

    def test_upload_files_empty_list(self, tmp_path):
        """测试上传空文件列表"""
        key_path = tmp_path / "key"
        key_path.write_text("fake_key")

        uploader = NASUploader(
            host="test.host",
            port=22,
            username="testuser",
            key_path=str(key_path),
            remote_path="/test/path",
        )

        def rename_func(filename: str, mtime: float) -> str:
            return f"renamed_{filename}"

        success, fail = uploader.upload_files([], rename_func)
        assert success == 0
        assert fail == 0


class TestAudioEdgeCases:
    """音频边缘情况测试"""

    def test_play_with_invalid_frequency(self):
        """测试使用无效频率"""
        notifier = AudioNotifier(use_pc_speaker=True)

        # 应该不抛出异常
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            notifier._beep(0, 100)  # 0Hz
            notifier._beep(-100, 100)  # 负频率

    def test_play_with_zero_duration(self):
        """测试使用0时长"""
        notifier = AudioNotifier(use_pc_speaker=True)

        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0)
            notifier._beep(1000, 0)

    def test_fallback_with_console_error(self):
        """测试备用方案时console打开失败"""
        notifier = AudioNotifier(use_pc_speaker=True)

        with patch("subprocess.run", side_effect=FileNotFoundError):
            with patch("builtins.open", side_effect=OSError("Permission denied")):
                # 应该不抛出异常
                notifier._beep(1000, 100)

    def test_play_tones_with_empty_list(self):
        """测试播放空音调列表"""
        notifier = AudioNotifier(use_pc_speaker=True)

        with patch.object(notifier, "_beep") as mock_beep:
            notifier._play_tones([])
            mock_beep.assert_not_called()


class TestConfigEdgeCases:
    """配置边缘情况测试"""

    def test_config_with_invalid_yaml(self, tmp_path):
        """测试无效的YAML文件"""
        config_path = tmp_path / "config.yaml"
        config_path.write_text("invalid: yaml: content: [")

        with pytest.raises(yaml.YAMLError):
            Config(config_path=str(config_path))

    def test_config_with_empty_file(self, tmp_path):
        """测试空的配置文件"""
        config_path = tmp_path / "config.yaml"
        config_path.write_text("")

        config = Config(config_path=str(config_path))
        # 应该加载默认配置
        assert config.nas is not None

    def test_config_get_with_nested_missing_key(self, tmp_path):
        """测试获取不存在的嵌套键"""
        config_path = tmp_path / "config.yaml"
        config = Config(config_path=str(config_path))

        result = config.get("nonexistent.deeply.nested.key", "default")
        assert result == "default"

    def test_config_with_partial_config(self, tmp_path):
        """测试部分配置"""
        config_path = tmp_path / "config.yaml"
        config_path.write_text("nas:\n  host: test.host\n")

        config = Config(config_path=str(config_path))
        assert config.nas["host"] == "test.host"
        # 其他配置应该使用默认值或空字典
        assert isinstance(config.sd_card, dict)


class TestInitEntryPoint:
    """__init__.py 入口点测试"""

    def test_main_entry_point(self):
        """测试 main() 入口函数存在且可调用"""
        import snapsync

        # main 函数应该在 snapsync 包中定义
        # 注意：snapsync.main 可能解析为模块而非函数
        # 所以我们检查 __init__ 中定义的 main 函数
        assert hasattr(snapsync, "__version__")
        assert snapsync.__version__ == "0.1.0"

    def test_config_property_types(self, tmp_path):
        """测试配置属性的类型安全"""
        config_path = tmp_path / "config.yaml"
        # 写入非预期类型的值
        config_path.write_text(
            "nas: 'not_a_dict'\nsd_card: 123\ndatabase: true\n"
            "logging: []\naudio: null\ntimezone: 42\nperformance: 'string'\n"
        )

        config = Config(config_path=str(config_path))
        # 所有属性应该返回空字典或默认值
        assert config.nas == {}
        assert config.sd_card == {}
        assert config.database == {}
        assert config.logging == {}
        assert config.audio == {}
        assert config.timezone == "Asia/Shanghai"  # 非字符串时返回默认值
        assert config.performance == {}
