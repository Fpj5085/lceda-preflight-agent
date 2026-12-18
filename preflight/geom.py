"""纯标准库 2D 几何辅助模块（单位：mm），供电气连通/短路检查与工艺规则共用。

不依赖 shapely 或任何第三方包，仅使用 Python 标准库 ``math``。
"""
from __future__ import annotations

import math
from collections import defaultdict


def point_seg_dist(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    """点 (px, py) 到线段 (x1, y1)-(x2, y2) 的欧氏距离。"""
    dx, dy = x2 - x1, y2 - y1
    l2 = dx * dx + dy * dy
    if l2 <= 1e-18:
        return math.hypot(px - x1, py - y1)
    t = ((px - x1) * dx + (py - y1) * dy) / l2
    t = 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def _orient(ax: float, ay: float, bx: float, by: float, cx: float, cy: float) -> float:
    return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)


def _on_seg(ax: float, ay: float, bx: float, by: float, px: float, py: float, eps: float = 1e-12) -> bool:
    return (min(ax, bx) - eps <= px <= max(ax, bx) + eps
            and min(ay, by) - eps <= py <= max(ay, by) + eps)


def segs_intersect(a1, a2, b1, b2) -> bool:
    """两条闭线段是否相交（含端点接触与共线重叠）。"""
    ax1, ay1 = a1
    ax2, ay2 = a2
    bx1, by1 = b1
    bx2, by2 = b2
    o1 = _orient(ax1, ay1, ax2, ay2, bx1, by1)
    o2 = _orient(ax1, ay1, ax2, ay2, bx2, by2)
    o3 = _orient(bx1, by1, bx2, by2, ax1, ay1)
    o4 = _orient(bx1, by1, bx2, by2, ax2, ay2)
    eps = 1e-12
    if ((o1 > eps and o2 < -eps) or (o1 < -eps and o2 > eps)) and (
        (o3 > eps and o4 < -eps) or (o3 < -eps and o4 > eps)
    ):
        return True
    if abs(o1) <= eps and _on_seg(ax1, ay1, ax2, ay2, bx1, by1):
        return True
    if abs(o2) <= eps and _on_seg(ax1, ay1, ax2, ay2, bx2, by2):
        return True
    if abs(o3) <= eps and _on_seg(bx1, by1, bx2, by2, ax1, ay1):
        return True
    if abs(o4) <= eps and _on_seg(bx1, by1, bx2, by2, ax2, ay2):
        return True
    return False


def seg_seg_dist(a1, a2, b1, b2) -> float:
    """两条闭线段之间的最短距离。"""
    if segs_intersect(a1, a2, b1, b2):
        return 0.0
    return min(
        point_seg_dist(a1[0], a1[1], b1[0], b1[1], b2[0], b2[1]),
        point_seg_dist(a2[0], a2[1], b1[0], b1[1], b2[0], b2[1]),
        point_seg_dist(b1[0], b1[1], a1[0], a1[1], a2[0], a2[1]),
        point_seg_dist(b2[0], b2[1], a1[0], a1[1], a2[0], a2[1]),
    )


def seg_seg_closest_midpoint(a1, a2, b1, b2) -> list[float]:
    """给出两条相交或近邻线段的代表性接触坐标 [x, y]（用于报错定位）。"""
    ax1, ay1 = a1
    ax2, ay2 = a2
    bx1, by1 = b1
    bx2, by2 = b2
    denom = (ax1 - ax2) * (by1 - by2) - (ay1 - ay2) * (bx1 - bx2)
    if abs(denom) > 1e-12:
        t = ((ax1 - bx1) * (by1 - by2) - (ay1 - by1) * (bx1 - bx2)) / denom
        u = -((ax1 - ax2) * (ay1 - by1) - (ay1 - ay2) * (ax1 - bx1)) / denom
        if -1e-9 <= t <= 1.0 + 1e-9 and -1e-9 <= u <= 1.0 + 1e-9:
            return [round(ax1 + t * (ax2 - ax1), 3), round(ay1 + t * (ay2 - ay1), 3)]
    # 共线或未直接相交：取最短端点-线段对的端点中点
    cands = [
        (point_seg_dist(ax1, ay1, bx1, by1, bx2, by2), (ax1, ay1)),
        (point_seg_dist(ax2, ay2, bx1, by1, bx2, by2), (ax2, ay2)),
        (point_seg_dist(bx1, by1, ax1, ay1, ax2, ay2), (bx1, by1)),
        (point_seg_dist(bx2, by2, ax1, ay1, ax2, ay2), (bx2, by2)),
    ]
    _, pt = min(cands, key=lambda item: item[0])
    return [round(pt[0], 3), round(pt[1], 3)]


