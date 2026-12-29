"""A2（E6 铺铜/实心铜皮短路、E7 .esch2 原理图与图板一致性、E8 电源接口语义）与 A3（D6 阻焊桥/盘中孔、D7 90° 直角）单元测试。"""
import json
import tempfile
import unittest
from pathlib import Path

from preflight.board import Board, load_board
from preflight.rules.electrical import run_electrical
from preflight.rules.process import ProcessLimits, run_process
from preflight.schematic import (
    is_high_esr_cap_text,
    load_schematic,
    parse_capacitance_uf,
    parse_resistance_ohm,
)


def _rec(rtype, rid, body, ticket=1):
    h = {"type": rtype, "ticket": ticket}
    if rid is not None:
        h["id"] = rid
    hs = json.dumps(h, separators=(",", ":"), ensure_ascii=False)
    bs = "" if body is None else json.dumps(body, separators=(",", ":"), ensure_ascii=False)
    return f"{hs}||{bs}|"


def _base_epcb_lines(extra=()):
    return [
        _rec("DOCHEAD", "DOCHEAD", {"docType": "FOOTPRINT", "uuid": "fp-0805"}),
        _rec("META", "META", {"title": "0805_TEST"}),
        _rec("PAD", "p1", {"num": "1", "layerId": 1, "centerX": -40, "centerY": 0, "padAngle": 0,
                           "defaultPad": {"width": 40, "height": 40, "padType": "RECT"}, "topSolderExpansion": 2}),
        _rec("PAD", "p2", {"num": "2", "layerId": 1, "centerX": 40, "centerY": 0, "padAngle": 0,
                           "defaultPad": {"width": 40, "height": 40, "padType": "RECT"}, "topSolderExpansion": 2}),
        _rec("DOCHEAD", "DOCHEAD", {"docType": "PCB", "uuid": "pcb-a23"}),
        _rec("LAYER", '["LAYER",1]', {"layerType": "TOP", "layerName": "Top Layer", "use": True}),
        _rec("LAYER", '["LAYER",2]', {"layerType": "BOTTOM", "layerName": "Bottom Layer", "use": True}),
        _rec("LAYER", '["LAYER",3]', {"layerType": "TOP_SILK", "layerName": "Top Silk", "use": True}),
        _rec("LAYER", '["LAYER",11]', {"layerType": "OUTLINE", "layerName": "Board Outline", "use": True}),
        _rec("POLY", "o1", {"layerId": 11, "path": [0, 0, "L", 2400, 0, 2400, 1600, 0, 1600, 0, 0]}),
        _rec("COMPONENT", "c1", {"layerId": 1, "x": 400, "y": 600, "angle": 0}),
        _rec("ATTR", "a1r", {"parentId": "c1", "key": "Designator", "value": "R1"}),
        _rec("ATTR", "a1f", {"parentId": "c1", "key": "Footprint", "value": "fp-0805"}),
        _rec("COMPONENT", "c2", {"layerId": 1, "x": 1000, "y": 600, "angle": 0}),
        _rec("ATTR", "a2r", {"parentId": "c2", "key": "Designator", "value": "R2"}),
        _rec("ATTR", "a2f", {"parentId": "c2", "key": "Footprint", "value": "fp-0805"}),
        _rec("PAD_NET", '["PAD_NET","c1","1","p1"]', {"padNet": "VCC"}),
        _rec("PAD_NET", '["PAD_NET","c1","2","p2"]', {"padNet": "GND"}),
        _rec("PAD_NET", '["PAD_NET","c2","1","p1"]', {"padNet": "VCC"}),
        _rec("PAD_NET", '["PAD_NET","c2","2","p2"]', {"padNet": "GND"}),
        _rec("LINE", "tv1", {"netName": "VCC", "layerId": 1, "startX": 360, "startY": 600, "endX": 360, "endY": 750, "width": 10}),
        _rec("LINE", "tv2", {"netName": "VCC", "layerId": 1, "startX": 360, "startY": 750, "endX": 410, "endY": 800, "width": 10}),
        _rec("LINE", "tv3", {"netName": "VCC", "layerId": 1, "startX": 410, "startY": 800, "endX": 910, "endY": 800, "width": 10}),
        _rec("LINE", "tv4", {"netName": "VCC", "layerId": 1, "startX": 910, "startY": 800, "endX": 960, "endY": 750, "width": 10}),
        _rec("LINE", "tv5", {"netName": "VCC", "layerId": 1, "startX": 960, "startY": 750, "endX": 960, "endY": 600, "width": 10}),
        _rec("LINE", "tg1", {"netName": "GND", "layerId": 1, "startX": 440, "startY": 600, "endX": 440, "endY": 450, "width": 10}),
        _rec("LINE", "tg2", {"netName": "GND", "layerId": 1, "startX": 440, "startY": 450, "endX": 490, "endY": 400, "width": 10}),
        _rec("LINE", "tg3", {"netName": "GND", "layerId": 1, "startX": 490, "startY": 400, "endX": 990, "endY": 400, "width": 10}),
        _rec("LINE", "tg4", {"netName": "GND", "layerId": 1, "startX": 990, "startY": 400, "endX": 1040, "endY": 450, "width": 10}),
        _rec("LINE", "tg5", {"netName": "GND", "layerId": 1, "startX": 1040, "startY": 450, "endX": 1040, "endY": 600, "width": 10}),
        *extra,
    ]


