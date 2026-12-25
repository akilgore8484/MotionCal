"""0.44.1 (helper E, review R2-2, R2-5, R2-8): the Use… commands of the
StealthChop, homing and extruder tests.

R2-5: a failed STEALTH_APPLY / HOMING_APPLY / EXTRUDER_APPLY puts back what
it wrote; what cannot go back is kept in MotionCal's recovery list (Save
refused, Discard retries) and said.
R2-8: STEALTH_APPLY refuses while PWM_AUTOSCALE or PWM_AUTOGRAD is off.
R2-2: tries and kept changes are told to the Klipper object
(_driver_tried / _driver_queued), and the extruder's autotune-off save
refuses when a try changed the other fields.

This file may be distributed under the terms of the GNU GPLv3 license."""
import os
import shutil
import sys
import tempfile
import types
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

from motioncal import exp_stealth as es, exp_homing as hm, exp_extruder as ex  # noqa
from motioncal import cfgsave                                                 # noqa
import test_stealth as TS                                                     # noqa
import test_homing as TH                                                      # noqa
import test_extruder_tests as TX                                              # noqa


class CmdError(Exception):
    pass


class F:
    def __init__(self):
        self.v = {"pwm_ofs": 30, "pwm_grad": 0, "pwm_autoscale": 1, "pwm_autograd": 1}

    def lookup_register(self, f, d=None): return "PWMCONF" if f in self.v else d
    def get_field(self, f): return self.v[f]


class Gc:
    error = CmdError

    def __init__(self, **p): self.p = {k.upper(): str(v) for k, v in p.items()}
    def get(self, k, d=None): return self.p.get(k, d)
    def get_int(self, k, d=None, **kw): return int(self.p[k]) if k in self.p else d


def stealth_rig(refuse, once=False):
    """refuse: set of (stepper, field) writes that fail (once: only the
    first time); Klipper's record takes the value first (as the firmware
    does), then the write fails."""
    objs = {"stepper_x": types.SimpleNamespace(fields=F()),
            "stepper_y": types.SimpleNamespace(fields=F())}
    tried, queued = [], []

    class G:
        def run_script_from_command(self, line):
            kv = dict(x.split("=") for x in line.split()[1:])
            objs[kv["STEPPER"]].fields.v[kv["FIELD"]] = int(kv["VALUE"])
            if (kv["STEPPER"], kv["FIELD"]) in refuse:
                if once:
                    refuse.discard((kv["STEPPER"], kv["FIELD"]))
                raise CmdError("Unable to write tmc spi register PWMCONF")
    d = tempfile.mkdtemp()
    ml = types.SimpleNamespace(
        _apply_guard=lambda g: None, data_dir=d, gcode=G(), msgs=[],
        _driver_tried=lambda n, b, f: tried.append((n, b, f)),
        _driver_queued=lambda n, now, f: queued.append((n, now, f)))
    ml._msg = lambda g, t: ml.msgs.append(t)
    return ml, objs, tried, queued, d


