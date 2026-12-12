"""电气规则检查，只依赖标准库，输入是 ``build_board()`` 得到的 Board。

每条发现是一个 dict：rule、severity（必改 / 风险 / 建议）、message（中文）、
refs（位号列表）、nets（网络名列表）、at_mm（[x, y] 毫米，没有坐标时为 None）。

E1 单点网络：网络只连了 1 个焊盘，且没有走线、过孔、铺铜接到它。
E2 未接网络的焊盘：≥2 个焊盘的器件里有焊盘没有网络，只列出来供复核。
E3 网络名异常：自动生成的名字；或两个网络名只有大小写不同。
E4 孤立铜：走线、过孔所属的网络在任何焊盘上都不存在。
"""
from __future__ import annotations

from collections import Counter, defaultdict

SEV_MUST, SEV_RISK, SEV_HINT = "必改", "风险", "建议"
SEVERITY_ORDER = {SEV_MUST: 0, SEV_RISK: 1, SEV_HINT: 2}
AUTO_NET_PREFIXES = ("Net-(", "$", "N$")
# KiCad 给每个没连线的引脚起名 unconnected-(...)：这是"有意不接"，按无网络处理（归入 E2 复核），不算单点网络或怪名
NC_NET_PREFIX = "unconnected-"


def _net(p: dict):
    n = p["net"]
    return None if (not n or n.startswith(NC_NET_PREFIX)) else n


def _ref(pad: dict) -> str:
    return pad["ref"] or f"<{pad['component']}>"


def _finding(rule, severity, message, refs=(), nets=(), at_mm=None) -> dict:
    return {"rule": rule, "severity": severity, "message": message,
            "refs": sorted(set(refs)), "nets": list(nets), "at_mm": at_mm}


def _sort_key(f: dict):
    at = f["at_mm"] or []
    return (f["rule"], f["nets"], SEVERITY_ORDER[f["severity"]], f["refs"], list(at), f["message"])


def run_electrical(board) -> list[dict]:
    """检查一块板，返回按确定顺序排好的发现列表（没有问题则为空列表）。"""
    out = []
    pads = board.pad_nets
    pads_by_net = defaultdict(list)
    pads_by_comp = defaultdict(list)
    for p in pads:
        if _net(p):
            pads_by_net[_net(p)].append(p)
        pads_by_comp[p["component"]].append(p)
    # 微小线段在编辑器里不存在，不算作连接
    tracks = [t for t in board.tracks if not t.get("micro")]
    track_nets = {t["net"] for t in tracks if t["net"]}
    via_nets = {v["net"] for v in board.vias if v["net"]}
    pour_nets = {q["net"] for q in board.pours if q["net"]}

    # E1 单点网络
    for net, ps in sorted(pads_by_net.items()):
        if len(ps) == 1 and net not in track_nets | via_nets | pour_nets:
            out.append(_finding(
                "E1", SEV_RISK,
                f"网络 {net} 只连了 1 个焊盘 {_ref(ps[0])}.{ps[0]['pad']}，"
                "没有走线、过孔或铺铜接到它，疑似悬空",
                refs=[_ref(ps[0])], nets=[net]))

    # E2 未接网络的焊盘（只列出供复核，很多是故意不接的 NC 脚）
    for cid, ps in sorted(pads_by_comp.items(), key=lambda kv: _ref(kv[1][0])):
        free = [p for p in ps if not _net(p)]
        if len(ps) >= 2 and free:
            out.append(_finding(
                "E2", SEV_HINT,
                f"{_ref(ps[0])} 有 {len(free)} 个焊盘未接网络（引脚 "
                f"{', '.join(sorted(p['pad'] for p in free))}），请复核是有意不接还是漏接",
                refs=[_ref(ps[0])]))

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
    for names in sorted(by_lower.values(), key=sorted):
        if len(names) > 1:
            names = sorted(names)
            out.append(_finding(
                "E3", SEV_MUST,
                f"网络名 {' 与 '.join(names)} 只有大小写不同，可能是同一网络被拆成了两个",
                refs=[_ref(p) for n in names for p in pads_by_net[n]], nets=names))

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

    out.sort(key=_sort_key)
    return out