class PourAndFillShortTests(unittest.TestCase):
    def _board(self, extra=()):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ep = Path(tmp.name) / "pcb" / "B.epcb2"
        ep.parent.mkdir(parents=True)
        ep.write_text("\n".join(_base_epcb_lines(extra)) + "\n", encoding="utf-8")
        return load_board(ep)

    def test_baseline_is_completely_clean(self):
        b = self._board()
        self.assertEqual(run_electrical(b), [])
        self.assertEqual(run_process(b), [])

    def test_e6_solid_fill_overlaps_track_pad_and_via_vs_opposite_layer(self):
        # 1) 顶层 GND FILL 压在顶层 VCC 走线 (650, 800) 上 -> E6 必改
        b_trk = self._board([
            _rec("FILL", "f1", {"netName": "GND", "layerId": 1, "fillStyle": "SOLID",
                                "path": [[600, 770, "L", 700, 770, 700, 830, 600, 830, 600, 770]]}),
        ])
        e6 = [f for f in run_electrical(b_trk) if f["rule"] == "E6"]
        self.assertEqual(len(e6), 1)
        self.assertEqual((e6[0]["severity"], e6[0]["nets"]), ("必改", ["GND", "VCC"]))
        self.assertIn("实心铜皮", e6[0]["message"])

        # 2) 同一区域放在底层（layerId=2），不接触顶层 VCC 走线 -> 0 误报
        b_bot = self._board([
            _rec("FILL", "f1", {"netName": "GND", "layerId": 2, "fillStyle": "SOLID",
                                "path": [[600, 770, "L", 700, 770, 700, 830, 600, 830, 600, 770]]}),
        ])
        self.assertEqual([f for f in run_electrical(b_bot) if f["rule"] == "E6"], [])

        # 3) 顶层 GND FILL 覆盖 R1.1 (360, 600) VCC 焊盘 -> E6 必改且带位号 R1
        b_pad = self._board([
            _rec("FILL", "f2", {"netName": "GND", "layerId": 1, "fillStyle": "SOLID",
                                "path": [[330, 570, "L", 390, 570, 390, 630, 330, 630, 330, 570]]}),
        ])
        e6_pad = [f for f in run_electrical(b_pad) if f["rule"] == "E6"]
        self.assertTrue(any("R1" in f["refs"] for f in e6_pad))

        # 4) 底层 GND FILL 覆盖穿透双层的 VCC 过孔 (650, 800) -> E6 必改
        b_via = self._board([
            _rec("VIA", "vv1", {"netName": "VCC", "centerX": 650, "centerY": 800, "holeDiameter": 12, "viaDiameter": 24}),
            _rec("FILL", "f3", {"netName": "GND", "layerId": 2, "fillStyle": "SOLID",
                                "path": [[620, 770, "L", 680, 770, 680, 830, 620, 830, 620, 770]]}),
        ])
        self.assertEqual(len([f for f in run_electrical(b_via) if f["rule"] == "E6"]), 1)

    def test_e6_poured_cutout_hole_prevents_false_positive_and_stale_poured_caught(self):
        # 底层放置 VCC 过孔 (650, 800)；底层 GND 铺铜外框 [100..2000, 100..1400] mil（POURED 为 10-mil 单位 [10..200, 10..140]）
        # 当 POURED 含避让挖空内环 [61..69, 76..84]（即 610..690, 760..840 mil）包住 (650, 800) 过孔时 -> 0 误报！
        b_cutout_ok = self._board([
            _rec("VIA", "vv1", {"netName": "VCC", "centerX": 650, "centerY": 800, "holeDiameter": 12, "viaDiameter": 24}),
            _rec("POUR", "q1", {"netName": "GND", "layerId": 2, "name": "GND_B",
                                "path": [[100, 100, "L", 2000, 100, 2000, 1400, 100, 1400, 100, 100]]}),
            _rec("POURED", '["POURED","q1"]', {"pourFill": [{"strokeWidth": 0, "fill": True, "path": [
                [10.0, 10.0, "L", 200.0, 10.0, 200.0, 140.0, 10.0, 140.0, 10.0, 10.0],
                [61.0, 76.0, "L", 69.0, 76.0, 69.0, 84.0, 61.0, 84.0, 61.0, 76.0],
            ]}]}),
        ])
        self.assertEqual([f for f in run_electrical(b_cutout_ok) if f["rule"] == "E6"], [])

        # 当陈旧 POURED 未重建挖空（无内环，实心铜直接淹没 (650, 800) 异网过孔）时 -> 必报 E6！
        b_stale_short = self._board([
            _rec("VIA", "vv1", {"netName": "VCC", "centerX": 650, "centerY": 800, "holeDiameter": 12, "viaDiameter": 24}),
            _rec("POUR", "q1", {"netName": "GND", "layerId": 2, "name": "GND_B",
                                "path": [[100, 100, "L", 2000, 100, 2000, 1400, 100, 1400, 100, 100]]}),
            _rec("POURED", '["POURED","q1"]', {"pourFill": [{"strokeWidth": 0, "fill": True, "path": [
                [10.0, 10.0, "L", 200.0, 10.0, 200.0, 140.0, 10.0, 140.0, 10.0, 10.0],
            ]}]}),
        ])
        e6 = [f for f in run_electrical(b_stale_short) if f["rule"] == "E6"]
        self.assertEqual(len(e6), 1)
        self.assertIn("铺铜", e6[0]["message"])

    def test_e6_unnetted_fill_bridging_two_nets(self):
        # 无网络实心铜皮同时搭在 VCC 走线 (y=800) 与 GND 走线 (y=400) 上 -> 桥接短路 E6
        b_bridge = self._board([
            _rec("FILL", "f_un", {"netName": "", "layerId": 1, "fillStyle": "SOLID",
                                  "path": [[640, 390, "L", 660, 390, 660, 810, 640, 810, 640, 390]]}),
        ])
        e6 = [f for f in run_electrical(b_bridge) if f["rule"] == "E6"]
        self.assertEqual(len(e6), 1)
        self.assertEqual(e6[0]["nets"], ["GND", "VCC"])

    def test_e6_coincident_identical_and_same_outer_different_hole_copper_zones(self):
        # Astra P0-04 反例：两块完全重合（含反向顶点顺序）或同外框不同内孔的异网铜区必须检出 E6 短路；完全包在挖空洞内的异网铜岛不误报
        b_coinc = self._board([
            _rec("FILL", "fa", {"netName": "VCC", "layerId": 2, "fillStyle": "SOLID",
                                "path": [[200, 200, "L", 600, 200, 600, 600, 200, 600, 200, 200]]}),
            _rec("FILL", "fb", {"netName": "GND", "layerId": 2, "fillStyle": "SOLID",
                                "path": [[200, 200, "L", 200, 600, 600, 600, 600, 200, 200, 200]]}),
        ])
        e6_c = [f for f in run_electrical(b_coinc) if f["rule"] == "E6"]
        self.assertEqual(len(e6_c), 1)
        self.assertEqual(e6_c[0]["nets"], ["GND", "VCC"])

        # 同外框 [200..600]^2、不同大小挖空孔洞 -> 外环环形铜带重叠，必报 E6
        b_frames = self._board([
            _rec("FILL", "fa2", {"netName": "VCC", "layerId": 2, "fillStyle": "SOLID",
                                 "path": [[200, 200, "L", 600, 200, 600, 600, 200, 600, 200, 200],
                                          [240, 240, "L", 560, 240, 560, 560, 240, 560, 240, 240]]}),
            _rec("FILL", "fb2", {"netName": "GND", "layerId": 2, "fillStyle": "SOLID",
                                 "path": [[200, 200, "L", 600, 200, 600, 600, 200, 600, 200, 200],
                                          [320, 320, "L", 480, 320, 480, 480, 320, 480, 320, 320]]}),
        ])
        self.assertEqual(len([f for f in run_electrical(b_frames) if f["rule"] == "E6"]), 1)

        # 异网孤岛 [320..480]^2 完全位于外框挖空孔洞 [280..520]^2 内部 -> 0 误报
        b_nested_ok = self._board([
            _rec("FILL", "fa3", {"netName": "VCC", "layerId": 2, "fillStyle": "SOLID",
                                 "path": [[200, 200, "L", 600, 200, 600, 600, 200, 600, 200, 200],
                                          [280, 280, "L", 520, 280, 520, 520, 280, 520, 280, 280]]}),
            _rec("FILL", "fb3", {"netName": "GND", "layerId": 2, "fillStyle": "SOLID",
                                 "path": [[320, 320, "L", 480, 320, 480, 480, 320, 480, 320, 320]]}),
        ])
        self.assertEqual([f for f in run_electrical(b_nested_ok) if f["rule"] == "E6"], [])

        # 无网名 POURED 同时桥接 VCC 与 GND 走线 -> 检出 E6
        b_unnet_poured = self._board([
            _rec("POUR", "qu", {"netName": "", "layerId": 1, "name": "UN",
                                "path": [[600, 350, "L", 700, 350, 700, 850, 600, 850, 600, 350]]}),
            _rec("POURED", '["POURED","qu"]', {"pourFill": [{"strokeWidth": 0, "fill": True, "path": [
                [64.0, 39.0, "L", 66.0, 39.0, 66.0, 81.0, 64.0, 81.0, 64.0, 39.0],
            ]}]}),
        ])
        self.assertEqual(len([f for f in run_electrical(b_unnet_poured) if f["rule"] == "E6"]), 1)

    def test_e5_isolated_pad_inside_poured_cutout_vs_thermal_spoke_bridge(self):
        # Astra P0-03 反例：同网焊盘完全孤立在 POURED 挖空孔洞内（0.30 mm 空气隙、无热焊盘辐条）必须报 E5 断网；有 fill=False 辐条时正常导通
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base_lines = [
            _rec("DOCHEAD", None, {"docType": "PCB", "uuid": "pcb-p003"}),
            _rec("LAYER", '["LAYER",1]', {"layerType": "TOP", "layerName": "Top Layer", "use": True}),
            _rec("LAYER", '["LAYER",2]', {"layerType": "BOTTOM", "layerName": "Bottom Layer", "use": True}),
            # 中心 (400, 400) mil = (10.16, 10.16) mm，直径 39.37 mil = 1.00 mm 圆焊盘
            _rec("PAD", "gp_iso", {"num": "1", "layerId": 2, "netName": "GND", "centerX": 400, "centerY": 400,
                                   "defaultPad": {"width": 39.37, "height": 39.37, "padType": "CIRCLE"}}),
            # 第二个 GND 焊盘直接埋在实心铺铜区内 (250, 250) mil
            _rec("PAD", "gp_in", {"num": "2", "layerId": 2, "netName": "GND", "centerX": 250, "centerY": 250,
                                  "defaultPad": {"width": 40, "height": 40, "padType": "RECT"}}),
            _rec("POUR", "q1", {"netName": "GND", "layerId": 2, "name": "G",
                                "path": [[200, 200, "L", 600, 200, 600, 600, 200, 600, 200, 200]]}),
        ]
        # 挖空内环 [36.85..43.15] (10-mil) = ±0.80 mm 孔洞（真间隙 0.80 - 0.50 = 0.30 mm），无任何辐条 -> 必报 E5！
        poured_no_spoke = _rec("POURED", '["POURED","q1"]', {"pourFill": [
            {"strokeWidth": 0, "fill": True, "path": [
                [20.0, 20.0, "L", 60.0, 20.0, 60.0, 60.0, 20.0, 60.0, 20.0, 20.0],
                [36.85, 36.85, "L", 43.15, 36.85, 43.15, 43.15, 36.85, 43.15, 36.85, 36.85],
            ]},
        ]})
        ep1 = Path(tmp.name) / "iso.epcb2"
        ep1.write_text("\n".join([*base_lines, poured_no_spoke]) + "\n", encoding="utf-8")
        e5_iso = [f for f in run_electrical(load_board(ep1)) if f["rule"] == "E5"]
        self.assertEqual(len(e5_iso), 1)
        self.assertEqual(e5_iso[0]["nets"], ["GND"])

        # 加上嘉立创真实格式的 fill=False 热焊盘连接辐条（从中心 40.0 跨过 36.85 内环接入铺铜 35.0）-> E5 归零！
        poured_with_spoke = _rec("POURED", '["POURED","q1"]', {"pourFill": [
            {"strokeWidth": 0, "fill": True, "path": [
                [20.0, 20.0, "L", 60.0, 20.0, 60.0, 60.0, 20.0, 60.0, 20.0, 20.0],
                [36.85, 36.85, "L", 43.15, 36.85, 43.15, 43.15, 36.85, 43.15, 36.85, 36.85],
            ]},
            {"strokeWidth": 1.0, "fill": False, "path": [[40.0, 40.0, "L", 35.0, 40.0]]},
        ]})
        ep2 = Path(tmp.name) / "spoke.epcb2"
        ep2.write_text("\n".join([*base_lines, poured_with_spoke]) + "\n", encoding="utf-8")
        self.assertEqual([f for f in run_electrical(load_board(ep2)) if f["rule"] == "E5"], [])


