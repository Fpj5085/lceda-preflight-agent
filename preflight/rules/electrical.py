"""电气规则检查，只依赖标准库，输入是 ``build_board()`` / ``load_board()`` 得到的 Board。

每条发现是一个 dict：rule、severity（必改 / 风险 / 建议）、message（中文）、
refs（位号列表）、nets（网络名列表）、at_mm（[x, y] 毫米，没有坐标时为 None）。

E1 单点网络：网络只连了 1 个焊盘，且没有走线、过孔、铺铜接到它。
E2 未接网络的焊盘：≥2 个焊盘的器件里有焊盘没有网络，只列出来供复核。
E3 网络名异常：自动生成的名字；两个网络名只有大小写不同（必改）；或仅差下划线/连字符（风险）。
E4 孤立铜：走线、过孔所属的网络在任何焊盘上都不存在。
E5 物理断网：同一网络 ≥2 个带几何坐标的焊盘在铜皮连通图上分成 ≥2 组（必改）。
E6 跨网短路：同铜层上不同网络的走线、过孔、焊盘以及实心铺铜（POURED / FILL，扣除避让挖空内环）发生物理重叠（必改）。
E7 原理图与图板一致性：检出 .esch2 原理图未连且未标 NC 的悬空引脚（风险），以及原理图与 PCB 焊盘网表/元件不同步（必改）。
E8 电源与接口器件语义风险：检出 AMS1117/LM1117 输出仅挂纯小容量陶瓷电容振荡风险，以及 USB Type-C VBUS 直挂总电容 > 10.5 μF 浪涌风险（风险）。
"""
from __future__ import annotations

import math
import re
from collections import defaultdict

from ..geom import (
    GridIndex,
    pad_bbox,
    pad_pad_dist,
    point_pad_dist,
    point_poly_dist,
    point_seg_dist,
    rings_bbox,
    rings_overlap_pad,
    rings_overlap_rings,
    rings_overlap_track,
    rings_overlap_via,
    rings_touch_pad,
    rings_touch_point,
    rings_touch_rings,
    rings_touch_seg,
    rings_touch_via,
    seg_pad_dist,
    seg_poly_dist,
    seg_seg_closest_midpoint,
    seg_seg_dist,
)
from ..schematic import is_high_esr_cap_text, parse_capacitance_uf, parse_resistance_ohm

SEV_MUST, SEV_RISK, SEV_HINT = "必改", "风险", "建议"
SEVERITY_ORDER = {SEV_MUST: 0, SEV_RISK: 1, SEV_HINT: 2}
AUTO_NET_PREFIXES = ("Net-(", "$", "N$")
# KiCad 给每个没连线的引脚起名 unconnected-(...)：这是"有意不接"，按无网络处理（归入 E2 复核），不算单点网络或怪名
NC_NET_PREFIX = "unconnected-"
# 连通接触容差（mm）：覆盖 mil→mm 舍入与微米级偏移
TOUCH_TOL_MM = 0.05
# 铺铜花焊盘（thermal relief）开口近似容差（mm）：纯文件无花焊盘辐条记录时的保守连通判据
POUR_RELIEF_MM = 0.65
# 跨网短路判定留 0.005 mm 浮点容差，避免刚好贴边误判
SHORT_TOL_MM = 0.005

_SEP_RE = re.compile(r"[_-]+")


def _net(p: dict):
    n = p.get("net")
    return None if (not n or str(n).startswith(NC_NET_PREFIX)) else str(n)


def _ref(pad: dict) -> str:
    return pad.get("ref") or (f"<{pad['component']}>" if pad.get("component") else "<PAD>")


def _finding(rule, severity, message, refs=(), nets=(), at_mm=None) -> dict:
    return {"rule": rule, "severity": severity, "message": message,
            "refs": sorted({r for r in refs if r}), "nets": list(nets), "at_mm": at_mm}


def _sort_key(f: dict):
    at = f["at_mm"] or []
    return (f["rule"], f["nets"], SEVERITY_ORDER[f["severity"]], f["refs"], list(at), f["message"])


_CLASSIC_1117_RE = re.compile(r"(?:^|[^A-Za-z0-9])(?:AMS|LM|LD|NCP|AZ|SPX|UP)?1117(?:$|[^0-9])", re.IGNORECASE)
_MLCC_STABLE_1117_RE = re.compile(r"TLV1117LV", re.IGNORECASE)
_USBC_RE = re.compile(r"(type[-_ ]?c|usb[-_ ]?c|usbc)", re.IGNORECASE)
_GND_LIKE_RE = re.compile(r"(?:^|[_-])(?:P?GND|AGND|DGND|VSS|0V|COM)(?:$|[_-]|[0-9]+$)", re.IGNORECASE)
_VBUS_NET_RE = re.compile(r"^(?:USB[_-]?)?VBUS", re.IGNORECASE)
_USBC_VBUS_LIMIT_UF = 10.5


def _poly_item_overlap(rings: list, other_kind: str, other_data: dict) -> list[float] | None:
    """检查带孔多边形铜区（POURED / FILL）与另一图元是否真实物理重叠。"""
    if other_kind == "pad":
        return rings_overlap_pad(rings, other_data, SHORT_TOL_MM)
    if other_kind == "track":
        hw = (other_data.get("width_mm") or 0.0) * 0.5
        return rings_overlap_track(rings, other_data["start_mm"], other_data["end_mm"], hw, SHORT_TOL_MM)
    if other_kind == "via":
        r = (other_data.get("diameter_mm") or 0.0) * 0.5
        return rings_overlap_via(rings, other_data["x_mm"], other_data["y_mm"], r, SHORT_TOL_MM)
    if other_kind in ("pour", "fill"):
        return rings_overlap_rings(rings, other_data["rings_mm"], SHORT_TOL_MM)
    return None


