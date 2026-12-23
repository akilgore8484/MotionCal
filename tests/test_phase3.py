"""MotionCal 0.3: phase-correction helper, profiles and ramp."""
import json
import math
import os
import random
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
KLIPPY = os.environ.get("KLIPPY", "/home/claude/ref/klipper/klippy")
sys.path.insert(0, KLIPPY)

from motioncal.phase import tables  # noqa: E402

try:
    import chelper  # noqa: F401
    from motioncal.phase import native
    HAVE_KLIPPER = True
except Exception:
    HAVE_KLIPPER = False


def ref_shift(prof, x, v, origin, turn0, v1):
    av = abs(v)
    if av <= 0.05:
        return 0.
    g = min((av - 0.05) / (v1 - 0.05), 1.) ** 2
    lo, hi = prof.gain[2], prof.gain[3]
    if hi > lo:
        if av >= hi:
            return 0.
        u = min(max((av - lo) / (hi - lo), 0.), 1.)
        g *= 1. - u * u * (3 - 2 * u)
    u = (x - origin) / prof.period_mm + turn0
    th = 2 * math.pi * (u - math.floor(u))
    d = "pos" if v > 0 else "neg"
    s = 0.
    for h in prof.harmonics:
        re, im = prof.value(d, h, av)
        s += re * math.cos(h * th) + im * math.sin(h * th)
    return g * s * prof.period_mm / (2 * math.pi)


def random_profile(seed=1):
    random.seed(seed)
    harm = [1, 2, 4, 8]
    series = {d: {} for d in tables.DIRS}
    for d in tables.DIRS:
        for h in harm:
            vs = sorted(random.sample(range(10, 300), 6))
            series[d][h] = [[float(v), random.uniform(-.03, .03),
                             random.uniform(-.03, .03)] for v in vs]
    return tables.MotorProfile("stepper_x", harm, 0.8, series)


class Profiles(unittest.TestCase):
    def test_roundtrip_and_store(self):
        p = random_profile()
        q = tables.MotorProfile.from_dict(json.loads(json.dumps(p.to_dict())))
        self.assertEqual(p.to_dict(), q.to_dict())
        with tempfile.TemporaryDirectory() as tmp:
            st = tables.ProfileStore(tmp)
            st.save(p)
            p2 = random_profile(2)
            st.save(p2)
            self.assertEqual(st.load("stepper_x").to_dict(), p2.to_dict())
            self.assertEqual(st.load("stepper_x", prev=True).to_dict(),
                             p.to_dict())
            self.assertTrue(st.restore_previous("stepper_x"))
            self.assertEqual(st.load("stepper_x").to_dict(), p.to_dict())

    def test_rejects_bad_tables(self):
        with self.assertRaises(tables.ProfileError):
            tables.MotorProfile("s", [1], 0.8, {"pos": {1: [[20, 0, 0],
                                                            [10, 0, 0]]}})
        with self.assertRaises(tables.ProfileError):
            tables.MotorProfile("s", [1], 0.8, {"pos": {2: [[20, 0, 0]]}})

    def test_mag_phase_convention(self):
        re, im = tables.mag_pha_to_re_im(0.02, 0.7)
        th = 1.234
        self.assertAlmostEqual(re * math.cos(3 * th) + im * math.sin(3 * th),
                               0.02 * math.sin(3 * th + 0.7), places=15)

    def test_ramp_keeps_motion_monotonic(self):
        """Start from rest at the design acceleration: x + shift must never
        run backwards (worst phase of every harmonic)."""
        p = tables.MotorProfile.constant(
            "s", 0.8, {("both", 1): (.04, .3), ("both", 2): (.03, 1.),
                       ("both", 4): (.02, -2.)})
        accel = 14142.
        v1 = p.ramp_speed(accel)
        for start in [i * 0.8 / 64 for i in range(64)]:
            prev = None
            t = 0.
            while t < 0.004:
                v = accel * t
                x = start + 0.5 * accel * t * t
                y = x + ref_shift(p, x, v, 0., 0., v1)
                if prev is not None:
                    self.assertGreaterEqual(y, prev - 1e-12)
                prev = y
                t += 2e-7


@unittest.skipUnless(HAVE_KLIPPER, "Klipper chelper not available")
class NativeHelper(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.n = native.Native(cls.tmp)

    def push(self, prof, w, v1):
        n = self.n
        arr = n.ffi.new("int[]", prof.harmonics)
        self.assertEqual(n.lib.mc_phase_set_harmonics(w, len(prof.harmonics),
                                                      arr), 0)
        k = prof.period_mm / (2 * math.pi)
        for d, key in ((0, "neg"), (1, "pos")):
            for slot, h in enumerate(prof.harmonics):
                pts = prof.series(key, h)
                self.assertEqual(n.lib.mc_phase_set_series(
                    w, d, slot, len(pts),
                    n.ffi.new("double[]", [p[0] for p in pts]),
                    n.ffi.new("double[]", [p[1] * k for p in pts]),
                    n.ffi.new("double[]", [p[2] * k for p in pts])), 0)
        g = prof.gain
        n.lib.mc_phase_set_gain(w, g[0], v1, g[2], g[3])

    def test_matches_reference_formula(self):
        prof = random_profile(5)
        w = self.n.alloc()
        v1 = 12.5
        self.push(prof, w, v1)
        self.n.lib.mc_phase_set_reference(w, 3.21, 0.8, 0.37)
        random.seed(9)
        worst = 0.
        for _ in range(20000):
            x = random.uniform(-100, 500)
            v = random.choice((-1, 1)) * random.uniform(0, 420)
            worst = max(worst, abs(self.n.lib.mc_phase_eval(w, x, v)
                                   - ref_shift(prof, x, v, 3.21, 0.37, v1)))
        self.assertLess(worst, 1e-12)

    def test_zero_at_rest_and_limits(self):
        w = self.n.alloc()
        self.push(random_profile(), w, 5.)
        self.n.lib.mc_phase_set_reference(w, 0., 0.8, 0.)
        for v in (0., 0.05, -0.05):
            self.assertEqual(self.n.lib.mc_phase_eval(w, 1.234, v), 0.)
        bad = self.n.ffi.new("double[]", [5., 5.])
        z = self.n.ffi.new("double[]", [0., 0.])
        self.assertEqual(self.n.lib.mc_phase_set_series(w, 0, 0, 2, bad, z, z),
                         -1)
        self.assertEqual(self.n.lib.mc_phase_set_harmonics(
            w, 1, self.n.ffi.new("int[]", [17])), -1)
        self.assertEqual(self.n.lib.mc_phase_set_harmonics(
            w, 9, self.n.ffi.new("int[]", [1] * 9)), -1)


if __name__ == "__main__":
    unittest.main()