def rotate(x: float, y: float, angle_deg: float) -> tuple[float, float]:
    """绕原点逆时针旋转 angle_deg 度。"""
    if not angle_deg:
        return x, y
    rad = math.radians(angle_deg)
    c, s = math.cos(rad), math.sin(rad)
    return x * c - y * s, x * s + y * c


def _to_pad_local(px: float, py: float, pad: dict) -> tuple[float, float]:
    dx, dy = px - pad["x_mm"], py - pad["y_mm"]
    return rotate(dx, dy, -(pad.get("angle") or 0.0))


def _is_circle_pad(pad: dict) -> bool:
    w, h = pad.get("w_mm") or 0.0, pad.get("h_mm") or 0.0
    return (pad.get("shape") or "RECT").upper() in ("CIRCLE", "ELLIPSE") and w > 0.0 and abs(w - h) <= 1e-4


def _is_ellipse_pad(pad: dict) -> bool:
    w, h = pad.get("w_mm") or 0.0, pad.get("h_mm") or 0.0
    return (pad.get("shape") or "RECT").upper() == "ELLIPSE" and w > 0.0 and h > 0.0 and abs(w - h) > 1e-4


def _ellipse_ring(pad: dict, n: int = 24) -> list[tuple[float, float]]:
    """把非等轴椭圆焊盘离散为世界坐标 24 边形（mm），用于点/线段/焊盘距离计算。"""
    a = (pad.get("w_mm") or 0.0) * 0.5
    b = (pad.get("h_mm") or 0.0) * 0.5
    ang = pad.get("angle") or 0.0
    cx, cy = pad["x_mm"], pad["y_mm"]
    ring = []
    for k in range(n):
        th = 2.0 * math.pi * k / n
        rx, ry = rotate(a * math.cos(th), b * math.sin(th), ang)
        ring.append((cx + rx, cy + ry))
    return ring


def point_pad_dist(px: float, py: float, pad: dict) -> float:
    """点 (px, py) 到焊盘边界的最短距离（在焊盘内部为 0）。支持矩形、圆形、椭圆与腰圆形。"""
    w = pad.get("w_mm") or 0.0
    h = pad.get("h_mm") or 0.0
    if w <= 0.0 or h <= 0.0:
        r = max((pad.get("hole_mm") or 0.0) * 0.5, 0.05)
        return max(0.0, math.hypot(px - pad["x_mm"], py - pad["y_mm"]) - r)
    lx, ly = _to_pad_local(px, py, pad)
    shape = (pad.get("shape") or "RECT").upper()
    if shape in ("CIRCLE", "ELLIPSE") and abs(w - h) <= 1e-4:
        return max(0.0, math.hypot(lx, ly) - w * 0.5)
    if shape == "ELLIPSE":
        a, b = w * 0.5, h * 0.5
        if (lx / a) ** 2 + (ly / b) ** 2 <= 1.0:
            return 0.0
        return point_poly_dist(px, py, _ellipse_ring(pad))
    if shape == "OVAL":
        r = min(w, h) * 0.5
        if w >= h:
            half = (w - h) * 0.5
            return max(0.0, point_seg_dist(lx, ly, -half, 0.0, half, 0.0) - r)
        half = (h - w) * 0.5
        return max(0.0, point_seg_dist(lx, ly, 0.0, -half, 0.0, half) - r)
    dx = max(abs(lx) - w * 0.5, 0.0)
    dy = max(abs(ly) - h * 0.5, 0.0)
    return math.hypot(dx, dy)


