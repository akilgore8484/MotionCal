"""MotionCal 0.5: Wobblescope-standard analyses."""
import math
import os
import sys
import unittest

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
KLIPPER = os.environ.get("KLIPPER", "/home/claude/ref/klipper")

from motioncal.analysis import axesmap, belts, shaper_fit, vibrations  # noqa


def lorentz(f, f0, z, a=1.):
    return a / ((1 - (f / f0) ** 2) ** 2 + (2 * z * f / f0) ** 2)


class Damping(unittest.TestCase):
    def test_half_height_width(self):
        f = np.arange(0, 200, 0.1)
        for z in (0.03, 0.06, 0.1):
            p = lorentz(f, 50., z)
            self.assertAlmostEqual(shaper_fit.damping_ratio(f, p, 50.), z,
                                   delta=0.1 * z)

    def test_stops_at_rising_flank(self):
        f = np.arange(0, 200, 0.1)
        p = lorentz(f, 50., 0.08) + 0.9 * lorentz(f, 58., 0.08)
        z = shaper_fit.damping_ratio(f, p, f[np.argmax(p)])
        self.assertIsNotNone(z)
        self.assertLess(z, 0.2)

    def test_peak_thresholds(self):
        f = np.arange(0, 200, 0.2)
        p = lorentz(f, 50., .05) + 0.08 * lorentz(f, 120., .05) \
            + 0.02 * lorentz(f, 160., .05)
        pk = shaper_fit.find_peaks(f, p, 5, 200)
        fr = [round(x["freq"]) for x in pk]
        self.assertIn(50, fr)
        self.assertIn(120, fr)
        self.assertNotIn(160, fr)
        self.assertFalse([x for x in pk if round(x["freq"]) == 120][0]
                         ["significant"])


@unittest.skipUnless(os.path.exists(os.path.join(KLIPPER, "klippy", "extras",
                                                 "shaper_calibrate.py")),
                     "Klipper not available")
class KlipperParity(unittest.TestCase):
    def test_same_as_klipper_with_its_own_settings(self):
        k = shaper_fit.KlipperFit(KLIPPER)
        fs = 3200.
        t = np.arange(0, 40, 1 / fs)
        rng = np.random.default_rng(1)
        # chirp through a 45 Hz resonance, crude but deterministic
        f_inst = 5 + 130 * t / t[-1]
        drive = np.sin(2 * math.pi * np.cumsum(f_inst) / fs) * 60 * f_inst
        H = 1 / (1 - (f_inst / 45.) ** 2 + 2j * .06 * f_inst / 45.)
        x = drive * np.abs(H) + rng.normal(0, 40, len(t))
        xyz = np.column_stack([x, rng.normal(0, 40, len(t)),
                               rng.normal(0, 40, len(t))])
        cd = k.psd(t, xyz)
        r = shaper_fit.fit(k, cd, sweep_max=135., damping=0.1)
        cd2 = k.psd(t, xyz)
        cd2.normalize_to_frequencies()
        best, _ = k.cal.find_best_shaper(cd2, damping_ratio=0.1, scv=5.,
                                         max_freq=1.5 * 135.)
        self.assertEqual(r["recommended"]["shaper"], best.name)
        self.assertAlmostEqual(r["recommended"]["freq"], best.freq, places=3)

    def test_invalid_damping_excluded(self):
        k = shaper_fit.KlipperFit(KLIPPER)
        f = np.arange(0, 400, 0.5)
        fs = 3200.
        t = np.arange(0, 30, 1 / fs)
        rng = np.random.default_rng(2)
        xyz = rng.normal(0, 40, (len(t), 3))
        xyz[:, 0] += 3000 * np.sin(2 * math.pi * 60 * t)
        cd = k.psd(t, xyz)
        r = shaper_fit.fit(k, cd, sweep_max=135., damping=0.35)
        names = [e["shaper"] for e in r["excluded"]]
        self.assertIn("3hump_ei", names)
        self.assertIn("2hump_ei", names)
        del f


