"""
CLI 输出双语测试

覆盖帮助、状态输出与 inspect 人类可读输出；``--json`` 必须与语言无关。
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

from nas_photosync.app import i18n as app_i18n
from nas_photosync.cli import main
from nas_photosync.cli.output import _print_status
from nas_photosync.cli.parser import build_parser


def _card_root(tmp_path: Path) -> Path:
    """
    构造最小相机卡目录

    Args:
        tmp_path: 临时目录

    Returns:
        含 DCIM/DCF/JPG 的卡根目录
    """
    dcf = tmp_path / "DCIM" / "100NZ502"
    dcf.mkdir(parents=True)
    (dcf / "DSC_0001.JPG").write_bytes(b"fake-jpeg")
    return tmp_path


class TestHelpLanguage:
    """帮助文本"""

    def test_chinese_help(self) -> None:
        """中文帮助包含中文描述"""
        app_i18n.activate("zh-Hans")
        text = build_parser().format_help()
        assert "相机 SD 卡照片自动同步到 NAS" in text
        assert "同步 SD 卡照片" in text

    def test_english_help(self) -> None:
        """英文帮助包含英文描述"""
        app_i18n.activate("en")
        text = build_parser().format_help()
        assert "Automatically sync photos from camera SD cards to a NAS" in text
        assert "Sync photos from an SD card" in text


class TestStatusOutput:
    """status 输出"""

    def _runtime(self) -> MagicMock:
        """
        构造 status 输出所需的替身运行时

        Returns:
            带计数与最近记录的 MagicMock
        """
        runtime = MagicMock()
        runtime.store.status_counts.return_value = {"total": 3, "processed": 2}
        runtime.store.list_segments.return_value = [{"path": "a.jsonl"}]
        runtime.store.get_recent_photos.return_value = []
        return runtime

    def test_chinese_labels(self, capsys) -> None:
        """中文标签"""
        app_i18n.activate("zh-Hans")
        _print_status(self._runtime())
        output = capsys.readouterr().out
        assert "账本缓存状态" in output
        assert "段数量: 1" in output

    def test_english_labels(self, capsys) -> None:
        """英文标签"""
        app_i18n.activate("en")
        _print_status(self._runtime())
        output = capsys.readouterr().out
        assert "Ledger cache status" in output
        assert "Segments: 1" in output


class TestInspectOutput:
    """inspect 人类输出与 JSON 输出"""

    def _inspect(self, tmp_path: Path, lang: str) -> None:
        """
        以指定语言运行 inspect

        Args:
            tmp_path: 临时目录
            lang: 语言标签
        """
        card = _card_root(tmp_path / lang)
        config = tmp_path / "config.yaml"
        assert (
            main(
                [
                    "--lang",
                    lang,
                    "--config",
                    str(config),
                    "inspect",
                    str(card),
                ]
            )
            == 0
        )

    def test_chinese_labels(self, tmp_path: Path, capsys) -> None:
        """中文 inspect 输出使用中文标签"""
        self._inspect(tmp_path, "zh-Hans")
        output = capsys.readouterr().out
        assert "卷:" in output
        assert "判定:" in output
        assert "接受" in output or "拒绝" in output

    def test_english_labels(self, tmp_path: Path, capsys) -> None:
        """英文 inspect 输出使用英文标签"""
        self._inspect(tmp_path, "en")
        output = capsys.readouterr().out
        assert "Volume:" in output
        assert "Verdict:" in output
        assert "accepted" in output or "rejected" in output

    def test_json_is_language_independent(self, tmp_path: Path, capsys) -> None:
        """--json 在两种语言下一致（忽略随磁盘实时变化的容量字段）"""
        card = _card_root(tmp_path / "card")
        config = tmp_path / "config.yaml"
        payloads: list[dict] = []
        for lang in ("zh-Hans", "en"):
            assert (
                main(
                    [
                        "--lang",
                        lang,
                        "--config",
                        str(config),
                        "inspect",
                        "--json",
                        str(card),
                    ]
                )
                == 0
            )
            output = capsys.readouterr().out.strip()
            payloads.append(json.loads(output))

        # 两次调用之间磁盘空闲空间可能变化，容量字段不属于语言相关内容，
        # 比较前剔除，避免与真实磁盘活动耦合造成偶发失败。
        for payload in payloads:
            for volume in payload["volumes"]:
                for policy in ("strict", "balanced", "manual"):
                    volume[policy].pop("total_bytes", None)
                    volume[policy].pop("free_bytes", None)

        assert payloads[0] == payloads[1]


class TestInspectMediaFormats:
    """inspect 对 HEIF/视频/侧车文件的输出"""

    def test_inspect_reports_heif_video_and_sidecars(
        self,
        tmp_path: Path,
        capsys,
        make_heif,
        make_mp4,
    ) -> None:
        """人类输出包含 heif/video 数量与侧车统计"""
        from datetime import UTC, datetime

        card = tmp_path / "card"
        dcf = card / "DCIM" / "100NZ502"
        dcf.mkdir(parents=True)
        (dcf / "DSC_0001.JPG").write_bytes(b"jpg")
        make_heif(dcf / "IMG_0002.HEIC")
        make_mp4(dcf / "C0001.MP4", datetime(2026, 12, 1, tzinfo=UTC))
        (dcf / "C0001.LRV").write_bytes(b"proxy")

        assert (
            main(
                [
                    "--lang",
                    "zh-Hans",
                    "--config",
                    str(tmp_path / "config.yaml"),
                    "inspect",
                    str(card),
                ]
            )
            == 0
        )
        output = capsys.readouterr().out
        assert "heif=1" in output
        assert "video=1" in output
        assert "侧车文件: 1" in output

    def test_inspect_disabled_videos(
        self,
        tmp_path: Path,
        capsys,
        make_mp4,
    ) -> None:
        """配置关闭视频时 JSON 与文本都说明视频未启用"""
        import json
        from datetime import UTC, datetime

        card = tmp_path / "card"
        dcf = card / "DCIM" / "100NZ502"
        dcf.mkdir(parents=True)
        (dcf / "DSC_0001.JPG").write_bytes(b"jpg")
        make_mp4(dcf / "C0001.MP4", datetime(2026, 12, 1, tzinfo=UTC))
        config_path = tmp_path / "config.yaml"
        config_path.write_text(
            "config_version: 2\nmedia:\n  include_videos: false\n",
            encoding="utf-8",
        )

        assert (
            main(
                [
                    "--lang",
                    "zh-Hans",
                    "--config",
                    str(config_path),
                    "inspect",
                    str(card),
                ]
            )
            == 0
        )
        output = capsys.readouterr().out
        assert "视频: 已被 media.include_videos 关闭" in output

        assert (
            main(
                [
                    "--config",
                    str(config_path),
                    "inspect",
                    "--json",
                    str(card),
                ]
            )
            == 0
        )
        payload = json.loads(capsys.readouterr().out)
        balanced = payload["volumes"][0]["balanced"]
        assert balanced["videos_enabled"] is False
        assert balanced["video_count"] == 1
        assert balanced["media_total"] == 1
