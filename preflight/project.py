"""定位 .eprj3 工程（文件夹格式）中的 PCB 文档，只读。

.eprj3 是 JSON 清单；PCB 文档存放在同目录 ``pcb/*.epcb2``，以文件内 PCB 类型 DOCHEAD 的 uuid 对应清单。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path


class ProjectError(Exception):
    pass


@dataclass(frozen=True)
class PcbRef:
    uuid: str
    title: str
    file: Path


_DOCHEAD_RE = re.compile(r"\|\|(\{.*\})\|\s*$")


def _pcb_uuid(epcb: Path) -> str | None:
    """文件中 PCB 类型 DOCHEAD 的 uuid（文件开头可能先有其他类型的 DOCHEAD）。"""
    try:
        with epcb.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if line.startswith('{"type":"DOCHEAD"'):
                    m = _DOCHEAD_RE.search(line)
                    if m:
                        d = json.loads(m.group(1))
                        if d.get("docType") == "PCB":
                            return d.get("uuid")
    except (OSError, ValueError):
        return None
    return None


def list_pcbs(project_file) -> list[PcbRef]:
    pf = Path(project_file)
    try:
        manifest = json.loads(pf.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ProjectError(f"不是可解析的 .eprj3 清单：{pf.name}（.eprj2 等 SQLite 旧格式暂不支持）") from e
    if not isinstance(manifest, dict):
        raise ProjectError("工程清单结构异常")
    declared = (manifest.get("profile") or {}).get("pcbs")
    declared = declared if isinstance(declared, dict) else {}

    by_uuid: dict[str, list[Path]] = {}
    for f in sorted((pf.parent / "pcb").glob("*.epcb2")):
        u = _pcb_uuid(f)
        if u:
            by_uuid.setdefault(u, []).append(f)

    out = []
    for u, files in by_uuid.items():
        if declared and u not in declared:
            continue   # 清单未声明的文件（残留副本）不算
        if len(files) > 1:
            raise ProjectError(f"PCB {u} 对应多个文件：{[x.name for x in files]}")
        title = (declared.get(u) or {}).get("title") or files[0].stem
        out.append(PcbRef(uuid=u, title=title, file=files[0]))
    return sorted(out, key=lambda r: r.title)


def choose_pcb(pcbs: list[PcbRef], selector: str | None = None) -> PcbRef:
    if not pcbs:
        raise ProjectError("工程里没有找到 PCB 文档（pcb/*.epcb2）")
    if selector is None:
        if len(pcbs) > 1:
            raise ProjectError("工程有多个 PCB，请用 --pcb 指定：" + "、".join(p.title for p in pcbs))
        return pcbs[0]
    hits = [p for p in pcbs if selector in (p.uuid, p.title)]
    if len(hits) != 1:
        raise ProjectError(f"找不到唯一匹配 {selector!r} 的 PCB")
    return hits[0]
