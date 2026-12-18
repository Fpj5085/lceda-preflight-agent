"""A2（E6 铺铜/实心铜皮短路、E7 .esch2 原理图与图板一致性、E8 电源接口语义）与 A3（D6 阻焊桥/盘中孔、D7 90° 直角）单元测试。"""
import json
import tempfile
import unittest
from pathlib import Path

from preflight.board import Board, load_board
from preflight.rules.electrical import run_electrical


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



if __name__ == "__main__":
    unittest.main()
