"""电气规则测试：沿用 test_read_board.py 的合成工程写法。"""
import contextlib
import io
import json
import random
import shutil
import tempfile
import unittest
from pathlib import Path

from preflight.__main__ import format_findings, main
from preflight.board import build_board
from preflight.project import choose_pcb, list_pcbs
from preflight.records import pcb_document
from preflight.rules.electrical import run_electrical
from tests.test_read_board import make_project, rec


def comp(cid, ref, net, num="1"):
    """一个器件（可多次调用累加焊盘），焊盘 num 接 net。"""
    return [rec("COMPONENT", cid, {"layerId": 1, "x": 100, "y": 100}),
            rec("ATTR", "a-" + cid, {"parentId": cid, "key": "Designator", "value": ref}),
            rec("PAD_NET", '["PAD_NET","' + cid + '","' + num + '","p-' + cid + num + '"]', {"padNet": net})]


def track(net, x):
    return rec("LINE", "tx-" + net + "-" + str(x), {"netName": net, "layerId": 1, "startX": x, "startY": 0,
                                                    "endX": x + 100, "endY": 0, "width": 10})


def via(net, vid):
    return rec("VIA", vid, {"netName": net, "centerX": 10, "centerY": 10, "holeDiameter": 12, "viaDiameter": 24})


GND_PAD = rec("PAD_NET", '["PAD_NET","c2","1","p3"]', {"padNet": "GND"})      # 让 GND 过孔有焊盘


