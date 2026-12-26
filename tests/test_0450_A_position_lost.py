"""0.45.0 helper A, M4: MotionCal's own "the position may be lost" state.

Set by exp_homing._unhome (also where Klipper cannot clear the homed state)
and by mark_position_lost; while it is set every MotionCal command that
moves refuses ("home the printer (G28) first"), also inside a run and the
Everything sequence; removed axis by axis by Klipper's
homing:home_rails_end event (not after a failed homing: Kalico main sends
the event then too) and by a restart; shown in the status for the page.

This file may be distributed under the terms of the GNU GPLv3 license."""
import os
import sys
import tempfile
import types
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import test_lost_samples_gaps2 as gaps2               # noqa: E402
from motioncal import exp_homing as hm, runs          # noqa: E402

ext = gaps2.ext
SRC = open(os.path.join(HERE, "..", "klippy_extras", "motioncal.py")).read()


class Err(Exception):
    pass


class Gcmd(gaps2.Gcmd):
    error = Err


class Rail:
    def __init__(self, name):
        self.name = name

    def get_name(self, short=False):
        return self.name


class Homing:
    def __init__(self, axes=(0, 1, 2), ok=None):
        self.axes = list(axes)
        if ok is not None:
            self.homing_successful = ok

    def get_axes(self):
        return self.axes


class Kin:
    def __init__(self, rails=(), clear=True):
        self.rails = list(rails)
        self.homed = "xyz"
        if clear:
            self.clear_homing_state = self._clear

    def _clear(self, axes):
        self.homed = "".join(a for a in self.homed if a not in axes)


class Th:
    def __init__(self, kin):
        self.kin = kin
        self.moves = []

    def get_kinematics(self):
        return self.kin

    def get_status(self, eventtime=None):
        return {"homed_axes": self.kin.homed}

    def wait_moves(self):
        pass

    def manual_move(self, xyz, speed):
        self.moves.append(list(xyz))


def cal(kin=None):
    """A MotionCal object without __init__, as the other unit tests make
    it, with what the position-lost part uses."""
    kin = kin or Kin([Rail("stepper_x"), Rail("stepper_y"), Rail("stepper_z")])
    th = Th(kin)
    ml = ext.MotionCal.__new__(ext.MotionCal)
    ml._toolhead = lambda: th
    ml._now = lambda: 0.
    notes = []
    ml.web = types.SimpleNamespace(seq=None, note=notes.append,
                                   get_status=lambda t: {"version": "x"})
    ml.notes = notes
    ml.printer = types.SimpleNamespace(lookup_object=lambda n, d=None: d,
                                       is_shutdown=lambda: False)
    ml.info = {"kinematics": "corexy", "axes": {"x": {"min": 0., "max": 300.},
                                                "y": {"min": 0., "max": 300.}}}
    return ml, th


class State(unittest.TestCase):
    def test_nothing_set_on_a_new_object(self):
        ml, _ = cal()
        self.assertIsNone(ml.position_lost())
        self.assertIsNone(ml.position_lost_status())
        ml._refuse_if_lost(Gcmd())             # no error

    def test_set_merge_and_words(self):
        ml, _ = cal()
        ml.position_lost_set("x", "a possible stall in the rail drag map.",
                             cleared=True)
        ml.position_lost_set("Y", "something else", cleared=False)
        ml.position_lost_set("y", "something else")     # said once
        lost = ml.position_lost()
        self.assertEqual(lost["axes"], "xy")
        self.assertEqual(lost["whys"], ["a possible stall in the rail drag map",
                                        "something else"])
        self.assertFalse(lost["cleared"])      # one of them could not clear
        self.assertEqual(
            ml.position_lost_text(),
            "the position of X and Y may be lost (a possible stall in the rail "
            "drag map; something else), although Klipper still shows them as "
            "homed. Home the printer (G28) first")
        st = ml.position_lost_status()
        self.assertEqual(st["axes"], "XY")
        self.assertTrue(st["homed_shown"])
        self.assertTrue(st["text"].startswith("MotionCal: the position of X"))
        self.assertIsInstance(st["since"], float)

    def test_homed_shown_is_read_when_asked(self):
        # R1-3: after a failed G28 Klipper switches the motors off and shows
        # nothing homed; the words must not say it still shows them homed
        ml, th = cal()
        ml.position_lost_set("xy", "why", cleared=False)
        self.assertTrue(ml.position_lost_status()["homed_shown"])
        th.kin.homed = ""
        st = ml.position_lost_status()
        self.assertFalse(st["homed_shown"])
        self.assertNotIn("still shows", st["text"])
        self.assertNotIn("still shows", ml.position_lost_text())
        th.kin.homed = "xz"                     # Y not shown homed
        self.assertFalse(ml.position_lost_status()["homed_shown"])

    def test_no_axes_sets_nothing(self):
        ml, _ = cal()
        self.assertIsNone(ml.position_lost_set("", "why"))
        self.assertIsNone(ml.position_lost_set("e", "why"))
        self.assertIsNone(ml.position_lost())

    def test_in_the_status(self):
        ml, _ = cal()
        self.assertIsNone(ml.get_status(0.)["position_lost"])
        ml.position_lost_set("xy", "why", cleared=False)
        st = ml.get_status(0.)
        self.assertEqual(st["version"], "x")
        self.assertEqual(st["position_lost"]["axes"], "XY")

    def test_a_status_part_that_fails_is_null(self):
        ml, _ = cal()
        ml._lost = {"axes": "xy"}               # broken on purpose
        st = ml.get_status(0.)
        self.assertIsNone(st["position_lost"])

    def test_cleared_state_found_again_when_klipper_shows_homed(self):
        # homed state cleared by Klipper; a homing without the event (or a
        # SET_KINEMATIC_POSITION) shows the axes homed again
        ml, th = cal()
        ml.position_lost_set("xy", "why", cleared=True)
        th.kin.homed = "z"
        self.assertIsNotNone(ml.position_lost())
        th.kin.homed = "xz"
        self.assertIsNotNone(ml.position_lost())
        th.kin.homed = "xyz"
        self.assertIsNone(ml.position_lost())
        self.assertTrue(any("Position known again" in n for n in ml.notes))

    def test_not_cleared_state_is_not_found_from_homed_axes(self):
        # Klipper still shows them homed: that says nothing
        ml, th = cal()
        ml.position_lost_set("xy", "why", cleared=False)
        self.assertIsNotNone(ml.position_lost())


