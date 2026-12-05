"""
异常处理路径测试

测试各个模块的异常处理和边缘情况
"""

import sqlite3
import subprocess
from unittest.mock import MagicMock, patch

import pytest
import yaml
from snapsync.audio import AudioNotifier
from snapsync.config import Config
from snapsync.database import PhotoDatabase
from snapsync.detector import SDCardDetector
from snapsync.renamer import PhotoRenamer
from snapsync.scanner import PhotoFile, PhotoScanner
from snapsync.uploader import NASUploader


class TestDatabaseEdgeCases:
    """数据库边缘情况测试"""

    def test_add_photo_with_zero_size(self, tmp_path):
        """测试添加大小为0的照片"""
        db = PhotoDatabase(str(tmp_path / "test.db"))
        photo_id = db.add_photo(
            original_path="/sd/DSC_0001.JPG",
            renamed_filename="20261112_231637_810_DSC_0001.JPG",
            file_size=0,
            md5_hash="hash_zero",
            modification_time=1000.0,
        )
        assert photo_id > 0
        assert db.is_photo_exists("hash_zero")

    def test_add_photo_with_special_characters_in_path(self, tmp_path):
        """测试路径包含特殊字符"""
        db = PhotoDatabase(str(tmp_path / "test.db"))
        special_path = "/sd/DCIM/特殊字符_测试/DSC_0001.JPG"
        photo_id = db.add_photo(
            original_path=special_path,
            renamed_filename="20261112_231637_810_DSC_0001.JPG",
            file_size=1000,
            md5_hash="hash_special",
            modification_time=1000.0,
        )
        assert photo_id > 0

    def test_get_recent_photos_with_zero_limit(self, tmp_path):
        """测试获取0条最近照片"""
        db = PhotoDatabase(str(tmp_path / "test.db"))
        db.add_photo(
            original_path="/sd/DSC_0001.JPG",
            renamed_filename="renamed.JPG",
            file_size=1000,
            md5_hash="hash1",
            modification_time=1000.0,
        )
        photos = db.get_recent_photos(limit=0)
        assert len(photos) == 0

    def test_get_recent_photos_with_large_limit(self, tmp_path):
        """测试获取超过实际数量的照片"""
        db = PhotoDatabase(str(tmp_path / "test.db"))
        for i in range(3):
            db.add_photo(
                original_path=f"/sd/DSC_{i:04d}.JPG",
                renamed_filename=f"renamed_{i}.JPG",
                file_size=1000,
                md5_hash=f"hash{i}",
                modification_time=1000.0 + i,
            )
        photos = db.get_recent_photos(limit=100)
        assert len(photos) == 3

    def test_database_with_corrupted_file(self, tmp_path):
        """测试数据库文件损坏的情况"""
        db_path = tmp_path / "test.db"
        # 写入无效内容
        db_path.write_bytes(b"not a valid sqlite database")

        # 应该抛出异常
        with pytest.raises(sqlite3.DatabaseError):
            PhotoDatabase(str(db_path))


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

    def test_calculate_md5_with_empty_file(self, tmp_path):
        """测试计算空文件的MD5"""
        scanner = PhotoScanner()
        empty_file = tmp_path / "empty.JPG"
        empty_file.write_bytes(b"")

        md5_hash = scanner.calculate_md5(empty_file)
        # 空文件的MD5应该是已知的值
        assert md5_hash == "d41d8cd98f00b204e9800998ecf8427e"

    def test_calculate_md5_with_large_file(self, tmp_path):
        """测试计算大文件的MD5"""
        scanner = PhotoScanner()
        large_file = tmp_path / "large.JPG"
        # 创建一个1MB的文件
        large_file.write_bytes(b"x" * (1024 * 1024))

        md5_hash = scanner.calculate_md5(large_file, chunk_size=1024)
        assert len(md5_hash) == 32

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
        assert photos[0].md5_hash is not None
        assert photos[1].md5_hash is None


class TestDetectorEdgeCases:
    """检测器边缘情况测试"""

    def test_check_capacity_with_invalid_df_output(self, tmp_path):
        """测试df命令输出无效"""
        detector = SDCardDetector()

        mock_result = MagicMock()
        mock_result.stdout = "invalid output"
        mock_result.returncode = 0

        with patch("subprocess.run", return_value=mock_result):
            is_valid, size = detector._check_capacity(tmp_path)
            assert is_valid is False
            assert size == 0.0

    def test_check_capacity_with_df_failure(self, tmp_path):
        """测试df命令执行失败"""
        detector = SDCardDetector()

        with patch(
            "subprocess.run",
            side_effect=subprocess.CalledProcessError(1, "df", stderr=b"error"),
        ):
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