class Electrical(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_(self, extra=()):
        shutil.rmtree(self.root / "pcb", ignore_errors=True)     # 同一目录可反复建工程
        pf = make_project(self.root, extra_lines=list(extra))
        ref = choose_pcb(list_pcbs(pf))
        return run_electrical(build_board(pcb_document(ref.file)))

    def rules(self, findings):
        return sorted(f["rule"] for f in findings)

    def e2_of(self, findings, ref):
        return [x for x in findings if x["rule"] == "E2" and x["refs"] == [ref]]

    def test_every_finding_has_the_full_shape(self):
        for f in self.run_([*comp("c3", "C3", "vcc"), *comp("c4", "C4", "Net-(C4-Pad1)")]):
            self.assertEqual(set(f), {"rule", "severity", "message", "refs", "nets", "at_mm"})
            self.assertIn(f["severity"], ("必改", "风险", "建议"))
            self.assertIsInstance(f["refs"], list)
            self.assertIsInstance(f["nets"], list)
            self.assertTrue(f["message"])

    # 基础工程：VCC 有焊盘和走线；GND 有过孔和铺铜但没有焊盘；R1.2 没有网络
    def test_baseline_only_known_findings(self):
        self.assertEqual(self.rules(self.run_()), ["E2", "E4"])

    def test_e1_single_pad_net_without_copper(self):
        f = [x for x in self.run_(comp("c3", "C3", "EN")) if x["rule"] == "E1"]
        self.assertEqual(len(f), 1)
        self.assertEqual((f[0]["severity"], f[0]["refs"], f[0]["nets"], f[0]["at_mm"]),
                         ("风险", ["C3"], ["EN"], None))
        self.assertIn("EN", f[0]["message"])

    def test_e1_negative_net_reached_by_track_via_or_pour(self):
        cases = {"track": track("EN", 300),
                 "via": via("EN", "v-en"),
                 "pour": rec("POUR", "q-en", {"netName": "EN", "layerId": 1, "name": "P"})}
        for name, copper in cases.items():
            with self.subTest(name):
                self.assertNotIn("E1", self.rules(self.run_([*comp("c3", "C3", "EN"), copper])))

    def test_e1_negative_net_shared_by_two_pads(self):
        f = self.run_([*comp("c3", "C3", "EN"), *comp("c4", "C4", "EN")])
        self.assertNotIn("E1", self.rules(f))

    def test_e2_unconnected_pads_are_only_a_hint(self):
        f = [x for x in self.run_() if x["rule"] == "E2"]
        self.assertEqual(len(f), 1)
        self.assertEqual((f[0]["severity"], f[0]["refs"], f[0]["nets"]), ("建议", ["R1"], []))
        self.assertIn("引脚 2", f[0]["message"])

    def test_e2_negative(self):
        cases = {"single_pad_component": comp("c3", "C3", ""),
                 "two_pads_both_connected": [*comp("c3", "C3", "GND", num="1"),
                                             *comp("c3", "C3", "VCC", num="2")]}
        for name, extra in cases.items():
            with self.subTest(name):
                self.assertEqual(self.e2_of(self.run_(extra), "C3"), [])

    def test_e2_lists_every_unconnected_pad(self):
        c3 = comp("c3", "C3", "", num="1") + comp("c3", "C3", "", num="2") + comp("c3", "C3", "SIG", num="3")
        f = [x for x in self.run_(c3) if x["rule"] == "E2" and x["refs"] == ["C3"]]
        self.assertEqual(len(f), 1)
        self.assertIn("2 个焊盘", f[0]["message"])
        self.assertIn("引脚 1, 2", f[0]["message"])

    def test_e3_auto_generated_net_names(self):
        for net in ("Net-(C3-Pad1)", "$4N01", "N$12"):
            with self.subTest(net):
                f = [x for x in self.run_(comp("c3", "C3", net)) if x["rule"] == "E3"]
                self.assertEqual(len(f), 1)
                self.assertEqual((f[0]["refs"], f[0]["nets"]), (["C3"], [net]))
                self.assertIn(net, f[0]["message"])

    def test_e3_auto_names_merged_into_one_finding(self):
        extra = [*comp("c3", "C3", "$1N01"), *comp("c4", "C4", "$1N02"), *comp("c5", "C5", "Net-(C5-Pad1)")]
        f = [x for x in self.run_(extra) if x["rule"] == "E3"]
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["nets"], ["$1N01", "$1N02", "Net-(C5-Pad1)"])
        self.assertIn("3 个网络", f[0]["message"])

    def test_kicad_unconnected_net_is_treated_as_no_net(self):
        f = self.run_(comp("c3", "C3", "unconnected-(C3-Pad1)", num="1") + comp("c3", "C3", "SIG", num="2"))
        self.assertFalse([x for x in f if x["rule"] in ("E1", "E3") and "unconnected-(C3-Pad1)" in x["nets"]])
        e2 = [x for x in f if x["rule"] == "E2" and x["refs"] == ["C3"]]
        g = self.run_(comp("c3", "C3", "unconnected-(C3-Pad1)", num="1") + comp("c3", "C3", "SIG", num="2")
                      + [track("unconnected-(C3-Pad1)", 300)])
        self.assertFalse([x for x in g if x["rule"] == "E4"
                          and x["nets"] == ["unconnected-(C3-Pad1)"]])   # a stub on an NC pin is not orphan copper
        self.assertEqual(len(e2), 1)

    def test_e3_names_differing_only_by_case(self):
        f = [x for x in self.run_([*comp("c3", "C3", "vcc"), *comp("c4", "C4", "VCC2")])
             if x["rule"] == "E3"]
        self.assertEqual(len(f), 1)
        self.assertEqual((f[0]["severity"], f[0]["nets"], f[0]["refs"]), ("必改", ["VCC", "vcc"], ["C3", "R1"]))
        self.assertNotIn("VCC2", f[0]["message"])

    def test_e3_negative_ordinary_names(self):
        f = self.run_([GND_PAD, *comp("c3", "C3", "VCCA"), *comp("c4", "C4", "GND")])
        self.assertNotIn("E3", self.rules(f))

    def test_e4_track_and_via_on_net_without_pads(self):
        f = [x for x in self.run_([track("X1", 300), via("X2", "v-x2")]) if x["rule"] == "E4"]
        by_net = {tuple(x["nets"]): x for x in f}
        self.assertEqual(sorted(by_net), [("GND",), ("X1",), ("X2",)])
        self.assertEqual({x["severity"] for x in f}, {"必改"})
        gnd, x1, x2 = by_net[("GND",)], by_net[("X1",)], by_net[("X2",)]
        self.assertEqual((gnd["refs"], gnd["at_mm"]), ([], [1.27, 1.27]))
        self.assertIn("1 个过孔", gnd["message"])
        self.assertEqual((x1["at_mm"], x2["at_mm"]), ([7.62, 0.0], [0.254, 0.254]))
        self.assertIn("1 条走线", x1["message"])

    def test_e4_negative_copper_whose_net_has_a_pad_or_no_net(self):
        f = self.run_([GND_PAD, track("VCC", 300), track("", 400)])
        self.assertEqual([x["nets"] for x in f if x["rule"] == "E4"], [])

    def test_result_order_is_deterministic(self):
        pf = make_project(self.root, extra_lines=[
            *comp("c3", "C3", "vcc"), *comp("c4", "C4", "Net-(C4-Pad1)"),
            *comp("c5", "C5", "", num="1"), *comp("c5", "C5", "", num="2"),
            track("X1", 300)])
        b = build_board(pcb_document(choose_pcb(list_pcbs(pf)).file))
        expected = run_electrical(b)
        # E1：vcc 与 Net-(C4-Pad1) 各只有 1 个焊盘且无铜；E2：R1.2 与 C5 的两个焊盘；
        # E3：vcc/VCC 大小写冲突 + 自动生成的名字；E4：GND 过孔与 X1 走线没有焊盘
        self.assertEqual(self.rules(expected), ["E1", "E1", "E2", "E2", "E3", "E3", "E4", "E4"])
        rng = random.Random(7)
        for _ in range(5):
            rng.shuffle(b.pad_nets)
            rng.shuffle(b.tracks)
            rng.shuffle(b.vias)
            self.assertEqual(run_electrical(b), expected)


