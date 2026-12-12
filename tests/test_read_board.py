"""读板模块测试：用最小的合成工程，不依赖任何真实板文件。"""
import json
import tempfile
import unittest
from pathlib import Path

from preflight.board import build_board, path_points
from preflight.project import ProjectError, choose_pcb, list_pcbs
from preflight.records import parse_line, pcb_document


def rec(rtype, rid, body):
    head = json.dumps({"type": rtype, "ticket": 1, "id": rid}, separators=(",", ":"))
    return f"{head}||{json.dumps(body, separators=(',', ':')) if body is not None else ''}|"


def make_project(root: Path, extra_lines=(), declared=True, pcb_uuid="pcb0001"):
    pcb_lines = [
        rec("DOCHEAD", "DOCHEAD", {"docType": "FOOTPRINT", "uuid": "fp01"}),
        rec("PAD", "e1", {"num": "1"}),
        rec("DOCHEAD", "DOCHEAD", {"docType": "PCB", "uuid": pcb_uuid}),
        rec("LAYER", '["LAYER",1]', {"layerType": "TOP", "layerName": "Top Layer", "use": True}),
        rec("LAYER", '["LAYER",2]', {"layerType": "BOTTOM", "layerName": "Bottom Layer", "use": True}),
        rec("LAYER", '["LAYER",3]', {"layerType": "TOP_SILK", "layerName": "Top Silk", "use": True}),
        rec("LAYER", '["LAYER",11]', {"layerType": "OUTLINE", "layerName": "Board Outline", "use": True}),
        rec("COMPONENT", "c1", {"layerId": 1, "x": 100, "y": 200, "angle": 90}),
        rec("COMPONENT", "c2", {"layerId": 2, "x": 0, "y": 0, "angle": 0}),
        rec("ATTR", "a1", {"parentId": "c1", "key": "Designator", "value": "R1"}),
        rec("ATTR", "a2", {"parentId": "c2", "key": "Designator", "value": "U1"}),
        rec("PAD_NET", '["PAD_NET","c1","1","p1"]', {"padNet": "VCC"}),
        rec("PAD_NET", '["PAD_NET","c1","2","p2"]', {"padNet": ""}),
        # 走线：t1 先画后改（以最后一条为准），t2 被删除，t3 在丝印层（不算走线）
        rec("LINE", "t1", {"netName": "VCC", "layerId": 1, "startX": 0, "startY": 0, "endX": 10, "endY": 0, "width": 10}),
        rec("LINE", "t2", {"netName": "GND", "layerId": 2, "startX": 0, "startY": 0, "endX": 5, "endY": 0, "width": 10}),
        rec("LINE", "t3", {"netName": "", "layerId": 3, "startX": 0, "startY": 0, "endX": 5, "endY": 5, "width": 5}),
        rec("LINE", "t1", {"netName": "VCC", "layerId": 1, "startX": 0, "startY": 0, "endX": 0, "endY": 100, "width": 10}),
        rec("LINE", "t2", None),
        rec("VIA", "v1", {"netName": "GND", "centerX": 50, "centerY": 50, "holeDiameter": 12, "viaDiameter": 24}),
        rec("POUR", "q1", {"netName": "GND", "layerId": 2, "name": "POUR1", "path": [[0, 0, "L", 1000, 0, 1000, 500, 0, 500]]}),
        rec("POLY", "o1", {"layerId": 11, "path": [0, 0, "L", 1000, 0, 1000, 500, 0, 500, 0, 0]}),
        *extra_lines,
    ]
    (root / "pcb").mkdir()
    (root / "pcb" / "Board.epcb2").write_text("\n".join(pcb_lines) + "\n", encoding="utf-8")
    manifest = {"name": "demo"}
    if declared:
        manifest["profile"] = {"pcbs": {pcb_uuid: {"title": "主板"}}}
    pf = root / "demo.eprj3"
    pf.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    return pf


class Records(unittest.TestCase):
    def test_parse_line(self):
        h, b = parse_line('{"type":"VIA","id":"v"}||{"x":1}|')
        self.assertEqual((h["type"], b), ("VIA", {"x": 1}))
        self.assertEqual(parse_line('{"type":"VIA","id":"v"}|||')[1], None)   # 空主体 = 已删除
        self.assertIsNone(parse_line("not a record"))


class ReadBoard(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def board(self, **kw):
        pf = make_project(self.root, **kw)
        ref = choose_pcb(list_pcbs(pf))
        return ref, build_board(pcb_document(ref.file))

    def test_project_resolves_pcb_by_dochead(self):
        ref, b = self.board()
        self.assertEqual((ref.title, ref.uuid, b.pcb_uuid), ("主板", "pcb0001", "pcb0001"))

    def test_counts_and_units(self):
        _, b = self.board()
        s = b.summary()
        self.assertEqual(s["copper_layers"], 2)
        self.assertEqual(s["components"], 2)
        self.assertEqual(s["tracks"], 1)                     # t2 已删除，t3 在丝印层
        self.assertAlmostEqual(s["track_length_mm"], 2.54)   # 100 mil，取最后一条记录
        self.assertEqual(s["vias"], 1)
        self.assertEqual(b.vias[0]["drill_mm"], 0.3048)
        self.assertEqual(s["board_size_mm"], [25.4, 12.7])
        self.assertEqual(b.nets, {"VCC", "GND"})

    def test_designators_side_and_pad_nets(self):
        _, b = self.board()
        refs = {c["ref"]: c for c in b.components}
        self.assertEqual(refs["U1"]["side"], "bottom")
        self.assertEqual(refs["R1"]["x_mm"], 2.54)
        self.assertEqual({(p["ref"], p["pad"], p["net"]) for p in b.pad_nets},
                         {("R1", "1", "VCC"), ("R1", "2", None)})

    def test_deleted_component_is_dropped(self):
        _, b = self.board(extra_lines=[rec("COMPONENT", "c2", None)])
        self.assertEqual([c["ref"] for c in b.components], ["R1"])

    def test_missing_outline_warns(self):
        _, b = self.board(extra_lines=[rec("POLY", "o1", None)])
        self.assertIsNone(b.outline_bbox_mm)
        self.assertIn("未找到板框", b.warnings)

    def test_undeclared_manifest_still_lists_files(self):
        ref, _ = self.board(declared=False)
        self.assertEqual(ref.title, "Board")

    def test_not_a_manifest(self):
        pf = self.root / "x.eprj3"
        pf.write_bytes(b"SQLite format 3\x00")
        with self.assertRaises(ProjectError):
            list_pcbs(pf)


class PathPoints(unittest.TestCase):
    def test_line_and_arc(self):
        self.assertEqual(path_points([0, 0, "L", 10, 0, "ARC", 90, 10, 10]), [(0, 0), (10, 0), (10, 10)])

    def test_unknown_segment_stops(self):
        self.assertEqual(path_points([0, 0, "WEIRD", 1, 2, 3]), [(0, 0)])

    def test_nested_contours(self):
        self.assertEqual(len(path_points([[0, 0, "L", 1, 1], [5, 5, "L", 6, 6]])), 4)


if __name__ == "__main__":
    unittest.main()
