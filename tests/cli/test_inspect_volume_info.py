"""
inspect 卷与设备信息输出测试

覆盖 JSON volume 对象、默认/详细人类输出、控制字符转义、null 字段与三种策略
判定结构不变。
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from nas_photosync.cli import main
from nas_photosync.source.cardid import CardIdentity
from nas_photosync.source.mounts import VolumeInfo

VERDICT_KEYS = {
    "mount_point",
    "policy",
    "is_camera",
    "reason",
    "has_dcim",
    "dcf_dirs",
    "media_total",
    "jpg_count",
    "raw_count",
    "heif_count",
    "video_count",
    "sidecar_count",
    "videos_enabled",
    "raw_fallback",
    "exif",
    "card_id",
    "card_id_source",
    "card_id_reliable",
    "total_bytes",
    "free_bytes",
}

VOLUME_KEYS = {
    "discovery",
    "device",
    "transport",
    "filesystem",
    "label",
    "volume_id",
    "volume_id_kind",
    "read_only",
    "system_disk",
}


def _card_root(tmp_path: Path) -> Path:
    """构造最小相机卡目录"""
    card = tmp_path / "card"
    dcf = card / "DCIM" / "100NZ502"
    dcf.mkdir(parents=True, exist_ok=True)
    (dcf / "DSC_0001.JPG").write_bytes(b"fake-jpeg")
    return card


def _identity() -> CardIdentity:
    """返回测试用卡片身份"""
    return CardIdentity(
        card_id="linux-uuid:ABCD-1234",
        source="linux_uuid",
        reliable=True,
    )


class TestInspectVolumeJson:
    """inspect --json 的 volume 对象契约"""

    def test_json_adds_top_level_volume_without_changing_verdicts(
        self, tmp_path, capsys
    ):
        """顶层 volume 字段完整，strict/balanced/manual 字段集合不变"""
        card = _card_root(tmp_path)
        config = tmp_path / "config.yaml"
        volume = VolumeInfo(
            mount_point=card,
            discovery="lsblk",
            device="/dev/sda1",
            transport="usb",
            filesystem="exfat",
            label="EOS_DIGITAL",
            volume_id="ABCD-1234",
            volume_id_kind="uuid",
            read_only=False,
            system_disk=False,
        )
        with (
            patch(
                "nas_photosync.cli.commands.sync.describe_volume",
                return_value=volume,
            ),
            patch(
                "nas_photosync.cli.output.identify_card",
                return_value=_identity(),
            ),
        ):
            assert main(["--config", str(config), "inspect", str(card), "--json"]) == 0

        payload = json.loads(capsys.readouterr().out)
        assert set(payload) == {"volumes"}
        item = payload["volumes"][0]
        assert set(item) == {"mount_point", "volume", "strict", "balanced", "manual"}
        assert item["mount_point"] == str(card)
        assert item["volume"] == {
            "discovery": "lsblk",
            "device": "/dev/sda1",
            "transport": "usb",
            "filesystem": "exfat",
            "label": "EOS_DIGITAL",
            "volume_id": "ABCD-1234",
            "volume_id_kind": "uuid",
            "read_only": False,
            "system_disk": False,
        }
        assert set(item["volume"]) == VOLUME_KEYS
        for policy in ("strict", "balanced", "manual"):
            assert set(item[policy]) == VERDICT_KEYS
            assert item[policy]["policy"] == policy
            assert item[policy]["card_id"] == "linux-uuid:ABCD-1234"
        assert item["balanced"]["is_camera"] is True
        assert item["strict"]["policy"] == "strict"
        assert item["manual"]["is_camera"] is True

    def test_missing_volume_fields_are_null_not_omitted(self, tmp_path, capsys):
        """缺失字段统一输出 null，key 不省略"""
        card = _card_root(tmp_path)
        config = tmp_path / "config.yaml"
        volume = VolumeInfo(mount_point=card, discovery="manual")
        with (
            patch(
                "nas_photosync.cli.commands.sync.describe_volume",
                return_value=volume,
            ),
            patch(
                "nas_photosync.cli.output.identify_card",
                return_value=_identity(),
            ),
        ):
            assert main(["--config", str(config), "inspect", str(card), "--json"]) == 0

        payload = json.loads(capsys.readouterr().out)
        assert payload["volumes"][0]["volume"] == {
            "discovery": "manual",
            "device": None,
            "transport": None,
            "filesystem": None,
            "label": None,
            "volume_id": None,
            "volume_id_kind": None,
            "read_only": None,
            "system_disk": None,
        }

    def test_candidate_enumeration_uses_volume_infos(self, tmp_path, capsys):
        """未指定路径时通过 list_candidate_volumes 获取元数据"""
        card = _card_root(tmp_path)
        config = tmp_path / "config.yaml"
        volume = VolumeInfo(
            mount_point=card,
            discovery="fs",
            read_only=False,
        )
        with (
            patch(
                "nas_photosync.cli.commands.sync.list_candidate_volumes",
                return_value=[volume],
            ) as list_volumes,
            patch(
                "nas_photosync.cli.output.identify_card",
                return_value=_identity(),
            ),
        ):
            assert main(["--config", str(config), "inspect", "--json"]) == 0

        list_volumes.assert_called_once_with()
        payload = json.loads(capsys.readouterr().out)
        item = payload["volumes"][0]
        assert item["volume"]["discovery"] == "fs"
        assert item["mount_point"] == str(card)

    def test_identity_and_disk_usage_are_computed_once_per_volume(
        self, tmp_path, capsys
    ):
        """三种策略复用同一次卡片标识与容量读取"""
        card = _card_root(tmp_path)
        config = tmp_path / "config.yaml"
        volume = VolumeInfo(mount_point=card, discovery="manual")
        with (
            patch(
                "nas_photosync.cli.commands.sync.describe_volume",
                return_value=volume,
            ),
            patch(
                "nas_photosync.cli.output.identify_card",
                return_value=_identity(),
            ) as identify,
            patch(
                "nas_photosync.cli.output.shutil.disk_usage",
                wraps=__import__("shutil").disk_usage,
            ) as usage,
        ):
            assert main(["--config", str(config), "inspect", str(card), "--json"]) == 0

        identify.assert_called_once_with(card)
        usage.assert_called_once_with(card)
        capsys.readouterr()


class TestInspectVolumeHuman:
    """inspect 人类可读输出"""

    def _run(
        self,
        tmp_path,
        capsys,
        volume: VolumeInfo,
        *,
        lang: str = "en",
        verbose: bool = False,
    ) -> str:
        """以指定参数运行 inspect 并返回 stdout"""
        card = _card_root(tmp_path)
        config = tmp_path / "config.yaml"
        args = [
            "--lang",
            lang,
            "--config",
            str(config),
            "inspect",
            str(card),
        ]
        if verbose:
            args.append("--verbose")
        with (
            patch(
                "nas_photosync.cli.commands.sync.describe_volume",
                return_value=volume,
            ),
            patch(
                "nas_photosync.cli.output.identify_card",
                return_value=_identity(),
            ),
        ):
            assert main(args) == 0
        return capsys.readouterr().out

    def test_default_and_verbose_output_difference(self, tmp_path, capsys):
        """默认显示简要元数据，--verbose 额外显示卷标、只读、系统盘与来源"""
        card = _card_root(tmp_path)
        volume = VolumeInfo(
            mount_point=card,
            discovery="lsblk",
            device="/dev/sda1",
            transport="usb",
            filesystem="exfat",
            label="EOS_DIGITAL",
            volume_id="ABCD-1234",
            volume_id_kind="uuid",
            read_only=False,
            system_disk=False,
        )

        default_out = self._run(tmp_path, capsys, volume)
        assert "Device: /dev/sda1" in default_out
        assert "Transport: usb" in default_out
        assert "Filesystem: exfat" in default_out
        assert "Label:" not in default_out
        assert "Discovery:" not in default_out

        verbose_out = self._run(tmp_path, capsys, volume, verbose=True)
        assert "Device: /dev/sda1" in verbose_out
        assert "Label: EOS_DIGITAL" in verbose_out
        assert "Volume ID: ABCD-1234 (uuid)" in verbose_out
        assert "Read-only: no" in verbose_out
        assert "System disk: no" in verbose_out
        assert "Discovery: lsblk" in verbose_out

    def test_chinese_labels_and_tri_state_values(self, tmp_path, capsys):
        """中文标签与缺失值 '-' 正确显示"""
        card = _card_root(tmp_path)
        volume = VolumeInfo(
            mount_point=card,
            discovery="manual",
            read_only=True,
        )

        output = self._run(tmp_path, capsys, volume, lang="zh-Hans", verbose=True)

        assert "设备: -" in output
        assert "传输: -" in output
        assert "文件系统: -" in output
        assert "卷标: -" in output
        assert "卷标识: -" in output
        assert "只读: 是" in output
        assert "系统盘: -" in output
        assert "发现来源: manual" in output

    def test_verbose_volume_id_without_kind(self, tmp_path, capsys):
        """卷标识没有类型时只显示标识本身"""
        card = _card_root(tmp_path)
        volume = VolumeInfo(
            mount_point=card,
            discovery="manual",
            volume_id="ABCD-1234",
        )

        output = self._run(tmp_path, capsys, volume, verbose=True)

        assert "Volume ID: ABCD-1234" in output
        assert "(uuid)" not in output

    def test_control_characters_are_escaped_in_human_output(self, tmp_path, capsys):
        """设备、卷标、卷标识与控制来源等元数据都经过转义"""
        card = _card_root(tmp_path)
        volume = VolumeInfo(
            mount_point=card,
            discovery="lsblk\x1b",
            device="/dev/sda1\x1b[31m",
            transport="usb\r",
            filesystem="exfat\t",
            label="EOS\nDIGITAL",
            volume_id="ABCD\x1bCD",
            volume_id_kind="uuid\n",
            read_only=False,
            system_disk=False,
        )

        output = self._run(tmp_path, capsys, volume, verbose=True)

        assert "\x1b" not in output
        assert "\r" not in output
        assert "\t" not in output
        assert "\\x1b[31m" in output
        assert "usb\\r" in output
        assert "exfat\\t" in output
        assert "EOS\\nDIGITAL" in output
        assert "ABCD\\x1bCD (uuid\\n)" in output
        assert "lsblk\\x1b" in output

    def test_json_keeps_raw_metadata_values(self, tmp_path, capsys):
        """JSON 保留原始字符串，由 ensure_ascii 保证输出安全"""
        card = _card_root(tmp_path)
        config = tmp_path / "config.yaml"
        volume = VolumeInfo(
            mount_point=card,
            discovery="manual",
            label="EOS\x1b\nDIGITAL",
        )
        with (
            patch(
                "nas_photosync.cli.commands.sync.describe_volume",
                return_value=volume,
            ),
            patch(
                "nas_photosync.cli.output.identify_card",
                return_value=_identity(),
            ),
        ):
            assert main(["--config", str(config), "inspect", str(card), "--json"]) == 0

        output = capsys.readouterr().out
        assert "\x1b" not in output
        payload = json.loads(output)
        assert payload["volumes"][0]["volume"]["label"] == "EOS\x1b\nDIGITAL"
