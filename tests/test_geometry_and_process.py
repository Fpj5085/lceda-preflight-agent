"""几何连通/短路（E5/E6）、网络名分隔符（E3）、基础工艺规则（D1–D5）、audit 命令及 3 个示例工程的自动化测试。"""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from preflight.__main__ import main
from preflight.board import load_board
from preflight.geom import pad_pad_dist, point_in_poly, point_pad_dist, point_seg_dist, seg_pad_dist, seg_poly_dist, seg_seg_dist
from preflight.report import render_markdown_report
from preflight.rules.electrical import run_electrical
from preflight.rules.process import run_process

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = REPO_ROOT / "examples"


def _rec(rtype, rid, body):
    h = json.dumps({"type": rtype, "ticket": 1, "id": rid}, separators=(",", ":"))
    b = "" if body is None else json.dumps(body, separators=(",", ":"))
    return f"{h}||{b}|"


def _make_geom_project(root: Path, extra_lines=()):
    lines = [
        _rec("DOCHEAD", "DOCHEAD", {"docType": "FOOTPRINT", "uuid": "fp-2p"}),
        _rec("PAD", "p1", {"num": "1", "layerId": 1, "centerX": -50, "centerY": 0, "padAngle": 0,
                           "defaultPad": {"width": 40, "height": 40, "padType": "RECT"}}),
        _rec("PAD", "p2", {"num": "2", "layerId": 1, "centerX": 50, "centerY": 0, "padAngle": 0,
                           "defaultPad": {"width": 40, "height": 40, "padType": "RECT"}}),
        _rec("DOCHEAD", "DOCHEAD", {"docType": "PCB", "uuid": "pcb-g1"}),
        _rec("LAYER", '["LAYER",1]', {"layerType": "TOP", "layerName": "Top Layer", "use": True}),
        _rec("LAYER", '["LAYER",2]', {"layerType": "BOTTOM", "layerName": "Bottom Layer", "use": True}),
        _rec("LAYER", '["LAYER",3]', {"layerType": "TOP_SILK", "layerName": "Top Silk", "use": True}),
        _rec("LAYER", '["LAYER",11]', {"layerType": "OUTLINE", "layerName": "Board Outline", "use": True}),
        _rec("POLY", "o1", {"layerId": 11, "path": [0, 0, "L", 2000, 0, 2000, 1000, 0, 1000, 0, 0]}),
        _rec("COMPONENT", "c1", {"layerId": 1, "x": 300, "y": 500, "angle": 0}),
        _rec("ATTR", "a1r", {"parentId": "c1", "key": "Designator", "value": "R1"}),
        _rec("ATTR", "a1f", {"parentId": "c1", "key": "Footprint", "value": "fp-2p"}),
        _rec("COMPONENT", "c2", {"layerId": 1, "x": 900, "y": 500, "angle": 0}),
        _rec("ATTR", "a2r", {"parentId": "c2", "key": "Designator", "value": "R2"}),
        _rec("ATTR", "a2f", {"parentId": "c2", "key": "Footprint", "value": "fp-2p"}),
        _rec("PAD_NET", '["PAD_NET","c1","1","n1"]', {"padNet": "NET_A"}),
        _rec("PAD_NET", '["PAD_NET","c1","2","n2"]', {"padNet": "NET_B"}),
        _rec("PAD_NET", '["PAD_NET","c2","1","n3"]', {"padNet": "NET_A"}),
        _rec("PAD_NET", '["PAD_NET","c2","2","n4"]', {"padNet": "NET_B"}),
        *extra_lines,
    ]
    (root / "pcb").mkdir(exist_ok=True)
    (root / "pcb" / "G.epcb2").write_text("\n".join(lines) + "\n", encoding="utf-8")
    pf = root / "g.eprj3"
    pf.write_text(json.dumps({"name": "g", "profile": {"pcbs": {"pcb-g1": {"title": "测试板"}}}}, ensure_ascii=False),
                  encoding="utf-8")
    return pf


