"""0.44.1 (helper E, audit S2): sensorless homing tune, safety at the end.

D1: when no trial stopped at the end of travel on the stall signal (it never
    came, or it came at once every time), the closing G28 is not made: it
    would run into the frame for its whole length, or stop where it starts
    and take that place for the end. The tuned axis backs off only away
    from the end, the axes are marked not homed, and what to check is said.
    A motor current that could not be put back: no closing home either.
S3: MOTIONCAL_TUNE_HOMING is refused when it waited behind another test.
S4: Stop on a Cartesian printer marks the tuned axis not homed.
W1: "read back from the driver" is said as what it is.

This file may be distributed under the terms of the GNU GPLv3 license."""
import os
import sys
import time
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

from motioncal import exp_homing as hm, webapi        # noqa: E402
import test_homing as T                               # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.made = []

    def tearDown(self):
        for m in self.made:
            m.close()

    def ml(self, *a, **kw):
        m = T.ML(*a, **kw)
        self.made.append(m)
        return m


class NoStopAtTheEnd(Base):

    def check_no_home(self, ml, res, meta):
        self.assertEqual(ml.rehomes, [])
        self.assertEqual([s for s in ml.gcode.scripts if s.startswith("G28")], [])
        self.assertIs(res["rehomed"], False)
        self.assertTrue(res["no_stall_stop"])
        self.assertNotIn("x", ml.th.homed)
        self.assertNotIn("y", ml.th.homed)          # CoreXY: both
        self.assertEqual(ml.tmc.fields.vals["sgthrs"], 90)
        self.assertIn("did not home again", res["after"])
        self.assertIn("diag pin", res["after"])
        self.assertIn(res["after"], meta["warnings"])
        # after the last trial: only the tuned axis, only away from the end
        # (X homes to 120, its maximum)
        last = max(i for i, p in enumerate(ml.th.path) if p[0] == "trial")
        after = ml.th.path[last + 1:]
        self.assertTrue(all(p[0] == "move" for p in after), after)
        # where Klipper has X after the last trial (its last set_position),
        # and every move after it: never nearer the end (X max, 120)
        ev = ml.th.events
        i = max(n for n, e in enumerate(ev) if e[0] == "set_position")
        x = ev[i][1]
        for e in ev[i + 1:]:
            if e[0] == "move":
                self.assertLessEqual(e[1], x + 1e-9)
                x = e[1]
        self.assertEqual(ml.th.others_moved, 0)

    def test_a_signal_that_never_comes(self):
        ml = self.ml(T.voron02(), T.info(steps=400), model=(999, 999, 999))
        res, meta, g = T.run_tune(ml)
        self.assertIn("did not stop even at the most sensitive", res["error"])
        self.check_no_home(ml, res, meta)
        self.assertIn("never came", res["after"])
        self.assertIn("run into the frame", res["after"])
        self.assertIn("moved off the end", res["after"])

    def test_a_signal_that_comes_at_once_every_time(self):
        ml = self.ml(T.voron02(), T.info(steps=400), model=(-1, -5, -9))
        res, meta, g = T.run_tune(ml)
        self.assertIn("stops at once at every value", res["error"])
        self.check_no_home(ml, res, meta)
        self.assertIn("came at once every time", res["after"])

    def test_cartesian_unhomes_only_the_tuned_axis(self):
        ml = self.ml(T.voron02(), T.info(kin="cartesian", steps=400),
                     model=(999, 999, 999))
        res, meta, g = T.run_tune(ml)
        self.assertEqual(ml.rehomes, [])
        self.assertEqual(ml.th.homed, "yz")

    def test_a_working_signal_still_homes_again(self):
        ml = self.ml(T.voron02(), T.info(steps=400))
        res, meta, g = T.run_tune(ml)
        self.assertEqual(ml.rehomes, [(90, True)])
        self.assertNotIn("no_stall_stop", res)

    def test_back_off_from_a_start_beyond_the_usual_one(self):
        # DIST longer than the usual start: the carriage that stopped at once
        # stands at its start already, and nothing moves toward the end
        ml = self.ml(T.voron02(), T.info(steps=400), model=(-1, -5, -9))
        res, meta, g = T.run_tune(
            ml, "MOTIONCAL_TUNE_HOMING AXIS=X DIST=70 CONFIRM=1")
        self.check_no_home(ml, res, meta)


