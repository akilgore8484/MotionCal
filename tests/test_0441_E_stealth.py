"""0.44.1 (helper E, review R1-5, R1-9): the StealthChop tune.

R1-5: the travel back to the centre is made only when nothing went wrong: not
after a failed pwm_autograd put-back, an unexpected error or a shutdown (a
Stop is no fault). The user is told the toolhead was left where it is.
R1-9: the measuring strokes are single moves, not MotionCal's travel (which
splits a move that changes Z), so a CoreXZ stroke stays one stroke.

This file may be distributed under the terms of the GNU GPLv3 license."""
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

from motioncal import exp_stealth as es, webapi              # noqa: E402
import test_stealth as T                                    # noqa: E402

CENTER = [150., 150., 20.]


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def go(self, ml):
        meta = {"errors": [], "warnings": []}
        try:
            es.run(ml, T.Gcmd(), self.dir, list(CENTER), meta)
            return meta, None
        except Exception as e:
            return meta, e


class AfterAFault(Base):
    def test_a_failed_put_back_leaves_the_toolhead_where_it_is(self):
        ml = T.ML(self.dir)
        orig = ml.run_script_from_command
        armed = {"on": False, "at": None}

        def rs(script):
            if armed["on"] and "pwm_autograd" in script and "VALUE=1" in script:
                if armed["at"] is None:
                    armed["at"] = len(ml.th.moves)
                raise Exception("Unable to write tmc uart 'stepper_z' register PWMCONF")
            return orig(script)
        ml.run_script_from_command = rs
        real = ml.th.manual_move

        def mm(xyz, speed):
            real(xyz, speed)
            if len(ml.th.moves) == 3:
                armed["on"] = True
        ml.th.manual_move = mm
        meta, err = self.go(ml)
        self.assertIsNotNone(err)
        self.assertEqual(ml.th.moves[armed["at"]:], [])     # no move after it
        self.assertTrue(any("not restored" in e for e in meta["errors"]))
        self.assertTrue(any("left where it is" in m for m in ml.msgs))
        self.assertTrue(any("left where it is" in w for w in meta["warnings"]))

    def test_an_error_in_a_stroke_makes_no_move_back(self):
        ml = T.ML(self.dir)
        real = ml.th.manual_move
        n = {"k": 0}

        def mm(xyz, speed):
            n["k"] += 1
            if n["k"] == 4:
                raise Exception("Move out of range")
            real(xyz, speed)
        ml.th.manual_move = mm
        meta, err = self.go(ml)
        self.assertIn("Move out of range", str(err))
        self.assertEqual(n["k"], 4)                         # nothing after it
        self.assertTrue(any("the test broke off" in m for m in ml.msgs))

    def test_shutdown_makes_no_move_back(self):
        ml = T.ML(self.dir)
        ml.is_shutdown = lambda: True
        travel = []
        real = ml._move
        ml._move = lambda xyz, v: (travel.append(list(xyz)), real(xyz, v))
        meta, err = self.go(ml)
        self.assertEqual(len(travel), 1)        # to the stroke start only
        self.assertTrue(any("Klipper is shut down" in m for m in ml.msgs))

    def test_a_clean_run_goes_back_to_the_centre(self):
        ml = T.ML(self.dir)
        meta, err = self.go(ml)
        self.assertIsNone(err)
        self.assertEqual(ml.th.moves[-1][1][:3], CENTER)
        self.assertFalse(any("left where it is" in m for m in ml.msgs))

    def test_a_stop_still_goes_back(self):
        ml = T.ML(self.dir)
        calls = {"n": 0}

        def stop():
            calls["n"] += 1
            if calls["n"] == 3:
                raise webapi.Stopped("stopped")
        ml._stop_point = stop
        meta, err = self.go(ml)
        self.assertIsInstance(err, webapi.Stopped)
        self.assertEqual(ml.th.moves[-1][1][:3], CENTER)


class NoNextGroupAfterAFault(Base):
    """Verifier V: the put-back in the first group's finally fails while the
    body ended cleanly: no further group runs, nothing moves, the failed
    put-back is in the recovery list."""

    def test_two_groups(self):
        drv = {n: T.Driver() for n in ("stepper_x", "stepper_y", "stepper_z",
                                       "stepper_z1", "stepper_z2", "stepper_z3")}
        ml = T.ML(self.dir, z_drivers=drv)
        orig = ml.run_script_from_command
        count, st = {}, {"at": None, "first": None}
        rounds = 2

        def rs(script):
            w = script.split()
            if w[0] == "SET_TMC_FIELD" and "FIELD=pwm_autograd" in script \
                    and "VALUE=1" in script:
                n = dict(x.split("=") for x in w[1:])["STEPPER"]
                st["first"] = st["first"] or n
                count[n] = count.get(n, 0) + 1
                if n == st["first"] and count[n] == rounds + 1:
                    st["at"] = len(ml.th.moves)
                    raise Exception("Unable to write tmc uart register PWMCONF")
            return orig(script)
        ml.run_script_from_command = rs
        meta = {"errors": [], "warnings": []}
        with self.assertRaises(es.StealthError) as c:
            es.run(ml, T.Gcmd(ROUNDS=str(rounds)), self.dir, list(CENTER), meta)
        self.assertIn("left where it is", str(c.exception))
        self.assertIsNotNone(st["at"])
        self.assertEqual(ml.th.moves[st["at"]:], [])
        # only the first group's drivers were ever touched
        others = [n for n in count if n != st["first"]]
        self.assertEqual(others, [])
        e = ml._undo_failed[0]
        self.assertEqual((e["key"], e["item"]["kind"]), ("driver:" + st["first"], "driver"))
        self.assertEqual(e["item"]["tuned"], {"pwm_autograd": 1})


class StrokesAreSingleMoves(Base):
    def test_measuring_strokes_do_not_go_through_the_travel_move(self):
        ml = T.ML(self.dir)
        travel = []
        real = ml._move

        def split_travel(xyz, speed):
            # as MotionCal's travel does: a Z change becomes its own move
            travel.append(list(xyz))
            real(xyz, speed)
        ml._move = split_travel
        meta, err = self.go(ml)
        self.assertIsNone(err)
        # travel: to the stroke start and back to the centre, per group
        self.assertEqual(len(travel), 2)
        self.assertGreater(len(ml.th.moves), 4)

    def test_stroke_move_is_one_manual_move(self):
        got = []

        class Th:
            def manual_move(self, xyz, speed):
                got.append((xyz, speed))
        es._stroke_move(Th(), [10, 0, 10], 5)
        self.assertEqual(got, [([10.0, 0.0, 10.0], 5.0)])


if __name__ == "__main__":
    unittest.main()