class Event(unittest.TestCase):
    def test_registered_for_home_rails_end(self):
        i = SRC.index("    def __init__(self, config):")
        part = SRC[i:SRC.index("    def mech_info", i)]
        self.assertIn('register_event_handler("homing:home_rails_end",\n'
                      '                                            self._homed_rails)',
                      part)
        self.assertIn("self._lost = None", part)

    def test_axis_by_axis(self):
        ml, _ = cal()
        ml.position_lost_set("xy", "why")
        ml._homed_rails(Homing([0, 1]), [Rail("stepper_x")])
        self.assertEqual(ml.position_lost()["axes"], "y")
        ml._homed_rails(Homing([0, 1]), [Rail("stepper_z")])
        self.assertEqual(ml.position_lost()["axes"], "y")
        ml._homed_rails(Homing([0, 1]), [Rail("stepper_y")])
        self.assertIsNone(ml.position_lost())

    def test_a_failed_homing_on_kalico_main_clears_nothing(self):
        ml, _ = cal()
        ml.position_lost_set("x", "why")
        ml._homed_rails(Homing([0], ok=False), [Rail("stepper_x")])
        self.assertIsNotNone(ml.position_lost())
        ml._homed_rails(Homing([0], ok=True), [Rail("stepper_x")])
        self.assertIsNone(ml.position_lost())

    def test_rail_without_a_stepper_axis_name(self):
        kin_rails = [Rail("dual_carriage_a"), Rail("b"), Rail("c")]
        ml, _ = cal(Kin(kin_rails))
        # by its place in the kinematics' rails
        self.assertEqual(ml._rail_axes(Homing([2]), [kin_rails[1]]), "y")
        # else the axes the G28 asked for
        self.assertEqual(ml._rail_axes(Homing([0, 2]), [Rail("dual_carriage")]),
                         "xz")

    def test_never_raises(self):
        ml, _ = cal()
        ml.position_lost_set("x", "why")

        class Bad:
            def get_name(self):
                raise RuntimeError("no")

        class BadHoming:
            def get_axes(self):
                raise RuntimeError("no")
        ml._homed_rails(BadHoming(), [Bad()])       # no error
        ml._homed_rails(None, None)
        self.assertIsNotNone(ml.position_lost())
        ml._toolhead = None                          # anything at all
        ml._homed_rails(Homing(), [Rail("stepper_x")])


