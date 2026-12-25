"""0.44.1 (helper E, review R2-4): TUNE_DRIVER when putting the chopper
fields back fails: said ("NOT restored"), kept in the recovery list (through
MotionCal's own _driver_put_back), and no further motor is tested.

This file may be distributed under the terms of the GNU GPLv3 license."""
import os
import sys
import types
import unittest
from unittest import mock

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))

from motioncal import exp_tests, kinematics              # noqa: E402


class F:
    def __init__(self):
        self.v = {"toff": 3, "hstrt": 5, "hend": 0, "tbl": 2, "chm": 0}

    def lookup_register(self, f, d=None): return "CHOPCONF" if f in self.v else d
    def get_field(self, f): return self.v[f]


class Gc:
    p = {"CANDIDATES": "4:2:3/3:5:0", "STEPPER": "stepper_x,stepper_y"}
    def get(self, k, d=None): return self.p.get(k, d)
    def get_float(self, k, d=None, **kw): return d
    def get_int(self, k, d=None, **kw): return d


def rig(with_put_back):
    fields = {"stepper_x": F(), "stepper_y": F()}
    state = {"fail": False}
    sent, surveyed, msgs, undo = [], [], [], []

    class G:
        def run_script_from_command(self, line):
            kv = dict(x.split("=") for x in line.split()[1:])
            if state["fail"] and kv["STEPPER"] == "stepper_x" and kv["FIELD"] == "hend":
                raise Exception("Unable to write tmc uart 'stepper_x' register CHOPCONF")
            fields[kv["STEPPER"]].v[kv["FIELD"]] = int(kv["VALUE"])
            sent.append(line)

    def survey(gcmd, run_dir, center, name, *a, **k):
        surveyed.append(name)
        if name == "stepper_x" and surveyed.count("stepper_x") == 4:
            state["fail"] = True          # from now on the hend write fails

    stp = [types.SimpleNamespace(get_name=lambda: "stepper_x"),
           types.SimpleNamespace(get_name=lambda: "stepper_y")]
    th = types.SimpleNamespace(
        get_kinematics=lambda: types.SimpleNamespace(get_steppers=lambda: stp),
        wait_moves=lambda: None)
    ml = types.SimpleNamespace(
        _motor_names=lambda g: ["stepper_x", "stepper_y"], _toolhead=lambda: th,
        _cfg_limits=lambda: (300., 5000.), survey_accel=3000., _chips=lambda g: [],
        phase=types.SimpleNamespace(engine=None),
        info={"steppers": {n: {"driver": {"section": "tmc2209 " + n, "type": "tmc2209"}}
                           for n in fields}},
        printer=types.SimpleNamespace(lookup_object=lambda n, d=None: types.SimpleNamespace(
            fields=fields[n.split()[1]])),
        has_enable_pin=lambda n: True, _stop_point=lambda: None,
        web=types.SimpleNamespace(progress=lambda *a: None), _survey_motor=survey,
        gcode=G(), _msg=lambda g, t: msgs.append(t))
    if with_put_back:
        def put_back(name, before, flds):
            failed = {}
            for f in flds:
                try:
                    ml.gcode.run_script_from_command(
                        "SET_TMC_FIELD STEPPER=%s FIELD=%s VALUE=%d" % (name, f, before[f]))
                except Exception:
                    failed[f] = before[f]
            if not failed:
                return ""
            undo.append({"key": "driver:" + name, "before": failed})
            return " %s: could not put back hend, so the driver is NOT as it was" % name
        ml._driver_put_back = put_back
    return ml, fields, surveyed, msgs, undo


class TuneRestore(unittest.TestCase):
    def go(self, with_put_back):
        ml, fields, surveyed, msgs, undo = rig(with_put_back)
        meta = {"errors": []}
        with mock.patch.object(kinematics, "gradients_from", lambda st, c: {}), \
                mock.patch.object(kinematics, "motor_direction", lambda g, n: (1, 0)):
            with self.assertRaises(exp_tests.ExpError) as c:
                exp_tests.tune(ml, Gc(), "/tmp", [0, 0, 0], meta)
        return c.exception, ml, fields, surveyed, msgs, undo, meta

    def test_recorded_said_and_no_further_motor(self):
        err, ml, fields, surveyed, msgs, undo, meta = self.go(True)
        self.assertIn("NOT restored", str(err))
        self.assertIn("No further motor was tested", str(err))
        self.assertNotIn("stepper_y", surveyed)
        self.assertEqual(undo, [{"key": "driver:stepper_x", "before": {"hend": 0}}])
        self.assertTrue(any("NOT restored" in m for m in msgs))
        self.assertFalse(any("restored to toff" in m and "NOT" not in m for m in msgs))
        self.assertTrue(meta["errors"])

    def test_without_the_recovery_helper(self):
        err, ml, fields, surveyed, msgs, undo, meta = self.go(False)
        self.assertIn("hend could not be put back", str(err))
        self.assertNotIn("stepper_y", surveyed)

    def test_a_clean_put_back_goes_on(self):
        ml, fields, surveyed, msgs, undo = rig(True)
        meta = {"errors": []}
        Gc.p = dict(Gc.p)
        with mock.patch.object(kinematics, "gradients_from", lambda st, c: {}), \
                mock.patch.object(kinematics, "motor_direction", lambda g, n: (1, 0)):
            # never fails: survey does not arm it when counting differently
            ml._survey_motor = lambda *a, **k: surveyed.append(a[3])
            exp_tests.tune(ml, Gc(), "/tmp", [0, 0, 0], meta)
        self.assertIn("stepper_y", surveyed)
        self.assertEqual(fields["stepper_x"].v["hend"], 0)
        self.assertEqual(undo, [])


if __name__ == "__main__":
    unittest.main()
