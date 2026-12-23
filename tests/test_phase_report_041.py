"""The phase report with the 0.41.0 fields, and with a result that has none
of them (analysed by 0.40.3 or earlier)."""
import copy
import re
import unittest

import test_phase_runs_041 as runs041
from motioncal.phase import report

META = {"run_id": "20270102-100000", "created": 1798884000.0,
        "version": "0.41.0", "warnings": [], "errors": []}
NEW_POINT_KEYS = ("strokes", "remeasured", "first_residual", "scatter_um",
                  "fit_scatter_um", "admitted_by", "need", "need_um",
                  "tried_um", "second_unread", "old_gates", "own_vec_um",
                  "own_after_um", "table_c")


def made(case_class, method, call, **kw):
    t = case_class(method)
    t.setUp()
    try:
        return getattr(t, call)(**kw)[0]
    finally:
        t.tearDown()


def as_0403_calibration(res):
    old = copy.deepcopy(res)
    for k in ("remeasured", "extra_passes", "by_scatter", "kept_neighbours"):
        old.pop(k)
    for d in old["points"]:
        for p in old["points"][d]:
            for row in p["harmonics"].values():
                for k in NEW_POINT_KEYS:
                    row.pop(k, None)
    for i in old["intervals"]:
        i.pop("expected_um", None)
        i.pop("why", None)
    old["profile"]["meta"].pop("built_by", None)
    return old


def as_0403_verification(res):
    old = copy.deepcopy(res)
    for k in ("per_h_dir", "findings", "advice", "built_by"):
        old.pop(k)
    for s in [old["harm"], old["broad"]] + list(old["per_h"].values()):
        for k in ("total_ci", "total_se", "total_repeats", "off_mean", "on_mean"):
            s.pop(k, None)
    return old


def clean(html):
    text = re.sub(r"<style>.*?</style>", "", html, flags=re.S)
    text = re.sub(r"<svg.*?</svg>", "", text, flags=re.S)
    return re.sub(r"<[^>]+>", " ", text)


class CalibrationReport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = made(runs041.Calibration,
                       "test_the_speed_is_measured_once_more_and_the_point_kept",
                       "calibrate")

    def test_points_measured_twice_are_listed(self):
        html = report.render(META, "calibration", {"stepper_x": self.res})
        text = clean(html)
        self.assertIn("Points measured twice", text)
        self.assertIn("(4 extra passes in this run)", text)
        self.assertIn("MotionCal's own limit", text)
        self.assertRegex(text, r"20\.0\s+forward \(\+\)\s+H4\s+1\.\d\d\s+0\.\d\d"
                         r"\s+0\.\d\d\s+corrected")
        self.assertIn("(measured twice)", text)
        for bad in ("None", "nan", "undefined"):
            self.assertNotIn(bad, text)

    def test_a_point_left_uncorrected_says_why(self):
        res = copy.deepcopy(self.res)
        res["remeasured"][0]["status"] = "inconsistent probes"
        text = clean(report.render(META, "calibration", {"stepper_x": res}))
        self.assertIn("left uncorrected (inconsistent probes)", text)

    def test_the_interval_table_names_what_could_be_left(self):
        res = copy.deepcopy(self.res)
        res["intervals"] = [{"h": 2, "dir": "pos", "from": 12.9, "to": 16.7,
                             "turn_deg": 2.9, "size_ratio": 1.3,
                             "expected_um": 1.63, "why": ["expected error"],
                             "suggest": 14.7}]
        text = clean(report.render(META, "calibration", {"stepper_x": res}))
        self.assertIn("Could leave µm", text)
        self.assertRegex(text, r"12\.9-16\.7\s+3°\s+×1\.3\s+1\.63\s+14\.7")
        # as 0.40.3 stored such a row: the old columns only
        del res["intervals"][0]["expected_um"], res["intervals"][0]["why"]
        text = clean(report.render(META, "calibration", {"stepper_x": res}))
        self.assertNotIn("Could leave", text)
        self.assertRegex(text, r"12\.9-16\.7\s+3°\s+×1\.3\s+14\.7")

    def test_a_result_from_0403_renders_as_before(self):
        old = as_0403_calibration(self.res)
        text = clean(report.render(META, "calibration", {"stepper_x": old}))
        self.assertNotIn("measured twice", text)
        self.assertNotIn("scatter rule", text)
        self.assertNotIn("with the correction, needed", text)
        self.assertIn("Every point", text)
        for bad in ("None", "nan", "undefined"):
            self.assertNotIn(bad, text)


class VerificationReport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = made(runs041.Verification,
                       "test_the_result_carries_the_new_fields", "verify")

    def test_range_and_findings(self):
        text = clean(report.render(META, "verification", {"stepper_x": self.res}))
        self.assertRegex(text, r"Motor harmonics:\s+[+-]\d+ %\s+\(area under the "
                         r"curve on a log speed axis; 95 % interval "
                         r"[+-]\d+\.\.[+-]\d+ %, from the scatter between the 3 "
                         r"repeats\)")
        self.assertIn("A harmonic is larger with the correction on", text)
        self.assertIn(self.res["findings"][0]["text"], text)
        self.assertIn(self.res["advice"], text)
        self.assertIn("Not reduced", text)
        self.assertIn(self.res["findings"][1]["text"], text)
        self.assertIn("MotionCal's own limit", text)
        for bad in ("None", "nan", "undefined"):
            self.assertNotIn(bad, text)

    def test_a_good_result_has_no_such_section(self):
        res = copy.deepcopy(self.res)
        res["findings"], res["advice"] = [], ""
        text = clean(report.render(META, "verification", {"stepper_x": res}))
        self.assertNotIn("larger with the correction on", text)
        self.assertNotIn("Not reduced", text)
        self.assertIn("95 % interval", text)

    def test_a_result_from_0403_renders_as_before(self):
        old = as_0403_verification(self.res)
        text = clean(report.render(META, "verification", {"stepper_x": old}))
        self.assertRegex(text, r"Motor harmonics:\s+[+-]\d+ %\s+\(area under the "
                         r"curve on a log speed axis\)\.")
        self.assertNotIn("95 % interval", text)
        self.assertNotIn("larger with the correction on", text)
        for bad in ("None", "nan", "undefined"):
            self.assertNotIn(bad, text)


if __name__ == "__main__":
    unittest.main()
