# MotionCal - phase tables and CoolStep (0.40.3)
#
# A phase table is held back when the driver setup differs from the one it
# was calibrated at. semin, CoolStep's setting, is judged by whether CoolStep
# can act (motioncal/phase/coolstep.py). These tests go through the same call
# the printer makes on every step generation pass (PhaseMotor.mute_state)
# with stand-in drivers holding what the real printers held on 2026-12-22:
#
#   Voron 2.4  TMC5160 with TMC autotune: semin 2, tcoolthrs 156, thigh 7
#              (CoolStep acting above about 30 mm/s)
#   Voron 0.2  TMC2209 in SpreadCycle, semin 2 (CoolStep cannot act)
#   Mercury    TMC5160, semin 0
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import copy
import json
import os
import random
import shutil
import sys
import tempfile
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from motioncal import discovery, drivercalc                    # noqa: E402
from motioncal.phase import calibrate as cal                   # noqa: E402
from motioncal.phase import control as control_mod             # noqa: E402
from motioncal.phase import coolstep                           # noqa: E402
from motioncal.phase import engine as eng                      # noqa: E402
from motioncal.phase import report as phase_report             # noqa: E402
from motioncal.phase import runner as runner_mod               # noqa: E402
from motioncal.phase import tables                             # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))

# Klipper's default microstep table (tmc.py TMCWaveTableHelper)
MSLUT = {"mslut0": 0xAAAAB554, "mslut1": 0x4A9554AA, "mslut2": 0x24492929,
         "mslut3": 0x10104222, "mslut4": 0xFBFFFFFF, "mslut5": 0xB5BB777D,
         "mslut6": 0x49295556, "mslut7": 0x00404222, "w0": 2, "w1": 1,
         "w2": 1, "w3": 1, "x1": 128, "x2": 255, "x3": 255, "start_sin": 0,
         "start_sin90": 247}
# Voron 2.4, X: what the table's driver setup held (tests/test_drivercalc.py
# V24) plus the CoolStep registers read on 2026-12-22. semax, seup, sedn and
# seimin are TMC autotune's defaults from its README, not readings. sgt 0 is
# the homing value that printer had configured (the build contract's facts
# of 2026-12-22); sfilt 0 is Klipper's default.
V24 = dict(MSLUT, mres=4, intpol=1, toff=4, hstrt=7, hend=9, tbl=1, tpfd=3,
           chm=0, vhighchm=0, vhighfs=0, en_pwm_mode=0, tpwmthrs=1048575,
           irun=31, globalscaler=75, semin=2, multistep_filt=1,
           tcoolthrs=156, thigh=7, seimin=1, semax=4, seup=3, sedn=2,
           sgt=0, sfilt=0)
# Voron 0.2, X: a TMC2209 in SpreadCycle
V02 = dict(mres=3, intpol=1, toff=1, hstrt=7, hend=7, tbl=1, en_spreadcycle=1,
           tpwmthrs=1048575, irun=22, semin=2, multistep_filt=1, vsense=0,
           tcoolthrs=0, seimin=0, semax=0, seup=0, sedn=0)
# Mercury One.1: TMC5160 without CoolStep
MERC = dict(MSLUT, mres=3, intpol=1, toff=4, hstrt=7, hend=9, tbl=1, tpfd=3,
            chm=0, vhighchm=0, vhighfs=0, en_pwm_mode=0, tpwmthrs=1048575,
            irun=31, globalscaler=0, semin=0, multistep_filt=1,
            tcoolthrs=0, thigh=0, seimin=0, semax=0, seup=0, sedn=0,
            sgt=0, sfilt=0)
# a TMC2660 (Klipper's [tmc2660] has no speed thresholds and no en_pwm_mode)
T2660 = dict(mres=4, intpol=1, toff=4, hstrt=3, hend=3, tbl=2, chm=0, semin=2,
             vsense=1, seimin=0, semax=2, seup=0, sedn=0, sgt=0, sfilt=0)
# the fields 0.40.2 compared (engine.FINGERPRINT_FIELDS + MSLUT_FIELDS there)
FP_0402 = ("mres", "intpol", "toff", "hstrt", "hend", "tbl", "tpfd", "chm",
           "vhighchm", "vhighfs", "en_pwm_mode", "en_spreadcycle", "tpwmthrs",
           "irun", "globalscaler", "current_range", "semin", "multistep_filt",
           "vsense") + tuple(MSLUT)


def diff_0402(want, have):
    """fingerprint_diff as 0.40.2 had it (motioncal/phase/engine.py there)."""
    if want is None or have is None:
        return []
    out = []
    for k in sorted(set(want) | set(have)):
        if want.get(k) != have.get(k):
            out.append("%s: %s -> %s" % (k, want.get(k), have.get(k)))
    return out


def fp_0402(values):
    return {k: values[k] for k in FP_0402 if k in values}


class Fields:
    def __init__(self, values):
        self.values = dict(values)

    def lookup_register(self, name, default=None):
        return "REG" if name in self.values else default

    def get_field(self, name):
        return self.values[name]


class McuTmc:
    def __init__(self, freq):
        self.freq = freq

    def get_tmc_frequency(self):
        return self.freq


def driver(kind, values, phases=64, freq=12000000.):
    """A stand-in for Klipper's driver object; its class is named as
    Klipper's (TMC5160, TMC2209...)."""
    cls = type(kind.upper(), (), {})
    d = cls()
    d.fields = Fields(values)
    d.mcu_tmc = McuTmc(freq)
    d.get_phase_offset = lambda: (0, phases)
    return d


class Stepper:
    def __init__(self, step_dist):
        self.step_dist = step_dist

    def get_step_dist(self):
        return self.step_dist

    def get_trapq(self):
        return "trapq"

    def mcu_to_commanded_position(self, pos):
        return 0.


def motor(kind, values, name="stepper_x", step_dist=40.06 / (400 * 16),
          section=True):
    """A PhaseMotor without the C helper: enough for mute_state()."""
    m = object.__new__(eng.PhaseMotor)
    m.engine = types.SimpleNamespace(homing=False,
                                     toolhead_trapq=lambda: "trapq")
    m.name = name
    m.stepper = Stepper(step_dist)
    phases = 4 * (256 >> values.get("mres", 4))
    m.tmc = driver(kind, values, phases)
    m.driver_section = ("%s %s" % (kind, name)) if section else None
    m.driver_type = eng.driver_type(m.tmc, m.driver_section)
    m.profile = None
    m.attached = True
    return m


def new_table(m, meta=None):
    """A table as this version stores it for the motor's driver setup now."""
    period = m.reference()[1]
    return tables.MotorProfile(
        m.name, [2], period, {"pos": {2: [[10., .01, 0.]]}, "neg": {}},
        fingerprint=eng.driver_fingerprint(m.tmc),
        source="MotionCal calibration 20261222-200000",
        meta=dict(runner_mod._cool_meta(m), chip="adxl345", **(meta or {})))


def old_table(m, values=None):
    """A table file as 0.40.2 wrote it (MotorProfile.to_dict there): the
    compared driver fields under "fingerprint", and a meta that says nothing
    about CoolStep."""
    period = m.reference()[1]
    stored = {
        "schema": 1, "stepper": m.name, "harmonics": [1, 2, 4],
        "period_mm": period, "gain": [0.05, 3.0, 246.4, 280.0],
        "fingerprint": fp_0402(values if values is not None
                               else m.tmc.fields.values),
        "source": "MotionCal calibration 20261221-101500",
        "created": "2026-12-21 10:15:00",
        "meta": {"chip": "adxl345", "single_value": {"pos": {"1": {
            "mrad": 5.1, "deg": -58.0, "points": 9, "predicted_um": 0.02,
            "uncorrected_um": 0.05}}}},
        "series": {"neg": {"2": [[28.8, 0.012, 0.0]]},
                   "pos": {"1": [[5.0, 0.004, -0.003]],
                           "2": [[28.8, 0.012, 0.0], [173.4, 0.006, 0.0]]}}}
    return tables.MotorProfile.from_dict(json.loads(json.dumps(stored)))


def held(m, table, **changes):
    """Why the table is held back with the driver changed (None: used)."""
    m.profile = table
    before = dict(m.tmc.fields.values)
    m.tmc.fields.values.update(changes)
    try:
        return m.mute_state()
    finally:
        m.tmc.fields.values = before