def broken_net_pad_groups(board, tracks: list[dict] | None = None) -> dict[str, list[list[dict]]]:
    """返回所有物理断网（连通分量 ≥ 2）的 ``{net: [焊盘组1, 焊盘组2, ...]}``，按组大小降序排列。"""
    if tracks is None:
        tracks = [t for t in getattr(board, "tracks", ()) if not t.get("micro")]
    pads = [p for p in getattr(board, "pads", ()) if _net(p) and p.get("x_mm") is not None and p.get("y_mm") is not None]
    if not pads:
        return {}
    all_layers = set(board.copper_layers.values()) or {"Top Layer", "Bottom Layer"}

    # 按网络归类铜图元
    by_net: dict[str, list[dict]] = defaultdict(list)
    for p in pads:
        by_net[_net(p)].append({"kind": "pad", "layers": set(p.get("layers") or all_layers), "data": p})
    for t in tracks:
        n = _net(t)
        if n and n in by_net:
            by_net[n].append({"kind": "track", "layers": {t["layer"]}, "data": t})
    for v in board.vias:
        n = _net(v)
        if n and n in by_net and v.get("x_mm") is not None and v.get("y_mm") is not None:
            by_net[n].append({"kind": "via", "layers": set(all_layers), "data": v})
    for q in board.pours:
        n = _net(q)
        if not n or n not in by_net:
            continue
        ppolys = q.get("poured_polygons") or ()
        if ppolys:
            for rings in ppolys:
                if rings:
                    by_net[n].append({"kind": "poured", "layers": {q["layer"]}, "data": {"rings_mm": rings}})
            for sp in q.get("poured_spokes") or ():
                by_net[n].append({"kind": "track", "layers": {q["layer"]}, "data": sp})
        elif len(q.get("outline_mm") or ()) >= 3:
            by_net[n].append({"kind": "pour", "layers": {q["layer"]}, "data": q})
    for fl in getattr(board, "fills", ()):
        n = _net(fl)
        if n and n in by_net and fl.get("rings_mm"):
            by_net[n].append({"kind": "fill", "layers": {fl["layer"]}, "data": fl})

    def _bbox(item: dict) -> tuple[float, float, float, float]:
        k, d = item["kind"], item["data"]
        if k == "pad":
            return pad_bbox(d)
        if k == "track":
            hw = max((d.get("width_mm") or 0.0) * 0.5, 0.01)
            x0, y0 = d["start_mm"]
            x1, y1 = d["end_mm"]
            return min(x0, x1) - hw, min(y0, y1) - hw, max(x0, x1) + hw, max(y0, y1) + hw
        if k == "via":
            r = max((d.get("diameter_mm") or 0.0) * 0.5, 0.05)
            return d["x_mm"] - r, d["y_mm"] - r, d["x_mm"] + r, d["y_mm"] + r
        if k in ("poured", "fill"):
            return rings_bbox(d["rings_mm"])
        ring = d["outline_mm"]
        xs = [pt[0] for pt in ring]
        ys = [pt[1] for pt in ring]
        return min(xs), min(ys), max(xs), max(ys)

    def _connected(a: dict, b: dict) -> bool:
        if not (a["layers"] & b["layers"]):
            return False
        ka, kb = a["kind"], b["kind"]
        da, db = a["data"], b["data"]
        if ka in ("poured", "fill") and kb not in ("poured", "fill"):
            ka, kb, da, db = kb, ka, db, da
        if kb in ("poured", "fill"):
            rings = db["rings_mm"]
            # 已灌铜 POURED 的花焊盘辐条已由 board.py 单独提取为 poured_spokes，故 POURED 与实心 FILL 均严格按真实铜接触判通（挖空洞内无辐条孤立焊盘绝不误判连通）
            if ka == "pad":
                return rings_touch_pad(rings, da, TOUCH_TOL_MM)
            if ka == "via":
                return rings_touch_via(rings, da["x_mm"], da["y_mm"], (da.get("diameter_mm") or 0.0) * 0.5, TOUCH_TOL_MM)
            if ka == "track":
                return rings_touch_seg(da["start_mm"], da["end_mm"], rings, TOUCH_TOL_MM + (da.get("width_mm") or 0.0) * 0.5)
            if ka in ("poured", "fill"):
                return rings_touch_rings(da["rings_mm"], rings, TOUCH_TOL_MM)
            if ka == "pour":
                ring_a = da["outline_mm"]
                return any(rings_touch_point(pt[0], pt[1], rings, TOUCH_TOL_MM) for pt in ring_a)
        # 统一顺序：未灌铜外框 pour 放在 b
        if ka == "pour" and kb != "pour":
            ka, kb, da, db = kb, ka, db, da
        if kb == "pour":
            ring = db["outline_mm"]
            if ka == "pad":
                return point_poly_dist(da["x_mm"], da["y_mm"], ring) <= POUR_RELIEF_MM + max(da.get("w_mm") or 0.0, da.get("h_mm") or 0.0) * 0.5
            if ka == "via":
                return point_poly_dist(da["x_mm"], da["y_mm"], ring) <= POUR_RELIEF_MM + (da.get("diameter_mm") or 0.0) * 0.5
            if ka == "track":
                return seg_poly_dist(da["start_mm"], da["end_mm"], ring) <= TOUCH_TOL_MM + (da.get("width_mm") or 0.0) * 0.5
            if ka == "pour":
                ring_a = da["outline_mm"]
                if any(point_poly_dist(pt[0], pt[1], ring) <= TOUCH_TOL_MM for pt in ring_a):
                    return True
                if any(point_poly_dist(pt[0], pt[1], ring_a) <= TOUCH_TOL_MM for pt in ring):
                    return True
                return any(seg_poly_dist(ring_a[k - 1], ring_a[k], ring) <= TOUCH_TOL_MM for k in range(len(ring_a)))
        if ka == "track" and kb == "track":
            r = ((da.get("width_mm") or 0.0) + (db.get("width_mm") or 0.0)) * 0.5 + TOUCH_TOL_MM
            return seg_seg_dist(da["start_mm"], da["end_mm"], db["start_mm"], db["end_mm"]) <= r
        if ka == "via" and kb == "via":
            r = ((da.get("diameter_mm") or 0.0) + (db.get("diameter_mm") or 0.0)) * 0.5 + TOUCH_TOL_MM
            return math.hypot(da["x_mm"] - db["x_mm"], da["y_mm"] - db["y_mm"]) <= r
        if ka == "pad" and kb == "pad":
            return pad_pad_dist(da, db) <= TOUCH_TOL_MM
        # 混合对：track-via / track-pad / pad-via
        pair = {ka: da, kb: db}
        if "track" in pair and "via" in pair:
            t, v = pair["track"], pair["via"]
            r = ((t.get("width_mm") or 0.0) + (v.get("diameter_mm") or 0.0)) * 0.5 + TOUCH_TOL_MM
            return point_seg_dist(v["x_mm"], v["y_mm"], t["start_mm"][0], t["start_mm"][1], t["end_mm"][0], t["end_mm"][1]) <= r
        if "track" in pair and "pad" in pair:
            t, p = pair["track"], pair["pad"]
            r = (t.get("width_mm") or 0.0) * 0.5 + TOUCH_TOL_MM
            return seg_pad_dist(t["start_mm"], t["end_mm"], p) <= r
        if "pad" in pair and "via" in pair:
            p, v = pair["pad"], pair["via"]
            r = (v.get("diameter_mm") or 0.0) * 0.5 + TOUCH_TOL_MM
            return point_pad_dist(v["x_mm"], v["y_mm"], p) <= r
        return False

    broken: dict[str, list[list[dict]]] = {}
    for net, items in sorted(by_net.items()):
        pad_idxs = [i for i, it in enumerate(items) if it["kind"] == "pad"]
        if len(pad_idxs) < 2:
            continue
        parent = list(range(len(items)))

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        grid = GridIndex(cell_mm=2.5)
        bboxes = [_bbox(it) for it in items]
        for i, bb in enumerate(bboxes):
            grid.insert(i, bb)

        has_unpoured = any(it["kind"] == "pour" for it in items)
        for i, it in enumerate(items):
            x0, y0, x1, y1 = bboxes[i]
            pad_buf = POUR_RELIEF_MM if (has_unpoured and it["kind"] in ("pad", "via", "pour")) else TOUCH_TOL_MM + 0.05
            for j in grid.query((x0 - pad_buf, y0 - pad_buf, x1 + pad_buf, y1 + pad_buf)):
                if j <= i:
                    continue
                if find(i) == find(j):
                    continue
                if _connected(it, items[j]):
                    parent[find(i)] = find(j)

        groups_map: dict[int, list[dict]] = defaultdict(list)
        for i in pad_idxs:
            groups_map[find(i)].append(items[i]["data"])

        # 同一元件同编号焊盘（如轻触开关内部短接的两个 1 脚）按同一引脚合并；独立板级焊盘（component 为空）绝不合并
        groups = list(groups_map.values())
        merged = True
        while merged and len(groups) > 1:
            merged = False
            for a in range(len(groups)):
                keys_a = {(p["component"], p["pad"]) for p in groups[a] if p.get("component")}
                if not keys_a:
                    continue
                for b in range(a + 1, len(groups)):
                    keys_b = {(p["component"], p["pad"]) for p in groups[b] if p.get("component")}
                    if keys_a & keys_b:
                        groups[a] = groups[a] + groups.pop(b)
                        merged = True
                        break
                if merged:
                    break

        if len(groups) > 1:
            groups.sort(key=lambda g: (-len(g), sorted(f"{_ref(p)}.{p['pad']}" for p in g)))
            broken[net] = groups
    return broken


