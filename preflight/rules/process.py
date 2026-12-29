"""嘉立创工艺规则检查（DFM），纯 Python 标准库。

默认阈值对应嘉立创公开常规双层/四层板工艺参考值（可通过 ``ProcessLimits`` 覆盖，不替代特定订单最终 CAM 签核）：
  D1 过孔钻孔过小：< 0.15 mm 必改（低于常规工艺下限）；< 0.20 mm 风险（可能触发小孔加价）
  D2 孔环过窄（过孔与金属化插件焊盘）：< 0.075 mm 必改；< 0.13 mm 风险
  D3 走线线宽过窄（忽略微小碎线）：< 0.09 mm 必改；< 0.127 mm（5 mil）风险
  D4 铜皮离板边过近（基于板框外接矩形，检查走线/过孔/焊盘）：< 0.20 mm 必改；< 0.30 mm 风险
  D5 丝印压焊盘（同面丝印线段侵入焊盘区域）：建议
  D6 阻焊桥过窄与常规贴片盘中孔漏锡风险：
     ① 同面相邻异网贴片焊盘阻焊开窗间距 < 0.05 mm 必改；< 0.08 mm 风险（绿油桥断裂/工程掏开连锡风险）；
     ② 未声明树脂塞孔电镀盖帽工艺（allow_via_in_pad=False）时，过孔钻孔打在常规 SMD 贴片焊盘内
       （自动豁免 TP* 测试点、散热中心大焊盘 EPAD 与通孔插件盘）：钻孔中心落入焊盘内为必改，边缘侵入为风险。
  D7 90° 直角走线拐角检查：同层同网自由走线度=2 拐点内角落在 [85°, 95°] 且双臂长 ≥ 0.25 mm
     （自动豁免同网焊盘/过孔中心正交进出与 T 型三叉），提示改用 45° 斜角走线（建议）。
"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass
from statistics import median

from ..geom import GridIndex, pad_bbox, pad_pad_dist, point_pad_dist, point_seg_dist, seg_pad_dist
from .electrical import SEV_HINT, SEV_MUST, SEV_RISK, _finding, _net, _sort_key

# 仅吸收 IEEE-754 浮点舍入（如 0.15000000000000002），不吞掉 0.001 mm 级真实违规
FLOAT_TOL_MM = 1e-4
_TP_REF_RE = re.compile(r"^(?:TP|TEST)\d*$", re.IGNORECASE)
_TP_FP_RE = re.compile(r"(test[-_ ]?point|rctcte|^tp[-_0-9])", re.IGNORECASE)
_EPAD_NUMS = {"EP", "EPAD", "PAD", "TAB", "THERMAL", "GND_PAD"}


@dataclass(frozen=True)
class ProcessLimits:
    min_via_drill_mm: float = 0.15
    warn_via_drill_mm: float = 0.20
    min_annular_ring_mm: float = 0.075
    warn_annular_ring_mm: float = 0.13
    min_track_width_mm: float = 0.09
    warn_track_width_mm: float = 0.127
    min_copper_edge_mm: float = 0.20
    warn_copper_edge_mm: float = 0.30
    min_solder_bridge_mm: float = 0.05
    warn_solder_bridge_mm: float = 0.08
    allow_via_in_pad: bool = False
    right_angle_min_deg: float = 85.0
    right_angle_max_deg: float = 95.0
    right_angle_min_arm_mm: float = 0.25


def _edge_gap(x0: float, y0: float, x1: float, y1: float, bb: list[float]) -> float:
    bx0, by0, bx1, by1 = bb
    return min(x0 - bx0, bx1 - x1, y0 - by0, by1 - y1)


def _pad_label(p: dict) -> str:
    return f"{p['ref']}.{p['pad']}" if p.get("ref") else f"焊盘 {p.get('pad') or p.get('id')}"


def _is_exempt_smd_for_vip(p: dict, comp_pad_areas: dict[str, list[float]]) -> bool:
    """盘中孔豁免判定：排除通孔插件盘、测试点 TP* 以及芯片底部散热中心大焊盘（EPAD）。"""
    if p.get("hole_mm"):
        return True
    ref = str(p.get("ref") or "").strip()
    fp_name = str(p.get("footprint_name") or "").strip()
    if (ref and _TP_REF_RE.match(ref)) or (fp_name and _TP_FP_RE.search(fp_name)):
        return True
    pnum = str(p.get("pad") or "").strip().upper()
    if pnum in _EPAD_NUMS:
        return True
    w = p.get("w_mm") or 0.0
    h = p.get("h_mm") or 0.0
    area = w * h
    if min(w, h) >= 2.2 and area >= 5.0:
        return True
    cid = p.get("component")
    if cid and cid in comp_pad_areas:
        areas = comp_pad_areas[cid]
        # 编号 "0" 仅在多引脚封装（≥5 脚）且面积显著大于常规信号脚时才视为散热中心焊盘，防止 0 起始编号普通小焊盘漏检
        if pnum == "0" and len(areas) >= 5 and area >= 1.5 and area >= 1.8 * median(areas):
            return True
        if len(areas) >= 5 and area >= 2.25 and area >= 2.5 * median(areas):
            return True
    return False


def _check_solder_bridge_and_via_in_pad(board, pads: list[dict], lim: ProcessLimits) -> list[dict]:
    """D6：同面相邻异网 SMD 阻焊桥过窄 & 常规非盘中孔工艺下过孔钻孔打入常规 SMD 焊盘。"""
    out: list[dict] = []
    default_exp = getattr(board, "default_solder_exp_mm", 0.0508)

    # ① 同面相邻异网贴片焊盘阻焊桥检查
    smd_pads: list[tuple[dict, str, float]] = []
    for p in pads:
        if p.get("hole_mm"):
            continue
        w, h = p.get("w_mm") or 0.0, p.get("h_mm") or 0.0
        if w <= 0.0 or h <= 0.0:
            continue
        n = _net(p)
        if not n:
            continue
        exp = p.get("solder_exp_mm")
        if exp is None:
            exp = default_exp
        # 负外扩把整个焊盘盖住（无阻焊开窗）时不构成开窗断桥
        if exp <= -min(w, h) * 0.5 + FLOAT_TOL_MM:
            continue
        smd_pads.append((p, n, float(exp)))

    if len(smd_pads) >= 2:
        sgrid = GridIndex(cell_mm=2.0)
        sbboxes: list[tuple[float, float, float, float]] = []
        for idx, (p, _n, exp) in enumerate(smd_pads):
            x0, y0, x1, y1 = pad_bbox(p)
            reach = max(exp, 0.0) + lim.warn_solder_bridge_mm + 0.05
            bb = (x0 - reach, y0 - reach, x1 + reach, y1 + reach)
            sbboxes.append(bb)
            sgrid.insert(idx, bb)

        for i, (pa, na, exp_a) in enumerate(smd_pads):
            side_a = pa.get("side") or "top"
            for j in sgrid.query(sbboxes[i]):
                if j <= i:
                    continue
                pb, nb, exp_b = smd_pads[j]
                if na == nb or (pb.get("side") or "top") != side_a:
                    continue
                copper_gap = pad_pad_dist(pa, pb)
                # 铜皮本身已重叠（<= 0.005 mm）由 E6 报跨网短路，不在此重复报阻焊桥
                if copper_gap <= 0.005:
                    continue
                bridge = copper_gap - exp_a - exp_b
                if bridge < lim.warn_solder_bridge_mm - FLOAT_TOL_MM:
                    sev = SEV_MUST if bridge < lim.min_solder_bridge_mm - FLOAT_TOL_MM else SEV_RISK
                    thr = lim.min_solder_bridge_mm if sev == SEV_MUST else lim.warn_solder_bridge_mm
                    side_cn = "顶层" if side_a == "top" else "底层"
                    if bridge <= 0.0:
                        b_desc = f"阻焊开窗已重叠 {abs(bridge):.3f} mm（铜距 {copper_gap:.3f} mm）"
                    else:
                        b_desc = f"阻焊桥仅 {bridge:.3f} mm（铜距 {copper_gap:.3f} mm，下限 {thr:.2f} mm）"
                    out.append(_finding(
                        "D6", sev,
                        f"{side_cn}相邻异网贴片焊盘 {_pad_label(pa)} 与 {_pad_label(pb)} {b_desc}，"
                        "绿油桥易断裂引发回流连锡",
                        refs=[r for r in (pa.get("ref"), pb.get("ref")) if r],
                        nets=sorted([na, nb]),
                        at_mm=[round((pa["x_mm"] + pb["x_mm"]) * 0.5, 3), round((pa["y_mm"] + pb["y_mm"]) * 0.5, 3)],
                    ))

    # ② 未声明树脂塞孔电镀盖帽工艺时，过孔钻孔打在常规 SMD 贴片焊盘内
    if not lim.allow_via_in_pad and pads and board.vias:
        comp_pad_areas: dict[str, list[float]] = defaultdict(list)
        for p in pads:
            cid = p.get("component")
            w, h = p.get("w_mm") or 0.0, p.get("h_mm") or 0.0
            if cid and not p.get("hole_mm") and w > 0 and h > 0:
                comp_pad_areas[cid].append(w * h)

        reg_smds = [
            p for p in pads
            if (p.get("w_mm") or 0.0) > 0
            and (p.get("h_mm") or 0.0) > 0
            and not _is_exempt_smd_for_vip(p, comp_pad_areas)
        ]
        if reg_smds:
            pgrid = GridIndex(cell_mm=2.0)
            for idx, p in enumerate(reg_smds):
                pgrid.insert(idx, pad_bbox(p))
            seen_vip: set[tuple] = set()
            for v in board.vias:
                vx, vy = v.get("x_mm"), v.get("y_mm")
                drill = v.get("drill_mm") or 0.0
                if vx is None or vy is None or drill <= 0.0:
                    continue
                r_drill = drill * 0.5
                vbb = (vx - r_drill, vy - r_drill, vx + r_drill, vy + r_drill)
                for idx in pgrid.query(vbb):
                    p = reg_smds[idx]
                    dist = point_pad_dist(vx, vy, p)
                    if dist < r_drill - FLOAT_TOL_MM:
                        key = (v.get("id"), p.get("id"))
                        if key in seen_vip:
                            continue
                        seen_vip.add(key)
                        sev = SEV_MUST if dist <= FLOAT_TOL_MM else SEV_RISK
                        nets = sorted({n for n in (_net(p), _net(v)) if n})
                        action_desc = "钻孔中心直接落在" if sev == SEV_MUST else "钻孔边缘侵入"
                        out.append(_finding(
                            "D6", sev,
                            f"过孔（钻孔 {drill:.3f} mm）{action_desc}常规贴片焊盘 {_pad_label(p)} 内，"
                            "常规非树脂塞孔盖帽工艺下回流焊锡易顺孔流走导致少锡/立碑",
                            refs=[p["ref"]] if p.get("ref") else [],
                            nets=nets,
                            at_mm=[round(vx, 3), round(vy, 3)],
                        ))
    return out


def _check_right_angle_corners(board, tracks: list[dict], pads: list[dict], lim: ProcessLimits) -> list[dict]:
    """D7：同层同网自由走线度=2 拐点内角落在 [85°, 95°] 且双臂长 ≥ 0.25 mm（豁免同网焊盘/过孔与 T 型三叉）。"""
    if len(tracks) < 2:
        return []
    all_layers = set(board.copper_layers.values()) or {"Top Layer", "Bottom Layer"}
    by_layer_net: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for t in tracks:
        if (t.get("length_mm") or 0.0) <= 0.0:
            continue
        by_layer_net[(t["layer"], _net(t) or "")].append(t)

    # 按网络预分组焊盘与过孔用于正交进出豁免
    vias_by_net: dict[str, list[dict]] = defaultdict(list)
    for v in board.vias:
        if None not in (v.get("x_mm"), v.get("y_mm")):
            vias_by_net[_net(v) or ""].append(v)
    pads_by_layer_net: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for p in pads:
        pnet = _net(p) or ""
        for ly in p.get("layers") or all_layers:
            pads_by_layer_net[(ly, pnet)].append(p)

    snap_mm = 0.02
    out: list[dict] = []

    for (layer, net), tlist in sorted(by_layer_net.items()):
        if len(tlist) < 2:
            continue
        vertices: list[list[float]] = []
        incident: dict[int, list[tuple[int, tuple[float, float], float, float]]] = defaultdict(list)

        def _vid(x: float, y: float) -> int:
            for k, (vx, vy) in enumerate(vertices):
                if math.hypot(x - vx, y - vy) <= snap_mm:
                    return k
            vertices.append([x, y])
            return len(vertices) - 1

        for tidx, t in enumerate(tlist):
            sx, sy = t["start_mm"]
            ex, ey = t["end_mm"]
            ln = t["length_mm"]
            w = t.get("width_mm") or 0.0
            va = _vid(sx, sy)
            vb = _vid(ex, ey)
            if va == vb:
                continue
            incident[va].append((tidx, (ex, ey), ln, w))
            incident[vb].append((tidx, (sx, sy), ln, w))

        for vid, raw_arms in incident.items():
            vx, vy = vertices[vid]
            # 按臂方向向量聚类去重，防止重复叠加的完全共线线段把真实度=2 直角伪装成度≥3 分叉
            dedup_arms: list[tuple[set[int], tuple[float, float], float, float, float, float]] = []
            for tidx_a, far_pt, arm_len, arm_w in raw_arms:
                dx_a, dy_a = far_pt[0] - vx, far_pt[1] - vy
                n_a = math.hypot(dx_a, dy_a)
                if n_a <= 1e-9:
                    continue
                ux_a, uy_a = dx_a / n_a, dy_a / n_a
                merged_dir = False
                for idx_d, (tids_d, pt_d, len_d, w_d, ux_d, uy_d) in enumerate(dedup_arms):
                    if ux_a * ux_d + uy_a * uy_d >= 0.999:  # 夹角 < ~2.5° 同向重叠臂合并
                        tids_d.add(tidx_a)
                        if arm_len > len_d:
                            dedup_arms[idx_d] = (tids_d, far_pt, arm_len, max(w_d, arm_w), ux_a, uy_a)
                        else:
                            dedup_arms[idx_d] = (tids_d, pt_d, len_d, max(w_d, arm_w), ux_d, uy_d)
                        merged_dir = True
                        break
                if not merged_dir:
                    dedup_arms.append(({tidx_a}, far_pt, arm_len, arm_w, ux_a, uy_a))

            # 仅检查度=2 的自由拐点（真实度≥3 的 T 型/十字分叉自动豁免）
            if len(dedup_arms) != 2:
                continue
            (ids_a, pa, la, wa, uax, uay), (ids_b, pb, lb, wb, ubx, uby) = dedup_arms
            if la < lim.right_angle_min_arm_mm - FLOAT_TOL_MM or lb < lim.right_angle_min_arm_mm - FLOAT_TOL_MM:
                continue
            cos_th = max(-1.0, min(1.0, uax * ubx + uay * uby))
            deg = math.degrees(math.acos(cos_th))
            if not (lim.right_angle_min_deg - FLOAT_TOL_MM <= deg <= lim.right_angle_max_deg + FLOAT_TOL_MM):
                continue

            # 豁免 1：拐点搭在第三条非同向延伸的同层同网走线内部（真实 T 型三叉，排除与两臂共线重叠的重复线段）
            arm_tids = ids_a | ids_b
            is_tjunc = False
            for k_idx, tk in enumerate(tlist):
                if k_idx in arm_tids:
                    continue
                tol_t = max((tk.get("width_mm") or 0.0) * 0.5, 0.03)
                sx_k, sy_k = tk["start_mm"]
                ex_k, ey_k = tk["end_mm"]
                if point_seg_dist(vx, vy, sx_k, sy_k, ex_k, ey_k) <= tol_t:
                    # 验证 tk 存在向两臂之外第三方向延伸的端点（距拐点 > 0.05 mm 且不与 uax/ubx 同向）
                    for px_k, py_k in ((sx_k, sy_k), (ex_k, ey_k)):
                        dk = math.hypot(px_k - vx, py_k - vy)
                        if dk > 0.05:
                            ukx, uky = (px_k - vx) / dk, (py_k - vy) / dk
                            if ukx * uax + uky * uay < 0.98 and ukx * ubx + uky * uby < 0.98:
                                is_tjunc = True
                                break
                if is_tjunc:
                    break
            if is_tjunc:
                continue

            # 豁免 2：同网过孔中心正交进出
            if any(
                math.hypot(vx - v["x_mm"], vy - v["y_mm"]) <= max((v.get("diameter_mm") or 0.3) * 0.5, 0.08)
                for v in vias_by_net.get(net, ())
            ):
                continue

            # 豁免 3：同层同网焊盘区域内正交进出
            pad_tol = max(max(wa, wb) * 0.5, 0.05)
            if any(point_pad_dist(vx, vy, p) <= pad_tol for p in pads_by_layer_net.get((layer, net), ())):
                continue

            net_disp = net if net else "（未赋网）"
            out.append(_finding(
                "D7", SEV_HINT,
                f"层 {layer} 网络 {net_disp} 走线存在 {deg:.1f}° 直角拐角（双臂 {la:.2f}/{lb:.2f} mm），"
                "建议改为 45° 斜角走线",
                nets=[net] if net else [],
                at_mm=[round(vx, 3), round(vy, 3)],
            ))
    return out


def run_process(board, limits: ProcessLimits | None = None) -> list[dict]:
    """运行 D1–D7 嘉立创工艺检查，返回确定顺序的发现列表。"""
    lim = limits or ProcessLimits()
    out: list[dict] = []

    # D1 过孔钻孔 & D2 过孔孔环
    for v in board.vias:
        drill = v.get("drill_mm")
        dia = v.get("diameter_mm")
        at = [round(v["x_mm"], 3), round(v["y_mm"], 3)] if None not in (v.get("x_mm"), v.get("y_mm")) else None
        nets = [v["net"]] if v.get("net") else []
        if drill is not None and drill > 0:
            if drill < lim.min_via_drill_mm - FLOAT_TOL_MM:
                out.append(_finding(
                    "D1", SEV_MUST,
                    f"过孔钻孔直径 {drill:.3f} mm 小于工艺下限 {lim.min_via_drill_mm:.2f} mm",
                    nets=nets, at_mm=at,
                ))
            elif drill < lim.warn_via_drill_mm - FLOAT_TOL_MM:
                out.append(_finding(
                    "D1", SEV_RISK,
                    f"过孔钻孔直径 {drill:.3f} mm 小于常规免加价下限 {lim.warn_via_drill_mm:.2f} mm，请核对板厂工艺",
                    nets=nets, at_mm=at,
                ))
        if drill is not None and dia is not None and drill > 0 and dia > 0:
            ring = (dia - drill) * 0.5
            if ring < lim.min_annular_ring_mm - FLOAT_TOL_MM:
                out.append(_finding(
                    "D2", SEV_MUST,
                    f"过孔孔环 {ring:.3f} mm（外径 {dia:.3f} / 钻孔 {drill:.3f}）小于工艺下限 {lim.min_annular_ring_mm:.3f} mm",
                    nets=nets, at_mm=at,
                ))
            elif ring < lim.warn_annular_ring_mm - FLOAT_TOL_MM:
                out.append(_finding(
                    "D2", SEV_RISK,
                    f"过孔孔环 {ring:.3f} mm 小于推荐值 {lim.warn_annular_ring_mm:.2f} mm",
                    nets=nets, at_mm=at,
                ))

    # D2 金属化通孔焊盘孔环
    for p in getattr(board, "pads", ()):
        hole = p.get("hole_mm")
        if not hole or hole <= 0 or p.get("plated") is False:
            continue
        w, h = p.get("w_mm") or 0.0, p.get("h_mm") or 0.0
        if w <= 0 or h <= 0:
            continue
        ring = (min(w, h) - hole) * 0.5
        at = [round(p["x_mm"], 3), round(p["y_mm"], 3)] if None not in (p.get("x_mm"), p.get("y_mm")) else None
        refs = [p["ref"]] if p.get("ref") else []
        nets = [p["net"]] if p.get("net") else []
        label = _pad_label(p)
        if ring < lim.min_annular_ring_mm - FLOAT_TOL_MM:
            out.append(_finding(
                "D2", SEV_MUST,
                f"通孔焊盘 {label} 孔环 {ring:.3f} mm 小于工艺下限 {lim.min_annular_ring_mm:.3f} mm",
                refs=refs, nets=nets, at_mm=at,
            ))
        elif ring < lim.warn_annular_ring_mm - FLOAT_TOL_MM:
            out.append(_finding(
                "D2", SEV_RISK,
                f"通孔焊盘 {label} 孔环 {ring:.3f} mm 小于推荐值 {lim.warn_annular_ring_mm:.2f} mm",
                refs=refs, nets=nets, at_mm=at,
            ))

    # D3 走线线宽
    tracks = [t for t in board.tracks if not t.get("micro")]
    for t in tracks:
        w = t.get("width_mm")
        if w is None or w <= 0:
            continue
        at = [round(t["start_mm"][0], 3), round(t["start_mm"][1], 3)]
        nets = [t["net"]] if t.get("net") else []
        if w < lim.min_track_width_mm - FLOAT_TOL_MM:
            out.append(_finding(
                "D3", SEV_MUST,
                f"层 {t['layer']} 走线宽度 {w:.3f} mm 小于工艺下限 {lim.min_track_width_mm:.2f} mm",
                nets=nets, at_mm=at,
            ))
        elif w < lim.warn_track_width_mm - FLOAT_TOL_MM:
            out.append(_finding(
                "D3", SEV_RISK,
                f"层 {t['layer']} 走线宽度 {w:.3f} mm 小于常规推荐下限 {lim.warn_track_width_mm:.3f} mm（5 mil）",
                nets=nets, at_mm=at,
            ))

    # D4 铜离板边过近（走线 / 过孔 / 焊盘）
    bb = board.outline_bbox_mm
    if bb and bb[2] > bb[0] and bb[3] > bb[1]:
        for t in tracks:
            hw = (t.get("width_mm") or 0.0) * 0.5
            x0, y0 = t["start_mm"]
            x1, y1 = t["end_mm"]
            gap = _edge_gap(min(x0, x1) - hw, min(y0, y1) - hw, max(x0, x1) + hw, max(y0, y1) + hw, bb)
            if gap < lim.warn_copper_edge_mm - FLOAT_TOL_MM:
                sev = SEV_MUST if gap < lim.min_copper_edge_mm - FLOAT_TOL_MM else SEV_RISK
                thr = lim.min_copper_edge_mm if sev == SEV_MUST else lim.warn_copper_edge_mm
                out.append(_finding(
                    "D4", sev,
                    f"层 {t['layer']} 走线距板边仅 {gap:.3f} mm（下限 {thr:.2f} mm）",
                    nets=[t["net"]] if t.get("net") else [],
                    at_mm=[round((x0 + x1) * 0.5, 3), round((y0 + y1) * 0.5, 3)],
                ))
        for v in board.vias:
            if None in (v.get("x_mm"), v.get("y_mm")):
                continue
            r = (v.get("diameter_mm") or 0.0) * 0.5
            gap = _edge_gap(v["x_mm"] - r, v["y_mm"] - r, v["x_mm"] + r, v["y_mm"] + r, bb)
            if gap < lim.warn_copper_edge_mm - FLOAT_TOL_MM:
                sev = SEV_MUST if gap < lim.min_copper_edge_mm - FLOAT_TOL_MM else SEV_RISK
                thr = lim.min_copper_edge_mm if sev == SEV_MUST else lim.warn_copper_edge_mm
                out.append(_finding(
                    "D4", sev,
                    f"过孔距板边仅 {gap:.3f} mm（下限 {thr:.2f} mm）",
                    nets=[v["net"]] if v.get("net") else [],
                    at_mm=[round(v["x_mm"], 3), round(v["y_mm"], 3)],
                ))
        for p in getattr(board, "pads", ()):
            if None in (p.get("x_mm"), p.get("y_mm")):
                continue
            px0, py0, px1, py1 = pad_bbox(p)
            gap = _edge_gap(px0, py0, px1, py1, bb)
            if gap < lim.warn_copper_edge_mm - FLOAT_TOL_MM:
                sev = SEV_MUST if gap < lim.min_copper_edge_mm - FLOAT_TOL_MM else SEV_RISK
                thr = lim.min_copper_edge_mm if sev == SEV_MUST else lim.warn_copper_edge_mm
                label = _pad_label(p)
                out.append(_finding(
                    "D4", sev,
                    f"焊盘 {label} 距板边仅 {gap:.3f} mm（下限 {thr:.2f} mm）",
                    refs=[p["ref"]] if p.get("ref") else [],
                    nets=[p["net"]] if p.get("net") else [],
                    at_mm=[round(p["x_mm"], 3), round(p["y_mm"], 3)],
                ))

    # D5 丝印压焊盘
    pads = [p for p in getattr(board, "pads", ()) if None not in (p.get("x_mm"), p.get("y_mm"))]
    silk_lines = getattr(board, "silk_lines", ())
    if pads and silk_lines:
        grid = GridIndex(cell_mm=2.0)
        for i, p in enumerate(pads):
            grid.insert(i, pad_bbox(p))
        hit_pads: set[tuple] = set()
        for sl in silk_lines:
            side = sl.get("side")
            pts = sl.get("points_mm") or ()
            hw = (sl.get("width_mm") or 0.0) * 0.5
            for k in range(len(pts) - 1):
                a, b = pts[k], pts[k + 1]
                sbb = (min(a[0], b[0]) - hw, min(a[1], b[1]) - hw, max(a[0], b[0]) + hw, max(a[1], b[1]) + hw)
                for idx in grid.query(sbb):
                    p = pads[idx]
                    pad_sides = {"top", "bottom"} if p.get("hole_mm") else {p.get("side") or "top"}
                    if side not in pad_sides:
                        continue
                    if seg_pad_dist(a, b, p) <= hw + FLOAT_TOL_MM:
                        key = (p.get("id"), side)
                        if key in hit_pads:
                            continue
                        hit_pads.add(key)
                        label = _pad_label(p)
                        out.append(_finding(
                            "D5", SEV_HINT,
                            f"{'顶层' if side == 'top' else '底层'}丝印压在焊盘 {label} 上，建议微调丝印避开焊盘",
                            refs=[p["ref"]] if p.get("ref") else [],
                            nets=[p["net"]] if p.get("net") else [],
                            at_mm=[round(p["x_mm"], 3), round(p["y_mm"], 3)],
                        ))

    # D6 阻焊桥过窄 & 常规贴片盘中孔漏锡风险
    out.extend(_check_solder_bridge_and_via_in_pad(board, pads, lim))
    # D7 90° 直角走线拐角
    out.extend(_check_right_angle_corners(board, tracks, pads, lim))

    out.sort(key=_sort_key)
    return out