class NewTables(unittest.TestCase):
    """Every row of the rule, for tables stored by this version."""

    def test_the_table_keeps_the_state_and_what_it_came_from(self):
        t = new_table(motor("tmc5160", V24))
        rec = t.meta["coolstep"]
        self.assertEqual(rec["state"], "active")
        self.assertEqual(rec["driver"], "tmc5160")
        self.assertEqual(rec["fields"], {
            "semin": 2, "tcoolthrs": 156, "thigh": 7, "tpwmthrs": 1048575,
            "en_pwm_mode": 0, "seimin": 1, "semax": 4, "seup": 3, "sedn": 2,
            "sgt": 0, "sfilt": 0})
        rec = new_table(motor("tmc2209", V02)).meta["coolstep"]
        self.assertEqual((rec["state"], rec["driver"]), ("idle", "tmc2209"))
        self.assertEqual(rec["fields"]["en_spreadcycle"], 1)
        self.assertIn("SpreadCycle", rec["why"])
        # the compared fields themselves are what 0.40.2 compared
        self.assertEqual(sorted(t.fingerprint), sorted(fp_0402(V24)))
        # and it survives the table file
        again = tables.MotorProfile.from_dict(json.loads(json.dumps(
            t.to_dict())))
        self.assertEqual(again.meta["coolstep"], t.meta["coolstep"])

    def test_unchanged_setup_is_used(self):
        for kind, values in (("tmc5160", V24), ("tmc2209", V02),
                             ("tmc5160", MERC)):
            m = motor(kind, values)
            self.assertIsNone(held(m, new_table(m)))

    # row 1: cannot act on both sides
    def test_tmc2209_spreadcycle_semin_2_to_0_is_not_a_change(self):
        m = motor("tmc2209", V02)
        t = new_table(m)
        self.assertIsNone(held(m, t, semin=0))
        self.assertIsNone(held(m, t, semin=5))
        # ... whatever threshold TMC autotune wrote: SpreadCycle decides
        self.assertIsNone(held(m, t, semin=0, tcoolthrs=73))
        m = motor("tmc2209", dict(V02, semin=0))
        self.assertIsNone(held(m, new_table(m), semin=2))

    def test_calibrated_off_and_live_semin_2_without_threshold_is_not_a_change(self):
        # TMC5160 calibrated with CoolStep off; now semin 2 but tcoolthrs 0:
        # there is no speed at which it switches on
        m = motor("tmc5160", MERC)
        t = new_table(m)
        self.assertEqual(t.meta["coolstep"]["state"], "off")
        self.assertIsNone(held(m, t, semin=2))
        # and the other way round
        m = motor("tmc5160", dict(MERC, semin=2))
        t = new_table(m)
        self.assertEqual(t.meta["coolstep"]["state"], "idle")
        self.assertIsNone(held(m, t, semin=0))
        # an empty speed window is "cannot act" too
        self.assertIsNone(held(m, t, semin=4, tcoolthrs=100, thigh=400))

    # row 2: acting on one side only
    def test_tmc5160_acting_semin_2_to_0_is_a_change(self):
        m = motor("tmc5160", V24)
        why = held(m, new_table(m), semin=0)
        self.assertEqual(why, "driver setup changed: CoolStep was acting when "
                         "this table was calibrated and is off now "
                         "(semin: 2 -> 0)")

    def test_acting_then_without_threshold_is_a_change_with_semin_the_same(self):
        m = motor("tmc5160", V24)
        why = held(m, new_table(m), tcoolthrs=0)
        self.assertEqual(why, "driver setup changed: CoolStep was acting when "
                         "this table was calibrated and cannot act now "
                         "(tcoolthrs: 156 -> 0)")

    def test_off_then_acting_is_a_change(self):
        m = motor("tmc5160", dict(V24, semin=0))
        why = held(m, new_table(m), semin=2)
        self.assertEqual(why, "driver setup changed: CoolStep was off when "
                         "this table was calibrated and is acting now "
                         "(semin: 0 -> 2)")

    def test_idle_then_acting_is_a_change_with_semin_the_same(self):
        # 0.40.2 compared semin only and would have used the table here
        m = motor("tmc5160", dict(V24, tcoolthrs=0))
        t = new_table(m)
        self.assertEqual(diff_0402(t.fingerprint, fp_0402(V24)), [])
        why = held(m, t, tcoolthrs=156)
        self.assertEqual(why, "driver setup changed: CoolStep could not act "
                         "when this table was calibrated and is acting now "
                         "(tcoolthrs: 0 -> 156)")

    def test_tmc2209_going_to_stealthchop_with_coolstep_is_a_change(self):
        m = motor("tmc2209", V02)
        why = held(m, new_table(m), en_spreadcycle=0, tpwmthrs=0,
                   tcoolthrs=500)
        self.assertEqual(why, "driver setup changed: CoolStep could not act "
                         "when this table was calibrated and is acting now "
                         "(tcoolthrs: 0 -> 500), en_spreadcycle: 1 -> 0, "
                         "tpwmthrs: 1048575 -> 0")

    # row 3: acting on both sides
    def test_acting_on_both_sides_with_semin_2_and_3_is_a_change(self):
        m = motor("tmc5160", V24)
        why = held(m, new_table(m), semin=3)
        self.assertEqual(why, "driver setup changed: CoolStep is acting with "
                         "a different setting than when this table was "
                         "calibrated (semin: 2 -> 3)")

    def test_acting_on_both_sides_and_nothing_differs_is_used(self):
        m = motor("tmc5160", V24)
        self.assertIsNone(held(m, new_table(m)))

    def test_acting_on_both_sides_other_coolstep_settings_count_too(self):
        # MotionCal's own addition to the rule (coolstep.ACTING_FIELDS)
        m = motor("tmc5160", V24)
        t = new_table(m)
        for change in ({"tcoolthrs": 300}, {"thigh": 20}, {"seimin": 0},
                       {"semax": 6}, {"seup": 1}, {"sedn": 0}):
            why = held(m, t, **change)
            self.assertIsNotNone(why, change)
            self.assertIn("CoolStep is acting with a different setting", why)
            self.assertIn("%s: %s -> %s" % (list(change)[0],
                                            V24[list(change)[0]],
                                            list(change.values())[0]), why)
        # with CoolStep unable to act those settings do nothing
        m = motor("tmc2209", V02)
        self.assertIsNone(held(m, new_table(m), tcoolthrs=300, semax=6))

    # every other field: as before
    def test_any_other_field_is_still_a_change(self):
        for kind, values in (("tmc5160", V24), ("tmc2209", V02)):
            m = motor(kind, values)
            t = new_table(m)
            for k in fp_0402(values):
                if k == "semin":
                    continue
                new = values[k] + 1
                why = held(m, t, **{k: new})
                self.assertIsNotNone(why, (kind, k))
                self.assertIn("%s: %s -> %s" % (k, values[k], new), why)

    def test_other_field_next_to_a_semin_that_does_not_count(self):
        m = motor("tmc2209", V02)
        self.assertEqual(held(m, new_table(m), semin=0, irun=20),
                         "driver setup changed: irun: 22 -> 20")

    def test_the_coolstep_sentence_comes_first(self):
        m = motor("tmc5160", V24)
        why = held(m, new_table(m), semin=0, hend=3, hstrt=5, irun=20, toff=3,
                   tbl=2)
        self.assertTrue(why.startswith("driver setup changed: CoolStep was "
                                       "acting"), why)
        self.assertIn("hend: 9 -> 3", why)

    def test_a_driver_whose_rule_was_not_read_keeps_the_number(self):
        # TMC2130: drivercalc says "unknown" for a semin above 0
        vals = dict(V24, semin=3)
        m = motor("tmc2130", vals)
        t = new_table(m)
        self.assertEqual(t.meta["coolstep"]["state"], "unknown")
        self.assertIsNone(held(m, t))
        why = held(m, t, semin=4)
        self.assertIn("CoolStep setting changed (semin: 3 -> 4)", why)
        self.assertIn("is not known", why)
        self.assertIsNotNone(held(m, t, semin=0))

    def test_tmc2660_semin_alone_decides(self):
        vals = dict(mres=4, intpol=1, toff=4, hstrt=3, hend=3, tbl=2, chm=0,
                    semin=2, vsense=1, seimin=0, semax=2, seup=0, sedn=0)
        m = motor("tmc2660", vals)
        t = new_table(m)
        self.assertEqual(t.meta["coolstep"]["state"], "active")
        self.assertIsNone(held(m, t))
        self.assertIn("is off now", held(m, t, semin=0))
        self.assertIn("different setting", held(m, t, semin=5))

    def test_a_driver_without_semin_is_as_before(self):
        vals = {k: v for k, v in V02.items()
                if k not in ("semin", "tcoolthrs", "seimin", "semax", "seup",
                             "sedn")}
        m = motor("tmc2208", vals)
        t = new_table(m)
        self.assertNotIn("coolstep", t.meta)
        self.assertIsNone(held(m, t))
        self.assertEqual(held(m, t, irun=20),
                         "driver setup changed: irun: 22 -> 20")
        # the driver was replaced by one that has semin: the raw comparison
        m.tmc.fields.values["semin"] = 0
        self.assertEqual(held(m, t), "driver setup changed: semin: None -> 0")

    def test_the_driver_type_comes_from_the_section_or_the_class(self):
        m = motor("tmc5160", V24, section=False)
        self.assertEqual(m.driver_type, "tmc5160")
        self.assertEqual(eng.driver_type(object(), "tmc2209 stepper_y"),
                         "tmc2209")
        self.assertIsNone(eng.driver_type(object()))
        # unknown type: semin above 0 is never called "cannot act"
        m.driver_type = None
        t = new_table(m)
        self.assertEqual(t.meta["coolstep"]["state"], "unknown")
        self.assertIsNotNone(held(m, t, semin=0))

    def test_a_tmc2209_whose_mode_cannot_be_read_is_not_called_idle(self):
        vals = {k: v for k, v in V02.items() if k != "en_spreadcycle"}
        self.assertEqual(coolstep.record("tmc2209", vals)["state"], "unknown")
        self.assertEqual(coolstep.record("tmc2209", dict(vals, semin=0))
                         ["state"], "off")

    def test_a_fault_in_the_rule_falls_back_to_the_number(self):
        m = motor("tmc2209", V02)
        t = new_table(m)
        real, eng._JUDGE_FAILED[:] = coolstep.judge, []
        import logging
        logging.disable(logging.CRITICAL)
        try:
            coolstep.judge = lambda *a: 1 / 0
            self.assertIsNone(held(m, t))
            self.assertEqual(held(m, t, semin=0),
                             "driver setup changed: semin: 2 -> 0")
            self.assertEqual(eng._JUDGE_FAILED, [True])
        finally:
            coolstep.judge = real
            eng._JUDGE_FAILED[:] = []
            logging.disable(logging.NOTSET)
        self.assertIsNone(held(m, t, semin=0))

    def test_no_table_setup_or_no_driver_is_as_before(self):
        self.assertEqual(eng.fingerprint_diff(None, {"semin": 2}), [])
        self.assertEqual(eng.fingerprint_diff({"semin": 2}, None), [])
        self.assertIsNone(eng.driver_fingerprint(object()))
        self.assertIsNone(eng.coolstep_record(object(), "tmc5160"))


class RecordIsChecked(unittest.TestCase):
    """A stored record is believed only when it fits the table it is in."""

    def test_a_record_that_claims_another_state_is_not_believed(self):
        m = motor("tmc5160", V24)
        t = new_table(m)
        t.meta["coolstep"] = dict(t.meta["coolstep"], state="idle")
        # falls back to the number: 2 -> 2 used, 2 -> 0 held back
        self.assertIsNone(held(m, t))
        why = held(m, t, semin=0)
        self.assertIn("CoolStep setting changed (semin: 2 -> 0)", why)

    def test_a_record_that_does_not_fit_the_compared_fields_is_not_believed(self):
        m = motor("tmc5160", dict(V24, tcoolthrs=0))
        t = new_table(m)                       # idle, semin 2
        self.assertIsNone(held(m, t, semin=0))
        for bad in ({"semin": 0}, {"en_pwm_mode": 1}, {"tpwmthrs": 5}):
            rec = copy.deepcopy(t.meta["coolstep"])
            rec["fields"].update(bad)
            rec["state"] = coolstep.state_of("tmc5160", rec["fields"])[0]
            t2 = new_table(m)
            t2.meta["coolstep"] = rec
            self.assertIsNotNone(held(m, t2, semin=0), bad)

    def test_rubbish_in_the_record_never_releases_a_table(self):
        m = motor("tmc5160", V24)
        for rec in ("off", 3, [], {}, {"state": "off"},
                    {"state": "off", "driver": "tmc5160", "fields": None},
                    {"state": "off", "driver": None, "fields": {"semin": 2}},
                    {"state": "idle", "driver": "tmc5160",
                     "fields": {"semin": "x", "tcoolthrs": 0}}):
            t = new_table(m)
            t.meta["coolstep"] = rec
            self.assertIsNone(held(m, t), rec)
            self.assertIsNotNone(held(m, t, semin=0), rec)

    def test_rebuild_and_the_store_carry_the_record(self):
        m = motor("tmc5160", V24)
        t = new_table(m)
        with open(os.path.join(HERE, "data",
                               "calibration_points_20261219_2326.json")) as f:
            result = json.load(f)["stepper_x"]
        new = cal.rebuild(t, result)
        self.assertEqual(new.meta["coolstep"], t.meta["coolstep"])
        self.assertEqual(new.fingerprint, t.fingerprint)
        tmp = tempfile.mkdtemp()
        try:
            store = tables.ProfileStore(tmp)
            store.save(t)
            back = store.load_active("stepper_x")
            self.assertEqual(back.meta["coolstep"], t.meta["coolstep"])
            self.assertIn("is off now", held(m, back, semin=0))
        finally:
            shutil.rmtree(tmp)


class OldTables(unittest.TestCase):
    """Tables stored by 0.40.2 and earlier: no CoolStep record."""

    def test_the_fixture_is_an_old_table(self):
        t = old_table(motor("tmc5160", V24))
        self.assertNotIn("coolstep", t.meta)
        self.assertNotIn("tcoolthrs", t.fingerprint)
        self.assertNotIn("thigh", t.fingerprint)
        self.assertEqual(t.fingerprint["semin"], 2)

    def test_tmc2209_spreadcycle_semin_2_to_0_is_not_a_change(self):
        # the Voron 0.2 case: 0.40.2 held the table back for this
        m = motor("tmc2209", V02)
        t = old_table(m)
        self.assertEqual(diff_0402(t.fingerprint, fp_0402(dict(V02, semin=0))),
                         ["semin: 2 -> 0"])
        self.assertIsNone(held(m, t))
        self.assertIsNone(held(m, t, semin=0))
        self.assertIsNone(held(m, t, semin=7))

    def test_tmc5160_semin_2_to_0_is_a_change(self):
        # the Voron 2.4 case: nothing stored says whether CoolStep acted
        m = motor("tmc5160", V24)
        why = held(m, old_table(m), semin=0)
        self.assertEqual(why, "driver setup changed: CoolStep setting changed "
                         "(semin: 2 -> 0); whether CoolStep was acting when "
                         "this table was calibrated was not recorded")
        # ... whatever the thresholds are now
        self.assertIsNotNone(held(m, old_table(m), semin=0, tcoolthrs=0))

    def test_tmc5160_semin_the_same_is_used_as_in_0402(self):
        m = motor("tmc5160", V24)
        t = old_table(m)
        self.assertIsNone(held(m, t))                 # acting now
        self.assertIsNone(held(m, t, tcoolthrs=0))    # cannot act now
        self.assertIsNotNone(held(m, t, semin=3))

    def test_semin_0_is_off_for_certain(self):
        m = motor("tmc5160", MERC)
        t = old_table(m)
        self.assertIsNone(held(m, t))
        # semin 2 without a threshold cannot act: not a change
        self.assertIsNone(held(m, t, semin=2))
        # with a threshold it acts: a change
        why = held(m, t, semin=2, tcoolthrs=156)
        self.assertEqual(why, "driver setup changed: CoolStep was off when "
                         "this table was calibrated and is acting now "
                         "(semin: 0 -> 2)")

    def test_tmc2209_in_stealthchop_is_not_certain(self):
        vals = dict(V02, en_spreadcycle=0, tpwmthrs=0, tcoolthrs=500)
        m = motor("tmc2209", vals)
        t = old_table(m)
        self.assertIsNone(held(m, t))
        self.assertIn("was not recorded", held(m, t, semin=0))

    def test_tmc2209_spreadcycle_then_stealthchop_is_a_change(self):
        m = motor("tmc2209", V02)
        why = held(m, old_table(m), en_spreadcycle=0, tpwmthrs=0,
                   tcoolthrs=500)
        self.assertIn("is acting now", why)
        self.assertIn("en_spreadcycle: 1 -> 0", why)

    def test_any_other_field_is_still_a_change(self):
        for kind, values in (("tmc5160", V24), ("tmc2209", V02)):
            m = motor(kind, values)
            t = old_table(m)
            for k in t.fingerprint:
                if k == "semin":
                    continue
                new = values[k] + 1
                self.assertEqual(
                    held(m, t, **{k: new}),
                    "driver setup changed: %s: %s -> %s" % (k, values[k], new),
                    (kind, k))

    def test_two_arguments_as_0402_called_it(self):
        # without records only the two certain cases differ from 0.40.2
        self.assertEqual(eng.fingerprint_diff({"semin": 2, "irun": 5},
                                              {"semin": 0, "irun": 6})[1:],
                         ["irun: 5 -> 6"])
        self.assertEqual(eng.fingerprint_diff(
            {"semin": 2, "en_spreadcycle": 1}, {"semin": 0,
                                                "en_spreadcycle": 1}), [])
        self.assertEqual(len(eng.fingerprint_diff(
            {"semin": 2, "en_pwm_mode": 0}, {"semin": 0, "en_pwm_mode": 0})), 1)