def _seg_aabb_dist(x1: float, y1: float, x2: float, y2: float, hw: float, hh: float) -> float:
    """局部坐标系下，线段 (x1,y1)-(x2,y2) 到中心在原点的矩形 [-hw,hw]x[-hh,hh] 的最短距离。"""
    # 若任一端点在矩形内，距离为 0
    if (abs(x1) <= hw and abs(y1) <= hh) or (abs(x2) <= hw and abs(y2) <= hh):
        return 0.0
    corners = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
    edges = [(corners[i], corners[(i + 1) % 4]) for i in range(4)]
    for e1, e2 in edges:
        if segs_intersect((x1, y1), (x2, y2), e1, e2):
            return 0.0
    d = min(
        math.hypot(max(abs(x1) - hw, 0.0), max(abs(y1) - hh, 0.0)),
        math.hypot(max(abs(x2) - hw, 0.0), max(abs(y2) - hh, 0.0)),
    )
    for cx, cy in corners:
        d = min(d, point_seg_dist(cx, cy, x1, y1, x2, y2))
    return d


def seg_pad_dist(a1, a2, pad: dict) -> float:
    """线段 a1-a2 到焊盘的最短距离。"""
    w = pad.get("w_mm") or 0.0
    h = pad.get("h_mm") or 0.0
    if w <= 0.0 or h <= 0.0:
        r = max((pad.get("hole_mm") or 0.0) * 0.5, 0.05)
        return max(0.0, point_seg_dist(pad["x_mm"], pad["y_mm"], a1[0], a1[1], a2[0], a2[1]) - r)
    lx1, ly1 = _to_pad_local(a1[0], a1[1], pad)
    lx2, ly2 = _to_pad_local(a2[0], a2[1], pad)
    shape = (pad.get("shape") or "RECT").upper()
    if shape in ("CIRCLE", "ELLIPSE") and abs(w - h) <= 1e-4:
        return max(0.0, point_seg_dist(0.0, 0.0, lx1, ly1, lx2, ly2) - w * 0.5)
    if shape == "ELLIPSE":
        return seg_poly_dist(a1, a2, _ellipse_ring(pad))
    if shape == "OVAL":
        r = min(w, h) * 0.5
        if w >= h:
            half = (w - h) * 0.5
            return max(0.0, seg_seg_dist((lx1, ly1), (lx2, ly2), (-half, 0.0), (half, 0.0)) - r)
        half = (h - w) * 0.5
        return max(0.0, seg_seg_dist((lx1, ly1), (lx2, ly2), (0.0, -half), (0.0, half)) - r)
    return _seg_aabb_dist(lx1, ly1, lx2, ly2, w * 0.5, h * 0.5)


def pad_corners(pad: dict) -> list[tuple[float, float]]:
    """焊盘矩形包络的 4 个世界坐标顶点（mm）。"""
    hw = max((pad.get("w_mm") or 0.0) * 0.5, (pad.get("hole_mm") or 0.0) * 0.5, 0.05)
    hh = max((pad.get("h_mm") or 0.0) * 0.5, (pad.get("hole_mm") or 0.0) * 0.5, 0.05)
    ang = pad.get("angle") or 0.0
    cx, cy = pad["x_mm"], pad["y_mm"]
    out = []
    for lx, ly in ((-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)):
        rx, ry = rotate(lx, ly, ang)
        out.append((cx + rx, cy + ry))
    return out


def pad_bbox(pad: dict) -> tuple[float, float, float, float]:
    pts = pad_corners(pad)
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def pad_pad_dist(pa: dict, pb: dict) -> float:
    """两焊盘之间的最短距离（重叠时为 0）。支持圆-圆、圆-任意、椭圆与旋转矩形。"""
    ca_circ, cb_circ = _is_circle_pad(pa), _is_circle_pad(pb)
    if ca_circ and cb_circ:
        return max(0.0, math.hypot(pa["x_mm"] - pb["x_mm"], pa["y_mm"] - pb["y_mm"]) - (pa["w_mm"] + pb["w_mm"]) * 0.5)
    if ca_circ:
        return max(0.0, point_pad_dist(pa["x_mm"], pa["y_mm"], pb) - pa["w_mm"] * 0.5)
    if cb_circ:
        return max(0.0, point_pad_dist(pb["x_mm"], pb["y_mm"], pa) - pb["w_mm"] * 0.5)
    ca = _ellipse_ring(pa) if _is_ellipse_pad(pa) else pad_corners(pa)
    cb = _ellipse_ring(pb) if _is_ellipse_pad(pb) else pad_corners(pb)
    # 任一顶点落在对方焊盘内即重叠
    for x, y in ca:
        if point_pad_dist(x, y, pb) <= 1e-9:
            return 0.0
    for x, y in cb:
        if point_pad_dist(x, y, pa) <= 1e-9:
            return 0.0
    ea = [(ca[i], ca[(i + 1) % len(ca)]) for i in range(len(ca))]
    eb = [(cb[i], cb[(i + 1) % len(cb)]) for i in range(len(cb))]
    d = float("inf")
    for s1 in ea:
        for s2 in eb:
            d = min(d, seg_seg_dist(s1[0], s1[1], s2[0], s2[1]))
            if d == 0.0:
                return 0.0
    return d


