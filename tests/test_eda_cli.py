"""官方命令行适配器测试：用假传输层模拟 lceda-pro，不需要安装嘉立创 EDA。"""
import json
import tempfile
import unittest
from pathlib import Path

from preflight import eda_cli
from preflight.__main__ import crosscheck
from preflight.board import build_board
from preflight.project import choose_pcb, list_pcbs
from preflight.records import pcb_document
from tests.test_read_board import make_project, rec

LIVE_VALUE = {"components": ["c1", "c2"], "tracks": ["t1"], "vias": ["v1"], "pours": ["q1"],
              "nets": ["VCC", "GND"],
              "drc": [{"name": "Clearance", "list": [{"name": "Clearance", "list": [
                  {"errorType": "Clearance Error", "ruleName": "Safe", "explanation": {"str": "too close"},
                   "obj1": {"typeName": "Track"}, "obj2": {"typeName": "Pad"}}]}]}]}


def ok(value):
    return 0, json.dumps({"ok": True, "value": value}), ""


class FakeLceda:
    """记录每次调用；可配置 invoke 失败、会话属于用户等情形。"""

    def __init__(self, invoke_result=None, user_owned=False, mutate=None):
        self.calls = []
        self.opened = []
        self.invoke_result = invoke_result if invoke_result is not None else ok(LIVE_VALUE)
        self.user_owned = user_owned
        self.mutate = mutate

    def __call__(self, args, timeout):
        self.calls.append(args)
        cmd = args[0]
        if cmd == "open":
            self.opened.append(Path(args[args.index("--path") + 1]))
            return ok({"sessionId": "s-1", "headless": True})
        if cmd == "invoke":
            if self.mutate:
                self.mutate()
            if isinstance(self.invoke_result, Exception):
                raise self.invoke_result
            return self.invoke_result
        if args[:2] == ["session", "list"]:
            return ok([{"sessionId": "s-1", "origin": "user" if self.user_owned else "cli"},
                       {"sessionId": "u-9", "origin": "user"}])
        if args[:2] == ["session", "close"]:
            return ok({"status": "closed"})
        if cmd == "doctor":
            return ok({"connected": True})
        raise AssertionError(args)

    def closed(self):
        return [a for a in self.calls if a[:2] == ["session", "close"]]


class Adapter(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "proj"
        self.root.mkdir()
        self.pf = make_project(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def run_live(self, fake, **kw):
        return eda_cli.live_board(self.pf, "pcb0001", eda_cli.LcedaCli(fake), **kw)

    def test_opens_copy_never_original_and_closes(self):
        fake = FakeLceda()
        live = self.run_live(fake)
        self.assertEqual(len(fake.opened), 1)
        self.assertNotEqual(fake.opened[0].resolve(), self.pf.resolve())
        self.assertEqual(fake.opened[0].name, self.pf.name)
        self.assertEqual(fake.closed(), [["session", "close", "--session", "s-1", "--destroy"]])
        self.assertFalse(fake.opened[0].exists(), "临时副本应已清理")
        self.assertEqual(live.tracks, ["t1"])

    def test_drc_flattened(self):
        live = self.run_live(FakeLceda())
        self.assertEqual(live.drc, [{"category": "Clearance", "rule": "Safe", "type": "Clearance Error",
                                     "explanation": "too close", "objects": ["Track", "Pad"]}])

    def test_closes_session_even_when_invoke_fails(self):
        fake = FakeLceda(invoke_result=(0, json.dumps({"ok": False, "error": {"code": "E1", "message": "boom"}}), ""))
        with self.assertRaises(eda_cli.CliError) as cm:
            self.run_live(fake)
        self.assertEqual(cm.exception.code, "E1")
        self.assertEqual(len(fake.closed()), 1)

    def test_timeout_still_closes(self):
        import subprocess
        fake = FakeLceda(invoke_result=subprocess.TimeoutExpired("x", 1))
        with self.assertRaises(eda_cli.CliError) as cm:
            self.run_live(fake)
        self.assertEqual(cm.exception.code, "TIMEOUT")
        self.assertEqual(len(fake.closed()), 1)

    def test_refuses_to_close_user_session(self):
        fake = FakeLceda(user_owned=True)
        with self.assertRaises(eda_cli.CliError) as cm:
            self.run_live(fake)
        self.assertEqual(cm.exception.code, "REFUSE_USER_SESSION")
        self.assertEqual(fake.closed(), [])

    def test_detects_original_changed(self):
        target = self.root / "pcb" / "Board.epcb2"
        fake = FakeLceda(mutate=lambda: target.write_text(target.read_text(encoding="utf-8") + "\n", encoding="utf-8"))
        with self.assertRaises(eda_cli.CliError) as cm:
            self.run_live(fake)
        self.assertEqual(cm.exception.code, "ORIGINAL_CHANGED")

    def test_bad_output_and_missing_exe(self):
        with self.assertRaises(eda_cli.CliError):
            eda_cli.parse_envelope("not json")
        with self.assertRaises(eda_cli.CliError) as cm:
            eda_cli.find_exe(str(Path(self.tmp.name) / "nope.exe"))
        self.assertEqual(cm.exception.code, "EXE_NOT_FOUND")

    def test_rejects_work_dir_inside_original_project(self):
        # Astra P2-04：work_dir 指向原工程目录或其子目录时必须直接拒绝，绝不在原工程内创建临时目录
        sha0 = eda_cli.tree_sha256(self.root)
        for bad_wd in (self.root, self.root / "nested_tmp"):
            with self.assertRaises(eda_cli.CliError) as cm:
                self.run_live(FakeLceda(), work_dir=bad_wd)
            self.assertEqual(cm.exception.code, "INVALID_WORK_DIR")
        self.assertFalse((self.root / "nested_tmp").exists())
        self.assertEqual(eda_cli.tree_sha256(self.root), sha0)


class Crosscheck(unittest.TestCase):
    def test_micro_track_is_known_difference(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            micro = rec("LINE", "tm", {"netName": "VCC", "layerId": 1, "startX": 0, "startY": 0,
                                       "endX": 0.1, "endY": 0, "width": 10})
            ref = choose_pcb(list_pcbs(make_project(root, extra_lines=[micro])))
            board = build_board(pcb_document(ref.file))
            self.assertEqual(board.summary()["micro_tracks"], 1)
            live = eda_cli.LiveResult(components=["c1", "c2"], tracks=["t1"], vias=["v1"], pours=["q1"],
                                      nets=["VCC", "GND"])
            rep = crosscheck(board, live)
            self.assertTrue(rep["match"])
            self.assertEqual(rep["tracks"]["known_differences"], ["tm"])
            live.vias = []
            self.assertFalse(crosscheck(board, live)["match"])

    def test_case_colliding_net_is_known_difference(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            low_via = rec("VIA", "v2", {"netName": "vcc", "centerX": 100, "centerY": 100,
                                        "holeDiameter": 12, "viaDiameter": 24})
            ref = choose_pcb(list_pcbs(make_project(root, extra_lines=[low_via])))
            board = build_board(pcb_document(ref.file))
            live = eda_cli.LiveResult(components=["c1", "c2"], tracks=["t1"], vias=["v1", "v2"], pours=["q1"],
                                      nets=["VCC", "GND"])
            rep = crosscheck(board, live)
            self.assertTrue(rep["match"])
            self.assertEqual(rep["nets"]["known_differences"], ["vcc"])


if __name__ == "__main__":
    unittest.main()
