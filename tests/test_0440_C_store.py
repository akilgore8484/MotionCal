"""0.44.0: run storage and reports (J.md 8, 11 and also-noticed; the run
list after a delete)."""
import json
import os
import shutil
import tempfile
import unittest

from motioncal import report, rundata, runs


class Store(unittest.TestCase):
    def setUp(self):
        self.data = tempfile.mkdtemp(prefix="mc0440c-st-")
        self.store = rundata.RunStore(self.data)
        os.makedirs(self.store.root)

    def tearDown(self):
        shutil.rmtree(self.data, ignore_errors=True)

    def run_(self, rid, meta, results=None):
        d = os.path.join(self.store.root, rid)
        os.makedirs(d)
        with open(os.path.join(d, "meta.json"), "w") as f:
            json.dump(meta, f)
        if results is not None:
            with open(os.path.join(d, "results.json"), "w") as f:
                json.dump(results, f)
        return d

    def test_run_id_with_a_newline_is_refused(self):
        for mod in (rundata, runs):
            self.assertTrue(mod.is_run_id("20261218-082343"))
            self.assertTrue(mod.is_run_id("20261218-082343-2"))
            self.assertFalse(mod.is_run_id("20261218-082343\n"))

    def test_odd_json_is_no_500(self):
        self.run_("20270201-000001", [])
        self.run_("20270201-000002", {"created": 1.}, results=[1, 2])
        self.assertIsNone(self.store.read("20270201-000001"))
        out = self.store.read("20270201-000002")
        self.assertNotIn("results", out)
        self.assertIn("results_error", out)
        ids = [r["id"] for r in self.store.list()["runs"]]
        self.assertEqual(ids, ["20270201-000002"])

    def test_a_deleted_run_is_gone_at_the_next_refresh(self):
        d = self.run_("20270201-000003", {"created": 1.}, {"summary": []})
        self.run_("20270201-000004", {"created": 2.}, {"summary": []})
        self.assertEqual(len(self.store.list()["runs"]), 2)
        shutil.rmtree(d)                      # what MOTIONCAL_DELETE_RUN does
        ids = [r["id"] for r in self.store.list()["runs"]]
        self.assertEqual(ids, ["20270201-000004"])
        self.assertIsNone(self.store.read("20270201-000003"))

    def test_write_text_is_whole_or_not_at_all(self):
        p = os.path.join(self.data, "r.html")
        runs.write_text(p, "old")
        with self.assertRaises(TypeError):
            runs.write_text(p, None)
        with open(p) as f:
            self.assertEqual(f.read(), "old")
        self.assertFalse(os.path.exists(p + ".tmp"))


class Escaping(unittest.TestCase):
    def test_values_from_files_are_escaped(self):
        bad = "<img src=x onerror=alert(1)>"
        meta = {"run_id": "20270201-000001", "discovery": {
            "steppers": {"stepper_x": {"driver": {"type": "tmc2209",
                                                  "stealthchop_threshold": bad}}}}}
        html = report.render(meta, {"run_id": "20270201-000001", "shaper": {
            "tests": [{"axis": bad, "chip": "adxl345", "error": "x"}]}})
        self.assertNotIn(bad, html)
        self.assertNotIn("<img", html)


if __name__ == "__main__":
    unittest.main()


class OfflineTool(unittest.TestCase):
    def test_the_zips_own_folder(self):
        import sys
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "tools"))
        import motioncal_report as m
        self.assertEqual(m.run_folder("/d", ["20261223-1/meta.json",
                                             "20261223-1/raw/x.npz"]),
                         "/d/20261223-1")
        self.assertEqual(m.run_folder("/d", ["meta.json", "raw/x.npz"]), "/d")
        self.assertIsNone(m.run_folder("/d", ["notes.txt"]))


class LimitsLine(unittest.TestCase):
    def test_headline_and_a_speed_that_failed_at_the_start(self):
        exp = {"limits": {"headline": "Lost steps at 300 mm/s already at the "
                                      "lowest acceleration tried (1500 mm/s\u00b2).",
                          "speeds": [{"speed": 300., "passed": None,
                                      "failed": 1500, "failed_at_start": True},
                                     {"speed": 200., "passed": 6000, "failed": 8000}]}}
        lines = runs.experimental_lines(exp)
        self.assertEqual(lines[0], "Limits: Lost steps at 300 mm/s already at "
                         "the lowest acceleration tried (1500 mm/s^2)")
        self.assertNotIn("(none passed)", " ".join(lines))
        self.assertIn("Limits at 200 mm/s: no lost steps up to 6000 mm/s^2, "
                      "lost at 8000", lines)

    def test_an_old_run_as_before(self):
        lines = runs.experimental_lines({"limits": {"speeds": [
            {"speed": 200., "passed": 6000, "failed": None}]}})
        self.assertEqual(lines, ["Limits at 200 mm/s: no lost steps up to 6000 mm/s^2"])
