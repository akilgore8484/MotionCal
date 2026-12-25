"""The two extruder tests (motioncal/exp_extruder.py): arithmetic, planning,
candidate staging, the winner rule, the analysis on synthetic recordings,
the safety refusals, and both tests against a pretend printer, including
that everything is put back on every way out.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import bisect
import json
import math
import os
import shutil
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from motioncal import cfgsave, exp_extruder as ex, runs  # noqa: E402
from motioncal.webapi import Stopped      # noqa: E402  (what the Stop button raises)

# an ADXL345 at 3200 samples per second: noise per axis in mm/s2 rms (0.75
# LSB rms X/Y and 1.1 LSB Z at 100 Hz in its datasheet, growing with the
# square root of the data rate; one LSB is 3.9 mg) and the size of one step
ADXL_NOISE = (160., 160., 240.)
ADXL_LSB = 38.25

# an Orbiter-like extruder: 4.69 mm of filament per motor turn, 1.8 degree
# motor, 16 microsteps, 1.75 mm filament, 0.4 mm nozzle
SD = ex.step_dist(4.69, 1.0, 200, 16)
GEO = ex.geometry(SD, 16, 200, 1.75)
LIM = {"max_velocity": 120., "max_accel": 800., "max_dist": 50.}
BASE = {"mode": "spread", "current": 0.85, "intpol": 1, "toff": 3, "hstrt": 5,
        "hend": 0, "tbl": 2}


class Arithmetic(unittest.TestCase):
    def test_orbiter_figures_are_derived(self):
        self.assertAlmostEqual(GEO["rev_mm"], 4.69, places=6)
        self.assertAlmostEqual(GEO["cycle_mm"], 4.69 / 50., places=6)
        area = ex.line_area(0.45, 0.2)
        self.assertAlmostEqual(area, 0.2 * 0.25 + math.pi * 0.01, places=9)
        # 100 mm/s of a 0.45 x 0.2 wall
        p = ex.at_flow(100. * area, GEO)
        self.assertAlmostEqual(p["rev_s"], 0.72, delta=0.005)
        self.assertAlmostEqual(p["el_hz"], 36.1, delta=0.1)
        self.assertAlmostEqual(p["fullsteps_s"], 4 * p["el_hz"])
        self.assertAlmostEqual(ex.wall_spacing(GEO, area, 1), 2.77, delta=0.005)
        self.assertAlmostEqual(ex.wall_spacing(GEO, area, 4), 0.69, delta=0.005)
        self.assertAlmostEqual(ex.wall_speed(100. * area, area), 100.)

    def test_spacing_does_not_depend_on_speed_and_table_has_the_three_lines(self):
        area = ex.line_area(0.45, 0.2)
        t = ex.spacing_table(GEO, area)
        self.assertEqual([r["order"] for r in t], [1, 2, 4])
        self.assertAlmostEqual(t[0]["mm"] / t[2]["mm"], 4.)
        # wall laid during one electrical cycle = wall speed / electrical Hz
        for flow in (3., 12., 30.):
            p = ex.at_flow(flow, GEO)
            self.assertAlmostEqual(ex.wall_speed(flow, area) / p["el_hz"], t[0]["mm"])

    def test_gear_ratio_forms(self):
        self.assertEqual(ex.gear_ratio(None), 1.)
        self.assertAlmostEqual(ex.gear_ratio("7.5:1"), 7.5)
        self.assertAlmostEqual(ex.gear_ratio("80:20, 57:11"), 4. * 57. / 11.)
        self.assertAlmostEqual(ex.gear_ratio([[50., 10.]]), 5.)
        self.assertAlmostEqual(ex.gear_ratio((50., 10.)), 5.)
        with self.assertRaises(ValueError):
            ex.gear_ratio("7.5")
        # a geared config gives the same motor geometry as the plain one
        sd = ex.step_dist(4.69 * 7.5, ex.gear_ratio("7.5:1"), 200, 16)
        self.assertAlmostEqual(sd, SD)

    def test_bad_inputs_are_refused(self):
        with self.assertRaises(ex.ExtruderError):
            ex.line_area(0.15, 0.2)
        with self.assertRaises(ex.ExtruderError):
            ex.geometry(0., 16, 200, 1.75)
        with self.assertRaises(ex.ExtruderError):
            ex.flow_list(10., 5., 4)


class Planning(unittest.TestCase):
    def test_default_plan(self):
        pl = ex.plan_test(GEO, LIM)
        pts = pl["points"]
        self.assertEqual(len(pts), ex.FLOW_POINTS)
        self.assertAlmostEqual(pts[0]["flow"], 2.0)
        self.assertAlmostEqual(pts[-1]["flow"], 35.0)
        self.assertAlmostEqual(pts[0]["rev_s"], 0.18, delta=0.01)
        self.assertAlmostEqual(pts[-1]["rev_s"], 3.10, delta=0.01)
        for p in pts:
            self.assertLessEqual(p["speed"], LIM["max_velocity"])
            self.assertLessEqual(p["accel"], LIM["max_accel"])
            self.assertLessEqual(p["dist"], LIM["max_dist"])
            self.assertGreaterEqual(p["hold"] * p["el_hz"], ex.MIN_CYCLES)
        self.assertFalse(pl["skipped"])
        self.assertTrue(40. < pl["seconds"] < 120.)
        self.assertEqual(pl["accel"], ex.ACCEL)

    def test_velocity_cap_is_said_and_the_cap_is_tested(self):
        lim = dict(LIM, max_velocity=5.)        # 12 mm3/s
        pl = ex.plan_test(GEO, lim)
        top = 5. * GEO["filament_area"]
        self.assertTrue(pl["skipped"])
        self.assertIn("max_extrude_only_velocity", pl["skipped"][0]["why"])
        self.assertTrue(all(p["speed"] <= 5. for p in pl["points"]))
        self.assertAlmostEqual(pl["points"][-1]["flow"], top, delta=0.05)
        self.assertTrue(pl["notes"])

    def test_distance_limit_shortens_then_skips(self):
        lim = dict(LIM, max_dist=6.)
        pl = ex.plan_test(GEO, lim)
        for p in pl["points"]:
            self.assertLessEqual(p["dist"], 6. + 1e-9)
            self.assertGreaterEqual(p["hold"], ex.MIN_HOLD)
        self.assertTrue(any("max_extrude_only_distance" in s["why"] for s in pl["skipped"]))

    def test_accel_above_the_extruders_limit_is_refused(self):
        with self.assertRaises(ex.ExtruderError):
            ex.plan_test(GEO, LIM, accel=900.)
        self.assertEqual(ex.plan_test(GEO, dict(LIM, max_accel=200.))["accel"], 200.)

    def test_nothing_runnable_is_an_error_with_the_reason(self):
        with self.assertRaises(ex.ExtruderError) as c:
            ex.plan_test(GEO, dict(LIM, max_velocity=0.1))
        self.assertIn("max_extrude_only_velocity", str(c.exception))

    def test_a_distance_limit_of_zero_is_a_refusal_not_no_limit(self):
        with self.assertRaises(ex.ExtruderError) as c:
            ex.plan_test(GEO, dict(LIM, max_dist=0.))
        self.assertIn("max_extrude_only_distance is 0", str(c.exception))
        # no limit known is something else
        self.assertTrue(ex.plan_test(GEO, dict(LIM, max_dist=None))["points"])

    def test_a_flow_that_cannot_get_eight_cycles_is_left_out(self):
        # an ungeared extruder: one electrical cycle is 0.67 mm of filament
        geo = ex.geometry(ex.step_dist(33.5, 1.0, 200, 16), 16, 200, 1.75)
        pl = ex.plan_test(geo, LIM)
        self.assertTrue(pl["skipped"])
        self.assertAlmostEqual(pl["skipped"][0]["flow"], 2.0)
        self.assertIn("electrical cycles", pl["skipped"][0]["why"])
        for q in pl["points"]:
            self.assertGreaterEqual(q["hold"] * q["el_hz"], ex.MIN_CYCLES - 1e-6)
        # a longer hold brings the slow flow back
        self.assertFalse(ex.plan_test(geo, LIM, hold=4.)["skipped"])

    def test_long_is_four_times_at_speed_and_never_past_the_limits(self):
        a, b = ex.plan_test(GEO, LIM), ex.plan_test(GEO, LIM, long=True)
        self.assertAlmostEqual(b["hold"], ex.LONG_FACTOR * a["hold"])
        self.assertTrue(b["long"] and not a["long"])
        self.assertGreater(b["seconds"], 2.5 * a["seconds"])
        for q in b["points"]:
            self.assertLessEqual(q["dist"], LIM["max_dist"] + 1e-9)
        self.assertEqual(ex.plan_test(GEO, LIM, hold=6., long=True)["hold"], ex.HOLD_MAX)


class States(unittest.TestCase):
    def test_mode_is_read_the_way_klipper_sets_it(self):
        # TMC2209: no option, stealthchop_threshold 0, 999999, a speed
        self.assertEqual(ex.mode_of({"en_spreadcycle": 1, "tpwmthrs": 0xfffff}), "spread")
        self.assertEqual(ex.mode_of({"en_spreadcycle": 0, "tpwmthrs": 0xfffff}), "spread")
        self.assertEqual(ex.mode_of({"en_spreadcycle": 0, "tpwmthrs": 0}), "stealth")
        self.assertEqual(ex.mode_of({"en_spreadcycle": 0, "tpwmthrs": 300}), "mixed")
        # TMC5160 / 2240
        self.assertEqual(ex.mode_of({"en_pwm_mode": 0, "tpwmthrs": 0}), "spread")
        self.assertEqual(ex.mode_of({"en_pwm_mode": 1, "tpwmthrs": 0}), "stealth")
        self.assertEqual(ex.mode_of({"toff": 3}), "spread")

    def test_mode_fields_are_what_saving_leaves(self):
        f = {"en_spreadcycle": 1, "tpwmthrs": 0xfffff}
        self.assertEqual(ex.mode_fields(f, "stealth"), {"en_spreadcycle": 0, "tpwmthrs": 0})
        self.assertEqual(ex.mode_fields(f, "spread"),
                         {"en_spreadcycle": 0, "tpwmthrs": 0xfffff})
        self.assertEqual(ex.mode_fields({"en_pwm_mode": 0}, "stealth"),
                         {"en_pwm_mode": 1, "tpwmthrs": 0})
        with self.assertRaises(ex.ExtruderError):
            ex.mode_fields({"toff": 3}, "stealth")

    def test_options_for_a_result(self):
        o = ex.options_for({"mode": "stealth", "current": 0.6123, "hstrt": 2,
                            "intpol": 0})
        self.assertEqual(o, {"driver_hstrt": 2, "stealthchop_threshold": 999999,
                             "run_current": 0.612, "interpolate": "False"})
        self.assertEqual(ex.options_for({"mode": "spread"}), {"stealthchop_threshold": 0})

    def test_changes_and_labels(self):
        st = dict(BASE, mode="stealth", current=0.6, hend=3)
        self.assertEqual(ex.changes(BASE, st), {"mode": "stealth", "current": 0.6,
                                                "hend": 3})
        self.assertEqual(ex.changes(BASE, dict(BASE)), {})
        self.assertIn("StealthChop", ex.state_label(st))
        self.assertIn("0.60 A", ex.state_label(st))
        self.assertNotEqual(ex.state_key(st), ex.state_key(BASE))
        self.assertTrue(ex.cautions({"current": 0.6}))
        self.assertEqual(len(ex.cautions({"current": 0.6, "mode": "stealth"})), 2)
        self.assertFalse(ex.cautions({"hstrt": 2}))


class Staging(unittest.TestCase):
    def test_the_mode_lever_is_the_other_mode_at_the_same_current(self):
        a = ex.stage_mode(BASE, True)
        self.assertEqual([s["mode"] for s in a], ["stealth"])
        self.assertEqual(ex.changes(BASE, a[0]), {"mode": "stealth"})
        self.assertEqual(ex.stage_mode(BASE, False), [])
        self.assertEqual([s["mode"] for s in ex.stage_mode(dict(BASE, mode="stealth"),
                                                           True)], ["spread"])

    def test_the_current_lever_is_one_step_each_way_and_never_more_than_ten_per_cent(self):
        # a TMC2209 with 0.110 ohm at 0.70 A: steps of 0.0306 A, the driver holds 0.704
        step = 0.18 / (32. * 0.130 * math.sqrt(2.))
        cp = ex.current_steps(0.70, held_of(step), True, 2.0, 1.0,
                              "ldo-36sth20-1004ahg(xh)")
        self.assertEqual(cp["left_out"], [])
        self.assertAlmostEqual(cp["ref_held"], 23 * step, places=6)
        # two steps down is -8.7 %, three would be -13 %; the same upwards
        self.assertAlmostEqual(cp["lo_held"], 21 * step, places=6)
        self.assertAlmostEqual(cp["hi_held"], 25 * step, places=6)
        self.assertEqual((cp["lo_pct"], cp["hi_pct"]), (-8.7, 8.7))
        for k in ("lo", "hi"):
            # the request is a whole number of mA that gives exactly that step
            self.assertEqual(cp[k], round(cp[k], 3))
            self.assertAlmostEqual(held_of(step)(cp[k]), cp[k + "_held"], places=9)
            self.assertLessEqual(abs(cp[k + "_held"] / cp["ref_held"] - 1.),
                                 ex.CURRENT_STEP)
        self.assertEqual(ex.steps_text(cp), "0.64 A (-8.7 %) and 0.76 A (+8.7 %)")
        base = dict(BASE, current=cp["ref_held"], cur_req=0.7, cur_raw={"irun": 22})
        a = ex.stage_current(base, cp)
        self.assertEqual([(s["current"], s["cur_held"], s["cur_pct"]) for s in a],
                         [(cp["lo"], cp["lo_held"], -8.7), (cp["hi"], cp["hi_held"], 8.7)])
        # a step is asked for as it is, not by what the start remembered
        self.assertTrue(all("cur_req" not in s and "cur_raw" not in s for s in a))
        # nothing but the current differs, and the exact mode registers stay
        base = dict(base, raw_mode={"en_spreadcycle": 0, "tpwmthrs": 220}, mode="mixed")
        for s in ex.stage_current(base, cp):
            self.assertEqual(list(ex.changes(base, s)), ["current"])
            self.assertEqual(s["raw_mode"], base["raw_mode"])
        self.assertEqual(ex.CURRENT_STEP, 0.10)

    def test_ten_per_cent_is_a_ceiling_whatever_the_drivers_steps(self):
        # every sense resistor and current of the review, and a sweep: the
        # held current of a step is never more than 10 % from the held
        # current of the configured one, and no nearer step was passed over
        worst = 0.
        for rs in (0.075, 0.100, 0.110, 0.220):
            step = 0.18 / (32. * (rs + 0.020) * math.sqrt(2.))
            f = held_of(step)
            for k in range(20, 140):
                ref = k / 100.
                if ref > 31 * step:
                    continue
                cp = ex.current_steps(ref, f, True, 9., None)
                for d in ("lo", "hi"):
                    if cp[d] is None:
                        continue
                    r = cp[d + "_held"] / cp["ref_held"] - 1.
                    self.assertLessEqual(abs(r), ex.CURRENT_STEP + 1e-9, (rs, ref, d))
                    self.assertAlmostEqual(f(cp[d]), cp[d + "_held"], places=9)
                    worst = max(worst, abs(r))
                    # the next step further out would be over the bound
                    nxt = cp[d + "_held"] + (step if d == "hi" else -step)
                    if 0 < nxt <= 31 * step + 1e-9:
                        self.assertGreater(abs(nxt / cp["ref_held"] - 1.),
                                           ex.CURRENT_STEP, (rs, ref, d))
        self.assertGreater(worst, 0.09)     # and the bound is really used
        # a coarse driver: one step is 14 % -> nothing inside the bound, both left out
        cp = ex.current_steps(0.21, held_of(0.03), True, 2.0, None)
        self.assertEqual((cp["lo"], cp["hi"]), (None, None))
        self.assertEqual(len(cp["left_out"]), 2)
        self.assertIn("no current step between", cp["left_out"][0])

    def test_the_step_up_is_left_out_above_the_motors_rating_or_the_drivers_limit(self):
        f = held_of(STEP)
        # 0.949 A held + one step = 0.979, + two = 1.010: a motor rated 1.0 A
        # allows one step, a motor rated 0.97 A none
        cp = ex.current_steps(0.95, f, True, 2.0, 1.0, "some-motor")
        self.assertAlmostEqual(cp["hi_held"], 32 * STEP, places=6)
        self.assertLessEqual(cp["hi_held"], 1.0)
        cp = ex.current_steps(0.95, f, True, 2.0, 0.97, "some-motor")
        self.assertIsNotNone(cp["lo"])
        self.assertIsNone(cp["hi"])
        self.assertIn("above the rated current of the motor some-motor (0.97 A)",
                      cp["left_out"][0])
        self.assertIn("the next current the driver can hold, 0.98 A", cp["left_out"][0])
        # what Klipper sets on the driver at most comes first
        cp = ex.current_steps(0.95, f, True, 0.96, 5.0)
        self.assertIsNone(cp["hi"])
        self.assertIn("Klipper sets no more than 0.96 A on this driver", cp["left_out"][0])
        # an unknown motor: the step is tried, and the plan says the motor is unknown
        cp = ex.current_steps(0.85, f, True, 2.0, None)
        self.assertEqual((round(cp["hi_held"], 3), cp["motor_max"]), (0.918, None))
        # an unreadable current: nothing
        for bad in (None, float("nan"), float("inf"), 0., -1.):
            cp = ex.current_steps(bad, f)
            self.assertEqual((cp["lo"], cp["hi"]), (None, None))
            self.assertTrue(cp["left_out"])

    def test_the_step_up_only_where_the_limit_is_known_and_never_past_a_refusal(self):
        f = held_of(STEP)
        # not a TMC2208 / TMC2209: the step down only, and the reason
        cp = ex.current_steps(0.85, f, False, 2.0, 1.0)
        self.assertIsNotNone(cp["lo"])
        self.assertIsNone(cp["hi"])
        self.assertEqual(cp["left_out"], [ex.UP_ONLY])
        # a request the firmware would refuse is never a step
        cp = ex.current_steps(0.85, held_of(STEP, refuse_above=0.88), True, 2.0, None)
        self.assertLessEqual(cp["hi"], 0.88)
        self.assertAlmostEqual(cp["hi_held"], 29 * STEP, places=6)
        # nothing can be worked out: nothing is tried
        cp = ex.current_steps(0.85, None)
        self.assertEqual((cp["lo"], cp["hi"]), (None, None))
        cp = ex.current_steps(0.85, held_of(STEP, refuse_above=0.1))
        self.assertEqual((cp["lo"], cp["hi"]), (None, None))
        # the driver holds something that is not the configured current
        cp = ex.current_steps(0.85, f, True, 2.0, None, live=0.60)
        self.assertEqual((cp["lo"], cp["hi"]), (None, None))
        self.assertIn("a current is in use that is not saved", cp["left_out"][0])
        # a current MotionCal saved before: no further up than 10 % from the first
        cp = ex.current_steps(0.918, f, True, 2.0, None, up_bound=0.857 * 1.1,
                              up_bound_why="already raised")
        self.assertIsNotNone(cp["lo"])
        self.assertIsNone(cp["hi"])
        self.assertIn("already raised", cp["left_out"][0])
        # a driver that rounds down (Kalico's TMC5160): still inside the bound
        g = held_of(STEP, floors=True)
        cp = ex.current_steps(0.85, g, True, 2.0, None)
        for d in ("lo", "hi"):
            self.assertLessEqual(abs(cp[d + "_held"] / cp["ref_held"] - 1.), 0.10)
            self.assertAlmostEqual(g(cp[d]), cp[d + "_held"], places=9)

    def test_a_state_in_the_starting_mode_keeps_the_starting_registers(self):
        base = dict(BASE, mode="mixed", raw_mode={"en_spreadcycle": 0, "tpwmthrs": 220})
        a = ex.stage_mode(base, True)
        self.assertEqual(sorted(st["mode"] for st in a), ["spread", "stealth"])
        self.assertTrue(all("raw_mode" not in st for st in a))
        for st in ex.stage_chopper(base) + ex.stage_interpolate(base):
            self.assertEqual(st["raw_mode"], base["raw_mode"])


def held_of(step, floors=False, refuse_above=None):
    """What a driver with this step size holds for a request."""
    def f(req):
        if refuse_above is not None and req > refuse_above:
            raise ex.ExtruderError("the firmware would refuse this current")
        x = req / step
        return (max(0, min(31, (int(math.floor(x + 1e-9)) if floors
                                else int(x + .5)) - 1)) + 1) * step
    return f


STEP = 0.857 / 28.          # the pretend driver's current step
CP = ex.current_steps(0.85, held_of(STEP), True, 2.0, 1.0, "motor")


def replay(level, sigma, rng, base=None, stages=ex.STAGES, quick=False, user=None):
    """A whole tune at score level: the real order of measurements
    (tune_sequence) and the real verdicts (judge_row), with made-up
    readings: level(state) plus noise of spread sigma. Returns (result of
    tune_sequence, {lever: verdict of its claimed row or None}, states
    measured)."""
    base = dict(base or dict(BASE, raw_mode={"en_spreadcycle": 0, "tpwmthrs": 0xfffff}))
    seen, logs, search = [], [], {}

    def read(st):
        return level(st) + rng.normal(0., sigma)

    def begin():
        logs.extend([read(base), read(base)])
        return list(logs)

    def meas(st, stage, role):
        seen.append((stage, role, st))
        v = read(st)
        if role is None:
            if ex.state_key(st) == ex.state_key(base):
                logs.append(v)
            else:
                search.setdefault(ex.state_key(st), []).append(v)
        return v
    res = ex.tune_sequence(base, {
        "stages": list(stages), "quick": quick, "can_stealth": True, "toff_ok": True,
        "dtype": "tmc2209", "clock": 12e6, "user": user, "currents": CP},
        begin, meas)
    cb = res["closing"]["base"]
    sig = ex.pooled_scatter([logs, cb] + [v for k, v in res["closing"].items()
                                          if k != "base"])
    verdicts = {}
    for lv in res["levers"]:
        k = lv["claimed"]
        verdicts[lv["lever"]] = ex.judge_row(search[k], logs, sig,
                                             res["closing"][lv["lever"]], cb) if k else None
    return res, verdicts, seen


class Judging(unittest.TestCase):
    BASE3 = [1.0, 1.02, 0.98]

    def test_quieter_comes_from_the_closing_rounds_alone(self):
        j = ex.judge_row([0.2], self.BASE3, 0.05, [0.5, 0.52, 0.49], [1.0, 1.01, 0.99])
        self.assertEqual((j["status"], j["confirmed"]), ("quieter", True))
        # the gain is the closing rounds', not the (flattering) first reading's
        self.assertAlmostEqual(j["gain_pct"], 100 * (1 - math.exp(-0.497)), delta=1.)
        self.assertEqual(j["rounds"], 4)
        # the spread is never taken to be below MIN_SCATTER
        self.assertEqual(ex.pooled_scatter([[1.0, 1.0, 1.0]]), ex.MIN_SCATTER)

    def test_fewer_than_three_rounds_never_confirm(self):
        j = ex.judge_row([0.5], self.BASE3, 0.05, [0.5, 0.52], [1.0, 1.01])
        self.assertEqual((j["status"], j["confirmed"]), ("same", False))
        self.assertIn("not completed", j["why"])

    def test_within_the_spread_or_one_round_against_it_is_no_useful_difference(self):
        j = ex.judge_row([0.9], [1.0, 1.1, 0.9], 0.1, [0.93, 0.95, 0.9], [1.0, 1.05, 0.95])
        self.assertEqual(j["status"], "same")
        self.assertIn("closing rounds did not show a gain", j["why"])
        # a large mean gain, but one round where it was no quieter
        j = ex.judge_row([0.3], self.BASE3, 0.05, [0.3, 0.3, 1.01], [1.0, 1.0, 1.0])
        self.assertEqual(j["status"], "same")

    def test_a_single_reading_is_never_quieter_but_may_be_louder(self):
        j = ex.judge_row([0.5], self.BASE3, 0.05)
        self.assertEqual((j["status"], j["confirmed"]), ("unconfirmed", False))
        self.assertIn("not measured in closing rounds", j["why"])
        j = ex.judge_row([1.3], self.BASE3, 0.05)
        self.assertEqual(j["status"], "louder")
        self.assertLess(j["gain_pct"], 0.)
        j = ex.judge_row([1.04], self.BASE3, 0.05)
        self.assertEqual((j["status"], j["why"]), ("same", ""))
        self.assertEqual(ex.judge_row([], self.BASE3, 0.05)["status"], "same")

    def test_what_claims_a_place_in_the_closing_rounds(self):
        self.assertTrue(ex.claims([0.8], [1.0, 1.0, 1.0], 0.05))
        self.assertFalse(ex.claims([0.95], [1.0, 1.0, 1.0], 0.05))
        self.assertFalse(ex.claims([1.2], [1.0, 1.0, 1.0], 0.05))
        self.assertFalse(ex.claims([], [1.0], 0.05))

    def test_the_order_of_a_tune(self):
        rng = np.random.default_rng(3)
        res, v, seen = replay(lambda st: -0.36 if st["mode"] == "stealth" else 0., 0.03, rng)
        # every lever was tried, in order, each against the starting settings
        self.assertEqual([lv["lever"] for lv in res["levers"]], list(ex.STAGES))
        base = dict(BASE)
        for stage, role, st in seen:
            if stage in ex.STAGES:
                ch = ex.changes(base, st)
                self.assertTrue(set(ch) <= set(ex.LEVER_KEYS[stage]), (stage, ch))
        # the mode lever claimed and was confirmed; the gain is the mode's
        self.assertTrue(v["mode"]["confirmed"])
        self.assertAlmostEqual(v["mode"]["gain_pct"], 30., delta=6.)
        lead = [st for stage, role, st in seen if role == "mode"]
        self.assertEqual(len(lead), ex.CLOSING_ROUNDS)
        self.assertEqual(ex.changes(base, lead[0]), {"mode": "stealth"})
        # no setting of another lever is confirmed
        self.assertFalse(any(v[k] and v[k]["confirmed"] for k in v if k != "mode"))
        # the starting settings are measured again after every lever
        stages = [stage for stage, role, st in seen if role is None]
        self.assertEqual(stages.count("baseline"), len(res["levers"]))
        # every closing round measures the start once, whatever the number of claims
        self.assertEqual(len(res["closing"]["base"]), ex.CLOSING_ROUNDS)
        # the current lever tried exactly the two steps
        cur = [st["current"] for stage, role, st in seen if stage == "current"]
        self.assertEqual(cur, [CP["lo"], CP["hi"]])

    def test_chopper_timing_is_not_tried_where_it_does_not_act(self):
        for mode, word in (("mixed", "switches between StealthChop and SpreadCycle"),
                           ("stealth", "runs in StealthChop")):
            base = dict(BASE, mode=mode, raw_mode={"en_spreadcycle": 0, "tpwmthrs": 220})
            rng = np.random.default_rng(4)
            res, v, seen = replay(lambda st: 0., 0.01, rng, base=base,
                                  stages=("chopper", "toff", "interpolate"))
            self.assertEqual([lv["lever"] for lv in res["levers"]], ["interpolate"])
            self.assertTrue(any(word in n for n in res["notes"]))

    def test_nothing_claimed_means_no_closing_rounds(self):
        rng = np.random.default_rng(5)
        res, v, seen = replay(lambda st: 0.3 if ex.changes(BASE, st) else 0., 0.02, rng)
        self.assertEqual(res["closing"], {"base": []})
        self.assertFalse([1 for stage, role, st in seen if stage == "closing"])

    def test_noise_alone_is_hardly_ever_called_quieter(self):
        rng = np.random.default_rng(11)
        n, hits = 4000, dict.fromkeys(ex.STAGES, 0)
        for _ in range(n):
            res, v, _ = replay(lambda st: 0., 0.075, rng)
            for k, j in v.items():
                hits[k] += bool(j and j["confirmed"])
        for k, h in hits.items():
            self.assertLess(h / float(n), 0.005, (k, hits))
        self.assertLess(sum(hits.values()) / float(n), 0.01, hits)


# ------------------------------------------------------------------ synthetic recordings
def recording(flow, amp_by_order, noise=ADXL_NOISE, rate=3200., hold=1.5, accel=500.,
              res_hz=None, seed=1, geo=GEO, turning_noise=0., other_hz=None,
              other_amp=0.):
    """A recording as the test saves it: out and back at one flow, the
    toolhead shaking at the given orders of the electrical frequency. The
    sensor noise is an ADXL345's unless told otherwise. turning_noise: more
    broadband noise while the motor turns; other_hz / other_amp: a vibration
    at a fixed frequency that is not in time with the motor."""
    p = ex.at_flow(flow, geo)
    v = p["speed"]
    dist, hold, ramp = ex.stroke(v, hold, accel, 50.)
    T = hold + 2 * ramp

    def pos_at(tt):             # filament mm, retract first
        out = np.zeros_like(tt)
        for t0, sign in ((ex.LEAD, -1.), (ex.LEAD + T + ex.GAP, 1.)):
            u = np.clip(tt - t0, 0., T)
            d = np.where(u < ramp, .5 * accel * u * u,
                         np.where(u < ramp + hold, .5 * v * ramp + v * (u - ramp),
                                  dist - .5 * accel * (T - u) ** 2))
            out += sign * d
        return out
    end = 2 * ex.LEAD + 2 * T + ex.GAP
    t = 100. + np.arange(0., end, 1. / rate)
    x = pos_at(t - 100.) / geo["step_dist"]             # microsteps, smooth
    vel = np.gradient(x, t)
    phases = 4. * geo["microsteps"]
    theta = 2 * math.pi * x / phases
    rng = np.random.default_rng(seed)
    xyz = rng.normal(0., 1., (len(t), 3)) * np.asarray(noise, float)
    xyz[:, 2] += 9806.65
    moving = np.abs(vel) > 1.
    if turning_noise:
        xyz += rng.normal(0., turning_noise, (len(t), 3)) * moving[:, None]
    if other_hz:
        xyz[:, 0] += other_amp * np.cos(2 * math.pi * other_hz * t) * moving
    for k, a in amp_by_order.items():
        f = k * np.abs(vel) / phases
        gain = 1. if res_hz is None else 1. / np.sqrt(
            (1 - (f / res_hz) ** 2) ** 2 + (2 * 0.06 * f / res_hz) ** 2)
        xyz[:, 0] += a * gain * np.cos(k * theta + 0.4) * moving
    pt = np.arange(t[0], t[-1], ex.GRID)
    pos = np.round(pos_at(pt - 100.) / geo["step_dist"]).astype(np.int64)
    arrays = {"t": t, "xyz": xyz.astype(np.float32), "pt": pt, "pos": pos}
    info = {"kind": "point", "flow": flow, "speed": v, "rev_s": p["rev_s"],
            "ramp_t": ramp, "hold": hold, "phases": phases,
            "steps_s": v / geo["step_dist"]}
    return arrays, info


class Measuring(unittest.TestCase):
    def test_windows_are_the_two_strokes_at_speed(self):
        arrays, info = recording(9., {})
        w = ex.cruise_windows(arrays["pt"], arrays["pos"], info["ramp_t"])
        self.assertEqual([d for _, _, d in w], [-1, 1])
        for t0, t1, _ in w:
            self.assertTrue(1.2 < t1 - t0 <= 1.5)
        self.assertEqual(ex.cruise_windows(arrays["pt"], np.zeros(len(arrays["pt"])), 0.), [])

    def test_a_known_line_is_recovered_and_noise_is_not_called_a_line(self):
        arrays, info = recording(9., {1: 6., 2: 3.}, noise=20.)
        m = ex.measure(arrays, info)
        self.assertNotIn("error", m)
        self.assertAlmostEqual(m["lines"]["1"]["amp"], 6., delta=0.9)
        self.assertAlmostEqual(m["lines"]["2"]["amp"], 3., delta=0.9)
        self.assertTrue(m["lines"]["1"]["seen"] and m["lines"]["2"]["seen"])
        self.assertFalse(m["lines"]["4"]["seen"])
        self.assertAlmostEqual(m["lines"]["1"]["hz"], ex.at_flow(9., GEO)["el_hz"], delta=0.2)
        self.assertAlmostEqual(m["steps_s"], info["steps_s"], delta=0.01 * info["steps_s"])
        self.assertNotIn("speed_off", m)
        quiet = ex.measure(*recording(9., {}))
        self.assertFalse(any(v["seen"] for v in quiet["lines"].values()))

    def test_what_an_adxl345_can_and_cannot_see(self):
        # with the sensor's real noise a strong line is seen, a weak one is
        # not, and the recording says how strong a line would have to be
        m = ex.measure(*recording(9., {1: 150.}))
        self.assertTrue(m["lines"]["1"]["seen"])
        self.assertAlmostEqual(m["lines"]["1"]["amp"], 150., delta=25.)
        self.assertTrue(25. < m["detect"] < 80., m["detect"])
        seen = sum(ex.measure(*recording(9., {1: 15.}, seed=k))["lines"]["1"]["seen"]
                   for k in range(10))
        self.assertEqual(seen, 0)
        # four times as long at speed: half the noise in a line
        long = ex.measure(*recording(9., {1: 150.}, hold=6.))
        self.assertLess(long["detect"], 0.65 * m["detect"])

    def test_a_line_above_the_sensors_range_is_left_out_not_made_up(self):
        # an 800 samples-per-second sensor: the 4x line at 35 mm3/s (621 Hz)
        # is out of its reach; an unrelated vibration must not be taken for it
        el = ex.at_flow(35., GEO)["el_hz"]
        alias = 800. - 4 * el
        arrays, info = recording(35., {}, rate=800., noise=20., other_hz=alias,
                                 other_amp=100.)
        m = ex.measure(arrays, info)
        self.assertTrue(m["lines"]["4"]["out"])
        self.assertFalse(m["lines"]["4"]["seen"])
        self.assertIsNone(m["lines"]["4"]["amp"])
        self.assertNotIn("out", m["lines"]["1"])
        self.assertAlmostEqual(m["sample_hz"], 800., delta=2.)

    def test_too_few_cycles_never_count_as_seen(self):
        geo = ex.geometry(ex.step_dist(33.5, 1.0, 200, 16), 16, 200, 1.75)
        hits = 0
        for k in range(5):
            arrays, info = recording(2., {1: 400.}, geo=geo, seed=k)
            hits += ex.measure(arrays, info)["lines"]["1"]["seen"]
        self.assertEqual(hits, 0)

    def test_no_stroke_is_an_error_not_a_number(self):
        arrays, info = recording(9., {})
        arrays["pos"] = np.zeros(len(arrays["pt"]), dtype=np.int64)
        self.assertIn("error", ex.measure(arrays, info))


def save_test_run(run_dir, amp=None, res_hz=120., noise=20., **more):
    """Write a vibration-test run the way run_test does."""
    pl = ex.plan_test(GEO, LIM)
    line = {"width": 0.45, "height": 0.2, "area": ex.line_area(0.45, 0.2)}
    meta = {"extruder": {"geo": GEO, "line": line, "plan": pl, "config": {},
                         "driver": None, "after": "left on"}}
    rng = np.random.default_rng(5)
    for name in ("floor0", "floor1"):
        runs.save_npz(os.path.join(run_dir, runs.RAW, "ext_%s_chip.npz" % name),
                      {"t": np.arange(3200) / 3200.,
                       "xyz": rng.normal(0, noise, (3200, 3)).astype(np.float32)},
                      {"kind": "floor", "chip": "chip"})
    for k, p in enumerate(pl["points"]):
        arrays, info = recording(p["flow"], amp or {}, noise=noise, res_hz=res_hz, seed=k,
                                 **more)
        info.update(index=k, chip="chip")
        runs.save_npz(os.path.join(run_dir, runs.RAW, "ext_p%02d_chip.npz" % k),
                      arrays, info)
    return meta, pl


class Analysis(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="mcext")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_the_worst_flow_is_where_the_motor_meets_the_resonance(self):
        meta, pl = save_test_run(self.dir, {1: 6., 2: 3.}, res_hz=120.)
        r = ex.analyze_test(self.dir, meta)
        c = r["chips"]["chip"]
        self.assertTrue(c["shakes"])
        # 1x electrical = 120 Hz at 120 * cycle_mm of filament per second
        want = 120. * GEO["cycle_mm"] * GEO["filament_area"]
        near = min(pl["points"], key=lambda p: abs(math.log(p["flow"] / want)))
        # the strongest line by acceleration is where the motor meets the
        # resonance ...
        acc = max(((p["flow"], int(k), ln) for p in c["points"] if "error" not in p
                   for k, ln in p["lines"].items() if ln["seen"]),
                  key=lambda x: x[2]["amp"])
        self.assertAlmostEqual(acc[0], near["flow"])
        self.assertEqual(acc[1], 1)
        self.assertAlmostEqual(acc[2]["hz"], 120., delta=8.)
        # ... and since 0.44.0 (finding 22) "worst" is ranked by movement, the
        # figure the by-speed rows and the quietest sentence use
        ums = [w["um"] for w in c["worst"]]
        self.assertEqual(ums, sorted(ums, reverse=True))
        self.assertAlmostEqual(c["worst"][0]["spacing_mm"], 2.77, delta=0.01)
        self.assertEqual(len(c["points"]), len(pl["points"]))
        self.assertAlmostEqual(c["floor"], 20. * math.sqrt(3.), delta=2.)
        self.assertIn("cannot prove", r["note"])
        # 0.40.3: the key stays, the label is gone from every text
        self.assertEqual((r["label"], ex.LABEL), ("", ""))
        lines = ex.summary_lines({"extruder": r})
        self.assertTrue(lines and "shakes the toolhead most" in lines[0])
        self.assertTrue(lines[0].startswith("Extruder vibration (chip): In time"), lines[0])
        self.assertNotIn("real printer", " ".join(lines + [c["verdict"], c["headline"]]))
        self.assertEqual(c["case"], "lines")
        self.assertTrue(c["detect"] > 0)
        json.dumps(runs.clean(r))

    def test_the_result_carries_the_rows_by_wall_speed(self):
        meta, pl = save_test_run(self.dir, {1: 6., 2: 3.}, res_hz=120.)
        r = ex.analyze_test(self.dir, meta)
        c = r["chips"]["chip"]
        rows = c["by_speed"]
        self.assertEqual([x["flow"] for x in rows], [p["flow"] for p in pl["points"]])
        self.assertEqual(rows, ex.speed_rows(c["points"]))
        for x, p in zip(rows, c["points"]):
            self.assertEqual(x["seen"], p["any_line"])
            self.assertAlmostEqual(x["wall_speed"], p["wall_speed"])
        w = c["worst"][0]
        self.assertTrue(c["headline"].startswith(
            "shakes the toolhead most at a wall speed of about %.0f mm/s" % w["wall_speed"]))
        self.assertEqual(r["headline"], c["headline"])
        self.assertIn("most at a wall speed of about %.0f mm/s (%s mm3/s with a "
                      "0.45 x 0.2 mm line, " % (w["wall_speed"], ex._text_flow(w["flow"])),
                      c["verdict"])
        self.assertIn("repeats every 2.77 mm along a wall", c["verdict"])
        self.assertNotIn("would repeat", c["verdict"])
        # the quietest speed is one where the motor was seen, and it is said
        # on the summary line after the verdict
        q = c["quietest"]
        self.assertEqual(q["um"], min(x["um"] for x in rows if x["seen"]))
        line = ex.summary_lines({"extruder": r})[0]
        self.assertTrue(line.endswith(q["text"]), line)
        json.dumps(runs.clean(r))

    def test_a_band_excited_at_two_speeds_is_found_from_recordings(self):
        # the whole way from recordings: the 4x line strong at point 5 and the
        # 2x line strong at point 8, which is 9 % away in frequency
        pl = ex.plan_test(GEO, LIM)
        line = {"width": 0.45, "height": 0.2, "area": ex.line_area(0.45, 0.2)}
        meta = {"extruder": {"geo": GEO, "line": line, "plan": pl, "config": {},
                             "driver": None, "after": "left on"}}
        rng = np.random.default_rng(5)
        for name in ("floor0", "floor1"):
            runs.save_npz(os.path.join(self.dir, runs.RAW, "ext_%s_chip.npz" % name),
                          {"t": np.arange(3200) / 3200.,
                           "xyz": rng.normal(0, 20., (3200, 3)).astype(np.float32)},
                          {"kind": "floor", "chip": "chip"})
        for k, p in enumerate(pl["points"]):
            amp = {2: 600. if k == 8 else 30., 4: 1200. if k == 5 else 30.}
            arrays, info = recording(p["flow"], amp, noise=20., seed=k)
            info.update(index=k, chip="chip")
            runs.save_npz(os.path.join(self.dir, runs.RAW, "ext_p%02d_chip.npz" % k),
                          arrays, info)
        r = ex.analyze_test(self.dir, meta)
        c = r["chips"]["chip"]
        res = c["resonance"]
        self.assertEqual([(h["order"], h["flow"]) for h in res["hits"]],
                         [(4, pl["points"][5]["flow"]), (2, pl["points"][8]["flow"])])
        want = [4 * pl["points"][5]["el_hz"], 2 * pl["points"][8]["el_hz"]]
        self.assertAlmostEqual(res["hz"][0], want[0], delta=0.5)
        self.assertAlmostEqual(res["hz"][1], want[1], delta=0.5)
        w0 = c["worst"][0]
        self.assertEqual(w0["um"], max(w["um"] for w in c["worst"]))
        # the verdict leads with the wall speed and ends with the band
        self.assertTrue(c["verdict"].startswith(
            "In time with its electrical cycle the extruder motor shakes the toolhead "
            "most at a wall speed of about %.0f mm/s ("
            % (w0["flow"] / line["area"])), c["verdict"])
        self.assertTrue(c["verdict"].endswith(res["text"]))
        self.assertIn("at two different speeds", c["verdict"])
        json.dumps(runs.clean(r))

    def test_a_motor_that_shakes_nothing_is_said_so(self):
        meta, _ = save_test_run(self.dir, {})
        r = ex.analyze_test(self.dir, meta)
        c = r["chips"]["chip"]
        self.assertFalse(c["shakes"])
        self.assertEqual((c["case"], c["worst"]), ("none", []))
        # 0.40.3: a row per speed all the same, each with what could hide
        # there, and neither a quietest speed nor a resonance
        self.assertEqual(len(c["by_speed"]), len(c["points"]))
        self.assertTrue(all(x["um"] is None and not x["seen"] and x["floor_um"] > 0
                            for x in c["by_speed"]))
        self.assertIsNone(c["quietest"])
        self.assertIsNone(c["resonance"])
        self.assertIn("Not measurable here", c["verdict"])
        self.assertIn("would have to be above about", c["verdict"])
        self.assertIn("does not show the motor is quiet", c["verdict"])
        self.assertEqual(r["headline"], "not measurable with this sensor")

    def run_in_runs(self, name, *a, **k):
        root = os.path.join(self.dir, "runs", name)
        os.makedirs(os.path.join(root, runs.RAW))
        meta, pl = save_test_run(root, *a, **k)
        return ex.analyze_test(root, meta), pl

    def test_vibration_that_is_not_in_time_with_the_motor_names_no_flow_and_no_spacing(self):
        # more noise while the motor turns (a gear, a rattle), and a strong
        # vibration at a rate that has nothing to do with the electrical cycle
        for n, kw in enumerate((dict(turning_noise=120.),
                                dict(other_hz=233., other_amp=400.))):
            r, pl = self.run_in_runs("20270101-12000%d" % n, {}, noise=ADXL_NOISE, **kw)
            c = r["chips"]["chip"]
            self.assertEqual(c["case"], "overall", kw)
            self.assertEqual(c["worst"], [], kw)
            self.assertFalse(any(p["any_line"] for p in c["points"]), kw)
            self.assertTrue(any(p["above_floor"] for p in c["points"]), kw)
            self.assertIn("nothing in time with the motor's electrical cycle", c["verdict"])
            self.assertIn("no spacing on a wall can be given", c["verdict"])
            self.assertNotIn("repeat every", c["verdict"])
            self.assertNotIn(" Hz", c["verdict"])
            # and nothing is handed to the driver tune
            self.assertEqual(runs.read_json(os.path.join(self.dir, ex.WORST_FILE))["flows"], [])
        ml = ML(self.dir)
        flows, src = ex.worst_flows(ml)
        self.assertEqual(flows, list(ex.TUNE_FLOWS))
        self.assertIn("saw the motor at no flow rate", src)

    def test_only_lines_that_were_seen_are_ranked(self):
        r, pl = self.run_in_runs("20270101-130000", {1: 150., 2: 75.}, noise=ADXL_NOISE,
                                 res_hz=120.)
        c = r["chips"]["chip"]
        self.assertEqual(c["case"], "lines")
        by = {p["flow"]: p for p in c["points"]}
        for w in c["worst"]:
            self.assertTrue(by[w["flow"]]["lines"][str(w["order"])]["seen"])
        # 0.44.0 (finding 22): ranked by movement
        self.assertEqual([w["um"] for w in c["worst"]],
                         sorted((w["um"] for w in c["worst"]), reverse=True))

    def test_lines_out_of_the_sensors_reach_are_said(self):
        r, _ = self.run_in_runs("20270101-140000", {1: 150.}, noise=20., rate=800.)
        c = r["chips"]["chip"]
        self.assertTrue(c["notes"] and "were left out" in c["notes"][0])
        self.assertIn("4x", c["notes"][0])

    def test_no_files_no_result(self):
        self.assertIsNone(ex.analyze_test(self.dir, {"extruder": {}}))
        self.assertIsNone(ex.analyze_test(self.dir, {}))
        self.assertIsNone(ex.analyze_tune(self.dir, {}))


# ------------------------------------------------------------------ by wall speed (0.40.3)
FIXTURE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "test", "web", "fixtures", "exttest_0402_seckit.json")


def fixture():
    """The real run of 2026-12-22 (see the file's "note"): the result as
    0.40.2 stored it, so it has the points but none of the 0.40.3 fields."""
    with open(FIXTURE) as f:
        return json.load(f)


def stored_point(flow, um_by_order, noise=1., geo=GEO, area=None, out=()):
    """A point as a result stores it. um_by_order: {order: movement in um};
    the level in mm/s2 follows from the line's frequency. A line counts as
    seen above SEEN times `noise`, as in measure()."""
    area = area or ex.line_area(0.45, 0.2)
    a = ex.at_flow(flow, geo)
    p = {"flow": flow, "rev_s": a["rev_s"], "speed": a["speed"],
         "wall_speed": ex.wall_speed(flow, area), "lines": {}}
    for k in ex.ORDERS:
        hz = k * a["el_hz"]
        if k in out:
            p["lines"][str(k)] = {"hz": hz, "out": True, "amp": None, "noise": None,
                                  "seen": False, "um": None}
            continue
        um = um_by_order.get(k, 0.)
        amp = um / 1000. * (2. * math.pi * hz) ** 2
        p["lines"][str(k)] = {"hz": hz, "amp": amp, "noise": noise,
                              "seen": bool(amp > ex.SEEN * noise), "um": um}
    return p


class BySpeedFromTheRealRun(unittest.TestCase):
    """The 0.40.3 fields, worked out from the points of the real run."""

    def setUp(self):
        self.d = fixture()
        self.r = self.d["result"]
        self.c = self.r["chips"]["adxl345"]
        self.geo, self.line = self.r["geo"], self.r["line"]
        self.v = ex.speed_view(self.c["points"], self.geo, self.line)

    def fullsteps(self, wall):
        """Full steps per second of the motor at a wall speed, the long way
        round: flow / filament area / filament per turn x full steps per turn."""
        flow = wall * self.line["area"]
        return flow / self.geo["filament_area"] / self.geo["rev_mm"] * self.geo["full_steps"]

    def test_the_stored_result_is_an_old_one(self):
        self.assertNotIn("by_speed", self.c)
        self.assertNotIn("quietest", self.c)
        self.assertNotIn("resonance", self.c)

    def test_one_row_per_tested_point_in_order(self):
        rows = self.v["by_speed"]
        self.assertEqual(len(rows), 12)
        self.assertEqual([r["flow"] for r in rows], [p["flow"] for p in self.c["points"]])
        for r, p in zip(rows, self.c["points"]):
            self.assertAlmostEqual(r["wall_speed"], p["flow"] / self.line["area"], places=6)
            self.assertAlmostEqual(r["rev_s"], p["rev_s"])
            self.assertEqual(set(r), {"flow", "wall_speed", "rev_s", "um", "floor_um",
                                      "seen", "worst_order", "hz", "level"})
        json.dumps(runs.clean(self.v))

    def test_movement_is_the_sum_of_the_lines_that_were_seen(self):
        rows = self.v["by_speed"]
        # nothing was seen at the five slowest speeds: no figure, not a zero
        for r in rows[:5]:
            self.assertEqual((r["seen"], r["um"], r["worst_order"], r["hz"], r["level"]),
                             (False, None, None, None, None))
        self.assertTrue(all(r["seen"] for r in rows[5:]))
        for r, p in zip(rows, self.c["points"]):
            seen = [ln for ln in p["lines"].values() if ln["seen"]]
            if seen:
                self.assertAlmostEqual(r["um"], sum(ln["um"] for ln in seen), places=9)
                # the row's line is the one that moved the toolhead furthest,
                # and hz and level belong to that same line
                top = max(seen, key=lambda ln: ln["um"])
                self.assertAlmostEqual(r["hz"], top["hz"])
                self.assertAlmostEqual(r["level"], top["amp"])
                self.assertAlmostEqual(p["lines"][str(r["worst_order"])]["hz"], r["hz"])
        # 152 mm/s: the full-step line (3.39 um) and the 2x line (0.12 um)
        w = rows[7]
        self.assertAlmostEqual(w["wall_speed"], 151.8, delta=0.05)
        self.assertAlmostEqual(w["um"], 3.51, delta=0.005)
        self.assertEqual(w["worst_order"], 4)
        self.assertAlmostEqual(w["hz"], 221.6, delta=0.05)
        self.assertAlmostEqual(w["level"], 6574., delta=0.5)
        # 197 mm/s: 0.25 um at 287 Hz, 0.37 um with its 2x line
        self.assertAlmostEqual(rows[8]["wall_speed"], 196.9, delta=0.05)
        self.assertAlmostEqual(rows[8]["um"], 0.37, delta=0.005)
        self.assertAlmostEqual(self.c["points"][8]["lines"]["4"]["um"], 0.25, delta=0.005)

    def test_the_row_names_the_line_with_the_most_movement(self):
        # the table is about movement, so the frequency beside a row's um is
        # the line that carries most of it, not the line with the highest
        # level in mm/s2 (a line at twice the frequency needs four times the
        # level for the same movement)
        rows, pts = self.v["by_speed"], self.c["points"]
        self.assertEqual([(round(r["wall_speed"]), r["worst_order"], round(r["hz"]))
                          for r in rows[5:]],
                         [(90, 4, 132), (117, 4, 171), (152, 4, 222), (197, 4, 287),
                          (255, 2, 186), (331, 2, 242), (430, 1, 157)])
        # 255 mm/s: the 2x line at 186 Hz moved 0.276 um of the row's 0.36;
        # the 4x line at 373 Hz reads more in mm/s2 but moved 0.086 um
        r, ln = rows[9], pts[9]["lines"]
        self.assertAlmostEqual(r["hz"], 186.5, delta=0.05)
        self.assertAlmostEqual(r["level"], ln["2"]["amp"])
        self.assertGreater(ln["4"]["amp"], ln["2"]["amp"])
        self.assertAlmostEqual(ln["2"]["um"], 0.276, delta=0.0005)
        self.assertAlmostEqual(ln["4"]["um"], 0.086, delta=0.0005)
        self.assertGreater(ln["2"]["um"], 0.5 * r["um"])
        # 430 mm/s: the 1x line at 157 Hz moved 0.548 um of the row's 0.95;
        # the 4x line at 628 Hz, the strongest in mm/s2, moved 0.107 um
        r, ln = rows[11], pts[11]["lines"]
        self.assertAlmostEqual(r["hz"], 156.9, delta=0.05)
        self.assertAlmostEqual(r["level"], ln["1"]["amp"])
        self.assertEqual(max(ln, key=lambda k: ln[k]["amp"]), "4")
        self.assertAlmostEqual(ln["1"]["um"], 0.548, delta=0.0005)
        self.assertAlmostEqual(ln["4"]["um"], 0.107, delta=0.0005)
        self.assertGreater(ln["1"]["um"], 0.5 * r["um"])
        # the verdict's worst line is separate and still goes by mm/s2: at
        # 430 mm/s the "worst" list names the 628 Hz line
        w = self.c["worst"]
        self.assertEqual([(round(x["wall_speed"]), x["order"], round(x["hz"])) for x in w],
                         [(152, 4, 222), (331, 2, 242), (430, 4, 628)])
        # and the two hits of the band are the rows' own lines
        for h in self.v["resonance"]["hits"]:
            row = next(x for x in rows if x["flow"] == h["flow"])
            self.assertEqual((row["worst_order"], row["hz"], row["level"]),
                             (h["order"], h["hz"], h["level"]))

    def test_the_floor_is_what_the_unseen_lines_could_hide(self):
        rows = self.v["by_speed"]
        for r, p in zip(rows, self.c["points"]):
            need = {k: 3. * ln["noise"] / (2. * math.pi * ln["hz"]) ** 2 * 1000.
                    for k, ln in p["lines"].items()}
            hidden = [need[k] for k, ln in p["lines"].items() if not ln["seen"]]
            self.assertAlmostEqual(r["floor_um"], max(hidden or need.values()), places=9)
            if hidden:
                # in this run that is the lowest-frequency line that was not seen
                low = min((k for k, ln in p["lines"].items() if not ln["seen"]), key=int)
                self.assertAlmostEqual(r["floor_um"], need[low], places=9)
        # at 25 mm/s the motor's electrical rate is 9 Hz: an accelerometer
        # cannot show less than about 16 um there; the floor falls with speed
        self.assertAlmostEqual(rows[0]["floor_um"], 16.5, delta=0.05)
        self.assertAlmostEqual(rows[4]["floor_um"], 2.18, delta=0.005)
        fl = [r["floor_um"] for r in rows]
        self.assertEqual(fl, sorted(fl, reverse=True))

    def test_the_quietest_speed_is_117(self):
        q = self.v["quietest"]
        self.assertAlmostEqual(q["wall_speed"], 117.05, delta=0.05)
        self.assertAlmostEqual(q["flow"], 9.53)
        self.assertAlmostEqual(q["um"], 0.136, delta=0.0005)
        self.assertEqual("%.2f" % q["um"], "0.14")
        rows = self.v["by_speed"]
        self.assertEqual({k: v for k, v in q.items() if k not in ("text", "note")},
                         rows[6])
        self.assertEqual(q["um"], min(r["um"] for r in rows if r["seen"]))
        self.assertEqual(q["text"], "Least movement among the speeds where the motor "
                         "was seen: about 0.14 um at a wall speed of about 117 mm/s "
                         "(9.5 mm3/s).")
        # the slow speeds where nothing was seen are not called quiet
        self.assertIn("smaller than about 2.2 to 16 um", q["note"])
        self.assertIn("not known to be quieter", q["note"])
        # and its own figure is only the one line that was seen there: the
        # two that were not could hide more than it (floor 0.76 um)
        self.assertAlmostEqual(q["floor_um"], 0.764, delta=0.0005)
        self.assertGreater(q["floor_um"], q["um"])
        self.assertEqual([k for k, ln in self.c["points"][6]["lines"].items()
                          if ln["seen"]], ["4"])
        self.assertEqual(q["note"], "That figure holds only the lines that were seen: at "
                         "that speed a line that was not seen could add up to about 0.76 "
                         "um. At the speeds where nothing was seen the sensor could not "
                         "have shown a movement smaller than about 2.2 to 16 um, so those "
                         "are not known to be quieter.")
        # no unseen line at that speed can have been larger than the floor
        for ln in self.c["points"][6]["lines"].values():
            if not ln["seen"]:
                self.assertLessEqual(ln["um"], q["floor_um"])

    def test_two_speeds_excited_the_same_band(self):
        res = self.v["resonance"]
        lo, hi = res["hz"]
        self.assertAlmostEqual(lo, 221.6, delta=0.05)
        self.assertAlmostEqual(hi, 241.9, delta=0.05)
        self.assertLessEqual(hi, (1. + ex.BAND) * lo)
        self.assertEqual([(h["order"], round(h["wall_speed"])) for h in res["hits"]],
                         [(4, 152), (2, 331)])
        self.assertEqual([round(h["flow"], 2) for h in res["hits"]], [12.36, 26.98])
        self.assertEqual([round(h["level"]) for h in res["hits"]], [6574, 3174])
        self.assertAlmostEqual(res["hits"][0]["um"], 3.39, delta=0.005)
        self.assertAlmostEqual(res["hits"][1]["um"], 1.37, delta=0.005)
        for h in res["hits"]:
            self.assertEqual(set(h), {"flow", "wall_speed", "order", "hz", "level", "um"})
        # each hit moved the toolhead at least 4 times as far as the same
        # line at the tested points on both sides (the rule, checked by hand)
        pts = self.c["points"]
        for i, k in ((7, "4"), (10, "2")):
            for j in (i - 1, i + 1):
                self.assertGreaterEqual(pts[i]["lines"][k]["um"],
                                        ex.PEAK_FACTOR * pts[j]["lines"][k]["um"])
        json.dumps(runs.clean(res))

    def test_the_wall_speeds_of_the_band_are_plain_arithmetic(self):
        res = self.v["resonance"]
        lo, hi = res["hz"]
        ws = res["wall_speeds"]
        self.assertEqual([(w["order"], w["what"]) for w in ws],
                         [(4, "one full step"), (2, "half a cycle (2 full steps)"),
                          (1, "one electrical cycle (4 full steps)")])
        four = ws[0]
        self.assertAlmostEqual(four["from"], 151.8, delta=0.05)
        self.assertAlmostEqual(four["to"], 165.7, delta=0.05)
        self.assertAlmostEqual(ws[1]["from"], 303.6, delta=0.05)
        self.assertAlmostEqual(ws[1]["to"], 331.4, delta=0.05)
        for w in ws:
            # the full-step rate at those wall speeds, the long way round:
            # order 4 is the full-step rate itself, order 2 half of it, order 1 a quarter
            self.assertAlmostEqual(self.fullsteps(w["from"]) * w["order"] / 4., lo, places=6)
            self.assertAlmostEqual(self.fullsteps(w["to"]) * w["order"] / 4., hi, places=6)
            self.assertAlmostEqual(w["flow_from"], w["from"] * self.line["area"], places=9)
            self.assertAlmostEqual(w["flow_to"], w["to"] * self.line["area"], places=9)
        # the full-step rate at the worst point, the same way: 222 per second
        self.assertAlmostEqual(self.fullsteps(151.813), 221.64, delta=0.01)
        # 4x the electrical rate would need 49 to 54 mm3/s: beyond what was tested
        self.assertEqual([w["in_range"] for w in ws], [True, True, False])

    def test_the_resonance_text_claims_no_more_than_was_measured(self):
        t = self.v["resonance"]["text"]
        self.assertIn("The same frequency band, about 222 to 242 Hz, was excited at two "
                      "different speeds (wall speeds of about 152 and 331 mm/s)", t)
        self.assertIn("points to a part of the toolhead resonating there", t)
        self.assertIn("With this line (0.45 x 0.2 mm) the motor's full-step rate is in "
                      "that band at wall speeds of about 152 to 166 mm/s", t)
        self.assertIn("Only 12 speeds were tested", t)
        self.assertIn("its edges lie between tested points", t)
        for part in ("fan", "hotend", "nozzle", "duct", "cover", "screw", "belt"):
            self.assertNotIn(part, t.lower())           # the part is not named
        self.assertNotIn("607", t)                      # nor a speed that was not tested

    def test_headline_and_verdict_lead_with_the_wall_speed(self):
        w = self.c["worst"][0]
        self.assertAlmostEqual(w["wall_speed"], 151.8, delta=0.05)
        head, verdict = ex.worst_text(w, self.line)
        self.assertEqual(head, "shakes the toolhead most at a wall speed of about 152 mm/s")
        self.assertEqual(
            verdict,
            "In time with its electrical cycle the extruder motor shakes the toolhead "
            "most at a wall speed of about 152 mm/s (12 mm3/s with a 0.45 x 0.2 mm line, "
            "1.11 motor turns per second): 6574 mm/s2 at 222 Hz, about 3.4 um. A "
            "vibration at that rate repeats every 0.68 mm along a wall.")
        # one full step of this extruder lays down 0.68 mm of that wall
        self.assertAlmostEqual(self.geo["rev_mm"] / self.geo["full_steps"]
                               * self.geo["filament_area"] / self.line["area"],
                               w["spacing_mm"], places=9)
        # a result whose line has no size (never stored so far) still reads
        _, bare = ex.worst_text(w, {"area": self.line["area"]})
        self.assertIn("about 152 mm/s (12 mm3/s, 1.11 motor turns per second)", bare)

    def test_an_old_stored_result_still_gives_its_summary_line(self):
        # made by 0.40.2: no by_speed, quietest or resonance, the old verdict
        # and the old label inside. It is shown as it is, without the label
        lines = ex.summary_lines({"extruder": self.r})
        self.assertEqual(lines, ["Extruder vibration (adxl345): " + self.c["verdict"]])
        self.assertIn("most at about 12 mm3/s", lines[0])
        self.assertEqual(self.r["label"], "not run on a real printer yet")
        self.assertNotIn("real printer", lines[0])
        # and a 0.40.3 result adds the quietest speed after the verdict
        new = dict(self.r, chips={"adxl345": dict(self.c, **self.v)})
        line = ex.summary_lines({"extruder": new})[0]
        self.assertTrue(line.startswith("Extruder vibration (adxl345): " + self.c["verdict"]))
        self.assertTrue(line.endswith(self.v["quietest"]["text"]))

    def test_nothing_seen_gives_no_quietest_and_no_resonance(self):
        pts = json.loads(json.dumps(self.c["points"]))
        for p in pts:
            for ln in p["lines"].values():
                ln["seen"] = False
        v = ex.speed_view(pts, self.geo, self.line)
        self.assertEqual(len(v["by_speed"]), 12)
        self.assertTrue(all(r["um"] is None and not r["seen"] for r in v["by_speed"]))
        self.assertTrue(all(r["floor_um"] > 0 for r in v["by_speed"]))
        self.assertIsNone(v["quietest"])
        self.assertIsNone(v["resonance"])

    def test_one_peak_alone_is_not_called_a_resonance(self):
        # the 2x line at 331 mm/s as small as at its neighbours: what is left
        # is one peak at 152 mm/s, and one speed shows no shared band
        pts = json.loads(json.dumps(self.c["points"]))
        ln = pts[10]["lines"]["2"]
        ln["amp"], ln["um"] = ln["amp"] * 0.2, ln["um"] * 0.2
        self.assertTrue(ln["amp"] > 3. * ln["noise"])        # still seen
        v = ex.speed_view(pts, self.geo, self.line)
        self.assertIsNone(v["resonance"])
        self.assertAlmostEqual(v["quietest"]["wall_speed"], 117.05, delta=0.05)
        self.assertEqual([(h["pos"], h["order"]) for h in ex._peaks(pts)], [(7, 4)])
        # and with the real points both are peaks
        self.assertEqual([(h["pos"], h["order"]) for h in ex._peaks(self.c["points"])],
                         [(7, 4), (10, 2)])


class Resonance(unittest.TestCase):
    """The rule itself, on made-up points: BAND (12 %) and PEAK_FACTOR (4 x)
    are MotionCal's own choice."""
    AREA = ex.line_area(0.45, 0.2)
    LINE = {"width": 0.45, "height": 0.2, "area": AREA}
    FLOWS = ex.flow_list(2., 35., 12)

    def points(self, peaks, base=0.1, noise=1e-6, flows=None, out=None):
        """Every line moves the toolhead `base` um, except peaks:
        {(point, order): um}."""
        return [stored_point(f, {k: peaks.get((i, k), base) for k in ex.ORDERS}, noise,
                             out=(out or {}).get(i, ()))
                for i, f in enumerate(flows or self.FLOWS)]

    def res(self, pts):
        return ex.resonance_of(pts, GEO, self.LINE)

    def test_the_own_choices(self):
        self.assertEqual((ex.BAND, ex.PEAK_FACTOR), (0.12, 4.0))

    def test_two_multiples_meeting_at_one_frequency(self):
        # the 4x line of point 5 and the 2x line of point 8 lie 9 % apart
        pts = self.points({(5, 4): 2.0, (8, 2): 1.0})
        f4, f2 = pts[5]["lines"]["4"]["hz"], pts[8]["lines"]["2"]["hz"]
        self.assertAlmostEqual(f2 / f4, 1.09, delta=0.01)
        r = self.res(pts)
        self.assertEqual(r["hz"], [f4, f2])
        self.assertEqual([(h["order"], h["flow"]) for h in r["hits"]],
                         [(4, self.FLOWS[5]), (2, self.FLOWS[8])])
        self.assertIn("two different speeds", r["text"])
        four = r["wall_speeds"][0]
        self.assertAlmostEqual(four["from"], pts[5]["wall_speed"], places=6)
        self.assertAlmostEqual(four["to"] / four["from"], f2 / f4, places=9)

    def test_one_peak_or_none_is_no_resonance(self):
        self.assertIsNone(self.res(self.points({})))
        self.assertIsNone(self.res(self.points({(5, 4): 2.0})))
        self.assertIsNone(self.res([]))

    def test_peaks_further_apart_than_the_band_are_not_put_together(self):
        # the 2x line of point 7 lies 16 % below the 4x line of point 5
        pts = self.points({(5, 4): 2.0, (7, 2): 1.0})
        self.assertGreater(pts[5]["lines"]["4"]["hz"],
                           (1. + ex.BAND) * pts[7]["lines"]["2"]["hz"])
        self.assertEqual(len(ex._peaks(pts)), 2)
        self.assertIsNone(self.res(pts))

    def test_a_peak_needs_four_times_both_neighbours(self):
        self.assertIsNotNone(self.res(self.points({(5, 4): 2.0, (8, 2): 0.41})))
        self.assertIsNone(self.res(self.points({(5, 4): 2.0, (8, 2): 0.39})))
        # one neighbour high is enough to spoil it
        self.assertIsNone(self.res(self.points({(5, 4): 2.0, (8, 2): 1.0, (9, 2): 0.3})))
        self.assertIsNone(self.res(self.points({(5, 4): 2.0, (8, 2): 1.0, (4, 4): 0.6})))

    def test_a_line_that_was_not_seen_is_no_peak(self):
        # the same figures under a noise that hides them
        pts = self.points({(5, 4): 2.0, (8, 2): 1.0}, noise=1e6)
        self.assertFalse(any(ln["seen"] for p in pts for ln in p["lines"].values()))
        self.assertEqual(ex._peaks(pts), [])
        self.assertIsNone(self.res(pts))

    def test_at_the_end_of_the_range_the_one_neighbour_decides(self):
        # the 1x line of the last point and the 2x line of point 8
        pts = self.points({(11, 1): 2.0, (8, 2): 1.0})
        r = self.res(pts)
        self.assertEqual([(h["order"], h["flow"]) for h in r["hits"]],
                         [(2, self.FLOWS[8]), (1, self.FLOWS[11])])
        self.assertIsNone(self.res(self.points({(11, 1): 2.0, (8, 2): 1.0, (10, 1): 0.6})))

    def test_lines_left_out_and_failed_points_are_stepped_over(self):
        # the 4x line is out of the sensor's range from point 6 on, and
        # point 9 failed: the neighbours that were measured decide
        out = {i: (4,) for i in range(6, 12)}
        pts = self.points({(5, 4): 2.0, (8, 2): 1.0}, out=out)
        pts[9] = {"flow": self.FLOWS[9], "rev_s": 1., "error": "too few samples",
                  "wall_speed": self.FLOWS[9] / self.AREA}
        r = self.res(pts)
        self.assertEqual([h["order"] for h in r["hits"]], [4, 2])
        self.assertIn("Only 11 speeds were tested", r["text"])
        rows = ex.speed_rows(pts)
        self.assertEqual(rows[9]["error"], "too few samples")
        self.assertEqual((rows[9]["um"], rows[9]["floor_um"], rows[9]["seen"]),
                         (None, None, False))
        # a point with one neighbour only on the far side of a failed point
        pts[7] = dict(pts[9], flow=self.FLOWS[7])
        self.assertIsNotNone(self.res(pts))
        pts[10] = self.points({(10, 2): 0.5})[10]       # the next measured 2x line is high
        self.assertIsNone(self.res(pts))

    def test_many_closely_spaced_speeds_still_give_one_hit_per_multiple(self):
        # 4 % steps and a broad hump around 220 Hz in the 4x and the 2x line:
        # the points next to the top are part of the same hump, not rivals,
        # and several points of one multiple are not "different speeds"
        flows = [round(6. * 1.04 ** i, 3) for i in range(46)]
        el = [ex.at_flow(f, GEO)["el_hz"] for f in flows]

        def hump(hz):
            return 0.1 + 2.0 * math.exp(-0.5 * (math.log(hz / 220.) / 0.05) ** 2)
        pts = [stored_point(f, {k: hump(k * e) if k in (2, 4) else 0.1
                                for k in ex.ORDERS}, 1e-6)
               for f, e in zip(flows, el)]
        peaks = ex._peaks(pts)
        self.assertEqual(sorted(h["order"] for h in peaks), [2, 4])
        r = self.res(pts)
        self.assertEqual(len(r["hits"]), 2)
        self.assertAlmostEqual(r["hz"][0], 220., delta=220. * 0.04)
        self.assertAlmostEqual(r["hz"][1], 220., delta=220. * 0.04)
        # one multiple alone, however many of its points are high: nothing
        only4 = [stored_point(f, {4: hump(4 * e), 2: 0.1, 1: 0.1}, 1e-6)
                 for f, e in zip(flows, el)]
        self.assertEqual(len(ex._peaks(only4)), 1)
        self.assertIsNone(self.res(only4))

    def test_three_multiples(self):
        # flows picked so that 4x of point 1, 2x of point 3 and 1x of point 5
        # lie 3 % apart from one to the next
        flows = [2.0, 3.0, 4.5, 6.18, 9.0, 12.72, 19.0]
        pts = self.points({(1, 4): 2.0, (3, 2): 1.0, (5, 1): 1.0}, flows=flows)
        hz = [pts[1]["lines"]["4"]["hz"], pts[3]["lines"]["2"]["hz"],
              pts[5]["lines"]["1"]["hz"]]
        self.assertLessEqual(max(hz), (1. + ex.BAND) * min(hz))
        r = self.res(pts)
        self.assertEqual([h["order"] for h in r["hits"]], [4, 2, 1])
        self.assertIn("three different speeds", r["text"])
        self.assertEqual(r["hz"], [min(hz), max(hz)])
        # with the test's usual spacing the three cannot all meet (19 % from
        # the lowest to the highest): the closer two are given
        pts = self.points({(3, 4): 2.0, (6, 2): 1.0, (8, 1): 1.0})
        self.assertEqual(len(self.res(pts)["hits"]), 2)


class RowsAndQuietest(unittest.TestCase):
    FLOWS = ex.flow_list(2., 35., 12)

    def test_a_single_seen_speed_has_nothing_to_be_quieter_than(self):
        pts = [stored_point(f, {4: 1.0} if i == 6 else {}, noise=5.)
               for i, f in enumerate(self.FLOWS)]
        rows = ex.speed_rows(pts)
        self.assertEqual([r["seen"] for r in rows].count(True), 1)
        self.assertIsNone(ex.quietest_row(rows))
        self.assertIsNone(ex.quietest_row([]))

    def test_rows_where_nothing_was_seen_are_never_the_quietest(self):
        pts = [stored_point(f, {4: 1.0 + i} if i >= 8 else {}, noise=5.)
               for i, f in enumerate(self.FLOWS)]
        rows = ex.speed_rows(pts)
        q = ex.quietest_row(rows)
        self.assertEqual(q["flow"], self.FLOWS[8])
        self.assertAlmostEqual(q["um"], 9.0)
        self.assertIn("could not have shown a movement smaller than", q["note"])
        # every speed seen: nothing to add
        every = ex.speed_rows([stored_point(f, {4: 1.0 + i}, noise=1e-6)
                               for i, f in enumerate(self.FLOWS)])
        self.assertIsNone(ex.quietest_row(every)["note"])
        self.assertTrue(all(r["um"] is None for r in rows[:8]))

    def test_the_row_line_is_chosen_by_movement_not_by_level(self):
        # 1x moves 1.0 um, 4x moves 0.2 um: at four times the frequency the
        # 4x line reads 0.2 x 16 = 3.2 times the level of the 1x line
        p = stored_point(20., {1: 1.0, 4: 0.2}, noise=1e-6)
        ln = p["lines"]
        self.assertAlmostEqual(ln["4"]["amp"] / ln["1"]["amp"], 3.2)
        row = ex.speed_rows([p])[0]
        self.assertEqual(row["worst_order"], 1)
        self.assertAlmostEqual(row["hz"], ln["1"]["hz"])
        self.assertAlmostEqual(row["level"], ln["1"]["amp"])
        self.assertAlmostEqual(row["um"], 1.2)
        # a line that was not seen is never the row's line, however far it
        # would have moved
        p = stored_point(20., {1: 0.5, 4: 0.2}, noise=1e-6)
        p["lines"]["1"]["seen"] = False
        row = ex.speed_rows([p])[0]
        self.assertEqual(row["worst_order"], 4)
        self.assertAlmostEqual(row["um"], 0.2)

    def test_the_note_says_when_unseen_lines_could_outweigh_the_quietest_figure(self):
        # noise 5: a 4x line of 1 um and more is seen, the 1x and 2x lines are
        # not, and the 1x line could hide more movement than was measured
        own = "at that speed a line that was not seen could add up to about"
        pts = [stored_point(f, {4: 0.01 * (1 + i)}, noise=5.)
               for i, f in enumerate(self.FLOWS)]
        rows = ex.speed_rows(pts)
        seen = [r for r in rows if r["seen"]]
        self.assertGreaterEqual(len(seen), 2)
        q = ex.quietest_row(rows)
        self.assertGreater(q["floor_um"], q["um"])
        self.assertIn(own + " %s um." % ex._text_um(q["floor_um"]), q["note"])
        # every line seen: the floor is below the figure and nothing is added
        every = ex.speed_rows([stored_point(f, {1: 1.0, 2: 1.0, 4: 1.0 + i}, noise=1e-6)
                               for i, f in enumerate(self.FLOWS)])
        self.assertTrue(all(r["floor_um"] < r["um"] for r in every))
        self.assertIsNone(ex.quietest_row(every)["note"])
        # unseen lines whose floor is below the measured figure: nothing added
        low = ex.speed_rows([stored_point(f, {4: 50.0 + i}, noise=0.01)
                             for i, f in enumerate(self.FLOWS)])
        q = ex.quietest_row(low)
        self.assertLess(q["floor_um"], q["um"])
        self.assertIsNone(q["note"])

    def test_when_every_line_was_seen_the_floor_is_the_largest_need(self):
        p = stored_point(12., {1: 5., 2: 5., 4: 5.}, noise=2.)
        self.assertTrue(all(ln["seen"] for ln in p["lines"].values()))
        row = ex.speed_rows([p])[0]
        need = [3. * 2. / (2. * math.pi * ln["hz"]) ** 2 * 1000. for ln in p["lines"].values()]
        self.assertAlmostEqual(row["floor_um"], max(need))
        self.assertAlmostEqual(row["um"], 15.)

    def test_a_line_left_out_is_neither_seen_nor_part_of_the_floor(self):
        p = stored_point(30., {1: 5.}, noise=2., out=(2, 4))
        row = ex.speed_rows([p])[0]
        self.assertAlmostEqual(row["um"], 5.)
        ln = p["lines"]["1"]
        self.assertAlmostEqual(row["floor_um"],
                               3. * 2. / (2. * math.pi * ln["hz"]) ** 2 * 1000.)
        allout = stored_point(30., {}, out=(1, 2, 4))
        self.assertEqual(ex.speed_rows([allout])[0]["floor_um"], None)

    def test_wall_speed_is_worked_out_when_a_point_lacks_it(self):
        p = stored_point(12., {4: 5.})
        del p["wall_speed"]
        area = ex.line_area(0.45, 0.2)
        self.assertAlmostEqual(ex.speed_rows([p], area)[0]["wall_speed"], 12. / area)


# ------------------------------------------------------------------ a pretend printer


class Fields:
    def __init__(self, **v):
        self.v = dict(toff=3, hstrt=5, hend=0, tbl=2, intpol=1, en_spreadcycle=0,
                      tpwmthrs=0xfffff, irun=27, ihold=27, vsense=1, mres=4)
        self.v.update(v)

    REG = {"en_spreadcycle": "GCONF", "en_pwm_mode": "GCONF", "tpwmthrs": "TPWMTHRS",
           "irun": "IHOLD_IRUN", "ihold": "IHOLD_IRUN", "tcoolthrs": "TCOOLTHRS"}
    STATUS = ("stealth", "cs_actual")

    def lookup_register(self, f, default=None):
        if f in self.STATUS:
            return "DRV_STATUS"
        return self.REG.get(f, "CHOPCONF") if f in self.v else default

    def get_field(self, f, value=None, reg=None):
        # value: what a register read returned (the fake hands back a dict)
        return value[1][f] if isinstance(value, tuple) else self.v[f]


class Driver:
    def __init__(self, ml, **v):
        self.ml = ml
        self.fields = Fields(**v)
        self.chip_fault = None
        self.status = None          # what DRV_STATUS answers, when not the truth
        self.no_current = False
        self.step = 0.857 / 28.     # the driver sets its current in steps
        self.max_current = 2.0      # what Klipper's helper sets at most
        self.req_hold_current = 2.0
        self.mcu_tmc = self
        self.current_helper = self  # reached as get_status.__self__.current_helper
        self.printer = ml           # invoke_shutdown() lands there
        # Kalico: the helper keeps what was asked for (actual_current), does
        # nothing when the same is asked again, and its TMC5160 / TMC2240
        # arithmetic rounds down and shuts Klipper down out of range
        self.kalico = False
        self.floors = False
        self.shut_above = None
        self.calcs = 0

    # the current is what the fields say, as in Klipper
    @property
    def run_current(self):
        return (self.fields.v["irun"] + 1) * self.step

    @run_current.setter
    def run_current(self, amps):
        self.fields.v["irun"] = self.fields.v["ihold"] = \
            max(0, min(31, int(round(amps / self.step)) - 1))

    def be_kalico(self, asked, floors=True, shut_above=None):
        """Turn into a Kalico-like helper that was configured with `asked`."""
        self.kalico, self.floors, self.shut_above = True, floors, shut_above
        self.actual_current = self.req_run_current = asked
        _, irun, ihold = self._calc_current(asked, self.req_hold_current)
        self.fields.v.update(irun=irun, ihold=ihold)

    def _bits(self, amps):
        x = amps / self.step
        # Kalico-like: rounds down, so that a read-back asked for again
        # lands one step lower (as its TMC5160 / TMC2240 GLOBALSCALER does)
        return max(0, min(31, (int(math.floor(x - 0.02)) if self.floors
                               else int(x + .5)) - 1))

    def _calc_current(self, run, hold):
        self.calcs += 1
        if self.shut_above is not None and run > self.shut_above:
            self.printer.invoke_shutdown("GLOBALSCALER out of bounds")
        return True, self._bits(run), self._bits(min(hold, run))

    def _calc_current_from_bits(self, cs, vsense):
        return (cs + 1) * self.step

    def get_current(self):
        return (self.run_current, (self.fields.v["ihold"] + 1) * self.step,
                self.req_hold_current, self.max_current)

    def set_current(self, run, hold):
        """What SET_TMC_CURRENT does in the firmware."""
        if self.kalico:
            self.req_run_current = min(self.max_current, run)
            if run == self.actual_current and hold == self.req_hold_current:
                return
            self.actual_current = run
        self.req_hold_current = hold
        _, irun, ihold = self._calc_current(run, hold)
        self.fields.v.update(irun=irun, ihold=ihold)

    def get_tmc_frequency(self):
        return 12e6

    def get_register(self, reg):
        if self.chip_fault == "silent":
            raise RuntimeError("no answer")
        v = dict(self.fields.v)
        if self.chip_fault == "stuck":      # the chip kept another hstrt
            v["hstrt"] = 7
        if reg == "DRV_STATUS":             # standing still
            if self.status is not None:
                return (reg, dict(self.status))
            return (reg, {"stealth": int(ex.stands_in_stealth(v)),
                          "cs_actual": v["ihold"]})
        return (reg, v)

    def get_status(self, t=None):
        if self.no_current:
            return {}
        return {"run_current": self.run_current, "hold_current": self.run_current}

    def loudness(self):
        """The made-up truth: StealthChop and less current are quieter,
        hstrt 2 / hend 3 is the best timing, interpolation off is louder."""
        f = self.fields.v
        if self.ml.flat:
            return 1.
        if self.ml.loud is not None:
            return self.ml.loud(f, self.run_current)
        k = self.run_current / 0.857
        if ex.mode_of(f) == "stealth":
            k *= 0.45
        k *= 1. + 0.10 * abs(f["hstrt"] - 2) + 0.07 * abs(f["hend"] - 3)
        if not f["intpol"]:
            k *= 1.35
        return k


class Stepper:
    def __init__(self, ml):
        self.ml = ml
        self.name = "extruder"
        self.moves = []             # (t0, dist mm, speed, accel, mm before it)
        self.starts = []

    def get_name(self):
        return self.name

    def get_step_dist(self):
        return SD

    def add(self, t0, dist, v, a):
        before = (self.moves[-1][4] + self.moves[-1][1]) if self.moves else 0.
        self.moves.append((t0, dist, v, a, before))
        self.starts.append(t0)

    def mm_at(self, t):
        i = bisect.bisect_right(self.starts, t) - 1
        if i < 0:
            return 0.
        t0, dist, v, a, before = self.moves[i]
        s, d = (1. if dist > 0 else -1.), abs(dist)
        ramp = v / a
        hold = (d - v * ramp) / v
        u = min(max(t - t0, 0.), hold + 2 * ramp)
        if u < ramp:
            m = .5 * a * u * u
        elif u < ramp + hold:
            m = .5 * v * ramp + v * (u - ramp)
        else:
            m = d - .5 * a * (hold + 2 * ramp - u) ** 2
        return before + s * m

    def get_past_mcu_position(self, t):
        return int(round(self.mm_at(t) / SD))


class ForceMove:
    def __init__(self, ml):
        self.ml = ml
        self.fail_at = None

    def lookup_stepper(self, name):
        if name != self.ml.stepper.registered:
            raise RuntimeError("Unknown stepper %s" % name)
        return self.ml.stepper

    def manual_move(self, stepper, dist, speed, accel=0.):
        ml = self.ml
        if self.fail_at is not None and len(stepper.moves) >= self.fail_at:
            raise RuntimeError("the board stopped answering")
        assert ml.enabled, "moved with the motor off"
        assert accel > 0 and speed > 0
        stepper.add(ml.t, dist, speed, accel)
        ml.max_speed = max(ml.max_speed, speed)
        ml.max_accel = max(ml.max_accel, accel)
        ml.t += abs(dist) / speed + speed / accel


class Client:
    def __init__(self, ml):
        self.ml, self.start, self.end = ml, ml.t, None
        ml.recording += 1

    def finish_measurements(self):
        self.end = self.ml.t
        self.ml.recording -= 1

    def get_samples(self):
        ml = self.ml
        if ml.no_samples:
            return np.zeros((0, 4))
        rate = ml.rate
        t = np.arange(self.start, self.end, 1. / rate)
        g = np.arange(self.start, self.end, 0.001)
        pos = np.array([ml.stepper.mm_at(x) / SD for x in g], float)
        p = np.interp(t, g, pos)
        v = np.gradient(p, t)
        rng = np.random.default_rng((ml.seed * 7919 + int(self.start * 1000)) % 2 ** 31)
        xyz = rng.normal(0., 1., (len(t), 3)) * np.array(ml.noise)
        xyz[:, 0] += (ml.amp * ml.driver.loudness() * np.cos(2 * math.pi * p / 64. + .3)
                      * (np.abs(v) > 5.))
        xyz[:, 1] += (.5 * ml.amp * ml.driver.loudness()
                      * np.cos(4 * math.pi * p / 64. + 1.) * (np.abs(v) > 5.))
        xyz[:, 2] += 9806.65
        if ml.lsb:
            xyz = np.round(xyz / ml.lsb) * ml.lsb
        return np.column_stack([t, xyz])


class Toolhead:
    def __init__(self, ml):
        self.ml = ml

    def dwell(self, s):
        self.ml.t += max(0., s)

    def wait_moves(self):
        pass

    def flush_step_generation(self):
        pass

    def get_last_move_time(self):
        return self.ml.t


class Enable:
    def __init__(self, ml):
        self.ml = ml

    def set_motors_enable(self, names, on):
        assert names == ["extruder"]
        changed = self.ml.enabled != on
        self.ml.enabled = on
        self.ml.enable_log.append(on)
        return changed


class Sensor:
    def __init__(self, detected, enabled=True):
        self.detected, self.enabled = detected, enabled

    def get_status(self, t):
        return {"filament_detected": self.detected, "enabled": self.enabled}


class Heater:
    def __init__(self):
        self.temperature, self.target, self.min_extrude_temp = 24., 0., 170.
        self.broken = False

    def get_status(self, t):
        if self.broken:
            raise RuntimeError("no reading")
        return {"temperature": self.temperature, "target": self.target}


class Extruder:
    def __init__(self, ml):
        self.extruder_stepper = type("ES", (), {"stepper": ml.stepper})()
        self.max_e_velocity, self.max_e_accel, self.max_e_dist = 120., 800., 50.
        self.heater = ml.heater

    def get_heater(self):
        return self.heater


class Web:
    task = None
    last = None

    def progress(self, *a):
        pass

    def _moving(self):
        return False


class Gcmd:
    class Error(Exception):
        pass

    error = Error                   # as in Klipper: the class of a command error

    def __init__(self, **kv):
        self.kv = {k.upper(): v for k, v in kv.items()}
        self.said = []

    def get(self, k, default=None):
        v = self.kv.get(k, default)
        return v if v is None else str(v)

    def _limits(self, k, v, minval, maxval, above):
        if (minval is not None and v < minval) or (maxval is not None and v > maxval) \
                or (above is not None and v <= above):
            raise Gcmd.Error("Error on '%s': out of range" % k)
        return v

    def get_int(self, k, default=None, minval=None, maxval=None):
        v = self.kv.get(k, default)
        return None if v is None else self._limits(k, int(v), minval, maxval, None)

    def get_float(self, k, default=None, above=None, maxval=None, minval=None):
        v = self.kv.get(k, default)
        return None if v is None else self._limits(k, float(v), minval, maxval, above)

    def respond_info(self, m):
        self.said.append(m)


class ML:
    """What exp_extruder uses of the MotionCal object and of Klipper."""

    def __init__(self, data_dir, section="tmc2209 extruder", autotune=False, **fields):
        self.data_dir = data_dir
        self.t = 50.
        self.recording = 0
        self.batch = True
        self.enabled = False
        self.enable_log = []
        self.max_speed = self.max_accel = 0.
        # the pretend accelerometer: an ADXL345's noise, and a motor whose
        # 1x line is `amp` mm/s2 at the starting settings
        self.rate, self.noise, self.lsb, self.amp, self.seed = (
            3200., ADXL_NOISE, ADXL_LSB, 150., 1)
        self.flat = False           # True: every driver state shakes the same
        self.loud = None            # or: loudness(fields, run current)
        self.no_samples = False
        self.stepper = Stepper(self)
        self.stepper.registered = "extruder"
        self.driver = Driver(self, **fields)
        self.heater = Heater()
        self.section = section
        self.sensors = {}
        self.objects = {"extruder": Extruder(self), "force_move": ForceMove(self),
                        "stepper_enable": Enable(self), "configfile": self,
                        section: self.driver}
        self.script = []
        self.fail_script = None     # text: a command containing it raises
        self.stop_after = None
        self.points = 0
        self.web = Web()
        self.printer = self.reactor = self.gcode = self
        self.shutdowns = []
        self.irun_seen = [27]       # every IRUN the driver ever held
        self.pin = True
        self.cfg = {}
        self.said = []
        self.clash = []
        self.files = []
        self.settings = {"extruder": {
            "microsteps": 16, "full_steps_per_rotation": 200, "rotation_distance": 4.69,
            "filament_diameter": 1.75, "nozzle_diameter": 0.4, "min_extrude_temp": 170.},
            section: {"run_current": 0.85, "driver_toff": 3, "driver_hstrt": 5,
                      "driver_hend": 0, "driver_tbl": 2}}
        if autotune:
            self.settings["autotune_tmc extruder"] = {"motor": "ldo-36sth20-1004ahg(xh)"}

    # Klipper
    def lookup_object(self, name, default=None):
        return self.objects.get(name, self.sensors.get(name, default))

    def lookup_objects(self):
        return list(self.objects.items()) + list(self.sensors.items())

    def get_start_args(self):
        return {"debugoutput": "x"} if self.batch else {}

    def monotonic(self):
        return 1000. + self.t

    def pause(self, t):
        return t

    def set(self, section, option, value):
        self.cfg.setdefault(section, {})[option] = value

    def invoke_shutdown(self, msg, *a):
        self.shutdowns.append(msg)

    def run_script_from_command(self, script):
        if self.fail_script and self.fail_script in script:
            raise RuntimeError("Klipper refused: " + script)
        self.script.append(script)
        w = dict(p.split("=", 1) for p in script.split()[1:])
        if script.startswith("SET_TMC_FIELD"):
            assert w["STEPPER"] == "extruder"
            self.driver.fields.v[w["FIELD"]] = int(w["VALUE"])
            self.irun_seen.append(self.driver.fields.v["irun"])
        elif script.startswith("SET_TMC_CURRENT"):
            # Klipper refuses above the helper's limit; the driver sets the
            # current in steps, and Klipper reports the step
            cur = float(w["CURRENT"])
            if cur != cur or cur in (float("inf"), float("-inf")):
                # int(nan) inside Klipper's helper: not a command error
                self.invoke_shutdown("Internal error on command: " + script)
                raise RuntimeError("shutdown")
            if cur > self.driver.max_current:
                raise Gcmd.Error("Error on '%s': CURRENT must have maximum of %s"
                                 % (script, self.driver.max_current))
            self.driver.set_current(cur, self.driver.req_hold_current)
            self.irun_seen.append(self.driver.fields.v["irun"])
        elif script.startswith("SET_FILAMENT_SENSOR"):
            # Klipper names a sensor by the last word of its section
            hit = [o for n, o in self.sensors.items() if n.split()[-1] == w["SENSOR"]]
            if len(script.split()) != 3 or not hit:
                raise Gcmd.Error("Unknown sensor: " + script)
            hit[0].enabled = bool(int(w["ENABLE"]))

    # MotionCal
    def _toolhead(self):
        return Toolhead(self)

    def _settings_now(self):
        return self.settings

    def _chips(self, gcmd):
        ml = self
        if gcmd.get("CHIP") not in (None, "fake chip"):
            raise gcmd.error("MotionCal: accelerometer [%s] unavailable" % gcmd.get("CHIP"))

        class Chip:
            def start_internal_client(self):
                return Client(ml)
        return [("fake chip", Chip())]

    def samples_of(self, client):
        return np.asarray(client.get_samples(), dtype=float)

    def offload(self, func, *a, **k):
        return func(*a, **k)

    def settle(self, limit=0.):
        return 0.

    def _stop_point(self):
        self.points += 1
        if self.stop_after is not None and self.points > self.stop_after:
            raise Stopped("stopped from the dashboard")

    def _msg(self, gcmd, text):
        self.said.append(text)

    def has_enable_pin(self, name):
        return self.pin

    def _apply_guard(self, gcmd):
        pass

    def _config_files(self):
        return list(self.files)

    def _in_includes(self, files, section, options):
        return list(self.clash)

    def _live_driver(self, fields, sec):
        return dict(fields.v)

    def _restore(self, backups):
        self.restored = backups


class Motor:
    """A [motioncal_driver extruder] section: the motor chosen on the
    Drivers tab, or one typed in."""

    def __init__(self, motor=None, max_current=None):
        self.motor, self.max_current = motor, max_current


def new_meta():
    return {"errors": [], "warnings": [], "done": []}


class Safety(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="mcext")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.ml = ML(self.dir)

    def refused(self, **kv):
        with self.assertRaises(Gcmd.Error) as c:
            ex.precheck(self.ml, Gcmd(**kv), tune=kv.pop("tune", False))
        self.assertEqual(self.ml.stepper.moves, [])
        return str(c.exception)

    def test_a_number_that_is_not_one_is_refused_before_anything_moves(self):
        # Klipper's own range checks let nan through; it must never reach a move
        # or a driver command
        nan, inf = float("nan"), float("inf")
        for tune, kv in ((False, {"flow_min": nan}), (False, {"flow_max": nan}),
                         (False, {"hold": nan}), (False, {"accel": nan}),
                         (False, {"accel": inf}), (False, {"line_width": nan}),
                         (False, {"layer_height": nan}), (False, {"flow_min": "nan"}),
                         (True, {"hold": nan}), (True, {"accel": nan}),
                         (True, {"accel": inf}), (True, {"accel": "-inf"}),
                         (True, {"flows": "4,nan,18"}), (True, {"flows": "inf"}),
                         (True, {"flows": "4,-inf"}), (True, {"hold": "NaN"})):
            ml = ML(self.dir)
            with self.assertRaises(Gcmd.Error) as c:
                ex.precheck(ml, Gcmd(confirm=1, no_filament=1, **kv), tune=tune)
            self.assertRegex(str(c.exception), "takes a number|takes flow rates|"
                             "out of range", (tune, kv))
            self.assertEqual((ml.stepper.moves, ml.script, ml.shutdowns), ([], [], []),
                             (tune, kv))

    def test_both_confirmations_are_needed(self):
        for kv in ({}, {"confirm": 1}, {"no_filament": 1}):
            self.ml.said = []
            self.assertFalse(ex.precheck(self.ml, Gcmd(**kv)))
            self.assertIn("NO_FILAMENT=1 CONFIRM=1", self.ml.said[-1])
            self.assertIn("WITHOUT FILAMENT", self.ml.said[-1])      # the advice stays
            self.assertNotIn("real printer", self.ml.said[-1])       # 0.40.3
            self.assertTrue(self.ml.said[-1].endswith("CONFIRM=1"), self.ml.said[-1])
            self.assertIn("WITHOUT FILAMENT", self.ml.said[-1])
        self.assertTrue(ex.precheck(self.ml, Gcmd(confirm=1, no_filament=1)))
        self.assertEqual(self.ml.stepper.moves, [])

    def test_a_switch_sensor_that_sees_filament_refuses(self):
        self.ml.sensors["filament_switch_sensor toolhead"] = Sensor(True)
        self.assertIn("reports filament", self.refused(confirm=1, no_filament=1))
        self.ml.sensors["filament_switch_sensor toolhead"].detected = False
        self.assertTrue(ex.precheck(self.ml, Gcmd(confirm=1, no_filament=1)))

    def test_a_motion_sensor_cannot_tell_at_standstill_and_does_not_refuse(self):
        self.ml.sensors["filament_motion_sensor sfs"] = Sensor(True)
        self.assertTrue(ex.precheck(self.ml, Gcmd(confirm=1, no_filament=1)))
        s = ex.sensors(self.ml)
        self.assertEqual((s[0]["kind"], s[0]["detected"]), ("motion", True))

    def test_a_heating_or_hot_nozzle_refuses(self):
        self.ml.heater.target = 210.
        self.assertIn("heating", self.refused(confirm=1, no_filament=1))
        self.ml.heater.target, self.ml.heater.temperature = 0., 185.
        self.assertIn("hot enough to extrude", self.refused(confirm=1, no_filament=1))
        self.ml.heater.temperature = 80.
        self.assertTrue(ex.precheck(self.ml, Gcmd(confirm=1, no_filament=1)))

    def test_busy_no_extruder_and_unsupported_driver(self):
        self.ml.web.task = "run 1"
        self.assertIn("refused while", self.refused(confirm=1, no_filament=1))
        self.ml.web = Web()
        ml = ML(self.dir, section="tmc2660 extruder")
        with self.assertRaises(Gcmd.Error) as c:
            ex.precheck(ml, Gcmd(confirm=1, no_filament=1), tune=True)
        self.assertIn("TMC2660", str(c.exception))
        self.assertTrue(ex.precheck(ml, Gcmd(confirm=1, no_filament=1)))   # the vibration test needs no driver
        del self.ml.objects["extruder"]
        self.assertIn("no [extruder]", self.refused(confirm=1, no_filament=1))

    def test_a_hotend_that_cannot_be_read_refuses(self):
        self.ml.heater.broken = True
        self.assertIn("could not be read", self.refused(confirm=1, no_filament=1))

    def test_other_sensors_are_named_as_not_checked(self):
        self.ml.sensors["hall_filament_width_sensor"] = object()
        self.ml.sensors["filament_motion_sensor my encoder"] = Sensor(True)
        s = {x["name"]: x for x in ex.sensors(self.ml)}
        self.assertEqual(s["hall_filament_width_sensor"]["kind"], "other")
        # Klipper names a sensor by the last word of its section
        self.assertEqual(s["filament_motion_sensor my encoder"]["short"], "encoder")
        self.assertTrue(ex.precheck(self.ml, Gcmd(confirm=1, no_filament=1)))
        meta = new_meta()
        ex.run_test(self.ml, Gcmd(steps=2, hold=0.6), self.dir, [0, 0, 0], meta)
        self.assertEqual([x for x in self.ml.script if "FILAMENT_SENSOR" in x],
                         ["SET_FILAMENT_SENSOR SENSOR=encoder ENABLE=0",
                          "SET_FILAMENT_SENSOR SENSOR=encoder ENABLE=1"])
        self.assertTrue(any("not checked by MotionCal" in m for m in self.ml.said))
        self.assertEqual(meta["extruder"]["sensors_unchecked"],
                         ["hall_filament_width_sensor"])

    def test_an_extruder_without_a_motor_of_its_own_is_refused_cleanly(self):
        # Kalico: [extruder] has no stepper, a synced [extruder_stepper belted]
        # answers in its place; nothing may be planned from it or switched on
        self.ml.stepper.registered = self.ml.stepper.name = "extruder_stepper belted"
        for tune in (False, True):
            with self.assertRaises(Gcmd.Error) as c:
                ex.precheck(self.ml, Gcmd(confirm=1, no_filament=1), tune=tune)
            self.assertIn("no [extruder] with a motor of its own", str(c.exception))
        with self.assertRaises(ex.ExtruderError):
            ex.run_test(self.ml, Gcmd(), self.dir, [0, 0, 0], new_meta())
        self.assertEqual(self.ml.enable_log, [])
        self.assertFalse(ex.info(self.ml)["ok"])

    def test_every_option_is_checked_before_anything_starts(self):
        ml = self.ml
        ml.sensors["filament_motion_sensor sfs"] = Sensor(True)
        for tune, kv in ((False, {"accel": 5000}), (False, {"flow_min": 30, "flow_max": 20}),
                         (False, {"flow_min": 300}), (False, {"line_width": 0.1}),
                         (False, {"chip": "nope"}), (False, {"hold": 20}),
                         (False, {"steps": 1}), (True, {"stages": "bogus"}),
                         (True, {"flows": "900"}), (True, {"flows": "abc"}),
                         (True, {"candidates": "0:5:2"}), (True, {"chip": "nope"}),
                         (True, {"candidates": "1:5:2:0"}),
                         (True, {"accel": 5000})):
            with self.assertRaises(Gcmd.Error, msg=str(kv)):
                ex.precheck(ml, Gcmd(confirm=1, no_filament=1, **kv), tune=tune)
        self.assertEqual((ml.script, ml.enable_log, ml.stepper.moves), ([], [], []))
        ex_lim = ml.objects["extruder"]
        ex_lim.max_e_dist = 0.
        with self.assertRaises(Gcmd.Error) as c:
            ex.precheck(ml, Gcmd(confirm=1, no_filament=1))
        self.assertIn("max_extrude_only_distance is 0", str(c.exception))
        self.assertIn("Nothing moved", str(c.exception))

    def test_the_run_checks_again_before_the_motor_turns(self):
        self.ml.sensors["filament_switch_sensor toolhead"] = Sensor(True)
        with self.assertRaises(ex.ExtruderError):
            ex.run_test(self.ml, Gcmd(), self.dir, [0, 0, 0], new_meta())
        self.assertEqual(self.ml.stepper.moves, [])
        self.assertEqual(self.ml.enable_log, [])


class WholeVibrationTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="mcext")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.ml = ML(self.dir)
        self.ml.sensors["filament_motion_sensor sfs"] = Sensor(True)

    def test_run_and_analysis(self):
        ml, meta = self.ml, new_meta()
        before = dict(ml.driver.fields.v)
        ex.run_test(ml, Gcmd(steps=5, hold=0.7), self.dir, [0, 0, 0], meta)
        mv = ml.stepper.moves
        self.assertEqual(len(mv), 10)
        # retract first, then back: the filament position never goes past the start
        self.assertTrue(all(mv[i][1] < 0 and mv[i + 1][1] == -mv[i][1]
                            for i in range(0, len(mv), 2)))
        self.assertEqual(ml.stepper.get_past_mcu_position(ml.t), 0)
        self.assertLessEqual(ml.max_speed, 120.)
        self.assertLessEqual(ml.max_accel, 800.)
        self.assertLessEqual(max(abs(m[1]) for m in mv), 50.)
        # nothing written to the driver; motor and sensor back as they were
        self.assertEqual(ml.driver.fields.v, before)
        self.assertFalse([s for s in ml.script if s.startswith("SET_TMC")])
        self.assertEqual(ml.enable_log, [True, False])
        self.assertTrue(ml.sensors["filament_motion_sensor sfs"].enabled)
        self.assertEqual([s for s in ml.script if "FILAMENT_SENSOR" in s],
                         ["SET_FILAMENT_SENSOR SENSOR=sfs ENABLE=0",
                          "SET_FILAMENT_SENSOR SENSOR=sfs ENABLE=1"])
        self.assertEqual(meta["errors"], [])
        r = ex.analyze_test(self.dir, meta)
        c = r["chips"]["fake chip"]
        self.assertEqual(len(c["points"]), 5)
        self.assertTrue(all("error" not in p for p in c["points"]))
        self.assertTrue(c["shakes"])
        self.assertAlmostEqual(c["points"][2]["lines"]["1"]["amp"],
                               ml.amp * ml.driver.loudness(), delta=30.)
        self.assertIn("switched off again", r["after"])
        # 0.40.3: no label in the run's meta, on the console or in the result
        self.assertEqual((meta["extruder"]["label"], r["label"]), ("", ""))
        self.assertTrue(ml.said[0].startswith("extruder vibration test: 5 flow rates "),
                        ml.said[0])
        self.assertIn("No filament, no heating", ml.said[0])
        self.assertNotIn("real printer", " ".join(ml.said))
        self.assertEqual(len(c["by_speed"]), 5)

    def test_long_holds_longer_and_says_so(self):
        ml = self.ml
        ex.run_test(ml, Gcmd(steps=2, hold=0.7, long=1), self.dir, [0, 0, 0], new_meta())
        for m in ml.stepper.moves:
            hold = (abs(m[1]) - m[2] * m[2] / m[3]) / m[2]
            self.assertAlmostEqual(hold, 2.8, delta=0.01)
            self.assertLessEqual(abs(m[1]), 50.)
        self.assertIn("2.8 s at speed", ml.said[0])

    def test_a_motor_that_was_on_is_left_on(self):
        self.ml.enabled = True
        ex.run_test(self.ml, Gcmd(steps=2, hold=0.6), self.dir, [0, 0, 0], new_meta())
        self.assertTrue(self.ml.enabled)

    def test_stop_and_failure_leave_everything_as_it_was(self):
        for how in ("stop", "fail"):
            ml, meta = ML(self.dir), new_meta()
            ml.sensors["filament_motion_sensor sfs"] = Sensor(True)
            if how == "stop":
                ml.stop_after = 2
            else:
                ml.objects["force_move"].fail_at = 3
            with self.assertRaises((Stopped, ex.ExtruderError)):
                ex.run_test(ml, Gcmd(steps=5, hold=0.6), self.dir, [0, 0, 0], meta)
            self.assertFalse(ml.enabled, how)
            self.assertTrue(ml.sensors["filament_motion_sensor sfs"].enabled, how)
            self.assertIn("after", meta["extruder"])