def _check_broken_nets(board, tracks: list[dict]) -> list[dict]:
    """E5 物理断网：仅对拥有 ≥2 个带几何坐标焊盘的网络构建连通图。"""
    out = []
    for net, groups in broken_net_pad_groups(board, tracks).items():
        total_pads = sum(len(g) for g in groups)
        group_strs = []
        for g in groups[:4]:
            labels = sorted({f"{_ref(p)}.{p['pad']}" for p in g})
            group_strs.append("/".join(labels[:4]) + (f"等{len(labels)}脚" if len(labels) > 4 else ""))
        anchor = sorted(groups[-1], key=lambda p: (f"{_ref(p)}.{p['pad']}", p["x_mm"], p["y_mm"]))[0]
        all_refs = [_ref(p) for g in groups for p in g]
        out.append(_finding(
            "E5", SEV_MUST,
            f"网络 {net} 的 {total_pads} 个焊盘在铜皮上断成 {len(groups)} 组未连通："
            + " ←×→ ".join(group_strs),
            refs=all_refs, nets=[net],
            at_mm=[round(anchor["x_mm"], 3), round(anchor["y_mm"], 3)],
        ))
    return out


def _check_shorts(board, tracks: list[dict]) -> list[dict]:
    """E6 跨网短路：检查同铜层上不同网络的走线/过孔/焊盘以及实心铺铜（POURED / FILL，扣除挖空内环）物理重叠。"""
    all_layers = set(board.copper_layers.values()) or {"Top Layer", "Bottom Layer"}
    items: list[dict] = []
    for t in tracks:
        n = _net(t)
        if not n:
            continue
        hw = max((t.get("width_mm") or 0.0) * 0.5, 0.005)
        x0, y0 = t["start_mm"]
        x1, y1 = t["end_mm"]
        items.append({
            "kind": "track", "net": n, "layers": {t["layer"]}, "ref": None, "data": t,
            "bbox": (min(x0, x1) - hw, min(y0, y1) - hw, max(x0, x1) + hw, max(y0, y1) + hw),
        })
    for v in board.vias:
        n = _net(v)
        if not n or v.get("x_mm") is None or v.get("y_mm") is None:
            continue
        r = max((v.get("diameter_mm") or 0.0) * 0.5, 0.05)
        items.append({
            "kind": "via", "net": n, "layers": set(all_layers), "ref": None, "data": v,
            "bbox": (v["x_mm"] - r, v["y_mm"] - r, v["x_mm"] + r, v["y_mm"] + r),
        })
    for p in getattr(board, "pads", ()):
        n = _net(p)
        if not n or p.get("x_mm") is None or p.get("y_mm") is None:
            continue
        items.append({
            "kind": "pad", "net": n, "layers": set(p.get("layers") or all_layers), "ref": p.get("ref"), "data": p,
            "bbox": pad_bbox(p),
        })
    unnetted_polys: list[dict] = []
    for q in getattr(board, "pours", ()):
        n = _net(q)
        for rings in q.get("poured_polygons") or ():
            if not rings:
                continue
            if n:
                items.append({
                    "kind": "pour", "net": n, "layers": {q["layer"]}, "ref": None,
                    "data": {"id": q.get("id"), "name": q.get("name"), "rings_mm": rings},
                    "bbox": rings_bbox(rings),
                })
            else:
                unnetted_polys.append({"layer": q["layer"], "rings_mm": rings, "bbox": rings_bbox(rings), "label": "铺铜"})
        if n:
            for sp in q.get("poured_spokes") or ():
                hw = max((sp.get("width_mm") or 0.0) * 0.5, 0.005)
                sx0, sy0 = sp["start_mm"]
                sx1, sy1 = sp["end_mm"]
                items.append({
                    "kind": "track", "net": n, "layers": {q["layer"]}, "ref": None, "data": sp,
                    "bbox": (min(sx0, sx1) - hw, min(sy0, sy1) - hw, max(sx0, sx1) + hw, max(sy0, sy1) + hw),
                })
    for fl in getattr(board, "fills", ()):
        rings = fl.get("rings_mm") or ()
        if not rings:
            continue
        n = _net(fl)
        if n:
            items.append({
                "kind": "fill", "net": n, "layers": {fl["layer"]}, "ref": None,
                "data": fl, "bbox": rings_bbox(rings),
            })
        else:
            unnetted_polys.append({"layer": fl["layer"], "rings_mm": rings, "bbox": rings_bbox(rings), "label": "实心铜皮"})

    if len(items) < 2:
        return []

    grid = GridIndex(cell_mm=2.5)
    for i, it in enumerate(items):
        grid.insert(i, it["bbox"])

    seen_idx: dict[tuple, int] = {}
    out: list[dict] = []
    kind_cn = {"track": "走线", "via": "过孔", "pad": "焊盘", "pour": "铺铜", "fill": "实心铜皮"}

    for i, a in enumerate(items):
        for j in grid.query(a["bbox"]):
            if j <= i:
                continue
            b = items[j]
            if a["net"] == b["net"]:
                continue
            shared = sorted(a["layers"] & b["layers"])
            if not shared:
                continue
            ka, kb, da, db = a["kind"], b["kind"], a["data"], b["data"]
            hit = False
            loc = None
            if ka in ("pour", "fill"):
                loc = _poly_item_overlap(da["rings_mm"], kb, db)
                hit = loc is not None
            elif kb in ("pour", "fill"):
                loc = _poly_item_overlap(db["rings_mm"], ka, da)
                hit = loc is not None
            elif ka == "track" and kb == "track":
                thresh = ((da.get("width_mm") or 0.0) + (db.get("width_mm") or 0.0)) * 0.5 - SHORT_TOL_MM
                if thresh > 0 and seg_seg_dist(da["start_mm"], da["end_mm"], db["start_mm"], db["end_mm"]) < thresh:
                    hit = True
                    loc = seg_seg_closest_midpoint(da["start_mm"], da["end_mm"], db["start_mm"], db["end_mm"])
            elif ka == "via" and kb == "via":
                thresh = ((da.get("diameter_mm") or 0.0) + (db.get("diameter_mm") or 0.0)) * 0.5 - SHORT_TOL_MM
                if thresh > 0 and math.hypot(da["x_mm"] - db["x_mm"], da["y_mm"] - db["y_mm"]) < thresh:
                    hit = True
                    loc = [round((da["x_mm"] + db["x_mm"]) * 0.5, 3), round((da["y_mm"] + db["y_mm"]) * 0.5, 3)]
            elif ka == "pad" and kb == "pad":
                if pad_pad_dist(da, db) <= 0.0:
                    hit = True
                    loc = [round((da["x_mm"] + db["x_mm"]) * 0.5, 3), round((da["y_mm"] + db["y_mm"]) * 0.5, 3)]
            else:
                pair = {ka: da, kb: db}
                if "track" in pair and "via" in pair:
                    t, v = pair["track"], pair["via"]
                    thresh = ((t.get("width_mm") or 0.0) + (v.get("diameter_mm") or 0.0)) * 0.5 - SHORT_TOL_MM
                    if thresh > 0 and point_seg_dist(v["x_mm"], v["y_mm"], t["start_mm"][0], t["start_mm"][1], t["end_mm"][0], t["end_mm"][1]) < thresh:
                        hit = True
                        loc = [round(v["x_mm"], 3), round(v["y_mm"], 3)]
                elif "track" in pair and "pad" in pair:
                    t, p = pair["track"], pair["pad"]
                    thresh = (t.get("width_mm") or 0.0) * 0.5 - SHORT_TOL_MM
                    if thresh > 0 and seg_pad_dist(t["start_mm"], t["end_mm"], p) < thresh:
                        hit = True
                        loc = [round(p["x_mm"], 3), round(p["y_mm"], 3)]
                elif "pad" in pair and "via" in pair:
                    p, v = pair["pad"], pair["via"]
                    thresh = (v.get("diameter_mm") or 0.0) * 0.5 - SHORT_TOL_MM
                    if thresh > 0 and point_pad_dist(v["x_mm"], v["y_mm"], p) < thresh:
                        hit = True
                        loc = [round(v["x_mm"], 3), round(v["y_mm"], 3)]
            if not hit or loc is None:
                continue
            nets = sorted([a["net"], b["net"]])
            dedup = (tuple(nets), shared[0], round(loc[0], 1), round(loc[1], 1))
            refs = [r for r in (a["ref"], b["ref"]) if r]
            if dedup in seen_idx:
                if refs:
                    prev = out[seen_idx[dedup]]
                    prev["refs"] = sorted(set(prev["refs"]) | set(refs))
                continue
            seen_idx[dedup] = len(out)
            out.append(_finding(
                "E6", SEV_MUST,
                f"层 {shared[0]} 上网络 {nets[0]} 与 {nets[1]} 发生物理短路（{kind_cn[ka]}与{kind_cn[kb]}重叠）",
                refs=refs, nets=nets, at_mm=loc,
            ))

    # 无网络实心 FILL 或无网络已灌铜 POURED 若同时桥接 ≥2 个不同网络，同样构成跨网短路
    for ufl in unnetted_polys:
        bridged: dict[str, tuple[list[float], str | None]] = {}
        for idx in grid.query(ufl["bbox"]):
            it = items[idx]
            if ufl["layer"] not in it["layers"]:
                continue
            loc = _poly_item_overlap(ufl["rings_mm"], it["kind"], it["data"])
            if loc is not None and it["net"] not in bridged:
                bridged[it["net"]] = (loc, it["ref"])
        if len(bridged) >= 2:
            nets = sorted(bridged)
            loc0 = bridged[nets[0]][0]
            dedup = (tuple(nets), ufl["layer"], round(loc0[0], 1), round(loc0[1], 1))
            refs = [bridged[n][1] for n in nets if bridged[n][1]]
            if dedup not in seen_idx:
                seen_idx[dedup] = len(out)
                out.append(_finding(
                    "E6", SEV_MUST,
                    f"层 {ufl['layer']} 上无网络{ufl.get('label', '实心铜皮')}同时与网络 {'、'.join(nets)} 重叠造成桥接短路",
                    refs=refs, nets=nets, at_mm=loc0,
                ))
    return out