class TablesWrittenBy0402(unittest.TestCase):
    """Table files written by MotionCal 0.40.2 itself: a phase calibration
    run in Klipper's batch mode with the 0.40.2 plugin on 2026-12-22
    (a made-up test printer, so the correction values mean nothing; the file
    layout and the compared driver fields are what 0.40.2 stores).
    tests/data/phase_table_0402_*.json."""

    def load(self, name, kind, **live):
        with open(os.path.join(HERE, "data",
                               "phase_table_0402_%s.json" % name)) as f:
            stored = json.load(f)
        self.assertEqual(sorted(stored), [
            "created", "fingerprint", "gain", "harmonics", "meta",
            "period_mm", "schema", "series", "source", "stepper"])
        self.assertEqual(sorted(stored["meta"]), ["chip", "single_value"])
        t = tables.MotorProfile.from_dict(stored)
        # the driver as it was, plus the fields 0.40.2 did not store
        values = dict(stored["fingerprint"], tcoolthrs=0, seimin=0, semax=0,
                      seup=0, sedn=0, **live)
        m = motor(kind, values, name=stored["stepper"],
                  step_dist=stored["period_mm"]
                  / (4 * (256 >> stored["fingerprint"]["mres"])))
        self.assertIsNone(held(m, t))
        self.assertEqual(diff_0402(t.fingerprint, eng.driver_fingerprint(m.tmc)),
                         [])
        return m, t

    def test_tmc2209_in_spreadcycle(self):
        m, t = self.load("tmc2209", "tmc2209")
        self.assertEqual((t.fingerprint["semin"],
                          t.fingerprint["en_spreadcycle"]), (2, 1))
        self.assertIsNone(held(m, t, semin=0))            # 0.40.2: held back
        self.assertIsNone(held(m, t, semin=7, tcoolthrs=80))
        self.assertEqual(held(m, t, semin=0, irun=20),
                         "driver setup changed: irun: 22 -> 20")
        why = held(m, t, en_spreadcycle=0, tpwmthrs=0, tcoolthrs=80)
        self.assertEqual(why, "driver setup changed: CoolStep could not act "
                         "when this table was calibrated and is acting now, "
                         "en_spreadcycle: 1 -> 0, tpwmthrs: 1048575 -> 0")

    def test_tmc5160_with_semin_2(self):
        m, t = self.load("tmc5160_semin2", "tmc5160", thigh=0)
        self.assertEqual(t.fingerprint["semin"], 2)
        self.assertNotIn("tcoolthrs", t.fingerprint)
        self.assertEqual(held(m, t, semin=0), (
            "driver setup changed: CoolStep setting changed (semin: 2 -> 0); "
            "whether CoolStep was acting when this table was calibrated was "
            "not recorded"))
        self.assertIsNone(held(m, t, tcoolthrs=156, thigh=7))   # as 0.40.2
        self.assertIsNotNone(held(m, t, semin=3))

    def test_tmc5160_with_semin_0(self):
        m, t = self.load("tmc5160_semin0", "tmc5160", thigh=0)
        self.assertEqual(t.fingerprint["semin"], 0)
        self.assertIsNone(held(m, t, semin=2))            # no threshold
        self.assertEqual(held(m, t, semin=2, tcoolthrs=156), (
            "driver setup changed: CoolStep was off when this table was "
            "calibrated and is acting now (semin: 0 -> 2)"))

    def test_rebuilding_an_old_table_does_not_invent_a_record(self):
        m, t = self.load("tmc5160_semin2", "tmc5160", thigh=0)
        with open(os.path.join(HERE, "data",
                               "calibration_points_20261219_2326.json")) as f:
            new = cal.rebuild(t, json.load(f)["stepper_x"])
        self.assertNotIn("coolstep", new.meta)
        self.assertEqual(new.fingerprint, t.fingerprint)


def raw_diff(m, table):
    """engine.fingerprint_diff for the motor as it is now, with the live
    record handed over as a finished record (the review's reproductions
    call it so)."""
    return eng.fingerprint_diff(
        table.fingerprint, eng.driver_fingerprint(m.tmc),
        (table.meta or {}).get("coolstep"), m.coolstep())


def homing_fields(values):
    """Klipper's copy of the driver fields during a sensorless homing move
    (tmc.py, TMCVirtualPinHelper.handle_homing_move_begin, the same in stock
    Klipper and Kalico): StealthChop forced on for StallGuard4 drivers and
    off for the others, tcoolthrs opened when it was 0, thigh cleared.
    handle_homing_move_end puts every one of them back. sgt is not
    touched."""
    out = dict(values)
    if "en_pwm_mode" not in out:
        out.update(tpwmthrs=0, en_spreadcycle=0)
    elif out.get("sg4_thrs"):
        out.update(en_pwm_mode=1, tpwmthrs=0)
    else:
        out["en_pwm_mode"] = 0
    if out.get("tcoolthrs") == 0:
        out["tcoolthrs"] = 0xfffff
    if "thigh" in out:
        out["thigh"] = 0
    return out


ACTING_OTHER = ("driver setup changed: CoolStep is acting with a different "
                "setting than when this table was calibrated (%s)")
MAY_ACT = ("driver setup changed: CoolStep may be acting, and its StallGuard "
           "setting differs from when this table was calibrated (%s)")
THRESHOLD = ("driver setup changed: a speed threshold that switches the "
             "driver's mode differs from when this table was calibrated (%s)")


class StallGuardSetting(unittest.TestCase):
    """Review finding 1: with CoolStep acting at calibration and now, the
    StallGuard2 setting it reads the load through (sgt, sfilt) has to be the
    same."""

    def test_the_record_keeps_sgt_and_sfilt_where_the_driver_has_them(self):
        self.assertIn("sgt", coolstep.FIELDS)
        self.assertIn("sfilt", coolstep.FIELDS)
        self.assertIn("sgt", coolstep.ACTING_FIELDS)
        self.assertIn("sfilt", coolstep.ACTING_FIELDS)
        rec = new_table(motor("tmc5160", dict(V24, sgt=-1, sfilt=1))) \
            .meta["coolstep"]
        self.assertEqual((rec["fields"]["sgt"], rec["fields"]["sfilt"]),
                         (-1, 1))
        rec = new_table(motor("tmc2660", T2660)).meta["coolstep"]
        self.assertEqual(rec["fields"]["sgt"], 0)
        # a TMC2209 has no such field (StallGuard4, sgthrs)
        rec = new_table(motor("tmc2209", dict(V02, sgthrs=110))) \
            .meta["coolstep"]
        self.assertNotIn("sgt", rec["fields"])
        self.assertNotIn("sgthrs", rec["fields"])

    def test_the_reviews_reproduction_sgt_0_to_minus_1(self):
        # TMC5160, record from {semin 2, tcoolthrs 156, thigh 7, seimin 1,
        # semax 4, seup 3, sedn 2, sgt 0}; live the same with sgt -1. Before
        # the fix: fingerprint_diff == [] and no sgt in the record.
        m = motor("tmc5160", V24)
        t = new_table(m)
        self.assertIn("sgt", t.meta["coolstep"]["fields"])
        m.tmc.fields.values["sgt"] = -1
        self.assertEqual(raw_diff(m, t), [
            "CoolStep is acting with a different setting than when this "
            "table was calibrated (sgt: 0 -> -1)"])
        # 0.40.2 did not compare sgt at all
        self.assertEqual(diff_0402(t.fingerprint, fp_0402(m.tmc.fields.values)),
                         [])
        m.tmc.fields.values["sgt"] = 0
        self.assertEqual(held(m, t, sgt=-1), ACTING_OTHER % "sgt: 0 -> -1")
        self.assertEqual(held(m, t, sfilt=1), ACTING_OTHER % "sfilt: 0 -> 1")
        self.assertIsNone(held(m, t))

    def test_a_calibration_after_the_new_homing_value_is_used_again(self):
        m = motor("tmc5160", dict(V24, sgt=-1))
        t = new_table(m)
        self.assertIsNone(held(m, t))
        self.assertEqual(held(m, t, sgt=0), ACTING_OTHER % "sgt: -1 -> 0")

    def test_with_coolstep_unable_to_act_the_homing_value_is_free(self):
        # the Voron 2.4 after 'semin: 0', a TMC5160 without a threshold, and
        # the Mercury: sgt changes nothing in how the motor is driven
        for values in (dict(V24, semin=0), dict(V24, tcoolthrs=0), MERC):
            m = motor("tmc5160", values)
            t = new_table(m)
            self.assertIn(t.meta["coolstep"]["state"], ("off", "idle"))
            self.assertIsNone(held(m, t, sgt=-1), values)
            self.assertIsNone(held(m, t, sgt=5, sfilt=1), values)
        # a TMC2209's homing value (sgthrs) is not part of the rule at all
        m = motor("tmc2209", dict(V02, sgthrs=110))
        self.assertIsNone(held(m, new_table(m), sgthrs=127))
        m = motor("tmc2209", dict(V02, sgthrs=110, en_spreadcycle=0,
                                  tpwmthrs=0, tcoolthrs=500))
        t = new_table(m)
        self.assertEqual(t.meta["coolstep"]["state"], "active")
        self.assertIsNone(held(m, t, sgthrs=127))

    def test_sgt_is_named_after_semin_only_when_semin_is_the_same(self):
        m = motor("tmc5160", V24)
        self.assertEqual(held(m, new_table(m), semin=3, sgt=-1),
                         ACTING_OTHER % "semin: 2 -> 3")
        self.assertEqual(held(m, new_table(m), tcoolthrs=300, sgt=-1),
                         ACTING_OTHER % "tcoolthrs: 156 -> 300, sgt: 0 -> -1")

    def test_one_side_acting_is_held_back_whatever_sgt_is(self):
        m = motor("tmc5160", V24)
        self.assertIn("is off now", held(m, new_table(m), semin=0, sgt=-1))

    def test_tmc2660(self):
        m = motor("tmc2660", T2660)
        t = new_table(m)
        self.assertEqual(t.meta["coolstep"]["state"], "active")
        self.assertEqual(held(m, t, sgt=3), ACTING_OTHER % "sgt: 0 -> 3")
        m = motor("tmc2660", dict(T2660, semin=0))
        self.assertIsNone(held(m, new_table(m), sgt=3))

    def test_tmc2240_counts_sgt_unless_coolstep_runs_in_stealthchop(self):
        # SpreadCycle: CoolStep reads StallGuard2
        m = motor("tmc2240", dict(V24, sg4_thrs=0))
        t = new_table(m)
        self.assertEqual(t.meta["coolstep"]["state"], "active")
        self.assertEqual(held(m, t, sgt=-1), ACTING_OTHER % "sgt: 0 -> -1")
        # StealthChop over the whole CoolStep range (tpwmthrs not above
        # thigh): StallGuard4, sgt is not read
        for tp, th in ((0, 0), (7, 7), (3, 7)):
            m = motor("tmc2240", dict(V24, en_pwm_mode=1, tpwmthrs=tp,
                                      thigh=th))
            t = new_table(m)
            self.assertEqual(t.meta["coolstep"]["state"], "active")
            self.assertIsNone(held(m, t, sgt=-1), (tp, th))
            self.assertFalse(coolstep.reads_stallguard2(
                "tmc2240", t.meta["coolstep"]["fields"]))
        # StealthChop ends inside the CoolStep range, or only at standstill:
        # part of the range is SpreadCycle, so sgt counts
        for tp in (100, 1048575):
            m = motor("tmc2240", dict(V24, en_pwm_mode=1, tpwmthrs=tp))
            t = new_table(m)
            self.assertEqual(held(m, t, sgt=-1),
                             ACTING_OTHER % "sgt: 0 -> -1", tp)
        # the same StealthChop setup on a TMC5160 counts sgt: its CoolStep
        # is StallGuard2 only
        m = motor("tmc5160", dict(V24, en_pwm_mode=1, tpwmthrs=0, thigh=0))
        self.assertEqual(held(m, new_table(m), sgt=-1),
                         ACTING_OTHER % "sgt: 0 -> -1")

    def test_which_drivers_read_stallguard2(self):
        fl = {"en_pwm_mode": 0, "tpwmthrs": 1048575, "thigh": 0}
        for kind in ("tmc5160", "tmc2130", "tmc2660", "tmc2240", "tmc5262",
                     None):
            self.assertTrue(coolstep.reads_stallguard2(kind, fl), kind)
        self.assertFalse(coolstep.reads_stallguard2("tmc2209", fl))
        # a TMC2240 whose fields are not all there is not called StallGuard4
        for bad in ({"en_pwm_mode": 1, "tpwmthrs": 0},
                    {"en_pwm_mode": 1, "thigh": 0},
                    {"en_pwm_mode": 1, "tpwmthrs": 0.0, "thigh": 0},
                    {"tpwmthrs": 0, "thigh": 0}):
            self.assertTrue(coolstep.reads_stallguard2("tmc2240", bad), bad)

    def test_a_driver_whose_state_is_not_known_counts_sgt_too(self):
        # TMC2130: drivercalc says "unknown" for a semin above 0, so the
        # rule never says "acting" there; with the same semin on both sides
        # CoolStep may be acting, and sgt is compared where both recorded it
        m = motor("tmc2130", dict(V24, semin=3))
        t = new_table(m)
        self.assertEqual(t.meta["coolstep"]["state"], "unknown")
        self.assertIsNone(held(m, t))
        self.assertEqual(held(m, t, sgt=-1), MAY_ACT % "sgt: 0 -> -1")
        self.assertEqual(held(m, t, sfilt=1), MAY_ACT % "sfilt: 0 -> 1")
        # semin differs: the 0.40.2 sentence, as before
        self.assertIn("CoolStep setting changed (semin: 3 -> 4)",
                      held(m, t, semin=4, sgt=-1))
        # off on both sides is certain on every driver
        m = motor("tmc2130", dict(V24, semin=0))
        self.assertIsNone(held(m, new_table(m), sgt=-1))
        # an old table has no record: as 0.40.2 (sgt was never compared)
        m = motor("tmc2130", dict(V24, semin=3))
        self.assertIsNone(held(m, old_table(m), sgt=-1))

    def test_a_record_without_sgt_judges_sanely(self):
        # neither side has the field (a driver without it): nothing to
        # compare, every other row as before
        no_sg = {k: v for k, v in V24.items() if k not in ("sgt", "sfilt")}
        m = motor("tmc5160", no_sg)
        t = new_table(m)
        self.assertNotIn("sgt", t.meta["coolstep"]["fields"])
        self.assertIsNone(held(m, t))
        self.assertEqual(held(m, t, semin=3), ACTING_OTHER % "semin: 2 -> 3")
        self.assertIn("is off now", held(m, t, semin=0))
        self.assertEqual(held(m, t, seup=1), ACTING_OTHER % "seup: 3 -> 1")
        # the table's record has none but the driver now does: it cannot be
        # shown that the setting is the same, so the table is held back
        m2 = motor("tmc5160", V24)
        self.assertEqual(held(m2, t), ACTING_OTHER % (
            "sgt: not recorded -> 0, sfilt: not recorded -> 0"))
        # ... and the other way round
        t2 = new_table(m2)
        self.assertEqual(held(m, t2), ACTING_OTHER % (
            "sgt: 0 -> not read, sfilt: 0 -> not read"))
        # with CoolStep unable to act on both sides it does not matter
        m = motor("tmc5160", dict(no_sg, tcoolthrs=0))
        t = new_table(m)
        m2 = motor("tmc5160", dict(V24, tcoolthrs=0))
        self.assertIsNone(held(m2, t))
        self.assertIsNone(held(m2, t, semin=0))

    def test_an_old_table_is_not_judged_on_sgt(self):
        # tables of 0.40.2 and earlier never held sgt: with semin unchanged
        # they are used, as 0.40.2 used them
        m = motor("tmc5160", V24)
        t = old_table(m)
        self.assertIsNone(held(m, t))
        self.assertIsNone(held(m, t, sgt=-1))
        self.assertIsNotNone(held(m, t, semin=0, sgt=-1))

    def test_acting_fields_empty_switches_the_additions_off(self):
        # coolstep.py's comment promises this
        m = motor("tmc5160", V24)
        t = new_table(m)
        real = coolstep.ACTING_FIELDS
        try:
            coolstep.ACTING_FIELDS = ()
            self.assertIsNone(held(m, t, sgt=-1, tcoolthrs=300))
            self.assertIsNotNone(held(m, t, semin=3))
        finally:
            coolstep.ACTING_FIELDS = real
        self.assertIsNotNone(held(m, t, sgt=-1))