def point_in_poly(px: float, py: float, ring: list[tuple[float, float]]) -> bool:
    """射线法判断点是否在多边形内（含边界近似）。"""
    n = len(ring)
    if n < 3:
        return False
    inside = False
    x1, y1 = ring[-1]
    for x2, y2 in ring:
        if point_seg_dist(px, py, x1, y1, x2, y2) <= 1e-6:
            return True
        if ((y1 > py) != (y2 > py)) and (px < (x2 - x1) * (py - y1) / (y2 - y1 + 1e-30) + x1):
            inside = not inside
        x1, y1 = x2, y2
    return inside


def point_poly_dist(px: float, py: float, ring: list[tuple[float, float]]) -> float:
    """点到多边形区域的距离（内部为 0）。"""
    if point_in_poly(px, py, ring):
        return 0.0
    if len(ring) < 2:
        return float("inf")
    d = float("inf")
    x1, y1 = ring[-1]
    for x2, y2 in ring:
        d = min(d, point_seg_dist(px, py, x1, y1, x2, y2))
        x1, y1 = x2, y2
    return d


def seg_poly_dist(a1, a2, ring: list[tuple[float, float]]) -> float:
    """线段 a1-a2 到多边形区域的最短距离（端点在内部或穿越多边形边时为 0）。"""
    if len(ring) < 3:
        return float("inf")
    if point_in_poly(a1[0], a1[1], ring) or point_in_poly(a2[0], a2[1], ring):
        return 0.0
    d = float("inf")
    p1 = ring[-1]
    for p2 in ring:
        cur = seg_seg_dist(a1, a2, p1, p2)
        if cur == 0.0:
            return 0.0
        if cur < d:
            d = cur
        p1 = p2
    return d


def arc_points(
    p0: tuple[float, float], p1: tuple[float, float], sweep_deg: float, n: int = 12
) -> list[tuple[float, float]]:
    """把嘉立创 Y 轴朝上坐标系中的圆弧段离散为折线顶点序列（正角度为逆时针）。"""
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    chord = math.hypot(dx, dy)
    if chord <= 1e-12 or abs(sweep_deg) <= 1e-6:
        return [p1]
    half_rad = math.radians(abs(sweep_deg)) * 0.5
    sin_h = math.sin(half_rad)
    if abs(sin_h) <= 1e-12:
        return [p1]
    r = chord / (2.0 * sin_h)
    h = r * math.cos(half_rad)
    sgn = 1.0 if sweep_deg > 0 else -1.0
    lx, ly = -dy / chord, dx / chord
    cx = (p0[0] + p1[0]) * 0.5 + sgn * lx * h
    cy = (p0[1] + p1[1]) * 0.5 + sgn * ly * h
    a0 = math.atan2(p0[1] - cy, p0[0] - cx)
    total = math.radians(abs(sweep_deg))
    steps = max(2, n)
    return [
        (cx + r * math.cos(a0 + sgn * total * k / steps), cy + r * math.sin(a0 + sgn * total * k / steps))
        for k in range(1, steps + 1)
    ]


def _ray_inside_ring(px: float, py: float, ring: list) -> bool:
    """纯射线法奇偶计数（不做边界吸附，避免带孔多边形内环边界双翻转）。"""
    if len(ring) < 3:
        return False
    inside = False
    x1, y1 = ring[-1][0], ring[-1][1]
    for pt in ring:
        x2, y2 = pt[0], pt[1]
        if ((y1 > py) != (y2 > py)) and (px < (x2 - x1) * (py - y1) / (y2 - y1 + 1e-30) + x1):
            inside = not inside
        x1, y1 = x2, y2
    return inside