def _check_schematic_consistency(
    board,
    schematic,
    ref_pad_xy: dict[tuple[str, str], list[float]],
    comp_xy: dict[str, list[float]],
) -> list[dict]:
    """E7 原理图未连悬空引脚（风险）与图板焊盘网表交叉核对（必改）。"""
    if schematic is None:
        return []
    out: list[dict] = []
    has_pcb_content = bool(board.components or getattr(board, "pads", ()) or board.pad_nets)
    pcb_refs = {c["ref"] for c in board.components if c.get("ref")}

    pcb_pad_net: dict[tuple[str, str], str | None] = {}
    for p in getattr(board, "pads", ()):
        if p.get("ref") and p.get("pad") is not None:
            pcb_pad_net[(str(p["ref"]), str(p["pad"]))] = _net(p)
    for p in board.pad_nets:
        if p.get("ref") and p.get("pad") is not None:
            pcb_pad_net[(str(p["ref"]), str(p["pad"]))] = _net(p)

    # 0. 原理图同一连通导线或共用引脚上附着多个冲突网络标签（必改）
    seen_conflicts: set[tuple] = set()
    for conf in getattr(schematic, "net_conflicts", ()):
        cnets = tuple(conf.get("nets") or ())
        cpins = tuple(conf.get("pins") or ())
        ckey = (cnets, cpins)
        if len(cnets) < 2 or ckey in seen_conflicts:
            continue
        seen_conflicts.add(ckey)
        crefs = list(conf.get("refs") or ())
        at_c = next((ref_pad_xy[pk] for pk in cpins if pk in ref_pad_xy), None) or next(
            (comp_xy[r] for r in crefs if r in comp_xy), None
        )
        no_pcb_c = "" if at_c is not None else "（纯原理图级，无对应 PCB 焊盘坐标）"
        out.append(_finding(
            "E7", SEV_MUST,
            f"原理图网络冲突：同一连通导线上同时附着多个不同网络名（{' 与 '.join(cnets)}），存在原理图级短接冲突{no_pcb_c}",
            refs=crefs, nets=list(cnets), at_mm=at_c,
        ))

    # 1. 原理图悬空引脚 & 器件/焊盘网表逐脚核对
    for ref in sorted(schematic.components):
        comp = schematic.components[ref]
        if not comp.convert_to_pcb:
            continue
        in_pcb = ref in pcb_refs
        if has_pcb_content and not in_pcb:
            comp_nets = sorted({sp.net for sp in comp.pins if sp.net})
            out.append(_finding(
                "E7", SEV_MUST,
                f"原理图器件 {ref} 未同步到 PCB（PCB 中缺少该元件，纯原理图级无对应 PCB 焊盘坐标）",
                refs=[ref], nets=comp_nets, at_mm=None,
            ))

        for sp in comp.pins:
            at = ref_pad_xy.get((ref, sp.num)) or comp_xy.get(ref)
            no_pcb_note = "" if at is not None else "（纯原理图级，无对应 PCB 焊盘坐标）"
            pin_desc = f"{ref}.{sp.num}" + (f"（{sp.name}）" if sp.name and sp.name != sp.num else "")
            if not sp.net and not sp.anon_group and not sp.no_connect:
                out.append(_finding(
                    "E7", SEV_RISK,
                    f"原理图引脚 {pin_desc} 未连接任何导线或网络标签，且未标记悬空（NC）{no_pcb_note}",
                    refs=[ref], nets=[], at_mm=at,
                ))
            if not has_pcb_content or not in_pcb or not sp.num:
                continue
            key = (ref, sp.num)
            if sp.net:
                if key not in pcb_pad_net:
                    out.append(_finding(
                        "E7", SEV_MUST,
                        f"图板网表不一致：{pin_desc} 原理图接网络 {sp.net}，但 PCB 封装中缺少焊盘 {sp.num}{no_pcb_note}",
                        refs=[ref], nets=[sp.net], at_mm=at,
                    ))
                else:
                    p_net = pcb_pad_net[key]
                    if p_net != sp.net:
                        p_desc = f"接网络 {p_net}" if p_net else "未接网络"
                        out.append(_finding(
                            "E7", SEV_MUST,
                            f"图板网表不一致：{pin_desc} 原理图接网络 {sp.net}，但 PCB 焊盘{p_desc}",
                            refs=[ref], nets=[n for n in (sp.net, p_net) if n], at_mm=at,
                        ))
            elif not sp.anon_group:
                p_net = pcb_pad_net.get(key)
                if p_net:
                    out.append(_finding(
                        "E7", SEV_MUST,
                        f"图板网表不一致：{pin_desc} 原理图未连网络，但 PCB 焊盘接了网络 {p_net}",
                        refs=[ref], nets=[p_net], at_mm=at,
                    ))

    # 2. 原理图匿名多脚连线（PCB 自动赋名如 $1Nxxx）等价类核对
    if has_pcb_content and schematic.anon_groups:
        pcb_net_to_pins: dict[str, set[tuple[str, str]]] = defaultdict(set)
        for k, pn in pcb_pad_net.items():
            if pn:
                pcb_net_to_pins[pn].add(k)
        for _aid, pin_pairs in sorted(schematic.anon_groups.items()):
            active = [(r, n) for r, n in pin_pairs if r in pcb_refs]
            if len(active) < 2:
                continue
            p_nets = {pcb_pad_net.get(k) for k in active}
            r0, n0 = active[0]
            at = ref_pad_xy.get((r0, n0)) or comp_xy.get(r0)
            if None in p_nets or len(p_nets) != 1:
                out.append(_finding(
                    "E7", SEV_MUST,
                    f"图板网表不一致：原理图连线（{', '.join(f'{r}.{n}' for r, n in active)}）在 PCB 上未连为同一网络",
                    refs=[r for r, _ in active],
                    nets=sorted(x for x in p_nets if x),
                    at_mm=at,
                ))
            else:
                only_pnet = next(iter(p_nets))
                extra = sorted(pcb_net_to_pins.get(only_pnet, set()) - set(pin_pairs))
                if extra:
                    er, en = extra[0]
                    eat = ref_pad_xy.get((er, en)) or comp_xy.get(er) or at
                    out.append(_finding(
                        "E7", SEV_MUST,
                        f"图板网表不一致：PCB 网络 {only_pnet} 额外接入了原理图未相连的焊盘 {', '.join(f'{r}.{n}' for r, n in extra[:4])}",
                        refs=[r for r, _ in active] + [r for r, _ in extra],
                        nets=[only_pnet],
                        at_mm=eat,
                    ))
    return out