class ThresholdsWithoutCoolStep(unittest.TestCase):
    """Review finding 2: tcoolthrs and thigh change how a driver with
    en_pwm_mode / vhighfs / vhighchm runs even while CoolStep cannot act."""

    STEALTH = dict(V24, en_pwm_mode=1, tpwmthrs=80)

    def test_the_reviews_reproduction_stealthchop_tcoolthrs_0_to_156(self):
        # TMC5160, en_pwm_mode 1, tpwmthrs 80 on both sides; table
        # {semin 2, tcoolthrs 0} -> live {semin 0, tcoolthrs 156}.
        # Before the fix: applied; 0.40.2: held ("semin: 2 -> 0").
        m = motor("tmc5160", dict(self.STEALTH, semin=2, tcoolthrs=0))
        t = new_table(m)
        self.assertEqual(t.meta["coolstep"]["state"], "idle")
        m.tmc.fields.values.update(semin=0, tcoolthrs=156)
        self.assertEqual(coolstep.state_of("tmc5160", m.tmc.fields.values)[0],
                         "off")
        self.assertEqual(diff_0402(t.fingerprint, fp_0402(m.tmc.fields.values)),
                         ["semin: 2 -> 0"])
        self.assertEqual(raw_diff(m, t), [
            "a speed threshold that switches the driver's mode differs from "
            "when this table was calibrated (tcoolthrs: 0 -> 156)"])
        m.profile = t
        self.assertEqual(m.mute_state(), THRESHOLD % "tcoolthrs: 0 -> 156")

    def test_the_reverse(self):
        m = motor("tmc5160", dict(self.STEALTH, semin=0, tcoolthrs=156))
        t = new_table(m)
        self.assertEqual(t.meta["coolstep"]["state"], "off")
        self.assertEqual(held(m, t, semin=2, tcoolthrs=0),
                         THRESHOLD % "tcoolthrs: 156 -> 0")

    def test_the_reviews_reproduction_vhighfs_and_thigh(self):
        # {vhighfs 1, semin 2, thigh 7} -> {semin 0, thigh 50}
        for mode in ("vhighfs", "vhighchm"):
            m = motor("tmc5160", dict(V24, tcoolthrs=0, **{mode: 1}))
            t = new_table(m)
            self.assertEqual(t.meta["coolstep"]["state"], "idle")
            self.assertEqual(held(m, t, semin=0, thigh=50),
                             THRESHOLD % "thigh: 7 -> 50", mode)
            self.assertEqual(held(m, t, thigh=50),
                             THRESHOLD % "thigh: 7 -> 50", mode)
            self.assertIsNone(held(m, t, semin=0), mode)

    def test_an_old_table_with_stealthchop_keeps_the_number(self):
        # an old table with semin 0 (its tcoolthrs unknown) -> live
        # {semin 2, tcoolthrs 0}: before the fix released; 0.40.2 held
        m = motor("tmc5160", dict(self.STEALTH, semin=0, tcoolthrs=0))
        t = old_table(m)
        self.assertEqual(t.fingerprint["en_pwm_mode"], 1)
        self.assertEqual(held(m, t, semin=2), (
            "driver setup changed: CoolStep setting changed (semin: 0 -> 2); "
            "the driver's speed thresholds were not recorded when this table "
            "was calibrated"))
        self.assertIsNone(held(m, t))                    # as 0.40.2
        self.assertIsNone(held(m, t, tcoolthrs=156))     # as 0.40.2: unknown
        # with CoolStep acting now the sentence says so
        self.assertEqual(held(m, t, semin=2, tcoolthrs=156, thigh=0), (
            "driver setup changed: CoolStep was off when this table was "
            "calibrated and is acting now (semin: 0 -> 2)"))
        # the same for vhighfs / vhighchm
        for mode in ("vhighfs", "vhighchm"):
            m = motor("tmc5160", dict(MERC, **{mode: 1}))
            t = old_table(m)
            self.assertIn("CoolStep setting changed (semin: 0 -> 2)",
                          held(m, t, semin=2), mode)
            self.assertIsNone(held(m, t), mode)

    def test_an_old_table_never_differs_from_0402_with_stealthchop(self):
        for semin in (0, 2):
            for now in (0, 2, 5):
                for tcool in (0, 156, 1048575):
                    m = motor("tmc5160", dict(self.STEALTH, semin=semin,
                                              tcoolthrs=0))
                    why = held(m, old_table(m), semin=now, tcoolthrs=tcool)
                    self.assertEqual(why is not None, semin != now,
                                     (semin, now, tcool, why))

    def test_same_semin_and_a_threshold_changed(self):
        # 0.40.2 had this gap too (it compared neither threshold); a table
        # of this version closes it where the thresholds switch the mode
        m = motor("tmc5160", dict(self.STEALTH, semin=0, tcoolthrs=0))
        t = new_table(m)
        self.assertEqual(held(m, t, tcoolthrs=156),
                         THRESHOLD % "tcoolthrs: 0 -> 156")
        self.assertEqual(held(m, t, thigh=20), THRESHOLD % "thigh: 7 -> 20")
        self.assertEqual(held(m, t, tcoolthrs=156, thigh=200),
                         THRESHOLD % "tcoolthrs: 0 -> 156, thigh: 7 -> 200")

    def test_provably_the_same_is_still_released(self):
        # StealthChop, CoolStep unable to act on both sides, both thresholds
        # unchanged: a different semin is not a change
        m = motor("tmc5160", dict(self.STEALTH, semin=2, tcoolthrs=0))
        t = new_table(m)
        self.assertIsNone(held(m, t, semin=0))
        self.assertIsNone(held(m, t, semin=7))
        self.assertEqual(diff_0402(t.fingerprint,
                                   fp_0402(dict(m.tmc.fields.values, semin=0))),
                         ["semin: 2 -> 0"])

    def test_without_the_mode_fields_set_the_thresholds_do_not_count(self):
        # SpreadCycle and no high-speed mode: tcoolthrs and thigh do nothing
        # while CoolStep cannot act
        m = motor("tmc5160", MERC)
        t = new_table(m)
        self.assertIsNone(held(m, t, tcoolthrs=156, thigh=20))
        self.assertIsNone(held(m, t, semin=4, tcoolthrs=100, thigh=400))
        # a TMC2209 has neither field
        m = motor("tmc2209", V02)
        self.assertIsNone(held(m, new_table(m), semin=0, tcoolthrs=73))

    def test_tmc2130_and_tmc2240_with_coolstep_off(self):
        for kind in ("tmc2130", "tmc2240"):
            m = motor(kind, dict(self.STEALTH, semin=0, tcoolthrs=0))
            t = new_table(m)
            self.assertEqual(t.meta["coolstep"]["state"], "off")
            self.assertEqual(held(m, t, tcoolthrs=156),
                             THRESHOLD % "tcoolthrs: 0 -> 156", kind)
            self.assertIsNone(held(m, t), kind)

    def test_a_record_without_the_thresholds_is_not_enough(self):
        # a believed "off" record that does not hold the thresholds: they
        # cannot be shown to be the same
        m = motor("tmc5160", dict(self.STEALTH, semin=0, tcoolthrs=0))
        t = new_table(m)
        rec = copy.deepcopy(t.meta["coolstep"])
        del rec["fields"]["tcoolthrs"], rec["fields"]["thigh"]
        t.meta["coolstep"] = rec
        self.assertEqual(held(m, t), THRESHOLD % (
            "tcoolthrs: not recorded -> 0, thigh: not recorded -> 7"))
        # a record that is not believed at all: semin by its number
        t.meta["coolstep"] = dict(rec, state="idle")
        self.assertIsNone(held(m, t))
        self.assertIn("CoolStep setting changed (semin: 0 -> 2)",
                      held(m, t, semin=2))

    def test_both_mode_fields_in_a_hand_made_table(self):
        # review note 7a: en_spreadcycle 1 AND en_pwm_mode in one stored
        # setup (no Klipper driver has both). en_pwm_mode set: not released
        w = {"en_pwm_mode": 1, "en_spreadcycle": 1, "tpwmthrs": 1048575,
             "semin": 2, "irun": 22}
        self.assertEqual(len(eng.fingerprint_diff(w, dict(w, semin=0))), 1)

    def test_the_two_real_printers(self):
        # Voron 0.2: TMC2209, en_spreadcycle 1, semin 2 -> 0, tcoolthrs
        # unchanged: NOT a change. Voron 2.4: TMC5160, en_pwm_mode 0,
        # vhighfs 0, vhighchm 0, CoolStep acting, semin 2 -> 0: a change.
        m = motor("tmc2209", V02)
        for t in (new_table(m), old_table(m)):
            self.assertIsNone(held(m, t, semin=0))
        m = motor("tmc5160", V24)
        self.assertEqual((V24["en_pwm_mode"], V24["vhighfs"], V24["vhighchm"]),
                         (0, 0, 0))
        self.assertEqual(held(m, new_table(m), semin=0), (
            "driver setup changed: CoolStep was acting when this table was "
            "calibrated and is off now (semin: 2 -> 0)"))
        self.assertEqual(held(m, old_table(m), semin=0), (
            "driver setup changed: CoolStep setting changed (semin: 2 -> 0); "
            "whether CoolStep was acting when this table was calibrated was "
            "not recorded"))


class SensorlessHoming(unittest.TestCase):
    """What Klipper writes for a sensorless homing move must not leave a
    table held back afterwards: the fields come back, and so does the
    table. (During the move the engine mutes for homing anyway; the pass
    judged just before it, with the homing fields already written, may hold
    the table back: review note 9.)"""

    CASES = (
        ("tmc5160", V24),                                   # CoolStep acting
        ("tmc5160", dict(V24, semin=0)),
        ("tmc5160", MERC),
        ("tmc5160", dict(V24, tcoolthrs=0)),                # idle
        ("tmc5160", dict(V24, en_pwm_mode=1, tpwmthrs=80, tcoolthrs=0)),
        ("tmc5160", dict(V24, en_pwm_mode=1, tpwmthrs=80, semin=0)),
        ("tmc5160", dict(V24, vhighfs=1, tcoolthrs=0)),
        ("tmc2130", dict(V24, semin=3)),
        ("tmc2240", dict(V24, sg4_thrs=50)),                # StallGuard4
        ("tmc2240", dict(V24, sg4_thrs=0, en_pwm_mode=1, tpwmthrs=0)),
        ("tmc2209", dict(V02, sgthrs=110)),
        ("tmc2209", dict(V02, sgthrs=110, en_spreadcycle=0, tpwmthrs=0,
                         tcoolthrs=500)),
    )

    def test_the_table_is_back_on_after_the_move(self):
        for kind, values in self.CASES:
            m = motor(kind, values)
            for t in (new_table(m), old_table(m)):
                m.profile = t
                self.assertIsNone(m.mute_state(), (kind, values))
                for _ in range(3):                # several moves in a G28
                    m.tmc.fields.values = homing_fields(values)
                    m.engine.homing = True
                    self.assertEqual(m.mute_state(), "homing")
                    m.engine.homing = False
                    m.mute_state()                # may hold back: note 9
                    m.tmc.fields.values = dict(values)
                    self.assertIsNone(m.mute_state(), (kind, values))
                    self.assertIsNone(m.mute_state(), (kind, values))

    def test_a_calibration_never_records_the_homing_values(self):
        # sgt is not among the fields Klipper changes for the move
        for kind, values in self.CASES:
            self.assertEqual(homing_fields(values).get("sgt"),
                             values.get("sgt"))