def rings_bbox(rings: list) -> tuple[float, float, float, float]:
    """带孔多边形（外环 + 0..k 个挖空内环）的外接矩形。"""
    xs = [pt[0] for ring in rings for pt in ring]
    ys = [pt[1] for ring in rings for pt in ring]
    if not xs:
        return (0.0, 0.0, 0.0, 0.0)
    return (min(xs), min(ys), max(xs), max(ys))


def point_rings_boundary_dist(px: float, py: float, rings: list) -> float:
    """点 (px, py) 到带孔多边形所有环边界的最短距离。"""
    d = float("inf")
    for ring in rings:
        if len(ring) < 2:
            continue
        x1, y1 = ring[-1][0], ring[-1][1]
        for pt in ring:
            x2, y2 = pt[0], pt[1]
            cur = point_seg_dist(px, py, x1, y1, x2, y2)
            if cur < d:
                d = cur
            x1, y1 = x2, y2
    return d


def point_in_rings(px: float, py: float, rings: list) -> bool:
    """按奇偶规则（even-odd）判断点是否落在带挖空内环的多边形铜区内（含边界）。"""
    if not rings:
        return False
    if point_rings_boundary_dist(px, py, rings) <= 1e-6:
        return True
    parity = sum(1 for ring in rings if len(ring) >= 3 and _ray_inside_ring(px, py, ring))
    return (parity % 2) == 1


def point_in_rings_strict(px: float, py: float, rings: list, tol_mm: float = 0.005) -> bool:
    """严格内点判定：落在奇偶填充区内，且距任意内外环边界超过 tol_mm（排除擦边和挖空洞内）。"""
    if not rings:
        return False
    if point_rings_boundary_dist(px, py, rings) <= tol_mm:
        return False
    parity = sum(1 for ring in rings if len(ring) >= 3 and _ray_inside_ring(px, py, ring))
    return (parity % 2) == 1


def rings_touch_point(px: float, py: float, rings: list, tol_mm: float = 0.05) -> bool:
    """判断点是否与带孔多边形铜区接触（在铜区内，或距铜区边界 <= tol_mm）。"""
    if not rings:
        return False
    if point_in_rings(px, py, rings):
        return True
    return point_rings_boundary_dist(px, py, rings) <= tol_mm


def rings_touch_seg(a1, a2, rings: list, tol_mm: float = 0.05) -> bool:
    """判断线段是否与带孔多边形铜区接触（用于同网连通判定，扣除挖空内环）。"""
    if not rings:
        return False
    mid = ((a1[0] + a2[0]) * 0.5, (a1[1] + a2[1]) * 0.5)
    if any(point_in_rings(pt[0], pt[1], rings) for pt in (a1, a2, mid)):
        return True
    for ring in rings:
        if len(ring) < 2:
            continue
        p1 = ring[-1]
        for p2 in ring:
            if seg_seg_dist(a1, a2, p1, p2) <= tol_mm:
                return True
            p1 = p2
    return False


def rings_overlap_via(
    rings: list, vx: float, vy: float, radius_mm: float, tol_mm: float = 0.005
) -> list[float] | None:
    """检查过孔圆盘与带挖空多边形铜区是否发生真实物理重叠；重叠时返回定位坐标。"""
    if point_in_rings_strict(vx, vy, rings, tol_mm):
        return [round(vx, 3), round(vy, 3)]
    thr = radius_mm - tol_mm
    if thr > 0.0 and point_rings_boundary_dist(vx, vy, rings) < thr:
        return [round(vx, 3), round(vy, 3)]
    return None


def rings_overlap_track(
    rings: list, a1, a2, half_width_mm: float, tol_mm: float = 0.005
) -> list[float] | None:
    """检查具有线宽的走线胶囊体与带挖空多边形铜区是否发生真实物理重叠（自动避开合规挖空通道）。"""
    mid = ((a1[0] + a2[0]) * 0.5, (a1[1] + a2[1]) * 0.5)
    for px, py in (mid, a1, a2):
        if point_in_rings_strict(px, py, rings, tol_mm):
            return [round(px, 3), round(py, 3)]
    thr = half_width_mm - tol_mm
    if thr > 0.0:
        for ring in rings:
            if len(ring) < 2:
                continue
            p1 = ring[-1]
            for p2 in ring:
                if seg_seg_dist(a1, a2, p1, p2) < thr:
                    return seg_seg_closest_midpoint(a1, a2, p1, p2)
                p1 = p2
    return None


