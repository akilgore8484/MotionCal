"""0.44.1 helper A, reviewer R2 and R4-1 items (klippy_extras/motioncal.py).

R2-1 Save compares every waiting item with what the printer runs now, so a
     try from another card (DRIVER_SET) or a later merge cannot slip a stale
     value into printer.cfg; KEEP_QUEUED=1 still saves the waiting values.
R2-2 With TMC autotune switched off, values that were only tried are not
     saved as "what autotune set".
R2-3 A second failed put-back on the same driver merges with the first; the
     oldest value of each field is the one to go back to.
R2-7 Wording: toff of a driver without an enable pin; a refused change whose
     undo failed; a Save refusal with an empty list is written down.
R4-1 A drag map stopped by a fault still gets its results before the error.

This file may be distributed under the terms of the GNU GPLv3 license."""
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import test_0441_A_pending as P                      # noqa: E402
from motioncal import cfgsave                        # noqa: E402

T = P.T
Gcmd = P.Gcmd


Base = P.Fakes                       # the stand-ins, without the tests


class Stale(Base):
    FIELDS = dict(T.COOL_FIELDS, toff=3, tbl=2)
    AUTOTUNE = False

    def sets(self):
        return {(s, o): v for s, o, v in self.cfg.sets}

    def test_r2_1_a_try_from_the_drivers_tab_is_caught(self):
        ml = self.ml
        ml.cmd_MOTIONCAL_DRIVER_APPLY(Gcmd(stepper="stepper_x", toff=8, hstrt=4,
                                           hend=3, queue=1))
        T.dr.cmd_set(ml, Gcmd(stepper="stepper_x", confirm=1))      # a try
        self.assertNotEqual(self.fields("stepper_x")["toff"], 8)
        ml._pending_cache = None
        self.assertIn("toff 8", ml.cfg_pending()[0]["live_differs"]["queued"])
        with self.assertRaises(T.CmdError) as cm:
            ml.cmd_MOTIONCAL_SAVE_PENDING(Gcmd())
        self.assertIn("stepper_x driver: toff 8", str(cm.exception))
        self.assertFalse(self.saved())
        self.assertEqual(cfgsave.load(ml.data_dir)["state"], cfgsave.FAILED)
        ml.cmd_MOTIONCAL_SAVE_PENDING(Gcmd(keep_queued=1))
        self.assertEqual(self.sets()[("tmc2209 stepper_x", "driver_toff")], "8")

    def test_r2_1_a_merge_does_not_lose_it(self):
        ml = self.ml
        ml.cmd_MOTIONCAL_DRIVER_APPLY(Gcmd(stepper="stepper_x", toff=8, hstrt=4,
                                           hend=3, queue=1))
        ml.cmd_MOTIONCAL_DRIVER_APPLY(Gcmd(stepper="stepper_x", toff=5, hstrt=4,
                                           hend=3))                  # temporary
        T.dr.cmd_set(ml, Gcmd(stepper="stepper_x", confirm=1, queue=1))  # semin only
        self.assertNotIn("live_differs", self.pending()[0])          # mark gone...
        with self.assertRaises(T.CmdError) as cm:                     # ...still caught
            ml.cmd_MOTIONCAL_SAVE_PENDING(Gcmd())
        self.assertIn("toff 8 waiting, toff 5 in use", str(cm.exception))
        self.assertFalse(self.saved())

    def test_r2_1_matching_values_save_as_before(self):
        ml = self.ml
        ml.cmd_MOTIONCAL_DRIVER_APPLY(Gcmd(stepper="stepper_x", toff=8, hstrt=4,
                                           hend=3, queue=1))
        ml.cmd_MOTIONCAL_LIMITS_APPLY(Gcmd(accel=6000, queue=1))
        ml._pending_cache = None
        self.assertFalse(any("live_differs" in r for r in ml.cfg_pending()))
        ml.cmd_MOTIONCAL_SAVE_PENDING(Gcmd())
        self.assertTrue(self.saved())

    def test_r2_1_not_compared_for_the_page_while_a_test_runs(self):
        ml = self.ml
        ml.cmd_MOTIONCAL_LIMITS_APPLY(Gcmd(accel=6000, queue=1))
        self.th.acc = 2000.                  # a test lowered it for a while
        ml.web.task = "run 1"
        ml._pending_cache = None
        self.assertNotIn("live_differs", ml.cfg_pending()[0])
        ml.web.task = None
        ml._pending_cache = None
        self.assertEqual(ml.cfg_pending()[0]["live_differs"]["live"], "2000 mm/s^2")

    # ---- R2-3
    def test_r2_3_second_failure_on_the_same_driver_merges(self):
        ml = self.ml
        T.dr.cmd_set(ml, Gcmd(stepper="stepper_x", confirm=1, queue=1))
        ml.gcode.refuse = "semin"
        with self.assertRaises(T.CmdError):
            ml.cmd_MOTIONCAL_DISCARD_PENDING(Gcmd())
        self.assertEqual(ml._undo_failed[0]["before"], {"semin": 2})
        ml.gcode.refuse = "hend"
        with self.assertRaises(T.CmdError) as cm:
            ml.cmd_MOTIONCAL_DRIVER_APPLY(Gcmd(stepper="stepper_x", toff=4, hstrt=4,
                                               hend=3))
        # R2-7: one true sentence, with full stops
        text = str(cm.exception)
        self.assertIn("NOT set as asked, and NOT all put back", text)
        self.assertNotIn("NOT changed", text)
        self.assertIn("could not put back hend (field refused). So the driver", text)
        self.assertEqual(len(ml._undo_failed), 1)
        self.assertEqual(ml._undo_failed[0]["before"]["semin"], 2)
        self.assertIn("hend", ml._undo_failed[0]["before"])
        with self.assertRaises(T.CmdError):
            ml.cmd_MOTIONCAL_SAVE_PENDING(Gcmd())
        ml.gcode.refuse = None
        ml.cmd_MOTIONCAL_DISCARD_PENDING(Gcmd())
        self.assertEqual(self.fields("stepper_x")["semin"], 2)        # really back
        self.assertEqual(ml._undo_failed, [])

    def test_r2_3_discard_failing_twice_on_one_driver_is_one_row(self):
        ml = self.ml
        T.dr.cmd_set(ml, Gcmd(stepper="stepper_x", confirm=1, queue=1))
        ml.gcode.refuse = "semin"
        with self.assertRaises(T.CmdError):
            ml.cmd_MOTIONCAL_DISCARD_PENDING(Gcmd())
        T.dr.cmd_set(ml, Gcmd(stepper="stepper_x", confirm=1, queue=1))
        with self.assertRaises(T.CmdError):
            ml.cmd_MOTIONCAL_DISCARD_PENDING(Gcmd())
        ml._pending_cache = None
        self.assertEqual([r["failed_key"] for r in ml.cfg_pending()], ["driver:stepper_x"])

    # ---- R2-7
    def test_r2_7_empty_list_refusal_is_written_down(self):
        ml = self.ml
        T.dr.cmd_set(ml, Gcmd(stepper="stepper_x", confirm=1, queue=1))
        ml.gcode.refuse = "semin"
        with self.assertRaises(T.CmdError):
            ml.cmd_MOTIONCAL_DISCARD_PENDING(Gcmd())
        with self.assertRaises(T.CmdError):
            ml.cmd_MOTIONCAL_SAVE_PENDING(Gcmd(req="r9"))
        rec = cfgsave.load(ml.data_dir)
        self.assertEqual((rec["state"], rec["req"]), (cfgsave.FAILED, "r9"))
        self.assertIn("could not be put back", rec["message"])

    def test_r2_7_toff_without_enable_pin_is_said(self):
        ml = self.ml
        ml.has_enable_pin = lambda name: False
        g = Gcmd(stepper="stepper_x", toff=5, hstrt=2, hend=3, queue=1)
        ml.cmd_MOTIONCAL_DRIVER_APPLY(g)
        self.assertTrue(any("toff 5 is saved only and applies after the restart" in o
                            for o in g.out))
        self.assertEqual(self.fields("stepper_x")["toff"], 3)        # not written


