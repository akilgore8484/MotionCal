"""0.44.1 helper A: motion and driver safety in klippy_extras/motioncal.py
(lead's S1 audit items).

1 _move: never across the bed while low (Z up first, down last).
2 the G-code position is brought up to date after a test (sweeps end with
  the toolhead's own moves).
4 hstrt/hend written in an order that never passes a larger sum.
5 every test that moves refuses while another runs or when it waited behind
  one (not inside the Everything sequence).
6 the driver message says what it is: Klipper's record of what it sent.
Also: a driver field that could not be put back is kept with the failed
put-backs; DRIVER_APPLY checks the chip's chopper rules.

This file may be distributed under the terms of the GNU GPLv3 license."""
import os
import sys
import time
import types
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import test_driver_report as T                       # noqa: E402

ext = T.ext
SRC = open(os.path.join(T.HERE, "..", "klippy_extras", "motioncal.py")).read()


class Th:
    def __init__(self, pos):
        self.pos, self.moves = list(pos) + [0.], []

    def get_position(self):
        return list(self.pos)

    def manual_move(self, coord, speed):
        assert all(isinstance(c, float) for c in coord), coord
        self.moves.append((list(coord), speed))
        self.pos[:3] = coord[:3]


def cal_with(th):
    ml = ext.MotionCal.__new__(ext.MotionCal)
    ml._toolhead = lambda: th
    return ml


class Move(unittest.TestCase):
    def test_up_first_from_a_low_corner(self):
        th = Th([118., 118., 0.3])
        cal_with(th)._move([60., 60., 20.], 150.)
        self.assertEqual([m[0] for m in th.moves], [[118., 118., 20.], [60., 60., 20.]])

    def test_down_last(self):
        th = Th([60., 60., 20.])
        cal_with(th)._move([10., 100., 5.], 150.)
        self.assertEqual([m[0] for m in th.moves], [[10., 100., 20.], [10., 100., 5.]])

    def test_one_move_when_z_stays_or_only_z_changes(self):
        th = Th([60., 60., 20.])
        ml = cal_with(th)
        ml._move([10., 10., 20.], 150.)
        ml._move([10., 10., 25.], 10.)
        ml._move([10., 10., 22.], 10.)
        self.assertEqual([m[0] for m in th.moves],
                         [[10., 10., 20.], [10., 10., 25.], [10., 10., 22.]])

    def test_none_keeps_an_axis_and_numpy_is_plain(self):
        import numpy as np
        th = Th([60., 60., 2.])
        cal_with(th)._move([np.float64(10.), None, np.float64(8.)], np.float64(100.))
        self.assertEqual([m[0] for m in th.moves], [[60., 60., 8.], [10., 60., 8.]])
        self.assertIsInstance(th.moves[0][1], float)


class GcodePosition(unittest.TestCase):
    def test_resync_calls_reset_last_position(self):
        calls = []
        ml = ext.MotionCal.__new__(ext.MotionCal)
        gm = types.SimpleNamespace(reset_last_position=lambda: calls.append(1))
        ml.printer = types.SimpleNamespace(
            lookup_object=lambda n, d=None: gm if n == "gcode_move" else d)
        ml._resync_gcode()
        self.assertEqual(calls, [1])
        ml.printer = types.SimpleNamespace(lookup_object=lambda n, d=None: d)
        ml._resync_gcode()                              # no gcode_move: nothing

    def test_called_after_every_test_run_phase_run_and_excite(self):
        i = SRC.index("    def _execute_tests(")
        j = SRC.index("        return False\n", i)
        # (0.45.0: called as one of the independent clean-up steps)
        self.assertIn("self._resync_gcode", SRC[SRC.rindex("finally:", i, j):j])
        k = SRC.index("    def _phase_run_in(")
        self.assertIn("self._resync_gcode", SRC[k:SRC.index("def ", k + 30)])
        # (EXCITE: exp_tests.excite resets it in its own finally, helper E)
        ex = open(os.path.join(T.HERE, "..", "motioncal", "exp_tests.py")).read()
        self.assertIn("reset_last_position()", ex)


class WriteOrder(unittest.TestCase):
    def test_the_field_that_goes_down_first(self):
        order = ext.MotionCal._write_order
        f = ["toff", "hstrt", "hend"]
        # hstrt 0 -> 6, hend 15 -> 1: hend first (never 6 + 15)
        self.assertEqual(order(f, {"toff": 3, "hstrt": 6, "hend": 1},
                               {"toff": 3, "hstrt": 0, "hend": 15}),
                         ["toff", "hend", "hstrt"])
        # both down or both up: as given
        self.assertEqual(order(f, {"toff": 3, "hstrt": 4, "hend": 3},
                               {"toff": 3, "hstrt": 7, "hend": 7}), f)
        self.assertEqual(order(f, {"toff": 3, "hstrt": 4, "hend": 3}, {}), f)
        self.assertEqual(order(["semin", "toff"], {"semin": 0, "toff": 3}, {}),
                         ["semin", "toff"])