def rings_overlap_pad(rings: list, pad: dict, tol_mm: float = 0.005) -> list[float] | None:
    """检查焊盘与带挖空多边形铜区是否发生真实物理重叠（自动豁免铺铜避让挖空洞内的异网焊盘）。"""
    px, py = pad["x_mm"], pad["y_mm"]
    if point_in_rings_strict(px, py, rings, tol_mm):
        return [round(px, 3), round(py, 3)]
    shrunk = dict(pad)
    shrunk["w_mm"] = max((pad.get("w_mm") or 0.0) - 2.0 * tol_mm, 0.002)
    shrunk["h_mm"] = max((pad.get("h_mm") or 0.0) - 2.0 * tol_mm, 0.002)
    if shrunk.get("hole_mm"):
        shrunk["hole_mm"] = max((pad.get("hole_mm") or 0.0) - 2.0 * tol_mm, 0.002)
    for ring in rings:
        if len(ring) < 2:
            continue
        p1 = ring[-1]
        for p2 in ring:
            if seg_pad_dist(p1, p2, shrunk) <= 1e-9:
                return [round(px, 3), round(py, 3)]
            p1 = p2
    return None


def rings_touch_pad(rings: list, pad: dict, tol_mm: float = 0.05) -> bool:
    """判断焊盘是否与带孔多边形铜区发生真实物理接触（中心在铜区内或边界距离 <= tol_mm，扣除挖空洞）。"""
    if not rings:
        return False
    px, py = pad["x_mm"], pad["y_mm"]
    if point_in_rings(px, py, rings):
        return True
    for ring in rings:
        if len(ring) < 2:
            continue
        p1 = ring[-1]
        for p2 in ring:
            if seg_pad_dist(p1, p2, pad) <= tol_mm:
                return True
            p1 = p2
    return False


def rings_touch_via(rings: list, vx: float, vy: float, radius_mm: float, tol_mm: float = 0.05) -> bool:
    """判断过孔圆盘是否与带孔多边形铜区发生真实物理接触（扣除挖空洞）。"""
    if not rings:
        return False
    if point_in_rings(vx, vy, rings):
        return True
    return point_rings_boundary_dist(vx, vy, rings) <= max(radius_mm, 0.0) + tol_mm


def _rings_x_spans_at_y(rings: list, y: float) -> list[tuple[float, float]]:
    """计算水平扫描线 y 与奇偶带孔多边形 rings 的填充 X 区间列表 [(xl, xr), ...]。"""
    xs: list[float] = []
    for ring in rings:
        if len(ring) < 3:
            continue
        x1, y1 = ring[-1][0], ring[-1][1]
        for pt in ring:
            x2, y2 = pt[0], pt[1]
            if (y1 > y) != (y2 > y):
                xs.append(x1 + (y - y1) * (x2 - x1) / (y2 - y1))
            x1, y1 = x2, y2
    xs.sort()
    return [(xs[k], xs[k + 1]) for k in range(0, len(xs) - 1, 2) if xs[k + 1] > xs[k]]