class Autotune(Base):
    FIELDS = dict(T.COOL_FIELDS, toff=3, tbl=2)
    AUTOTUNE = True

    def driver_sets(self):
        return {o: v for s, o, v in self.cfg.sets if s == "tmc2209 stepper_x"}

    def test_r2_2_try_after_the_queue(self):
        ml = self.ml
        T.dr.cmd_set(ml, Gcmd(stepper="stepper_x", confirm=1, queue=1, autotune_off=1))
        ml.cmd_MOTIONCAL_DRIVER_APPLY(Gcmd(stepper="stepper_x", toff=4, hstrt=6, hend=2))
        with self.assertRaises(T.CmdError) as cm:
            ml.cmd_MOTIONCAL_SAVE_PENDING(Gcmd())
        self.assertIn("only to try them", str(cm.exception))
        self.assertIn("hstrt 6 (it was 7)", str(cm.exception))
        self.assertFalse(self.saved())
        # KEEP_QUEUED: the waiting values, and the tried ones are NOT saved
        ml.cmd_MOTIONCAL_SAVE_PENDING(Gcmd(keep_queued=1))
        s = self.driver_sets()
        self.assertNotEqual(s.get("driver_hstrt"), "6")
        self.assertNotEqual(s.get("driver_hend"), "2")

    def test_r2_2_try_before_the_queue(self):
        ml = self.ml
        ml.cmd_MOTIONCAL_DRIVER_APPLY(Gcmd(stepper="stepper_x", toff=4, hstrt=6, hend=2))
        T.dr.cmd_set(ml, Gcmd(stepper="stepper_x", confirm=1, queue=1, autotune_off=1))
        with self.assertRaises(T.CmdError) as cm:
            ml.cmd_MOTIONCAL_SAVE_PENDING(Gcmd())
        self.assertIn("hstrt 6 (it was 7)", str(cm.exception))
        self.assertFalse(self.saved())

    def test_r2_2_no_try_saves_as_before(self):
        ml = self.ml
        T.dr.cmd_set(ml, Gcmd(stepper="stepper_x", confirm=1, queue=1, autotune_off=1))
        ml.cmd_MOTIONCAL_SAVE_PENDING(Gcmd())
        self.assertTrue(self.saved())

    def test_r2_2_direct_save_after_a_try_is_refused(self):
        ml = self.ml
        ml.cmd_MOTIONCAL_DRIVER_APPLY(Gcmd(stepper="stepper_x", toff=4, hstrt=6, hend=2))
        with self.assertRaises(T.CmdError) as cm:
            T.dr.cmd_set(ml, Gcmd(stepper="stepper_x", confirm=1, save=1,
                                  autotune_off=1))
        self.assertIn("only to try them", str(cm.exception))
        self.assertFalse(self.saved())