def _check_power_interface_semantics(
    board,
    schematic,
    ref_pad_xy: dict[tuple[str, str], list[float]],
    comp_xy: dict[str, list[float]],
    net_xy: dict[str, list[float]],
) -> list[dict]:
    """E8 电源与接口语义风险检查：AMS1117/LM1117 纯小陶瓷电容振荡风险 & USB Type-C VBUS > 10.5 μF 浪涌风险。"""
    # 融合原理图与 PCB 器件信息及 (ref -> [(pin_num, pin_name, net)]) 连接视图
    comp_meta: dict[str, dict] = {}
    pin_conns: dict[str, list[tuple[str, str, str]]] = defaultdict(list)

    for c in board.components:
        ref = c.get("ref")
        if not ref:
            continue
        text = " ".join(
            str(c.get(k) or "") for k in ("value", "part", "footprint_name", "comp_type", "description") if c.get(k)
        )
        comp_meta[ref] = {
            "text": text,
            "value": str(c.get("value") or c.get("part") or ""),
            "footprint": str(c.get("footprint_name") or ""),
        }

    pcb_seen_pins: set[tuple[str, str]] = set()
    for p in list(board.pad_nets) + list(getattr(board, "pads", ())):
        ref = p.get("ref")
        num = str(p.get("pad") or "")
        n = _net(p)
        if ref and num and n and (ref, num) not in pcb_seen_pins:
            pcb_seen_pins.add((ref, num))
            pin_conns[ref].append((num, "", n))

    if schematic is not None:
        for ref, sc in schematic.components.items():
            prev = comp_meta.get(ref, {})
            merged_text = " ".join(x for x in (sc.combined_text, prev.get("text", "")) if x).strip()
            comp_meta[ref] = {
                "text": merged_text,
                "value": sc.value or sc.part_name or prev.get("value", ""),
                "footprint": sc.footprint_name or prev.get("footprint", ""),
            }
            # 原理图带引脚名与匿名连线分组，优先用原理图引脚视图（若引脚无显式网名则回退 PCB 网名或匿名组名）
            pcb_lookup = {(num, n) for num, _, n in pin_conns.get(ref, ())}
            pcb_by_num = {num: n for num, n in pcb_lookup}
            sch_list: list[tuple[str, str, str]] = []
            for sp in sc.pins:
                eff_net = sp.net or pcb_by_num.get(sp.num) or sp.anon_group
                if eff_net:
                    sch_list.append((sp.num, sp.name, eff_net))
            if sch_list:
                pin_conns[ref] = sch_list

    if not comp_meta:
        return []

    # 建立网络 -> 连接的元件集合
    net_to_refs: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    for ref, plist in pin_conns.items():
        for num, pname, net in plist:
            net_to_refs[net].append((ref, num, pname))

    def _is_cap(ref: str) -> bool:
        return bool(re.match(r"^C\d+$", ref, re.IGNORECASE))

    def _is_res(ref: str) -> bool:
        return bool(re.match(r"^R\d+$", ref, re.IGNORECASE))

    def _is_return_net(n: str, extra_returns: set[str] = frozenset()) -> bool:
        return bool(n and (n in extra_returns or _GND_LIKE_RE.search(n)))

    def _cap_has_return(cref: str, hot_nets: set[str], extra_returns: set[str]) -> bool:
        cpins = pin_conns.get(cref, ())
        cnets = {n for _num, _pn, n in cpins if n}
        other = cnets - hot_nets
        if not other:
            return False
        return any(_is_return_net(n, extra_returns) for n in other)

    out: list[dict] = []

    # 1) 经典 AMS1117 / LM1117 输出仅挂纯小容量陶瓷电容振荡风险
    for ref in sorted(comp_meta):
        if not re.match(r"^(?:U|IC|VR|REG)\d*$", ref, re.IGNORECASE):
            continue
        txt = comp_meta[ref]["text"]
        if not _CLASSIC_1117_RE.search(txt) or _MLCC_STABLE_1117_RE.search(txt):
            continue
        plist = pin_conns.get(ref, ())
        if not plist:
            continue
        # 识别输出脚：优先按引脚名 OUT/VOUT，其次按 SOT-223 标准 1=GND/ADJ, 2/4=VOUT, 3=VIN
        out_candidates = [
            (num, net) for num, pname, net in plist
            if pname.strip().upper() in ("OUT", "VOUT", "OUTPUT") or pname.strip().upper().startswith("VOUT")
        ]
        if not out_candidates:
            by_num = {num: net for num, _pname, net in plist}
            if "2" in by_num and not _GND_LIKE_RE.search(by_num["2"]):
                out_candidates.append(("2", by_num["2"]))
            elif "4" in by_num and not _GND_LIKE_RE.search(by_num["4"]):
                out_candidates.append(("4", by_num["4"]))
        if not out_candidates:
            continue

        out_pin_num, out_net = out_candidates[0]
        ldo_returns = {
            net for num, pname, net in plist
            if net and net != out_net and (num == "1" or "GND" in pname.upper() or "ADJ" in pname.upper() or _GND_LIKE_RE.search(net))
        }
        if out_net.startswith("__ANON_"):
            out_net_label = "（匿名输出网络）"
            report_nets = []
        else:
            out_net_label = out_net
            report_nets = [out_net]

        direct_caps: list[tuple[str, float | None, bool]] = []
        has_damping_rc = False
        seen_caps: set[str] = set()
        for cref, _cnum, _cname in net_to_refs.get(out_net, ()):
            if cref == ref:
                continue
            if _is_cap(cref) and cref not in seen_caps:
                cpins = pin_conns.get(cref, ())
                c_nets = {n for _num, _pn, n in cpins if n}
                if len(c_nets) == 1 and len(cpins) >= 2:
                    continue
                if len(cpins) >= 2 and not _cap_has_return(cref, {out_net}, ldo_returns):
                    continue
                seen_caps.add(cref)
                ctxt = comp_meta.get(cref, {}).get("text", "")
                cval = parse_capacitance_uf(ctxt, allow_eia=True)
                hi_esr = is_high_esr_cap_text(ctxt) or (cval is not None and cval >= 47.0 and "mlcc" not in ctxt.lower())
                direct_caps.append((cref, cval, hi_esr))
            elif _is_res(cref):
                rtxt = comp_meta.get(cref, {}).get("text", "")
                rohm = parse_resistance_ohm(rtxt)
                if rohm is not None and 0.05 <= rohm <= 22.0:
                    other_nets = {n for _num, _pn, n in pin_conns.get(cref, ()) if n and n != out_net and not _is_return_net(n, ldo_returns)}
                    for onet in other_nets:
                        for r2, _, _ in net_to_refs.get(onet, ()):
                            if not _is_cap(r2):
                                continue
                            if not _cap_has_return(r2, {out_net, onet}, ldo_returns):
                                continue
                            c2_val = parse_capacitance_uf(comp_meta.get(r2, {}).get("text", ""), allow_eia=True)
                            if c2_val is None or c2_val >= 1.0:
                                has_damping_rc = True
                                break
                        if has_damping_rc:
                            break

        if has_damping_rc or any(hi for _cr, _cv, hi in direct_caps):
            continue

        at = ref_pad_xy.get((ref, out_pin_num)) or comp_xy.get(ref) or net_xy.get(out_net)
        no_pcb_note = "" if at is not None else "（纯原理图级，无对应 PCB 焊盘坐标）"
        cap_refs = [cr for cr, _, _ in direct_caps]
        total_uf = sum(cv for _, cv, _ in direct_caps if cv is not None)
        if not direct_caps:
            detail = "未检测到输出退耦电容"
        else:
            cap_desc = "、".join(
                f"{cr}({cv:g}μF)" if cv is not None else cr for cr, cv, _ in direct_caps[:4]
            )
            detail = f"仅挂纯小容量陶瓷电容 {cap_desc}（合计 {total_uf:g} μF，无钽电容/电解电容或串联阻尼电阻）"
        out.append(_finding(
            "E8", SEV_RISK,
            f"经典 1117 稳压器 {ref}（{comp_meta[ref]['value'] or '1117'}）输出网络 {out_net_label} {detail}，"
            f"ESR 过低存在环路自激振荡风险{no_pcb_note}",
            refs=[ref, *cap_refs],
            nets=report_nets,
            at_mm=at,
        ))

    # 2) USB Type-C VBUS 直挂总电容 > 10.5 μF 热插拔浪涌风险
    for ref in sorted(comp_meta):
        if not re.match(r"^(?:J|USB|CON|P|CN)\d*$", ref, re.IGNORECASE):
            continue
        txt = comp_meta[ref]["text"]
        plist = pin_conns.get(ref, ())
        pin_names_upper = {pn.strip().upper() for _, pn, _ in plist if pn}
        pad_nums_upper = {num.strip().upper() for num, _, _ in plist if num}
        is_usbc = bool(
            _USBC_RE.search(txt)
            or ({"CC1", "CC2"} & pin_names_upper and "VBUS" in pin_names_upper)
            or ({"A5", "B5"} & pad_nums_upper and ({"A4B9", "B4A9", "A4", "B9"} & pad_nums_upper))
        )
        if not is_usbc:
            continue

        usbc_returns = {
            net for num, pname, net in plist
            if net and (
                "GND" in pname.upper()
                or num.strip().upper() in ("A1B12", "B1A12", "A1", "B1", "A12", "B12", "S1", "SHIELD", "EP")
                or _GND_LIKE_RE.search(net)
            )
        }
        vbus_pins: list[tuple[str, str]] = []
        for num, pname, net in plist:
            if _is_return_net(net, usbc_returns):
                continue
            pnu = pname.strip().upper()
            numu = num.strip().upper()
            if pnu.startswith("VBUS") or numu in ("A4B9", "B4A9", "A4", "B4", "A9", "B9") or _VBUS_NET_RE.match(net):
                vbus_pins.append((num, net))

        checked_vbus_nets: set[str] = set()
        for vpin_num, vnet in vbus_pins:
            if vnet in checked_vbus_nets:
                continue
            # 追踪零欧姆跨接电阻 / <= 50 mΩ 分流电阻直通的等效 VBUS 网络
            equiv_vbus: set[str] = {vnet}
            queue = [vnet]
            while queue:
                cur_n = queue.pop(0)
                for rref, _rn, _rp in net_to_refs.get(cur_n, ()):
                    if not _is_res(rref):
                        continue
                    rohm = parse_resistance_ohm(comp_meta.get(rref, {}).get("text", ""))
                    if rohm is not None and 0.0 <= rohm <= 0.05:
                        for _n2, _p2, nxt_n in pin_conns.get(rref, ()):
                            if nxt_n and nxt_n not in equiv_vbus and not _is_return_net(nxt_n, usbc_returns):
                                equiv_vbus.add(nxt_n)
                                queue.append(nxt_n)
            checked_vbus_nets.update(equiv_vbus)

            vbus_caps: list[tuple[str, float]] = []
            seen_vcaps: set[str] = set()
            for ev_net in sorted(equiv_vbus):
                for cref, _cnum, _cname in net_to_refs.get(ev_net, ()):
                    if not _is_cap(cref) or cref in seen_vcaps:
                        continue
                    cpins = pin_conns.get(cref, ())
                    c_nets = {n for _num, _pn, n in cpins if n}
                    if len(c_nets) == 1 and len(cpins) >= 2:
                        continue
                    if len(cpins) >= 2 and not _cap_has_return(cref, equiv_vbus, usbc_returns):
                        continue
                    seen_vcaps.add(cref)
                    cval = parse_capacitance_uf(comp_meta.get(cref, {}).get("text", ""), allow_eia=True)
                    if cval is not None and cval > 0:
                        vbus_caps.append((cref, cval))

            total_uf = round(sum(v for _, v in vbus_caps), 4)
            if total_uf > _USBC_VBUS_LIMIT_UF:
                at = (
                    ref_pad_xy.get((ref, vpin_num))
                    or comp_xy.get(ref)
                    or next((comp_xy[cr] for cr, _ in vbus_caps if cr in comp_xy), None)
                    or net_xy.get(vnet)
                )
                no_pcb_note = "" if at is not None else "（纯原理图级，无对应 PCB 焊盘坐标）"
                cap_list_str = " + ".join(f"{cr}({cv:g}μF)" for cr, cv in vbus_caps[:5])
                vnet_clean = [] if vnet.startswith("__ANON_") else [vnet]
                vnet_disp = "匿名 VBUS 网络" if vnet.startswith("__ANON_") else vnet
                out.append(_finding(
                    "E8", SEV_RISK,
                    f"USB Type-C 接口 {ref} 的 {vnet_disp} 直挂电容总和达 {total_uf:g} μF（{cap_list_str}）"
                    f" > {_USBC_VBUS_LIMIT_UF:g} μF（规范上限 10 μF），存在热插拔浪涌拉塌上游电源风险{no_pcb_note}",
                    refs=[ref, *(cr for cr, _ in vbus_caps)],
                    nets=vnet_clean,
                    at_mm=at,
                ))
    return out