class StealthApply(unittest.TestCase):
    def setUp(self):
        self._pre = es._save_precheck

    def tearDown(self):
        es._save_precheck = self._pre

    def run_apply(self, refuse, steppers="stepper_x,stepper_y", once=False):
        ml, objs, tried, queued, d = stealth_rig(refuse, once)
        self.addCleanup(shutil.rmtree, d, True)
        es._save_precheck = lambda ml_, n, w: ("tmc5160 " + n, objs[n])
        err = None
        try:
            es.apply(ml, Gc(stepper=steppers, pwm_ofs=60, pwm_grad=40))
        except CmdError as e:
            err = str(e)
        return ml, objs, err, tried, queued

    def test_second_motor_refused_first_goes_back(self):
        ml, objs, err, *_ = self.run_apply({("stepper_y", "pwm_ofs")}, once=True)
        self.assertIn("NOT changed", err)
        self.assertEqual(objs["stepper_x"].fields.v["pwm_ofs"], 30)
        self.assertEqual(objs["stepper_x"].fields.v["pwm_grad"], 0)
        self.assertEqual(objs["stepper_y"].fields.v["pwm_ofs"], 30)   # put back
        self.assertIn("put back", err)
        self.assertFalse(getattr(ml, "_undo_failed", None))

    def test_a_put_back_that_fails_is_recorded(self):
        # the write of pwm_grad fails, and so does every later write of it
        ml, objs, err, *_ = self.run_apply({("stepper_x", "pwm_grad")}, "stepper_x")
        self.assertIn("could not be put back", err)
        self.assertIn("Save is refused", err)
        lst = ml._undo_failed
        self.assertEqual(len(lst), 1)
        self.assertEqual(lst[0]["key"], "stealth:stepper_x")
        self.assertEqual(lst[0]["item"]["kind"], "stealth")
        self.assertEqual(lst[0]["item"]["before"]["pwm_grad"], 0)
        self.assertEqual(objs["stepper_x"].fields.v["pwm_ofs"], 30)    # this one went back

    def test_tries_and_kept_changes_are_told(self):
        ml, objs, err, tried, queued = self.run_apply(set(), "stepper_x")
        self.assertIsNone(err)
        self.assertEqual(tried, [("stepper_x", {"pwm_ofs": 30, "pwm_grad": 0},
                                  ["pwm_ofs", "pwm_grad"])])
        self.assertEqual(queued, [])


