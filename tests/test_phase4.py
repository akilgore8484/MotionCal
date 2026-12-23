"""MotionCal 0.4: phase calibration logic and verification statistics."""
import cmath
import math
import os
import random
import sys
import unittest

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from motioncal.phase import calibrate as cal  # noqa: E402
from motioncal.phase import tables  # noqa: E402
from motioncal.phase import verify as ver  # noqa: E402


def run_point(d, G, noise=0.5, seed=1, harmonics=(1, 2, 4)):
    """Drive a Point against a linear printer a = d + G c (+ noise)."""
    rng = random.Random(seed)
    p = cal.Point(100., "pos", harmonics, 0.8)
    while True:
        c = p.next_correction()
        if c is None:
            break
        meas = {h: (d[h] + G[h] * c[h] + complex(rng.gauss(0, noise),
                                                 rng.gauss(0, noise)), noise)
                for h in harmonics}
        p.add(c, meas)
    return p


class Calibration(unittest.TestCase):
    def test_converges_to_minus_d_over_G(self):
        d = {1: 300 * cmath.exp(1j * .3), 2: 200 * cmath.exp(-2j),
             4: 80 * cmath.exp(1j)}
        G = {1: 20000 * cmath.exp(1j * 2.), 2: 15000 * cmath.exp(-.5j),
             4: 9000 * cmath.exp(2.5j)}
        p = run_point(d, G)
        s = p.summary()
        for h in (1, 2, 4):
            r = s["harmonics"][str(h)]
            self.assertEqual(r["status"], "accepted", (h, r))
            c = cal.from_table(*r["c"])
            self.assertLess(abs(c - (-d[h] / G[h])), 0.15 * abs(d[h] / G[h]))
            self.assertLess(r["after_um"], 0.2 * r["before_um"])

    def test_below_noise_and_too_large(self):
        d = {1: 0.5, 2: 5000.}
        G = {1: 20000., 2: 20000.}
        p = run_point(d, G, harmonics=(1, 2))
        s = p.summary()["harmonics"]
        self.assertEqual(s["1"]["status"], "below noise")
        self.assertEqual(s["2"]["status"], "correction too large")

    def test_nonlinear_rejected(self):
        p = cal.Point(100., "pos", [1], 0.8)
        rng = random.Random(4)
        while True:
            c = p.next_correction()
            if c is None:
                break
            p.add(c, {1: (300 + complex(rng.uniform(-900, 900),
                                         rng.uniform(-900, 900)), 0.5)})
        self.assertIn(p.summary()["harmonics"]["1"]["status"],
                      ("inconsistent probes", "no improvement"))

    def test_table_conventions(self):
        c = 0.02 * cmath.exp(0.7j)
        re, im = cal.to_table(c)
        for th in np.linspace(0, 6.28, 13):
            self.assertAlmostEqual((c * cmath.exp(3j * th)).real,
                                   re * math.cos(3 * th) + im * math.sin(3 * th))

    def test_build_series_rules(self):
        def pt(v, status, c=(0.01, 0.)):
            row = {"status": status}
            if status == "accepted":
                row["c"] = list(c)
            return {"speed": v, "harmonics": {"1": row}}
        # weak below -> held; failed above -> taper to zero at next speed
        s = cal.build_series([pt(10, "below noise"), pt(20, "accepted"),
                              pt(40, "accepted"), pt(80, "no improvement")], 1)
        self.assertEqual([p[0] for p in s], [20, 40, 80])
        self.assertEqual(s[-1][1:], [0., 0.])
        # failed below -> ramp in from zero at that speed
        s = cal.build_series([pt(10, "inconsistent probes"),
                              pt(20, "accepted")], 1)
        self.assertEqual(s[0], [10, 0., 0.])

    def test_default_speeds(self):
        v = cal.default_speeds(0.8)
        self.assertEqual(len(v), 14)
        self.assertAlmostEqual(v[0], 10.0)
        self.assertAlmostEqual(v[-1], 280.0)

    def test_ramp_capped_at_lowest_calibrated_speed(self):
        series = {"pos": {1: [[20., .05, 0.], [100., .05, 0.]]}, "neg": {}}
        p = tables.MotorProfile("s", [1], 0.8, series, source="cal")
        self.assertLessEqual(p.ramp_speed(1e6), 20.)
        self.assertEqual(tables.MotorProfile(
            "s", [1], 0.8, series, meta={"ramp_speed": 3.}).ramp_speed(1e6), 3.)


class Verification(unittest.TestCase):
    def test_schedule_interleaves(self):
        sch = ver.schedule([10, 20, 30], 3, seed=2)
        self.assertEqual(len(sch), 18)
        for i in range(0, 18, 2):
            self.assertEqual(sch[i][:2], sch[i + 1][:2])
            self.assertEqual({sch[i][2], sch[i + 1][2]}, {"on", "off"})

    def test_summary(self):
        rows = []
        for v in (10, 50, 200):
            for k in range(3):
                for arm, x in (("off", 2.), ("on", 0.5 * (1 + .05 * k))):
                    rows.append({"speed": v, "repeat": k, "arm": arm,
                                 "dirs": {"pos": {"m": x}, "neg": {"m": x}}})
        s = ver.summarize(rows, "m")
        self.assertAlmostEqual(s["total"], 0.525 / 2. - 1., places=6)
        for sp in s["speeds"]:
            self.assertLess(sp["ci"][0], sp["change"])
            self.assertLess(sp["change"], sp["ci"][1])

    def test_broadband_amplitude(self):
        fs, f, amp_um = 3200., 80., 2.0
        t = np.arange(0, 1., 1 / fs)
        acc = amp_um / 1000. * (2 * math.pi * f) ** 2 * np.sin(2 * math.pi * f * t)
        rms = ver.broadband_um(t, acc, 20., 1000.)
        self.assertAlmostEqual(rms, amp_um / math.sqrt(2), delta=0.05)


if __name__ == "__main__":
    unittest.main()


class RealDataFixes(unittest.TestCase):
    """0.5.1: lessons from the first real calibration."""

    def test_large_h2_correction_accepted(self):
        # 70 mrad needed (above upstream's 60 mrad limit)
        G = {2: 30000 * cmath.exp(1j * .5)}
        d = {2: -G[2] * 0.070 * cmath.exp(1j * 1.6)}
        p = run_point(d, G, harmonics=(2,))
        r = p.summary()["harmonics"]["2"]
        self.assertEqual(r["status"], "accepted")
        self.assertAlmostEqual(r["c_mag_rad"], 0.070, delta=0.005)

    def test_zero_correction_never_kept(self):
        # every correction measures worse than leaving it alone
        p = cal.Point(100., "pos", [1], 0.8)
        while True:
            c = p.next_correction()
            if c is None:
                break
            a = 300. if c[1] == 0 else 900.
            p.add(c, {1: (complex(a, 0), 0.5)})
        s = p.summary()["harmonics"]["1"]
        self.assertNotEqual(s["status"], "accepted")
        self.assertNotIn("c", s)
