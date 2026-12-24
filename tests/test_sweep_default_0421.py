"""0.42.1: the input shaper test shakes in Sweep mode by default, whatever
sweeping_period [resonance_tester] has, and the bed map leaves it room."""
import importlib.util
import os
import sys
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from motioncal import exp_tests, motion                   # noqa: E402

spec = importlib.util.spec_from_file_location(
    "mc_ext_sweep", os.path.join(ROOT, "klippy_extras", "motioncal.py"))
ext = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ext)


class Gcmd:
    error = RuntimeError

    def __init__(self, **p):
        self.p = p

    def get(self, name, default=None):
        return self.p.get(name, default)

    def get_float(self, name, default=None, **kw):
        return float(self.p.get(name, default))


def printer(shaper_mode="sweep", period=0.):
    ml = ext.MotionCal.__new__(ext.MotionCal)
    ml.accel_per_hz, ml.hz_per_sec, ml.fmin, ml.fmax = 75., 1., 5., 135.
    ml.sweeping_accel, ml.sweeping_period = 400., period
    ml.move_speed, ml.belt_repeats, ml.belt_mode = 50., 2, "sweep"
    ml.shaper_mode, ml.travel_speed = shaper_mode, 150.
    ml.info = {"axes": {a: {"min": 0., "max": 120.} for a in "xyz"}}
    ml._cfg_limits = lambda: (300., 5000.)
    ml._default_point = ml._belt_point = lambda: [60., 60., 20.]
    return ml


class SweepByDefault(unittest.TestCase):
    def test_even_with_sweeping_period_0(self):
        p = printer()._sweep_params(Gcmd())
        self.assertEqual((p["mode"], p["sweeping_accel"],
                          p["sweeping_period"]), ("sweep", 400., 1.2))
        self.assertEqual(printer().sweep_defaults()["mode"], "sweep")

    def test_the_printers_own_period_is_kept(self):
        p = printer(period=2.)._sweep_params(Gcmd())
        self.assertEqual(p["sweeping_period"], 2.)

    def test_pulse_on_request(self):
        for ml, g in ((printer(), Gcmd(MODE="PULSE")),
                      (printer("pulse"), Gcmd())):
            p = ml._sweep_params(g)
            self.assertEqual((p["mode"], p["sweeping_period"]), ("pulse", 0.))


class RoomForSweep(unittest.TestCase):
    """A default test point near the end of an axis is moved inward."""
    def at(self, center, axis="x", **given):
        ml, said = printer(), []
        ml._msg = lambda g, text: said.append(text)
        segs = motion.plan_profile(5., 135., 75., 1., 400., 1.2)
        out = ml._room_for_sweep(Gcmd(**given), segs, center, axis)
        return out, said, segs, ml

    def test_moved_and_said(self):
        for c, axis in (([10., 60., 20.], "x"), ([60., 115., 20.], "y")):
            out, said, segs, ml = self.at(c, axis)
            motion.check_profile(segs, out, ext.DIRS[axis], ml.info["axes"], 300.)
            self.assertEqual(len(said), 1)
            self.assertIn("too close to the end for Sweep", said[0])
            other = 1 - "xy".index(axis)
            self.assertEqual(out[other], c[other])

    def test_left_alone(self):
        self.assertEqual(self.at([60., 60., 20.])[:2], ([60., 60., 20.], []))
        self.assertEqual(self.at([10., 60., 20.], X="10")[:2],
                         ([10., 60., 20.], []))


class BedMapOnASmallBed(unittest.TestCase):
    def test_every_point_leaves_room_for_sweep(self):
        for size in (100., 120., 180., 350.):
            ax = {a: {"min": 0., "max": size} for a in "xy"}
            segs = motion.plan_profile(5., 135., 75., 1., 400., 1.2)
            for x, y in exp_tests.bed_points(
                    types.SimpleNamespace(info={"axes": ax}), 9):
                for d in ((1, 0), (0, 1)):
                    motion.check_profile(segs, (x, y, 20.), d, ax, 300.)

    def test_a_large_bed_is_as_before(self):
        ax = {a: {"min": 0., "max": 300.} for a in "xy"}
        pts = exp_tests.bed_points(types.SimpleNamespace(info={"axes": ax}), 5)
        self.assertEqual(pts[1], (45., 45.))


if __name__ == "__main__":
    unittest.main()