class CurrentPutBackFails(Base):
    def test_restore_failure_means_no_home(self):
        ml = self.ml(T.voron02(), T.info(steps=400))
        orig = ml.gcode.run_script_from_command
        seen = []

        def flaky(script):
            if script.startswith("SET_TMC_CURRENT"):
                seen.append(script)
                if len(seen) > 1:       # the put-back, not the test current
                    raise T.Err("Unable to write tmc spi")
            return orig(script)
        ml.gcode.run_script_from_command = flaky
        res, meta, g = T.run_tune(
            ml, "MOTIONCAL_TUNE_HOMING AXIS=X CURRENT=0.5 CONFIRM=1")
        self.assertTrue(seen)
        self.assertIs(res.get("restored_current"), False)
        self.assertEqual(ml.rehomes, [])
        self.assertIs(res["rehomed"], False)
        self.assertNotIn("x", ml.th.homed)
        self.assertIn("motor current could not be put back", res["after"])
        self.assertTrue(any("run current not restored" in e
                            for e in meta["errors"]))


class Busy(Base):
    def test_a_command_that_waited_behind_another_test_is_refused(self):
        ml = self.ml(T.voron02(), T.info(steps=400))
        ml.web.last = {"finished": time.time(), "task": "the drag map"}
        with self.assertRaises(T.Err) as c:
            hm.command(ml, T.Gcmd("MOTIONCAL_TUNE_HOMING AXIS=X CONFIRM=1"))
        self.assertIn("waited behind it", str(c.exception))
        self.assertIsNone(ml.executed)
        ml.web.last = {"finished": time.time() - 60, "task": "x"}
        ml.web.task = "run 3"
        with self.assertRaises(T.Err) as c:
            hm.command(ml, T.Gcmd("MOTIONCAL_TUNE_HOMING AXIS=X CONFIRM=1"))
        self.assertIn("refused while run 3 is running", str(c.exception))


class StopCartesian(Base):
    def test_stop_unhomes_the_tuned_axis(self):
        ml = self.ml(T.voron02(), T.info(kin="cartesian", steps=400))
        ml.stop_after = 7
        meta = {"errors": [], "warnings": []}
        with self.assertRaises(webapi.Stopped):
            hm.tune(ml, T.Gcmd("MOTIONCAL_TUNE_HOMING AXIS=X CONFIRM=1"),
                    "/nowhere", ml.center, meta)
        self.assertEqual(ml.th.homed, "yz")
        self.assertEqual(ml.rehomes, [])
        self.assertEqual(ml.th.path[-1][0], "trial")    # no motion after it


class NeverMotorsOff(Base):
    """0.44.1 (review R1-8): _unhome never switches the motors off."""

    def old(self, ml):
        ml.th.kin = T.OldKin(ml.th.kin.rails, ml.th.kin.steppers)

    def test_no_stall_stop_on_old_klipper(self):
        ml = self.ml(T.voron02(), T.info(steps=400), model=(999, 999, 999))
        self.old(ml)
        res, meta, g = T.run_tune(ml)
        self.assertNotIn("M84", ml.gcode.scripts)
        self.assertEqual(ml.rehomes, [])
        self.assertIn("still show as homed", res["unhomed"])
        self.assertIn("still show as homed", res["after"])

    def test_a_clear_that_fails(self):
        ml = self.ml(T.voron02(), T.info(kin="cartesian", steps=400))

        def broken(axes):
            raise RuntimeError("no")
        ml.th.kin.clear_homing_state = broken
        out = hm._unhome(ml, "x")
        self.assertEqual(out, "X still shows as homed, because this Klipper "
                              "cannot clear that, but its position is lost: "
                              "home it (G28) before anything moves")
        self.assertNotIn("M84", ml.gcode.scripts)


class Words(unittest.TestCase):
    def test_no_read_back_from_the_driver(self):
        root = os.path.join(HERE, "..", "motioncal")
        for name in ("exp_homing.py", "driver_report.py"):
            with open(os.path.join(root, name)) as f:
                self.assertFalse("read back from the driver" in f.read(), name)


if __name__ == "__main__":
    unittest.main()
