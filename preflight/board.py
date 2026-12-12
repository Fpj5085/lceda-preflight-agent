"""从 PCB 文档构建统一板模型（毫米），只读。

本模块只读文件，不依赖嘉立创 EDA 运行。文件坐标单位为 mil，统一换算为 mm。
第一批覆盖：层、元件、焊盘网络、走线、过孔、铺铜、板框外接尺寸。
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field

from .records import Document

MIL_TO_MM = 0.0254
COPPER_TYPES = ("TOP", "BOTTOM", "SIGNAL", "INNER", "PLANE")
OUTLINE_TYPE = "OUTLINE"
# 短于此长度的走线记为"微小线段"：实测嘉立创加载工程时会丢弃这类线头（如 0.1 mil 长的残段），
# 文件里有、编辑器里看不到，往往是手工/自动布线留下的碎线。
MICRO_TRACK_MM = 0.01


def mm(v):
    return None if v is None else round(float(v) * MIL_TO_MM, 5)


def _layer_id(head: dict, body: dict):
    """层号：新工程在主体 layerId，导入工程只在头部 id ``["LAYER",n]`` 里。"""
    lid = body.get("layerId")
    if lid is None:
        try:
            lid = json.loads(head["id"])[1]
        except (KeyError, ValueError, IndexError, TypeError):
            return None
    return lid


def path_points(path) -> list[tuple[float, float]]:
    """从图元 path 中取出顶点（用于外接框）。支持起点 + ``L`` 直线段 + ``ARC`` 圆弧段（角度, x, y）。

    遇到未知段类型时停止该轮廓，避免把参数误当坐标。
    """
    pts: list[tuple[float, float]] = []
    if not isinstance(path, list):
        return pts
    if path and all(isinstance(p, list) for p in path):
        for sub in path:
            pts.extend(path_points(sub))
        return pts
    toks = path
    i, mode = 0, None
    if len(toks) >= 2 and all(isinstance(v, (int, float)) for v in toks[:2]):
        pts.append((toks[0], toks[1]))
        i = 2
    while i < len(toks):
        t = toks[i]
        if isinstance(t, str):
            mode = t
            i += 1
            continue
        if mode == "L" and i + 1 < len(toks) and isinstance(toks[i + 1], (int, float)):
            pts.append((t, toks[i + 1]))
            i += 2
        elif mode in ("ARC", "CARC") and i + 2 < len(toks) and all(isinstance(v, (int, float)) for v in toks[i:i + 3]):
            pts.append((toks[i + 1], toks[i + 2]))
            i += 3
        else:
            break
    return pts


@dataclass
class Board:
    pcb_uuid: str | None
    copper_layers: dict = field(default_factory=dict)    # 层号 -> 层名
    components: list = field(default_factory=list)
    pad_nets: list = field(default_factory=list)         # 元件焊盘 -> 网络
    tracks: list = field(default_factory=list)
    vias: list = field(default_factory=list)
    pours: list = field(default_factory=list)
    outline_bbox_mm: list | None = None                  # [xmin, ymin, xmax, ymax]
    warnings: list = field(default_factory=list)

    @property
    def nets(self) -> set:
        s = {p["net"] for p in self.pad_nets if p["net"]}
        for coll in (self.tracks, self.vias, self.pours):
            s.update(x["net"] for x in coll if x["net"])
        return s

    def summary(self) -> dict:
        bb = self.outline_bbox_mm
        return {
            "pcb_uuid": self.pcb_uuid,
            "copper_layers": len(self.copper_layers),
            "components": len(self.components),
            "tracks": len(self.tracks),
            "track_length_mm": round(sum(t["length_mm"] for t in self.tracks), 2),
            "micro_tracks": sum(1 for t in self.tracks if t.get("micro")),
            "vias": len(self.vias),
            "pours": len(self.pours),
            "nets": len(self.nets),
            "board_size_mm": None if bb is None else [round(bb[2] - bb[0], 2), round(bb[3] - bb[1], 2)],
            "warnings": len(self.warnings),
        }

    def to_dict(self) -> dict:
        d = asdict(self)
        d["copper_layers"] = {str(k): v for k, v in self.copper_layers.items()}
        d["summary"] = self.summary()
        return d


def build_board(pcb: Document) -> Board:
    b = Board(pcb_uuid=pcb.uuid)

    layer_type = {}
    for h, x in pcb.records:
        if h.get("type") == "LAYER" and x:
            lid = _layer_id(h, x)
            if lid is None:
                continue
            layer_type[lid] = x.get("layerType")
            if x.get("use") and x.get("layerType") in COPPER_TYPES:
                b.copper_layers[lid] = x.get("layerName") or str(lid)
    outline_layers = {i for i, t in layer_type.items() if t == OUTLINE_TYPE}

    # 元件与位号（位号存在 ATTR 记录，key = Designator）
    comps = pcb.latest("COMPONENT")
    designator = {}
    for x in pcb.latest("ATTR").values():
        if x.get("key") == "Designator" and x.get("parentId") in comps:
            designator[x["parentId"]] = x.get("value")
    for cid, c in comps.items():
        b.components.append({
            "id": cid, "ref": designator.get(cid),
            "x_mm": mm(c.get("x")), "y_mm": mm(c.get("y")),
            "angle": c.get("angle"),
            "side": "bottom" if c.get("layerId") == 2 else "top",
        })

    # 焊盘网络：PAD_NET 头部 id = ["PAD_NET", 元件id, 焊盘编号, 焊盘图元id]
    for h, x in pcb.records:
        if h.get("type") != "PAD_NET" or not x:
            continue
        try:
            _, cid, num, _pid = json.loads(h["id"])
        except (KeyError, ValueError, TypeError):
            continue
        if cid in comps:
            b.pad_nets.append({"component": cid, "ref": designator.get(cid), "pad": str(num),
                               "net": x.get("padNet") or None})

    # 走线：铜层上的 LINE
    for lid_, x in pcb.latest("LINE").items():
        lid = x.get("layerId")
        if lid not in b.copper_layers:
            continue
        x0, y0, x1, y1 = (mm(x.get(k)) for k in ("startX", "startY", "endX", "endY"))
        if None in (x0, y0, x1, y1):
            b.warnings.append(f"走线 {lid_} 缺少端点坐标")
            continue
        b.tracks.append({
            "id": lid_, "net": x.get("netName") or None, "layer": b.copper_layers[lid],
            "start_mm": [x0, y0], "end_mm": [x1, y1], "width_mm": mm(x.get("width")),
            "length_mm": round(((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5, 5),
        })
        b.tracks[-1]["micro"] = b.tracks[-1]["length_mm"] < MICRO_TRACK_MM

    for vid, x in pcb.latest("VIA").items():
        b.vias.append({
            "id": vid, "net": x.get("netName") or None,
            "x_mm": mm(x.get("centerX")), "y_mm": mm(x.get("centerY")),
            "drill_mm": mm(x.get("holeDiameter")), "diameter_mm": mm(x.get("viaDiameter")),
        })

    for pid, x in pcb.latest("POUR").items():
        lid = x.get("layerId")
        b.pours.append({"id": pid, "net": x.get("netName") or None,
                        "layer": b.copper_layers.get(lid, str(lid)), "name": x.get("name")})

    # 板框：板框层上的线段与多边形取外接框
    pts = []
    for x in pcb.latest("LINE").values():
        if x.get("layerId") in outline_layers:
            pts += [(x.get("startX"), x.get("startY")), (x.get("endX"), x.get("endY"))]
    for rtype in ("POLY", "FILL"):
        for x in pcb.latest(rtype).values():
            if x.get("layerId") in outline_layers:
                pts += path_points(x.get("path"))
    pts = [(px, py) for px, py in pts if isinstance(px, (int, float)) and isinstance(py, (int, float))]
    if pts:
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        b.outline_bbox_mm = [mm(min(xs)), mm(min(ys)), mm(max(xs)), mm(max(ys))]
    else:
        b.warnings.append("未找到板框")
    return b
