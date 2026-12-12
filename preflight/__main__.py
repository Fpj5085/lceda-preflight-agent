"""命令行入口。

    python -m preflight inspect <工程.eprj3> [--pcb 名称或uuid] [--json 输出.json]
    python -m preflight crosscheck <工程.eprj3> [--pcb 名称或uuid] [--exe lceda-pro路径] [--no-drc]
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
from . import eda_cli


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


def crosscheck(board, live) -> dict:
    """文件读取 vs 官方实机读取，逐类比对图元 id。微小线段（嘉立创加载时丢弃）归为已知差异。"""
    micro = {t["id"] for t in board.tracks if t.get("micro")}
    pairs = {
        "components": ({c["id"] for c in board.components}, set(live.components)),
        "tracks": ({t["id"] for t in board.tracks}, set(live.tracks)),
        "vias": ({v["id"] for v in board.vias}, set(live.vias)),
        "pours": ({q["id"] for q in board.pours}, set(live.pours)),
        "nets": (board.nets, set(live.nets)),
    }
    out = {}
    for k, (f, l) in pairs.items():
        known = (f - l) & micro if k == "tracks" else set()
        out[k] = {"file": len(f), "live": len(l), "only_in_file": sorted(f - l - known),
                  "only_in_live": sorted(l - f), "known_differences": sorted(known)}
    out["match"] = all(not v["only_in_file"] and not v["only_in_live"] for v in out.values() if isinstance(v, dict))
    return out


def cmd_crosscheck(args) -> int:
    try:
        ref = choose_pcb(list_pcbs(args.project), args.pcb)
        cli = eda_cli.LcedaCli(eda_cli.subprocess_transport(eda_cli.find_exe(args.exe)))
        board = build_board(pcb_document(ref.file))
        live = eda_cli.live_board(args.project, ref.uuid, cli, run_drc=not args.no_drc)
    except (ProjectError, eda_cli.CliError) as e:
        print(f"错误：{e}", file=sys.stderr)
        return 2
    rep = {"pcb": ref.title, **crosscheck(board, live)}
    if live.drc is not None:
        rep["official_drc"] = {"count": len(live.drc), "items": live.drc[:50]}
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0 if rep["match"] else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="preflight", description="立创 EDA 投产前独立审核（只读）")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("inspect", help="读取工程并输出板子概况")
    p.add_argument("project", help=".eprj3 工程文件")
    p.add_argument("--pcb", help="工程有多个 PCB 时指定名称或 uuid")
    p.add_argument("--json", help="把完整板模型写入该 JSON 文件")
    p.set_defaults(func=cmd_inspect)
    c = sub.add_parser("crosscheck", help="文件读取与官方 lceda-pro 实机读取逐项对比，并附官方 DRC（在工程副本上进行）")
    c.add_argument("project", help=".eprj3 工程文件")
    c.add_argument("--pcb", help="工程有多个 PCB 时指定名称或 uuid")
    c.add_argument("--exe", help=f"lceda-pro 可执行文件（也可用环境变量 {eda_cli.ENV_EXE}）")
    c.add_argument("--no-drc", action="store_true", help="不跑官方 DRC")
    c.set_defaults(func=cmd_crosscheck)
    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