def rings_overlap_rings(rings_a: list, rings_b: list, tol_mm: float = 0.005) -> list[float] | None:
    """检查两块带挖空多边形铜区是否发生真实面积重叠（含完全重合、反向环及同外框异孔洞情形）。"""
    eff_tol = max(tol_mm, 0.0)
    for ring in rings_a:
        n = len(ring)
        for i, pt in enumerate(ring):
            if point_in_rings_strict(pt[0], pt[1], rings_b, eff_tol):
                return [round(pt[0], 3), round(pt[1], 3)]
            nxt = ring[(i + 1) % n]
            mx, my = (pt[0] + nxt[0]) * 0.5, (pt[1] + nxt[1]) * 0.5
            if point_in_rings_strict(mx, my, rings_b, eff_tol):
                return [round(mx, 3), round(my, 3)]
    for ring in rings_b:
        n = len(ring)
        for i, pt in enumerate(ring):
            if point_in_rings_strict(pt[0], pt[1], rings_a, eff_tol):
                return [round(pt[0], 3), round(pt[1], 3)]
            nxt = ring[(i + 1) % n]
            mx, my = (pt[0] + nxt[0]) * 0.5, (pt[1] + nxt[1]) * 0.5
            if point_in_rings_strict(mx, my, rings_a, eff_tol):
                return [round(mx, 3), round(my, 3)]

    slab_ys: set[float] = {float(pt[1]) for r in (*rings_a, *rings_b) for pt in r}
    # 十字交叉及交点采样
    for ra in rings_a:
        if len(ra) < 2:
            continue
        a1 = ra[-1]
        for a2 in ra:
            for rb in rings_b:
                if len(rb) < 2:
                    continue
                b1 = rb[-1]
                for b2 in rb:
                    if segs_intersect(a1, a2, b1, b2):
                        ix, iy = seg_seg_closest_midpoint(a1, a2, b1, b2)
                        slab_ys.add(float(iy))
                        dx_a, dy_a = a2[0] - a1[0], a2[1] - a1[1]
                        la = math.hypot(dx_a, dy_a)
                        if la > 4.0 * eff_tol and eff_tol > 0.0:
                            step = 2.0 * eff_tol / la
                            for sgn in (-1.0, 1.0):
                                tx, ty = ix + sgn * step * dx_a, iy + sgn * step * dy_a
                                if point_in_rings_strict(tx, ty, rings_b, eff_tol * 0.5):
                                    return [ix, iy]
                    b1 = b2
            a1 = a2

    # 梯形扫描线分解：精确捕获完全重合轮廓、同外环不同挖空孔洞及任意对称重叠区域的内点见证
    ys_sorted = sorted(slab_ys)
    for k in range(len(ys_sorted) - 1):
        y0, y1 = ys_sorted[k], ys_sorted[k + 1]
        if y1 - y0 <= 2.0 * eff_tol:
            continue
        ym = (y0 + y1) * 0.5
        spans_a = _rings_x_spans_at_y(rings_a, ym)
        if not spans_a:
            continue
        spans_b = _rings_x_spans_at_y(rings_b, ym)
        if not spans_b:
            continue
        for al, ar in spans_a:
            for bl, br in spans_b:
                ol = al if al > bl else bl
                or_ = ar if ar < br else br
                if or_ - ol <= 2.0 * eff_tol:
                    continue
                for t in (0.5, 0.25, 0.75):
                    xm = ol + (or_ - ol) * t
                    if point_in_rings_strict(xm, ym, rings_a, eff_tol) and point_in_rings_strict(xm, ym, rings_b, eff_tol):
                        return [round(xm, 3), round(ym, 3)]
    return None


def rings_touch_rings(rings_a: list, rings_b: list, tol_mm: float = 0.05) -> bool:
    """判断两块同网带孔多边形铜区是否相连（面积重叠或边界距离 <= tol_mm）。"""
    if not rings_a or not rings_b:
        return False
    if rings_overlap_rings(rings_a, rings_b, 0.0) is not None:
        return True
    for ra in rings_a:
        if len(ra) < 2:
            continue
        a1 = ra[-1]
        for a2 in ra:
            for rb in rings_b:
                if len(rb) < 2:
                    continue
                b1 = rb[-1]
                for b2 in rb:
                    if seg_seg_dist(a1, a2, b1, b2) <= tol_mm:
                        return True
                    b1 = b2
            a1 = a2
    return False


class GridIndex:
    """简单 2D 网格索引，把几何近邻查询从 O(N^2) 降到接近 O(N)。"""

    def __init__(self, cell_mm: float = 2.0):
        self.cell = cell_mm
        self.buckets: dict[tuple[int, int], list[int]] = defaultdict(list)

    def _cells(self, bbox: tuple[float, float, float, float]):
        x0, y0, x1, y1 = bbox
        c = self.cell
        ix0, ix1 = math.floor(x0 / c), math.floor(x1 / c)
        iy0, iy1 = math.floor(y0 / c), math.floor(y1 / c)
        for ix in range(ix0, ix1 + 1):
            for iy in range(iy0, iy1 + 1):
                yield ix, iy

    def insert(self, idx: int, bbox: tuple[float, float, float, float]) -> None:
        for key in self._cells(bbox):
            self.buckets[key].append(idx)

    def query(self, bbox: tuple[float, float, float, float]) -> set[int]:
        out: set[int] = set()
        for key in self._cells(bbox):
            out.update(self.buckets.get(key, ()))
        return out
