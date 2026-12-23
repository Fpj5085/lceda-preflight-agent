"""纯标准库嘉立创 EDA 专业版原理图（.esch2）只读解析模块。

解析工程目录下 ``sch/**/*.esch2`` 中的 ``SYMBOL``、``DEVICE`` 与 ``SCH_PAGE`` 记录：
- 提取器件位号、型号/参数（Value / Manufacturer Part / Description / Footprint）；
- 按元件旋转与镜像变换计算每个引脚的原理图坐标；
- 基于导线（LINE / WIRE）、T 型接点、网络标签/电源符号（Global Net Name / 网络端口 Name）构建连通图；
- 识别有意悬空标记（NO_CONNECT 属性、NONETFLAG 图元及 NC 类型引脚），供 E7/E8 规则使用。
"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from .records import parse_documents

_CAP_UNIT_RE = re.compile(
    r"(?<![A-Za-z0-9_])(\d+(?:\.\d+)?)\s*(mF|uF|µF|μF|nF|pF)(?![A-Za-z0-9_])",
    re.IGNORECASE,
)
_CAP_RKM_RE = re.compile(
    r"(?<![A-Za-z0-9_.])(\d+)\s*([uµμnp])\s*(\d+)(?![A-Za-z0-9_])",
    re.IGNORECASE,
)
_CAP_BARE_U_RE = re.compile(
    r"(?<![A-Za-z0-9_])(\d+(?:\.\d+)?)\s*([uµμ])(?![A-Za-z0-9_])",
    re.IGNORECASE,
)
_CAP_EIA_PAREN_RE = re.compile(r"\((\d{3})\)")
_CAP_EIA_MPN_RE = re.compile(r"[A-Z](\d{3})[JKMZ]", re.IGNORECASE)

_RES_UNIT_RE = re.compile(
    r"(?<![A-Za-z0-9_])(\d+(?:\.\d+)?)\s*(mΩ|mOhm|mR|kΩ|kOhm|KΩ|KOhm|k|K|MΩ|MOhm|M|Ω|Ohm|ohm|R|r)(?![A-Za-z0-9_])",
)
_RES_RKM_RE = re.compile(
    r"(?<![A-Za-z0-9_.])(\d+)([RrKkMm])(\d+)(?![A-Za-z0-9_])",
)

_HIGH_ESR_RE = re.compile(
    r"(tant|钽|elec|电解|铝|polymer|固态|case-[abcd]|3216-18|3528-21|6032|7343|cap-th|radial|smd_d\d)",
    re.IGNORECASE,
)
_NC_PIN_NAMES = {"NC", "N.C.", "N/C", "DNC", "NO_CONNECT", "NOCONNECT"}
_NC_PIN_TYPES = {"NC", "NOCONNECT", "NO_CONNECT", "NOTCONNECTED", "UNCONNECTED"}
_TRUTHY = {"yes", "true", "1", "y"}


def parse_capacitance_uf(text: str | None, allow_eia: bool = False) -> float | None:
    """从器件参数/型号文本中解析标称电容值（单位：µF）。无法识别时返回 None。"""
    if not text:
        return None
    s = str(text)
    m = _CAP_UNIT_RE.search(s)
    if m:
        val = float(m.group(1))
        u = m.group(2).lower()
        if u == "mf":
            return val * 1000.0
        if u in ("uf", "µf", "μf"):
            return val
        if u == "nf":
            return val * 1e-3
        if u == "pf":
            return val * 1e-6
    m = _CAP_RKM_RE.search(s)
    if m:
        val = float(f"{m.group(1)}.{m.group(3)}")
        u = m.group(2).lower()
        if u in ("u", "µ", "μ"):
            return val
        if u == "n":
            return val * 1e-3
        if u == "p":
            return val * 1e-6
    m = _CAP_BARE_U_RE.search(s)
    if m:
        return float(m.group(1))
    if allow_eia:
        code = None
        mp = _CAP_EIA_PAREN_RE.search(s)
        if mp:
            code = mp.group(1)
        else:
            mm_ = _CAP_EIA_MPN_RE.search(s)
            if mm_:
                code = mm_.group(1)
        if code and code[2].isdigit():
            base = int(code[:2])
            exp = int(code[2])
            if base >= 10 and exp <= 7:
                pf = base * (10 ** exp)
                return pf * 1e-6
    return None


def parse_resistance_ohm(text: str | None) -> float | None:
    """从电阻参数文本中解析阻值（单位：Ω）。"""
    if not text:
        return None
    s = str(text)
    m = _RES_UNIT_RE.search(s)
    if m:
        val = float(m.group(1))
        u = m.group(2)
        if u.startswith("m"):
            return val * 1e-3
        if u.startswith("M"):
            return val * 1e6
        if u[0] in ("k", "K"):
            return val * 1e3
        return val
    m = _RES_RKM_RE.search(s)
    if m:
        val = float(f"{m.group(1)}.{m.group(3)}")
        u = m.group(2)
        if u == "m":
            return val * 1e-3
        if u in ("k", "K"):
            return val * 1e3
        if u == "M":
            return val * 1e6
        return val
    return None


def is_high_esr_cap_text(text: str | None) -> bool:
    """判断电容文本/封装名是否表明钽电容、铝电解或固态高分子等非纯小封装 MLCC。"""
    return bool(text and _HIGH_ESR_RE.search(str(text)))


@dataclass
class SchPin:
    ref: str
    num: str
    name: str
    pin_type: str
    net: str | None = None
    anon_group: str | None = None
    connected_pins: int = 1
    has_wire: bool = False
    no_connect: bool = False
    sheet: str = ""
    xy: tuple[float, float] = (0.0, 0.0)


@dataclass
class SchComponent:
    id: str
    ref: str
    value: str = ""
    part_name: str = ""
    footprint_name: str = ""
    comp_type: str = ""
    description: str = ""
    convert_to_pcb: bool = True
    pins: list[SchPin] = field(default_factory=list)

    @property
    def combined_text(self) -> str:
        return " ".join(
            x for x in (self.value, self.part_name, self.comp_type, self.description, self.footprint_name) if x
        )


@dataclass
class Schematic:
    sheet_files: list[str] = field(default_factory=list)
    components: dict[str, SchComponent] = field(default_factory=dict)
    pins: list[SchPin] = field(default_factory=list)
    anon_groups: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    net_conflicts: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _parse_bool(val) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    if isinstance(val, str):
        return val.strip().lower() in _TRUTHY
    return False


def _snap_pt(x: float, y: float) -> tuple[float, float]:
    """原理图坐标按 0.05 网格归一，消除旋转三角函数浮点尾差。"""
    return (round(round(float(x) * 20.0) / 20.0, 2), round(round(float(y) * 20.0) / 20.0, 2))


def _place_sch_pin(cx: float, cy: float, px: float, py: float, rotation: float, is_mirror: bool) -> tuple[float, float]:
    """嘉立创 .esch2 符号引脚变换：先逆时针旋转 rotation 度，若 isMirror 为真则对 X 取反，再平移至元件坐标。"""
    rad = math.radians(rotation or 0.0)
    dx = px * math.cos(rad) - py * math.sin(rad)
    dy = px * math.sin(rad) + py * math.cos(rad)
    if is_mirror:
        dx = -dx
    return _snap_pt(cx + dx, cy + dy)


def _point_on_seg(px: float, py: float, x1: float, y1: float, x2: float, y2: float, tol: float = 0.06) -> bool:
    if not (min(x1, x2) - tol <= px <= max(x1, x2) + tol and min(y1, y2) - tol <= py <= max(y1, y2) + tol):
        return False
    dx, dy = x2 - x1, y2 - y1
    l2 = dx * dx + dy * dy
    if l2 <= 1e-12:
        return math.hypot(px - x1, py - y1) <= tol
    t = ((px - x1) * dx + (py - y1) * dy) / l2
    t = 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy)) <= tol


def _attrs_by_parent(doc) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = defaultdict(dict)
    for x in doc.latest("ATTR").values():
        pid = x.get("parentId")
        key = x.get("key")
        if pid is not None and key:
            out[str(pid)][str(key)] = "" if x.get("value") is None else str(x.get("value"))
    return out


def discover_esch2_files(project_or_dir: str | Path) -> list[Path]:
    p = Path(project_or_dir).resolve()
    if p.is_file():
        if p.suffix.lower() == ".esch2":
            return [p]
        root = p.parent
    else:
        root = p
    sch_dir = root / "sch"
    if not sch_dir.is_dir():
        return []
    return sorted(f for f in sch_dir.rglob("*.esch2") if f.is_file())


def load_schematic(project_or_dir: str | Path) -> Schematic | None:
    """读取工程内全部 .esch2 原理图文件；若工程不含原理图则返回 None。"""
    files = discover_esch2_files(project_or_dir)
    if not files:
        return None

    all_docs = []
    for f in files:
        for d in parse_documents(f):
            all_docs.append((f.stem, d))

    # 1. 收集 SYMBOL 定义：uuid -> {"meta": dict, "parts": {partId: [pin_dict, ...]}}
    symbols: dict[str, dict] = {}
    devices: dict[str, dict] = {}
    footprints_meta: dict[str, str] = {}
    for _sheet_name, d in all_docs:
        if d.doc_type == "SYMBOL" and d.uuid:
            meta = next(iter(d.latest("META").values()), {})
            at = _attrs_by_parent(d)
            part_recs = d.latest("PART")
            parts: dict[str | None, list[dict]] = defaultdict(list)
            for pid, p in d.latest("PIN").items():
                if p.get("x") is None or p.get("y") is None:
                    continue
                pa = at.get(str(pid), {})
                pnum = pa.get("Pin Number")
                pname = pa.get("Pin Name") or ""
                ptype = pa.get("Pin Type") or ""
                parts[p.get("partId")].append({
                    "id": str(pid),
                    "num": "" if pnum is None else str(pnum),
                    "name": str(pname),
                    "pin_type": str(ptype),
                    "x": float(p["x"]),
                    "y": float(p["y"]),
                })
            parts_dict = dict(parts)
            aliases: dict[str, list[dict]] = {}
            for idx_p, (pk, pvals) in enumerate(parts_dict.items(), 1):
                if pk is not None:
                    pk_s = str(pk).strip()
                    aliases.setdefault(pk_s, pvals)
                    aliases.setdefault(pk_s.upper(), pvals)
                    if "." in pk_s:
                        suf = pk_s.rsplit(".", 1)[-1].strip()
                        if suf:
                            aliases.setdefault(suf, pvals)
                            aliases.setdefault(suf.upper(), pvals)
                    pt_title = str((part_recs.get(pk) or {}).get("title") or "").strip()
                    if pt_title:
                        aliases.setdefault(pt_title, pvals)
                        aliases.setdefault(pt_title.upper(), pvals)
                        if "." in pt_title:
                            tsuf = pt_title.rsplit(".", 1)[-1].strip()
                            if tsuf:
                                aliases.setdefault(tsuf, pvals)
                                aliases.setdefault(tsuf.upper(), pvals)
                aliases.setdefault(str(idx_p), pvals)
                if 1 <= idx_p <= 26:
                    aliases.setdefault(chr(ord("A") + idx_p - 1), pvals)
            symbols[d.uuid] = {"meta": meta, "parts": parts_dict, "aliases": aliases, "root_attrs": at.get("", {})}
        elif d.doc_type == "DEVICE" and d.uuid:
            meta = next(iter(d.latest("META").values()), {})
            devices[d.uuid] = meta
        elif d.doc_type == "FOOTPRINT" and d.uuid:
            meta = next(iter(d.latest("META").values()), {})
            if meta.get("title"):
                footprints_meta[d.uuid] = str(meta["title"])

    sch = Schematic(sheet_files=[f.name for f in files])
    anon_counter = 0

    # 2. 逐张 SCH_PAGE 解析导线、网络标识、悬空标志与器件引脚连通关系
    page_net_merge: list[tuple[SchPin, str]] = []
    for sheet_name, d in all_docs:
        if d.doc_type != "SCH_PAGE":
            continue
        if d.latest("BUS") or d.latest("BUSENTRY"):
            w_bus = f"原理图页 {sheet_name} 包含总线（BUS/BUSENTRY）图元，离线网表核对仅依赖分支上的显式网络标签"
            if w_bus not in sch.warnings:
                sch.warnings.append(w_bus)
        at = _attrs_by_parent(d)
        uf: dict[tuple, tuple] = {}

        def find(u: tuple) -> tuple:
            uf.setdefault(u, u)
            while uf[u] != u:
                uf[u] = uf[uf[u]]
                u = uf[u]
            return u

        def union(u: tuple, v: tuple) -> None:
            ru, rv = find(u), find(v)
            if ru != rv:
                uf[ru] = rv

        node_nets: dict[tuple, set[str]] = defaultdict(set)
        wire_pts: set[tuple[float, float]] = set()
        nc_pts: set[tuple[float, float]] = set()
        segs: list[tuple[float, float, float, float, tuple]] = []

        # 导线线段与 WIRE 网络属性
        for lid, l in d.latest("LINE").items():
            if None in (l.get("startX"), l.get("startY"), l.get("endX"), l.get("endY")):
                continue
            p1 = _snap_pt(l["startX"], l["startY"])
            p2 = _snap_pt(l["endX"], l["endY"])
            wire_pts.add(p1)
            wire_pts.add(p2)
            n1, n2 = ("pt", p1[0], p1[1]), ("pt", p2[0], p2[1])
            lg = l.get("lineGroup")
            w_node = ("wg", str(lg)) if lg else ("line", str(lid))
            union(n1, w_node)
            union(n2, w_node)
            if lg:
                wnet = (at.get(str(lg), {}).get("NET") or at.get(str(lg), {}).get("Net") or "").strip()
                if wnet:
                    node_nets[w_node].add(wnet)
            segs.append((p1[0], p1[1], p2[0], p2[1], n1))

        # 直接网络标签 / 悬空标志图元（兼容简化合成记录与旧版记录）
        for rtype in ("NETLABEL", "NETFLAG", "NETPORT"):
            for nid, nb in d.latest(rtype).items():
                if nb.get("x") is None or nb.get("y") is None:
                    continue
                pt = _snap_pt(nb["x"], nb["y"])
                n_node = ("pt", pt[0], pt[1])
                find(n_node)
                val = (
                    nb.get("net")
                    or nb.get("netName")
                    or nb.get("name")
                    or nb.get("value")
                    or at.get(str(nid), {}).get("NET")
                    or at.get(str(nid), {}).get("Global Net Name")
                    or at.get(str(nid), {}).get("Name")
                    or ""
                ).strip()
                if val:
                    node_nets[n_node].add(val)

        for rtype in ("NONETFLAG", "NOCONNECT", "NC"):
            for _nid, nb in d.latest(rtype).items():
                if nb.get("x") is not None and nb.get("y") is not None:
                    nc_pts.add(_snap_pt(nb["x"], nb["y"]))

        # 扫描器件与电源/端口/NC 符号实例
        sheet_pins: list[tuple[SchPin, tuple]] = []
        for cid, c in d.latest("COMPONENT").items():
            if c.get("x") is None or c.get("y") is None:
                continue
            cx, cy = float(c["x"]), float(c["y"])
            rot = float(c.get("rotation") or c.get("angle") or 0.0)
            mir = _parse_bool(c.get("isMirror") if c.get("isMirror") is not None else c.get("mirror"))
            ca = at.get(str(cid), {})
            raw_ref = (ca.get("Designator") or "").strip()
            sym_uuid = ca.get("Symbol") or ""
            sym_info = symbols.get(sym_uuid)
            sym_meta = (sym_info or {}).get("meta") or {}
            sym_title = str(sym_meta.get("title") or "")
            is_multi_part_sym = bool(sym_info and len(sym_info["parts"]) > 1)

            ref = raw_ref
            unit_hint = ""
            if raw_ref:
                m_dot = re.match(r"^([A-Za-z]+\d+)\.(\d+|[A-Za-z])$", raw_ref)
                if m_dot:
                    ref, unit_hint = m_dot.group(1), m_dot.group(2)
                elif is_multi_part_sym:
                    m_let = re.match(r"^([A-Za-z]+\d+)([A-Z])$", raw_ref)
                    if m_let:
                        ref, unit_hint = m_let.group(1), m_let.group(2)

            # 获取该实例使用的符号引脚列表（支持 partId、subPartName/SubPartName 与多单元位号后缀）
            pin_defs: list[dict] = []
            if sym_info and sym_info["parts"]:
                part_id = c.get("partId")
                if part_id in sym_info["parts"]:
                    pin_defs = sym_info["parts"][part_id]
                else:
                    aliases = sym_info.get("aliases") or {}
                    cand_keys: list[str] = []
                    for raw_k in (
                        part_id,
                        c.get("subPartName"),
                        ca.get("SubPartName"),
                        ca.get("subPartName"),
                        ca.get("Part"),
                        unit_hint,
                    ):
                        if raw_k is not None and str(raw_k).strip():
                            ks = str(raw_k).strip()
                            cand_keys.append(ks)
                            cand_keys.append(ks.upper())
                            if "." in ks:
                                ks_suf = ks.rsplit(".", 1)[-1].strip()
                                if ks_suf:
                                    cand_keys.append(ks_suf)
                                    cand_keys.append(ks_suf.upper())
                    for ck in cand_keys:
                        if ck in aliases:
                            pin_defs = aliases[ck]
                            break
                    if not pin_defs and len(sym_info["parts"]) == 1:
                        pin_defs = next(iter(sym_info["parts"].values()))

            # 无位号组件：电源/地符号、网络端口、图框或 NC 标志符号
            if not ref:
                upper_clue = f"{sym_title} {ca.get('Name', '')} {c.get('partId', '')}".upper()
                if any(tok in upper_clue for tok in ("NOCONNECT", "NONET", "NC_FLAG", "NC-FLAG")):
                    if pin_defs:
                        for pd in pin_defs:
                            nc_pts.add(_place_sch_pin(cx, cy, pd["x"], pd["y"], rot, mir))
                    else:
                        nc_pts.add(_snap_pt(cx, cy))
                    continue
                gnn = (ca.get("Global Net Name") or "").strip()
                raw_name = (ca.get("Name") or "").strip()
                net_val = gnn or (raw_name if (raw_name and not raw_name.startswith("={") and sym_meta.get("docType") in (18, 19, 20, None)) else "")
                # 排除 A4 图框等无引脚装饰组件
                if net_val and (pin_defs or gnn):
                    pts = (
                        [_place_sch_pin(cx, cy, pd["x"], pd["y"], rot, mir) for pd in pin_defs]
                        if pin_defs
                        else [_snap_pt(cx, cy)]
                    )
                    for pt in pts:
                        p_node = ("pt", pt[0], pt[1])
                        find(p_node)
                        wire_pts.add(pt)
                        node_nets[p_node].add(net_val)
                continue

            # 常规元器件
            dev_meta = devices.get(ca.get("Device") or "", {})
            dev_attrs = dev_meta.get("attributes") if isinstance(dev_meta.get("attributes"), dict) else {}
            conv = str(ca.get("Convert to PCB") or dev_attrs.get("Convert to PCB") or "yes").strip().lower() != "no"
            val_str = (
                ca.get("Value")
                or dev_attrs.get("Value")
                or (ca.get("Name") if ca.get("Name") and not ca["Name"].startswith("={") else "")
                or ""
            ).strip()
            part_str = (
                ca.get("Manufacturer Part")
                or dev_attrs.get("Manufacturer Part")
                or str(dev_meta.get("title") or "")
                or sym_title
            ).strip()
            fp_uuid_or_name = (
                ca.get("Supplier Footprint")
                or dev_attrs.get("Supplier Footprint")
                or footprints_meta.get(ca.get("Footprint") or "", "")
                or ca.get("Footprint")
                or ""
            ).strip()
            comp_type = (
                ca.get("Type")
                or dev_attrs.get("Type")
                or " ".join(str(t) for t in (dev_meta.get("tags") or sym_meta.get("tags") or ()))
            ).strip()
            desc_str = (
                ca.get("Description")
                or dev_attrs.get("Description")
                or str(sym_meta.get("description") or "")
            ).strip()

            comp_obj = sch.components.get(ref)
            if comp_obj is None:
                comp_obj = SchComponent(
                    id=str(cid),
                    ref=ref,
                    value=val_str,
                    part_name=part_str,
                    footprint_name=fp_uuid_or_name,
                    comp_type=comp_type,
                    description=desc_str,
                    convert_to_pcb=conv,
                )
                sch.components[ref] = comp_obj

            for pd in pin_defs:
                pt = _place_sch_pin(cx, cy, pd["x"], pd["y"], rot, mir)
                p_node = ("pt", pt[0], pt[1])
                find(p_node)
                pin_attr = at.get(f"{cid}-{pd['id']}", {}) or at.get(pd["id"], {})
                nc_attr = str(
                    pin_attr.get("NO_CONNECT")
                    or pin_attr.get("No Connect")
                    or pin_attr.get("noConnect")
                    or ""
                ).strip().lower() in _TRUTHY
                pt_norm = re.sub(r"[\s_-]+", "", pd["pin_type"].upper())
                pn_norm = pd["name"].strip().upper()
                is_nc_pin = nc_attr or (pt_norm in _NC_PIN_TYPES) or (pn_norm in _NC_PIN_NAMES)
                spin = SchPin(
                    ref=ref,
                    num=pd["num"],
                    name=pd["name"],
                    pin_type=pd["pin_type"],
                    no_connect=is_nc_pin,
                    sheet=sheet_name,
                    xy=pt,
                )
                comp_obj.pins.append(spin)
                sch.pins.append(spin)
                sheet_pins.append((spin, p_node))

        # T 型连接：任何已知端点/引脚/网络标签点落在线段内部均并入该线段网络
        all_pt_nodes = [u for u in list(uf) if u[0] == "pt"]
        for u in all_pt_nodes:
            _, px, py = u
            for x1, y1, x2, y2, seg_anchor in segs:
                if _point_on_seg(px, py, x1, y1, x2, y2):
                    union(u, seg_anchor)

        # 检查坐标重合的 NONETFLAG / NC 符号
        for spin, _p_node in sheet_pins:
            if any(math.hypot(spin.xy[0] - nx, spin.xy[1] - ny) <= 0.12 for nx, ny in nc_pts):
                spin.no_connect = True
            if any(_point_on_seg(spin.xy[0], spin.xy[1], x1, y1, x2, y2) for x1, y1, x2, y2, _ in segs) or (
                spin.xy in wire_pts
            ):
                spin.has_wire = True

        # 汇总每个连通分量的网络名与引脚列表，并检测同导线多网络标签冲突
        root_nets: dict[tuple, set[str]] = defaultdict(set)
        for node, names in node_nets.items():
            root_nets[find(node)].update(n for n in names if n)
        root_pins: dict[tuple, list[SchPin]] = defaultdict(list)
        for spin, p_node in sheet_pins:
            root_pins[find(p_node)].append(spin)

        for root, nset in sorted(root_nets.items(), key=lambda kv: sorted(kv[1])):
            if len(nset) >= 2:
                names_c = sorted(nset)
                plist_c = root_pins.get(root, [])
                sch.net_conflicts.append({
                    "sheet": sheet_name,
                    "nets": names_c,
                    "refs": sorted({sp.ref for sp in plist_c if sp.ref}),
                    "pins": sorted({(sp.ref, sp.num) for sp in plist_c if sp.ref and sp.num}),
                })

        for root, plist in root_pins.items():
            names = sorted(root_nets.get(root, ()))
            if names:
                chosen = names[0]
                for sp in plist:
                    sp.net = chosen
                    sp.connected_pins = len(plist)
                    page_net_merge.append((sp, chosen))
            elif len(plist) >= 2:
                anon_counter += 1
                aid = f"__ANON_{anon_counter}__"
                for sp in plist:
                    sp.anon_group = aid
                    sp.connected_pins = len(plist)
                sch.anon_groups[aid] = sorted({(sp.ref, sp.num) for sp in plist if sp.num})
            else:
                plist[0].connected_pins = 1

    # 多单元器件若多个子符号重复声明同一引脚号（如共用电源脚），归并引脚并检测跨单元同脚异网冲突
    deduped_all_pins: list[SchPin] = []
    for ref, comp_obj in sch.components.items():
        by_num: dict[str, list[SchPin]] = defaultdict(list)
        unnumbered: list[SchPin] = []
        for sp in comp_obj.pins:
            if sp.num:
                by_num[sp.num].append(sp)
            else:
                unnumbered.append(sp)
        merged_comp_pins: list[SchPin] = []
        for pnum, sps in by_num.items():
            if len(sps) == 1:
                merged_comp_pins.append(sps[0])
                continue
            distinct_nets = sorted({sp.net for sp in sps if sp.net})
            if len(distinct_nets) >= 2:
                sch.net_conflicts.append({
                    "sheet": sps[0].sheet,
                    "nets": distinct_nets,
                    "refs": [ref],
                    "pins": [(ref, pnum)],
                })
            primary = next((sp for sp in sps if sp.net), None) or next((sp for sp in sps if sp.anon_group), None) or sps[0]
            primary.no_connect = any(sp.no_connect for sp in sps)
            primary.has_wire = any(sp.has_wire for sp in sps)
            primary.connected_pins = max(sp.connected_pins for sp in sps)
            merged_comp_pins.append(primary)
        merged_comp_pins.extend(unnumbered)
        comp_obj.pins = merged_comp_pins
        deduped_all_pins.extend(merged_comp_pins)
    sch.pins = deduped_all_pins

    # 跨页同名网络汇总器件引脚连接数
    by_named_net: dict[str, list[SchPin]] = defaultdict(list)
    for sp in sch.pins:
        if sp.net:
            by_named_net[sp.net].append(sp)
    for net_name, plist in by_named_net.items():
        total = len(plist)
        for sp in plist:
            sp.connected_pins = max(sp.connected_pins, total)

    return sch
