"""命令行入口。

    python -m preflight inspect <工程.eprj3> [--pcb 名称或uuid] [--json 输出.json]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .board import build_board
from .project import ProjectError, choose_pcb, list_pcbs
from .records import pcb_document


def cmd_inspect(args) -> int:
    try:
        ref = choose_pcb(list_pcbs(args.project), args.pcb)
    except ProjectError as e:
        print(f"错误：{e}", file=sys.stderr)
        return 2
    board = build_board(pcb_document(ref.file))
    summary = {"pcb": ref.title, **board.summary()}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    for w in board.warnings:
        print(f"提示：{w}", file=sys.stderr)
    if args.json:
        Path(args.json).write_text(json.dumps(board.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="preflight", description="立创 EDA 投产前独立审核（只读）")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("inspect", help="读取工程并输出板子概况")
    p.add_argument("project", help=".eprj3 工程文件")
    p.add_argument("--pcb", help="工程有多个 PCB 时指定名称或 uuid")
    p.add_argument("--json", help="把完整板模型写入该 JSON 文件")
    p.set_defaults(func=cmd_inspect)
    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