class Drivers(T.Base):
    FIELDS = dict(T.COOL_FIELDS, hstrt=0, hend=12, tbl=2)

    def test_apply_writes_the_lowering_field_first_and_says_what_it_is(self):
        g = T.Gcmd(stepper="stepper_x", toff=3, hstrt=5, hend=2, queue=1,
                   autotune_off=1)
        self.ml._msg = lambda gc, t: gc.respond_info(t)
        self.ml.cmd_MOTIONCAL_DRIVER_APPLY(g)
        self.assertEqual(self.ml.gcode.sent,
                         ["SET_TMC_FIELD STEPPER=stepper_x FIELD=toff VALUE=3",
                          "SET_TMC_FIELD STEPPER=stepper_x FIELD=hend VALUE=2",
                          "SET_TMC_FIELD STEPPER=stepper_x FIELD=hstrt VALUE=5"])
        self.assertTrue(any("as Klipper last sent it to the driver" in o for o in g.out))
        self.assertFalse(any("read back from the driver" in o for o in g.out))
        # Discard puts back in the safe order too: hstrt down first
        del self.ml.gcode.sent[:]
        self.ml.cmd_MOTIONCAL_DISCARD_PENDING(T.Gcmd())
        sent = self.ml.gcode.sent
        self.assertEqual(sorted(sent), sorted(
            ["SET_TMC_FIELD STEPPER=stepper_x FIELD=toff VALUE=1",
             "SET_TMC_FIELD STEPPER=stepper_x FIELD=hstrt VALUE=0",
             "SET_TMC_FIELD STEPPER=stepper_x FIELD=hend VALUE=12"]))
        self.assertLess(sent.index("SET_TMC_FIELD STEPPER=stepper_x FIELD=hstrt VALUE=0"),
                        sent.index("SET_TMC_FIELD STEPPER=stepper_x FIELD=hend VALUE=12"))

    def test_chopper_rules_of_the_chip(self):
        self.printer.objs["tmc2209 stepper_x"].fields.v["tbl"] = 1
        with self.assertRaises(T.CmdError) as cm:
            self.ml.cmd_MOTIONCAL_DRIVER_APPLY(T.Gcmd(stepper="stepper_x", toff=1,
                                                      hstrt=4, hend=3, queue=1,
                                                      autotune_off=1))
        self.assertIn("toff 1 needs tbl", str(cm.exception))
        self.assertEqual(self.ml.gcode.sent, [])

    def test_a_put_back_that_fails_is_kept_and_said(self):
        self.ml._msg = lambda gc, t: gc.respond_info(t)
        # the driver refuses hend: the write fails, and so does putting it back
        self.ml.gcode.refuse = "hend"
        with self.assertRaises(T.CmdError) as cm:
            self.ml.cmd_MOTIONCAL_DRIVER_APPLY(T.Gcmd(stepper="stepper_x", toff=3,
                                                      hstrt=5, hend=2, queue=1,
                                                      autotune_off=1))
        text = str(cm.exception)
        self.assertIn("could not put back hend", text)
        self.assertIn("NOT as it was", text)
        rows = self.ml.cfg_undo_failed()
        self.assertEqual(rows[0]["failed_key"], "driver:stepper_x")
        self.assertEqual(rows[0]["before"], {"hend": 12})
        # Discard tries again; with the driver answering it clears
        self.ml.gcode.refuse = None
        self.ml.cmd_MOTIONCAL_DISCARD_PENDING(T.Gcmd())
        self.assertEqual(self.fields("stepper_x")["hend"], 12)
        self.assertEqual(self.ml.cfg_undo_failed(), [])


