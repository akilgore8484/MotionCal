# MotionCal - MAX_SPEED continues the calibration speed list (0.40.0)
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from motioncal.phase import calibrate as cal          # noqa: E402
from motioncal.phase import runner as runner_mod      # noqa: E402
from motioncal.phase import verify as ver             # noqa: E402


class FakeCmd:
    def __init__(self, **kw):
        self.kw = kw

    def get(self, name, default=None):
        return self.kw.get(name, default)

    def get_float(self, name, default=None, above=None):
        v = self.kw.get(name)
        return default if v is None else float(v)


class FakeML:
    survey_cruise_s = 0.6

    def __init__(self, vmax):
        self.vmax = vmax

    def _cfg_limits(self):
        return self.vmax, 10000.


def planner(vmax=400.):
    cls = [c for c in vars(runner_mod).values()
           if isinstance(c, type) and hasattr(c, "_plan_speeds")][0]
    r = object.__new__(cls)
    r.ml = FakeML(vmax)
    return r


def geo(period, half, un=0.7071):
    return {"un": un, "half": half, "period": period}


class ExtendSpeeds(unittest.TestCase):
    def test_no_change_at_or_below_the_top(self):
        base = cal.default_speeds(0.4)
        self.assertEqual(cal.extend_speeds(base, 140.), base)
        self.assertEqual(cal.extend_speeds(base, 100.), base)

    def test_continues_on_the_same_spacing_and_ends_at_the_top(self):
        base = cal.default_speeds(0.4)
        out = cal.extend_speeds(base, 300.)
        self.assertEqual(out[:len(base)], base)
        self.assertGreater(len(out), len(base))
        self.assertLessEqual(out[-1], 300.0001)
        self.assertGreaterEqual(out[-1], 300. / 1.09)
        ratios = [b / a for a, b in zip(out[len(base) - 1:], out[len(base):])]
        r0 = base[-1] / base[-2]
        for r in ratios[:-1]:
            self.assertAlmostEqual(r, r0, delta=0.01)
        self.assertEqual(out, sorted(set(out)))


class PlanSpeeds(unittest.TestCase):
    def test_default_is_the_standard_list_without_a_note(self):
        r = planner()
        ok, skipped, note = r._plan_speeds(FakeCmd(), geo(0.4, 190.),
                                           cal.default_speeds(0.4), 4000.)
        self.assertEqual(ok, cal.default_speeds(0.4))
        self.assertIsNone(note)

    def test_max_speed_above_the_list_adds_speeds(self):
        # Voron 2.4 size: 300 mm bed, 0.9 degree motors
        r = planner()
        ok, skipped, note = r._plan_speeds(FakeCmd(MAX_SPEED=150),
                                           geo(0.4, 190.),
                                           cal.default_speeds(0.4), 4000.)
        self.assertGreater(ok[-1], 190.)            # 150 / 0.7071 = 212
        self.assertLessEqual(ok[-1] * 0.7071, 150.001)
        self.assertIn("speeds added", note)

    def test_small_bed_says_why_it_stopped(self):
        # Voron 0.2 size: MAX_SPEED=300 was silently ignored before 0.40.0
        r = planner()
        ok, skipped, note = r._plan_speeds(FakeCmd(MAX_SPEED=300),
                                           geo(0.4, 70.),
                                           cal.default_speeds(0.4), 4000.)
        self.assertTrue(skipped)
        self.assertTrue(all("travel" in why for _v, why in skipped))
        self.assertIsNotNone(note)
        self.assertTrue("skipped" in note)
        self.assertLess(ok[-1], 300. / 0.7071)

    def test_max_speed_below_the_list_still_shortens_it(self):
        r = planner()
        ok, skipped, note = r._plan_speeds(FakeCmd(MAX_SPEED=50),
                                           geo(0.4, 190.),
                                           cal.default_speeds(0.4), 4000.)
        self.assertLessEqual(ok[-1] * 0.7071, 50.001)
        self.assertIsNone(note)

    def test_max_velocity_is_the_ceiling(self):
        r = planner(vmax=200.)
        ok, skipped, note = r._plan_speeds(FakeCmd(MAX_SPEED=900),
                                           geo(0.8, 400.),
                                           cal.default_speeds(0.8), 4000.)
        self.assertLessEqual(ok[-1] * 0.7071, 200.001)
        self.assertIn("max_velocity", note or "")

    def test_explicit_speeds_are_left_alone(self):
        r = planner()
        ok, skipped, note = r._plan_speeds(
            FakeCmd(SPEEDS="20,40,60", MAX_SPEED=300), geo(0.4, 190.),
            cal.default_speeds(0.4), 4000.)
        self.assertEqual(ok, [20., 40., 60.])
        self.assertIsNone(note)

    def test_verification_follows_the_table(self):
        r = planner()
        ok, skipped, note = r._plan_speeds(FakeCmd(), geo(0.4, 190.),
                                           ver.default_speeds(0.4), 4000.,
                                           extend_to=210.)
        self.assertGreaterEqual(ok[-1], 210. / 1.09)
        self.assertLessEqual(ok[-1], 210.001)


if __name__ == "__main__":
    unittest.main()


# -- 0.40.0: the stealthChop note is for the motors MotionCal corrects --------
class StealthChopNote(unittest.TestCase):
    CFG = """
[printer]
kinematics: corexy
max_velocity: 400
max_accel: 10000
[stepper_x]
rotation_distance: 40
microsteps: 16
position_max: 300
[stepper_y]
rotation_distance: 40
microsteps: 16
position_max: 300
[stepper_z]
rotation_distance: 40
gear_ratio: 80:16
microsteps: 16
position_max: 260
[stepper_z1]
rotation_distance: 40
gear_ratio: 80:16
microsteps: 16
[tmc5160 stepper_x]
run_current: 0.9
[tmc5160 stepper_y]
run_current: 0.9
stealthchop_threshold: %s
[tmc2209 stepper_z]
run_current: 0.8
stealthchop_threshold: 999999
[tmc2209 stepper_z1]
run_current: 0.8
stealthchop_threshold: 999999
"""

    def _warnings(self, y_threshold):
        import tempfile
        from motioncal import discovery
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "printer.cfg")
            with open(p, "w") as f:
                f.write(self.CFG % y_threshold)
            cfg, _ = discovery.load_config(p)
            return discovery.discover(cfg)["warnings"]

    def test_z_motors_in_stealthchop_are_not_reported(self):
        w = self._warnings("0")
        self.assertFalse([x for x in w if "stealthChop" in x], w)

    def test_an_xy_motor_in_stealthchop_still_is(self):
        w = [x for x in self._warnings("999999") if "stealthChop" in x]
        self.assertEqual(len(w), 1, w)
        self.assertTrue(w[0].startswith("stepper_y"))
