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

    out.sort(key=_sort_key)
    return out