class Belts(unittest.TestCase):
    def test_identical(self):
        f = np.arange(5, 135, 0.5)
        p = lorentz(f, 60, .05) + .3 * lorentz(f, 100, .05)
        r = belts.compare(f, p, p, 5, 135)
        self.assertGreater(r["similarity"], 0.999)
        self.assertEqual(r["verdict"], "Excellent")
        self.assertFalse(r["imbalance"])
        self.assertEqual(r["level"]["figure"], 1.0)

    def test_level_difference_scales_health(self):
        f = np.arange(5, 135, 0.5)
        p = lorentz(f, 60, .05) + .05
        r = belts.compare(f, 2. * p, p, 5, 135)        # A twice B everywhere
        self.assertGreater(r["similarity"], 0.999)     # shape alone sees nothing
        self.assertEqual(r["imbalance"][0]["stronger"], "A")
        self.assertAlmostEqual(r["level"]["figure"], .5, delta=.02)
        self.assertAlmostEqual(r["health"], 100 * .5 / .8, delta=2.)
        self.assertEqual(r["verdict"], "Good")
        self.assertGreater(r["without_level"]["health"], 99.)   # 0.41.0
        r = belts.compare(f, 1.2 * p, p, 5, 135)       # within 25 %: matched
        self.assertFalse(r["imbalance"])
        self.assertEqual(r["verdict"], "Excellent")

    def test_weak_windows_do_not_count(self):
        f = np.arange(5, 135, 0.5)
        p = lorentz(f, 60, .02)
        p[f > 100] = 1e-4 * np.median(p)               # nothing there: below the floor
        q = p.copy()
        q[f > 100] *= 3.
        r = belts.compare(f, p, q, 5, 135)
        self.assertFalse(r["imbalance"])
        # the floor is 5 % of the median window, so an ordinary tail does count
        p = lorentz(f, 60, .02)
        q = p.copy()
        q[f > 100] *= 3.
        self.assertTrue(belts.compare(f, p, q, 5, 135)["imbalance"])

    def test_pairing_and_dead_sensor(self):
        f = np.arange(5, 135, 0.5)
        a = lorentz(f, 50, .03) + lorentz(f, 90, .03)
        b = lorentz(f, 54, .03) + lorentz(f, 110, .03)
        r = belts.compare(f, a, b, 5, 135)
        self.assertEqual(len(r["pairs"]), 1)
        self.assertEqual(r["pairs"][0]["label"], "1")
        self.assertEqual(len(r["unpaired_a"]) + len(r["unpaired_b"]), 2)
        self.assertLess(r["health"], 60)               # two tall unpaired peaks
        dead = belts.compare(f, a, np.zeros_like(a), 5, 135)
        self.assertEqual(dead["verdict"], "Mechanical issue detected")
        self.assertEqual(dead["similarity"], 0.)

    def test_bands(self):
        self.assertEqual([belts.verdict_for(x) for x in (71, 70, 56, 46, 31, 16, 0)],
                         ["Excellent", "Good", "Good", "Acceptable",
                          "Potential issue", "Likely issue", "Issue detected"])



class Vibrations(unittest.TestCase):
    def test_ranges_wrap(self):
        ang = list(range(0, 360, 10))
        e = [1. if (a < 30 or a > 320) else 10. for a in ang]
        r = vibrations.ranges(ang, e, wrap=360.)
        self.assertEqual(len(r), 1)
        self.assertEqual((r[0]["from"], r[0]["to"]), (330., 20.))

    def test_single_step_not_a_range(self):
        r = vibrations.ranges([10, 20, 30, 40], [5, 1, 5, 5])
        self.assertEqual(r, [])

    def test_surface_from_motor_profiles(self):
        speeds = [20, 40, 60]
        meas = {45.: [1., 2., 3.], 135.: [1., 2., 3.]}
        ang, surf, kind = vibrations.surface("corexy", meas, speeds)
        self.assertEqual(kind[ang.index(45)], "measured")
        self.assertEqual(kind[ang.index(225)], "measured")
        self.assertEqual(kind[ang.index(0)], "computed")
        self.assertTrue(all(v >= 0 for row in surf for v in row))
        # along X both motors turn at v: e.g. 20 mm/s -> each motor 20 mm/s
        e45_20 = np.interp(20., [0, 20 * math.sqrt(2), 40 * math.sqrt(2),
                                 60 * math.sqrt(2)], [0, 1, 2, 3])
        self.assertAlmostEqual(surf[ang.index(0)][0], 2 * e45_20, places=6)

    def test_avoid_independent_of_step(self):
        for step in (5, 10):
            s = list(range(20, 301, step))
            e = [1 + 5 * math.exp(-((v - 150) / 12.) ** 2) for v in s]
            # 0.41.0: peaks are found on a measured direction's own curve,
            # from its passes (tests/test_vibrations.py has the rules)
            r = vibrations.speed_peaks(s, [[v, v] for v in e], 0.10)
            self.assertEqual([p["speed"] for p in r["peaks"]], [150.])