class SchematicE7AndSemanticsE8Tests(unittest.TestCase):
    def _write_esch2(self, root: Path, lines: list[str]) -> Path:
        p = root / "sch" / "Schematic1" / "P1.esch2"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return p

    def test_value_parsers_capacitance_resistance_and_esr(self):
        self.assertAlmostEqual(parse_capacitance_uf("100nF"), 0.1)
        self.assertAlmostEqual(parse_capacitance_uf("22uF"), 22.0)
        self.assertAlmostEqual(parse_capacitance_uf("4u7"), 4.7)
        self.assertAlmostEqual(parse_capacitance_uf("4700pF"), 0.0047)
        self.assertAlmostEqual(parse_capacitance_uf("CL32B226KAJNNNE", allow_eia=True), 22.0)
        self.assertAlmostEqual(parse_resistance_ohm("0.5Ω"), 0.5)
        self.assertAlmostEqual(parse_resistance_ohm("1R0"), 1.0)
        self.assertAlmostEqual(parse_resistance_ohm("10kΩ"), 10000.0)
        self.assertAlmostEqual(parse_resistance_ohm("100MΩ"), 100_000_000.0)
        self.assertAlmostEqual(parse_resistance_ohm("1M5"), 1_500_000.0)
        self.assertAlmostEqual(parse_resistance_ohm("10mΩ"), 0.01)
        self.assertAlmostEqual(parse_resistance_ohm("10m0"), 0.01)
        self.assertTrue(is_high_esr_cap_text("22uF Tantalum Case-A"))
        self.assertFalse(is_high_esr_cap_text("10uF 0805 X5R MLCC"))

    def test_e7_floating_pin_nc_exemption_and_pcb_netlist_crosscheck(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)

        # 构造带旋转+镜像器件、匿名连线、未标 NC 悬空脚、已标 NO_CONNECT 悬空脚及网表错连的工程
        sch_lines = [
            _rec("DOCHEAD", None, {"docType": "SYMBOL", "uuid": "sym3"}),
            _rec("META", "META", {"title": "IC3", "docType": 2}),
            _rec("PART", "IC3.1", {"title": "IC3.1"}),
            _rec("PIN", "p1", {"partId": "IC3.1", "x": -20, "y": 0}),
            _rec("ATTR", "p1n", {"parentId": "p1", "key": "Pin Name", "value": "VCC"}),
            _rec("ATTR", "p1m", {"parentId": "p1", "key": "Pin Number", "value": "1"}),
            _rec("PIN", "p2", {"partId": "IC3.1", "x": 20, "y": 10}),
            _rec("ATTR", "p2n", {"parentId": "p2", "key": "Pin Name", "value": "EN_FLOAT"}),
            _rec("ATTR", "p2m", {"parentId": "p2", "key": "Pin Number", "value": "2"}),
            _rec("PIN", "p3", {"partId": "IC3.1", "x": 20, "y": -10}),
            _rec("ATTR", "p3n", {"parentId": "p3", "key": "Pin Name", "value": "AUX_NC"}),
            _rec("ATTR", "p3m", {"parentId": "p3", "key": "Pin Number", "value": "3"}),
            _rec("DOCHEAD", None, {"docType": "SCH_PAGE", "uuid": "page1"}),
            _rec("COMPONENT", "cu1", {"partId": "IC3.1", "x": 100, "y": 100, "rotation": 0, "isMirror": False}),
            _rec("ATTR", "cu1_s", {"parentId": "cu1", "key": "Symbol", "value": "sym3"}),
            _rec("ATTR", "cu1_r", {"parentId": "cu1", "key": "Designator", "value": "U1"}),
            # p3 显式标 NO_CONNECT -> 不应报悬空；p2 未标且未连 -> 必报 E7 风险
            _rec("ATTR", "cu1_p3_nc", {"parentId": "cu1-p3", "key": "NO_CONNECT", "value": "yes"}),
            _rec("WIRE", "w1", {"zIndex": 1}),
            _rec("ATTR", "w1n", {"parentId": "w1", "key": "NET", "value": "VCC_3V3"}),
            _rec("LINE", "l1", {"startX": 60, "startY": 100, "endX": 80, "endY": 100, "lineGroup": "w1"}),
        ]
        self._write_esch2(root, sch_lines)
        sch = load_schematic(root)
        self.assertIsNotNone(sch)

        # 纯原理图级检查（无 PCB 元件与焊盘）：必须明确标注"纯原理图级，无对应 PCB 焊盘坐标"
        pure_findings = [f for f in run_electrical(Board(pcb_uuid=None), schematic=sch) if f["rule"] == "E7"]
        self.assertEqual(len(pure_findings), 1)
        self.assertEqual((pure_findings[0]["severity"], pure_findings[0]["refs"], pure_findings[0]["at_mm"]),
                         ("风险", ["U1"], None))
        self.assertIn("纯原理图级", pure_findings[0]["message"])

        # 再建 PCB：故意把 U1.1 错接到 GND（原理图为 VCC_3V3）-> 必报 E7 必改（图板网表不一致）并附焊盘坐标
        pcb_lines = [
            _rec("DOCHEAD", None, {"docType": "FOOTPRINT", "uuid": "fp3"}),
            _rec("PAD", "e1", {"num": "1", "layerId": 1, "centerX": -50, "centerY": 0, "defaultPad": {"width": 30, "height": 30, "padType": "RECT"}}),
            _rec("PAD", "e2", {"num": "2", "layerId": 1, "centerX": 50, "centerY": 20, "defaultPad": {"width": 30, "height": 30, "padType": "RECT"}}),
            _rec("PAD", "e3", {"num": "3", "layerId": 1, "centerX": 50, "centerY": -20, "defaultPad": {"width": 30, "height": 30, "padType": "RECT"}}),
            _rec("DOCHEAD", None, {"docType": "PCB", "uuid": "pcb1"}),
            _rec("LAYER", '["LAYER",1]', {"layerType": "TOP", "layerName": "Top Layer", "use": True}),
            _rec("LAYER", '["LAYER",11]', {"layerType": "OUTLINE", "layerName": "Outline", "use": True}),
            _rec("POLY", "o1", {"layerId": 11, "path": [0, 0, "L", 1000, 0, 1000, 1000, 0, 1000, 0, 0]}),
            _rec("COMPONENT", "pc1", {"layerId": 1, "x": 500, "y": 500, "angle": 0}),
            _rec("ATTR", "pa1", {"parentId": "pc1", "key": "Designator", "value": "U1"}),
            _rec("ATTR", "pa2", {"parentId": "pc1", "key": "Footprint", "value": "fp3"}),
            _rec("PAD_NET", '["PAD_NET","pc1","1","e1"]', {"padNet": "GND"}),
            _rec("PAD_NET", '["PAD_NET","pc1","2","e2"]', {"padNet": ""}),
            _rec("PAD_NET", '["PAD_NET","pc1","3","e3"]', {"padNet": ""}),
        ]
        ep = root / "pcb" / "P.epcb2"
        ep.parent.mkdir(parents=True, exist_ok=True)
        ep.write_text("\n".join(pcb_lines) + "\n", encoding="utf-8")
        board = load_board(ep)
        e7_all = [f for f in run_electrical(board) if f["rule"] == "E7"]
        sevs = {(f["severity"], tuple(f["nets"])) for f in e7_all}
        self.assertIn(("必改", ("VCC_3V3", "GND")), sevs)
        self.assertIn(("风险", ()), sevs)
        self.assertTrue(all(f["at_mm"] is not None for f in e7_all))

    def test_e8_1117_mlcc_vs_tantalum_and_usbc_vbus_surge_cap(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)

        def _make_sch(ldo_cap_val: str, vbus_cap_val: str):
            lines = [
                _rec("DOCHEAD", None, {"docType": "SYMBOL", "uuid": "s_usbc"}),
                _rec("META", "META", {"title": "TYPE-C-31-M-12", "docType": 2}),
                _rec("PIN", "u1", {"partId": "U", "x": 20, "y": 10}),
                _rec("ATTR", "u1n", {"parentId": "u1", "key": "Pin Name", "value": "VBUS"}),
                _rec("ATTR", "u1m", {"parentId": "u1", "key": "Pin Number", "value": "A4B9"}),
                _rec("PIN", "u2", {"partId": "U", "x": 20, "y": 0}),
                _rec("ATTR", "u2n", {"parentId": "u2", "key": "Pin Name", "value": "CC1"}),
                _rec("ATTR", "u2m", {"parentId": "u2", "key": "Pin Number", "value": "A5"}),
                _rec("PIN", "u3", {"partId": "U", "x": 20, "y": -10}),
                _rec("ATTR", "u3n", {"parentId": "u3", "key": "Pin Name", "value": "GND"}),
                _rec("ATTR", "u3m", {"parentId": "u3", "key": "Pin Number", "value": "A1B12"}),
                _rec("DOCHEAD", None, {"docType": "SYMBOL", "uuid": "s_ldo"}),
                _rec("META", "META", {"title": "AMS1117-3.3", "docType": 2}),
                _rec("PIN", "l1", {"partId": "L", "x": 0, "y": -20}),
                _rec("ATTR", "l1n", {"parentId": "l1", "key": "Pin Name", "value": "GND"}),
                _rec("ATTR", "l1m", {"parentId": "l1", "key": "Pin Number", "value": "1"}),
                _rec("PIN", "l2", {"partId": "L", "x": 20, "y": 0}),
                _rec("ATTR", "l2n", {"parentId": "l2", "key": "Pin Name", "value": "VOUT"}),
                _rec("ATTR", "l2m", {"parentId": "l2", "key": "Pin Number", "value": "2"}),
                _rec("PIN", "l3", {"partId": "L", "x": -20, "y": 0}),
                _rec("ATTR", "l3n", {"parentId": "l3", "key": "Pin Name", "value": "VIN"}),
                _rec("ATTR", "l3m", {"parentId": "l3", "key": "Pin Number", "value": "3"}),
                _rec("DOCHEAD", None, {"docType": "SYMBOL", "uuid": "s_cap"}),
                _rec("META", "META", {"title": "CAP", "docType": 2}),
                _rec("PIN", "c1", {"partId": "C", "x": -10, "y": 0}),
                _rec("ATTR", "c1n", {"parentId": "c1", "key": "Pin Name", "value": "1"}),
                _rec("ATTR", "c1m", {"parentId": "c1", "key": "Pin Number", "value": "1"}),
                _rec("PIN", "c2", {"partId": "C", "x": 10, "y": 0}),
                _rec("ATTR", "c2n", {"parentId": "c2", "key": "Pin Name", "value": "2"}),
                _rec("ATTR", "c2m", {"parentId": "c2", "key": "Pin Number", "value": "2"}),
                _rec("DOCHEAD", None, {"docType": "SCH_PAGE", "uuid": "pg1"}),
                _rec("COMPONENT", "j1", {"partId": "U", "x": 100, "y": 100}),
                _rec("ATTR", "j1s", {"parentId": "j1", "key": "Symbol", "value": "s_usbc"}),
                _rec("ATTR", "j1r", {"parentId": "j1", "key": "Designator", "value": "J1"}),
                _rec("ATTR", "j1p", {"parentId": "j1", "key": "Manufacturer Part", "value": "TYPE-C-31-M-12"}),
                _rec("ATTR", "j1_cc", {"parentId": "j1-u2", "key": "NO_CONNECT", "value": "yes"}),
                _rec("COMPONENT", "u1", {"partId": "L", "x": 220, "y": 110}),
                _rec("ATTR", "u1s", {"parentId": "u1", "key": "Symbol", "value": "s_ldo"}),
                _rec("ATTR", "u1r", {"parentId": "u1", "key": "Designator", "value": "U1"}),
                _rec("ATTR", "u1v", {"parentId": "u1", "key": "Value", "value": "AMS1117-3.3"}),
                _rec("COMPONENT", "cv1", {"partId": "C", "x": 160, "y": 110}),
                _rec("ATTR", "cv1s", {"parentId": "cv1", "key": "Symbol", "value": "s_cap"}),
                _rec("ATTR", "cv1r", {"parentId": "cv1", "key": "Designator", "value": "C1"}),
                _rec("ATTR", "cv1v", {"parentId": "cv1", "key": "Value", "value": vbus_cap_val}),
                _rec("COMPONENT", "co1", {"partId": "C", "x": 280, "y": 110}),
                _rec("ATTR", "co1s", {"parentId": "co1", "key": "Symbol", "value": "s_cap"}),
                _rec("ATTR", "co1r", {"parentId": "co1", "key": "Designator", "value": "C2"}),
                _rec("ATTR", "co1v", {"parentId": "co1", "key": "Value", "value": ldo_cap_val}),
                _rec("WIRE", "wv", {"zIndex": 1}),
                _rec("ATTR", "wvn", {"parentId": "wv", "key": "NET", "value": "VBUS"}),
                _rec("LINE", "lv1", {"startX": 120, "startY": 110, "endX": 150, "endY": 110, "lineGroup": "wv"}),
                _rec("LINE", "lv2", {"startX": 150, "startY": 110, "endX": 150, "endY": 130, "lineGroup": "wv"}),
                _rec("LINE", "lv3", {"startX": 150, "startY": 130, "endX": 200, "endY": 130, "lineGroup": "wv"}),
                _rec("LINE", "lv4", {"startX": 200, "startY": 130, "endX": 200, "endY": 110, "lineGroup": "wv"}),
                _rec("WIRE", "wo", {"zIndex": 2}),
                _rec("ATTR", "won", {"parentId": "wo", "key": "NET", "value": "VCC_3V3"}),
                _rec("LINE", "lo1", {"startX": 240, "startY": 110, "endX": 270, "endY": 110, "lineGroup": "wo"}),
                _rec("WIRE", "wg", {"zIndex": 3}),
                _rec("ATTR", "wgn", {"parentId": "wg", "key": "NET", "value": "GND"}),
                _rec("LINE", "lg1", {"startX": 120, "startY": 90, "endX": 170, "endY": 90, "lineGroup": "wg"}),
                _rec("LINE", "lg2", {"startX": 170, "startY": 90, "endX": 170, "endY": 110, "lineGroup": "wg"}),
                _rec("LINE", "lg3", {"startX": 170, "startY": 90, "endX": 220, "endY": 90, "lineGroup": "wg"}),
                _rec("LINE", "lg4", {"startX": 220, "startY": 90, "endX": 290, "endY": 90, "lineGroup": "wg"}),
                _rec("LINE", "lg5", {"startX": 290, "startY": 90, "endX": 290, "endY": 110, "lineGroup": "wg"}),
            ]
            self._write_esch2(root, lines)
            return load_schematic(root)

        # 正例：1117 仅挂 10uF MLCC + Type-C VBUS 直挂 22uF -> 检出 2 条 E8（且纯原理图级明确标注）
        sch_bad = _make_sch("10uF 0805 MLCC", "22uF")
        e8_bad = [f for f in run_electrical(Board(pcb_uuid=None), schematic=sch_bad) if f["rule"] == "E8"]
        self.assertEqual(len(e8_bad), 2)
        self.assertTrue(all(f["severity"] == "风险" and "纯原理图级" in f["message"] for f in e8_bad))

        # 反例：1117 输出挂 22uF 钽电容 + Type-C VBUS 挂 10uF（≤ 10.5 µF） -> 0 误报
        sch_ok = _make_sch("22uF Tantalum Case-A", "10uF")
        e8_ok = [f for f in run_electrical(Board(pcb_uuid=None), schematic=sch_ok) if f["rule"] == "E8"]
        self.assertEqual(e8_ok, [])

    def test_e8_1117_damping_resistor_and_tlv1117lv_exemption(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        # 1) TLV1117LV 现代陶瓷稳定型 1117 接纯 10uF MLCC -> 0 误报
        lines_tlv = [
            _rec("DOCHEAD", None, {"docType": "SYMBOL", "uuid": "s_ldo"}),
            _rec("PIN", "l1", {"partId": "L", "x": 0, "y": -20}),
            _rec("ATTR", "l1m", {"parentId": "l1", "key": "Pin Number", "value": "1"}),
            _rec("PIN", "l2", {"partId": "L", "x": 20, "y": 0}),
            _rec("ATTR", "l2n", {"parentId": "l2", "key": "Pin Name", "value": "VOUT"}),
            _rec("ATTR", "l2m", {"parentId": "l2", "key": "Pin Number", "value": "2"}),
            _rec("DOCHEAD", None, {"docType": "SYMBOL", "uuid": "s_2p"}),
            _rec("PIN", "p1", {"partId": "P", "x": -10, "y": 0}),
            _rec("ATTR", "p1m", {"parentId": "p1", "key": "Pin Number", "value": "1"}),
            _rec("PIN", "p2", {"partId": "P", "x": 10, "y": 0}),
            _rec("ATTR", "p2m", {"parentId": "p2", "key": "Pin Number", "value": "2"}),
            _rec("DOCHEAD", None, {"docType": "SCH_PAGE", "uuid": "pg"}),
            _rec("COMPONENT", "u1", {"partId": "L", "x": 100, "y": 100}),
            _rec("ATTR", "u1s", {"parentId": "u1", "key": "Symbol", "value": "s_ldo"}),
            _rec("ATTR", "u1r", {"parentId": "u1", "key": "Designator", "value": "U1"}),
            _rec("ATTR", "u1v", {"parentId": "u1", "key": "Value", "value": "TLV1117LV33DCYR"}),
            _rec("ATTR", "u1_nc", {"parentId": "u1-l1", "key": "NO_CONNECT", "value": "yes"}),
            _rec("COMPONENT", "c1", {"partId": "P", "x": 160, "y": 100}),
            _rec("ATTR", "c1s", {"parentId": "c1", "key": "Symbol", "value": "s_2p"}),
            _rec("ATTR", "c1r", {"parentId": "c1", "key": "Designator", "value": "C1"}),
            _rec("ATTR", "c1v", {"parentId": "c1", "key": "Value", "value": "10uF MLCC"}),
            _rec("WIRE", "w1", {"zIndex": 1}),
            _rec("ATTR", "w1n", {"parentId": "w1", "key": "NET", "value": "V3V3"}),
            _rec("LINE", "ln1", {"startX": 120, "startY": 100, "endX": 150, "endY": 100, "lineGroup": "w1"}),
            _rec("WIRE", "w2", {"zIndex": 2}),
            _rec("ATTR", "w2n", {"parentId": "w2", "key": "NET", "value": "GND"}),
            _rec("LINE", "ln2", {"startX": 170, "startY": 100, "endX": 190, "endY": 100, "lineGroup": "w2"}),
        ]
        self._write_esch2(root, lines_tlv)
        self.assertEqual([f for f in run_electrical(Board(pcb_uuid=None), schematic=load_schematic(root)) if f["rule"] == "E8"], [])

        # 2) AMS1117 输出串联 1Ω 阻尼电阻 R1 再接陶瓷电容 C1 -> 满足等效 ESR 阻尼，0 误报
        lines_rc = [
            *lines_tlv[:26],
            _rec("ATTR", "u1v2", {"parentId": "u1", "key": "Value", "value": "AMS1117-3.3"}),
            _rec("ATTR", "u1_nc", {"parentId": "u1-l1", "key": "NO_CONNECT", "value": "yes"}),
            _rec("COMPONENT", "r1", {"partId": "P", "x": 150, "y": 100}),
            _rec("ATTR", "r1s", {"parentId": "r1", "key": "Symbol", "value": "s_2p"}),
            _rec("ATTR", "r1r", {"parentId": "r1", "key": "Designator", "value": "R1"}),
            _rec("ATTR", "r1v", {"parentId": "r1", "key": "Value", "value": "1R0"}),
            _rec("COMPONENT", "c1", {"partId": "P", "x": 200, "y": 100}),
            _rec("ATTR", "c1s", {"parentId": "c1", "key": "Symbol", "value": "s_2p"}),
            _rec("ATTR", "c1r", {"parentId": "c1", "key": "Designator", "value": "C1"}),
            _rec("ATTR", "c1v", {"parentId": "c1", "key": "Value", "value": "10uF MLCC"}),
            _rec("WIRE", "w1", {"zIndex": 1}),
            _rec("ATTR", "w1n", {"parentId": "w1", "key": "NET", "value": "V3V3"}),
            _rec("LINE", "ln1", {"startX": 120, "startY": 100, "endX": 140, "endY": 100, "lineGroup": "w1"}),
            _rec("WIRE", "w2", {"zIndex": 2}),
            _rec("ATTR", "w2n", {"parentId": "w2", "key": "NET", "value": "V3V3_DAMP"}),
            _rec("LINE", "ln2", {"startX": 160, "startY": 100, "endX": 190, "endY": 100, "lineGroup": "w2"}),
            _rec("WIRE", "w3", {"zIndex": 3}),
            _rec("ATTR", "w3n", {"parentId": "w3", "key": "NET", "value": "GND"}),
            _rec("LINE", "ln3", {"startX": 210, "startY": 100, "endX": 230, "endY": 100, "lineGroup": "w3"}),
        ]
        self._write_esch2(root, lines_rc)
        self.assertEqual([f for f in run_electrical(Board(pcb_uuid=None), schematic=load_schematic(root)) if f["rule"] == "E8"], [])

        # 3) Astra P1-08 & P1-09 反例：100MΩ 绝不可被误算为 0.1Ω 阻尼电阻；1Ω 接 100pF 到非地信号网也绝不可误豁免 1117
        lines_100m = [ln if '"1R0"' not in ln else _rec("ATTR", "r1v", {"parentId": "r1", "key": "Value", "value": "100MΩ"}) for ln in lines_rc]
        self._write_esch2(root, lines_100m)
        self.assertEqual(len([f for f in run_electrical(Board(pcb_uuid=None), schematic=load_schematic(root)) if f["rule"] == "E8"]), 1)

        lines_sig_rc = [
            ln if '"10uF MLCC"' not in ln and '"GND"' not in ln else (
                _rec("ATTR", "c1v", {"parentId": "c1", "key": "Value", "value": "100pF"})
                if '"10uF MLCC"' in ln
                else _rec("ATTR", "w3n", {"parentId": "w3", "key": "NET", "value": "OTHER_SIGNAL"})
            )
            for ln in lines_rc
        ]
        self._write_esch2(root, lines_sig_rc)
        self.assertEqual(len([f for f in run_electrical(Board(pcb_uuid=None), schematic=load_schematic(root)) if f["rule"] == "E8"]), 1)

    def test_e8_usbc_zero_ohm_jumper_counted_and_non_ground_cap_ignored(self):
        # Astra P1-09：VBUS 经 0Ω 跳线电阻直挂 22uF 到 GND 必须计入；挂在 VBUS 与非地信号之间的耦合电容不误计入
        b = Board(
            pcb_uuid="p-usbc",
            components=[
                {"id": "j1", "ref": "J1", "value": "TYPE-C-16P", "x_mm": 5.0, "y_mm": 5.0},
                {"id": "r0", "ref": "R1", "value": "0R", "x_mm": 8.0, "y_mm": 5.0},
                {"id": "cb", "ref": "C1", "value": "22uF", "x_mm": 11.0, "y_mm": 5.0},
                {"id": "cc", "ref": "C2", "value": "22uF", "x_mm": 14.0, "y_mm": 5.0},
            ],
            pad_nets=[
                {"component": "j1", "ref": "J1", "pad": "A4B9", "net": "VBUS"},
                {"component": "j1", "ref": "J1", "pad": "A5", "net": "CC1"},
                {"component": "j1", "ref": "J1", "pad": "A1B12", "net": "GND"},
                {"component": "r0", "ref": "R1", "pad": "1", "net": "VBUS"},
                {"component": "r0", "ref": "R1", "pad": "2", "net": "VBUS_AFTER_0R"},
                {"component": "cb", "ref": "C1", "pad": "1", "net": "VBUS_AFTER_0R"},
                {"component": "cb", "ref": "C1", "pad": "2", "net": "GND"},
                {"component": "cc", "ref": "C2", "pad": "1", "net": "VBUS"},
                {"component": "cc", "ref": "C2", "pad": "2", "net": "BOOT_SW_NODE"},
            ],
        )
        e8 = [f for f in run_electrical(b) if f["rule"] == "E8"]
        self.assertEqual(len(e8), 1)
        self.assertIn("22 μF", e8[0]["message"])
        self.assertIn("C1", e8[0]["refs"])
        self.assertNotIn("C2", e8[0]["refs"])

    def test_e7_multi_unit_designators_conflicting_wire_nets_and_bus_warning(self):
        # Astra P1-06 & P1-07：多单元器件（U1.1 + SubPartName / U1B 字母后缀 + isMirror="false" 字符串）归并至 PCB U1；同线多网名冲突报 E7 必改；BUS 发出提示
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        sch_lines = [
            _rec("DOCHEAD", None, {"docType": "SYMBOL", "uuid": "sym_op2"}),
            _rec("META", "META", {"title": "DUAL_OPAMP", "docType": 2}),
            _rec("PART", "op_a", {"title": "DUAL_OPAMP.1"}),
            _rec("PART", "op_b", {"title": "DUAL_OPAMP.2"}),
            _rec("PIN", "pa1", {"partId": "op_a", "x": 20, "y": 10}),
            _rec("ATTR", "pa1m", {"parentId": "pa1", "key": "Pin Number", "value": "1"}),
            _rec("PIN", "pb1", {"partId": "op_b", "x": 20, "y": 10}),
            _rec("ATTR", "pb1m", {"parentId": "pb1", "key": "Pin Number", "value": "7"}),
            _rec("DOCHEAD", None, {"docType": "SCH_PAGE", "uuid": "pg_m"}),
            _rec("BUS", "bus1", {"path": [0, 0, 100, 0]}),
            # 单元 1：仅靠 SubPartName（无匹配 partId）且位号为 U1.1，isMirror 为字符串 "false"
            _rec("COMPONENT", "cu_a", {"x": 100, "y": 100, "rotation": 0, "isMirror": "false"}),
            _rec("ATTR", "cu_as", {"parentId": "cu_a", "key": "Symbol", "value": "sym_op2"}),
            _rec("ATTR", "cu_ar", {"parentId": "cu_a", "key": "Designator", "value": "U1.1"}),
            _rec("ATTR", "cu_ap", {"parentId": "cu_a", "key": "SubPartName", "value": "DUAL_OPAMP.1"}),
            # 单元 2：位号为 U1B（多单元符号字母后缀）
            _rec("COMPONENT", "cu_b", {"x": 100, "y": 200, "rotation": 0, "isMirror": False}),
            _rec("ATTR", "cu_bs", {"parentId": "cu_b", "key": "Symbol", "value": "sym_op2"}),
            _rec("ATTR", "cu_br", {"parentId": "cu_b", "key": "Designator", "value": "U1B"}),
            _rec("LINE", "la", {"startX": 120, "startY": 110, "endX": 150, "startY2": 110, "endY": 110}),
            _rec("NETLABEL", "nla", {"x": 150, "y": 110, "netName": "OUT_A"}),
            # 单元 2 的导线上同时挂了 VCC 与 GND 两个冲突网络标签！
            _rec("LINE", "lb", {"startX": 120, "startY": 210, "endX": 160, "endY": 210}),
            _rec("NETLABEL", "nlb1", {"x": 140, "y": 210, "netName": "VCC"}),
            _rec("NETLABEL", "nlb2", {"x": 160, "y": 210, "netName": "GND"}),
        ]
        self._write_esch2(root, sch_lines)
        pcb_lines = [
            _rec("DOCHEAD", None, {"docType": "FOOTPRINT", "uuid": "fp_so8"}),
            _rec("PAD", "e1", {"num": "1", "layerId": 1, "centerX": -50, "centerY": 0, "defaultPad": {"width": 25, "height": 25, "padType": "RECT"}}),
            _rec("PAD", "e7", {"num": "7", "layerId": 1, "centerX": 50, "centerY": 0, "defaultPad": {"width": 25, "height": 25, "padType": "RECT"}}),
            _rec("DOCHEAD", None, {"docType": "PCB", "uuid": "pcb_m"}),
            _rec("LAYER", '["LAYER",1]', {"layerType": "TOP", "layerName": "Top Layer", "use": True}),
            _rec("COMPONENT", "pc1", {"layerId": 1, "x": 500, "y": 500, "angle": 0}),
            _rec("ATTR", "pa1", {"parentId": "pc1", "key": "Designator", "value": "U1"}),
            _rec("ATTR", "pa2", {"parentId": "pc1", "key": "Footprint", "value": "fp_so8"}),
            _rec("PAD_NET", '["PAD_NET","pc1","1","e1"]', {"padNet": "OUT_A"}),
            _rec("PAD_NET", '["PAD_NET","pc1","7","e7"]', {"padNet": "GND"}),
        ]
        ep = root / "pcb" / "M.epcb2"
        ep.parent.mkdir(parents=True, exist_ok=True)
        ep.write_text("\n".join(pcb_lines) + "\n", encoding="utf-8")
        board = load_board(ep)
        self.assertIn("U1", board.schematic.components)
        self.assertEqual(sorted(sp.num for sp in board.schematic.components["U1"].pins), ["1", "7"])
        self.assertTrue(any("BUS" in w for w in board.warnings))
        e7 = [f for f in run_electrical(board) if f["rule"] == "E7"]
        self.assertEqual(len(e7), 1)
        self.assertEqual((e7[0]["severity"], e7[0]["nets"]), ("必改", ["GND", "VCC"]))
        self.assertIn("网络冲突", e7[0]["message"])

    def test_e7_missing_pcb_component_and_anonymous_wire_group(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        sch_lines = [
            _rec("DOCHEAD", None, {"docType": "SYMBOL", "uuid": "s2"}),
            _rec("PIN", "p1", {"partId": "P", "x": -10, "y": 0}),
            _rec("ATTR", "p1m", {"parentId": "p1", "key": "Pin Number", "value": "1"}),
            _rec("PIN", "p2", {"partId": "P", "x": 10, "y": 0}),
            _rec("ATTR", "p2m", {"parentId": "p2", "key": "Pin Number", "value": "2"}),
            _rec("DOCHEAD", None, {"docType": "SCH_PAGE", "uuid": "pg"}),
            _rec("COMPONENT", "cr1", {"partId": "P", "x": 100, "y": 100}),
            _rec("ATTR", "cr1s", {"parentId": "cr1", "key": "Symbol", "value": "s2"}),
            _rec("ATTR", "cr1r", {"parentId": "cr1", "key": "Designator", "value": "R1"}),
            _rec("COMPONENT", "cr2", {"partId": "P", "x": 160, "y": 100}),
            _rec("ATTR", "cr2s", {"parentId": "cr2", "key": "Symbol", "value": "s2"}),
            _rec("ATTR", "cr2r", {"parentId": "cr2", "key": "Designator", "value": "R2"}),
            # R1.2 与 R2.1 通过无命名匿名导线相连 -> 不应报悬空
            _rec("WIRE", "w_anon", {"zIndex": 1}),
            _rec("LINE", "la", {"startX": 110, "startY": 100, "endX": 150, "endY": 100, "lineGroup": "w_anon"}),
            _rec("ATTR", "nc1", {"parentId": "cr1-p1", "key": "NO_CONNECT", "value": "yes"}),
            _rec("ATTR", "nc2", {"parentId": "cr2-p2", "key": "NO_CONNECT", "value": "yes"}),
        ]
        self._write_esch2(root, sch_lines)
        # PCB 中只放 R1、漏放 R2 -> 检出 E7 必改（原理图器件未同步导入 PCB），且 R1.2/R2.1 不报悬空
        pcb_lines = [
            _rec("DOCHEAD", None, {"docType": "FOOTPRINT", "uuid": "fp2"}),
            _rec("PAD", "e1", {"num": "1", "layerId": 1, "centerX": -20, "centerY": 0, "defaultPad": {"width": 20, "height": 20, "padType": "RECT"}}),
            _rec("PAD", "e2", {"num": "2", "layerId": 1, "centerX": 20, "centerY": 0, "defaultPad": {"width": 20, "height": 20, "padType": "RECT"}}),
            _rec("DOCHEAD", None, {"docType": "PCB", "uuid": "pcb1"}),
            _rec("LAYER", '["LAYER",1]', {"layerType": "TOP", "layerName": "Top Layer", "use": True}),
            _rec("COMPONENT", "c1", {"layerId": 1, "x": 200, "y": 200, "angle": 0}),
            _rec("ATTR", "a1", {"parentId": "c1", "key": "Designator", "value": "R1"}),
            _rec("ATTR", "a2", {"parentId": "c1", "key": "Footprint", "value": "fp2"}),
            _rec("PAD_NET", '["PAD_NET","c1","1","e1"]', {"padNet": ""}),
            _rec("PAD_NET", '["PAD_NET","c1","2","e2"]', {"padNet": "$1N101"}),
        ]
        ep = root / "pcb" / "P.epcb2"
        ep.parent.mkdir(parents=True)
        ep.write_text("\n".join(pcb_lines) + "\n", encoding="utf-8")
        findings = run_electrical(load_board(ep))
        e7 = [f for f in findings if f["rule"] == "E7"]
        self.assertEqual(len(e7), 1)
        self.assertEqual((e7[0]["severity"], e7[0]["refs"]), ("必改", ["R2"]))
        # 同时验证 R1.1 在原理图有 NO_CONNECT=yes，E2 不再重复打扰
        self.assertEqual([f for f in findings if f["rule"] == "E2"], [])


class ProcessD6AndD7Tests(unittest.TestCase):
    def _board(self, extra=()):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ep = Path(tmp.name) / "pcb" / "P.epcb2"
        ep.parent.mkdir(parents=True)
        ep.write_text("\n".join(_base_epcb_lines(extra)) + "\n", encoding="utf-8")
        return load_board(ep)

    def test_d6_solder_bridge_thresholds_and_standard_05mm_pitch(self):
        # 1) 标准 0.50 mm 间距（19.685 mil），焊盘宽 0.30 mm（11.811 mil），铜距 0.20 mm，默认 2 mil 外扩 -> 桥宽 0.098 mm >= 0.08 -> 0 误报
        b_ok = self._board([
            _rec("PAD", "sp1", {"num": "1", "layerId": 1, "netName": "VCC", "centerX": 1500, "centerY": 600,
                                "defaultPad": {"width": 11.811, "height": 40, "padType": "RECT"}, "topSolderExpansion": 2}),
            _rec("PAD", "sp2", {"num": "2", "layerId": 1, "netName": "GND", "centerX": 1519.685, "centerY": 600,
                                "defaultPad": {"width": 11.811, "height": 40, "padType": "RECT"}, "topSolderExpansion": 2}),
        ])
        self.assertEqual([f for f in run_process(b_ok) if f["rule"] == "D6"], [])

        # 2) 外扩过大导致阻焊桥仅 0.025 mm (< 0.05 mm) -> D6 必改
        b_must = self._board([
            _rec("PAD", "sp1", {"num": "1", "layerId": 1, "netName": "VCC", "centerX": 1500, "centerY": 600,
                                "defaultPad": {"width": 20, "height": 40, "padType": "RECT"}, "topSolderExpansion": 2.5}),
            _rec("PAD", "sp2", {"num": "2", "layerId": 1, "netName": "GND", "centerX": 1526, "centerY": 600,
                                "defaultPad": {"width": 20, "height": 40, "padType": "RECT"}, "topSolderExpansion": 2.5}),
        ])
        d6_must = [f for f in run_process(b_must) if f["rule"] == "D6"]
        self.assertEqual(len(d6_must), 1)
        self.assertEqual(d6_must[0]["severity"], "必改")

        # 3) 阻焊桥 0.065 mm（落在 [0.05, 0.08) mm） -> D6 风险
        b_risk = self._board([
            _rec("PAD", "sp1", {"num": "1", "layerId": 1, "netName": "VCC", "centerX": 1500, "centerY": 600,
                                "defaultPad": {"width": 20, "height": 40, "padType": "RECT"}, "topSolderExpansion": 2.0}),
            _rec("PAD", "sp2", {"num": "2", "layerId": 1, "netName": "GND", "centerX": 1526.56, "centerY": 600,
                                "defaultPad": {"width": 20, "height": 40, "padType": "RECT"}, "topSolderExpansion": 2.0}),
        ])
        d6_risk = [f for f in run_process(b_risk) if f["rule"] == "D6"]
        self.assertEqual(len(d6_risk), 1)
        self.assertEqual(d6_risk[0]["severity"], "风险")

    def test_d6_via_in_pad_and_exemptions_tp_epad_tht_pofv(self):
        # 正例：过孔直接打在常规 0805 贴片焊盘 R1.1 (360, 600) 内 -> D6 必改；声明 allow_via_in_pad=True 时豁免
        b_vip = self._board([
            _rec("VIA", "v_in_r1", {"netName": "VCC", "centerX": 360, "centerY": 600, "holeDiameter": 12, "viaDiameter": 24}),
        ])
        d6 = [f for f in run_process(b_vip) if f["rule"] == "D6"]
        self.assertEqual(len(d6), 1)
        self.assertEqual((d6[0]["severity"], d6[0]["refs"]), ("必改", ["R1"]))
        self.assertEqual([f for f in run_process(b_vip, ProcessLimits(allow_via_in_pad=True)) if f["rule"] == "D6"], [])

        # 反例：测试点 TP1、芯片散热中心大焊盘 EPAD、通孔插件焊盘内的过孔均不误报 D6
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        lines = [
            _rec("DOCHEAD", None, {"docType": "FOOTPRINT", "uuid": "fp-qfn5"}),
            _rec("PAD", "q1", {"num": "1", "layerId": 1, "centerX": -80, "centerY": -30, "defaultPad": {"width": 30, "height": 15, "padType": "RECT"}}),
            _rec("PAD", "q2", {"num": "2", "layerId": 1, "centerX": -80, "centerY": 30, "defaultPad": {"width": 30, "height": 15, "padType": "RECT"}}),
            _rec("PAD", "q3", {"num": "3", "layerId": 1, "centerX": 80, "centerY": 30, "defaultPad": {"width": 30, "height": 15, "padType": "RECT"}}),
            _rec("PAD", "q4", {"num": "4", "layerId": 1, "centerX": 80, "centerY": -30, "defaultPad": {"width": 30, "height": 15, "padType": "RECT"}}),
            _rec("PAD", "qep", {"num": "5", "layerId": 1, "centerX": 0, "centerY": 0, "defaultPad": {"width": 100, "height": 100, "padType": "RECT"}}),
            _rec("DOCHEAD", None, {"docType": "FOOTPRINT", "uuid": "fp-tp"}),
            _rec("PAD", "tp1", {"num": "1", "layerId": 1, "centerX": 0, "centerY": 0, "defaultPad": {"width": 50, "height": 50, "padType": "CIRCLE"}}),
            *_base_epcb_lines([
                _rec("COMPONENT", "cu_qfn", {"layerId": 1, "x": 1600, "y": 800, "angle": 0}),
                _rec("ATTR", "aq1", {"parentId": "cu_qfn", "key": "Designator", "value": "U5"}),
                _rec("ATTR", "aq2", {"parentId": "cu_qfn", "key": "Footprint", "value": "fp-qfn5"}),
                _rec("PAD_NET", '["PAD_NET","cu_qfn","5","qep"]', {"padNet": "GND"}),
                _rec("VIA", "v_epad", {"netName": "GND", "centerX": 1600, "centerY": 800, "holeDiameter": 12, "viaDiameter": 24}),
                _rec("COMPONENT", "ctp", {"layerId": 1, "x": 1600, "y": 400, "angle": 0}),
                _rec("ATTR", "atp1", {"parentId": "ctp", "key": "Designator", "value": "TP1"}),
                _rec("ATTR", "atp2", {"parentId": "ctp", "key": "Footprint", "value": "fp-tp"}),
                _rec("PAD_NET", '["PAD_NET","ctp","1","tp1"]', {"padNet": "GND"}),
                _rec("VIA", "v_tp", {"netName": "GND", "centerX": 1600, "centerY": 400, "holeDiameter": 12, "viaDiameter": 24}),
            ]),
        ]
        ep = Path(tmp.name) / "pcb" / "E.epcb2"
        ep.parent.mkdir(parents=True)
        ep.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.assertEqual([f for f in run_process(load_board(ep)) if f["rule"] == "D6"], [])

    def test_d7_90_deg_corner_vs_45_deg_and_pad_via_tjunction_exemptions(self):
        # 1) 自由悬空 90° 拐角 (1500, 1000) -> 检出 1 条 D7 建议
        b_90 = self._board([
            _rec("LINE", "r90_a", {"netName": "VCC", "layerId": 1, "startX": 1300, "startY": 1000, "endX": 1500, "endY": 1000, "width": 10}),
            _rec("LINE", "r90_b", {"netName": "VCC", "layerId": 1, "startX": 1500, "startY": 1000, "endX": 1500, "endY": 1200, "width": 10}),
        ])
        d7 = [f for f in run_process(b_90) if f["rule"] == "D7"]
        self.assertEqual(len(d7), 1)
        self.assertEqual(d7[0]["severity"], "建议")

        # 2) T 型三叉、同网过孔中心正交转弯、同网焊盘中心正交进出、短臂 < 0.25 mm -> 全部自动豁免（0 误报）
        b_exempt = self._board([
            # T 型三叉：在 (1500, 1000) 汇合 3 条同网线段
            _rec("LINE", "tj_1", {"netName": "VCC", "layerId": 1, "startX": 1300, "startY": 1000, "endX": 1500, "endY": 1000, "width": 10}),
            _rec("LINE", "tj_2", {"netName": "VCC", "layerId": 1, "startX": 1500, "startY": 1000, "endX": 1700, "endY": 1000, "width": 10}),
            _rec("LINE", "tj_3", {"netName": "VCC", "layerId": 1, "startX": 1500, "startY": 1000, "endX": 1500, "endY": 1200, "width": 10}),
            # 过孔中心正交进出：(1800, 600) 有同网过孔
            _rec("LINE", "vc_1", {"netName": "GND", "layerId": 2, "startX": 1600, "startY": 600, "endX": 1800, "endY": 600, "width": 10}),
            _rec("LINE", "vc_2", {"netName": "GND", "layerId": 2, "startX": 1800, "startY": 600, "endX": 1800, "endY": 800, "width": 10}),
            _rec("VIA",  "vc_v", {"netName": "GND", "centerX": 1800, "centerY": 600, "holeDiameter": 12, "viaDiameter": 24}),
            # R1.1 (360, 600) 焊盘中心正交出线（与已有 tv1 垂直）
            _rec("LINE", "pc_1", {"netName": "VCC", "layerId": 1, "startX": 360, "startY": 600, "endX": 200, "endY": 600, "width": 10}),
            # 短臂 < 0.25 mm（5 mil = 0.127 mm）
            _rec("LINE", "sa_1", {"netName": "GND", "layerId": 1, "startX": 1300, "startY": 300, "endX": 1500, "endY": 300, "width": 10}),
            _rec("LINE", "sa_2", {"netName": "GND", "layerId": 1, "startX": 1500, "startY": 300, "endX": 1500, "endY": 305, "width": 10}),
        ])
        self.assertEqual([f for f in run_process(b_exempt) if f["rule"] == "D7"], [])

    def test_d7_angle_boundary_84_vs_90_vs_96_degrees(self):
        # 88° 落在 [85°, 95°] 内 -> 报 D7；135° 标准 45° 斜角 -> 不报 D7
        b_88 = self._board([
            _rec("LINE", "a1", {"netName": "VCC", "layerId": 1, "startX": 1300, "startY": 1000, "endX": 1500, "endY": 1000, "width": 10}),
            _rec("LINE", "a2", {"netName": "VCC", "layerId": 1, "startX": 1500, "startY": 1000, "endX": 1507, "endY": 1200, "width": 10}),
        ])
        self.assertEqual(len([f for f in run_process(b_88) if f["rule"] == "D7"]), 1)

        b_135 = self._board([
            _rec("LINE", "b1", {"netName": "VCC", "layerId": 1, "startX": 1300, "startY": 1000, "endX": 1500, "endY": 1000, "width": 10}),
            _rec("LINE", "b2", {"netName": "VCC", "layerId": 1, "startX": 1500, "startY": 1000, "endX": 1650, "endY": 1150, "width": 10}),
        ])
        self.assertEqual([f for f in run_process(b_135) if f["rule"] == "D7"], [])

    def test_geom_rings_hole_parity_and_arc_sampling(self):
        from preflight.geom import arc_points, point_in_rings, rings_overlap_via

        pts = arc_points((10.0, 0.0), (0.0, 10.0), 90.0, n=8)
        self.assertEqual(len(pts), 8)
        self.assertAlmostEqual(pts[-1][0], 0.0, places=4)
        self.assertAlmostEqual(pts[-1][1], 10.0, places=4)

        outer = [(0.0, 0.0), (20.0, 0.0), (20.0, 20.0), (0.0, 20.0)]
        hole = [(5.0, 5.0), (15.0, 5.0), (15.0, 15.0), (5.0, 15.0)]
        rings = [outer, hole]
        self.assertTrue(point_in_rings(2.0, 2.0, rings))
        self.assertFalse(point_in_rings(10.0, 10.0, rings))
        self.assertIsNone(rings_overlap_via(rings, 10.0, 10.0, 1.0))
        self.assertIsNotNone(rings_overlap_via(rings, 2.0, 2.0, 0.5))

    def test_d6_board_rule_solder_mask_expansion_fallback(self):
        # 焊盘未单独设 topSolderExpansion（None）时继承板级 RULE solderMaskExpansion=3.5 mil -> 触发 D6 必改
        b_rule = self._board([
            _rec("RULE", '["RULE","solderMaskExpansion","Default"]', {"ruleContext": {"padTopExpan": 3.5}}),
            _rec("PAD", "sp1", {"num": "1", "layerId": 1, "netName": "VCC", "centerX": 1500, "centerY": 600,
                                "defaultPad": {"width": 20, "height": 40, "padType": "RECT"}, "topSolderExpansion": None}),
            _rec("PAD", "sp2", {"num": "2", "layerId": 1, "netName": "GND", "centerX": 1526, "centerY": 600,
                                "defaultPad": {"width": 20, "height": 40, "padType": "RECT"}, "topSolderExpansion": None}),
        ])
        d6 = [f for f in run_process(b_rule) if f["rule"] == "D6"]
        self.assertEqual(len(d6), 1)
        self.assertEqual(d6[0]["severity"], "必改")

    def test_e5_poured_polygon_bridges_disconnected_same_net_pads(self):
        # 两个无走线直接相连的底层独立 GND 焊盘被同一块 POURED 实心铺铜覆盖 -> E5 判定已连通
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        lines = [
            _rec("DOCHEAD", None, {"docType": "PCB", "uuid": "pcb-p5"}),
            _rec("LAYER", '["LAYER",1]', {"layerType": "TOP", "layerName": "Top Layer", "use": True}),
            _rec("LAYER", '["LAYER",2]', {"layerType": "BOTTOM", "layerName": "Bottom Layer", "use": True}),
            _rec("PAD", "gp1", {"num": "1", "layerId": 2, "netName": "GND", "centerX": 200, "centerY": 200,
                                "defaultPad": {"width": 40, "height": 40, "padType": "RECT"}}),
            _rec("PAD", "gp2", {"num": "2", "layerId": 2, "netName": "GND", "centerX": 1200, "centerY": 800,
                                "defaultPad": {"width": 40, "height": 40, "padType": "RECT"}}),
            _rec("POUR", "q1", {"netName": "GND", "layerId": 2, "name": "G",
                                "path": [[100, 100, "L", 1500, 100, 1500, 1000, 100, 1000, 100, 100]]}),
            _rec("POURED", '["POURED","q1"]', {"pourFill": [{"strokeWidth": 0, "fill": True, "path": [
                [10.0, 10.0, "L", 150.0, 10.0, 150.0, 100.0, 10.0, 100.0, 10.0, 10.0],
            ]}]}),
        ]
        ep = Path(tmp.name) / "p.epcb2"
        ep.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.assertEqual([f for f in run_electrical(load_board(ep)) if f["rule"] == "E5"], [])

    def test_e7_rotated_and_mirrored_schematic_symbol_pin_alignment(self):
        # 验证原理图器件 rotation=90 + isMirror=True 的逆时针旋转再 X 镜像引脚坐标变换零误差
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        # 局部引脚 (20, 10) -> 逆时针 90° 得 (-10, 20) -> isMirror 取反 dx 得 (+10, 20) -> 加中心 (100, 100) = (110, 120)
        sch_lines = [
            _rec("DOCHEAD", None, {"docType": "SYMBOL", "uuid": "s_rm"}),
            _rec("PIN", "p1", {"partId": "M", "x": 20, "y": 10}),
            _rec("ATTR", "p1m", {"parentId": "p1", "key": "Pin Number", "value": "1"}),
            _rec("DOCHEAD", None, {"docType": "SCH_PAGE", "uuid": "pg"}),
            _rec("COMPONENT", "cm1", {"partId": "M", "x": 100, "y": 100, "rotation": 90, "isMirror": True}),
            _rec("ATTR", "cm1s", {"parentId": "cm1", "key": "Symbol", "value": "s_rm"}),
            _rec("ATTR", "cm1r", {"parentId": "cm1", "key": "Designator", "value": "U9"}),
            _rec("WIRE", "w1", {"zIndex": 1}),
            _rec("ATTR", "w1n", {"parentId": "w1", "key": "NET", "value": "SIG_OK"}),
            _rec("LINE", "l1", {"startX": 110, "startY": 120, "endX": 150, "endY": 120, "lineGroup": "w1"}),
        ]
        p = root / "sch" / "Schematic1" / "P1.esch2"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("\n".join(sch_lines) + "\n", encoding="utf-8")
        sch = load_schematic(root)
        self.assertEqual(sch.components["U9"].pins[0].net, "SIG_OK")
        self.assertEqual([f for f in run_electrical(Board(pcb_uuid=None), schematic=sch) if f["rule"] == "E7"], [])

    def test_d6_zero_numbered_signal_pad_not_exempt_and_d7_duplicate_track_corner_caught(self):
        # Astra P2-02：普通 0 起始编号的小尺寸信号焊盘（非多脚芯片大散热盘）打开放过孔必须报 D6 必改
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        lines_p2 = [
            _rec("DOCHEAD", None, {"docType": "FOOTPRINT", "uuid": "fp_zero"}),
            _rec("PAD", "pz0", {"num": "0", "layerId": 1, "centerX": -30, "centerY": 0,
                                "defaultPad": {"width": 24, "height": 32, "padType": "RECT"}}),
            _rec("PAD", "pz1", {"num": "1", "layerId": 1, "centerX": 30, "centerY": 0,
                                "defaultPad": {"width": 24, "height": 32, "padType": "RECT"}}),
            _rec("DOCHEAD", None, {"docType": "PCB", "uuid": "pcb_z"}),
            _rec("LAYER", '["LAYER",1]', {"layerType": "TOP", "layerName": "Top Layer", "use": True}),
            _rec("LAYER", '["LAYER",2]', {"layerType": "BOTTOM", "layerName": "Bottom Layer", "use": True}),
            _rec("COMPONENT", "cz1", {"layerId": 1, "x": 500, "y": 500, "angle": 0}),
            _rec("ATTR", "czr", {"parentId": "cz1", "key": "Designator", "value": "U2"}),
            _rec("ATTR", "czf", {"parentId": "cz1", "key": "Footprint", "value": "fp_zero"}),
            _rec("PAD_NET", '["PAD_NET","cz1","0","pz0"]', {"padNet": "SIG0"}),
            _rec("PAD_NET", '["PAD_NET","cz1","1","pz1"]', {"padNet": "GND"}),
            _rec("VIA", "vz0", {"netName": "SIG0", "centerX": 470, "centerY": 500, "holeDiameter": 12, "viaDiameter": 24}),
            # Astra P2-03：重复叠加的完全共线走线段不得掩盖 (1300, 800) 处的 90° 直角
            _rec("LINE", "ra1", {"netName": "SIG0", "layerId": 1, "startX": 1100, "startY": 800, "endX": 1300, "endY": 800, "width": 10}),
            _rec("LINE", "ra1_dup", {"netName": "SIG0", "layerId": 1, "startX": 1100, "startY": 800, "endX": 1300, "endY": 800, "width": 10}),
            _rec("LINE", "ra2", {"netName": "SIG0", "layerId": 1, "startX": 1300, "startY": 800, "endX": 1300, "endY": 1000, "width": 10}),
        ]
        ep = Path(tmp.name) / "z.epcb2"
        ep.write_text("\n".join(lines_p2) + "\n", encoding="utf-8")
        proc = run_process(load_board(ep))
        self.assertEqual(len([f for f in proc if f["rule"] == "D6" and f["severity"] == "必改"]), 1)
        self.assertEqual(len([f for f in proc if f["rule"] == "D7"]), 1)


if __name__ == "__main__":
    unittest.main()