def run_electrical(board, schematic=None) -> list[dict]:
    """检查一块板（及可选关联原理图），返回按确定顺序排好的发现列表（没有问题则为空列表）。"""
    out = []
    sch = schematic if schematic is not None else getattr(board, "schematic", None)
    pads = board.pad_nets
    pads_by_net = defaultdict(list)
    pads_by_comp = defaultdict(list)
    for p in pads:
        if _net(p):
            pads_by_net[_net(p)].append(p)
        pads_by_comp[p["component"]].append(p)
    # 建立 (component, pad) / (ref, pad) / ref -> 坐标索引，供 E1/E3/E7/E8 在几何可用时输出坐标
    pad_xy: dict[tuple, list[float]] = {}
    ref_pad_xy: dict[tuple[str, str], list[float]] = {}
    comp_xy: dict[str, list[float]] = {}
    net_xy: dict[str, list[float]] = {}
    for c in getattr(board, "components", ()):
        if c.get("ref") and c.get("x_mm") is not None and c.get("y_mm") is not None:
            comp_xy.setdefault(str(c["ref"]), [round(c["x_mm"], 3), round(c["y_mm"], 3)])
    for p in getattr(board, "pads", ()):
        if p.get("x_mm") is None or p.get("y_mm") is None:
            continue
        xy = [round(p["x_mm"], 3), round(p["y_mm"], 3)]
        if p.get("component"):
            pad_xy.setdefault((p["component"], str(p.get("pad", ""))), xy)
        if p.get("ref"):
            ref_pad_xy.setdefault((str(p["ref"]), str(p.get("pad", ""))), xy)
        n = _net(p)
        if n:
            net_xy.setdefault(n, xy)
    # 补充独立焊盘（如未出现在 pad_nets 中的板级焊盘）
    for p in getattr(board, "pads", ()):
        if p.get("component") is None and _net(p):
            pads_by_net[_net(p)].append(p)
    # 微小线段在编辑器里不存在，不算作连接
    tracks = [t for t in board.tracks if not t.get("micro")]
    track_nets = {t["net"] for t in tracks if t["net"]}
    via_nets = {v["net"] for v in board.vias if v["net"]}
    pour_nets = {q["net"] for q in board.pours if q["net"]} | {
        fl["net"] for fl in getattr(board, "fills", ()) if fl.get("net")
    }

    # E1 单点网络
    for net, ps in sorted(pads_by_net.items()):
        if len(ps) == 1 and net not in track_nets | via_nets | pour_nets:
            p0 = ps[0]
            at = pad_xy.get((p0.get("component"), str(p0.get("pad", "")))) or (
                [round(p0["x_mm"], 3), round(p0["y_mm"], 3)] if p0.get("x_mm") is not None and p0.get("y_mm") is not None else net_xy.get(net)
            )
            out.append(_finding(
                "E1", SEV_RISK,
                f"网络 {net} 只连了 1 个焊盘 {_ref(p0)}.{p0['pad']}，"
                "没有走线、过孔或铺铜接到它，疑似悬空",
                refs=[_ref(p0)], nets=[net], at_mm=at))

    # E2 未接网络的焊盘（只列出供复核；若关联原理图已显式标记 NO_CONNECT 则不再重复提示）
    sch_nc_pins: set[tuple[str, str]] = set()
    if sch is not None:
        for sref, scomp in sch.components.items():
            for sp in scomp.pins:
                if sp.no_connect and sp.num:
                    sch_nc_pins.add((sref, str(sp.num)))
    for cid, ps in sorted(pads_by_comp.items(), key=lambda kv: _ref(kv[1][0])):
        cref = _ref(ps[0])
        free = [p for p in ps if not _net(p) and (cref, str(p.get("pad", ""))) not in sch_nc_pins]
        if len(ps) >= 2 and free:
            out.append(_finding(
                "E2", SEV_HINT,
                f"{cref} 有 {len(free)} 个焊盘未接网络（引脚 "
                f"{', '.join(sorted(p['pad'] for p in free))}），请复核是有意不接还是漏接",
                refs=[cref]))

    # E3 网络名异常
    auto = sorted(n for n in pads_by_net if n.startswith(AUTO_NET_PREFIXES))
    if auto:   # 合并成一条：嘉立创原生板每根没起名的线都是 $1Nxxxx，逐条报只是噪音
        shown = "、".join(auto[:5]) + (f" 等 {len(auto)} 个" if len(auto) > 5 else "")
        out.append(_finding(
            "E3", SEV_HINT, f"有 {len(auto)} 个网络用的是自动生成的名字（{shown}），关键网络建议改成有含义的名字",
            refs=[_ref(p) for n in auto for p in pads_by_net[n]], nets=auto))
    by_lower = defaultdict(set)
    for net in pads_by_net:
        by_lower[net.lower()].add(net)
    case_pairs: set[frozenset[str]] = set()
    for names in sorted(by_lower.values(), key=sorted):
        if len(names) > 1:
            names = sorted(names)
            case_pairs.add(frozenset(names))
            at = next((net_xy[n] for n in names if n in net_xy), None)
            out.append(_finding(
                "E3", SEV_MUST,
                f"网络名 {' 与 '.join(names)} 只有大小写不同，可能是同一网络被拆成了两个",
                refs=[_ref(p) for n in names for p in pads_by_net[n]], nets=names, at_mm=at))
    # 仅差下划线/连字符的疑似拆分网络（如 VCC3V3 与 VCC_3V3）-> 风险
    by_norm = defaultdict(set)
    for net in pads_by_net:
        if net.startswith(AUTO_NET_PREFIXES):
            continue
        norm = _SEP_RE.sub("", net.lower())
        if len(norm) >= 2:
            by_norm[norm].add(net)
    for names in sorted(by_norm.values(), key=sorted):
        if len(names) > 1 and frozenset(names) not in case_pairs:
            # 排除同一组里仅靠大小写已报过的集合
            lower_distinct = {n.lower() for n in names}
            if len(lower_distinct) > 1:
                names = sorted(names)
                at = next((net_xy[n] for n in names if n in net_xy), None)
                out.append(_finding(
                    "E3", SEV_RISK,
                    f"网络名 {' 与 '.join(names)} 仅差分隔符（下划线/连字符），疑似同一网络被拆开",
                    refs=[_ref(p) for n in names for p in pads_by_net[n]], nets=names, at_mm=at))

    # E4 孤立铜
    orphans = defaultdict(list)   # 网络 -> [(x, y, 类型)]
    for t in tracks:
        if t["net"] and t["net"] not in pads_by_net and not t["net"].startswith(NC_NET_PREFIX):
            orphans[t["net"]].append((list(t["start_mm"]), "走线"))
    for v in board.vias:
        if v["net"] and v["net"] not in pads_by_net and not v["net"].startswith(NC_NET_PREFIX) and None not in (v.get("x_mm"), v.get("y_mm")):
            orphans[v["net"]].append(([v["x_mm"], v["y_mm"]], "过孔"))
    for net, items in sorted(orphans.items()):
        n_track = sum(1 for _, kind in items if kind == "走线")
        n_via = len(items) - n_track
        parts = [f"{n_track} 条走线" if n_track else "", f"{n_via} 个过孔" if n_via else ""]
        at = sorted(items)[0][0]
        out.append(_finding(
            "E4", SEV_MUST,
            f"网络 {net} 有 {'、'.join(x for x in parts if x)}，但没有任何焊盘属于该网络（孤立铜）",
            nets=[net], at_mm=at))

    # E5 物理断网 / E6 跨网短路（含 POURED / FILL 实心铺铜） / E7 原理图与图板一致性 / E8 电源接口语义
    out.extend(_check_broken_nets(board, tracks))
    out.extend(_check_shorts(board, tracks))
    out.extend(_check_schematic_consistency(board, sch, ref_pad_xy, comp_xy))
    out.extend(_check_power_interface_semantics(board, sch, ref_pad_xy, comp_xy, net_xy))

    out.sort(key=_sort_key)
    return out
