"""An "Everything" sequence that is stopped must never report "finished"."""
import importlib.util
import os
import types
import unittest

from motioncal import webapi

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "motioncal_extra", os.path.join(HERE, "..", "klippy_extras", "motioncal.py"))
ext = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ext)


class CmdError(Exception):
    pass


class Gcmd:
    error = CmdError


def web():
    w = webapi.WebAPI.__new__(webapi.WebAPI)
    w.log, w.task, w.last, w.stage, w.frac = [], None, None, "", None
    w.stop_requested, w.started, w.pending, w.seq = False, None, None, None
    w.outer, w.span = (0., 1.), (0., 1.)
    return w


def sequence(stop_in=None, late_stop=False, verify_total=-0.9, cal_fails=False,
             accepted=True, had_table=True, has_previous=True):
    """Run _everything with stand-in stages. stop_in: the stage during which
    Stop is pressed ("checks", "calibration", "verification", "measurements")."""
    ml = ext.MotionCal.__new__(ext.MotionCal)
    ml.web = web()
    ml.phase = types.SimpleNamespace(engine=object(), error=None)
    ml.printer = types.SimpleNamespace(command_error=CmdError)
    ml._msg = lambda gcmd, text: None
    seen = []
    ml.web.phase_calls = seen
    n = [0]

    def run_id():
        n[0] += 1
        return "run%d" % n[0]

    def execute(gcmd, tests, extra=None):
        stage = "checks" if "accel" in tests else "measurements"
        ml.web.begin("run: %s" % ", ".join(tests))
        cut = stop_in == stage
        if cut:
            ml.web.stop_requested = True
        if late_stop and stage == "measurements":
            ml.web.stop_requested = True          # pressed during the analysis
        ml.web.end("stopped from the dashboard; analysing what was recorded"
                   if cut else "finished", run_id())
        return cut

    def phase_run(gcmd, kind, direct=True):
        seen.append((kind, direct))
        ml.web.begin("phase %s" % kind)
        if cal_fails and kind == "calibration":
            ml.web.end("stopped: no accelerometer", run_id())
            raise CmdError("no accelerometer")
        if stop_in == kind:
            ml.web.stop_requested = True
        ml.web.end("stopped from the dashboard" if stop_in == kind else "finished",
                   run_id())
        if kind == "calibration":
            # a calibration that accepts no point returns no profile for the motor
            return "r-" + kind, {"stepper_x": {"profile": {"p": 1} if accepted else None}}
        return "r-" + kind, {"stepper_x": {"harm": {"total": verify_total}}}
    ml._execute, ml._phase_run = execute, phase_run
    ml._phase_tables_in_use = lambda: {"stepper_x": had_table}
    ml._phase_has_previous = lambda motor: has_previous
    ml._everything(Gcmd(), ["drivers", "accel", "axes", "shaper_x", "belts", "motors"])
    return ml.web


class SequenceResult(unittest.TestCase):
    def test_uninterrupted(self):
        w = sequence()
        self.assertEqual(w.last["result"], "finished")
        self.assertIsNone(w.task)

    def test_stop_in_every_stage_is_reported(self):
        for stage, part in (("checks", "accelerometer and axes"),
                            ("calibration", "phase calibration"),
                            ("verification", "phase verification"),
                            ("measurements", "the measurements")):
            w = sequence(stop_in=stage)
            r = w.last["result"]
            self.assertTrue(r.startswith("stopped from the dashboard during " + part), (stage, r))
            self.assertNotIn("finished", r.split(";")[0])
            self.assertIsNone(w.task)                      # the sequence is closed
            self.assertFalse(w.stop_requested)

    def test_stop_in_the_last_stage_says_what_is_in_use(self):
        r = sequence(stop_in="measurements").last["result"]
        self.assertIn("completed before that: accelerometer and axes, phase calibration, phase verification", r)
        self.assertIn("phase tables: stepper_x has the new table from this run", r)
        self.assertNotIn("not verified", r)
        self.assertIn("what was recorded is kept and analysed", r)

    def test_stop_during_verification_says_tables_are_unverified(self):
        r = sequence(stop_in="verification").last["result"]
        self.assertIn("stepper_x has the new table from this run; the new ones were not verified", r)

    def test_stop_during_calibration_points_to_the_tables(self):
        r = sequence(stop_in="calibration").last["result"]
        self.assertIn("has its new table in use", r)
        self.assertIn("completed before that: accelerometer and axes", r)

    def test_stop_after_warnings_keeps_the_warnings(self):
        r = sequence(stop_in="measurements", verify_total=-0.05).last["result"]
        self.assertTrue(r.startswith("stopped from the dashboard during the measurements"))
        self.assertIn("not working", r)

    def test_warnings_without_a_stop(self):
        r = sequence(verify_total=-0.05).last["result"]
        self.assertTrue(r.startswith("finished with warnings"), r)
        r = sequence(cal_fails=True).last["result"]
        self.assertTrue(r.startswith("finished with warnings: phase calibration failed"), r)

    def test_stop_pressed_during_the_final_analysis_is_still_finished(self):
        # every measurement was made; only the analysis was running
        self.assertEqual(sequence(late_stop=True).last["result"], "finished")


class KeptProfile(unittest.TestCase):
    """A calibration that accepts no point keeps the stored table. Nothing said
    afterwards may claim a new table, or offer a restore that would undo nothing."""

    def test_new_table_that_fails_offers_restore(self):
        r = sequence(verify_total=-0.05).last["result"]
        self.assertIn("the new phase correction is not working", r)
        self.assertIn("ACTION=RESTORE", r)

    def test_kept_table_that_fails_does_not_offer_restore(self):
        r = sequence(verify_total=-0.05, accepted=False).last["result"]
        self.assertIn("accepted no point", r)
        self.assertIn("the phase correction in use is not working", r)
        self.assertNotIn("the new phase correction", r)
        self.assertNotIn("ACTION=RESTORE", r)
        self.assertIn("would not undo anything from this run", r)

    def test_kept_table_that_verifies_is_still_reported_as_kept(self):
        r = sequence(accepted=False).last["result"]
        self.assertTrue(r.startswith("finished with warnings"), r)
        self.assertIn("the phase table that was already stored stays in use", r)
        self.assertNotIn("not working", r)

    def test_new_table_with_nothing_to_restore(self):
        r = sequence(verify_total=-0.05, has_previous=False).last["result"]
        self.assertIn("no earlier table to go back to", r)
        self.assertNotIn("ACTION=RESTORE", r)

    def test_nothing_accepted_and_nothing_stored(self):
        r = sequence(accepted=False, had_table=False).last["result"]
        self.assertIn("runs without phase correction", r)

    def test_unmeasured_verification_is_inconclusive_not_failed(self):
        r = sequence(verify_total=None).last["result"]
        self.assertIn("is not known", r)
        self.assertNotIn("not working", r); self.assertNotIn("RESTORE", r)

    def test_stop_after_a_kept_table_says_kept(self):
        r = sequence(stop_in="measurements", accepted=False).last["result"]
        self.assertIn("stepper_x kept the table it had", r)
        self.assertNotIn("new table from this run", r)
        self.assertNotIn("not verified", r)


class PhaseSensorInSequence(unittest.TestCase):
    def test_sequence_phase_runs_are_not_direct(self):
        # inside Everything, CHIP lists the sensors of the other tests; the
        # phase runs must be told so (they then follow PHASE_CHIP or the table)
        w = sequence()
        self.assertEqual(w.phase_calls, [("calibration", False),
                                         ("verification", False)])


if __name__ == "__main__":
    unittest.main()