class ExactIntegers(unittest.TestCase):
    """Review finding 6: what the rule reads from a stored table or record
    counts only as an exact integer; anything else is "not certain" and
    the 0.40.2 comparison decides."""

    IDLE = dict(V24, tcoolthrs=0)          # a TMC5160 that cannot act

    def test_old_table_semin_that_is_not_an_integer_is_not_off(self):
        m = motor("tmc5160", self.IDLE)
        for bad in (0.4, 0.9, "0", "0.0", " 0", False, [], {}, 0.0, -0.0):
            t = old_table(m)
            t.fingerprint["semin"] = bad
            # live: idle with semin 2. 0.40.2 held this back (bad != 2)
            self.assertNotEqual(bad, 2)
            self.assertIsNotNone(held(m, t), repr(bad))
            # and against CoolStep acting
            self.assertIsNotNone(held(m, t, tcoolthrs=156), repr(bad))
        # the exact integer is off for certain
        t = old_table(m)
        t.fingerprint["semin"] = 0
        self.assertIsNone(held(m, t))

    def test_what_equals_the_live_number_is_used_as_0402_used_it(self):
        # 0.40.2 compared with ==: 2.0 equals 2, 0.0 equals 0, True equals 1
        m = motor("tmc5160", self.IDLE)
        t = old_table(m)
        t.fingerprint["semin"] = 2.0
        self.assertIsNone(held(m, t))
        self.assertIsNotNone(held(m, t, semin=0))
        t.fingerprint["semin"] = 0.0
        self.assertIsNone(held(m, t, semin=0))
        self.assertIsNotNone(held(m, t, semin=2))

    def test_old_table_en_spreadcycle_must_be_exactly_1(self):
        m = motor("tmc2209", dict(V02, semin=5))
        for bad in ("1", True, 1.0, 1.9, 2, "x"):
            t = old_table(m, dict(V02, semin=2))
            t.fingerprint["en_spreadcycle"] = bad
            self.assertIsNotNone(held(m, t), repr(bad))
        t = old_table(m, dict(V02, semin=2))
        self.assertIsNone(held(m, t))

    def test_a_record_with_a_value_that_is_not_an_integer_is_not_believed(self):
        m = motor("tmc5160", self.IDLE)
        good = new_table(m)
        self.assertIsNone(held(m, good, semin=3))        # idle on both sides
        for field, bad in (("tcoolthrs", 0.9), ("tcoolthrs", 0.0),
                           ("tcoolthrs", "0"), ("tcoolthrs", False),
                           ("tcoolthrs", None), ("thigh", 7.5),
                           ("semin", True), ("seimin", 1.0), ("sgt", 0.0),
                           ("sgt", "0")):
            t = new_table(m)
            rec = copy.deepcopy(t.meta["coolstep"])
            rec["fields"][field] = bad
            t.meta["coolstep"] = rec
            self.assertIsNone(coolstep._fits(rec, t.fingerprint), (field, bad))
            # semin by its number, as 0.40.2
            self.assertIsNone(held(m, t), (field, bad))
            why = held(m, t, semin=3)
            self.assertIsNotNone(why, (field, bad))
            self.assertIn("CoolStep setting changed (semin: 2 -> 3)", why)

    def test_a_compared_field_that_is_not_an_integer_unseats_the_record(self):
        # the record is believed only next to compared fields it fits, and
        # those have to be exact integers too
        m = motor("tmc5160", self.IDLE)
        for field, bad in (("semin", 2.0), ("tpwmthrs", 1048575.0),
                           ("en_pwm_mode", False), ("en_pwm_mode", 0.0)):
            t = new_table(m)
            t.fingerprint[field] = bad
            self.assertEqual(coolstep.side(t.fingerprint,
                                           t.meta["coolstep"])[3],
                             coolstep.NO_RECORD, (field, bad))
            self.assertIsNotNone(held(m, t, semin=3), (field, bad))

    def test_the_mode_fields_count_as_set_unless_exactly_0(self):
        for bad in (1, 2, True, False, 0.0, 0.4, "0", "1", []):
            self.assertTrue(coolstep._mode_set({"en_pwm_mode": bad}),
                            repr(bad))
            self.assertTrue(coolstep._mode_set({"en_pwm_mode": 0,
                                                "vhighfs": bad}), repr(bad))
        self.assertFalse(coolstep._mode_set({"en_pwm_mode": 0, "vhighfs": 0,
                                             "vhighchm": 0}))
        self.assertFalse(coolstep._mode_set({"en_spreadcycle": 1}))
        self.assertFalse(coolstep._mode_set({"en_pwm_mode": None}))

    def test_the_drivers_own_values_are_integers(self):
        # engine._read_fields turns what Klipper holds into int
        m = motor("tmc5160", dict(V24, semin=2.0, sgt=-1.0))
        rec = m.coolstep()
        self.assertTrue(all(type(v) is int for v in rec["fields"].values()))
        self.assertTrue(all(type(v) is int for v in
                            eng.driver_fingerprint(m.tmc).values()))


class SafetyNet(unittest.TestCase):
    """Review finding 3: nothing in the per-pass check may reach Klipper as
    an exception; a fault while building the live record is treated as a
    fault in the rule (logged once, semin compared as a number)."""

    def setUp(self):
        import logging
        self.records = []
        test = self

        class Catch(logging.Handler):
            def emit(self, record):
                test.records.append(record)
        self.handler = Catch()
        logging.getLogger().addHandler(self.handler)
        eng._JUDGE_FAILED[:] = []
        self.real_state = drivercalc.coolstep_state

    def tearDown(self):
        import logging
        logging.getLogger().removeHandler(self.handler)
        drivercalc.coolstep_state = self.real_state
        eng._JUDGE_FAILED[:] = []

    def lines(self):
        return [r.getMessage() for r in self.records
                if "CoolStep rule failed" in r.getMessage()]

    def test_coolstep_state_raising_falls_back_to_the_number(self):
        for kind, values in (("tmc2209", V02), ("tmc5160", V24)):
            m = motor(kind, values)
            t = new_table(m)
            eng._JUDGE_FAILED[:] = []
            del self.records[:]
            drivercalc.coolstep_state = lambda *a: 1 / 0
            try:
                self.assertRaises(ZeroDivisionError, m.coolstep)
                # the call Klipper's flush callback makes: no exception
                self.assertIsNone(held(m, t))
                self.assertEqual(held(m, t, semin=0),
                                 "driver setup changed: semin: 2 -> 0")
                self.assertEqual(held(m, t, semin=3),
                                 "driver setup changed: semin: 2 -> 3")
                self.assertEqual(held(m, t, irun=20),
                                 "driver setup changed: irun: %d -> 20"
                                 % values["irun"])
                for _ in range(20):
                    m.profile = t
                    m.mute_state()
            finally:
                drivercalc.coolstep_state = self.real_state
            self.assertEqual(eng._JUDGE_FAILED, [True])
            # logged once, with the traceback
            self.assertEqual(len(self.lines()), 1, self.lines())
            rec = [r for r in self.records
                   if "CoolStep rule failed" in r.getMessage()][0]
            self.assertIsNotNone(rec.exc_info)
            self.assertIs(rec.exc_info[0], ZeroDivisionError)
            # with the fault gone the rule decides again
            if kind == "tmc2209":
                self.assertIsNone(held(m, t, semin=0))
            else:
                self.assertIn("is off now", held(m, t, semin=0))

    def test_exactly_as_when_the_rule_itself_raises(self):
        m = motor("tmc5160", V24)
        t = new_table(m)
        changes = ({}, {"semin": 0}, {"semin": 3}, {"tcoolthrs": 0},
                   {"sgt": -1}, {"irun": 20}, {"semin": 0, "hend": 3})
        real = coolstep.judge
        try:
            coolstep.judge = lambda *a: 1 / 0
            by_rule = [held(m, t, **c) for c in changes]
        finally:
            coolstep.judge = real
        drivercalc.coolstep_state = lambda *a: 1 / 0
        try:
            by_record = [held(m, t, **c) for c in changes]
        finally:
            drivercalc.coolstep_state = self.real_state
        self.assertEqual(by_record, by_rule)
        self.assertEqual(by_rule, [
            None, "driver setup changed: semin: 2 -> 0",
            "driver setup changed: semin: 2 -> 3", None, None,
            "driver setup changed: irun: 31 -> 20",
            "driver setup changed: hend: 9 -> 3, semin: 2 -> 0"])
        # which is what 0.40.2 decided
        for c, why in zip(changes, by_rule):
            self.assertEqual(why is not None, bool(diff_0402(
                t.fingerprint, fp_0402(dict(V24, **c)))), c)

    def test_any_fault_in_reading_the_live_record(self):
        m = motor("tmc5160", V24)
        t = new_table(m)
        m.coolstep = lambda: 1 / 0            # whatever fails in there
        self.assertIsNone(held(m, t))
        self.assertEqual(held(m, t, semin=0),
                         "driver setup changed: semin: 2 -> 0")
        self.assertEqual(len(self.lines()), 1)

    def test_fingerprint_diff_takes_the_record_or_a_function_for_it(self):
        m = motor("tmc5160", V24)
        t = new_table(m)
        m.tmc.fields.values["semin"] = 0
        want, have = t.fingerprint, eng.driver_fingerprint(m.tmc)
        rec = t.meta["coolstep"]
        a = eng.fingerprint_diff(want, have, rec, m.coolstep())
        b = eng.fingerprint_diff(want, have, rec, m.coolstep)
        self.assertEqual(a, b)
        self.assertIn("is off now", a[0])
        self.assertEqual(self.lines(), [])

    def test_the_status_reading_cannot_raise_either(self):
        # PhaseMotor.sync is the flush callback's work: with the record
        # failing it still ends with a mute decision
        m = motor("tmc5160", V24)
        m.profile = new_table(m)
        calls = []
        m.lib = types.SimpleNamespace(
            mc_phase_set_reference=lambda *a: calls.append("ref"),
            mc_phase_set_mute=lambda w, v: calls.append(("mute", v)),
            mc_phase_sync=lambda w: 0)
        m.wrapper, m.pushed_ref, m.applied_mute = object(), None, None
        drivercalc.coolstep_state = lambda *a: 1 / 0
        m.tmc.fields.values["semin"] = 0
        self.assertFalse(m.sync())
        self.assertEqual(m.mute_reason, "driver setup changed: semin: 2 -> 0")
        self.assertEqual(calls, [("mute", 1)])
        m.tmc.fields.values["semin"] = 2
        self.assertFalse(m.sync())
        self.assertIsNone(m.mute_reason)
        self.assertEqual(calls, [("mute", 1), "ref", ("mute", 0)])

    def test_storing_a_table_does_not_fail_on_the_record(self):
        # ACTION=SET and the calibration build the record inside a G-code
        # command: a fault there must not become "Internal error on command"
        import logging
        m = motor("tmc5160", V24)
        drivercalc.coolstep_state = lambda *a: 1 / 0
        logging.disable(logging.CRITICAL)
        try:
            self.assertEqual(control_mod._setup_meta(m), {})
            self.assertEqual(runner_mod._cool_meta(m), {})
        finally:
            logging.disable(logging.NOTSET)


