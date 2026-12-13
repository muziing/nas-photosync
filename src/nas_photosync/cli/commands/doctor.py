"""
诊断命令

运行配置与目标端预检，输出人类可读或 JSON 结果。
"""

from __future__ import annotations

import argparse
import json

from nas_photosync.app.doctor import DOCTOR_ERROR, run_doctor
from nas_photosync.cli.context import get_config
from nas_photosync.core.i18n import tr


def cmd_doctor(args: argparse.Namespace) -> int:
    """执行预检并返回退出码"""
    config = get_config(args)
    report = run_doctor(config, online=not args.offline)

    if args.json:
        print(json.dumps(report, ensure_ascii=True, indent=2))
        return 1 if report["status"] == DOCTOR_ERROR else 0

    print(tr("Doctor: %(status)s", status=report["status"]))
    print(tr("Config: %(path)s", path=report["config"]))
    print(tr("Backend: %(backend)s", backend=report["backend"]))
    for check in report["checks"]:
        print(f"  [{check['status']}] {check['name']}: {check['detail']}")
    return 1 if report["status"] == DOCTOR_ERROR else 0
