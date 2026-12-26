"""0.45.0 helper A, M5 and the clean-up audit: an error is never followed
by a clean-up that moves, and every put-back runs on its own.

* Ringing check: a failed wait at the top of its clean-up no longer skips
  the input shaper put-back; a shaper that is not put back ends the run.
* Vibrations profile: back to the centre only after a clean end or a Stop
  (a Stop is not a fault); after an error, or while the position may be
  lost, no further move. A phase correction that cannot be put back ends
  the run.
* A run's clean-up: input shaping is switched back on even when putting
  back the limits fails; limits that cannot be put back after a test end
  the run (no next test).
* A sweep's clean-up: each put-back on its own; one that fails ends the
  test and is not taken for a sensor problem that a second recording
  could get round.
* EXCITE: input shaping back on even when the axis limits fail.
* Sensorless homing test: a failed wait no longer skips writing the stall
  threshold back.

This file may be distributed under the terms of the GNU GPLv3 license."""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import test_0440_B_exptests as R                      # noqa: E402
import test_lost_samples_gaps2 as gaps2               # noqa: E402
import test_homing as H                               # noqa: E402
from motioncal import exp_tests as et, exp_homing as hm  # noqa: E402
from motioncal import kinematics, runs, webapi        # noqa: E402

ext = gaps2.ext


# ------------------------------------------------------------------ ringing
class RingingWait(unittest.TestCase):
    def test_a_failed_wait_still_puts_the_shaper_back(self):
        ml = R.ML()
        before = ml.shaper_now()
        broken = [False]

        def wait():
            if broken[0]:
                raise RuntimeError("wait failed")
        ml.th.wait_moves = wait

        def save(*a, **k):
            broken[0] = True            # from here on every wait fails
            raise OSError("disk full")
        orig = et._save_clients
        et._save_clients = save
        meta = {"errors": []}
        try:
            with self.assertRaises(OSError):     # the first error is kept
                et.ringing(ml, R.GCmd(AXIS="XY", SHAPERS="ei:55", ROUNDS=1,
                                      STROKES=3), "/nonexistent",
                           [150., 150., 20.], meta)
        finally:
            et._save_clients = orig
        self.assertEqual(ml.shaper_now(), before)
        self.assertEqual(meta["errors"], [])
        put_back = [c for c in ml.gcode.sent if "SHAPER_TYPE_X=mzv" in c
                    and "48.000" in c]
        self.assertTrue(put_back, ml.gcode.sent)

    def test_disable_shaping_failure_does_not_hide_the_error(self):
        ml = R.ML()

        def bad():
            raise RuntimeError("shaper object gone")
        ml.shaper.disable_shaping = bad
        gcmd = R.GCmd(AXIS="X", SHAPERS="ei:55", ROUNDS=1, STROKES=3)
        orig = et._save_clients
        et._save_clients = lambda *a, **k: None
        try:
            et.ringing(ml, gcmd, "/nonexistent", [150., 150., 20.],
                       {"errors": []})                       # no error
        finally:
            et._save_clients = orig


