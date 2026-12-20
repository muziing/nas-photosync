"""
watch 控制流外部命令钩子触发测试
"""

from __future__ import annotations

import logging
from unittest.mock import MagicMock

import nas_photosync.app.watch as watch_module
from nas_photosync.app.config import Config
from nas_photosync.app.hooks import (
    HOOK_WATCH_STATUS_CONFIG_ERROR,
    HOOK_WATCH_STATUS_PREFLIGHT_FAILED,
    HOOK_WATCH_STATUS_TIMEOUT,
)


def make_config(tmp_path) -> Config:
    """构造 watch 配置，避免访问真实资源"""
    config = Config(config_path=str(tmp_path / "config.yaml"))
    config._config["destination"]["backend"] = "local"
    config._config["destination"]["local"] = {
        "photos_dir": str(tmp_path / "photos"),
        "ledger_dir": str(tmp_path / "ledger"),
    }
    config._config["feedback"]["sound"]["mode"] = "off"
    config._config["feedback"]["notifications"]["mode"] = "off"
    config._config["state"]["dir"] = str(tmp_path / "state")
    config._config["logging"]["file"] = str(tmp_path / "watch.log")
    return config


def test_timeout_emits_hook_with_structured_status(tmp_path, monkeypatch):
    """等待超时触发 failure 事件，status=watch_timeout、exit_code=3"""
    config = make_config(tmp_path)
    emit = MagicMock()
    now = {"value": 0.0}

    def fake_monotonic():
        """模拟单调时钟"""
        return now["value"]

    def fake_sleep(seconds):
        """推进模拟时钟并使首次等待直接超时"""
        now["value"] += 10.0

    monkeypatch.setattr(watch_module, "emit_watch_failure_hooks", emit)
    monkeypatch.setattr(watch_module, "_monotonic", fake_monotonic)
    monkeypatch.setattr(watch_module, "_sleep", fake_sleep)
    monkeypatch.setattr(watch_module, "list_candidate_mounts", lambda **kwargs: [])

    code = watch_module.watch_once(config, timeout=5, interval=1)

    assert code == 3
    emit.assert_called_once()
    kwargs = emit.call_args.kwargs
    assert kwargs["status"] == HOOK_WATCH_STATUS_TIMEOUT
    assert kwargs["exit_code"] == 3
    assert "5 seconds" in kwargs["detail"]


def test_preflight_failure_emits_hook(tmp_path, monkeypatch):
    """预检失败触发 watch_preflight_failed"""
    config = make_config(tmp_path)
    config._config["destination"]["backend"] = "sftp"
    emit = MagicMock()
    monkeypatch.setattr(watch_module, "emit_watch_failure_hooks", emit)
    monkeypatch.setattr(watch_module, "_check_openssh_commands", lambda: ["ssh"])

    assert watch_module.watch_once(config) == 2

    kwargs = emit.call_args.kwargs
    assert kwargs["status"] == HOOK_WATCH_STATUS_PREFLIGHT_FAILED
    assert kwargs["exit_code"] == 2


def test_argument_error_emits_hook(tmp_path, monkeypatch):
    """watch 参数非法触发 watch_config_error"""
    config = make_config(tmp_path)
    emit = MagicMock()
    monkeypatch.setattr(watch_module, "emit_watch_failure_hooks", emit)

    assert watch_module.watch_once(config, interval=0) == 2

    kwargs = emit.call_args.kwargs
    assert kwargs["status"] == HOOK_WATCH_STATUS_CONFIG_ERROR
    assert kwargs["detail"] == "poll interval must be greater than 0: 0"


def test_hook_exception_does_not_change_watch_exit_code(tmp_path, monkeypatch, caplog):
    """外部钩子异常不影响 watch 退出码"""
    config = make_config(tmp_path)

    def broken(*args, **kwargs):
        """模拟钩子调度失败"""
        raise RuntimeError("boom")

    now = {"value": 0.0}

    def fake_monotonic():
        """模拟单调时钟"""
        return now["value"]

    def fake_sleep(seconds):
        """推进模拟时钟并使首次等待直接超时"""
        now["value"] += 10.0

    monkeypatch.setattr(watch_module, "emit_watch_failure_hooks", broken)
    monkeypatch.setattr(watch_module, "_monotonic", fake_monotonic)
    monkeypatch.setattr(watch_module, "_sleep", fake_sleep)
    monkeypatch.setattr(watch_module, "list_candidate_mounts", lambda **kwargs: [])

    with caplog.at_level(logging.WARNING):
        assert watch_module.watch_once(config, timeout=1, interval=1) == 3

    assert "Failed to emit watch hook event: boom" in caplog.text
