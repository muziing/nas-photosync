"""
命令行入口

提供同步、账本、重建、对账、审计、恢复和忽略等子命令。
"""

from __future__ import annotations

import sys

from nas_photosync.cli.parser import build_parser


def main(argv: list[str] | None = None) -> int:
    """CLI 入口"""
    # Windows 旧版控制台可能使用 cp1252；中文帮助输出不应因此抛异常。
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(errors="replace")
            except OSError, ValueError:
                pass

    args_list = list(sys.argv[1:] if argv is None else argv)

    parser = build_parser()
    args = parser.parse_args(args_list)

    if not hasattr(args, "func"):
        if args.command is None:
            # 没有子命令时默认 sync；把全局选项保留在 sync 之前
            args = parser.parse_args([*args_list, "sync"])
        else:
            parser.print_help()
            return 2

    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