class AxesMap(unittest.TestCase):
    def _record(self, chip_of):
        """chip_of: printer axis -> (measured axis index, sign)."""
        fs = 3200.
        t = np.arange(0, 6, 1 / fs)
        rng = np.random.default_rng(3)
        xyz = rng.normal(0, 30, (len(t), 3))
        xyz[:, 2] += 9806.65
        moves = {}
        t0 = 0.6
        for ax in "xyz":
            dur = 0.4
            prof = np.where((t >= t0) & (t < t0 + dur / 2), 1500.,
                            np.where((t >= t0 + dur / 2) & (t < t0 + dur),
                                     -1500., 0.))
            i, sg = chip_of[ax]
            xyz[:, i] += sg * prof
            moves[ax] = (t0, t0 + dur, 300., 1)
            t0 += 1.8
        return t, xyz, moves

    def test_identity(self):
        t, xyz, mv = self._record({"x": (0, 1), "y": (1, 1), "z": (2, 1)})
        r = axesmap.analyze(t, xyz, mv, 1500.)
        self.assertEqual(r["result"], "ok")
        self.assertFalse(r["change_needed"])
        self.assertEqual(r["noise_verdict"], "Fine")

    def test_swapped(self):
        t, xyz, mv = self._record({"x": (1, -1), "y": (0, 1), "z": (2, 1)})
        r = axesmap.analyze(t, xyz, mv, 1500.)
        self.assertEqual(r["result"], "ok")
        self.assertEqual(r["found"]["x"], "-y")
        self.assertEqual(r["found"]["y"], "x")
        self.assertTrue(r["change_needed"])

    def test_ambiguous(self):
        t, xyz, mv = self._record({"x": (0, 1), "y": (0, -1), "z": (2, 1)})
        r = axesmap.analyze(t, xyz, mv, 1500.)
        self.assertEqual(r["result"], "unable to determine")
        self.assertIsNone(r["suggested"])

    def test_bed_z_from_gravity(self):
        t, xyz, mv = self._record({"x": (0, 1), "y": (1, 1), "z": (2, 0)})
        r = axesmap.analyze(t, xyz, mv, 1500.)
        self.assertEqual(r["result"], "ok")
        self.assertIn("z", r["computed"])
        self.assertEqual(r["found"]["z"], "z")

    def test_health(self):
        fs = 3200.
        t = np.arange(0, 3, 1 / fs)
        xyz = np.zeros((len(t), 3))
        xyz[:, 2] = 9806.65 * (1 + 0.03 * np.sin(2 * math.pi * 0.5 * t))
        h = axesmap.health(t, xyz, still=True)
        self.assertTrue(h["degraded"])
        xyz[:, 2] = 9806.65
        self.assertFalse(axesmap.health(t, xyz, still=True)["degraded"])


if __name__ == "__main__":
    unittest.main()


class ShaperOptions(unittest.TestCase):
    """options(): real choices built from every shaper Klipper tried."""
    class R:
        def __init__(self, name, freq, vibrs, smoothing, max_accel):
            self.name, self.freq, self.vibrs = name, freq, vibrs
            self.smoothing, self.max_accel, self.score = smoothing, max_accel, vibrs

    def curves(self):
        R = self.R
        return {"mzv": [R("mzv", 80., .10, .036, 20000.), R("mzv", 60., .06, .06, 11000.)],
                "ei": [R("ei", 81., .076, .055, 12000.), R("ei", 60., .05, .09, 7000.)],
                "3hump_ei": [R("3hump_ei", 54., .023, .308, 1400.),
                             R("3hump_ei", 93., .125, .108, 5800.)]}

    def test_choices(self):
        from motioncal.analysis import shaper_fit
        pick = {"shaper": "3hump_ei", "freq": 54.0}
        o = shaper_fit.options(self.curves(), pick, 12000.)
        # 0.40.2: MotionCal's recommended rows come first (here EI 60 Hz: MZV
        # leaves 6 %, EI 5 %); the firmware's own pick is still listed once
        # (here it is the "More robust" row)
        self.assertEqual(o[0]["group"], "recommended")
        self.assertEqual((o[0]["shaper"], o[0]["freq"]), ("ei", 60.0))
        fw = [x for x in o if any(a.startswith("Lowest vibration (")
                                  for a in [x["label"]] + x["also"])]
        self.assertEqual(len(fw), 1)
        self.assertFalse(fw[0]["meets"])                      # 1400 < 12000
        # the best fit that allows max_accel is listed once too; here it is
        # also the row "Reaches your max_accel" (the recommended type, EI)
        mine = [x for x in o if "Best that allows 12000 mm/s\u00b2 (your max_accel)"
                in [x["label"]] + x["also"]]
        self.assertEqual(len(mine), 1)
        self.assertEqual((mine[0]["shaper"], mine[0]["freq"]), ("ei", 81.0))
        self.assertEqual(mine[0]["role"], "max_accel")
        self.assertTrue(mine[0]["meets"])
        types = {x["shaper"] for x in o}
        self.assertEqual(types, {"mzv", "ei", "3hump_ei"})    # not one type three times
        slower = [x for x in o if x["group"] == "accel" and x["target"] < 12000.]
        v = [x["vibrations_pct"] for x in slower]
        self.assertTrue(all(a < 7.6 for a in v))              # each buys something
        self.assertEqual(len({x["id"] for x in o}), len(o))
