"""CLI 边缘分支测试"""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import nas_photosync.cli.commands.sync as sync_module
from nas_photosync.app.config import Config
from nas_photosync.cli import main
from nas_photosync.cli.commands.maintenance import cmd_reconcile
from nas_photosync.cli.decorators import _locked
from nas_photosync.cli.output import _verdict_payload
from nas_photosync.media.exif import ExifInfo
from nas_photosync.platforms.locking import operation_lock
from nas_photosync.source.cardcheck import CardVerdict
from nas_photosync.source.cardid import CardIdentity
from nas_photosync.source.mounts import VolumeInfo


def make_config(tmp_path: Path) -> Config:
    """创建带隔离账本目录的配置"""
    config = Config(config_path=str(tmp_path / "config.yaml"))
    config._config["state"]["ledger_dir"] = str(tmp_path / "state" / "ledger")
    config._config["state"]["outbox_dir"] = str(tmp_path / "state" / "outbox")
    config.save()
    return config


class TestSyncCommandBranches:
    """sync 参数组合分支测试"""

    def test_device_and_mount_point_are_mutually_exclusive(self, tmp_path):
        """device 与 --mount-point 同时指定时返回 2"""
        config = make_config(tmp_path)
        with patch("nas_photosync.cli.commands.sync.run") as run:
            assert (
                main(
                    [
                        "--config",
                        str(config.config_path),
                        "sync",
                        "sda1",
                        "--mount-point",
                        str(tmp_path / "card"),
                    ]
                )
                == 2
            )
        run.assert_not_called()

    def test_manual_mount_point_policy(self, tmp_path):
        """--mount-point 使用 manual 策略"""
        config = make_config(tmp_path)
        with patch("nas_photosync.cli.commands.sync.run") as run:
            run.return_value.exit_code = 0
            assert (
                main(
                    [
                        "--config",
                        str(config.config_path),
                        "sync",
                        "--mount-point",
                        "~/card",
                    ]
                )
                == 0
            )

        kwargs = run.call_args.kwargs
        assert kwargs["policy"] == "manual"
        assert kwargs["mount_point"] == Path("~/card").expanduser()

    def test_device_only_uses_balanced_policy(self, tmp_path):
        """指定设备名时使用 balanced 策略"""
        config = make_config(tmp_path)
        with patch("nas_photosync.cli.commands.sync.run") as run:
            run.return_value.exit_code = 0
            assert main(["--config", str(config.config_path), "sync", "sda1"]) == 0

        kwargs = run.call_args.kwargs
        assert kwargs["policy"] == "balanced"
        assert kwargs["mount_point"] is None


class TestInspectBranches:
    """inspect 命令分支测试"""

    def test_missing_path_returns_two(self, tmp_path):
        config = make_config(tmp_path)
        assert (
            main(
                ["--config", str(config.config_path), "inspect", str(tmp_path / "缺失")]
            )
            == 2
        )

    def test_no_candidate_mounts_returns_one(self, tmp_path):
        config = make_config(tmp_path)
        with patch(
            "nas_photosync.cli.commands.sync.list_candidate_volumes",
            return_value=[],
        ):
            assert main(["--config", str(config.config_path), "inspect"]) == 1

    def test_config_failure_returns_two(self, tmp_path):
        with patch.object(
            sync_module, "get_config", side_effect=RuntimeError("bad config")
        ):
            assert main(["inspect", str(tmp_path)]) == 2

    def test_json_output(self, tmp_path):
        dcim = tmp_path / "DCIM" / "100NZ502"
        dcim.mkdir(parents=True)
        (dcim / "DSC_0001.JPG").write_bytes(b"data")

        config = make_config(tmp_path)
        with patch("builtins.print") as output:
            assert (
                main(
                    [
                        "--config",
                        str(config.config_path),
                        "inspect",
                        str(tmp_path),
                        "--json",
                    ]
                )
                == 0
            )

        payload = json.loads(output.call_args.args[0])
        assert payload["volumes"][0]["balanced"]["is_camera"] is True

    def test_verbose_text_output(self, tmp_path, capsys):
        dcim = tmp_path / "DCIM" / "100NZ502"
        dcim.mkdir(parents=True)
        (dcim / "DSC_0001.JPG").write_bytes(b"data")

        config = make_config(tmp_path)
        assert (
            main(
                [
                    "--config",
                    str(config.config_path),
                    "inspect",
                    str(tmp_path),
                    "--verbose",
                ]
            )
            == 0
        )

        assert "卡片标识" in capsys.readouterr().out