class Hardening(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="mcext")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_a_refused_option_changes_nothing_at_all(self):
        ml = ML(self.dir)
        ml.sensors["filament_motion_sensor sfs"] = Sensor(True)
        for kv in ({"accel": 5000}, {"flow_min": 30, "flow_max": 20}, {"line_width": 0.1}):
            with self.assertRaises(ex.ExtruderError):
                ex.run_test(ml, Gcmd(**kv), self.dir, [0, 0, 0], new_meta())
        self.assertEqual(ml.script, [])
        self.assertEqual(ml.enable_log, [])
        self.assertEqual(ml.stepper.moves, [])
        with self.assertRaises(ex.ExtruderError):
            ex.run_tune(ml, Gcmd(flows="abc"), self.dir, [0, 0, 0], new_meta())
        self.assertEqual(ml.script, [])
        self.assertEqual(ml.enable_log, [])

    def test_nothing_but_a_command_error_ever_leaves_a_test(self):
        # whatever goes wrong inside, Klipper must see an error it prints,
        # never one it shuts down on
        def enable_keyerror(ml):
            def boom(names, on):
                raise KeyError("extruder")
            ml.objects["stepper_enable"].set_motors_enable = boom

        def move_fails(ml):
            ml.objects["force_move"].fail_at = 3

        def no_samples(ml):
            ml.no_samples = True

        def analysis_breaks(ml):
            ml.offload = lambda f, *a, **k: (_ for _ in ()).throw(ZeroDivisionError("x"))
        for breaker in (enable_keyerror, move_fails, no_samples, analysis_breaks):
            for run, kv in ((ex.run_test, dict(steps=3, hold=0.6)),
                            (ex.run_tune, dict(flows="6", hold=0.6))):
                ml, meta = ML(self.dir), new_meta()
                ml.sensors["filament_motion_sensor sfs"] = Sensor(True)
                before = dict(ml.driver.fields.v)
                breaker(ml)
                with self.assertRaises(ex.ExtruderError, msg=breaker.__name__):
                    run(ml, Gcmd(**kv), self.dir, [0, 0, 0], meta)
                self.assertEqual(ml.driver.fields.v, before, breaker.__name__)
                self.assertEqual(ml.recording, 0, breaker.__name__)
                self.assertTrue(ml.sensors["filament_motion_sensor sfs"].enabled)
                self.assertFalse(ml.enabled)

    def test_a_recording_that_breaks_off_is_still_ended(self):
        ml = ML(self.dir)
        ml.objects["force_move"].fail_at = 3
        with self.assertRaises(ex.ExtruderError) as c:
            ex.run_test(ml, Gcmd(steps=4, hold=0.6), self.dir, [0, 0, 0], new_meta())
        self.assertIn("unexpected error", str(c.exception))
        self.assertIn("the board stopped answering", str(c.exception))
        self.assertEqual(ml.recording, 0)

    def test_the_chip_itself_is_asked_after_the_tune(self):
        for fault, restored, word in ((None, True, "the driver chip for the chopper"),
                                      ("silent", True, "Klipper's record"),
                                      ("stuck", False, "the driver chip answers hstrt 7")):
            ml, meta = ML(self.dir), new_meta()
            ml.batch = False
            ml.driver.chip_fault = fault
            try:
                ex.run_tune(ml, Gcmd(flows="6", hold=0.6, stages="interpolate"), self.dir,
                            [0, 0, 0], meta)
                self.assertTrue(restored, fault)
            except ex.ExtruderError as e:
                self.assertFalse(restored, fault)
                self.assertIn("NOT put back completely", str(e))
            tn = meta["exttune"]
            self.assertEqual(tn["restored"], restored, fault)
            self.assertIn(word, tn["after"], fault)
            self.assertEqual(bool(meta["errors"]), not restored, fault)
            if fault is None:
                # what the chip cannot give back is not claimed to be read from it
                self.assertIn("the run current and the speed threshold from Klipper's "
                              "record", tn["after"])
                # DRV_STATUS at standstill: mode and current scale from the chip
                self.assertIn("standing still, the driver chip reports StealthChop and "
                              "current scale 27", tn["chip_status"])
                self.assertNotIn("real printer", tn["chip_status"])

    def test_what_the_chip_reports_at_standstill_is_information_not_a_failure(self):
        ml, meta = ML(self.dir), new_meta()
        ml.batch = False
        ml.driver.status = {"stealth": 0, "cs_actual": 3}
        ex.run_tune(ml, Gcmd(flows="6", hold=0.6, stages="interpolate"), self.dir,
                    [0, 0, 0], meta)
        tn = meta["exttune"]
        self.assertTrue(tn["restored"])
        self.assertIn("would have it stand in StealthChop", tn["chip_status"])
        self.assertIn("IHOLD 27 and IRUN 27", tn["chip_status"])
        self.assertIn("information only", tn["chip_status"])
        self.assertNotIn("real printer", tn["chip_status"])

    def test_the_tune_takes_its_flow_rates_from_the_latest_vibration_test(self):
        root = os.path.join(self.dir, "runs", "20270101-120000")
        os.makedirs(os.path.join(root, runs.RAW))
        meta, pl = save_test_run(root, {1: 6., 2: 3.}, res_hz=120.)
        r = ex.analyze_test(root, meta)
        ml = ML(self.dir)
        flows, src = ex.worst_flows(ml)
        self.assertEqual(flows, sorted(set(round(w["flow"], 2)
                                           for w in r["chips"]["chip"]["worst"])))
        self.assertIn("20270101-120000", src)
        # an older run analysed again does not take over
        old = os.path.join(self.dir, "runs", "20261231-120000")
        os.makedirs(os.path.join(old, runs.RAW))
        meta, _ = save_test_run(old, {1: 6.}, res_hz=60.)
        ex.analyze_test(old, meta)
        self.assertEqual(ex.worst_flows(ml)[0], flows)
        self.assertEqual(ex.worst_flows(ML(tempfile.mkdtemp(dir=self.dir)))[0],
                         list(ex.TUNE_FLOWS))


