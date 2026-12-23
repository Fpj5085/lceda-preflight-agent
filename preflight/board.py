"""从 PCB 文档构建统一板模型（毫米），只读。

本模块只读文件，不依赖嘉立创 EDA 运行。文件坐标单位为 mil，统一换算为 mm。
第一批覆盖：层、元件、焊盘网络、走线、过孔、铺铜、板框外接尺寸。
"""
from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .geom import arc_points, rotate
from .records import Document, parse_documents
from .schematic import load_schematic

MIL_TO_MM = 0.0254
POURED_SCALE = 10.0
DEFAULT_SOLDER_EXP_MM = round(2.0 * MIL_TO_MM, 5)
COPPER_TYPES = ("TOP", "BOTTOM", "SIGNAL", "INNER", "PLANE")
OUTLINE_TYPE = "OUTLINE"
SILK_TYPES = {"TOP_SILK": "top", "BOTTOM_SILK": "bottom", "BOT_SILK": "bottom"}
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


def path_rings(path, scale_to_mm: float = MIL_TO_MM) -> list[list[list[float]]]:
    """把嘉立创图元 path 解析为带孔多边形环列表 [[外环顶点], [内环1顶点], ...]（含圆弧离散）。"""
    rings: list[list[list[float]]] = []
    if not isinstance(path, list) or not path:
        return rings
    subs = path if isinstance(path[0], list) else [path]
    for toks in subs:
        if not isinstance(toks, list) or not toks:
            continue
        if toks[0] == "CIRCLE" and len(toks) >= 4 and all(isinstance(v, (int, float)) for v in toks[1:4]):
            cx, cy, radius = float(toks[1]), float(toks[2]), float(toks[3])
            if radius > 0:
                rings.append([
                    [round((cx + radius * math.cos(2.0 * math.pi * k / 32)) * scale_to_mm, 5),
                     round((cy + radius * math.sin(2.0 * math.pi * k / 32)) * scale_to_mm, 5)]
                    for k in range(32)
                ])
            continue
        if toks[0] == "R" and len(toks) >= 7 and all(isinstance(v, (int, float)) for v in toks[1:7]):
            rx, ry, rw, rh, rang, rrad = (float(v) for v in toks[1:7])
            if rw > 0 and rh > 0:
                rrad = max(0.0, min(rrad, rw * 0.5, rh * 0.5))
                pts_r = []
                for ccx, ccy, st in (
                    (rx + rw - rrad, ry - rrad, 0.0),
                    (rx + rrad, ry - rrad, 90.0),
                    (rx + rrad, ry - rh + rrad, 180.0),
                    (rx + rw - rrad, ry - rh + rrad, 270.0),
                ):
                    for k in range(5):
                        a = math.radians(st + k * 90.0 / 4.0)
                        px_, py_ = ccx + rrad * math.cos(a), ccy + rrad * math.sin(a)
                        if rang:
                            dx_, dy_ = rotate(px_ - rx, py_ - ry, rang)
                            px_, py_ = rx + dx_, ry + dy_
                        pts_r.append([round(px_ * scale_to_mm, 5), round(py_ * scale_to_mm, 5)])
                rings.append(pts_r)
            continue
        if len(toks) < 2 or not all(isinstance(v, (int, float)) for v in toks[:2]):
            continue
        cur: list[tuple[float, float]] = [(float(toks[0]), float(toks[1]))]
        i, mode = 2, None
        while i < len(toks):
            t = toks[i]
            if isinstance(t, str):
                mode = t
                i += 1
                continue
            if mode == "L" and i + 1 < len(toks) and isinstance(toks[i + 1], (int, float)):
                cur.append((float(t), float(toks[i + 1])))
                i += 2
            elif mode in ("ARC", "CARC") and i + 2 < len(toks) and all(isinstance(v, (int, float)) for v in toks[i:i + 3]):
                cur.extend(arc_points(cur[-1], (float(toks[i + 1]), float(toks[i + 2])), float(t), n=12))
                i += 3
            else:
                break
        if len(cur) >= 4 and math.hypot(cur[0][0] - cur[-1][0], cur[0][1] - cur[-1][1]) <= 1e-6:
            cur = cur[:-1]
        if len(cur) >= 3:
            rings.append([[round(px_ * scale_to_mm, 5), round(py_ * scale_to_mm, 5)] for px_, py_ in cur])
    return rings