class NeverAcrossARealChange(unittest.TestCase):
    """Many random pairs of setups: what the rule decides against what
    drivercalc says about each side, and against 0.40.2."""

    CASES = 6000

    def setups(self, rnd):
        kind = rnd.choice(("tmc5160", "tmc2209", "tmc2240", "tmc2130",
                           "tmc2660"))
        base = {"tmc2209": V02, "tmc2660": T2660}.get(kind, V24)

        def pick(v):
            out = dict(v)
            out["semin"] = rnd.choice((0, 0, 1, 2, 2, 3, 15))
            if "tcoolthrs" in out:
                out["tcoolthrs"] = rnd.choice((0, 0, 156, 156, 500, 1048575))
            if "thigh" in out:
                out["thigh"] = rnd.choice((0, 7, 7, 300, 600))
            if "en_spreadcycle" in out:
                out["en_spreadcycle"] = rnd.choice((0, 1, 1))
            if "en_pwm_mode" in out:
                out["en_pwm_mode"] = rnd.choice((0, 0, 1))
            if "vhighfs" in out and rnd.random() < 0.1:
                out[rnd.choice(("vhighfs", "vhighchm"))] = 1
            if "sgt" in out:
                out["sgt"] = rnd.choice((0, 0, 0, -1, 2))
            out["tpwmthrs"] = rnd.choice((0, 200, 1048575, 1048575)) \
                if "tpwmthrs" in out else None
            if out["tpwmthrs"] is None:
                del out["tpwmthrs"]
            if rnd.random() < 0.2:
                out["seimin"] = 1 - out["seimin"]
            if rnd.random() < 0.15:
                out["irun"] = 12 if "irun" in out else None
                if out["irun"] is None:
                    del out["irun"]
            return out
        was, now = pick(base), pick(base)
        if rnd.random() < 0.6:
            # every field 0.40.2 compared stays, but for semin: the cases
            # the CoolStep rule alone decides
            for k in FP_0402:
                if k in was and k != "semin":
                    now[k] = was[k]
        return kind, was, now

    @staticmethod
    def mode(v):
        """tcoolthrs and thigh switch this driver's mode with speed."""
        return bool(v.get("en_pwm_mode") or v.get("vhighfs")
                    or v.get("vhighchm"))

    @staticmethod
    def stallguard2(kind, v):
        """CoolStep reads sgt / sfilt (written out here on its own, not
        taken from coolstep.py)."""
        if kind == "tmc2209":
            return False
        if kind == "tmc2240":
            return not (v["en_pwm_mode"] == 1 and v["tpwmthrs"] <= v["thigh"])
        return True

    def test_rule_against_the_states(self):
        rnd = random.Random(403)
        seen = set()
        for i in range(self.CASES):
            kind, was, now = self.setups(rnd)
            m = motor(kind, was)
            new_format = rnd.random() < 0.6
            t = new_table(m) if new_format else old_table(m)
            m.profile = t
            m.tmc.fields.values = dict(now)
            why = m.mute_state()
            is_held = why is not None
            t_state = coolstep.state_of(kind, was)[0]
            l_state = coolstep.state_of(kind, now)[0]
            cannot = ("off", "idle")
            others = [d for d in diff_0402(fp_0402(was), fp_0402(now))
                      if not d.startswith("semin:")]
            semin = was["semin"] != now["semin"]
            mode = self.mode(was) or self.mode(now)
            thresholds = any(was.get(k) != now.get(k)
                             for k in ("tcoolthrs", "thigh"))
            sg = (self.stallguard2(kind, was) or self.stallguard2(kind, now)) \
                and any(was.get(k) != now.get(k) for k in ("sgt", "sfilt"))
            ctx = (kind, new_format, was, now, why)
            # 1. another compared field differs: held back, always
            if others:
                self.assertTrue(is_held, ctx)
                for d in others[:3]:
                    self.assertIn(d, why, ctx)
                continue
            # 2. released against 0.40.2 only when neither side can act,
            #    and with a mode field set only when both thresholds are
            #    known to be the same
            if semin and not is_held:
                self.assertIn(t_state, cannot, ctx)
                self.assertIn(l_state, cannot, ctx)
                if mode:
                    self.assertTrue(new_format, ctx)
                    self.assertFalse(thresholds, ctx)
                    seen.add("released with a mode field set")
                seen.add("released")
            # 3. tables of 0.40.2 and earlier
            if not new_format:
                certain = was["semin"] == 0 or was.get("en_spreadcycle") == 1
                if not certain:
                    self.assertEqual(is_held, semin, ctx)       # as 0.40.2
                    seen.add("old as 0.40.2")
                elif l_state in cannot and mode:
                    self.assertEqual(is_held, semin, ctx)       # as 0.40.2
                    seen.add("old cannot/cannot, mode field: as 0.40.2")
                elif l_state in cannot:
                    self.assertFalse(is_held, ctx)
                    seen.add("old cannot/cannot")
                elif l_state == "active":
                    self.assertTrue(is_held, ctx)
                    seen.add("old cannot/acting")
                else:
                    self.assertEqual(is_held, semin, ctx)
                continue
            # 4. tables of this version
            if t_state in cannot and l_state in cannot:
                self.assertEqual(is_held, mode and thresholds, ctx)
                seen.add("cannot/cannot, threshold: held" if is_held
                         else "cannot/cannot, mode field: used" if mode
                         else "cannot/cannot")
            elif "active" in (t_state, l_state) and (
                    t_state in cannot or l_state in cannot):
                self.assertTrue(is_held, ctx)
                self.assertIn("CoolStep", why, ctx)
                seen.add("one side acting")
            elif t_state == "active" and l_state == "active":
                more = any(was.get(k) != now.get(k) for k in (
                    "tcoolthrs", "thigh", "seimin", "semax", "seup", "sedn"))
                self.assertEqual(is_held, semin or more or sg, ctx)
                if sg and not semin and not more:
                    seen.add("acting/acting, sgt alone: held")
                seen.add("acting/acting held" if is_held
                         else "acting/acting used")
            else:                                   # "unknown" on a side
                self.assertEqual(is_held, semin or sg, ctx)
                if sg and not semin:
                    seen.add("unknown, sgt: held")
                seen.add("unknown")
        self.assertEqual(seen, {
            "released", "released with a mode field set", "old as 0.40.2",
            "old cannot/cannot", "old cannot/cannot, mode field: as 0.40.2",
            "old cannot/acting", "cannot/cannot",
            "cannot/cannot, threshold: held",
            "cannot/cannot, mode field: used", "one side acting",
            "acting/acting held", "acting/acting used",
            "acting/acting, sgt alone: held", "unknown",
            "unknown, sgt: held"})

    def test_never_looser_than_0402_unless_neither_side_can_act(self):
        rnd = random.Random(2209)
        for i in range(self.CASES):
            kind, was, now = self.setups(rnd)
            m = motor(kind, was)
            for t in (new_table(m), old_table(m)):
                m.profile = t
                m.tmc.fields.values = dict(now)
                why = m.mute_state()
                m.tmc.fields.values = dict(was)
                if diff_0402(fp_0402(was), fp_0402(now)) and why is None:
                    self.assertIn(coolstep.state_of(kind, was)[0],
                                  ("off", "idle"), (kind, was, now))
                    self.assertIn(coolstep.state_of(kind, now)[0],
                                  ("off", "idle"), (kind, was, now))
                    self.assertEqual(
                        [d.split(":")[0] for d in diff_0402(
                            fp_0402(was), fp_0402(now))], ["semin"])
                    if self.mode(was) or self.mode(now):
                        # (b): only a table with a record, and only with
                        # both thresholds unchanged
                        self.assertIn("coolstep", t.meta, (kind, was, now))
                        self.assertEqual(
                            (was["tcoolthrs"], was["thigh"]),
                            (now["tcoolthrs"], now["thigh"]), (kind, was, now))

    def test_never_looser_than_before_the_fix_round(self):
        # the rule as it stood before the review's fixes, kept here as a
        # plain function: what it held back is still held back
        def before(want, wrec, have, hrec):
            def side(fp, rec):
                if rec and rec.get("state") in ("off", "idle", "active"):
                    return "acting" if rec["state"] == "active" else "cannot"
                if fp["semin"] == 0 or fp.get("en_spreadcycle") == 1:
                    return "cannot"
                return "maybe"
            t, l = side(want, wrec), side(have, hrec)
            fields = lambda fp, rec: dict(fp, **(rec or {}).get("fields", {}))
            a, b = fields(want, wrec), fields(have, hrec)
            if "maybe" in (t, l):
                held = want["semin"] != have["semin"]
            elif t == "cannot" and l == "cannot":
                held = False
            elif t != l:
                held = True
            else:
                held = any(a.get(k) != b.get(k) for k in (
                    "semin", "tcoolthrs", "thigh", "seimin", "semax", "seup",
                    "sedn") if k in a and k in b)
            return held or any(want.get(k) != have.get(k)
                               for k in set(want) | set(have) if k != "semin")
        rnd = random.Random(1222)
        stricter = 0
        for i in range(self.CASES):
            kind, was, now = self.setups(rnd)
            m = motor(kind, was)
            for t in (new_table(m), old_table(m)):
                m.profile = t
                m.tmc.fields.values = dict(now)
                why = m.mute_state()
                rec = m.coolstep()
                m.tmc.fields.values = dict(was)
                was_held = before(t.fingerprint, t.meta.get("coolstep"),
                                  eng.driver_fingerprint(driver(kind, now)),
                                  rec)
                if was_held:
                    self.assertIsNotNone(why, (kind, was, now))
                elif why is not None:
                    stricter += 1
        self.assertGreater(stricter, 0)


class FieldsInKlipper(unittest.TestCase):
    """en_spreadcycle next to semin means [tmc2209]: checked against the
    driver modules of a Klipper or Kalico checkout when one is there."""

    CHECKOUTS = [p for p in (os.environ.get("KLIPPER_PATH"),
                             "/home/claude/ref/klipper", "/tmp/kalico_src/main",
                             os.path.expanduser("~/klipper")) if p]

    def test_only_tmc2209_has_both_fields(self):
        import re
        found = 0
        for root in self.CHECKOUTS:
            extras = os.path.join(root, "klippy", "extras")
            if not os.path.isdir(extras):
                continue
            src = {}
            for f in sorted(os.listdir(extras)):
                if re.match(r"tmc\d+\.py$", f):
                    with open(os.path.join(extras, f)) as fh:
                        src[f[:-3]] = fh.read()
            if "tmc2209" not in src:
                continue
            found += 1

            def has(mod, field, depth=0):
                text = src.get(mod, "")
                if '"%s"' % field in text:
                    return True
                # tmc2209 takes its fields over from tmc2208
                return any(has(m, field, depth + 1) for m in
                           re.findall(r"Fields = dict\((tmc\d+)\.Fields\)",
                                      text)) if depth < 2 else False
            both = sorted(m for m in src if has(m, "en_spreadcycle")
                          and has(m, "semin"))
            self.assertEqual(both, ["tmc2209"], root)
        if not found:
            self.skipTest("no Klipper checkout here")


# -- the calibration's warning ---------------------------------------------------
class Gcmd:
    def __init__(self, **kw):
        self.kw = kw
        self.said = []

    def get(self, name, default=None):
        return self.kw.get(name, default)

    def get_float(self, name, default=None, above=None, minval=None,
                  maxval=None):
        v = self.kw.get(name)
        return default if v is None else float(v)

    def get_int(self, name, default=None, minval=None, maxval=None):
        v = self.kw.get(name)
        return default if v is None else int(v)

    def error(self, text):
        return RuntimeError(text)

    def respond_info(self, text):
        self.said.append(text)


class Printer:
    def __init__(self, objects):
        self.objects = objects

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)


def control(motors, autotune=()):
    c = object.__new__(control_mod.PhaseControl)
    c.printer = Printer({"autotune_tmc " + n: object() for n in autotune})
    c.engine = types.SimpleNamespace(motors=motors)
    return c


class Describe(unittest.TestCase):
    def test_voron_24_acting_from_about_30_mm_s_set_by_autotune(self):
        c = control({"stepper_x": motor("tmc5160", V24)},
                    autotune=("stepper_x",))
        d = c.coolstep("stepper_x")
        self.assertEqual(d["state"], "active")
        # Klipper's own conversion backwards (tmc.py TMCtstepHelper):
        # 12 MHz x (40.06 / 6400 / 16) / 156
        self.assertAlmostEqual(d["speed"], 30.1, places=1)
        self.assertAlmostEqual(d["speed_to"], 12e6 * (40.06 / 6400 / 16) / 7,
                               delta=0.06)
        self.assertEqual(d["by"], "TMC autotune")
        self.assertEqual(d["section"], "tmc5160 stepper_x")
        self.assertEqual(d["driver"], "tmc5160")
        self.assertEqual(d["fields"]["tcoolthrs"], 156)
        self.assertEqual(c.coolstep_all(), {"stepper_x": d})
        json.dumps(d)

    def test_without_autotune_it_was_set_in_printer_cfg(self):
        c = control({"stepper_x": motor("tmc5160", dict(V24, thigh=0))})
        d = c.coolstep("stepper_x")
        self.assertEqual(d["by"], "printer.cfg")
        self.assertIsNone(d["speed_to"])

    def test_the_drivers_own_clock_is_used(self):
        m = motor("tmc5160", V24)
        m.tmc.mcu_tmc.freq = 16000000.
        d = control({"stepper_x": m}).coolstep("stepper_x")
        self.assertAlmostEqual(d["speed"], 30.1 * 16 / 12, delta=0.1)
        # no clock from Klipper: drivercalc's figure for the driver type
        m.tmc.mcu_tmc.freq = None
        d = control({"stepper_x": m}).coolstep("stepper_x")
        self.assertAlmostEqual(d["speed"], 30.1, places=1)

    def test_not_acting_has_no_speed_and_nobody_set_it(self):
        c = control({"stepper_x": motor("tmc2209", V02),
                     "stepper_y": motor("tmc5160", MERC, name="stepper_y")},
                    autotune=("stepper_x",))
        d = c.coolstep("stepper_x")
        self.assertEqual((d["state"], d["speed"], d["by"]),
                         ("idle", None, None))
        self.assertIn("SpreadCycle", d["why"])
        self.assertEqual(c.coolstep("stepper_y")["state"], "off")
        self.assertIsNone(c.coolstep("stepper_z"))
        self.assertIsNone(coolstep.warn("stepper_x", d, [10., 50.])[0])
        self.assertIsNone(d["text"])

    def test_no_engine_gives_nothing(self):
        c = object.__new__(control_mod.PhaseControl)
        c.printer, c.engine = Printer({}), None
        self.assertIsNone(c.coolstep("stepper_x"))
        self.assertEqual(c.coolstep_all(), {})

    def test_a_tmc2209_acts_up_to_where_stealthchop_ends(self):
        vals = dict(V02, en_spreadcycle=0, tpwmthrs=100, tcoolthrs=500)
        d = control({"stepper_x": motor(
            "tmc2209", vals, step_dist=40. / (400 * 32))}).coolstep("stepper_x")
        self.assertEqual(d["state"], "active")
        self.assertAlmostEqual(d["speed_to"] / d["speed"], 5., places=1)