class WholeTune(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="mcext")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def run_it(self, ml, **kv):
        meta = new_meta()
        kv.setdefault("flows", "6,14")
        kv.setdefault("hold", 0.6)
        ex.run_tune(ml, Gcmd(**kv), self.dir, [0, 0, 0], meta)
        return meta

    def state(self, ml):
        return dict(ml.driver.fields.v), ml.driver.run_current

    def lever(self, r, name):
        return next((lv for lv in r["levers"] if lv["lever"] == name), None)

    def test_each_lever_is_judged_against_the_start_and_everything_is_put_back(self):
        ml = ML(self.dir)
        before = self.state(ml)
        meta = self.run_it(ml)                  # the default stages
        self.assertEqual(self.state(ml)[0], before[0])
        self.assertAlmostEqual(self.state(ml)[1], before[1], places=3)
        tn = meta["exttune"]
        self.assertEqual((tn["format"], tn["stages"]), (2, list(ex.DEFAULT_STAGES)))
        self.assertTrue(tn["restored"])
        self.assertIn("every driver setting was put back", tn["after"])
        self.assertIn("Klipper's record", tn["after"])
        self.assertIn("extruder driver: every driver setting was put back", ml.said[-1])
        self.assertEqual(meta["errors"], [])
        self.assertEqual(ml.enable_log, [True, False])
        self.assertLessEqual(len(tn["measurements"]),
                             sum(ex.sets_planned(BASE, True, ex.DEFAULT_STAGES, False)))
        # neither the mode nor the run current was touched: not asked for
        self.assertFalse([x for x in ml.script if "tpwmthrs VALUE=0" in x
                          or "en_spreadcycle VALUE=1" in x])
        self.assertTrue(all("0.857" in x for x in ml.script
                            if x.startswith("SET_TMC_CURRENT")))
        # no label any more: the tune has run on a real printer
        self.assertFalse([m for m in ml.said if "real printer" in m])
        r = ex.analyze_tune(self.dir, meta)
        self.assertIsNone(r["label"])
        self.assertEqual([lv["lever"] for lv in r["levers"]],
                         ["chopper", "toff", "interpolate"])
        # no single winner: nothing is named "best" over the whole table
        self.assertNotIn("best", r)
        self.assertFalse([x for x in r["rows"] if x.get("named")])
        # every row but the start changes one lever only, at the set current
        for x in r["rows"]:
            self.assertEqual(x["state"]["mode"], "spread")
            self.assertAlmostEqual(x["state"]["current"], 0.857, places=3)
            if not x["baseline"]:
                self.assertTrue(set(x["changes"]) <= set(ex.LEVER_KEYS[x["lever"]]), x)
        ch = self.lever(r, "chopper")
        self.assertEqual((ch["status"], ch["confirmed"], ch["tried"]), ("quieter", True, 12))
        best = next(x for x in r["rows"] if x["key"] == ch["best"])
        # the model's optimum, confirmed in three closing rounds against the start
        self.assertEqual((best["state"]["hstrt"], best["state"]["hend"]), (2, 3))
        self.assertIn("hstrt 2 hend 3", ch["text"])
        self.assertIn("than hstrt 5 hend 0, in all 3 closing rounds", ch["text"])
        self.assertAlmostEqual(ch["gain_pct"], 100 * (1 - 1 / 1.573), delta=6.)
        closing = [m for m in tn["measurements"] if m["closing"]]
        self.assertEqual(sorted(m["role"] for m in closing), ["base"] * 3 + ["chopper"] * 3)
        # the off time does nothing in the model; interpolation off is louder
        self.assertEqual(self.lever(r, "toff")["status"], "same")
        self.assertIn("no useful difference", self.lever(r, "toff")["text"])
        ip = self.lever(r, "interpolate")
        self.assertEqual(ip["status"], "louder")
        self.assertIn("interpolation off: read", ip["text"])
        self.assertIn("louder than interpolation on", ip["text"])
        # the headline: the result at the set current
        self.assertIn("chopper timing: hstrt 2 hend 3:", r["headline"])
        self.assertIn("off time: no useful difference", r["headline"])
        self.assertNotIn(" A", r["headline"])
        self.assertTrue(r["clear"])
        self.assertGreater(r["scatter_pct"], 4.9)
        base = next(x for x in r["rows"] if x["baseline"])
        self.assertGreaterEqual(base["per"]["fake chip"]["rounds"], 4 + 3)
        self.assertEqual(base["changes"], {})
        line = ex.summary_lines({"exttune": r})[0]
        self.assertTrue(line.startswith("Extruder driver tuning: "))
        self.assertNotIn("real printer", line)
        json.dumps(runs.clean(r))

    def test_mode_and_current_are_only_tried_when_asked_for(self):
        ml = ML(self.dir)
        ml.objects["motioncal_driver extruder"] = Motor("ldo-36sth20-1004ahg(xh)")
        before = self.state(ml)
        meta = self.run_it(ml, stages="mode,current")
        tn = meta["exttune"]
        self.assertEqual(self.state(ml)[0], before[0])
        self.assertAlmostEqual(self.state(ml)[1], before[1], places=3)
        self.assertTrue(tn["restored"])
        cp = tn["currents"]
        self.assertEqual((cp["ref"], cp["lo"], cp["hi"], cp["motor_max"], cp["driver_max"]),
                         (0.85, 0.796, 0.918, 1.0, 2.0))
        # what the driver holds for each, and how far that really is
        self.assertEqual((round(cp["ref_held"], 3), round(cp["lo_held"], 3),
                          round(cp["hi_held"], 3), cp["lo_pct"], cp["hi_pct"]),
                         (0.857, 0.796, 0.918, -7.1, 7.1))
        # exactly two other currents were ever asked of the driver, and the
        # hold current was never touched
        cur = sorted(set(round(float(x.split("CURRENT=")[1]), 3) for x in ml.script
                         if x.startswith("SET_TMC_CURRENT")))
        self.assertEqual(cur, [0.796, 0.857, 0.918])
        self.assertFalse([x for x in ml.script if "HOLDCURRENT" in x])
        # no current field was ever written by itself: the commands were enough
        self.assertFalse([x for x in ml.script if "FIELD=irun" in x or "FIELD=ihold" in x])
        self.assertEqual(ml.shutdowns, [])
        # the console said which two, as the driver holds them and how far
        # that really is, before anything was changed
        self.assertTrue(any("run current: 0.80 A (-7.1 %) and 0.92 A (+7.1 %) are tried, "
                            "against the 0.857 A the driver holds for the set 0.85 A"
                            in m for m in ml.said), ml.said)
        r = ex.analyze_tune(self.dir, meta)
        self.assertEqual([lv["lever"] for lv in r["levers"]], ["mode", "current"])
        mo = self.lever(r, "mode")
        self.assertEqual((mo["status"], mo["confirmed"]), ("quieter", True))
        self.assertAlmostEqual(mo["gain_pct"], 55., delta=8.)
        self.assertRegex(mo["text"], r"^StealthChop at 0\.86 A: \d+ % quieter than "
                         r"SpreadCycle, in all 3 closing rounds$")
        # the mode row is at the set current: the mode is all it changes
        row = next(x for x in r["rows"] if x["key"] == mo["best"])
        self.assertEqual(row["changes"], {"mode": "stealth"})
        self.assertIn(ex.CAUTION_STEALTH, row["cautions"])
        cu = self.lever(r, "current")
        self.assertEqual(cu["tried"], 2)
        lo, hi = [next(x for x in r["rows"] if x["key"] == k) for k in cu["rows"]]
        # Use... asks for the step that was asked, not the driver's nearest
        self.assertEqual((lo["changes"], hi["changes"]),
                         ({"current": 0.796}, {"current": 0.918}))
        self.assertEqual((lo["state"]["cur_pct"], hi["state"]["cur_pct"]), (-7.1, 7.1))
        # the row shows what the driver held
        self.assertEqual((round(lo["state"]["current"], 3),
                          round(hi["state"]["current"], 3)), (0.796, 0.918))
        self.assertEqual(lo["cautions"], [ex.CAUTION_CURRENT])
        self.assertEqual(hi["cautions"], [ex.CAUTION_CURRENT_UP])   # the motor is known
        self.assertIn("−7.1 % (0.80 A)", cu["text"])
        self.assertIn("+7.1 % (0.92 A)", cu["text"])
        # the headline is the result at the set current; a current is never the gain
        self.assertTrue(r["headline"].startswith("StealthChop at 0.86 A: "))
        self.assertIn("quieter than SpreadCycle", r["headline"])
        self.assertTrue(r["headline"].endswith("the two run-current steps are on the card"))
        self.assertNotIn("0.80", r["headline"])
        self.assertNotIn("0.92", r["headline"])

    def test_an_unknown_motor_is_said_and_the_step_up_carries_the_caution(self):
        ml = ML(self.dir)
        meta = self.run_it(ml, stages="current")
        self.assertIsNone(meta["exttune"]["currents"]["motor_max"])
        self.assertTrue(any("does not know this extruder's motor" in m for m in ml.said))
        r = ex.analyze_tune(self.dir, meta)
        hi = next(x for x in r["rows"] if (x["state"].get("cur_pct") or 0) > 0)
        self.assertEqual(hi["cautions"], [ex.CAUTION_CURRENT_UP, ex.CAUTION_MOTOR_UNKNOWN])

    def test_the_step_up_is_never_sent_above_the_motors_rating_or_klippers_limit(self):
        for what in ("motor from the list", "motor typed in", "driver"):
            ml = ML(self.dir)
            if what == "motor from the list":
                # rated 1.0 A; the driver holds 1.000 A, its next step is 1.033 A
                ml.driver.step = 1. / 30.
                ml.settings["tmc2209 extruder"]["run_current"] = 1.0
                ml.run_script_from_command("SET_TMC_CURRENT STEPPER=extruder CURRENT=1.000")
                ml.objects["motioncal_driver extruder"] = Motor("ldo-36sth20-1004ahg(xh)")
                top, word = 1.0, "above the rated current of the motor"
            elif what == "motor typed in":
                # the next step, 0.887 A, is above 0.87 A
                ml.objects["motioncal_driver extruder"] = Motor("custom", 0.87)
                top, word = 0.857, "above the rated current of the motor"
            else:
                ml.driver.max_current = 0.86
                top, word = 0.857, "Klipper sets no more than 0.86 A on this driver"
            ml.script = []
            meta = self.run_it(ml, stages="current")
            tn = meta["exttune"]
            self.assertIsNone(tn["currents"]["hi"], what)
            self.assertTrue(any(word in n and "step up" in n for n in tn["notes"]), what)
            sent = [float(x.split("CURRENT=")[1]) for x in ml.script
                    if x.startswith("SET_TMC_CURRENT")]
            self.assertTrue(sent and max(sent) <= top + 1e-3, (what, sent))
            self.assertLessEqual(max(x for x in ml.irun_seen), 27 if top < 1. else 29, what)
            r = ex.analyze_tune(self.dir, meta)
            self.assertEqual(self.lever(r, "current")["tried"], 1, what)
            self.assertTrue(tn["restored"], what)
            # one step: said in the singular, with the reason for the other,
            # before anything is changed; and the headline does not say "two"
            line = next(m for m in ml.said if m.startswith("run current: "))
            self.assertRegex(line, r"^run current: \d\.\d\d A \(-\d+\.\d %\) is tried, "
                             r"against the", what)
            self.assertIn("step up", line, what)
            self.assertIn(word, line, what)
            self.assertNotIn(" are tried", line, what)
            self.assertTrue(r["headline"].endswith(
                "the one run-current step tried is on the card"), r["headline"])

    def test_the_step_up_is_the_highest_driver_step_inside_every_limit(self):
        # rated 0.90 A: of the steps above 0.857 A (0.887, 0.918, 0.949) only
        # 0.887 A is inside the rating; that one is tried, worked out before
        # anything is written, and nothing above the rating is ever held
        ml = ML(self.dir)
        ml.objects["motioncal_driver extruder"] = Motor("custom", 0.90)
        before = self.state(ml)
        meta = self.run_it(ml, stages="current,interpolate")
        tn = meta["exttune"]
        cp = tn["currents"]
        self.assertEqual((round(cp["hi_held"], 3), cp["hi_pct"], cp["hi"]),
                         (0.888, 3.6, 0.888))
        self.assertLessEqual(max(ml.irun_seen), 28)
        self.assertEqual([m["state"].get("cur_pct") for m in tn["measurements"]
                          if m["stage"] == "current" and not m["closing"]][:2],
                         [-7.1, 3.6])
        up = next(m for m in tn["measurements"] if m["state"].get("cur_pct") == 3.6)
        self.assertEqual((round(up["state"]["current"], 3),
                          up["state"]["asked_current"]), (0.888, 0.888))
        self.assertTrue(any(m["stage"] == "interpolate" for m in tn["measurements"]))
        self.assertEqual(self.state(ml), before)
        self.assertTrue(tn["restored"])
        self.assertEqual(ml.shutdowns, [])

    def test_a_current_the_driver_does_not_take_is_left_out_not_measured(self):
        ml = ML(self.dir)
        real = ml.run_script_from_command
        # neither the command nor the field written in its place arrives
        ml.run_script_from_command = lambda x: None if (
            "CURRENT=0.918" in x or "FIELD=irun VALUE=29" in x
            or "FIELD=ihold VALUE=29" in x) else real(x)
        meta = self.run_it(ml, stages="current")
        tn = meta["exttune"]
        self.assertTrue(any("run current +7.1 % (0.92 A) left out: the driver did not "
                            "take it" in n for n in tn["notes"]), tn["notes"])
        self.assertEqual(sorted(set(m["state"].get("cur_pct") for m in tn["measurements"]
                                    if m["stage"] == "current")), [-7.1])
        self.assertTrue(tn["restored"])

    def test_the_steps_are_left_out_while_a_current_is_in_use_that_is_not_saved(self):
        # "Use now" set another current: the tune does not step from there
        ml = ML(self.dir)
        ml.run_script_from_command("SET_TMC_CURRENT STEPPER=extruder CURRENT=0.796")
        ml.script = []
        before = self.state(ml)
        meta = self.run_it(ml, stages="current,interpolate")
        tn = meta["exttune"]
        self.assertTrue(any("a current is in use that is not saved" in n
                            for n in tn["notes"]), tn["notes"])
        self.assertFalse([m for m in tn["measurements"] if m["stage"] == "current"])
        self.assertFalse([x for x in ml.script if x.startswith("SET_TMC_CURRENT")])
        self.assertEqual(self.state(ml), before)
        self.assertTrue(tn["restored"])

    def test_every_way_out_of_another_current_puts_it_back(self):
        # a Stop and a failing move, at the step up and at the step down, on a
        # stock-like and on a Kalico-like current helper: the fields and what
        # the helper remembers are as at the start, and nothing shut down
        for kalico in (False, True):
            for at in ("up", "down"):
                for how in ("stop", "move fails"):
                    what = (kalico, at, how)
                    ml = ML(self.dir)
                    if kalico:
                        ml.driver.be_kalico(0.85)
                    home = ml.driver.fields.v["irun"]
                    before = self.state(ml)
                    kept = (getattr(ml.driver, "actual_current", None),
                            getattr(ml.driver, "req_run_current", None))
                    real = ml._stop_point
                    hit = []

                    def stop(ml=ml, real=real, hit=hit, how=how, at=at, home=home):
                        irun = ml.driver.fields.v["irun"]
                        if (irun > home if at == "up" else irun < home) and not hit:
                            hit.append(1)
                            if how == "stop":
                                raise Stopped("stopped from the dashboard")
                            ml.objects["force_move"].fail_at = len(ml.stepper.moves) + 1
                        return real()
                    ml._stop_point = stop
                    real_rec = ex._record

                    def rec(ml_, c, run_dir, fmt, info, **k):   # a stop point inside
                        if info.get("key"):
                            ml_._stop_point()
                        return real_rec(ml_, c, run_dir, fmt, info, **k)
                    ex._record = rec
                    meta = new_meta()
                    try:
                        with self.assertRaises((Stopped, ex.ExtruderError)):
                            ex.run_tune(ml, Gcmd(flows="6,14", hold=0.6, stages="current"),
                                        self.dir, [0, 0, 0], meta)
                    finally:
                        ex._record = real_rec
                    self.assertTrue(hit, what)
                    self.assertEqual(self.state(ml), before, what)
                    self.assertEqual((getattr(ml.driver, "actual_current", None),
                                      getattr(ml.driver, "req_run_current", None)),
                                     kept, what)
                    self.assertTrue(meta["exttune"]["restored"], what)
                    self.assertFalse(ml.enabled, what)
                    self.assertEqual(ml.shutdowns, [], what)

    def test_a_helper_that_rounds_down_gets_its_request_back_not_its_read_back(self):
        # Kalico's TMC5160 / TMC2240: asking for the read-back current lands
        # one step lower. The start is put back by what was ASKED for.
        ml = ML(self.dir)
        ml.driver.be_kalico(0.85)
        self.assertEqual(ml.driver.fields.v["irun"], 26)        # 0.826 A held
        # the trap itself: re-asking the read-back would lose a step
        self.assertEqual(ml.driver._bits(ml.driver.run_current), 25)
        before = self.state(ml)
        meta = self.run_it(ml, stages="current,interpolate")
        tn = meta["exttune"]
        self.assertEqual(self.state(ml), before)
        self.assertEqual((ml.driver.actual_current, ml.driver.req_run_current),
                         (0.85, 0.85))
        self.assertTrue(tn["restored"])
        self.assertEqual(ml.shutdowns, [])
        # every return to the start asked for 0.85 A, never for 0.826 A
        back = set(x.split("CURRENT=")[1] for x in ml.script
                   if x.startswith("SET_TMC_CURRENT")) - set(
            ex._amps(tn["currents"][k]) for k in ("lo", "hi"))
        self.assertEqual(back, {"0.85"})
        # and every row that is not a current step was measured at 0.826 A
        for m in tn["measurements"]:
            if m["state"].get("cur_pct") is None:
                self.assertAlmostEqual(m["state"]["current"], 27 * ml.driver.step,
                                       places=6)
        cp = tn["currents"]
        for k in ("lo", "hi"):
            self.assertLessEqual(abs(cp[k + "_held"] / cp["ref_held"] - 1.), 0.10)
        self.assertTrue(any(m["state"].get("cur_pct") == cp["hi_pct"]
                            for m in tn["measurements"]))

    def test_a_step_the_firmware_would_shut_down_on_is_never_asked_for(self):
        # Kalico with driver_CS: out of range means a shutdown from inside the
        # helper. Every request is worked out on a copy first.
        ml = ML(self.dir)
        # the next step up would need a request above 0.855 A
        ml.driver.be_kalico(0.85, shut_above=0.855)
        before = self.state(ml)
        meta = self.run_it(ml, stages="current")
        tn = meta["exttune"]
        self.assertEqual(ml.shutdowns, [])
        self.assertIsNone(tn["currents"]["hi"])
        self.assertIsNotNone(tn["currents"]["lo"])
        sent = [float(x.split("CURRENT=")[1]) for x in ml.script
                if x.startswith("SET_TMC_CURRENT")]
        self.assertTrue(sent and max(sent) <= 0.855, sent)
        self.assertEqual(self.state(ml), before)
        self.assertTrue(tn["restored"])

    def test_the_current_lever_with_tmc_autotune_loaded(self):
        ml = ML(self.dir, autotune=True)
        before = self.state(ml)
        meta = self.run_it(ml, stages="current")
        tn = meta["exttune"]
        self.assertEqual(self.state(ml), before)
        self.assertTrue(tn["restored"])
        self.assertEqual(sorted(set(m["state"].get("cur_pct") for m in tn["measurements"]
                                    if m["stage"] == "current")), [-7.1, 7.1])
        # a result of it is not saved while autotune would set the driver again
        with self.assertRaises(Gcmd.Error) as c:
            ex.apply(ml, Gcmd(current=0.796, queue=1))
        self.assertIn("autotune_tmc extruder", str(c.exception))

    def seckit(self):
        """A pretend printer shaped like the first real run (SecKit,
        2026-12-22): SpreadCycle 0.70 A, toff 4 hstrt 7 hend 6 tbl 0,
        interpolation off; StealthChop at the same current 32 % quieter;
        the level falling steeply with the current; chopper timing, off
        time, blank time and interpolation making no useful difference."""
        ml = ML(self.dir, toff=4, hstrt=7, hend=6, tbl=0, intpol=0, irun=20, ihold=20)
        ml.driver.step = 0.696 / 21.
        ml.driver.run_current = 0.696
        ml.settings["tmc2209 extruder"].update(run_current=0.70, driver_toff=4,
                                               driver_hstrt=7, driver_hend=6, driver_tbl=0)
        ml.objects["motioncal_driver extruder"] = Motor("ldo-36sth20-1004ahg(xh)")
        ml.amp = 600.

        def loud(f, cur):
            k = (cur / 0.696) ** 2.5
            if ex.mode_of(f) == "stealth":
                k *= 0.681
            if (f["hstrt"], f["hend"]) != (7, 6):
                k *= 1.02 + 0.01 * ((f["hstrt"] + f["hend"]) % 4)
            if f["toff"] != 4:
                k *= 1.05
            if f["tbl"] != 0:
                k *= 1.10
            if f["intpol"]:
                k *= 0.97
            return k
        ml.loud = loud
        return ml

    def test_the_first_real_runs_shape_gives_the_per_lever_card(self):
        ml = self.seckit()
        before = self.state(ml)
        meta = self.run_it(ml, stages="mode,current,chopper,toff,interpolate",
                           flows="4,9,18", hold=1.0)
        tn = meta["exttune"]
        self.assertEqual(self.state(ml)[0], before[0])
        self.assertTrue(tn["restored"])
        # 0.696 A held, steps of 0.033 A: two steps each way are 9.5 %
        self.assertEqual((tn["currents"]["lo"], tn["currents"]["hi"]), (0.63, 0.762))
        self.assertEqual((tn["currents"]["lo_pct"], tn["currents"]["hi_pct"]), (-9.5, 9.5))
        r = ex.analyze_tune(self.dir, meta)
        self.assertEqual([lv["lever"] for lv in r["levers"]], list(ex.STAGES))
        mo, cu, ch, to, ip = [self.lever(r, k) for k in ex.STAGES]
        self.assertEqual((mo["status"], mo["confirmed"]), ("quieter", True))
        self.assertAlmostEqual(mo["gain_pct"], 32., delta=6.)
        self.assertRegex(mo["text"], r"^StealthChop at 0\.70 A: \d\d % quieter than "
                         r"SpreadCycle, in all 3 closing rounds$")
        # chopper timing was measured at the SET current this time
        for k in ch["rows"]:
            x = next(y for y in r["rows"] if y["key"] == k)
            self.assertAlmostEqual(x["state"]["current"], 0.696, places=3)
        self.assertEqual((ch["status"], to["status"], ip["status"]),
                         ("same", "same", "same"))
        self.assertIn("no useful difference (12 settings tried", ch["text"])
        # the two current steps: each says what it did, by itself
        self.assertRegex(cu["text"], r"^−9\.5 % \(0\.63 A\): \d\d % quieter in all 3 "
                         r"closing rounds; \+9\.5 % \(0\.76 A\): read \d\d % louder$")
        self.assertRegex(r["headline"], r"^StealthChop at 0\.70 A: \d\d % quieter than "
                         r"SpreadCycle; chopper timing, off time and interpolation: no "
                         r"useful difference; the two run-current steps are on the card$")
        # exactly three currents were ever in the driver
        cur = sorted(set(round(float(x.split("CURRENT=")[1]), 3) for x in ml.script
                         if x.startswith("SET_TMC_CURRENT")))
        self.assertEqual(cur, [0.63, 0.696, 0.762])

    def test_runs_made_by_0_40_1_are_read_lever_by_lever_as_far_as_they_go(self):
        base = {"mode": "spread", "current": 0.696, "intpol": 0, "toff": 4, "hstrt": 7,
                "hend": 6, "tbl": 0}

        def row(**kv):
            st = dict(base, **kv)
            return ex.state_key(st), {"state": st}
        per = dict([row(), row(mode="stealth"), row(current=0.597), row(current=0.497),
                    row(mode="stealth", current=0.497),
                    row(current=0.497, hstrt=2, hend=3), row(current=0.497, toff=5),
                    row(mode="stealth", current=0.497, intpol=1)])
        bk = ex.state_key(base)
        plan = {lv["lever"]: lv["pairs"] for lv in ex._legacy_levers(base, bk, per)}
        k = lambda **kv: ex.state_key(dict(base, **kv))      # noqa: E731
        # one lever against the start: its row, compared with the start
        self.assertEqual(plan["mode"], [(k(mode="stealth"), bk)])
        self.assertEqual(sorted(plan["current"]),
                         sorted([(k(current=0.597), bk), (k(current=0.497), bk)]))
        # chopper timing was only measured at 0.50 A: compared with the row
        # that is the same but for the timing
        self.assertEqual(plan["chopper"], [(k(current=0.497, hstrt=2, hend=3),
                                            k(current=0.497))])
        self.assertEqual(plan["toff"], [(k(current=0.497, toff=5), k(current=0.497))])
        self.assertEqual(plan["interpolate"], [(k(mode="stealth", current=0.497, intpol=1),
                                                k(mode="stealth", current=0.497))])

    @unittest.skipUnless(os.path.isdir("/tmp/exttune_seckit/y/20261222-141233/raw"),
                         "the first real run's report is not on this machine")
    def test_the_first_real_run_itself_read_again(self):
        run = "/tmp/exttune_seckit/y/20261222-141233"
        meta = runs.read_json(os.path.join(run, "meta.json"))
        r = ex.analyze_tune(run, meta)
        self.assertEqual((r["format"], r["made_with"]), (2, 1))
        mo = self.lever(r, "mode")
        self.assertEqual((mo["status"], mo["confirmed"]), ("quieter", True))
        # 27 % in the three closing rounds alone (32 % over all four readings)
        self.assertAlmostEqual(mo["gain_pct"], 27., delta=3.)
        self.assertIn("StealthChop at 0.70 A:", mo["text"])
        cu = self.lever(r, "current")
        self.assertEqual(cu["status"], "unconfirmed")
        self.assertIn("(one reading, not confirmed)", cu["text"])
        ch = self.lever(r, "chopper")
        self.assertEqual(ch["status"], "same")
        self.assertTrue(ch["at"] and "0.50 A" in ch["at"][0])
        self.assertEqual(self.lever(r, "current")["tried"], 2)
        self.assertTrue(any("made with MotionCal 0.40.1" in n for n in r["notes"]))
        self.assertTrue(r["headline"].startswith("StealthChop at 0.70 A: "))
        self.assertNotIn("0.50 A", r["headline"])
        json.dumps(runs.clean(r))

    def recorded_modes(self, ml, **kv):
        """Run a tune and note, for every recording, the state it was filed
        under and the mode registers the driver held while it was taken."""
        seen, real = [], ex._record

        def spy(ml_, c, run_dir, fmt, info, **k):
            if info.get("key"):
                seen.append((info["key"], {f: ml.driver.fields.v[f]
                                           for f in ("en_spreadcycle", "tpwmthrs")}))
            return real(ml_, c, run_dir, fmt, info, **k)
        ex._record = spy
        try:
            meta = self.run_it(ml, **kv)
        finally:
            ex._record = real
        return meta, seen

    def test_a_speed_threshold_baseline_is_measured_as_what_it_is(self):
        ml = ML(self.dir, tpwmthrs=220)     # stealthchop_threshold above 0
        before = self.state(ml)
        meta, seen = self.recorded_modes(ml, stages="mode,chopper,interpolate", quick=1)
        tn = meta["exttune"]
        self.assertEqual(tn["baseline"]["mode"], "mixed")
        start = {"en_spreadcycle": 0, "tpwmthrs": 220}
        modes = set()
        for key, regs in seen:
            mode = key.split("|")[0]
            modes.add(mode)
            # every recording ran in the mode it is filed under
            self.assertEqual(ex.mode_of(regs), mode, key)
            if mode == "mixed":
                self.assertEqual(regs, start)
        self.assertEqual(modes, {"mixed", "spread", "stealth"})
        # hysteresis acts in SpreadCycle and every lever is compared with the
        # start as it is: chopper timing is not tried, and that is said
        self.assertFalse([m for m in tn["measurements"] if m["stage"] == "chopper"])
        self.assertTrue(any("chopper timing and off time were not tried" in n
                            for n in tn["notes"]))
        # interpolation is tried in the starting mode, with its exact registers
        ip = [regs for key, regs in seen if key.endswith("|0")]
        self.assertTrue(ip and all(regs == start for regs in ip))
        self.assertEqual(self.state(ml)[0], before[0])

    def test_without_a_threshold_option_the_baseline_is_measured_with_its_own_registers(self):
        ml = ML(self.dir, en_spreadcycle=1)     # no stealthchop_threshold at all
        meta, seen = self.recorded_modes(ml, stages="mode", quick=1)
        base_key = ex.state_key(meta["exttune"]["baseline"])
        got = [regs for key, regs in seen if key == base_key]
        self.assertGreaterEqual(len(got), 3)
        self.assertTrue(all(r == {"en_spreadcycle": 1, "tpwmthrs": 0xfffff} for r in got))
        self.assertEqual(ml.driver.fields.v["en_spreadcycle"], 1)

    def test_a_state_the_driver_did_not_take_stops_the_tune(self):
        ml = ML(self.dir)
        real = ml.run_script_from_command
        # the mode switch is swallowed: the driver stays in SpreadCycle
        ml.run_script_from_command = lambda s: None if "tpwmthrs VALUE=0" in s else real(s)
        meta = new_meta()
        with self.assertRaises(ex.ExtruderError) as c:
            ex.run_tune(ml, Gcmd(flows="6", hold=0.6, stages="mode"), self.dir,
                        [0, 0, 0], meta)
        self.assertIn("did not take a setting", str(c.exception))
        self.assertFalse(any(m["key"].startswith("stealth")
                             for m in meta["exttune"]["measurements"]))

    def test_a_motor_below_the_sensors_noise_is_not_ranked(self):
        ml = ML(self.dir)
        ml.amp = 15.
        before = self.state(ml)
        meta = self.run_it(ml)
        tn = meta["exttune"]
        self.assertTrue(tn["unmeasurable"])
        self.assertEqual(len(tn["measurements"]), 2)     # the start, twice; then it ends
        self.assertEqual(self.state(ml)[0], before[0])
        self.assertTrue(tn["restored"])
        self.assertIn("not measurable with this sensor", ml.said[-1])
        r = ex.analyze_tune(self.dir, meta)
        self.assertTrue(r["unmeasurable"])
        self.assertEqual((r["rows"], r["levers"], r["clear"]), ([], [], False))
        self.assertIn("nothing can be compared", r["headline"])
        self.assertIn("would have to be above about", r["why"])

    def test_identical_states_are_not_a_win(self):
        # the motor is seen, but no setting changes anything
        ml = ML(self.dir)
        ml.flat = True
        r = ex.analyze_tune(self.dir, self.run_it(ml))
        self.assertFalse(r["clear"])
        self.assertFalse(r["unmeasurable"])

    def test_a_stop_before_the_first_measurement_claims_nothing(self):
        ml = ML(self.dir)
        ml.stop_after = 0
        meta = new_meta()
        with self.assertRaises(Stopped):
            ex.run_tune(ml, Gcmd(flows="6,14", hold=0.6), self.dir, [0, 0, 0], meta)
        r = ex.analyze_tune(self.dir, meta)
        self.assertEqual(r["rows"], [])
        self.assertIn("ended before anything was measured", r["headline"])
        self.assertNotIn("quiet", ex.summary_lines({"exttune": r})[0].split(":", 1)[1])

    def test_only_what_was_asked_is_tried(self):
        ml = ML(self.dir)
        meta = self.run_it(ml, stages="chopper", quick=1)
        r = ex.analyze_tune(self.dir, meta)
        self.assertTrue(all(x["state"]["mode"] == "spread" for x in r["rows"]))
        self.assertTrue(all(abs(x["state"]["current"] - 0.857) < 1e-6 for x in r["rows"]))
        self.assertFalse([s for s in ml.script if s.startswith("SET_TMC_CURRENT")
                          and "0.857" not in s])
        with self.assertRaises(ex.ExtruderError) as c:
            self.run_it(ML(self.dir), stages="everything")
        self.assertIn("without STAGES: chopper, toff, interpolate", str(c.exception))

    def test_candidates_are_tried_and_a_forbidden_one_is_left_out_with_the_reason(self):
        ml = ML(self.dir)
        meta = self.run_it(ml, candidates="3:2:3/1:2:3:0", stages="chopper")
        keys = [m["key"] for m in meta["exttune"]["measurements"]]
        self.assertTrue(any("|3/2/3/2|" in k for k in keys))
        self.assertFalse(any("|1/2/3/0|" in k for k in keys))
        self.assertTrue(any("toff 1" in n and "left out" in n
                            for n in meta["exttune"]["notes"]))

    def test_no_enable_pin_keeps_toff(self):
        ml = ML(self.dir)
        ml.pin = False
        meta = self.run_it(ml, stages="toff")
        self.assertFalse([s for s in ml.script if "FIELD=toff" in s])
        self.assertTrue(any("no enable pin" in n for n in meta["exttune"]["notes"]))

    def test_stealthchop_is_switched_at_standstill_and_warmed_up(self):
        ml = ML(self.dir)
        self.run_it(ml, stages="mode")
        i = next(k for k, s in enumerate(ml.script) if "FIELD=tpwmthrs VALUE=0" in s)
        self.assertGreaterEqual(i, 0)
        # the first moves after the switch are the warm-up: 400 full steps
        warm = 400 * SD * 16
        self.assertTrue(any(abs(abs(m[1]) - warm) < 1e-6 for m in ml.stepper.moves))

    def test_every_way_out_puts_the_driver_back(self):
        for how in ("stop", "move fails", "a setting is refused"):
            ml = ML(self.dir)
            ml.sensors["filament_motion_sensor sfs"] = Sensor(False)
            before = self.state(ml)
            if how == "stop":
                ml.stop_after = 6
            elif how == "move fails":
                ml.objects["force_move"].fail_at = 30
            else:
                ml.fail_script = "FIELD=hend VALUE=1"
            meta = new_meta()
            with self.assertRaises((Stopped, ex.ExtruderError)):
                ex.run_tune(ml, Gcmd(flows="6,14", hold=0.6), self.dir, [0, 0, 0], meta)
            self.assertEqual(self.state(ml)[0], before[0], how)
            self.assertAlmostEqual(self.state(ml)[1], before[1], places=3, msg=how)
            self.assertTrue(meta["exttune"]["restored"], how)
            self.assertFalse(ml.enabled, how)
            self.assertTrue(ml.sensors["filament_motion_sensor sfs"].enabled, how)
            self.assertEqual(meta["errors"], [], how)
            # the outcome of the restore is said on the console whatever happened
            self.assertTrue(any(m.startswith("extruder driver: every driver setting was "
                                             "put back") for m in ml.said), how)

    def stop_in_stealth(self, ml):
        """Arrange a Stop while the driver is in StealthChop."""
        real = ml._stop_point
        ml.stopped = False

        def stop():
            f = ml.driver.fields.v
            if f["tpwmthrs"] == 0:
                ml.stopped = True
                raise Stopped("stopped from the dashboard")
            return real()
        ml._stop_point = stop

    def test_one_write_that_fails_once_does_not_stop_the_restore(self):
        ml = ML(self.dir)
        before = self.state(ml)
        self.stop_in_stealth(ml)
        real, failed = ml.run_script_from_command, []

        def script(s):
            # the first write of the restore fails, once (the run current was
            # not changed by these levers, so nothing is written for it)
            if ml.stopped and "FIELD=tpwmthrs" in s and not failed:
                failed.append(s)
                raise RuntimeError("no answer from the driver")
            return real(s)
        ml.run_script_from_command = script
        meta = new_meta()
        with self.assertRaises(Stopped):
            ex.run_tune(ml, Gcmd(flows="6,14", hold=0.6, stages="mode,chopper"),
                        self.dir, [0, 0, 0], meta)
        self.assertEqual(len(failed), 1)
        self.assertEqual(self.state(ml)[0], before[0])
        self.assertTrue(meta["exttune"]["restored"])
        self.assertFalse([x for x in ml.script if x.startswith("SET_TMC_CURRENT")])

    def test_a_setting_that_cannot_be_put_back_does_not_stop_the_others_and_is_said(self):
        ml = ML(self.dir)
        before = self.state(ml)
        real_stop = ml._stop_point
        ml.stopped = False

        def stop():
            if ml.driver.fields.v["irun"] != 27:    # at another current
                ml.stopped = True
                raise Stopped("stopped from the dashboard")
            return real_stop()
        ml._stop_point = stop
        real_rec = ex._record

        def rec(ml_, c, run_dir, fmt, info, **k):     # a stop point inside the state
            if info.get("key"):
                ml_._stop_point()
            return real_rec(ml_, c, run_dir, fmt, info, **k)
        real, armed = ml.run_script_from_command, []

        def script(s):
            # from the Stop on the current cannot be written, by the command
            # or field by field
            if ml.stopped and (s.startswith("SET_TMC_CURRENT") or "FIELD=irun" in s):
                armed.append(s)
                raise RuntimeError("no answer from the driver")
            return real(s)
        ml.run_script_from_command = script
        meta = new_meta()
        ex._record = rec
        try:
            with self.assertRaises(ex.ExtruderError) as c:
                ex.run_tune(ml, Gcmd(flows="6,14", hold=0.6, stages="current,chopper"),
                            self.dir, [0, 0, 0], meta)
        finally:
            ex._record = real_rec
        # the command and then the field, tried twice
        self.assertEqual([a.split()[0] for a in armed],
                         ["SET_TMC_CURRENT", "SET_TMC_FIELD"] * 2)
        self.assertIn("NOT put back completely", str(c.exception))
        self.assertIn("the run current could not be written", str(c.exception))
        self.assertIn("stopped from the dashboard", str(c.exception))
        # the mode and everything else went back all the same
        f = ml.driver.fields.v
        self.assertEqual((f["tpwmthrs"], f["en_spreadcycle"]),
                         (before[0]["tpwmthrs"], before[0]["en_spreadcycle"]))
        self.assertEqual({k: f[k] for k in ex.CHOP}, {k: before[0][k] for k in ex.CHOP})
        tn = meta["exttune"]
        self.assertFalse(tn["restored"])
        self.assertIn("NOT everything", tn["after"])
        self.assertIn("irun is 25, was 27", tn["after"])
        self.assertTrue(any("restart Klipper" in e for e in meta["errors"]))
        self.assertTrue(any(m.startswith("extruder driver: NOT everything")
                            for m in ml.said))
        self.assertFalse(ml.enabled)


