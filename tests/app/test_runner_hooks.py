"""
runner 外部命令钩子异常隔离测试
"""

from __future__ import annotations

import logging
from unittest.mock import MagicMock

from nas_photosync.app.config import Config
from nas_photosync.app.runner import run
from nas_photosync.core.results import SyncResult, SyncStatus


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
