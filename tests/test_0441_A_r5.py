"""0.44.1 helper A, reviewer R5 items.

R5-2 MOTIONCAL_STEP_CHECK IN_PRINT=1 with nan/inf in any parameter answers
     with a message (an error from a line of the print file ends the print);
     every other command is still refused by the wrapper.
R5-3 Any MotionCal command that held Klipper for a second or more arms the
     "waited behind" window, not only test runs (the dashboard stays exempt).
R5-4 No "MotionCal: MotionCal ..." and no ".." before "Raw data".

This file may be distributed under the terms of the GNU GPLv3 license."""
import os
import shutil
import sys
import time
import types
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from motioncal import exp_stealth, incsave           # noqa: E402
from motioncal.mech import steps                     # noqa: E402
import test_mech_steps as S                          # noqa: E402
import test_0440_A_catchall as C                     # noqa: E402


class Line(S.Gcmd):
    """The stand-in G-code command with Klipper's parameter dictionary."""
    def get_command(self):
        return self.line.split()[0]

    def get_command_parameters(self):
        return dict(self.params)


class InPrintNonFinite(unittest.TestCase):
    def world(self, printing=True):
        w = S.World()
        self.addCleanup(shutil.rmtree, w.data_dir, True)
        if printing:
            w.print_file("G1 X10 Y10 E0.5\n" + S.END)
        return w

    def test_nan_and_inf_are_a_message_in_a_print(self):
        for opt in ("Z_HOP=nan", "Z_HOP=inf", "TOLERANCE=inf", "TOLERANCE=nan",
                    "TRAVEL_SPEED=nan", "TRAVEL_SPEED=inf"):
            w = self.world()
            steps.command(w, Line("MOTIONCAL_STEP_CHECK IN_PRINT=1 " + opt))   # no raise
            self.assertIn("is not a usable number", w.said[-1], opt)
            self.assertIn("print goes on", w.said[-1], opt)
            self.assertEqual((w.moves, w.scripts, w.executed), ([], [], []), opt)

    def test_also_in_an_end_macro_with_no_print(self):
        w = self.world(printing=False)
        steps.command(w, Line("MOTIONCAL_STEP_CHECK IN_PRINT=1 CONFIRM=1 Z_HOP=nan"))
        self.assertIn("is not a usable number", w.said[-1])
        self.assertIn("macro goes on", w.said[-1])
        self.assertEqual((w.moves, w.scripts), ([], []))

    def test_options_refuse_nan_even_without_the_dictionary(self):
        with self.assertRaises(S.Err):
            steps._options(S.Gcmd("MOTIONCAL_STEP_CHECK Z_HOP=nan"))

    def test_the_wrapper_leaves_only_that_line_to_the_check(self):
        ran = []
        w = C.saver().wrap(lambda g: ran.append(g))
        w(C.Gcmd("MOTIONCAL_STEP_CHECK", IN_PRINT="1", Z_HOP="nan"))
        self.assertEqual(len(ran), 1)
        for g in (C.Gcmd("MOTIONCAL_STEP_CHECK", Z_HOP="nan", CONFIRM="1"),
                  C.Gcmd("MOTIONCAL_STEP_CHECK", IN_PRINT="0", Z_HOP="nan"),
                  C.Gcmd("MOTIONCAL_TEST_SHAPER", IN_PRINT="1", FREQ_END="inf")):
            with self.assertRaises(C.CmdError) as cm:
                w(g)
            self.assertIn("is not a usable number", str(cm.exception))
        self.assertEqual(len(ran), 1)


class LongCommands(unittest.TestCase):
    def saver(self, web):
        ml = types.SimpleNamespace(printer=types.SimpleNamespace(
            command_error=C.CmdError), web=web)
        return incsave.IncludeSaver(ml)

    def test_a_long_command_arms_the_window(self):
        web = types.SimpleNamespace(task=None, last={})
        sv = self.saver(web)
        sv.LONG_COMMAND = 0.05
        sv.wrap(lambda g: time.sleep(0.1))(C.Gcmd("MOTIONCAL_ANALYZE"))
        self.assertEqual(web.last_long["task"], "MOTIONCAL_ANALYZE")
        ml = types.SimpleNamespace(web=web, printer=types.SimpleNamespace(
            get_start_args=lambda: {}))
        g = Line("MOTIONCAL_TEST_SHAPER CONFIRM=1")
        with self.assertRaises(S.Err) as cm:
            exp_stealth.refuse_if_busy(ml, g)
        self.assertIn("MOTIONCAL_ANALYZE was still running and waited behind it",
                      str(cm.exception))
        # the dashboard's own line stays exempt
        web.dashboard_script = "MOTIONCAL_TEST_SHAPER CONFIRM=1"
        exp_stealth.refuse_if_busy(ml, g)
        # and after the window it goes
        web.dashboard_script = None
        exp_stealth.refuse_if_busy(ml, g, now=time.time() + 5.)

    def test_a_short_command_does_not(self):
        web = types.SimpleNamespace(task=None, last={})
        self.saver(web).wrap(lambda g: None)(C.Gcmd("MOTIONCAL_STATUS"))
        self.assertIsNone(getattr(web, "last_long", None))


class Words(unittest.TestCase):
    def test_single_prefix(self):
        self.assertEqual(incsave.single_prefix(
            "MotionCal: MotionCal could not read the X and Y offset; nothing was started"),
            "MotionCal could not read the X and Y offset; nothing was started")
        self.assertEqual(incsave.single_prefix("MotionCal: refused"), "MotionCal: refused")

    def test_the_wrapper_takes_the_second_prefix_off_errors(self):
        def f(g):
            raise g.error("MotionCal: MotionCal could not read the probe")
        with self.assertRaises(C.CmdError) as cm:
            C.saver().wrap(f)(C.Gcmd("MOTIONCAL_TEST_Z_BACKLASH"))
        self.assertEqual(str(cm.exception), "MotionCal could not read the probe")

    def test_msg_and_raw_data_sentence(self):
        import test_driver_report as T
        ml = T.ext.MotionCal.__new__(T.ext.MotionCal)
        ml.web = types.SimpleNamespace(task=None, note=lambda t: None)
        g = T.Gcmd()
        ml._msg(g, "MotionCal could not read it")
        ml._msg(g, "plain")
        self.assertEqual(g.out, ["MotionCal could not read it", "MotionCal: plain"])
        src = open(os.path.join(T.HERE, "..", "klippy_extras", "motioncal.py")).read()
        i = src.index("Raw data recorded so far is kept in %s")
        self.assertIn('str(e).rstrip(". ")', src[i:i + 120])


if __name__ == "__main__":
    unittest.main()