# ------------------------------------------------------------------ vibrations
class Vibrations(unittest.TestCase):
    CENTER = [150., 150., 20.]

    def run_test(self, fail_move=None, stop_at=None, lost=False, phase=None):
        ml, th, chips = gaps2.printer([("adxl345", {})])
        ml._chips = lambda g, axis=None: chips
        ml.info["kinematics"] = "corexy"
        ml.web.progress = lambda *a: None
        if phase is not None:
            ml.phase = type("P", (), {"engine": phase})()
        th.dwell = lambda s: setattr(th, "t", th.t + s)
        d = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, d)
        os.makedirs(os.path.join(d, runs.RAW))
        moves, said = [], []
        ml._msg = lambda g, t: said.append(t)

        def move(pos, speed):
            if fail_move is not None and len(moves) == fail_move:
                moves.append(("refused", list(pos)))
                raise ext.MotionCalError("Move out of range")
            moves.append(list(pos))
            th.t += .3

        def stop():
            if stop_at is not None and len(moves) >= stop_at:
                raise webapi.Stopped("now")
        ml._move, ml._stop_point = move, stop
        if lost:
            ml.position_lost_set("xy", "a test", cleared=False)
        err = None
        try:
            ml._test_vibrations(gaps2.Gcmd(VIB_MAX_SPEED=60.), d, self.CENTER)
        except Exception as e:
            err = e
        return err, moves, said

    def test_a_clean_end_returns_to_the_centre(self):
        err, moves, _ = self.run_test()
        self.assertIsNone(err)
        self.assertEqual(moves[-1], self.CENTER)

    def test_a_stop_still_returns(self):
        err, moves, _ = self.run_test(stop_at=6)
        self.assertIsInstance(err, webapi.Stopped)
        self.assertEqual(moves[-1], self.CENTER)

    def test_an_error_moves_nothing_more(self):
        err, moves, said = self.run_test(fail_move=5)
        self.assertIsInstance(err, ext.MotionCalError)
        self.assertEqual(moves[-1][0], "refused")       # nothing after it
        self.assertTrue(any("made no further move" in s and "Move out of range"
                            in s for s in said), said)

    def test_no_return_while_the_position_may_be_lost(self):
        # (set by another part while the test ran: here from the start)
        err, moves, said = self.run_test(lost=True)
        self.assertIsNone(err)
        self.assertNotEqual(moves[-1], self.CENTER)
        self.assertTrue(any("may be lost" in s for s in said), said)

    def test_a_phase_correction_that_cannot_be_put_back_ends_the_run(self):
        class Motor:
            profile, attached = True, True

        class Eng:
            motors = {"stepper_x": Motor()}
            calls = 0

            def set_enabled(self, names, on):
                Eng.calls += 1
                if Eng.calls > 2 * 1 + 1 and on:    # the put-back
                    raise RuntimeError("table not loaded")
        eng = Eng()
        mc_err, moves, said = None, None, None
        ml, th, chips = gaps2.printer([("adxl345", {})])
        # PHASE_COMPARE=1 makes two arms (off, on)
        ml._chips = lambda g, axis=None: chips
        ml.info["kinematics"] = "corexy"
        ml.web.progress = lambda *a: None
        ml.phase = type("P", (), {"engine": eng})()
        th.dwell = lambda s: setattr(th, "t", th.t + s)
        d = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, d)
        os.makedirs(os.path.join(d, runs.RAW))
        moves, said = [], []
        ml._msg = lambda g, t: said.append(t)
        ml._move = lambda pos, speed: moves.append(list(pos))
        ml._stop_point = lambda: None
        try:
            ml._test_vibrations(gaps2.Gcmd(VIB_MAX_SPEED=60., PHASE_COMPARE=1),
                                d, self.CENTER)
        except Exception as e:
            mc_err = e
        self.assertIsInstance(mc_err, ext.FaultError)
        self.assertIn("phase correction could not be put back", str(mc_err))
        self.assertNotEqual(moves[-1], self.CENTER)

    def phase_run(self, stop=False, error=False):
        moves = []

        class Motor:
            profile, attached = True, True

        class Eng:
            motors = {"stepper_x": Motor()}

            def set_enabled(self, names, on):
                if on and len(moves) >= 4:          # the put-back
                    raise RuntimeError("table not loaded")
        ml, th, chips = gaps2.printer([("adxl345", {})])
        ml._chips = lambda g, axis=None: chips
        ml.info["kinematics"] = "corexy"
        ml.web.progress = lambda *a: None
        ml.phase = type("P", (), {"engine": Eng()})()
        th.dwell = lambda s: setattr(th, "t", th.t + s)
        d = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, d)
        os.makedirs(os.path.join(d, runs.RAW))
        said = []
        ml._msg = lambda g, t: said.append(t)

        def move(pos, speed):
            if error and len(moves) == 4:
                raise ext.MotionCalError("Move out of range")
            moves.append(list(pos))

        def stop_point():
            if stop and len(moves) >= 4:
                raise webapi.Stopped("now")
        ml._move, ml._stop_point = move, stop_point
        err = None
        try:
            ml._test_vibrations(gaps2.Gcmd(VIB_MAX_SPEED=60., PHASE_COMPARE=1),
                                d, self.CENTER)
        except Exception as e:
            err = e
        return err, moves, said

    def test_stop_and_phase_not_put_back_is_a_run_error(self):
        # R1-4: not "stopped from the dashboard" with a console line only
        err, moves, said = self.phase_run(stop=True)
        self.assertIsInstance(err, ext.FaultError)
        self.assertIn("restart Klipper", str(err))
        self.assertNotEqual(moves[-1], self.CENTER)

    def test_error_and_phase_not_put_back_keeps_the_error_and_warns(self):
        err, moves, said = self.phase_run(error=True)
        self.assertIn("Move out of range", str(err))
        self.assertNotIsInstance(err, ext.FaultError)
        self.assertTrue(any("WARNING" in t and "restart Klipper" in t
                            for t in said), said)


