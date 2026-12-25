"""0.44.0 helper B: fixes from the independent check R1 (findings 2, 4-10;
1 and 11 are in test_homing.py / test_0440_B_homing.py)."""
import os
import shutil
import tempfile
import unittest

from motioncal import exp_tests as et
from motioncal.analysis import experimental as ex
from motioncal.phase import tables

import test_0440_B_exptests as T
import test_0440_B_phase as P


class CustomShaper(unittest.TestCase):
    def test_refused_before_anything_changes(self):
        ml = T.ML()
        ml.shaper.shapers[0].params.status = {"shaper_type": "custom"}   # no frequency
        gcmd = T.GCmd(AXIS="X", ROUNDS=1, STROKES=3)
        with self.assertRaises(et.ExpError) as cm:
            et.ringing(ml, gcmd, "/nonexistent", [150., 150., 20.], {"errors": []})
        self.assertIn("custom", str(cm.exception))
        self.assertEqual(ml.gcode.sent, [])


class Stop(unittest.TestCase):
    def test_stop_point_before_each_direction(self):
        class Stopped(Exception):
            pass

        class Stepper:
            def __init__(self, n):
                self.n = n

            def get_name(self):
                return self.n

            def get_mcu_position(self):
                return 0

            def get_step_dist(self):
                return 0.01

            def calc_position_from_coord(self, c):
                # 0.44.1: the limits test reads the kinematics' gradients
                return c[0] if self.n == "stepper_x" else c[1]

        class Kin:
            def get_steppers(self):
                return [Stepper("stepper_x"), Stepper("stepper_y")]
        ml = T.ML()
        ml.th.get_kinematics = lambda: Kin()
        ml.info = {"axes": {"x": {"min": 0., "max": 300.}, "y": {"min": 0., "max": 300.}}}
        calls = [0]

        def stop():
            calls[0] += 1
            if calls[0] == 3:           # the stage's own check, then 2 directions
                raise Stopped()
        ml._stop_point = stop
        ml.gcode.run_script_from_command = lambda s: None
        ml.web.progress = lambda *a: None
        meta = {"errors": []}
        with self.assertRaises(Stopped):
            et.limits(ml, T.GCmd(SPEEDS="100", STROKES=3), "/x", [150., 150., 20.], meta)
        self.assertEqual(len(meta["limits"]["stages"]), 0)


class Headline(unittest.TestCase):
    def test_stopped_early_offers_nothing(self):
        lim = {"speeds": [100, 300], "accels": [4000, 5000, 6000],
               "stages": [{"speed": 100, "accel": 4000, "lost": False}]}
        r = ex.limits({"limits": lim})
        self.assertIsNone(r["max_accel_ok"])
        self.assertIn("stopped early", r["headline"])
        lim["stages"] = [{"speed": v, "accel": a, "lost": False}
                         for v in (100, 300) for a in (4000, 5000, 6000)]
        self.assertEqual(ex.limits({"limits": lim})["max_accel_ok"], 6000)


class BedRate(unittest.TestCase):
    def test_config_wins(self):
        class M:
            settings = {"motioncal": {"hz_per_sec": "1.0"}}
            hz_per_sec = 1.0
        self.assertTrue(et._hz_configured(M()))
        M.settings = {}
        self.assertFalse(et._hz_configured(M()))
        M.hz_per_sec = 0.5
        self.assertTrue(et._hz_configured(M()))


class Phase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_second_clear_keeps_the_first(self):
        s = tables.ProfileStore(os.path.join(self.tmp, "phase"))
        s.save(P.profile(npts=3))
        s.move_aside("stepper_x")
        s.save(P.profile(npts=4))
        s.move_aside("stepper_x")
        names = sorted(os.listdir(s.root))
        kept = [n for n in names if n.startswith("phase-stepper_x.cleared")]
        self.assertEqual(len(kept), 2, names)

    def test_off_without_stepper_skips_motors_without_table(self):
        mx = P.Motor("stepper_x", P.profile())
        my = P.Motor("stepper_y", None)
        c = P.control(self.tmp, {"stepper_x": mx, "stepper_y": my})
        c.cmd_PHASE(P.GCmd(ACTION="OFF"))
        self.assertTrue(c.store.is_off("stepper_x"))
        self.assertFalse(c.store.is_off("stepper_y"))

    def test_marker_that_cannot_be_removed_is_said(self):
        m = P.Motor("stepper_x", P.profile())
        c = P.control(self.tmp, {"stepper_x": m})

        def fail(name):
            raise OSError("read-only file system")
        c.store.clear_off = fail
        g = P.GCmd()
        c.released("stepper_x", g)
        self.assertTrue(any("stays off" in s for s in g.said))


class PlainLines(unittest.TestCase):
    def test_old_entry_stays_confirmed(self):
        from test_tower_print import kinfo
        from motioncal import tower_print as tp
        k = kinfo(start_macro=None, end_macro=None)
        st = {"start": {"macro": "", "hash": "", "lines": ["G28", "M109 S{nozzle}"]},
              "end": {"macro": "", "hash": "", "lines": ["G1 Z10 F600"]}}
        out = tp.setup_info(k, st)
        self.assertTrue(out["start"]["confirmed"])
        self.assertTrue(out["end"]["confirmed"])
        self.assertEqual(out["end"]["lines"], ["G1 Z10 F600"])


if __name__ == "__main__":
    unittest.main()