class GeomPrimitives(unittest.TestCase):
    def test_segment_distances(self):
        self.assertAlmostEqual(point_seg_dist(5.0, 3.0, 0.0, 0.0, 10.0, 0.0), 3.0)
        self.assertAlmostEqual(seg_seg_dist((0, 0), (10, 0), (5, -5), (5, 5)), 0.0)
        self.assertAlmostEqual(seg_seg_dist((0, 0), (10, 0), (0, 2), (10, 2)), 2.0)

    def test_point_in_polygon(self):
        sq = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
        self.assertTrue(point_in_poly(5.0, 5.0, sq))
        self.assertFalse(point_in_poly(15.0, 5.0, sq))

    def test_rotated_pad_distance(self):
        pad = {"x_mm": 10.0, "y_mm": 10.0, "w_mm": 2.0, "h_mm": 1.0, "shape": "RECT", "angle": 90.0}
        # 旋转 90 度后宽沿 Y 方向 [-1, +1]、高沿 X 方向 [-0.5, +0.5]
        self.assertAlmostEqual(seg_pad_dist((10.0, 12.0), (10.0, 13.0), pad), 1.0, places=4)
        self.assertAlmostEqual(seg_pad_dist((11.5, 10.0), (12.5, 10.0), pad), 1.0, places=4)

    def test_circle_rect_and_non_circular_ellipse_distances(self):
        # 独立审查 D1 反例：半径 1 mm 圆焊盘在 (0,0) 与 0.2x0.2 mm 方焊盘在 (1,1)，真距约 sqrt(0.9^2+0.9^2)-1 ≈ 0.2728 mm
        c_pad = {"x_mm": 0.0, "y_mm": 0.0, "w_mm": 2.0, "h_mm": 2.0, "shape": "CIRCLE", "angle": 0.0}
        r_pad = {"x_mm": 1.0, "y_mm": 1.0, "w_mm": 0.2, "h_mm": 0.2, "shape": "RECT", "angle": 0.0}
        self.assertAlmostEqual(pad_pad_dist(c_pad, r_pad), (0.9**2 + 0.9**2) ** 0.5 - 1.0, places=3)
        # 独立审查 D2 反例：4x1 mm 非等轴椭圆，点 (1.95, 0.4) 在椭圆外（(1.95/2)^2 + (0.4/0.5)^2 = 1.59 > 1），距离必须 > 0
        e_pad = {"x_mm": 0.0, "y_mm": 0.0, "w_mm": 4.0, "h_mm": 1.0, "shape": "ELLIPSE", "angle": 0.0}
        self.assertGreater(point_pad_dist(1.95, 0.4, e_pad), 0.1)
        self.assertEqual(point_pad_dist(0.0, 0.0, e_pad), 0.0)
        # 独立审查 D3 反例：线段从 (-2,5) 穿越 [0,10]^2 铺铜到 (12,5)，无端点在内但必须判定为相交（距离 0）
        sq = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
        self.assertEqual(seg_poly_dist((-2.0, 5.0), (12.0, 5.0), sq), 0.0)