# ------------------------------------------------------------------ a run
class RunCleanup(unittest.TestCase):
    def setup(self, tests=("axes",)):
        ml, th, chips = gaps2.printer([("adxl345", {})])
        ml.web.note = lambda text: None
        ml.web.progress = lambda *a: None
        ml.web.set_span = lambda *a: None
        ml._stop_point = lambda: None
        ml._phase_state = lambda: {}
        ml._center = lambda g: [150., 150., 20.]
        ml._move = lambda pos, speed: None
        self.enabled = []

        class Shaper:
            def disable_shaping(s):
                pass

            def enable_shaping(s):
                self.enabled.append(1)
        shaper = Shaper()
        ml.printer = type("P", (), {
            "lookup_object": lambda s, n, d=None: shaper
            if n == "input_shaper" else d})()
        d = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, d)
        os.makedirs(os.path.join(d, runs.RAW))
        meta = {"errors": [], "warnings": [], "done": []}
        return ml, th, d, meta

    def test_shaping_back_on_when_the_limits_fail(self):
        ml, th, d, meta = self.setup()
        ml._test_axes = lambda g, r, c: None
        said = []
        ml._msg = lambda g, t: said.append(t)

        def bad(saved):
            raise RuntimeError("limits refused")
        ml._restore_limits = bad
        with self.assertRaises(ext.MotionCalError) as cm:
            ml._execute_tests(gaps2.Gcmd(), ["axes"], d, meta)
        # limits that could not be put back after a test end the run
        self.assertIn("no further test was run", str(cm.exception))
        self.assertEqual(self.enabled, [1])
        self.assertTrue(any("limits not put back" in e for e in meta["errors"]))

    def test_the_tests_own_error_is_kept(self):
        ml, th, d, meta = self.setup()

        def boom(g, r, c):
            raise ext.MotionCalError("accelerometer [x] returned no data")
        ml._test_axes = boom
        ml._msg = lambda g, t: None
        ml._restore_limits = lambda saved: (_ for _ in ()).throw(
            RuntimeError("limits refused"))
        with self.assertRaises(ext.MotionCalError) as cm:
            ml._execute_tests(gaps2.Gcmd(), ["axes"], d, meta)
        self.assertIn("returned no data", str(cm.exception))
        self.assertEqual(self.enabled, [1])

    def test_each_runs_every_step(self):
        done = []

        def bad():
            raise ValueError("x")
        out = ext.MotionCal._each([("a", bad), ("b", lambda: done.append(1)),
                                   ("c", bad)])
        self.assertEqual(out, [("a", "x"), ("c", "x")])
        self.assertEqual(done, [1])