class Busy(unittest.TestCase):
    def ml(self, task=None, finished=None, seq=None):
        ml = ext.MotionCal.__new__(ext.MotionCal)
        ml.info = {"kinematics": "corexy", "axes": {"x": {}, "y": {}, "z": {}}}
        th = types.SimpleNamespace(get_status=lambda t: {"homed_axes": "xyz"})
        ml._toolhead = lambda: th
        ml._now = lambda: 0.
        ml.printer = types.SimpleNamespace(lookup_object=lambda n, d=None: d,
                                           get_start_args=lambda: {})
        ml.web = types.SimpleNamespace(task=task, seq=seq, note=lambda t: None,
                                       last={"task": "run 1", "finished": finished})
        ml._msg = lambda g, t: g.respond_info(t)
        return ml

    def test_refused_while_another_runs_or_behind_one(self):
        with self.assertRaises(T.CmdError) as cm:
            self.ml(task="run 7")._guard(T.Gcmd(confirm=1))
        self.assertIn("refused while run 7 is running", str(cm.exception))
        with self.assertRaises(T.CmdError) as cm:
            self.ml(finished=time.time() - 0.5)._guard(T.Gcmd(confirm=1))
        self.assertIn("waited behind it", str(cm.exception))
        self.assertTrue(self.ml(finished=time.time() - 60.)._guard(T.Gcmd(confirm=1)))

    def test_parts_of_the_everything_sequence_pass(self):
        ml = self.ml(task="Everything", seq={"parts": [], "index": 0})
        self.assertTrue(ml._guard(T.Gcmd(confirm=1)))

    def test_test_commands_refuse_and_start_nothing(self):
        for cmd in ("cmd_MOTIONCAL_TEST_SHAPER", "cmd_MOTIONCAL_ACCEL_CHECK",
                    "cmd_MOTIONCAL_TEST_LIMITS", "cmd_MOTIONCAL_AXES_MAP",
                    "cmd_MOTIONCAL_TEST_VIBRATIONS"):
            for ml in (self.ml(task="run 7"), self.ml(finished=time.time() - 0.2)):
                started = []
                ml._execute = lambda g, tests, *a: started.append(tests)
                with self.assertRaises(T.CmdError):
                    getattr(ml, cmd)(T.Gcmd(confirm=1, axis="x"))
                self.assertEqual(started, [], cmd)
            ml = self.ml(finished=time.time() - 60.)
            started = []
            ml._execute = lambda g, tests, *a: started.append(tests)
            getattr(ml, cmd)(T.Gcmd(confirm=1, axis="x"))
            self.assertEqual(len(started), 1, cmd)

    def test_lost_steps_check_from_the_console_waited_behind(self):
        import shutil
        import test_mech_steps as S
        from motioncal.mech import steps
        w = S.World()
        self.addCleanup(shutil.rmtree, w.data_dir, True)
        w.web.last = {"task": "run 3", "finished": time.time() - 0.3}
        with self.assertRaises(S.Err) as cm:
            steps.command(w, S.Gcmd("MOTIONCAL_STEP_CHECK CONFIRM=1"))
        self.assertIn("waited behind it", str(cm.exception))
        self.assertEqual((w.moves, w.scripts), ([], []))

    def test_a_dashboard_command_is_not_taken_for_one_that_waited(self):
        class Line(T.Gcmd):
            def __init__(self, line, **kw):
                super().__init__(**kw)
                self.line = line

            def get_commandline(self):
                return self.line
        dash = "MOTIONCAL_TEST_SHAPER AXIS=X CONFIRM=1"
        just = time.time() - 0.3
        # the line the dashboard is running: passes the 2 s window
        ml = self.ml(finished=just)
        ml.web.dashboard_script = dash
        self.assertTrue(ml._guard(Line(dash, confirm=1)))
        # the same text typed on the console (no dashboard run): refused
        ml.web.dashboard_script = None
        with self.assertRaises(T.CmdError) as cm:
            ml._guard(Line(dash, confirm=1))
        self.assertIn("waited behind it", str(cm.exception))
        # another line while the dashboard runs something: refused
        ml.web.dashboard_script = dash
        with self.assertRaises(T.CmdError):
            ml._guard(Line("MOTIONCAL_TEST_BELTS CONFIRM=1", confirm=1))
        # a test that really runs refuses the dashboard's command too
        ml = self.ml(task="run 7")
        ml.web.dashboard_script = dash
        with self.assertRaises(T.CmdError) as cm:
            ml._guard(Line(dash, confirm=1))
        self.assertIn("refused while run 7 is running", str(cm.exception))

    def test_webapi_marks_only_while_it_runs_its_script(self):
        from motioncal import webapi
        seen = []
        web = types.SimpleNamespace(pending="X", after=None, note=lambda t: None)
        web.ml = types.SimpleNamespace(gcode=types.SimpleNamespace(
            run_script=lambda s: seen.append(web.dashboard_script),
            respond_info=lambda m: None))
        webapi.WebAPI._run_script(web, "MOTIONCAL_ACCEL_CHECK CONFIRM=1")
        self.assertEqual(seen, ["MOTIONCAL_ACCEL_CHECK CONFIRM=1"])
        self.assertIsNone(web.dashboard_script)

        def fail(s):
            raise RuntimeError("refused")
        web.ml.gcode.run_script = fail
        webapi.WebAPI._run_script(web, "MOTIONCAL_ACCEL_CHECK CONFIRM=1")
        self.assertIsNone(web.dashboard_script)

    def test_no_motion_commands_are_not_held_back(self):
        self.assertTrue(self.ml(task="run 7")._guard(T.Gcmd(), moves=False))


if __name__ == "__main__":
    unittest.main()