def path_polylines(path, scale_to_mm: float = MIL_TO_MM) -> list[list[list[float]]]:
    """把嘉立创图元 path 解析为折线列表（保留 2 端点开放直线段，供 POURED 热焊盘连接辐条解析）。"""
    lines: list[list[list[float]]] = []
    if not isinstance(path, list) or not path:
        return lines
    subs = path if isinstance(path[0], list) else [path]
    for toks in subs:
        if not isinstance(toks, list) or len(toks) < 2 or not all(isinstance(v, (int, float)) for v in toks[:2]):
            continue
        cur: list[tuple[float, float]] = [(float(toks[0]), float(toks[1]))]
        i, mode = 2, None
        while i < len(toks):
            t = toks[i]
            if isinstance(t, str):
                mode = t
                i += 1
                continue
            if mode == "L" and i + 1 < len(toks) and isinstance(toks[i + 1], (int, float)):
                cur.append((float(t), float(toks[i + 1])))
                i += 2
            elif mode in ("ARC", "CARC") and i + 2 < len(toks) and all(isinstance(v, (int, float)) for v in toks[i:i + 3]):
                cur.extend(arc_points(cur[-1], (float(toks[i + 1]), float(toks[i + 2])), float(t), n=12))
                i += 3
            else:
                break
        if len(cur) >= 2:
            lines.append([[round(px_ * scale_to_mm, 5), round(py_ * scale_to_mm, 5)] for px_, py_ in cur])
    return lines


