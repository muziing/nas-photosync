"""
主程序模块测试
"""

import logging
from unittest.mock import patch

import pytest
from snapsync.config import Config
from snapsync.main import run, setup_logging
from snapsync.scanner import PhotoFile


class TestSetupLogging:
    """日志设置测试"""

    def test_setup_logging_creates_log_file(self, tmp_path):
        """测试日志设置创建日志文件"""
        config_path = tmp_path / "config.yaml"
        log_file = tmp_path / "logs" / "test.log"

        # 创建配置
        config = Config(config_path=str(config_path))
        config._config["logging"]["file"] = str(log_file)
        config._config["logging"]["level"] = "DEBUG"
        config._config["logging"]["max_size_mb"] = 1
        config._config["logging"]["backup_count"] = 1

        # 设置日志
        setup_logging(config)

        # 验证日志目录已创建
        assert log_file.parent.exists()

    def test_setup_logging_with_different_levels(self, tmp_path):
        """测试不同日志级别"""
        config_path = tmp_path / "config.yaml"
        log_file = tmp_path / "logs" / "test.log"

        config = Config(config_path=str(config_path))
        config._config["logging"]["file"] = str(log_file)

        # 测试INFO级别
        config._config["logging"]["level"] = "INFO"
        setup_logging(config)

        logger = logging.getLogger()
        assert logger.level == logging.INFO

        # 测试DEBUG级别
        config._config["logging"]["level"] = "DEBUG"
        setup_logging(config)
        assert logger.level == logging.DEBUG

        # 测试WARNING级别
        config._config["logging"]["level"] = "WARNING"
        setup_logging(config)
        assert logger.level == logging.WARNING