class DragFault(unittest.TestCase):
    def ml(self, fault, analyse_fails=False):
        ml = T.ext.MotionCal.__new__(T.ext.MotionCal)
        said, analysed = [], []
        ml.web = types.SimpleNamespace(task=None, begin=lambda t: None,
                                       end=lambda r, i: said.append(("end", r)),
                                       set_span=lambda *a: None,
                                       progress=lambda *a: None, note=lambda t: None)
        ml.printer = types.SimpleNamespace(is_shutdown=lambda: False)
        ml._msg = lambda g, t: said.append(t)
        ml._save_meta = lambda d, m: None
        ml._watch_start = lambda: None
        ml._watch_stop = lambda g, m: None
        ml._memory_back = lambda: None

        def tests(gcmd, tests, run_dir, meta):
            meta["drag"] = {"fault": {"kind": "stall"}} if fault else {}
            raise RuntimeError("possible stall on stepper_x")
        ml._execute_tests = tests

        def analyse(gcmd, run_dir):
            if analyse_fails:
                raise ValueError("bad data")
            analysed.append(run_dir)
        ml._analyze = analyse
        return ml, said, analysed

    def go(self, ml):
        meta = {"run_id": "r1", "warnings": []}
        with self.assertRaises(RuntimeError) as cm:
            ml._execute_run_in(T.Gcmd(), ["drag"], None, "/runs/r1", meta)
        self.assertIn("possible stall", str(cm.exception))      # the fault, as before

    def test_r4_1_a_faulted_drag_map_is_analysed_then_raises(self):
        ml, said, analysed = self.ml(True)
        self.go(ml)
        self.assertEqual(analysed, ["/runs/r1"])
        self.assertIn(("end", "stopped: possible stall on stepper_x"), said)

    def test_r4_1_an_analysis_error_does_not_hide_the_fault(self):
        ml, said, analysed = self.ml(True, analyse_fails=True)
        self.go(ml)
        self.assertTrue(any("could not be worked out" in s for s in said
                            if isinstance(s, str)))

    def test_r4_1_other_failures_are_not_analysed(self):
        ml, said, analysed = self.ml(False)
        self.go(ml)
        self.assertEqual(analysed, [])


if __name__ == "__main__":
    unittest.main()