class UseIt(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="mcext")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.ml = ML(self.dir)

    def mode(self, ml=None):
        f = (ml or self.ml).driver.fields.v
        return ex.mode_of(f), round((ml or self.ml).driver.run_current, 3), f["irun"]

    def test_until_restart_sets_and_reads_back(self):
        ml = self.ml
        ex.apply(ml, Gcmd(mode="stealthchop", current=0.80, hstrt=2, hend=3,
                          interpolate=0, req="r1"))
        f = ml.driver.fields.v
        self.assertEqual((f["tpwmthrs"], f["en_spreadcycle"], f["hstrt"], f["hend"],
                          f["intpol"]), (0, 0, 2, 3, 0))
        self.assertAlmostEqual(ml.driver.run_current, 0.796, places=3)
        self.assertTrue(any("it holds 0.796 A for the 0.800 A asked" in m for m in ml.said))
        self.assertEqual(ml.shutdowns, [])
        # switching the extruder to StealthChop says what Klipper's documentation says
        self.assertIn(ex.NOTE_STEALTH_KLIPPER, ml.said)
        self.assertIn("Klipper's documentation says SpreadCycle generally gives more "
                      "torque and better positional accuracy", ex.NOTE_STEALTH_KLIPPER)
        self.assertIn(ex.CAUTION_CURRENT, ml.said)
        rec = cfgsave.load(self.dir)
        self.assertEqual((rec["state"], rec["kind"], rec["req"]),
                         (cfgsave.APPLIED, "extruder", "r1"))
        self.assertEqual(cfgsave.pending_load(self.dir), [])
        self.assertEqual(ml.cfg, {})

    def test_queue_commit_and_put_back(self):
        ml = self.ml
        ex.apply(ml, Gcmd(mode="stealthchop", current=0.796, tbl=1, queue=1))
        item = cfgsave.pending_load(self.dir)[0]
        self.assertEqual((item["key"], item["kind"]), ("extruder", "extruder"))
        self.assertEqual(item["want"], {"tmc2209 extruder": {
            "driver_tbl": 1, "stealthchop_threshold": 999999, "run_current": 0.796}})
        sec, want, backup = ex.commit(ml, item)
        self.assertEqual(sec, "tmc2209 extruder")
        self.assertIsNone(backup)
        self.assertEqual(ml.cfg[sec], {"driver_tbl": "1", "run_current": "0.796",
                                       "stealthchop_threshold": "999999"})
        ex.put_back(ml, item)
        f = ml.driver.fields.v
        self.assertEqual((f["tpwmthrs"], f["en_spreadcycle"], f["tbl"]), (0xfffff, 0, 2))
        self.assertAlmostEqual(ml.driver.run_current, 0.857, places=3)

    def test_use_twice_then_put_back_returns_to_the_start(self):
        ml = self.ml
        start = dict(ml.driver.fields.v)
        ex.apply(ml, Gcmd(mode="stealthchop", current=0.796, queue=1))
        self.assertEqual(self.mode(), ("stealth", 0.796, 25))
        ex.apply(ml, Gcmd(hstrt=2, hend=3, queue=1))
        # the first row went back completely before the second was applied:
        # the driver holds the start plus the second row, as it was measured
        self.assertEqual(self.mode(), ("spread", 0.857, 27))
        self.assertEqual((ml.driver.fields.v["hstrt"], ml.driver.fields.v["hend"]), (2, 3))
        self.assertTrue(any(m.startswith("put back first: extruder driver: StealthChop")
                            for m in ml.said))
        items = cfgsave.pending_load(self.dir)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["values"], {"hstrt": 2, "hend": 3})
        self.assertEqual(items[0]["want"], {"tmc2209 extruder": {"driver_hstrt": 2,
                                                                "driver_hend": 3}})
        ex.put_back(ml, items[0])
        self.assertEqual(ml.driver.fields.v, start)
        self.assertAlmostEqual(ml.driver.run_current, 0.857, places=3)

    def test_put_back_restores_everything_even_what_the_last_row_did_not_name(self):
        ml = self.ml
        start = dict(ml.driver.fields.v)
        ex.apply(ml, Gcmd(hstrt=2, queue=1))
        item = cfgsave.pending_load(self.dir)[0]
        # something else moved the driver meanwhile
        ml.run_script_from_command("SET_TMC_FIELD STEPPER=extruder FIELD=tpwmthrs VALUE=0")
        ml.run_script_from_command("SET_TMC_CURRENT STEPPER=extruder CURRENT=0.600")
        ex.put_back(ml, item)
        self.assertEqual(ml.driver.fields.v, start)

    def test_put_back_that_is_not_confirmed_is_an_error(self):
        ml = self.ml
        ex.apply(ml, Gcmd(mode="stealthchop", current=0.796, queue=1))
        item = cfgsave.pending_load(self.dir)[0]
        real = ml.run_script_from_command
        ml.run_script_from_command = lambda s: None if (
            "CURRENT" in s or "FIELD=irun" in s or "FIELD=ihold" in s) else real(s)
        with self.assertRaises(ValueError) as c:
            ex.put_back(ml, item)
        self.assertIn("not back to what it was", str(c.exception))
        self.assertIn("run current", str(c.exception))
        self.assertIn("irun is 25, was 27", str(c.exception))

    def test_a_current_command_that_does_nothing_is_made_good_field_by_field(self):
        # SET_TMC_CURRENT that leaves the driver as it is (Kalico does that
        # when the same request is repeated): the fields are written instead
        ml = self.ml
        start = dict(ml.driver.fields.v)
        ex.apply(ml, Gcmd(current=0.796, queue=1))
        item = cfgsave.pending_load(self.dir)[0]
        real = ml.run_script_from_command
        ml.run_script_from_command = lambda s: ml.script.append(s) if (
            "SET_TMC_CURRENT" in s) else real(s)
        ex.put_back(ml, item)
        self.assertEqual(ml.driver.fields.v, start)
        self.assertTrue([s for s in ml.script if "FIELD=irun VALUE=27" in s])

    def test_trying_another_row_takes_the_waiting_one_off_the_list(self):
        ml = self.ml
        ex.apply(ml, Gcmd(mode="stealthchop", current=0.796, queue=1))
        ex.apply(ml, Gcmd(hend=3))                  # until restart only
        self.assertEqual(self.mode(), ("spread", 0.857, 27))
        self.assertEqual(ml.driver.fields.v["hend"], 3)
        self.assertEqual(cfgsave.pending_load(self.dir), [])
        self.assertTrue(any("taken off the waiting list" in m for m in ml.said))

    def test_what_is_refused(self):
        ml = self.ml
        for kv, word in (({}, "at least one"), ({"toff": 0}, "toff must be"),
                         ({"mode": "quiet"}, "MODE takes"),
                         ({"hstrt": 2, "autotune_off": 1}, "AUTOTUNE_OFF=1 needs"),
                         # what the tune itself leaves out
                         ({"toff": 1, "tbl": 0}, "toff 1 needs tbl 2 or more"),
                         # the run current: what the driver would HOLD for it
                         # is within ten per cent of what it holds for the
                         # run_current of printer.cfg, and no further
                         ({"current": 0.95}, "the driver would hold 0.949 A, which is "
                                             "10.7 % above the 0.857 A it holds for the "
                                             "run_current of printer.cfg (0.85 A)"),
                         ({"current": 0.935}, "this test stays within 10 %"),
                         ({"current": 0.01}, "this test stays within 10 %"),
                         ({"current": 0.6}, "this test stays within 10 % (0.771 to "
                                            "0.943 A held)"),
                         ({"current": 0.77}, "10.7 % below"),
                         ({"current": 0.76}, "this test stays within 10 %"),
                         # not a number: said, not sent (in a driver command it
                         # would shut Klipper down)
                         ({"current": float("nan")}, "CURRENT takes a run current"),
                         ({"current": "nan"}, "CURRENT takes a run current"),
                         ({"current": float("inf")}, "out of range"),
                         ({"current": "-inf"}, "out of range"),
                         ({"current": 0.}, "out of range"),
                         ({"current": -0.8}, "out of range")):
            with self.assertRaises(Gcmd.Error) as c:
                ex.apply(ml, Gcmd(**kv))
            self.assertIn(word, str(c.exception))
            self.assertEqual(ml.script, [], kv)
        self.assertEqual(ml.shutdowns, [])
        self.assertEqual(cfgsave.pending_load(self.dir), [])
        ex.apply(ml, Gcmd(current=0.796))           # the step down the tune tries
        ml.script = []
        ml.clash = ["run_current (line 4 of nitehawk-36.cfg; add INCLUDES=1 ...)"]
        with self.assertRaises(Gcmd.Error) as c:
            ex.apply(ml, Gcmd(current=0.796, save=1))
        self.assertIn("nitehawk-36.cfg", str(c.exception))
        self.assertEqual(ml.script, [])

    def test_a_higher_current_is_held_against_klippers_limit_and_the_motors_rating(self):
        # an unknown motor: the step up is set, with both cautions said
        ml = self.ml
        ex.apply(ml, Gcmd(current=0.918))
        self.assertAlmostEqual(ml.driver.run_current, 0.918, places=3)
        self.assertIn(ex.CAUTION_CURRENT_UP, ml.said)
        self.assertIn(ex.CAUTION_MOTOR_UNKNOWN, ml.said)
        self.assertFalse([x for x in ml.script if "HOLDCURRENT" in x])
        # a motor rated below the step: refused before anything is sent
        ml = ML(self.dir)
        ml.objects["motioncal_driver extruder"] = Motor("custom", 0.9)
        with self.assertRaises(Gcmd.Error) as c:
            ex.apply(ml, Gcmd(current=0.918))
        self.assertIn("above the rated current of the motor", str(c.exception))
        self.assertEqual(ml.script, [])
        # Klipper's own limit for the driver
        ml = ML(self.dir)
        ml.driver.max_current = 0.9
        with self.assertRaises(Gcmd.Error) as c:
            ex.apply(ml, Gcmd(current=0.918))
        self.assertIn("more than Klipper sets on this driver (0.900 A)", str(c.exception))
        self.assertEqual(ml.script, [])
        # the motor from the list at 0.85 A: 0.918 A is within its 1.0 A
        ml = ML(self.dir)
        ml.objects["motioncal_driver extruder"] = Motor("ldo-36sth20-1004ahg(xh)")
        ex.apply(ml, Gcmd(current=0.918, queue=1))
        self.assertNotIn(ex.CAUTION_MOTOR_UNKNOWN, ml.said)
        self.assertEqual(cfgsave.pending_load(self.dir)[0]["want"],
                         {"tmc2209 extruder": {"run_current": 0.918}})
        # a request below the rating whose driver step lands above it: worked
        # out and refused BEFORE anything is written (0.905 A asked, the
        # driver would hold 0.918 A, the motor is rated 0.91 A)
        ml = ML(self.dir)
        ml.objects["motioncal_driver extruder"] = Motor("custom", 0.91)
        start = (dict(ml.driver.fields.v), ml.driver.run_current)
        with self.assertRaises(Gcmd.Error) as c:
            ex.apply(ml, Gcmd(current=0.905))
        self.assertIn("for CURRENT 0.905 A the driver would hold 0.918 A, above the "
                      "rated current of the motor typed in on the Drivers tab (0.91 A)",
                      str(c.exception))
        self.assertIn("nothing changed", str(c.exception))
        self.assertEqual(ml.script, [])
        self.assertEqual((dict(ml.driver.fields.v), ml.driver.run_current), start)

    def test_a_step_up_is_only_set_on_a_driver_whose_limit_is_known(self):
        for sec in ("tmc5160 extruder", "tmc2240 extruder", "tmc2130 extruder"):
            ml = ML(self.dir, section=sec)
            with self.assertRaises(Gcmd.Error) as c:
                ex.apply(ml, Gcmd(current=0.918))
            self.assertIn("only tried on TMC2208 and TMC2209", str(c.exception))
            self.assertEqual(ml.script, [], sec)
            ex.apply(ml, Gcmd(current=0.796))       # down is fine
            self.assertAlmostEqual(ml.driver.run_current, 0.796, places=3)

    def test_a_request_the_firmware_would_shut_down_on_is_never_sent(self):
        # Kalico's TMC5160 / TMC2240 helper shuts Klipper down from inside
        # its arithmetic; the request is worked out on a copy first
        ml = self.ml
        ml.settings["tmc2209 extruder"]["run_current"] = 0.85
        ml.driver.be_kalico(0.85, floors=True, shut_above=0.88)
        with self.assertRaises(Gcmd.Error) as c:
            ex.apply(ml, Gcmd(current=0.90))
        self.assertIn("the firmware would refuse this current", str(c.exception))
        self.assertIn("nothing changed", str(c.exception))
        self.assertEqual(ml.script, [])
        self.assertEqual(ml.shutdowns, [])

    def test_a_saved_step_up_is_remembered_and_not_built_on(self):
        ml = self.ml
        sec = "tmc2209 extruder"
        ex.apply(ml, Gcmd(current=0.918, queue=1))
        ex.commit(ml, cfgsave.pending_load(self.dir)[0])
        self.assertEqual(ml.cfg[sec]["run_current"], "0.918")
        # until printer.cfg really holds it, nothing is different
        self.assertIsNone(ex._origin(ml, sec, 0.85))
        # after the restart: printer.cfg says 0.918 and the driver holds it
        cfgsave.pending_store(self.dir, [])
        ml.settings[sec]["run_current"] = 0.918
        cp = ex.current_plan(ml, sec, ml.driver)
        self.assertIsNotNone(cp["lo"])
        self.assertIsNone(cp["hi"])
        self.assertTrue(any("was already raised by MotionCal (from 0.85 A)" in w
                            for w in cp["left_out"]), cp["left_out"])
        with self.assertRaises(Gcmd.Error) as c:
            ex.apply(ml, Gcmd(current=0.98))
        self.assertIn("was already raised by MotionCal", str(c.exception))
        # a value typed into printer.cfg by hand is a new starting point
        ml.settings[sec]["run_current"] = 0.70
        ml.driver.run_current = 0.70
        self.assertIsNone(ex._origin(ml, sec, 0.70))
        self.assertIsNotNone(ex.current_plan(ml, sec, ml.driver)["hi"])

    def test_cautions_go_by_printer_cfg_not_by_what_was_in_the_driver(self):
        ml = self.ml
        ex.apply(ml, Gcmd(current=0.918))
        self.assertIn(ex.CAUTION_CURRENT_UP, ml.said)
        ml.said[:] = []
        ex.apply(ml, Gcmd(current=0.85))          # the run_current of printer.cfg
        self.assertAlmostEqual(ml.driver.run_current, 0.857, places=3)
        for w in (ex.CAUTION_CURRENT, ex.CAUTION_CURRENT_UP, ex.CAUTION_MOTOR_UNKNOWN):
            self.assertNotIn(w, ml.said)
        # one step down still carries its caution
        ml.said[:] = []
        ex.apply(ml, Gcmd(current=0.796))
        self.assertIn(ex.CAUTION_CURRENT, ml.said)
        # from there one step UP that is still below printer.cfg: the caution
        # of a lower current, not of a higher one
        ml.said[:] = []
        ex.apply(ml, Gcmd(current=0.826))
        self.assertAlmostEqual(ml.driver.run_current, 0.826, places=3)
        self.assertIn(ex.CAUTION_CURRENT, ml.said)
        self.assertNotIn(ex.CAUTION_CURRENT_UP, ml.said)
        # and from below straight to above printer.cfg: the heat caution
        ml.said[:] = []
        ex.apply(ml, Gcmd(current=0.887))
        self.assertIn(ex.CAUTION_CURRENT_UP, ml.said)
        self.assertNotIn(ex.CAUTION_CURRENT, ml.said)

    def test_stealthchop_below_the_drivers_irun_minimum_is_undone(self):
        ml = self.ml
        # a current that gives IRUN 7 (one step is more than 10 % here, so a
        # lower current is refused anyway; the mode alone is what is undone)
        ml.settings["tmc2209 extruder"]["run_current"] = 0.245
        ml.run_script_from_command("SET_TMC_CURRENT STEPPER=extruder CURRENT=0.245")
        ml.script = []
        start = dict(ml.driver.fields.v)
        self.assertEqual(start["irun"], 7)
        with self.assertRaises(Gcmd.Error) as c:
            ex.apply(ml, Gcmd(mode="stealthchop", current=0.214))
        self.assertIn("this test stays within 10 %", str(c.exception))
        self.assertEqual(ml.script, [])
        with self.assertRaises(Gcmd.Error) as c:
            ex.apply(ml, Gcmd(mode="stealthchop"))
        self.assertIn("StealthChop needs IRUN 8 or more", str(c.exception))
        self.assertIn("set back to what it was", str(c.exception))
        self.assertEqual(ml.driver.fields.v, start)
        self.assertEqual(cfgsave.load(self.dir)["state"], cfgsave.FAILED)

    def test_autotune_blocks_a_save_until_it_is_switched_off(self):
        ml = ML(self.dir, autotune=True)
        with self.assertRaises(Gcmd.Error) as c:
            ex.apply(ml, Gcmd(hstrt=2, queue=1))
        self.assertIn("autotune_tmc extruder", str(c.exception))
        ex.apply(ml, Gcmd(hstrt=2))             # until restart is fine
        self.assertEqual(ml.driver.fields.v["hstrt"], 2)

    def autotuned(self, **fields):
        """A printer whose autotune put the extruder in StealthChop and set
        CoolStep, with nothing about either in printer.cfg."""
        ml = ML(self.dir, autotune=True, tcoolthrs=120, **fields)
        path = os.path.join(self.dir, "printer.cfg")
        with open(path, "w") as f:
            f.write("[extruder]\nstep_pin: PA1\n\n[autotune_tmc extruder]\n"
                    "motor: ldo-36sth20-1004ahg\n\n[tmc2209 extruder]\nuart_pin: PA2\n")
        ml.files = [path]
        return ml

    def test_switching_autotune_off_keeps_the_mode_and_lists_what_is_not_kept(self):
        ml = self.autotuned(tpwmthrs=0, hstrt=1)
        t = ex.info(ml)["tune"]
        self.assertEqual(t["autotune_mode"]["value"], ex.STEALTH_ALWAYS)
        self.assertIn("StealthChop at every speed", t["autotune_mode"]["text"])
        th = t["autotune_thresholds"]
        self.assertEqual([x["field"] for x in th], ["tcoolthrs"])
        self.assertEqual(th[0]["live"], 120)
        ex.apply(ml, Gcmd(hend=3, queue=1, autotune_off=1))
        item = cfgsave.pending_load(self.dir)[0]
        self.assertEqual(item["want"]["tmc2209 extruder"]["stealthchop_threshold"],
                         ex.STEALTH_ALWAYS)
        sec, want, backup = ex.commit(ml, item)
        self.assertTrue(backup)
        # what was asked, what autotune had set in driver_* fields, and the mode
        self.assertEqual(want, {"driver_hend": 3, "driver_hstrt": 1,
                                "stealthchop_threshold": ex.STEALTH_ALWAYS})
        text = open(ml.files[0]).read()
        self.assertNotIn("\n[autotune_tmc extruder]", text)
        self.assertIn("[tmc2209 extruder]", text)

    def test_autotune_off_with_a_speed_threshold_saves_that_speed(self):
        ml = self.autotuned(tpwmthrs=220)
        keep = ex.mode_keep(ml, ml.driver, "tmc2209 extruder")
        # Klipper's own arithmetic, forwards: the saved speed gives TPWMTHRS 220
        k = 12e6 * SD / (1 << 4)
        self.assertEqual(int(k / keep["value"] + .5), 220)
        self.assertIn("StealthChop below", keep["text"])
        # a mode the row asks for wins over the one kept
        _, want, _ = ex.commit(ml, {"values": {"mode": "spread"}, "autotune_off": True})
        self.assertEqual(want["stealthchop_threshold"], 0)

    def test_nothing_is_added_when_the_config_already_gives_the_mode(self):
        ml = self.autotuned()                   # gate open, threshold at maximum
        ml.settings["tmc2209 extruder"]["stealthchop_threshold"] = 0
        self.assertIsNone(ex.mode_keep(ml, ml.driver, "tmc2209 extruder"))
        _, want, _ = ex.commit(ml, {"values": {"hend": 3}, "autotune_off": True})
        self.assertNotIn("stealthchop_threshold", want)

    def test_toff_without_an_enable_pin_can_only_be_saved(self):
        ml = self.ml
        ml.pin = False
        with self.assertRaises(Gcmd.Error) as c:
            ex.apply(ml, Gcmd(toff=4))
        self.assertIn("no enable pin", str(c.exception))
        ex.apply(ml, Gcmd(toff=4, queue=1))
        self.assertEqual(ml.driver.fields.v["toff"], 3)     # not written live
        self.assertEqual(cfgsave.pending_load(self.dir)[0]["want"],
                         {"tmc2209 extruder": {"driver_toff": 4}})

    def test_a_driver_that_does_not_take_the_setting_is_a_failure(self):
        ml = self.ml
        real = ml.run_script_from_command
        ml.run_script_from_command = lambda s: None if "hstrt" in s else real(s)
        with self.assertRaises(Gcmd.Error) as c:
            ex.apply(ml, Gcmd(hstrt=2, queue=1))
        self.assertIn("did not take", str(c.exception))
        self.assertEqual(cfgsave.load(self.dir)["state"], cfgsave.FAILED)
        self.assertEqual(cfgsave.pending_load(self.dir), [])

    def test_no_other_error_leaves_the_command(self):
        ml = self.ml
        ml._toolhead = lambda: (_ for _ in ()).throw(KeyError("toolhead"))
        with self.assertRaises(Gcmd.Error):
            ex.apply(ml, Gcmd(hstrt=2))