class CheckCli(unittest.TestCase):
    def run_cli(self, extra=(), *opts):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        pf = make_project(Path(tmp.name), extra_lines=list(extra))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            code = main(["check", str(pf), *opts])
        return code, buf.getvalue()

    def test_table_output_and_exit_code_1_on_must_fix(self):
        code, out = self.run_cli([*comp("c3", "C3", "vcc")], "--pcb", "主板")
        self.assertEqual(code, 1)
        # 必改：VCC/vcc 大小写冲突 + GND 过孔孤立铜；风险：vcc 单点网络；建议：R1.2 未接网络
        for s in ("PCB：主板", "必改 (2)", "风险 (1)", "建议 (1)", "E3", "E4", "VCC vcc", "C3 R1"):
            self.assertIn(s, out)
        self.assertNotIn("未发现", out)

    def test_json_output(self):
        code, out = self.run_cli([GND_PAD], "--json")
        self.assertEqual(code, 0)                      # 只剩 建议 级的 E2
        d = json.loads(out)
        self.assertEqual(d["pcb"], "主板")
        self.assertEqual((d["counts"], [f["rule"] for f in d["findings"]]),
                         ({"必改": 0, "风险": 0, "建议": 1}, ["E2"]))

    def test_no_must_fix_exit_code_0_and_number_selector(self):
        code, out = self.run_cli([GND_PAD], "--pcb", "1")       # 只剩 建议 级的 E2
        self.assertEqual(code, 0)
        self.assertIn("PCB：主板", out)
        self.assertNotIn("必改", out)

    def test_no_findings_at_all(self):
        # 合成工程里 R1.2 固定没有网络，所以"一条都没有"直接测表格函数
        self.assertIn("未发现电气问题", format_findings([]))

    def test_bad_pcb_selector(self):
        self.assertEqual(self.run_cli((), "--pcb", "9")[0], 2)
        self.assertEqual(self.run_cli((), "--pcb", "nope")[0], 2)


if __name__ == "__main__":
    unittest.main()