class Warning(unittest.TestCase):
    SPEEDS = [5.0, 6.5, 8.4, 10.8, 14.0, 18.1, 23.4, 30.2, 39.1, 50.5, 65.2,
              84.3, 108.9, 140.7]

    def acting(self, autotune=True, **changes):
        c = control({"stepper_x": motor("tmc5160", dict(V24, **changes))},
                    autotune=("stepper_x",) if autotune else ())
        return c.coolstep("stepper_x")

    def test_console_line_says_all_five_things(self):
        d = self.acting()
        now, after = coolstep.warn("stepper_x", d, self.SPEEDS)
        self.assertEqual(now, (
            "stepper_x: CoolStep is acting on this motor above about 30 mm/s "
            "of motor speed (up to about 671 mm/s), set by TMC autotune; 7 of "
            "the 14 speeds of this calibration are in that range. CoolStep "
            "changes the motor current with the load, which can make phase "
            "correction less accurate. The calibration goes ahead all the "
            "same. The table from this run is used only while CoolStep stays "
            "as it is now: after a change to it MotionCal holds the table "
            "back until the motor is calibrated again. To switch CoolStep "
            "off, add 'semin: 0' to [autotune_tmc stepper_x] (TMC autotune's "
            "README: with semin 0 CoolStep is disabled), restart Klipper and "
            "calibrate again."))
        self.assertEqual(d["speeds_in"], [7, 14])
        self.assertEqual(d["text"], after)

    def test_report_sentence(self):
        d = self.acting()
        _, after = coolstep.warn("stepper_x", d, self.SPEEDS)
        self.assertEqual(after, (
            "stepper_x: CoolStep was acting on this motor during the "
            "calibration, above about 30 mm/s of motor speed (up to about "
            "671 mm/s), set by TMC autotune; 7 of the 14 calibrated speeds "
            "were in that range. CoolStep changes the motor current with the "
            "load, which can make phase correction less accurate. The table "
            "from this run is used only while CoolStep stays as it is now: "
            "after a change to it MotionCal holds the table back until the "
            "motor is calibrated again. To switch CoolStep off, add "
            "'semin: 0' to [autotune_tmc stepper_x] (TMC autotune's README: "
            "with semin 0 CoolStep is disabled), restart Klipper and "
            "calibrate again."))

    def test_set_in_printer_cfg(self):
        d = self.acting(autotune=False, thigh=0)
        now, _ = coolstep.warn("stepper_x", d, self.SPEEDS)
        self.assertIn("above about 30 mm/s of motor speed, set in printer.cfg;",
                      now)
        self.assertIn("To switch CoolStep off, set 'driver_SEMIN: 0' in "
                      "[tmc5160 stepper_x] or remove coolstep_threshold from "
                      "that section, restart Klipper and calibrate again.", now)
        self.assertNotIn("autotune", now)

    def test_tmc2660_has_no_threshold_to_remove(self):
        vals = dict(mres=4, toff=4, hstrt=3, hend=3, tbl=2, chm=0, semin=2,
                    seimin=0, semax=2, seup=0, sedn=0)
        d = control({"stepper_x": motor("tmc2660", vals)}).coolstep("stepper_x")
        now, after = coolstep.warn("stepper_x", d, self.SPEEDS)
        # review finding 5: this driver has no CoolStep speed threshold in
        # Klipper, so it acts at every speed (not "could not be worked out")
        self.assertTrue(now.startswith(
            "stepper_x: CoolStep is acting on this motor at every speed, set "
            "in printer.cfg; 14 of the 14 speeds of this calibration are in "
            "that range. CoolStep changes the motor current"), now)
        self.assertTrue(after.startswith(
            "stepper_x: CoolStep was acting on this motor during the "
            "calibration, at every speed, set in printer.cfg; 14 of the 14 "
            "calibrated speeds were in that range."), after)
        self.assertNotIn("could not be worked out", now + after)
        self.assertIn("set 'driver_SEMIN: 0' in [tmc2660 stepper_x], restart",
                      now)
        self.assertNotIn("coolstep_threshold", now)
        self.assertEqual(d["speeds_in"], [14, 14])
        self.assertEqual((d["speed"], d["speed_to"]), (None, None))

    def test_a_threshold_that_cannot_be_turned_into_a_speed_keeps_its_words(self):
        # the driver has a threshold, but the step distance could not be
        # read: the words stay as they were, and no count is given
        rec = coolstep.record("tmc5160", V24)
        for kw in (dict(step_dist=None, microsteps=16),
                   dict(step_dist=0.00626, microsteps=None)):
            d = coolstep.describe("stepper_x", rec, clock=12e6, **kw)
            self.assertEqual(d["state"], "active")
            now, _ = coolstep.warn("stepper_x", d, self.SPEEDS)
            self.assertIn("CoolStep is acting on this motor (from what speed "
                          "could not be worked out), set in printer.cfg.", now)
            self.assertNotIn("every speed", now)
            self.assertIsNone(d["speeds_in"])
        # a record that names no fields at all says nothing about the speed
        d = {"state": "active", "speed": None, "speed_to": None, "by": None}
        self.assertEqual(coolstep.speed_words(d),
                         "(from what speed could not be worked out)")
        self.assertIsNone(coolstep.in_range(d, self.SPEEDS))

    def test_one_speed_in_the_range_reads_right(self):
        d = self.acting()
        now, after = coolstep.warn("stepper_x", d, [20., 60.])
        self.assertIn("; 1 of the 2 speeds of this calibration is in that "
                      "range.", now)
        self.assertIn("; 1 of the 2 calibrated speeds was in that range.",
                      after)

    def test_threshold_wide_open_is_every_speed(self):
        d = self.acting(tcoolthrs=1048575, thigh=0)
        now, _ = coolstep.warn("stepper_x", d, self.SPEEDS)
        self.assertIn("acting on this motor at every speed, set by", now)
        self.assertEqual(d["speeds_in"], [14, 14])


class Web:
    def set_span(self, a, b):
        pass

    def progress(self, frac, text):
        pass


class Passes(Exception):
    """Raised by the stand-in where the first pass would start."""


class RunnerWarns(unittest.TestCase):
    def runner(self, values=V24, kind="tmc5160", autotune=True):
        m = motor(kind, values)
        m.attached = False
        c = control({"stepper_x": m}, autotune=("stepper_x",) if autotune
                    else ())
        c.engine.load = lambda name, prof: None
        c.engine.set_enabled = lambda names, on: None
        said = []
        ml = types.SimpleNamespace(
            printer=c.printer, said=said, web=Web(), survey_accel=4000.,
            survey_cruise_s=0.6, _msg=lambda gcmd, text: said.append(text),
            _motor_names=lambda gcmd: ["stepper_x"],
            _cfg_limits=lambda: (500., 10000.), _stop_point=lambda: None)
        r = runner_mod.PhaseRunner(ml, c)
        r._chip = lambda gcmd, profile=None: ("adxl345", object(), "as asked")
        period = m.reference()[1]
        r._motor_setup = lambda gcmd, name, center: {
            "name": name, "stepper": m.stepper, "motor": m, "u": (1., 1.),
            "un": 0.7071, "half": 190., "period": period, "turn0": 0.}

        def first_pass(geo, corr):
            said.append("PASS")
            raise Passes()
        r._load_constant = first_pass
        return r, ml

    def test_said_before_the_passes_and_kept_in_the_run(self):
        r, ml = self.runner()
        meta = {"run_id": "20261222-200000", "warnings": [
            "stepper_x: CoolStep is enabled; it varies current with load, "
            "which can make phase correction less accurate.",
            "stepper_y: stealthChop is enabled (threshold 50.0); spreadCycle "
            "is the baseline for X/Y."]}
        with self.assertRaises(Passes):
            r.calibrate(Gcmd(), "/nonexistent", meta, [150., 150., 20.])
        cool = [i for i, t in enumerate(ml.said) if "CoolStep" in t]
        self.assertEqual(len(cool), 1, ml.said)
        self.assertLess(cool[0], ml.said.index("PASS"))
        line = ml.said[cool[0]]
        for part in ("stepper_x: CoolStep is acting on this motor",
                     "above about 30 mm/s of motor speed",
                     "set by TMC autotune",
                     "changes the motor current with the load, which can make "
                     "phase correction less accurate",
                     "The calibration goes ahead all the same",
                     "'semin: 0' to [autotune_tmc stepper_x]"):
            self.assertIn(part, line)
        d = meta["phase"]["coolstep"]["stepper_x"]
        self.assertEqual((d["state"], d["by"]), ("active", "TMC autotune"))
        self.assertAlmostEqual(d["speed"], 30.1, places=1)
        self.assertEqual(d["speeds_in"][1], 14)
        # the report's warning takes the place of discovery's shorter line
        self.assertEqual(len([w for w in meta["warnings"] if "CoolStep" in w]),
                         1)
        self.assertEqual(meta["warnings"][-1], d["text"])
        self.assertIn("stealthChop", meta["warnings"][0])
        json.dumps(meta)

    def test_nothing_said_when_it_cannot_act(self):
        for kind, values, state in (("tmc2209", V02, "idle"),
                                    ("tmc5160", MERC, "off")):
            r, ml = self.runner(values, kind)
            meta = {"run_id": "x", "warnings": []}
            with self.assertRaises(Passes):
                r.calibrate(Gcmd(), "/nonexistent", meta, [150., 150., 20.])
            self.assertEqual([t for t in ml.said if "CoolStep" in t], [])
            self.assertEqual(meta["warnings"], [])
            self.assertEqual(meta["phase"]["coolstep"]["stepper_x"]["state"],
                             state)

    def test_it_is_a_warning_not_a_refusal(self):
        r, ml = self.runner()
        with self.assertRaises(Passes):       # the passes are reached
            r.calibrate(Gcmd(), "/nonexistent",
                        {"run_id": "x", "warnings": []}, [150., 150., 20.])

    def test_a_driver_that_cannot_be_read_does_not_stop_the_run(self):
        r, ml = self.runner()
        r.control.coolstep = lambda name: 1 / 0
        meta = {"run_id": "x", "warnings": []}
        with self.assertRaises(Passes):
            r.calibrate(Gcmd(), "/nonexistent", meta, [150., 150., 20.])
        self.assertNotIn("phase", meta)
        # a runner without phase control (other tests build it so)
        self.assertIsNone(runner_mod.PhaseRunner(ml, None)._coolstep(
            Gcmd(), meta, "stepper_x", [10.], warn=True))

    def test_the_passes_profile_and_the_table_carry_the_record(self):
        m = motor("tmc5160", V24)
        self.assertEqual(runner_mod._cool_meta(m)["coolstep"]["state"],
                         "active")
        self.assertEqual(control_mod._setup_meta(m),
                         runner_mod._cool_meta(m))
        self.assertEqual(runner_mod._cool_meta(object()), {})
        p = tables.MotorProfile.constant(
            "stepper_x", m.reference()[1], {("pos", 2): (0.03, 0.)},
            eng.driver_fingerprint(m.tmc), meta=control_mod._setup_meta(m))
        self.assertEqual(p.meta["coolstep"]["state"], "active")
        self.assertIsNone(held(m, p))
        self.assertIn("is off now", held(m, p, semin=0))