class TestRun:
    """主程序运行测试"""

    @pytest.fixture
    def mock_config(self, tmp_path):
        """创建模拟配置"""
        config_path = tmp_path / "config.yaml"
        config = Config(config_path=str(config_path))

        # 设置测试配置
        config._config["sd_card"]["mount_point"] = str(tmp_path / "sd_card")
        config._config["sd_card"]["photo_pattern"] = "DSC_*.JPG"
        config._config["sd_card"]["min_size_gb"] = 1
        config._config["sd_card"]["max_size_gb"] = 1000

        config._config["database"]["path"] = str(tmp_path / "test.db")

        config._config["nas"]["host"] = "test.host"
        config._config["nas"]["port"] = 22
        config._config["nas"]["username"] = "testuser"
        config._config["nas"]["key_path"] = str(tmp_path / "key")
        config._config["nas"]["remote_path"] = "/test/path"

        config._config["logging"]["file"] = str(tmp_path / "test.log")
        config._config["logging"]["level"] = "INFO"

        config._config["audio"]["use_pc_speaker"] = False

        return config

    def test_run_no_sd_card(self, mock_config, tmp_path):
        """测试没有SD卡的情况"""
        # 挂载点不存在
        mock_config._config["sd_card"]["mount_point"] = str(tmp_path / "nonexistent")

        with (
            patch("snapsync.main.Config", return_value=mock_config),
            patch("snapsync.main.AudioNotifier") as mock_notifier,
        ):
            run()

            # 验证播放了失败提示音
            mock_notifier.return_value.play_failure.assert_called_once()

    def test_run_sd_card_no_photos(self, mock_config, tmp_path):
        """测试SD卡没有照片"""
        # 创建空的SD卡结构
        sd_card = tmp_path / "sd_card"
        sd_card.mkdir()
        (sd_card / "DCIM").mkdir()
        mock_config._config["sd_card"]["mount_point"] = str(sd_card)

        with (
            patch("snapsync.main.Config", return_value=mock_config),
            patch(
                "snapsync.main.SDCardDetector.detect_camera_sd_card", return_value=True
            ),
            patch("snapsync.main.PhotoScanner.scan_directory", return_value=[]),
            patch("snapsync.main.AudioNotifier"),
        ):
            run()

            # 当没有照片时，程序直接return，不调用任何提示音
            # 这是预期行为

    def test_run_no_new_photos(self, mock_config, tmp_path):
        """测试没有新照片"""
        sd_card = tmp_path / "sd_card"
        sd_card.mkdir()
        mock_config._config["sd_card"]["mount_point"] = str(sd_card)

        # 创建照片文件
        photo = PhotoFile(
            path=sd_card / "DSC_0001.JPG",
            filename="DSC_0001.JPG",
            size=1000,
            modification_time=1000.0,
            md5_hash="existing_hash",
        )

        with (
            patch("snapsync.main.Config", return_value=mock_config),
            patch(
                "snapsync.main.SDCardDetector.detect_camera_sd_card", return_value=True
            ),
            patch("snapsync.main.PhotoScanner.scan_directory", return_value=[photo]),
            patch("snapsync.main.PhotoScanner.calculate_hashes", return_value=[photo]),
            patch("snapsync.main.PhotoDatabase.is_photo_exists", return_value=True),
            patch("snapsync.main.AudioNotifier") as mock_notifier,
        ):
            run()

            # 验证播放了成功提示音
            mock_notifier.return_value.play_success.assert_called_once()

    def test_run_nas_connection_failed(self, mock_config, tmp_path):
        """测试NAS连接失败"""
        sd_card = tmp_path / "sd_card"
        sd_card.mkdir()
        mock_config._config["sd_card"]["mount_point"] = str(sd_card)

        # 创建 PhotoFile 对象（scan_directory 返回的）
        photo = PhotoFile(
            path=sd_card / "DSC_0001.JPG",
            filename="DSC_0001.JPG",
            size=1000,
            modification_time=1000.0,
            md5_hash="new_hash",
        )

        with (
            patch("snapsync.main.Config", return_value=mock_config),
            patch(
                "snapsync.main.SDCardDetector.detect_camera_sd_card", return_value=True
            ),
            patch("snapsync.main.PhotoScanner.scan_directory", return_value=[photo]),
            patch("snapsync.main.PhotoScanner.calculate_hashes", return_value=[photo]),
            patch("snapsync.main.PhotoDatabase.is_photo_exists", return_value=False),
            patch("snapsync.main.LocalCache.cache_photos", return_value=[]),
            patch("snapsync.main.NASUploader.test_connection", return_value=False),
            patch("snapsync.main.AudioNotifier") as mock_notifier,
        ):
            run()

            # 验证播放了失败提示音
            mock_notifier.return_value.play_failure.assert_called_once()

    def test_run_successful_upload(self, mock_config, tmp_path):
        """测试成功上传"""
        sd_card = tmp_path / "sd_card"
        sd_card.mkdir()
        mock_config._config["sd_card"]["mount_point"] = str(sd_card)

        photo = PhotoFile(
            path=sd_card / "DSC_0001.JPG",
            filename="DSC_0001.JPG",
            size=1000,
            modification_time=1000.0,
            md5_hash="new_hash",
        )

        with (
            patch("snapsync.main.Config", return_value=mock_config),
            patch(
                "snapsync.main.SDCardDetector.detect_camera_sd_card", return_value=True
            ),
            patch("snapsync.main.PhotoScanner.scan_directory", return_value=[photo]),
            patch("snapsync.main.PhotoScanner.calculate_hashes", return_value=[photo]),
            patch("snapsync.main.PhotoDatabase.is_photo_exists", return_value=False),
            patch("snapsync.main.NASUploader.test_connection", return_value=True),
            patch("snapsync.main.NASUploader.upload_files", return_value=(1, 0)),
            patch(
                "snapsync.main.PhotoRenamer.generate_new_filename",
                return_value="20261112_231637_810_DSC_0001.JPG",
            ),
            patch("snapsync.main.PhotoDatabase.add_photo"),
            patch("snapsync.main.SDCardDetector.unmount_sd_card"),
            patch("snapsync.main.AudioNotifier") as mock_notifier,
        ):
            run()

            # 验证播放了成功提示音
            mock_notifier.return_value.play_success.assert_called_once()

    def test_run_partial_upload_failure(self, mock_config, tmp_path):
        """测试部分上传失败"""
        from snapsync.cache import CachedPhoto

        sd_card = tmp_path / "sd_card"
        sd_card.mkdir()
        mock_config._config["sd_card"]["mount_point"] = str(sd_card)

        # 创建 PhotoFile 对象（scan_directory 返回的）
        photo1 = PhotoFile(
            path=sd_card / "DSC_0001.JPG",
            filename="DSC_0001.JPG",
            size=1000,
            modification_time=1000.0,
            md5_hash="hash1",
        )
        photo2 = PhotoFile(
            path=sd_card / "DSC_0002.JPG",
            filename="DSC_0002.JPG",
            size=2000,
            modification_time=2000.0,
            md5_hash="hash2",
        )

        # 创建 CachedPhoto 对象（cache_photos 返回的）
        cached_photo1 = CachedPhoto(
            original_path=sd_card / "DSC_0001.JPG",
            cached_path=tmp_path / "cache" / "DSC_0001.JPG",
            filename="DSC_0001.JPG",
            size=1000,
            modification_time=1000.0,
            md5_hash="hash1",
        )
        cached_photo2 = CachedPhoto(
            original_path=sd_card / "DSC_0002.JPG",
            cached_path=tmp_path / "cache" / "DSC_0002.JPG",
            filename="DSC_0002.JPG",
            size=2000,
            modification_time=2000.0,
            md5_hash="hash2",
        )

        # 创建 PhotoFile 对象（read_exif_from_photos 返回的）
        local_photo1 = PhotoFile(
            path=tmp_path / "cache" / "DSC_0001.JPG",
            filename="DSC_0001.JPG",
            size=1000,
            modification_time=1000.0,
            md5_hash="hash1",
        )
        local_photo2 = PhotoFile(
            path=tmp_path / "cache" / "DSC_0002.JPG",
            filename="DSC_0002.JPG",
            size=2000,
            modification_time=2000.0,
            md5_hash="hash2",
        )

        with (
            patch("snapsync.main.Config", return_value=mock_config),
            patch(
                "snapsync.main.SDCardDetector.detect_camera_sd_card", return_value=True
            ),
            patch(
                "snapsync.main.PhotoScanner.scan_directory",
                return_value=[photo1, photo2],
            ),
            patch(
                "snapsync.main.PhotoScanner.calculate_hashes",
                return_value=[photo1, photo2],
            ),
            patch("snapsync.main.PhotoDatabase.is_photo_exists", return_value=False),
            patch(
                "snapsync.main.LocalCache.cache_photos",
                return_value=[cached_photo1, cached_photo2],
            ),
            patch(
                "snapsync.main.PhotoScanner.read_exif_from_photos",
                return_value=[local_photo1, local_photo2],
            ),
            patch("snapsync.main.NASUploader.test_connection", return_value=True),
            patch(
                "snapsync.main.NASUploader.upload_files", return_value=(1, 1)
            ),  # 1成功1失败
            patch(
                "snapsync.main.PhotoRenamer.generate_new_filename",
                return_value="renamed.JPG",
            ),
            patch("snapsync.main.PhotoDatabase.add_photo"),
            patch("snapsync.main.SDCardDetector.unmount_sd_card"),
            patch("snapsync.main.AudioNotifier") as mock_notifier,
        ):
            run()

            # 验证播放了失败提示音（因为有失败）
            mock_notifier.return_value.play_failure.assert_called_once()

    def test_run_with_none_md5_hash(self, mock_config, tmp_path):
        """测试MD5哈希为None的情况"""
        sd_card = tmp_path / "sd_card"
        sd_card.mkdir()
        mock_config._config["sd_card"]["mount_point"] = str(sd_card)

        photo = PhotoFile(
            path=sd_card / "DSC_0001.JPG",
            filename="DSC_0001.JPG",
            size=1000,
            modification_time=1000.0,
            md5_hash=None,  # None值
        )

        with (
            patch("snapsync.main.Config", return_value=mock_config),
            patch(
                "snapsync.main.SDCardDetector.detect_camera_sd_card", return_value=True
            ),
            patch("snapsync.main.PhotoScanner.scan_directory", return_value=[photo]),
            patch("snapsync.main.PhotoScanner.calculate_hashes", return_value=[photo]),
            patch("snapsync.main.AudioNotifier") as mock_notifier,
        ):
            run()

            # 应该播放成功提示音（没有新照片，因为md5_hash为None）
            mock_notifier.return_value.play_success.assert_called_once()

    def test_run_with_device_name_mount_not_found(self, mock_config, tmp_path):
        """测试使用 device_name 参数但找不到挂载点"""
        with (
            patch("snapsync.main.Config", return_value=mock_config),
            patch("snapsync.main.SDCardDetector.find_mount_point", return_value=None),
            patch("snapsync.main.AudioNotifier") as mock_notifier,
        ):
            run(device_name="sda1")

            # 验证播放了失败提示音
            mock_notifier.return_value.play_failure.assert_called_once()

    def test_run_with_device_name_success(self, mock_config, tmp_path):
        """测试使用 device_name 参数成功找到挂载点"""
        sd_card = tmp_path / "sd_card"
        sd_card.mkdir()
        mount_point = sd_card

        photo = PhotoFile(
            path=sd_card / "DSC_0001.JPG",
            filename="DSC_0001.JPG",
            size=1000,
            modification_time=1000.0,
            md5_hash="new_hash",
        )

        with (
            patch("snapsync.main.Config", return_value=mock_config),
            patch(
                "snapsync.main.SDCardDetector.find_mount_point",
                return_value=mount_point,
            ),
            patch(
                "snapsync.main.SDCardDetector.detect_camera_sd_card", return_value=True
            ),
            patch("snapsync.main.PhotoScanner.scan_directory", return_value=[photo]),
            patch("snapsync.main.PhotoScanner.calculate_hashes", return_value=[photo]),
            patch("snapsync.main.PhotoDatabase.is_photo_exists", return_value=False),
            patch("snapsync.main.NASUploader.test_connection", return_value=True),
            patch("snapsync.main.NASUploader.upload_files", return_value=(1, 0)),
            patch(
                "snapsync.main.PhotoRenamer.generate_new_filename",
                return_value="20261112_231637_810_DSC_0001.JPG",
            ),
            patch("snapsync.main.PhotoDatabase.add_photo"),
            patch("snapsync.main.SDCardDetector.unmount_sd_card"),
            patch("snapsync.main.AudioNotifier") as mock_notifier,
        ):
            run(device_name="sda1")

            # 验证播放了成功提示音
            mock_notifier.return_value.play_success.assert_called_once()

    def test_run_no_cache_mode(self, mock_config, tmp_path):
        """测试不使用本地缓存的直接上传模式"""
        sd_card = tmp_path / "sd_card"
        sd_card.mkdir()
        mock_config._config["sd_card"]["mount_point"] = str(sd_card)
        # 禁用本地缓存
        mock_config._config["performance"]["use_local_cache"] = False

        photo = PhotoFile(
            path=sd_card / "DSC_0001.JPG",
            filename="DSC_0001.JPG",
            size=1000,
            modification_time=1000.0,
            md5_hash="new_hash",
        )

        with (
            patch("snapsync.main.Config", return_value=mock_config),
            patch(
                "snapsync.main.SDCardDetector.detect_camera_sd_card", return_value=True
            ),
            patch("snapsync.main.PhotoScanner.scan_directory", return_value=[photo]),
            patch("snapsync.main.PhotoScanner.calculate_hashes", return_value=[photo]),
            patch("snapsync.main.PhotoDatabase.is_photo_exists", return_value=False),
            patch(
                "snapsync.main.PhotoScanner.read_exif_from_photos",
                return_value=[photo],
            ),
            patch("snapsync.main.NASUploader.test_connection", return_value=True),
            patch("snapsync.main.NASUploader.upload_files", return_value=(1, 0)),
            patch(
                "snapsync.main.PhotoRenamer.generate_new_filename",
                return_value="20261112_231637_810_DSC_0001.JPG",
            ),
            patch("snapsync.main.PhotoDatabase.add_photo"),
            patch("snapsync.main.SDCardDetector.unmount_sd_card"),
            patch("snapsync.main.AudioNotifier") as mock_notifier,
        ):
            run()

            # 验证播放了成功提示音
            mock_notifier.return_value.play_success.assert_called_once()

    def test_run_no_cache_mode_nas_failure(self, mock_config, tmp_path):
        """测试不使用缓存模式时 NAS 连接失败"""
        sd_card = tmp_path / "sd_card"
        sd_card.mkdir()
        mock_config._config["sd_card"]["mount_point"] = str(sd_card)
        mock_config._config["performance"]["use_local_cache"] = False

        photo = PhotoFile(
            path=sd_card / "DSC_0001.JPG",
            filename="DSC_0001.JPG",
            size=1000,
            modification_time=1000.0,
            md5_hash="new_hash",
        )

        with (
            patch("snapsync.main.Config", return_value=mock_config),
            patch(
                "snapsync.main.SDCardDetector.detect_camera_sd_card", return_value=True
            ),
            patch("snapsync.main.PhotoScanner.scan_directory", return_value=[photo]),
            patch("snapsync.main.PhotoScanner.calculate_hashes", return_value=[photo]),
            patch("snapsync.main.PhotoDatabase.is_photo_exists", return_value=False),
            patch(
                "snapsync.main.PhotoScanner.read_exif_from_photos",
                return_value=[photo],
            ),
            patch("snapsync.main.NASUploader.test_connection", return_value=False),
            patch("snapsync.main.AudioNotifier") as mock_notifier,
        ):
            run()

            # 验证播放了失败提示音
            mock_notifier.return_value.play_failure.assert_called_once()