class Refusals(unittest.TestCase):
    def test_guard_refuses_a_command_that_moves(self):
        ml, th = cal()
        ml.position_lost_set("xy", "a possible stall in the rail drag map",
                             cleared=False)
        with self.assertRaises(Err) as cm:
            ml._guard(Gcmd(CONFIRM=1))
        self.assertEqual(
            str(cm.exception),
            "MotionCal: refused: the position of X and Y may be lost (a "
            "possible stall in the rail drag map), although Klipper still "
            "shows them as homed. Home the printer (G28) first")
        # marked: the Everything sequence does not go on after it
        self.assertTrue(cm.exception.motioncal_fault)
        self.assertEqual(th.moves, [])
        # a command that does not move is not refused
        self.assertTrue(ml._guard(Gcmd(), moves=False))

    def test_guard_lets_it_through_after_homing(self):
        ml, th = cal()
        ml.position_lost_set("xy", "why", cleared=False)
        ml._homed_rails(Homing([0]), [Rail("stepper_x")])
        ml._homed_rails(Homing([1]), [Rail("stepper_y")])
        # (on to the next check: without CONFIRM=1 it only asks)
        said = []
        ml._msg = lambda g, t: said.append(t)
        self.assertFalse(ml._guard(Gcmd()))
        self.assertIn("CONFIRM=1", said[0])

    def run_tests(self, tests):
        ml, th, chips = gaps2.printer([("adxl345", {})])
        ml.position_lost_set("xy", "why", cleared=False)
        ml.web.note = lambda text: None
        d = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, d)
        os.makedirs(os.path.join(d, runs.RAW))
        meta = {"errors": [], "warnings": [], "done": []}
        moved = []
        ml._move = lambda pos, speed: moved.append(pos)
        ml._driver_snapshot = lambda: {}
        with self.assertRaises(Err) as cm:
            ml._execute_tests(Gcmd(), tests, d, meta)
        return cm.exception, moved, meta

    def test_a_run_refuses_before_its_first_move(self):
        # the Everything sequence passes _guard once, at its start: each run
        # in it checks again
        e, moved, meta = self.run_tests(["drivers", "vibrations"])
        self.assertIn("may be lost", str(e))
        self.assertTrue(e.motioncal_fault)
        self.assertEqual(moved, [])
        self.assertEqual(meta["done"], ["drivers"])

    def test_checked_before_each_test_of_a_run(self):
        i = SRC.index("            for i, t in enumerate(moving):")
        self.assertIn("self._refuse_if_lost()", SRC[i:i + 200])

    def test_everything_ends_at_a_marked_error(self):
        i = SRC.index("    def _everything(")
        part = SRC[i:SRC.index("    help_MOTIONCAL_ANALYZE", i)]
        self.assertEqual(part.count('getattr(e, "motioncal_fault", False)'), 2)


class Console(unittest.TestCase):
    def test_status_command_says_it(self):
        ml, _ = cal()
        ml.info.update(limits={"max_velocity": 300, "max_accel": 5000},
                       steppers={}, accelerometers=[], conflicts=[],
                       missing=[], warnings=[])
        ml.changes, ml.data_dir = None, "/tmp/x"
        ml._coolstep_refresh = lambda: None
        g = Gcmd()
        ml.cmd_MOTIONCAL_STATUS(g)
        self.assertNotIn("refused", g.said[-1])
        ml._toolhead().kin.homed = "z"
        ml.position_lost_set("xy", "why", cleared=True)
        ml.cmd_MOTIONCAL_STATUS(g)
        self.assertIn("Tests that move are refused: the position of X and Y "
                      "may be lost (why). Home the printer (G28) first",
                      g.said[-1])


class Unhome(unittest.TestCase):
    def test_cleared_by_klipper_and_noted(self):
        ml, th = cal()
        out = hm._unhome(ml, "xy", "a possible stall in the rail drag map")
        self.assertEqual(out, "X and Y are no longer marked as homed")
        self.assertEqual(th.kin.homed, "z")
        lost = ml.position_lost()
        self.assertEqual(lost["axes"], "xy")
        self.assertTrue(lost["cleared"])
        self.assertEqual(lost["whys"], ["a possible stall in the rail drag map"])

    def test_klipper_cannot_clear_still_noted(self):
        ml, th = cal(Kin([Rail("stepper_x"), Rail("stepper_y")], clear=False))
        out = hm._unhome(ml, "xy")
        self.assertIn("still show as homed", out)
        self.assertEqual(th.kin.homed, "xyz")
        lost = ml.position_lost()
        self.assertFalse(lost["cleared"])
        # every MotionCal command that moves is refused until G28
        with self.assertRaises(Err):
            ml._guard(Gcmd(CONFIRM=1))
        ml._homed_rails(Homing([0, 1]), [Rail("stepper_x")])
        ml._homed_rails(Homing([0, 1]), [Rail("stepper_y")])
        self.assertIsNone(ml.position_lost())

    def test_a_clear_that_raises_is_noted_too(self):
        ml, th = cal()

        def broken(axes):
            raise RuntimeError("no")
        th.kin.clear_homing_state = broken
        hm._unhome(ml, "x", "why")
        self.assertFalse(ml.position_lost()["cleared"])

    def test_mark_position_lost_tolerates_any_object(self):
        self.assertFalse(hm.mark_position_lost(object(), "xy", "why"))

        class Raises:
            def position_lost_set(self, *a, **k):
                raise RuntimeError("no")
        self.assertFalse(hm.mark_position_lost(Raises(), "xy", "why"))
        ml, _ = cal()
        self.assertTrue(hm.mark_position_lost(ml, "x", "why", cleared=False))
        self.assertEqual(ml.position_lost()["axes"], "x")

    def test_every_homing_test_unhome_gives_a_reason(self):
        src = open(os.path.join(HERE, "..", "motioncal", "exp_homing.py")).read()
        calls = [ln for ln in src.split("\n") if "_unhome(ml, both" in ln]
        self.assertTrue(calls)
        self.assertTrue(all("_unhome(ml, both, LOST_" in ln for ln in calls),
                        calls)


if __name__ == "__main__":
    unittest.main()