class StealthAutoscaleOff(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_refused_and_nothing_written(self):
        for f in ("pwm_autoscale", "pwm_autograd"):
            ml = TS.ML(self.dir)
            ml.drivers["stepper_z"].fields.set_field(f, 0)
            with self.assertRaises(TS.Gcmd.error) as c:
                es.apply(ml, TS.Gcmd(STEPPER="stepper_z", PWM_OFS=200, PWM_GRAD=27))
            self.assertIn("driver_" + f.upper(), str(c.exception))
            self.assertIn("nothing changed", str(c.exception))
            self.assertEqual(ml.scripts, [])

    def test_on_is_accepted(self):
        ml = TS.ML(self.dir)
        es.apply(ml, TS.Gcmd(STEPPER="stepper_z", PWM_OFS=41, PWM_GRAD=27))
        self.assertTrue(ml.scripts)


class HomingApply(unittest.TestCase):
    def setUp(self):
        self.ml = TH.ML(TH.voron02(), TH.info(steps=400))
        self.addCleanup(self.ml.close)

    def test_a_refused_write_is_put_back(self):
        ml = self.ml
        orig = ml.gcode.run_script_from_command
        n = {"k": 0}

        def once(script):
            if script.startswith("SET_TMC_FIELD"):
                n["k"] += 1
                if n["k"] == 1:
                    ml.tmc.fields.vals["sgthrs"] = 80      # recorded, then refused
                    raise TH.Err("refused")
            return orig(script)
        ml.gcode.run_script_from_command = once
        with self.assertRaises(TH.Err) as c:
            hm.apply(ml, TH.Gcmd("MOTIONCAL_HOMING_APPLY AXIS=X VALUE=80"))
        self.assertIn("The earlier value 90 was put back", str(c.exception))
        self.assertEqual(ml.tmc.fields.vals["sgthrs"], 90)

    def test_a_put_back_that_fails_is_recorded(self):
        ml = self.ml
        ml.refuse_field = True
        with self.assertRaises(TH.Err) as c:
            hm.apply(ml, TH.Gcmd("MOTIONCAL_HOMING_APPLY AXIS=X VALUE=80"))
        self.assertIn("could not be put back", str(c.exception))
        e = ml._undo_failed[0]
        self.assertEqual((e["key"], e["kind"]), ("homing:stepper_x", "homing"))
        self.assertEqual(e["item"]["before"], 90)
        self.assertEqual(e["item"]["field"], "sgthrs")
        # Discard's put-back of that kind takes the item as it is
        ml.refuse_field = False
        hm.pending_discard(ml, e["item"])
        self.assertEqual(ml.tmc.fields.vals["sgthrs"], 90)


class ExtruderApply(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="mcext")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.ml = TX.ML(self.dir)
        self._apply_state, self._put = ex.apply_state, ex._put

    def tearDown(self):
        ex.apply_state, ex._put = self._apply_state, self._put

    def test_a_failed_set_back_is_recorded(self):
        def refuse(*a, **k):
            raise ex.ExtruderError("the driver did not take it")

        def no_put(*a, **k):
            raise ValueError("the extruder driver is not back to what it was: hstrt is 2")
        ex.apply_state, ex._put = refuse, no_put
        with self.assertRaises(TX.Gcmd.error) as c:
            ex.apply(self.ml, TX.Gcmd(hstrt=2, hend=3))
        self.assertIn("Setting the driver back failed too", str(c.exception))
        self.assertIn("Save is refused", str(c.exception))
        e = self.ml._undo_failed[0]
        self.assertEqual((e["key"], e["kind"]), ("extruder", "extruder"))
        self.assertEqual(e["item"]["kind"], "extruder")
        self.assertTrue(e["item"]["before"])

    def test_a_try_is_told(self):
        tried = []
        self.ml._driver_tried = lambda n, b, f: tried.append((n, b, f))
        ex.apply(self.ml, TX.Gcmd(hstrt=2, hend=3))
        self.assertEqual(tried[0][0], "extruder")
        self.assertEqual(sorted(tried[0][2]), ["hend", "hstrt"])

    def test_autotune_off_save_refused_after_a_try(self):
        item = {"values": {"hstrt": 2}, "autotune_off": True}
        self.ml._autotune_stale = lambda i: ["these were changed only to try them: hend 9 (it was 3)"]
        old = ex._save_precheck
        ex._save_precheck = lambda *a, **k: ("tmc2209 extruder", self.ml.driver,
                                             [("printer.cfg", 1, 2)], True, None)
        self.addCleanup(setattr, ex, "_save_precheck", old)
        self.ml._live_driver = lambda fields, sec: {}
        with self.assertRaises(ValueError) as c:
            ex.commit(self.ml, item)
        self.assertIn("changed only to try them", str(c.exception))


class ExtruderTuneRestore(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="mcext")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self._restore = ex.restore

    def tearDown(self):
        ex.restore = self._restore

    def test_a_tune_that_cannot_put_back_is_recorded(self):
        ml = TX.ML(self.dir)
        real = self._restore

        def half(*a, **k):
            real(*a, **k)
            return ["irun is 25, was 27"], "Klipper's record", None
        ex.restore = half
        with self.assertRaises(ex.ExtruderError):
            ex.run_tune(ml, TX.Gcmd(flows="6,14", hold=0.6, stages="chopper"),
                        self.dir, [0, 0, 0], TX.new_meta())
        e = ml._undo_failed[0]
        self.assertEqual((e["key"], e["item"]["kind"]), ("extruder", "extruder"))
        self.assertIn("irun is 25", e["reason"])


class Recovery(unittest.TestCase):
    def test_same_key_keeps_the_earlier_before(self):
        ml = types.SimpleNamespace()
        es.note_undo_failed(ml, "stealth:x", "stealth", "t",
                            {"kind": "stealth", "before": {"pwm_ofs": 30}}, "a")
        es.note_undo_failed(ml, "stealth:x", "stealth", "t",
                            {"kind": "stealth", "before": {"pwm_ofs": 60, "pwm_grad": 0}}, "b")
        self.assertEqual(len(ml._undo_failed), 1)
        self.assertEqual(ml._undo_failed[0]["item"]["before"], {"pwm_ofs": 30, "pwm_grad": 0})


if __name__ == "__main__":
    unittest.main()
