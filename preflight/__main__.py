"""命令行入口。

    python -m preflight inspect <工程.eprj3> [--pcb 名称或uuid] [--json 输出.json]
    python -m preflight crosscheck <工程.eprj3> [--pcb 名称或uuid] [--exe lceda-pro路径] [--no-drc]
    python -m preflight check <工程.eprj3> [--pcb 名称或编号] [--process] [--json]
    python -m preflight audit <工程.eprj3> [--pcb 名称或编号] [--out 输出目录] [--json]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import unicodedata
from pathlib import Path

from . import __version__
from . import eda_cli
from .board import build_board, load_board
from .project import ProjectError, choose_pcb, list_pcbs
from .records import pcb_document
from .report import project_sha256, render_markdown_report
from .rules.electrical import _sort_key, run_electrical
from .rules.process import run_process


def cmd_inspect(args) -> int:
    try:
        proj_file = Path(args.project).resolve()
        proj_root = proj_file.parent
        json_out: Path | None = None
        if args.json:
            json_out = Path(args.json).resolve()
            if json_out == proj_root or proj_root in json_out.parents:
                print(f"错误：输出 JSON 文件不能位于原工程目录内：{json_out}", file=sys.stderr)
                return 2
            if json_out.suffix.lower() in (".eprj3", ".epcb2", ".esch2", ".epan2"):
                print(f"错误：拒绝覆盖工程/板图源文件后缀：{json_out}", file=sys.stderr)
                return 2
            if json_out.exists():
                if json_out.is_dir():
                    print(f"错误：输出 JSON 路径是目录：{json_out}", file=sys.stderr)
                    return 2
                for pf_cand in (proj_file, *[f for f in proj_root.rglob("*") if f.is_file()]):
                    try:
                        if os.path.samefile(json_out, pf_cand):
                            print(f"错误：输出 JSON 路径与原工程文件指向同一文件：{json_out}", file=sys.stderr)
                            return 2
                    except OSError:
                        pass
        sha_before = project_sha256(proj_file)
        ref = choose_pcb(list_pcbs(args.project), args.pcb)
    except (ProjectError, OSError) as e:
        print(f"错误：{e}", file=sys.stderr)
        return 2
    board = load_board(ref.file)
    summary = {"pcb": ref.title, **board.summary()}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    for w in board.warnings:
        print(f"提示：{w}", file=sys.stderr)
    if json_out is not None:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(json.dumps(board.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        if project_sha256(proj_file) != sha_before:
            print("错误：原工程文件哈希发生变化！", file=sys.stderr)
            return 12
    return 0


def crosscheck(board, live) -> dict:
    """文件读取 vs 官方实机读取，逐类比对图元 id。微小线段与仅大小写不同的网络名（嘉立创加载时丢弃/合并）归为已知差异。"""
    micro = {t["id"] for t in board.tracks if t.get("micro")}
    live_nets_lower = {n.lower() for n in live.nets}
    case_merged_nets = {n for n in board.nets if n not in set(live.nets) and n.lower() in live_nets_lower}
    pairs = {
        "components": ({c["id"] for c in board.components}, set(live.components)),
        "tracks": ({t["id"] for t in board.tracks}, set(live.tracks)),
        "vias": ({v["id"] for v in board.vias}, set(live.vias)),
        "pours": ({q["id"] for q in board.pours}, set(live.pours)),
        "nets": (board.nets, set(live.nets)),
    }
    out = {}
    for k, (f, l) in pairs.items():
        if k == "tracks":
            known = (f - l) & micro
        elif k == "nets":
            known = (f - l) & case_merged_nets
        else:
            known = set()
        out[k] = {"file": len(f), "live": len(l), "only_in_file": sorted(f - l - known),
                  "only_in_live": sorted(l - f), "known_differences": sorted(known)}
    out["match"] = all(not v["only_in_file"] and not v["only_in_live"] for v in out.values() if isinstance(v, dict))
    return out


def cmd_crosscheck(args) -> int:
    try:
        ref = choose_pcb(list_pcbs(args.project), args.pcb)
        cli = eda_cli.LcedaCli(eda_cli.subprocess_transport(eda_cli.find_exe(args.exe)))
        board = load_board(ref.file)
        live = eda_cli.live_board(args.project, ref.uuid, cli, run_drc=not args.no_drc)
    except (ProjectError, eda_cli.CliError) as e:
        print(f"错误：{e}", file=sys.stderr)
        return 2
    rep = {"pcb": ref.title, **crosscheck(board, live)}
    if live.drc is not None:
        rep["official_drc"] = {"count": len(live.drc), "items": live.drc[:50]}
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0 if rep["match"] else 1


def _disp_width(s: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def format_findings(findings: list[dict]) -> str:
    """中文表格，按 必改 / 风险 / 建议 分组，同组内保持传入顺序。"""
    if not findings:
        return "未发现电气问题"
    rows = []
    for sev in ("必改", "风险", "建议"):
        group = [f for f in findings if f["severity"] == sev]
        if group:
            rows.append([f"{sev} ({len(group)})", "", "", "", "", ""])
        for f in group:
            at = f["at_mm"]
            rows.append([sev, f["rule"], f["message"], " ".join(f["refs"]) or "-",
                         " ".join(f["nets"]) or "-",
                         "-" if at is None else f"({at[0]}, {at[1]})"])
    head = ["级别", "规则", "说明", "位号", "网络", "坐标(mm)"]
    rows = [head] + rows
    widths = [max(_disp_width(r[i]) for r in rows) for i in range(len(head))]
    out = []
    for n, r in enumerate(rows):
        cells = [c + " " * (widths[i] - _disp_width(c)) for i, c in enumerate(r)]
        out.append("  ".join(cells).rstrip())
        if n == 0:
            out.append("  ".join("-" * w for w in widths))
    return "\n".join(out)


def _select_pcb(project, sel):
    pcbs = list_pcbs(project)
    if sel is not None and sel.isdigit():
        idx = int(sel) - 1
        if idx < 0 or idx >= len(pcbs):
            raise ProjectError(f"PCB 编号 {sel} 超出范围（共 {len(pcbs)} 个）")
        return pcbs[idx]
    return choose_pcb(pcbs, sel)


def cmd_check(args) -> int:
    try:
        ref = _select_pcb(args.project, args.pcb)
    except ProjectError as e:
        print(f"错误：{e}", file=sys.stderr)
        return 2
    board = load_board(ref.file)
    findings = run_electrical(board)
    if getattr(args, "process", False):
        findings = sorted(findings + run_process(board), key=_sort_key)
    if args.json:
        counts = {s: sum(1 for f in findings if f["severity"] == s) for s in ("必改", "风险", "建议")}
        print(json.dumps({"pcb": ref.title, "counts": counts, "findings": findings},
                         ensure_ascii=False, indent=2))
    else:
        print(f"PCB：{ref.title}")
        print(format_findings(findings))
    for w in board.warnings:
        print(f"提示：{w}", file=sys.stderr)
    return 1 if any(f["severity"] == "必改" for f in findings) else 0


def cmd_audit(args) -> int:
    try:
        proj_root = Path(args.project).resolve().parent
        if args.out:
            out_dir = Path(args.out).resolve()
            if out_dir == proj_root or proj_root in out_dir.parents:
                print(f"错误：输出目录不能位于原工程目录内：{out_dir}", file=sys.stderr)
                return 2
            if out_dir.exists() and (not out_dir.is_dir() or any(out_dir.iterdir())):
                print(f"错误：输出目录必须不存在或为空：{out_dir}", file=sys.stderr)
                return 2
        else:
            out_dir = None
        sha_before = project_sha256(args.project)
        ref = _select_pcb(args.project, args.pcb)
    except (ProjectError, OSError) as e:
        print(f"错误：{e}", file=sys.stderr)
        return 2
    board = load_board(ref.file)
    findings = sorted(run_electrical(board) + run_process(board), key=_sort_key)
    counts = {s: sum(1 for f in findings if f["severity"] == s) for s in ("必改", "风险", "建议")}
    report_path = None
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        sha_after = project_sha256(args.project)
        unchanged = sha_before == sha_after
        payload = {
            "pcb": ref.title,
            "summary": board.summary(),
            "counts": counts,
            "original_unchanged": unchanged,
            "project_sha256": sha_before,
            "findings": findings,
        }
        report_path = out_dir / "报告.md"
        report_path.write_text(
            render_markdown_report(ref.title, board.summary(), findings, sha_before, sha_after, board.warnings),
            encoding="utf-8",
        )
        (out_dir / "findings.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        # 写出完毕后再次核对原工程哈希，杜绝写入污染原工程
        sha_after = project_sha256(args.project)
        unchanged = sha_before == sha_after
        payload["original_unchanged"] = unchanged
    else:
        sha_after = project_sha256(args.project)
        unchanged = sha_before == sha_after
        payload = {
            "pcb": ref.title,
            "summary": board.summary(),
            "counts": counts,
            "original_unchanged": unchanged,
            "project_sha256": sha_before,
            "findings": findings,
        }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"PCB：{ref.title}")
        print(format_findings(findings) if findings else "未发现电气或工艺问题")
        if report_path:
            print(f"报告已写入 {report_path} · 原工程{'未修改（SHA256 一致）' if unchanged else '哈希异常！'}")
        else:
            print(f"原工程{'未修改（SHA256 一致）' if unchanged else '哈希异常！'}")
    for w in board.warnings:
        print(f"提示：{w}", file=sys.stderr)
    if not unchanged:
        return 12
    return 1 if counts["必改"] > 0 else 0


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
    k = sub.add_parser("check", help="电气规则检查（E1–E8；加 --process 可同时跑 D1–D7 嘉立创工艺检查）")
    k.add_argument("project", help=".eprj3 工程文件")
    k.add_argument("--pcb", help="工程有多个 PCB 时指定名称、uuid 或编号（从 1 开始）")
    k.add_argument("--process", action="store_true", help="同时运行 D1–D7 嘉立创工艺检查")
    k.add_argument("--json", action="store_true", help="输出 JSON")
    k.set_defaults(func=cmd_check)
    au = sub.add_parser("audit", help="离线综合预审（电气 E1–E8 + 工艺 D1–D7），可选输出 报告.md 与 findings.json")
    au.add_argument("project", help=".eprj3 工程文件")
    au.add_argument("--pcb", help="工程有多个 PCB 时指定名称、uuid 或编号（从 1 开始）")
    au.add_argument("--out", help="输出目录（不存在或为空），写入 报告.md 与 findings.json")
    au.add_argument("--json", action="store_true", help="输出 JSON")
    au.set_defaults(func=cmd_audit)
    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