@dataclass
class Board:
    pcb_uuid: str | None
    copper_layers: dict = field(default_factory=dict)    # 层号 -> 层名
    components: list = field(default_factory=list)
    pad_nets: list = field(default_factory=list)         # 元件焊盘 -> 网络
    pads: list = field(default_factory=list)             # 带世界坐标与尺寸的焊盘几何
    tracks: list = field(default_factory=list)
    vias: list = field(default_factory=list)
    pours: list = field(default_factory=list)
    fills: list = field(default_factory=list)            # 铜层实心 FILL 多边形（无自动避让挖空）
    silk_lines: list = field(default_factory=list)       # 顶/底层丝印线段（用于丝印压焊盘检查）
    outline_bbox_mm: list | None = None                  # [xmin, ymin, xmax, ymax]
    default_solder_exp_mm: float = DEFAULT_SOLDER_EXP_MM # 板级默认贴片阻焊外扩（mm）
    warnings: list = field(default_factory=list)
    schematic: object | None = field(default=None, repr=False, compare=False)

    @property
    def nets(self) -> set:
        s = {p["net"] for p in self.pad_nets if p["net"]}
        s.update(p["net"] for p in self.pads if p.get("net"))
        for coll in (self.tracks, self.vias, self.pours, self.fills):
            s.update(x["net"] for x in coll if x.get("net"))
        return s

    def summary(self) -> dict:
        bb = self.outline_bbox_mm
        return {
            "pcb_uuid": self.pcb_uuid,
            "copper_layers": len(self.copper_layers),
            "components": len(self.components),
            "pads": len(self.pads),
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
        sch = self.schematic
        self.schematic = None
        try:
            d = asdict(self)
        finally:
            self.schematic = sch
        if sch is not None:
            d["schematic"] = {
                "sheet_files": list(getattr(sch, "sheet_files", ())),
                "components": len(getattr(sch, "components", {})),
                "pins": len(getattr(sch, "pins", ())),
            }
        else:
            d["schematic"] = None
        d["copper_layers"] = {str(k): v for k, v in self.copper_layers.items()}
        d["summary"] = self.summary()
        return d


def _place_local(comp: dict, lx: float, ly: float) -> tuple[float, float]:
    """封装局部坐标 (mil) -> 相对元件原点的板坐标偏移 (mil)。底面先翻转局部 Y，再按元件角度逆时针旋转。"""
    if comp.get("layerId") == 2:
        ly = -ly
    return rotate(lx, ly, comp.get("angle") or 0.0)


def _local_angle(comp: dict, ang: float | None) -> float:
    a = ang or 0.0
    ca = comp.get("angle") or 0.0
    return ((ca - a) if comp.get("layerId") == 2 else (ca + a)) % 360.0


def _pad_size_and_hole(p: dict) -> tuple[float, float, float | None, str]:
    """兼容真实 .epcb2 封装 PAD 与简化合成 PAD：返回 (w_mil, h_mil, hole_mil, shape)。"""
    dp = p.get("defaultPad") or {}
    w = dp.get("width") if dp.get("width") is not None else p.get("width")
    h = dp.get("height") if dp.get("height") is not None else p.get("height")
    shape = (dp.get("padType") or p.get("shape") or "RECT").upper()
    if shape == "POLYGON" and not (w and h) and dp.get("path"):
        rr = path_rings(dp.get("path"), 1.0)
        xs = [pt[0] for ring in rr for pt in ring]
        ys = [pt[1] for ring in rr for pt in ring]
        if xs and ys:
            w, h = max(xs) - min(xs), max(ys) - min(ys)
            if round(float(p.get("padAngle") or 0.0)) % 180 == 90:
                w, h = h, w
    hole = p.get("hole")
    hole_d = None
    if isinstance(hole, dict) and hole.get("width"):
        hw = float(hole.get("width") or 0.0)
        hh = float(hole.get("height") or hw)
        hole_d = min(hw, hh)
    elif p.get("holeDiameter") is not None:
        hole_d = float(p["holeDiameter"])
    return float(w or 0.0), float(h or 0.0), hole_d, shape


def _pad_layers(plid: int | None, bottom_comp: bool, has_hole: bool, copper_layers: dict) -> list[str]:
    all_cu = list(copper_layers.values()) or ["Top Layer", "Bottom Layer"]
    if has_hole or plid == 12:
        return all_cu
    if bottom_comp and plid in (1, 2):
        plid = 2 if plid == 1 else 1
    if plid in copper_layers:
        return [copper_layers[plid]]
    return [all_cu[1 if bottom_comp and len(all_cu) > 1 else 0]]


def _pad_solder_exp_mm(p: dict, bottom_side: bool) -> float | None:
    key = "bottomSolderExpansion" if bottom_side else "topSolderExpansion"
    raw = p.get(key)
    if raw is None:
        raw = p.get("solderMaskExpansion")
    if isinstance(raw, (int, float)):
        return mm(raw)
    return None


def build_board(
    pcb: Document,
    footprints: dict[str, Document] | None = None,
    devices: dict[str, Document] | None = None,
) -> Board:
    b = Board(pcb_uuid=pcb.uuid)

    layer_type = {}
    silk_layers: dict[int, str] = {}
    for h, x in pcb.records:
        if h.get("type") == "LAYER" and x:
            lid = _layer_id(h, x)
            if lid is None:
                continue
            lt = x.get("layerType")
            layer_type[lid] = lt
            if x.get("use") and lt in COPPER_TYPES:
                b.copper_layers[lid] = x.get("layerName") or str(lid)
            if lt in SILK_TYPES:
                silk_layers[lid] = SILK_TYPES[lt]
    outline_layers = {i for i, t in layer_type.items() if t == OUTLINE_TYPE}

    # 读取板级默认阻焊外扩规则（若存在）
    for rid, rx in pcb.latest("RULE").items():
        if rid and "solderMaskExpansion" in str(rid) and isinstance(rx, dict):
            rc = rx.get("ruleContext") or {}
            pt_exp = rc.get("padTopExpan")
            if isinstance(pt_exp, (int, float)):
                b.default_solder_exp_mm = mm(pt_exp)

    fps = footprints or {}
    devs = devices or {}
    fp_titles: dict[str, str] = {}
    for fuuid, fdoc in fps.items():
        fmeta = next(iter(fdoc.latest("META").values()), {})
        if fmeta.get("title"):
            fp_titles[fuuid] = str(fmeta["title"])
    dev_meta_map: dict[str, dict] = {}
    for duuid, ddoc in devs.items():
        dmeta = next(iter(ddoc.latest("META").values()), {})
        if dmeta:
            dev_meta_map[duuid] = dmeta

    # 元件与位号 / 封装 / 器件参数（存在 ATTR 记录）
    comps = pcb.latest("COMPONENT")
    comp_attrs: dict[str, dict[str, str]] = {cid: {} for cid in comps}
    for x in pcb.latest("ATTR").values():
        pid = x.get("parentId")
        if pid in comp_attrs and x.get("key"):
            comp_attrs[pid][str(x["key"])] = "" if x.get("value") is None else str(x["value"])

    designator: dict[str, str] = {}
    footprint_id: dict[str, str] = {}
    for cid, c in comps.items():
        ca = comp_attrs[cid]
        ref_val = ca.get("Designator") or None
        fid = ca.get("Footprint") or (ca.get("FootprintName") if ca.get("FootprintName") in fps else None)
        if ref_val:
            designator[cid] = ref_val
        if fid:
            footprint_id[cid] = fid
        dmeta = dev_meta_map.get(ca.get("Device") or "", {})
        dattrs = dmeta.get("attributes") if isinstance(dmeta.get("attributes"), dict) else {}
        val_str = ca.get("Value") or dattrs.get("Value") or ""
        part_str = ca.get("Manufacturer Part") or dattrs.get("Manufacturer Part") or str(dmeta.get("title") or "")
        fp_name = ca.get("Supplier Footprint") or dattrs.get("Supplier Footprint") or fp_titles.get(fid or "", "")
        ctype_str = ca.get("Type") or dattrs.get("Type") or " ".join(str(t) for t in (dmeta.get("tags") or ()))
        desc_str = ca.get("Description") or dattrs.get("Description") or ""
        b.components.append({
            "id": cid,
            "ref": ref_val,
            "x_mm": mm(c.get("x")),
            "y_mm": mm(c.get("y")),
            "angle": c.get("angle"),
            "side": "bottom" if c.get("layerId") == 2 else "top",
            "value": val_str,
            "part": part_str,
            "footprint_name": fp_name,
            "comp_type": ctype_str,
            "description": desc_str,
        })

    # 焊盘网络：PAD_NET 头部 id = ["PAD_NET", 元件id, 焊盘编号, 焊盘图元id]，同 id 以最后一条为准
    pad_net_lookup: dict[tuple[str, str], str | None] = {}
    pad_net_order: list[tuple[str, str]] = []
    for raw_id, x in pcb.latest("PAD_NET").items():
        try:
            _, cid, num, _pid = json.loads(raw_id)
        except (KeyError, ValueError, TypeError):
            continue
        if cid in comps:
            key = (cid, str(num))
            if key not in pad_net_lookup:
                pad_net_order.append(key)
            pad_net_lookup[key] = x.get("padNet") or None
    for cid, num_s in pad_net_order:
        b.pad_nets.append({
            "component": cid,
            "ref": designator.get(cid),
            "pad": num_s,
            "net": pad_net_lookup[(cid, num_s)],
        })

    # 焊盘世界坐标：来自封装文档 PAD（当传入 footprints 时）以及 PCB 文档内独立 PAD
    for cid, c in comps.items():
        fid = footprint_id.get(cid)
        fdoc = fps.get(fid) if fid else None
        if not fdoc:
            continue
        cx, cy = c.get("x"), c.get("y")
        if cx is None or cy is None:
            continue
        bottom = c.get("layerId") == 2
        fp_title = fp_titles.get(fid or "", "")
        for pid_, p in fdoc.latest("PAD").items():
            px, py = p.get("centerX"), p.get("centerY")
            if px is None or py is None:
                continue
            num_raw = p.get("num") if p.get("num") is not None else p.get("padNumber")
            num = "" if num_raw is None else str(num_raw)
            ox, oy = _place_local(c, float(px), float(py))
            wx, wy = mm(float(cx) + ox), mm(float(cy) + oy)
            w_mil, h_mil, hole_mil, shape = _pad_size_and_hole(p)
            has_hole = bool(hole_mil and hole_mil > 0)
            net_val = pad_net_lookup.get((cid, num))
            if net_val is None and p.get("netName"):
                net_val = p.get("netName") or None
            # 封装局部正面为 topSolderExpansion；若器件翻到底面，该贴片焊盘实际位于底面但仍读取封装局部正面阻焊字段
            local_bottom = p.get("layerId") == 2
            b.pads.append({
                "id": f"{cid}:{pid_}", "component": cid, "ref": designator.get(cid), "pad": num,
                "net": net_val, "x_mm": wx, "y_mm": wy,
                "w_mm": mm(w_mil), "h_mm": mm(h_mil),
                "hole_mm": mm(hole_mil) if has_hole else None,
                "plated": (p.get("plated") is not False) if has_hole else None,
                "shape": shape, "angle": _local_angle(c, p.get("padAngle")),
                "layers": _pad_layers(p.get("layerId"), bottom, has_hole, b.copper_layers),
                "side": "bottom" if bottom else "top",
                "solder_exp_mm": _pad_solder_exp_mm(p, local_bottom),
                "footprint_name": fp_title,
            })
        # 封装内丝印折线（层 3 顶丝印 / 层 4 底丝印）
        for rtype in ("LINE", "POLY"):
            for sid_, sx in fdoc.latest(rtype).items():
                slid = sx.get("layerId")
                if slid not in (3, 4):
                    continue
                side = ("bottom" if slid == 3 else "top") if bottom else ("top" if slid == 3 else "bottom")
                if rtype == "LINE":
                    raw_pts = [(sx.get("startX"), sx.get("startY")), (sx.get("endX"), sx.get("endY"))]
                else:
                    raw_pts = path_points(sx.get("path"))
                raw_pts = [(a, b_) for a, b_ in raw_pts if isinstance(a, (int, float)) and isinstance(b_, (int, float))]
                if len(raw_pts) >= 2:
                    wpts = []
                    for a, b_ in raw_pts:
                        ox, oy = _place_local(c, float(a), float(b_))
                        wpts.append([mm(float(cx) + ox), mm(float(cy) + oy)])
                    b.silk_lines.append({"id": f"{cid}:{sid_}", "ref": designator.get(cid), "side": side,
                                         "width_mm": mm(sx.get("width") or 0.0), "points_mm": wpts})

    # PCB 顶层独立 PAD（如无封装引用的单焊盘/测试点）
    for pid_, p in pcb.latest("PAD").items():
        px, py = p.get("centerX"), p.get("centerY")
        if px is None or py is None:
            continue
        w_mil, h_mil, hole_mil, shape = _pad_size_and_hole(p)
        has_hole = bool(hole_mil and hole_mil > 0)
        num_raw = p.get("num") if p.get("num") is not None else p.get("padNumber")
        plid = p.get("layerId")
        is_bot = plid == 2
        b.pads.append({
            "id": pid_, "component": None, "ref": None, "pad": "" if num_raw is None else str(num_raw),
            "net": p.get("netName") or None, "x_mm": mm(px), "y_mm": mm(py),
            "w_mm": mm(w_mil), "h_mm": mm(h_mil),
            "hole_mm": mm(hole_mil) if has_hole else None,
            "plated": (p.get("plated") is not False) if has_hole else None,
            "shape": shape, "angle": float(p.get("padAngle") or 0.0) % 360.0,
            "layers": _pad_layers(plid, False, has_hole, b.copper_layers),
            "side": "bottom" if is_bot else "top",
            "solder_exp_mm": _pad_solder_exp_mm(p, is_bot),
            "footprint_name": "",
        })

    # 走线：铜层上的 LINE；丝印层上的 LINE 也同步记录
    for lid_, x in pcb.latest("LINE").items():
        lid = x.get("layerId")
        if lid in silk_layers:
            x0, y0, x1, y1 = (mm(x.get(k)) for k in ("startX", "startY", "endX", "endY"))
            if None not in (x0, y0, x1, y1):
                b.silk_lines.append({"id": lid_, "ref": None, "side": silk_layers[lid],
                                     "width_mm": mm(x.get("width") or 0.0), "points_mm": [[x0, y0], [x1, y1]]})
            continue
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

    for pid_, x in pcb.latest("POLY").items():
        lid = x.get("layerId")
        if lid in silk_layers:
            pts_raw = path_points(x.get("path"))
            if len(pts_raw) >= 2:
                b.silk_lines.append({"id": pid_, "ref": None, "side": silk_layers[lid],
                                     "width_mm": mm(x.get("width") or 0.0),
                                     "points_mm": [[mm(a), mm(b_)] for a, b_ in pts_raw]})

    for vid, x in pcb.latest("VIA").items():
        b.vias.append({
            "id": vid, "net": x.get("netName") or None,
            "x_mm": mm(x.get("centerX")), "y_mm": mm(x.get("centerY")),
            "drill_mm": mm(x.get("holeDiameter")), "diameter_mm": mm(x.get("viaDiameter")),
        })

    # 已灌铜多边形记录 POURED：头部 id = ["POURED", pour_id]，嘉立创文件单位为 10 mil（0.254 mm），
    # 每个 fill=true 的 path 为 [外环, 挖空内环1, 挖空内环2, ...] 奇偶多边形。
    poured_by_id: dict[str, list[dict]] = {}
    for raw_id, px_body in pcb.latest("POURED").items():
        try:
            parsed = json.loads(raw_id)
            if isinstance(parsed, list) and len(parsed) >= 2:
                poured_by_id[str(parsed[1])] = px_body.get("pourFill") or []
        except (ValueError, TypeError):
            continue

    for pid, x in pcb.latest("POUR").items():
        lid = x.get("layerId")
        out_rings = path_rings(x.get("path"), MIL_TO_MM)
        if out_rings:
            outline_mm = out_rings[0]
        else:
            ppts = path_points(x.get("path"))
            outline_mm = [[mm(a), mm(b_)] for a, b_ in ppts] if len(ppts) >= 3 else []
        ob = None
        if outline_mm:
            oxs = [pt[0] for pt in outline_mm]
            oys = [pt[1] for pt in outline_mm]
            ob = (min(oxs), min(oys), max(oxs), max(oys))

        poured_polys: list[list[list[list[float]]]] = []
        poured_spokes: list[dict] = []
        pf_list = [pf for pf in poured_by_id.get(pid, ()) if isinstance(pf, dict)]
        # 默认按嘉立创 POURED 10-mil 比例换算；若手工合成夹具按 1-mil 编写则由外框包围关系自动识别
        pour_scale = POURED_SCALE * MIL_TO_MM
        if ob is not None and pf_list:
            sample_pts = [
                pt
                for pf in pf_list
                for r_ in (path_rings(pf.get("path"), 1.0) if pf.get("fill") is True else path_polylines(pf.get("path"), 1.0))
                for pt in r_
            ]
            if sample_pts:
                rxs = [pt[0] for pt in sample_pts]
                rys = [pt[1] for pt in sample_pts]
                s10_out = (
                    min(rxs) * pour_scale < ob[0] - 2.0
                    or max(rxs) * pour_scale > ob[2] + 2.0
                    or min(rys) * pour_scale < ob[1] - 2.0
                    or max(rys) * pour_scale > ob[3] + 2.0
                )
                s1_in = (
                    min(rxs) * MIL_TO_MM >= ob[0] - 0.5
                    and max(rxs) * MIL_TO_MM <= ob[2] + 0.5
                    and min(rys) * MIL_TO_MM >= ob[1] - 0.5
                    and max(rys) * MIL_TO_MM <= ob[3] + 0.5
                )
                if s10_out and s1_in:
                    pour_scale = MIL_TO_MM

        for pf in pf_list:
            if pf.get("fill") is True:
                raw_rings = path_rings(pf.get("path"), 1.0)
                if raw_rings:
                    poured_polys.append([
                        [[round(pt[0] * pour_scale, 5), round(pt[1] * pour_scale, 5)] for pt in ring]
                        for ring in raw_rings
                    ])
            elif pf.get("fill") is False and isinstance(pf.get("strokeWidth"), (int, float)) and float(pf["strokeWidth"]) > 0:
                sw_mm = round(float(pf["strokeWidth"]) * pour_scale, 5)
                for pl in path_polylines(pf.get("path"), pour_scale):
                    for k_seg in range(len(pl) - 1):
                        a_pt, b_pt = pl[k_seg], pl[k_seg + 1]
                        if math.hypot(b_pt[0] - a_pt[0], b_pt[1] - a_pt[1]) > MICRO_TRACK_MM:
                            poured_spokes.append({"start_mm": a_pt, "end_mm": b_pt, "width_mm": sw_mm})

        b.pours.append({
            "id": pid,
            "net": x.get("netName") or None,
            "layer": b.copper_layers.get(lid, str(lid)),
            "name": x.get("name"),
            "outline_mm": outline_mm,
            "poured_polygons": poured_polys,
            "poured_spokes": poured_spokes,
        })

    # 铜层实心 FILL 多边形（单位 1 mil，不会自动对异网图元做避让挖空）
    for fid, x in pcb.latest("FILL").items():
        lid = x.get("layerId")
        if lid not in b.copper_layers:
            continue
        if str(x.get("fillStyle") or "SOLID").upper() == "NONE":
            continue
        rings_mm = path_rings(x.get("path"), MIL_TO_MM)
        if rings_mm:
            b.fills.append({
                "id": fid,
                "net": x.get("netName") or None,
                "layer": b.copper_layers[lid],
                "rings_mm": rings_mm,
            })

    # 板框：板框层上的线段与多边形取外接框
    pts = []
    for x in pcb.latest("LINE").values():
        if x.get("layerId") in outline_layers:
            pts += [(x.get("startX"), x.get("startY")), (x.get("endX"), x.get("endY"))]
    for rtype in ("POLY", "FILL"):
        for x in pcb.latest(rtype).values():
            if x.get("layerId") in outline_layers:
                rr = path_rings(x.get("path"), 1.0)
                if rr:
                    pts += [(pt[0], pt[1]) for ring in rr for pt in ring]
                else:
                    pts += path_points(x.get("path"))
    pts = [(px, py) for px, py in pts if isinstance(px, (int, float)) and isinstance(py, (int, float))]
    if pts:
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        b.outline_bbox_mm = [mm(min(xs)), mm(min(ys)), mm(max(xs)), mm(max(ys))]
    else:
        b.warnings.append("未找到板框")
    return b


def load_board(path, project_dir: str | Path | None = None) -> Board:
    """从 .epcb2 文件读取 PCB 文档及全部封装/器件文档，若同工程存在 sch/**/*.esch2 则自动挂载原理图模型。"""
    p = Path(path)
    docs = parse_documents(p)
    pcb = None
    fps: dict[str, Document] = {}
    devs: dict[str, Document] = {}
    for d in docs:
        if d.doc_type == "PCB" and pcb is None:
            pcb = d
        elif d.doc_type == "FOOTPRINT" and d.uuid:
            fps[d.uuid] = d
        elif d.doc_type == "DEVICE" and d.uuid:
            devs[d.uuid] = d
    if pcb is None:
        raise ValueError(f"文件中没有 PCB 文档：{path}")
    board = build_board(pcb, footprints=fps, devices=devs)
    proj_root = Path(project_dir).resolve() if project_dir is not None else (
        p.resolve().parent.parent if p.resolve().parent.name.lower() == "pcb" else p.resolve().parent
    )
    board.schematic = load_schematic(proj_root)
    if board.schematic is not None:
        for w in getattr(board.schematic, "warnings", ()):
            if w not in board.warnings:
                board.warnings.append(w)
    return board
