"""
runner 外部命令钩子异常隔离测试
"""

from __future__ import annotations

import logging
from unittest.mock import MagicMock

from nas_photosync.app.config import Config
from nas_photosync.app.runner import run
from nas_photosync.core.results import SyncResult, SyncStatus


def _prepare_run(monkeypatch, tmp_path, result):
    """构造隔离的 runner 环境并返回配置与依赖替身"""
    config = Config(config_path=str(tmp_path / "config.yaml"))
    config._config["logging"]["file"] = str(tmp_path / "sync.log")
    deps = MagicMock(host_id="host-1")
    deps.feedback = MagicMock()

    class FakePipeline:
        """返回固定结果的假流水线"""

        def __init__(self, _deps):
            """保存依赖"""

        def run(self, _request):
            """返回预设结果"""
            return result

    monkeypatch.setattr("nas_photosync.app.runner.setup_logging", lambda _config: None)
    monkeypatch.setattr(
        "nas_photosync.app.runner.build_sync_deps", lambda _config: deps
    )
    monkeypatch.setattr("nas_photosync.app.runner.SyncPipeline", FakePipeline)
    return config, deps


def test_hook_exception_does_not_change_sync_result(tmp_path, monkeypatch, caplog):
    """外部钩子抛异常时记录 warning，同步结果与退出码保持不变"""
    config = Config(config_path=str(tmp_path / "config.yaml"))
    config._config["logging"]["file"] = str(tmp_path / "sync.log")
    result = SyncResult(status=SyncStatus.SUCCESS, uploaded=1)
    deps = MagicMock(host_id="host-1")
    deps.feedback = MagicMock()

    class FakePipeline:
        """返回固定结果的假流水线"""

        def __init__(self, _deps):
            """保存依赖"""

        def run(self, _request):
            """返回预设结果"""
            return result

    monkeypatch.setattr("nas_photosync.app.runner.setup_logging", lambda _config: None)
    monkeypatch.setattr(
        "nas_photosync.app.runner.build_sync_deps", lambda _config: deps
    )
    monkeypatch.setattr("nas_photosync.app.runner.SyncPipeline", FakePipeline)

    def broken(*args, **kwargs):
        """模拟钩子调度意外失败"""
        raise RuntimeError("hook crashed")

    monkeypatch.setattr("nas_photosync.app.runner.emit_sync_result_hooks", broken)

    with caplog.at_level(logging.WARNING):
        returned = run(config=config)

    assert returned is result
    deps.feedback.notify_result.assert_called_once_with(result, dry_run=False)
    assert "Failed to execute external hook commands: hook crashed" in caplog.text


def test_result_hook_runs_before_ejected_hook(tmp_path, monkeypatch):
    """实际卸载后先触发结果事件，再触发 ejected 事件"""
    result = SyncResult(
        status=SyncStatus.SUCCESS,
        uploaded=1,
        mount_point=tmp_path / "card",
        ejected=True,
    )
    config, deps = _prepare_run(monkeypatch, tmp_path, result)
    events: list[str] = []

    def record_result(*args, **kwargs):
        """记录结果事件触发"""
        events.append("result")

    def record_ejected(*args, **kwargs):
        """记录 ejected 事件并检查设备名传递"""
        events.append("ejected")
        assert kwargs["device"] == "sda1"
        assert kwargs["host_id"] == "host-1"

    monkeypatch.setattr(
        "nas_photosync.app.runner.emit_sync_result_hooks", record_result
    )
    monkeypatch.setattr("nas_photosync.app.runner.emit_ejected_hooks", record_ejected)

    returned = run(device_name="sda1", config=config)

    assert returned is result
    assert events == ["result", "ejected"]
    deps.feedback.notify_result.assert_called_once_with(result, dry_run=False)


def test_ejected_hook_uses_result_device_when_no_request_device(tmp_path, monkeypatch):
    """未显式传 device_name 时 ejected 事件使用 result.device"""
    result = SyncResult(
        status=SyncStatus.NO_PHOTOS,
        mount_point=tmp_path / "card",
        device="sdb1",
        ejected=True,
    )
    config, _ = _prepare_run(monkeypatch, tmp_path, result)
    ejected = MagicMock()
    monkeypatch.setattr("nas_photosync.app.runner.emit_sync_result_hooks", MagicMock())
    monkeypatch.setattr("nas_photosync.app.runner.emit_ejected_hooks", ejected)

    run(mount_point=tmp_path, config=config)

    assert ejected.call_args.kwargs["device"] == "sdb1"


def test_result_hook_exception_does_not_block_ejected_hook(
    tmp_path, monkeypatch, caplog
):
    """结果钩子异常时仍触发 ejected，且不影响返回结果"""
    result = SyncResult(
        status=SyncStatus.NO_PHOTOS,
        mount_point=tmp_path / "card",
        ejected=True,
    )
    config, _ = _prepare_run(monkeypatch, tmp_path, result)
    ejected = MagicMock()

    def broken(*args, **kwargs):
        """模拟结果钩子调度失败"""
        raise RuntimeError("result hook broke")

    monkeypatch.setattr("nas_photosync.app.runner.emit_sync_result_hooks", broken)
    monkeypatch.setattr("nas_photosync.app.runner.emit_ejected_hooks", ejected)

    with caplog.at_level(logging.WARNING):
        returned = run(config=config)

    assert returned is result
    ejected.assert_called_once()
    assert "Failed to execute external hook commands: result hook broke" in caplog.text


def test_ejected_hook_exception_does_not_change_sync_result(
    tmp_path, monkeypatch, caplog
):
    """ejected 钩子异常只记录 warning，不改变同步结果与退出码"""
    result = SyncResult(
        status=SyncStatus.SUCCESS,
        uploaded=1,
        mount_point=tmp_path / "card",
        ejected=True,
    )
    config, _ = _prepare_run(monkeypatch, tmp_path, result)

    def broken(*args, **kwargs):
        """模拟 ejected 钩子调度失败"""
        raise RuntimeError("ejected hook broke")

    monkeypatch.setattr("nas_photosync.app.runner.emit_sync_result_hooks", MagicMock())
    monkeypatch.setattr("nas_photosync.app.runner.emit_ejected_hooks", broken)

    with caplog.at_level(logging.WARNING):
        returned = run(config=config)

    assert returned is result
    assert returned.exit_code == 0
    assert "Failed to execute external ejected hook commands: ejected hook broke" in (
        caplog.text
    )


def test_no_ejected_hook_when_card_not_ejected(tmp_path, monkeypatch):
    """未实际卸载时不触发 ejected 钩子"""
    result = SyncResult(
        status=SyncStatus.SUCCESS,
        uploaded=1,
        mount_point=tmp_path / "card",
        ejected=False,
    )
    config, _ = _prepare_run(monkeypatch, tmp_path, result)
    ejected = MagicMock()
    monkeypatch.setattr("nas_photosync.app.runner.emit_sync_result_hooks", MagicMock())
    monkeypatch.setattr("nas_photosync.app.runner.emit_ejected_hooks", ejected)

    run(config=config)

    ejected.assert_not_called()