class NoLabelLeft(unittest.TestCase):
    """0.40.3: "not run on a real printer" is gone, in every wording, from
    the python texts outside motioncal/exp_homing.py and motioncal/phase/
    (those two are checked by their own tests)."""
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def sources(self):
        for top in ("motioncal", "klippy_extras"):
            for d, _, names in os.walk(os.path.join(self.ROOT, top)):
                rel = os.path.relpath(d, self.ROOT).replace(os.sep, "/")
                if rel == "motioncal/phase" or rel.startswith("motioncal/phase/"):
                    continue
                for n in sorted(names):
                    if n.endswith(".py") and (rel, n) != ("motioncal", "exp_homing.py"):
                        yield rel + "/" + n, os.path.join(d, n)

    def test_no_python_text_says_it(self):
        import re
        # a text split over source lines ("... on a " newline "real printer")
        # is put together first
        join = re.compile(r'"\s*\n\s*"')
        bad = re.compile(r"not\s+(yet\s+|been\s+)*run\s+on\s+(a\s+)?real\s+printer|"
                         r"has\s+not\s+run\s+on|not\s+yet\s+with\s+sgt|"
                         r"no\s+printer\s+has", re.I)
        seen, hits = 0, []
        for rel, path in self.sources():
            with open(path, encoding="utf-8") as f:
                text = join.sub("", f.read())
            seen += 1
            hits += ["%s: %s" % (rel, m.group(0)) for m in bad.finditer(text)]
        self.assertGreater(seen, 20)
        self.assertEqual(hits, [])

    def test_the_command_help_of_the_extruder_tests(self):
        with open(os.path.join(self.ROOT, "klippy_extras", "motioncal.py"),
                  encoding="utf-8") as f:
            src = f.read()
        for name, begins in (("help_MOTIONCAL_TEST_EXTRUDER",
                              '"Experimental: turn the extruder motor "'),
                             ("help_MOTIONCAL_TUNE_EXTRUDER",
                              '"Experimental: compare extruder driver "')):
            at = src.index(name + " = (")
            self.assertIn(begins, src[at:at + 120], name)
        # the advice in them stays
        at = src.index("help_MOTIONCAL_TEST_EXTRUDER = (")
        self.assertIn("WITHOUT FILAMENT", src[at:at + 400])
        self.assertIn("NO_FILAMENT=1 CONFIRM=1", src[at:at + 400])

    def test_the_labels_that_stay_as_keys_are_empty(self):
        from motioncal import driver_report, drivercalc, exp_stealth
        self.assertEqual((ex.LABEL, exp_stealth.LABEL, drivercalc.UNTESTED,
                          driver_report.EXTRUDER_UNTESTED), ("", "", "", ""))