class TestVerdictPayload:
    """inspect JSON 片段构造测试"""

    def test_disk_usage_failure_returns_none(self, tmp_path):
        verdict = CardVerdict(
            is_camera=True,
            policy="balanced",
            reason="dcf_media",
            mount_point=tmp_path,
            exif=ExifInfo(
                make="NIKON",
                model="Z50",
                datetime_original=datetime(2026, 12, 1, 17, 12, 30),
            ),
        )
        card = CardIdentity(
            card_id="linux-uuid:test",
            source="linux_uuid",
            reliable=True,
        )

        with (
            patch("nas_photosync.cli.output.inspect_card", return_value=verdict),
            patch("nas_photosync.cli.output.identify_card", return_value=card),
            patch(
                "nas_photosync.cli.output.shutil.disk_usage",
                side_effect=OSError("denied"),
            ),
        ):
            payload = _verdict_payload(tmp_path, "balanced")

        assert payload["total_bytes"] is None
        assert payload["free_bytes"] is None
        assert payload["exif"]["datetime_original"] == "2026-12-01T17:12:30"


class TestLockedDecorator:
    """命令锁装饰器测试"""

    def test_lock_busy_returns_one(self, tmp_path, caplog):
        """锁被占用时记录错误并返回 1"""
        import logging

        config = make_config(tmp_path)
        calls: list[str] = []

        @_locked(blocking=False)
        def command(_args):
            calls.append("called")
            return 0

        args = argparse.Namespace(config=str(config.config_path))
        with operation_lock(config.lock_path, blocking=False):
            with caplog.at_level(logging.ERROR):
                assert command(args) == 1

        assert calls == []
        assert "Another NAS PhotoSync operation is running" in caplog.text

    def test_decorated_command_runs_normally(self, tmp_path):
        """无锁冲突时执行原命令"""
        config = make_config(tmp_path)

        @_locked(blocking=False)
        def command(_args):
            return 9

        assert command(argparse.Namespace(config=str(config.config_path))) == 9

    def test_reconcile_uses_decorator(self, tmp_path):
        """真实维护命令仍受锁装饰器保护"""
        config = make_config(tmp_path)
        args = argparse.Namespace(config=str(config.config_path))
        with (
            patch(
                "nas_photosync.cli.commands.maintenance.get_config",
                return_value=config,
            ),
            patch("nas_photosync.cli.commands.maintenance.setup_logging"),
            patch("nas_photosync.cli.commands.maintenance.build_runtime") as runtime,
        ):
            runtime.return_value.__enter__.return_value = MagicMock()
            runtime.return_value.__exit__.return_value = False
            entered = runtime.return_value.__enter__.return_value
            entered.backend.check_known_host.return_value = False
            assert cmd_reconcile(args) == 1


class TestMaintenanceBranches:
    """维护命令条件分支测试"""

    def test_reconcile_without_missing_files(self, tmp_path):
        """没有缺失文件时不输出省略行"""
        config = make_config(tmp_path)
        runtime = MagicMock()
        runtime.__enter__.return_value = runtime
        runtime.__exit__.return_value = False
        runtime.backend.check_known_host.return_value = True
        runtime.backend.list_files.return_value = []
        runtime.store.status_counts.return_value = {}
        runtime.store.get_missing.return_value = []

        with patch(
            "nas_photosync.cli.commands.maintenance.build_runtime",
            return_value=runtime,
        ):
            assert main(["--config", str(config.config_path), "reconcile"]) == 0

    def test_audit_hash_without_adopt(self, tmp_path):
        """audit --hash 未加 --adopt 时不迁移"""
        config = make_config(tmp_path)
        runtime = MagicMock()
        runtime.__enter__.return_value = runtime
        runtime.__exit__.return_value = False
        runtime.backend.check_known_host.return_value = True
        runtime.store.list_segments.return_value = []
        runtime.backend.hash_files.return_value = {"a.jpg": "hash-a"}
        runtime.store.all_locations.return_value = [{"name": "a.jpg", "hash": "hash-a"}]

        with (
            patch(
                "nas_photosync.cli.commands.maintenance.build_runtime",
                return_value=runtime,
            ),
            patch(
                "nas_photosync.cli.commands.maintenance.adopt_unknown_from_nas"
            ) as adopt_mock,
        ):
            assert main(["--config", str(config.config_path), "audit", "--hash"]) == 0

        adopt_mock.assert_not_called()

    def test_inspect_scans_candidate_mounts(self, tmp_path):
        """未指定路径时扫描候选挂载点"""
        dcim = tmp_path / "DCIM" / "100NZ502"
        dcim.mkdir(parents=True)
        (dcim / "DSC_0001.JPG").write_bytes(b"data")
        config = make_config(tmp_path)

        with patch.object(
            sync_module,
            "list_candidate_volumes",
            return_value=[VolumeInfo(tmp_path, discovery="fs")],
        ):
            assert main(["--config", str(config.config_path), "inspect"]) == 0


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