class GeometryElectricalRules(unittest.TestCase):
    def _load(self, extra=()):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        pf = _make_geom_project(Path(tmp.name), extra)
        return load_board(pf.parent / "pcb" / "G.epcb2")

    def test_e5_detects_broken_net_and_clears_when_routed(self):
        # 仅连 NET_A，不连 NET_B -> NET_B 必须报 E5，NET_A 不报
        b = self._load([
            _rec("LINE", "ta", {"netName": "NET_A", "layerId": 1, "startX": 250, "startY": 500, "endX": 850, "endY": 500, "width": 10}),
        ])
        e5 = [f for f in run_electrical(b) if f["rule"] == "E5"]
        self.assertEqual(len(e5), 1)
        self.assertEqual((e5[0]["severity"], e5[0]["nets"]), ("必改", ["NET_B"]))
        self.assertIsNotNone(e5[0]["at_mm"])

        # 再通过过孔 + 底层走线连通 NET_B -> E5 归零
        b2 = self._load([
            _rec("LINE", "ta", {"netName": "NET_A", "layerId": 1, "startX": 250, "startY": 500, "endX": 850, "endY": 500, "width": 10}),
            _rec("LINE", "tb1", {"netName": "NET_B", "layerId": 1, "startX": 350, "startY": 500, "endX": 350, "endY": 400, "width": 10}),
            _rec("VIA",  "vb1", {"netName": "NET_B", "centerX": 350, "centerY": 400, "holeDiameter": 12, "viaDiameter": 24}),
            _rec("LINE", "tb2", {"netName": "NET_B", "layerId": 2, "startX": 350, "startY": 400, "endX": 950, "endY": 400, "width": 10}),
            _rec("VIA",  "vb2", {"netName": "NET_B", "centerX": 950, "centerY": 400, "holeDiameter": 12, "viaDiameter": 24}),
            _rec("LINE", "tb3", {"netName": "NET_B", "layerId": 1, "startX": 950, "startY": 400, "endX": 950, "endY": 500, "width": 10}),
        ])
        self.assertEqual([f for f in run_electrical(b2) if f["rule"] == "E5"], [])

    def test_e6_same_layer_short_vs_different_layer_crossing(self):
        # 避开 R1.2(350,500)：在 y=650 上画 NET_A 水平走线，NET_B 竖直走线在 (600, 650) 交叉 -> 仅 1 处 E6
        b_short = self._load([
            _rec("LINE", "ta", {"netName": "NET_A", "layerId": 1, "startX": 450, "startY": 650, "endX": 750, "endY": 650, "width": 10}),
            _rec("LINE", "tb", {"netName": "NET_B", "layerId": 1, "startX": 600, "startY": 550, "endX": 600, "endY": 750, "width": 10}),
        ])
        e6 = [f for f in run_electrical(b_short) if f["rule"] == "E6"]
        self.assertEqual(len(e6), 1)
        self.assertEqual((e6[0]["severity"], e6[0]["nets"]), ("必改", ["NET_A", "NET_B"]))

        # 不同层交叉：NET_A 在顶层，NET_B 在底层 -> 不报 E6
        b_ok = self._load([
            _rec("LINE", "ta", {"netName": "NET_A", "layerId": 1, "startX": 450, "startY": 650, "endX": 750, "endY": 650, "width": 10}),
            _rec("LINE", "tb", {"netName": "NET_B", "layerId": 2, "startX": 600, "startY": 550, "endX": 600, "endY": 750, "width": 10}),
        ])
        self.assertEqual([f for f in run_electrical(b_ok) if f["rule"] == "E6"], [])

    def test_e3_separator_only_conflict(self):
        b = self._load([
            _rec("PAD_NET", '["PAD_NET","c1","1","n1"]', {"padNet": "VCC_3V3"}),
            _rec("PAD_NET", '["PAD_NET","c2","1","n3"]', {"padNet": "VCC3V3"}),
        ])
        e3 = [f for f in run_electrical(b) if f["rule"] == "E3"]
        self.assertEqual(len(e3), 1)
        self.assertEqual((e3[0]["severity"], e3[0]["nets"]), ("风险", ["VCC3V3", "VCC_3V3"]))

    def test_bottom_component_mirrors_local_y(self):
        # 封装局部点 (0, +50) 在底面（angle=0）应镜像到 (0, -50)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        lines = [
            _rec("DOCHEAD", "DOCHEAD", {"docType": "FOOTPRINT", "uuid": "fp-asym"}),
            _rec("PAD", "p1", {"num": "1", "layerId": 1, "centerX": 0, "centerY": 50, "padAngle": 0,
                               "defaultPad": {"width": 30, "height": 30, "padType": "RECT"}}),
            _rec("DOCHEAD", "DOCHEAD", {"docType": "PCB", "uuid": "pcb-bot"}),
            _rec("LAYER", '["LAYER",1]', {"layerType": "TOP", "layerName": "Top Layer", "use": True}),
            _rec("LAYER", '["LAYER",2]', {"layerType": "BOTTOM", "layerName": "Bottom Layer", "use": True}),
            _rec("COMPONENT", "c1", {"layerId": 2, "x": 500, "y": 500, "angle": 0}),
            _rec("ATTR", "a1", {"parentId": "c1", "key": "Designator", "value": "U1"}),
            _rec("ATTR", "a2", {"parentId": "c1", "key": "Footprint", "value": "fp-asym"}),
        ]
        p = Path(tmp.name) / "b.epcb2"
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        b = load_board(p)
        self.assertEqual(len(b.pads), 1)
        self.assertAlmostEqual(b.pads[0]["y_mm"], 450 * 0.0254, places=4)
        self.assertEqual(b.pads[0]["layers"], ["Bottom Layer"])

    def test_standalone_bottom_pads_layer_and_no_false_merge(self):
        # 独立审查 P0-2a & P0-2b 反例：
        # 1) 两个底层独立焊盘（layerId=2）由底层走线连通 -> 层必须为 Bottom Layer，且不误报 E5
        # 2) 两个同编号独立焊盘相距 15.24 mm（600 mil）无铜连通 -> 绝不可按 <PAD>.1 合并，必须报 E5
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        lines = [
            _rec("DOCHEAD", "DOCHEAD", {"docType": "PCB", "uuid": "pcb-sp"}),
            _rec("LAYER", '["LAYER",1]', {"layerType": "TOP", "layerName": "Top Layer", "use": True}),
            _rec("LAYER", '["LAYER",2]', {"layerType": "BOTTOM", "layerName": "Bottom Layer", "use": True}),
            _rec("PAD", "sp1", {"num": "1", "layerId": 2, "netName": "BOT_OK", "centerX": 100, "centerY": 100,
                                "defaultPad": {"width": 40, "height": 40, "padType": "RECT"}}),
            _rec("PAD", "sp2", {"num": "2", "layerId": 2, "netName": "BOT_OK", "centerX": 400, "centerY": 100,
                                "defaultPad": {"width": 40, "height": 40, "padType": "RECT"}}),
            _rec("LINE", "tb1", {"netName": "BOT_OK", "layerId": 2, "startX": 100, "startY": 100, "endX": 400, "endY": 100, "width": 10}),
            _rec("PAD", "sp3", {"num": "1", "layerId": 1, "netName": "ISO_PAD", "centerX": 100, "centerY": 400,
                                "defaultPad": {"width": 40, "height": 40, "padType": "RECT"}}),
            _rec("PAD", "sp4", {"num": "1", "layerId": 1, "netName": "ISO_PAD", "centerX": 700, "centerY": 400,
                                "defaultPad": {"width": 40, "height": 40, "padType": "RECT"}}),
        ]
        p = Path(tmp.name) / "sp.epcb2"
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        b = load_board(p)
        bot_pads = [x for x in b.pads if x["net"] == "BOT_OK"]
        self.assertEqual([x["layers"] for x in bot_pads], [["Bottom Layer"], ["Bottom Layer"]])
        e5 = [f for f in run_electrical(b) if f["rule"] == "E5"]
        self.assertEqual([f["nets"] for f in e5], [["ISO_PAD"]])

    def test_e5_track_passing_through_pour_connects(self):
        # 独立审查 D3 反例：走线端点均在铺铜外，但线段穿越铺铜 -> 必须连通
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        lines = [
            _rec("DOCHEAD", "DOCHEAD", {"docType": "PCB", "uuid": "pcb-tp"}),
            _rec("LAYER", '["LAYER",1]', {"layerType": "TOP", "layerName": "Top Layer", "use": True}),
            _rec("PAD", "p1", {"num": "1", "layerId": 1, "netName": "GND", "centerX": 50, "centerY": 200,
                               "defaultPad": {"width": 30, "height": 30, "padType": "RECT"}}),
            _rec("PAD", "p2", {"num": "2", "layerId": 1, "netName": "GND", "centerX": 300, "centerY": 250,
                               "defaultPad": {"width": 30, "height": 30, "padType": "RECT"}}),
            _rec("POUR", "q1", {"netName": "GND", "layerId": 1, "name": "P", "path": [[200, 100, "L", 400, 100, 400, 300, 200, 300]]}),
            # 走线起点 (50,200) 接 p1，终点 (500,200) 在铺铜另一侧，穿越铺铜 [200..400, 100..300]
            _rec("LINE", "t1", {"netName": "GND", "layerId": 1, "startX": 50, "startY": 200, "endX": 500, "endY": 200, "width": 10}),
        ]
        p = Path(tmp.name) / "tp.epcb2"
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.assertEqual([f for f in run_electrical(load_board(p)) if f["rule"] == "E5"], [])


