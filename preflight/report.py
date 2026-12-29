"""中文 Markdown 审核报告生成与原工程只读哈希校验（仅依赖 Python 标准库）。"""
from __future__ import annotations

import hashlib
from pathlib import Path


def project_sha256(project_file: str | Path) -> str:
    """对工程目录内全部文件按相对路径排序计算整体 SHA256，用于证明原工程未被修改。"""
    root = Path(project_file).resolve().parent
    h = hashlib.sha256()
    for p in sorted(f for f in root.rglob("*") if f.is_file()):
        rel = p.relative_to(root).as_posix().encode("utf-8")
        h.update(rel + b"\0")
        h.update(hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


def render_markdown_report(
    pcb_title: str,
    summary: dict,
    findings: list[dict],
    sha_before: str,
    sha_after: str,
    warnings: list[str] = (),
) -> str:
    counts = {s: sum(1 for f in findings if f["severity"] == s) for s in ("必改", "风险", "建议")}
    unchanged = sha_before == sha_after
    lines = [
        f"# 投产前独立审核报告 — {pcb_title}",
        "",
        "> **适用边界**：本报告基于离线文件级几何与规则检查，不替代打样上电测试、SI/PI 仿真或板厂最终工艺签核。",
        "",
        "## 1. 板子概况",
        "",
        f"- 铜层数：{summary.get('copper_layers')} · 元件：{summary.get('components')} · 焊盘：{summary.get('pads', 0)} · "
        f"走线：{summary.get('tracks')}（总长 {summary.get('track_length_mm')} mm） · 过孔：{summary.get('vias')} · "
        f"铺铜：{summary.get('pours')} · 网络：{summary.get('nets')}",
        f"- 板框尺寸：{summary.get('board_size_mm') or '未知'} mm",
        f"- 审核汇总：**必改 {counts['必改']}** · **风险 {counts['风险']}** · **建议 {counts['建议']}**",
        f"- 只读校验：{'原工程未修改（SHA256 一致）' if unchanged else '警告：原工程哈希发生变化！'}（`{sha_before[:16]}...`）",
        "",
        "## 2. 问题清单",
        "",
    ]
    if not findings:
        lines.append("未发现电气或基础工艺问题。")
    else:
        for sev in ("必改", "风险", "建议"):
            group = [f for f in findings if f["severity"] == sev]
            if not group:
                continue
            lines.append(f"### {sev} ({len(group)})")
            lines.append("")
            lines.append("| 规则 | 说明 | 位号 | 网络 | 坐标 (mm) |")
            lines.append("|---|---|---|---|---|")
            def _cell(s: str) -> str:
                return str(s).replace("\r", " ").replace("\n", " ").replace("|", "\\|")

            for f in group:
                at = "-" if f["at_mm"] is None else f"({f['at_mm'][0]}, {f['at_mm'][1]})"
                refs = " ".join(f["refs"]) or "-"
                nets = " ".join(f["nets"]) or "-"
                lines.append(f"| `{_cell(f['rule'])}` | {_cell(f['message'])} | {_cell(refs)} | {_cell(nets)} | {_cell(at)} |")
            lines.append("")
    if warnings:
        lines.append("## 3. 读板提示")
        lines.append("")
        for w in warnings:
            lines.append(f"- {w}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