class Info(unittest.TestCase):
    def test_what_the_dashboard_is_told(self):
        d = tempfile.mkdtemp(prefix="mcext")
        self.addCleanup(shutil.rmtree, d, True)
        ml = ML(d)
        ml.sensors["filament_switch_sensor toolhead"] = Sensor(True)
        i = ex.info(ml)
        self.assertTrue(i["ok"] and i["tune"]["ok"])
        self.assertEqual(i["label"], "")           # 0.40.3: key stays, always empty
        self.assertNotIn("real printer", json.dumps(runs.clean(i)))
        self.assertAlmostEqual(i["geo"]["rev_mm"], 4.69, places=5)
        self.assertEqual(i["plan"]["points"], ex.FLOW_POINTS)
        self.assertTrue(i["refuse"] and "reports filament" in i["refuse"][0])
        self.assertEqual(i["tune"]["state"]["mode"], "spread")
        self.assertEqual(i["tune"]["flows"], list(ex.TUNE_FLOWS))
        self.assertLessEqual(i["tune"]["seconds"], 600.)
        # the two opt-in stages are off by default, and the dialog is told
        # the two currents in amperes (or why one is left out)
        t = i["tune"]
        self.assertEqual(t["stages_default"], ["chopper", "toff", "interpolate"])
        self.assertEqual((t["currents"]["lo"], t["currents"]["hi"]), (0.796, 0.918))
        self.assertEqual((t["currents"]["lo_pct"], t["currents"]["hi_pct"]), (-7.1, 7.1))
        self.assertAlmostEqual(t["currents"]["ref_held"], 0.857, places=3)
        json.dumps(i)
        self.assertIsNone(t["currents"]["motor_max"])
        self.assertEqual(t["currents"]["driver_max"], 2.0)
        self.assertEqual(t["stage_sets"]["mode"]["normal"], [2, ex.CLOSING_ROUNDS])
        self.assertEqual(t["stage_sets"]["current"]["normal"], [3, ex.CLOSING_ROUNDS])
        self.assertEqual(t["stage_sets"]["chopper"]["quick"], [5, ex.CLOSING_ROUNDS])
        self.assertEqual(t["stage_sets"]["toff"]["quick"], [0, 0])
        self.assertEqual(t["base_sets"], [2, ex.CLOSING_ROUNDS])
        self.assertEqual(len(t["set_seconds"]), 3)
        ml3 = ML(d)
        ml3.objects["motioncal_driver extruder"] = Motor("custom", 0.87)
        c3 = ex.info(ml3)["tune"]["currents"]
        self.assertIsNone(c3["hi"])
        self.assertIn("above the rated current of the motor", c3["left_out"][0])
        # the longer, more sensitive variants come with their time
        self.assertGreater(i["plan"]["seconds_long"], 2.5 * i["plan"]["seconds"])
        self.assertGreater(i["tune"]["seconds_long"], 1.5 * i["tune"]["seconds"])
        self.assertTrue(i["tune"]["stands_in_stealth"])
        self.assertEqual(i["defaults"]["hold_max"], ex.HOLD_MAX)
        self.assertAlmostEqual(i["spacing"][0]["mm"], 2.77, delta=0.01)
        json.dumps(runs.clean(i))
        ml2 = ML(d, section="tmc2660 extruder")
        i2 = ex.info(ml2)
        self.assertTrue(i2["ok"])
        self.assertFalse(i2["tune"]["ok"])
        self.assertIn("TMC2660", i2["tune"]["why"])


if __name__ == "__main__":
    unittest.main()
