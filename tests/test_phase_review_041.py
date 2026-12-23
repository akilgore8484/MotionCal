"""Added by the 0.41.0 review of the phase part (development notes 0.41.0, review-phase).

1. The advice under "made worse" must not send the user to
   MOTIONCAL_PHASE ACTION=REBUILD for a table that command refuses (a table
   from before the project was renamed says "MotionLab calibration <run>",
   and calibrate.calibration_run_of knows only "MotionCal calibration").
2. What protects a printer from a wrong correction, written down as a test:
   whatever the identification strokes look like, a correction is kept only
   if a pass was run with exactly that correction and read below the
   uncorrected pass, and never above the limit for its harmonic. This held
   in 0.40.3 and must hold with the scatter rule and the second set.
"""
import cmath
import json
import math
import os
import unittest

import numpy as np

import test_phase_runs_041 as runs041
from motioncal.phase import calibrate as cal
from motioncal.phase import tables
from motioncal.phase import verify as ver

WORSE = [{"h": 1, "dir": "pos", "kind": "worse", "change": 0.5, "ci": None,
          "off_um": 1.0, "on_um": 1.5, "text": "1st harmonic, forward: ..."}]


class AdviceNamesRebuildOnlyWhereItWorks(unittest.TestCase):
    def test_the_sentence_alone(self):
        can = ver.findings_advice(WORSE, "0.21.2", "0.41.0")
        self.assertIn("ACTION=REBUILD", can)
        self.assertIn("built by MotionCal 0.21.2", can)
        cannot = ver.findings_advice(WORSE, "0.6.16", "0.41.0", rebuild=False)
        self.assertNotIn("REBUILD", cannot)
        self.assertIn("built by MotionCal 0.6.16", cannot)
        self.assertIn("calibrate again", cannot)
        # nothing worse: nothing said either way
        self.assertEqual(ver.findings_advice([], "0.6.16", "0.41.0",
                                             rebuild=False), "")


class AVerificationOfAnOldTable(runs041.Verification):
    """The stand-in printer of test_phase_runs_041 with a table from before
    the rename."""

    def setUp(self):
        runs041.Verification.setUp(self)
        self.table = tables.MotorProfile(
            "stepper_x", [1, 2], self.period,
            {d: {1: [[10., .01, 0.]], 2: [[10., .02, 0.]]} for d in tables.DIRS},
            source="MotionLab calibration 20261219-092330",
            meta={"chip": "adxl345"})
        self.m.profile = self.table
        os.makedirs(os.path.join(self.tmp, "runs", "20261219-092330"))
        with open(os.path.join(self.tmp, "runs", "20261219-092330",
                               "meta.json"), "w") as f:
            json.dump({"version": "0.6.16"}, f)

    def test_the_advice_does_not_name_a_command_that_would_refuse(self):
        # ACTION=REBUILD looks the run up with calibration_run_of: None here
        self.assertIsNone(cal.calibration_run_of(self.table))
        res, said = self.verify()
        self.assertEqual(res["built_by"], "0.6.16")
        self.assertTrue(any(f["kind"] == "worse" for f in res["findings"]))
        self.assertIn("built by MotionCal 0.6.16", res["advice"])
        self.assertNotIn("REBUILD", res["advice"])
        self.assertFalse([t for t in said if "REBUILD" in t])


# the stand-in's own tests are run where they are written, not once more here
for _name in dir(runs041.Verification):
    if _name.startswith("test_") and _name not in AVerificationOfAnOldTable.__dict__:
        setattr(AVerificationOfAnOldTable, _name, None)


class AKeptCorrectionWasMeasured(unittest.TestCase):
    """Random printers, most of them ones no correction should be taken
    from: strokes that scatter by more than the scatter figure says, a
    response that is not the linear one, one stroke far off."""

    def test_whatever_the_strokes_say(self):
        rng = np.random.default_rng(41)
        h, period = 2, 0.8
        kept = second = 0
        for trial in range(1500):
            f = float(rng.choice([60., 150., 400., 700.]))
            size = 10 ** rng.uniform(1.5, 4.5)
            d = size * cmath.exp(1j * rng.uniform(0, 6.28))
            G = size * 10 ** rng.uniform(-1.3, 0.7) / 0.01 * cmath.exp(
                1j * rng.uniform(0, 6.28))
            add = size * 10 ** rng.uniform(-2.5, -0.3)
            kind = trial % 4
            odd = int(rng.integers(0, 4))
            pt = cal.Point(f * period / h, "pos", [h], period)
            hist, n = [], 0
            while True:
                c = pt.next_correction()
                if c is None:
                    break
                x = c[h]
                a = d + G * x
                if kind == 1:
                    a = d + G * x.conjugate()
                elif kind == 2 and n == odd:
                    a += size * cmath.exp(1j * rng.uniform(0, 6.28))
                elif kind == 3:
                    a *= 1 + 0.4 * rng.standard_normal()
                a += add * complex(rng.standard_normal(), rng.standard_normal())
                near = add * rng.uniform(0.3, 3.0)
                pt.add(c, {h: (a, add * rng.uniform(0.3, 1.0),
                               cal.stroke_scatter(near, abs(a), f))})
                hist.append((x, a))
                n += 1
                self.assertLessEqual(n, 4 + 4 + 3)
            row = pt.summary()["harmonics"][str(h)]
            second += bool(pt.remeasured)
            if row["status"] != "accepted":
                self.assertNotIn("c", row)
                self.assertEqual(row.get("after_um", 0), row.get("before_um", 0))
                continue
            kept += 1
            c = cal.from_table(*row["c"])
            self.assertNotEqual(c, 0j)
            self.assertLessEqual(abs(c), cal.LIMIT_RAD[h] + 1e-12)
            with_it = [abs(a) for x, a in hist if x == c]
            without = [abs(a) for x, a in hist if x == 0j]
            self.assertTrue(with_it, "kept without a pass at that correction")
            self.assertLess(min(with_it), min(without))
        # the test means something only if all three things happened
        self.assertGreater(kept, 100)
        self.assertGreater(second, 20)
        self.assertGreater(1500 - kept, 300)


if __name__ == "__main__":
    unittest.main()