class TheTableStoresTheRecord(unittest.TestCase):
    """Review finding 4: a calibration, the passes of a calibration and
    ACTION=SET each store the CoolStep record in the table they make. Losing
    it would turn every new table into an "old" one (judged by semin's
    number), and no other test would notice."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def rig(self, values=V24, kind="tmc5160"):
        """A PhaseRunner whose motor answers every correction c of every
        harmonic with a = d + G c, so calibrate() runs through all of its
        real steps: the passes, the table, the store."""
        m = motor(kind, values)
        m.attached = False
        m.mute_reason = "no profile"
        m.wrapper, m.pushed_ref, m.applied_mute = object(), None, None
        m.lib = types.SimpleNamespace(
            mc_phase_set_reference=lambda *a: None,
            mc_phase_set_mute=lambda w, v: None, mc_phase_sync=lambda w: 0)
        c = control({"stepper_x": m})
        loaded = []

        def load(name, prof):
            loaded.append(prof)
            m.profile = prof

        def set_enabled(names, on):
            m.attached = bool(on)
        c.engine.load, c.engine.set_enabled = load, set_enabled
        c.store = tables.ProfileStore(os.path.join(self.tmp, "phase"))
        os.makedirs(c.store.root)
        said = []
        ml = types.SimpleNamespace(
            printer=c.printer, said=said, web=Web(), survey_accel=4000.,
            survey_cruise_s=0.6, _msg=lambda gcmd, text: said.append(text),
            _motor_names=lambda gcmd: ["stepper_x"],
            _cfg_limits=lambda: (500., 10000.), _stop_point=lambda: None)
        r = runner_mod.PhaseRunner(ml, c)
        r._chip = lambda gcmd, profile=None: ("adxl345", object(), "as asked")
        period = m.reference()[1]
        r._motor_setup = lambda gcmd, name, center: {
            "name": name, "stepper": m.stepper, "motor": m, "u": (1., 1.),
            "un": 0.7071, "half": 190., "period": period, "turn0": 0.}
        import numpy as np
        r._pass = lambda geo, center, v, accel, chip: (
            np.zeros((4, 4)), np.zeros(4, dtype=np.int64))
        error, gain = {1: 0.2 + 0.1j, 2: 0.5j, 4: -0.3}, -50.

        def lockin(geo, s, mcu, v, harmonics):
            out = {}
            for d in tables.DIRS:
                out[d] = {}
                for h in harmonics:
                    pts = m.profile.series(d, h)
                    corr = cal.from_table(pts[0][1], pts[0][2]) if pts else 0j
                    out[d][h] = (error[h] + gain * corr, 1e-4)
            return out, {}
        r._lockin = lockin
        return r, m, c, loaded

    def calibrate(self, r):
        meta = {"run_id": "20261222-230000", "warnings": []}
        res = r.calibrate(Gcmd(SPEEDS="30,60"), os.path.join(self.tmp, "run"),
                          meta, [150., 150., 20.])
        return res, meta

    def test_a_calibration_stores_the_record_in_the_table_it_saves(self):
        r, m, c, loaded = self.rig()
        at_calibration = m.coolstep()
        self.assertEqual(at_calibration["state"], "active")
        res, meta = self.calibrate(r)
        # the file the correction is loaded from after a restart
        with open(c.store.path("stepper_x")) as f:
            stored = json.load(f)
        self.assertEqual(stored["source"],
                         "MotionCal calibration 20261222-230000")
        self.assertEqual(stored["meta"]["coolstep"], at_calibration)
        self.assertEqual(stored["meta"]["chip"], "adxl345")
        self.assertEqual(stored["meta"]["coolstep"]["fields"]["sgt"], 0)
        self.assertGreater(len(stored["series"]["pos"]), 0)
        # the same table is the one switched on, and the one in the result
        self.assertEqual(loaded[-1].source, stored["source"])
        self.assertEqual(loaded[-1].meta["coolstep"], at_calibration)
        self.assertTrue(m.attached)
        self.assertEqual(res["stepper_x"]["profile"]["meta"]["coolstep"],
                         at_calibration)
        self.assertEqual(res["stepper_x"]["coolstep"]["state"], "active")
        # and it is judged by the record, not as a table of 0.40.2
        back = c.store.load_active("stepper_x")
        self.assertIsNone(held(m, back))
        self.assertEqual(held(m, back, semin=0), (
            "driver setup changed: CoolStep was acting when this table was "
            "calibrated and is off now (semin: 2 -> 0)"))
        self.assertEqual(held(m, back, tcoolthrs=0), (
            "driver setup changed: CoolStep was acting when this table was "
            "calibrated and cannot act now (tcoolthrs: 156 -> 0)"))
        self.assertEqual(held(m, back, sgt=-1), ACTING_OTHER % "sgt: 0 -> -1")

    def test_every_calibration_pass_table_carries_it(self):
        r, m, c, loaded = self.rig()
        at_calibration = m.coolstep()
        self.calibrate(r)
        passes = [p for p in loaded
                  if p is not None and p.source == "calibration pass"]
        # two speeds, at least the four identification passes each
        self.assertGreaterEqual(len(passes), 8)
        for p in passes:
            self.assertEqual(p.meta.get("coolstep"), at_calibration)
            self.assertEqual(p.meta.get("ramp_speed"), runner_mod.CAL_RAMP)
        # a pass table is judged like any other: with CoolStep going off
        # in the middle of a calibration the pass is refused
        m.profile = passes[0]
        m.tmc.fields.values["semin"] = 0
        self.assertIn("is off now", m.mute_state())

    def test_a_calibration_where_coolstep_cannot_act(self):
        r, m, c, loaded = self.rig(V02, "tmc2209")
        res, meta = self.calibrate(r)
        with open(c.store.path("stepper_x")) as f:
            stored = json.load(f)
        self.assertEqual(stored["meta"]["coolstep"]["state"], "idle")
        self.assertEqual(stored["meta"]["coolstep"], m.coolstep())
        self.assertNotIn("sgt", stored["meta"]["coolstep"]["fields"])
        back = c.store.load_active("stepper_x")
        self.assertIsNone(held(m, back, semin=0))
        self.assertIn("is acting now", held(m, back, en_spreadcycle=0,
                                            tpwmthrs=0, tcoolthrs=500))

    def test_a_driver_without_semin_stores_none(self):
        vals = {k: v for k, v in V02.items()
                if k not in ("semin", "tcoolthrs", "seimin", "semax", "seup",
                             "sedn")}
        r, m, c, loaded = self.rig(vals, "tmc2208")
        self.calibrate(r)
        with open(c.store.path("stepper_x")) as f:
            stored = json.load(f)
        self.assertEqual(stored["meta"]["chip"], "adxl345")
        self.assertNotIn("coolstep", stored["meta"])

    def test_a_record_that_cannot_be_built_does_not_stop_the_calibration(self):
        import logging
        r, m, c, loaded = self.rig()
        real = drivercalc.coolstep_state
        drivercalc.coolstep_state = lambda *a: 1 / 0
        eng._JUDGE_FAILED[:] = []
        logging.disable(logging.CRITICAL)
        try:
            self.calibrate(r)
        finally:
            drivercalc.coolstep_state = real
            eng._JUDGE_FAILED[:] = []
            logging.disable(logging.NOTSET)
        with open(c.store.path("stepper_x")) as f:
            stored = json.load(f)
        # stored without a record: judged as a table of 0.40.2
        self.assertNotIn("coolstep", stored["meta"])
        back = c.store.load_active("stepper_x")
        self.assertIsNone(held(m, back))
        self.assertIn("was not recorded", held(m, back, semin=0))

    def set_command(self, m, **kw):
        c = control({"stepper_x": m})
        loaded = []
        c.engine.load = lambda name, prof: loaded.append(prof)
        c._report = lambda gcmd: None
        c.error = None
        c.cmd_PHASE(Gcmd(ACTION="SET", STEPPER="stepper_x", **kw))
        return loaded

    def test_action_set_stores_the_record(self):
        m = motor("tmc5160", V24)
        loaded = self.set_command(m, H=2, MAG=0.03, PHA=0.5)
        self.assertEqual(len(loaded), 1)
        p = loaded[0]
        self.assertEqual(p.source, "manual constant")
        self.assertEqual(p.meta["coolstep"], m.coolstep())
        self.assertEqual(p.meta["coolstep"]["state"], "active")
        self.assertEqual(p.fingerprint, eng.driver_fingerprint(m.tmc))
        self.assertIsNone(held(m, p))
        self.assertIn("is off now", held(m, p, semin=0))
        self.assertEqual(held(m, p, tcoolthrs=0), (
            "driver setup changed: CoolStep was acting when this table was "
            "calibrated and cannot act now (tcoolthrs: 156 -> 0)"))
        # where CoolStep cannot act the hand-set table survives semin 2 -> 0
        m = motor("tmc2209", V02)
        p = self.set_command(m, H=2, MAG=0.03)[0]
        self.assertEqual(p.meta["coolstep"]["state"], "idle")
        self.assertIsNone(held(m, p, semin=0))
        # MAG 0 clears the only term: no table at all
        self.assertEqual(self.set_command(m, H=2, MAG=0.), [None])

    def test_action_set_goes_on_when_the_record_cannot_be_built(self):
        import logging
        m = motor("tmc5160", V24)
        real = drivercalc.coolstep_state
        drivercalc.coolstep_state = lambda *a: 1 / 0
        logging.disable(logging.CRITICAL)
        try:
            p = self.set_command(m, H=2, MAG=0.03)[0]
        finally:
            drivercalc.coolstep_state = real
            logging.disable(logging.NOTSET)
        self.assertNotIn("coolstep", p.meta)
        self.assertIn("was not recorded", held(m, p, semin=0))


class Report(unittest.TestCase):
    def test_the_warning_is_in_the_calibration_report(self):
        d = control({"stepper_x": motor("tmc5160", V24)},
                    autotune=("stepper_x",)).coolstep("stepper_x")
        _, after = coolstep.warn("stepper_x", d, Warning.SPEEDS)
        meta = {"run_id": "20261222-200000", "created": 1798000000.,
                "version": "0.40.3", "warnings": [after],
                "phase": {"coolstep": {"stepper_x": d}}}
        html = phase_report.render(meta, "calibration", {})
        self.assertIn("<p class='warn'>stepper_x: CoolStep was acting on this "
                      "motor during the calibration, above about 30 mm/s of "
                      "motor speed", html)
        self.assertIn("[autotune_tmc stepper_x]", html)

    def test_a_run_of_0402_renders_without_it(self):
        meta = {"run_id": "20261221-101500", "created": 1798000000.,
                "version": "0.40.2", "warnings": []}
        html = phase_report.render(meta, "calibration", {})
        self.assertNotIn("CoolStep", html)


# -- discovery's warning ---------------------------------------------------------
class Discovery(unittest.TestCase):
    CFG = {"printer": {"kinematics": "corexy", "max_velocity": 300,
                       "max_accel": 3000},
           "stepper_x": {"rotation_distance": 40, "microsteps": 16,
                         "position_max": 300},
           "tmc5160 stepper_x": {"run_current": 0.9, "coolstep_threshold": 50},
           "stepper_y": {"rotation_distance": 40, "microsteps": 16,
                         "position_max": 300},
           "tmc5160 stepper_y": {"run_current": 0.9},
           "stepper_z": {"rotation_distance": 40, "microsteps": 16,
                         "position_max": 300},
           "tmc5160 stepper_z": {"run_current": 0.9, "coolstep_threshold": 5}}
    OLD = ("%s: CoolStep is enabled; it varies current with load, which can "
           "make phase correction less accurate.")
    ACTING = {"state": "active", "speed": 30.1, "speed_to": 670.7,
              "by": "TMC autotune"}

    def cool(self, info):
        return [w for w in info["warnings"] if "CoolStep" in w]

    def test_from_printer_cfg_alone_it_is_as_before(self):
        info = discovery.discover(self.CFG)
        self.assertEqual(self.cool(info), [self.OLD % "stepper_x",
                                           self.OLD % "stepper_z"])

    def test_follows_the_drivers_where_they_were_read(self):
        info = discovery.discover(self.CFG)
        fp = discovery.fingerprint(info)
        discovery.apply_coolstep(info, {"stepper_x": {"state": "idle"},
                                        "stepper_y": self.ACTING})
        self.assertEqual(self.cool(info), [
            self.OLD % "stepper_z",
            "stepper_y: CoolStep is acting above about 30 mm/s of motor speed "
            "(up to about 671 mm/s), set by TMC autotune; it varies the motor "
            "current with the load, which can make phase correction less "
            "accurate."])
        # warnings are not part of what stored results are tied to
        self.assertEqual(discovery.fingerprint(info), fp)
        # the same again changes nothing; a later state replaces it
        discovery.apply_coolstep(info, {"stepper_y": self.ACTING})
        self.assertEqual(len(self.cool(info)), 2)
        discovery.apply_coolstep(info, {"stepper_y": {"state": "off"}})
        self.assertEqual(self.cool(info), [self.OLD % "stepper_z"])

    def test_where_the_driver_says_nothing_printer_cfg_stays(self):
        info = discovery.discover(self.CFG)
        discovery.apply_coolstep(info, {"stepper_x": {"state": "idle"}})
        self.assertEqual(self.cool(info), [self.OLD % "stepper_z"])
        for state in ("unknown", None):
            discovery.apply_coolstep(info, {"stepper_x": {"state": state}})
            self.assertIn(self.OLD % "stepper_x", self.cool(info))
        discovery.apply_coolstep(info, {})
        discovery.apply_coolstep(info, {"no_such_stepper": self.ACTING})
        self.assertEqual(len(self.cool(info)), 2)

    def test_discover_takes_the_states(self):
        info = discovery.discover(self.CFG, coolstep={
            "stepper_x": {"state": "active", "speed": 8.25, "speed_to": None,
                          "by": "printer.cfg"}})
        self.assertIn("stepper_x: CoolStep is acting above about 8.2 mm/s of "
                      "motor speed, set in printer.cfg; it varies the motor "
                      "current with the load, which can make phase correction "
                      "less accurate.", self.cool(info))
        self.assertEqual(discovery.fingerprint(info),
                         discovery.fingerprint(discovery.discover(self.CFG)))

    def test_from_the_drivers_of_a_printer(self):
        c = control({"stepper_x": motor("tmc5160", V24),
                     "stepper_y": motor("tmc5160", MERC, name="stepper_y")},
                    autotune=("stepper_x", "stepper_y"))
        info = discovery.discover(self.CFG)
        discovery.apply_coolstep(info, c.coolstep_all())
        self.assertEqual(len(self.cool(info)), 2)
        self.assertTrue(self.cool(info)[1].startswith(
            "stepper_x: CoolStep is acting above about 30 mm/s of motor "
            "speed (up to about 671 mm/s), set by TMC autotune;"))


class KlipperModule(unittest.TestCase):
    """The hook in klippy_extras/motioncal.py: discovery's warning is brought
    up to the drivers when a run starts and when the status is asked for."""

    @classmethod
    def setUpClass(cls):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "motioncal_extra_coolstep",
            os.path.join(HERE, "..", "klippy_extras", "motioncal.py"))
        cls.ext = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.ext)

    def ml(self, phase):
        ml = self.ext.MotionCal.__new__(self.ext.MotionCal)
        ml.info = discovery.discover(Discovery.CFG)
        if phase is not None:
            ml.phase = phase
        return ml

    def test_refresh_follows_the_drivers(self):
        c = control({"stepper_x": motor("tmc5160", dict(V24, semin=0)),
                     "stepper_y": motor("tmc5160", V24, name="stepper_y")},
                    autotune=("stepper_y",))
        ml = self.ml(c)
        ml._coolstep_refresh()
        cool = [w for w in ml.info["warnings"] if "CoolStep" in w]
        self.assertEqual(len(cool), 2)                 # stepper_z's stays
        self.assertIn(Discovery.OLD % "stepper_z", cool)
        self.assertTrue(cool[1].startswith(
            "stepper_y: CoolStep is acting above about 30 mm/s"), cool)

    def test_refresh_never_raises(self):
        import logging
        logging.disable(logging.CRITICAL)
        try:
            before = self.ml(None).info["warnings"]
            for phase in (None, types.SimpleNamespace(
                    coolstep_all=lambda: 1 / 0), types.SimpleNamespace(
                    coolstep_all=lambda: {}), types.SimpleNamespace(
                    coolstep_all=lambda: {"stepper_x": "rubbish"})):
                ml = self.ml(phase)
                ml._coolstep_refresh()
                self.assertEqual(ml.info["warnings"], before)
            ml = self.ml(control({}))
            ml.info = None                         # discovery failed
            ml._coolstep_refresh()
        finally:
            logging.disable(logging.NOTSET)

    def test_the_hook_is_called_where_the_warnings_are_used(self):
        with open(os.path.join(HERE, "..", "klippy_extras",
                               "motioncal.py")) as f:
            src = f.read()
        new_run = src[src.index("    def _new_run("):]
        new_run = new_run[:new_run.index("return run_dir, meta")]
        self.assertLess(new_run.index("self._coolstep_refresh()"),
                        new_run.index('self.info.get("warnings", [])'))
        status = src[src.index("    def cmd_MOTIONCAL_STATUS("):]
        self.assertLess(status.index("self._coolstep_refresh()"),
                        status.index('for w in i["warnings"]'))


if __name__ == "__main__":
    unittest.main()
