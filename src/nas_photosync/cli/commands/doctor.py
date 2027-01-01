"""
诊断命令

运行配置与目标端预检，输出人类可读或 JSON 结果。
"""

from __future__ import annotations

import argparse
import json

from nas_photosync.app.doctor import DOCTOR_ERROR, run_doctor
from nas_photosync.cli.commands.doctor_output import (
    doctor_json_payload,
    format_doctor_human,
)
from nas_photosync.cli.context import get_config


def cmd_doctor(args: argparse.Namespace) -> int:
    """执行预检并返回退出码"""
    config = get_config(args)
    report = run_doctor(config, online=not args.offline)

    if args.json:
        print(
            json.dumps(
                doctor_json_payload(report),
                ensure_ascii=True,
                indent=2,
            )
        )
        return 1 if report["status"] == DOCTOR_ERROR else 0

    for line in format_doctor_human(report):
        print(line)
    return 1 if report["status"] == DOCTOR_ERROR else 0