class ProcessRulesAndExamples(unittest.TestCase):
    def _run_cli(self, argv):
        buf, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
            code = main(argv)
        return code, buf.getvalue(), err.getvalue()

    def test_process_rules_thresholds_and_clean_pass(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        pf = _make_geom_project(Path(tmp.name), [
            _rec("VIA", "v-ok", {"netName": "NET_A", "centerX": 500, "centerY": 300, "holeDiameter": 12, "viaDiameter": 24}),
            _rec("LINE", "t-ok", {"netName": "NET_A", "layerId": 1, "startX": 250, "startY": 500, "endX": 850, "endY": 500, "width": 10}),
        ])
        b = load_board(pf.parent / "pcb" / "G.epcb2")
        self.assertEqual(run_process(b), [])

        # 独立审查 D4 反例：0.149 mm 钻孔（5.866 mil）与 0.089 mm 线宽（3.504 mil）必须判为"必改"，不可被容差吃成"风险"
        pf_bad = _make_geom_project(Path(tmp.name), [
            _rec("VIA", "v-d1-edge", {"netName": "NET_A", "centerX": 500, "centerY": 300,
                                      "holeDiameter": 0.149 / 0.0254, "viaDiameter": 0.45 / 0.0254}),
            _rec("LINE", "t-d3-edge", {"netName": "NET_A", "layerId": 1, "startX": 250, "startY": 300,
                                       "endX": 450, "endY": 300, "width": 0.089 / 0.0254}),
        ])
        res = {(f["rule"], f["severity"]) for f in run_process(load_board(pf_bad.parent / "pcb" / "G.epcb2"))}
        self.assertIn(("D1", "必改"), res)
        self.assertIn(("D3", "必改"), res)

    def test_audit_rejects_out_dir_inside_project_and_escapes_markdown(self):
        # 独立审查 D6 反例：--out 指向工程目录内必须报错退出码 2，绝不污染原工程
        proj = EXAMPLES / "01-clean-board" / "01-clean-board.eprj3"
        code, _, err = self._run_cli(["audit", str(proj), "--out", str(proj.parent / "nested-out")])
        self.assertEqual(code, 2)
        self.assertIn("不能位于原工程目录内", err)
        # 报告表格转义竖线与换行
        md = render_markdown_report(
            "T", {"copper_layers": 2, "components": 1, "pads": 1, "tracks": 0, "track_length_mm": 0, "vias": 0, "pours": 0, "nets": 1},
            [{"rule": "E3", "severity": "必改", "message": "a|b\nc", "refs": ["R1"], "nets": ["N|1"], "at_mm": [1.0, 2.0]}],
            "a" * 64, "a" * 64,
        )
        self.assertIn(r"a\|b c", md)
        self.assertIn(r"N\|1", md)

    def test_example_01_clean_board_passes_audit_and_writes_report(self):
        proj = EXAMPLES / "01-clean-board" / "01-clean-board.eprj3"
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out_dir = Path(tmp.name) / "out"
        code, out, _ = self._run_cli(["audit", str(proj), "--out", str(out_dir)])
        self.assertEqual(code, 0)
        self.assertIn("未发现电气或工艺问题", out)
        self.assertIn("原工程未修改（SHA256 一致）", out)
        self.assertTrue((out_dir / "报告.md").is_file())
        data = json.loads((out_dir / "findings.json").read_text(encoding="utf-8"))
        self.assertEqual(data["counts"], {"必改": 0, "风险": 0, "建议": 0})
        self.assertTrue(data["original_unchanged"])

    def test_example_02_electrical_faults_catches_all_injected_classes(self):
        proj = EXAMPLES / "02-electrical-faults" / "02-electrical-faults.eprj3"
        code, out, _ = self._run_cli(["audit", str(proj), "--json"])
        self.assertEqual(code, 1)
        data = json.loads(out)
        rules = {f["rule"] for f in data["findings"]}
        self.assertEqual(rules, {"E1", "E3", "E4", "E5", "E6", "E7", "E8"})
        self.assertTrue(data["original_unchanged"])

    def test_example_03_process_faults_clean_electrical_and_all_dfm_caught(self):
        proj = EXAMPLES / "03-process-faults" / "03-process-faults.eprj3"
        # 纯电气检查无误报
        c_elec, _, _ = self._run_cli(["check", str(proj), "--json"])
        self.assertEqual(c_elec, 0)
        # 综合审核检出 D1..D7
        c_aud, out, _ = self._run_cli(["audit", str(proj), "--json"])
        self.assertEqual(c_aud, 1)
        data = json.loads(out)
        rules = {f["rule"] for f in data["findings"]}
        self.assertEqual(rules, {"D1", "D2", "D3", "D4", "D5", "D6", "D7"})
        self.assertTrue(data["original_unchanged"])


if __name__ == "__main__":
    unittest.main()