# ------------------------------------------------------------------ a sweep
class SweepCleanup(unittest.TestCase):
    def test_a_failed_put_back_ends_the_test(self):
        ml, th, chips = gaps2.printer([("adxl345", {})])
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        os.makedirs(os.path.join(d.name, runs.RAW))
        g = gaps2.Gcmd(MODE="PULSE")
        real = kinematics.lift_axis_limits
        resumed = []

        def lift(kin, accel):
            def put_back():
                raise RuntimeError("per-axis limits refused")
            return ["max_x_accel"], put_back
        kinematics.lift_axis_limits = lift
        ml.phase = type("P", (), {"engine": type("E", (), {
            "pause_fine": lambda s: ["stepper_x"],
            "resume_fine": lambda s, p: resumed.append(p)})()})()
        try:
            with self.assertRaises(ext.FaultError) as cm:
                ml._test_sweep(g, d.name, [150., 150., 20.], "x", chips=chips,
                               meta={})
        finally:
            kinematics.lift_axis_limits = real
        self.assertIn("axis limits could not be put back", str(cm.exception))
        # the other put-backs still ran
        self.assertEqual(resumed, [["stepper_x"]])
        self.assertEqual(th.vel, 300.)

    def test_second_recording_does_not_swallow_a_fault(self):
        src = open(os.path.join(HERE, "..", "klippy_extras",
                                "motioncal.py")).read()
        i = src.index("    def _sweep_takes(")
        part = src[i:src.index("    def _sweep_loss", i)]
        self.assertLess(part.index("except FaultError:"),
                        part.index("except MotionCalError as e:\n"
                                   "                    # the sensor gave"))


# ------------------------------------------------------------------ excite
class Excite(unittest.TestCase):
    def test_shaping_back_on_when_the_axis_limits_fail(self):
        ml, th, chips = gaps2.printer([("adxl345", {})])
        enabled = []

        class Shaper:
            def disable_shaping(s):
                pass

            def enable_shaping(s):
                enabled.append(1)
        shaper = Shaper()
        ml.printer = type("P", (), {
            "lookup_object": lambda s, n, d=None: shaper
            if n == "input_shaper" else d})()
        ml._center = lambda g: [150., 150., 20.]
        ml._move = lambda pos, speed: None
        real = kinematics.lift_axis_limits

        def lift(kin, accel):
            def put_back():
                raise RuntimeError("per-axis limits refused")
            return [], put_back
        kinematics.lift_axis_limits = lift
        g = gaps2.Gcmd(AXIS="x", FREQ=30., SECONDS=1.)
        try:
            et.excite(ml, g)
        finally:
            kinematics.lift_axis_limits = real
        self.assertEqual(enabled, [1])
        self.assertTrue(any("axis limits not put back" in s for s in g.said),
                        g.said)


# ------------------------------------------------------------------ homing
class HomingWait(unittest.TestCase):
    def test_a_failed_wait_does_not_skip_the_threshold_put_back(self):
        ml = H.ML(H.voron02(), H.info(kin="cartesian", steps=400))
        self.addCleanup(ml.close)
        original = ml.tmc.fields.vals["sgthrs"]

        def wait():
            if ml.world.homing_moves >= 7:
                raise RuntimeError("wait failed")
        ml.th.wait_moves = wait
        meta = {"errors": [], "warnings": []}
        with self.assertRaises(RuntimeError):
            hm.tune(ml, H.Gcmd("MOTIONCAL_TUNE_HOMING AXIS=X CONFIRM=1"),
                    "/nowhere", ml.center, meta)
        self.assertEqual(ml.tmc.fields.vals["sgthrs"], original)
        self.assertFalse(any("NOT restored" in e for e in meta["errors"]),
                         meta["errors"])


if __name__ == "__main__":
    unittest.main()
