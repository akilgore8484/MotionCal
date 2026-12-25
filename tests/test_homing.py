"""Sensorless homing tuning (0.40.0): the search against a simulated axis,
the reading of printer configurations, and the Klipper-facing part against a
stand-in toolhead with a wall at the end of travel. From 0.40.3 also the four
runs made on real printers (test/web/fixtures/homing_0402_*.json): their
trials are analysed and replayed through the search (class RealRuns).

This file may be distributed under the terms of the GNU GPLv3 license."""
import collections
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from motioncal import cfgsave, webapi                 # noqa: E402
from motioncal import exp_homing as hm                # noqa: E402

P = 0.8


def search(spec, false_above, touch_from, none_below, **kw):
    sc = hm.scale_of(spec)
    repeats = kw.pop("repeats", 3)
    period = kw.setdefault("period", P)
    margin = kw.setdefault("margin", 3.2)
    ax = hm.SimAxis(sc, false_above, touch_from, none_below, **kw)
    out = hm.Session(sc, period, margin, ax.trial, repeats).run()
    return sc, ax, out


class ScaleAndTolerances(unittest.TestCase):
    def test_both_register_directions(self):
        up = hm.scale_of(hm.SGTHRS)             # 255 = most sensitive
        self.assertEqual((up.value(0), up.value(up.n)), (0, 255))
        self.assertEqual(up.index(200), 200)
        down = hm.scale_of(hm.SGT)              # -64 = most sensitive
        self.assertEqual((down.value(0), down.value(down.n)), (63, -64))
        self.assertEqual(down.n, 127)
        for v in (-64, -3, 0, 63):
            self.assertEqual(down.value(down.index(v)), v)
        sg4 = hm.scale_of(hm.SG4)               # 0 would switch the 2240 to SGT
        self.assertEqual(sg4.value(0), 1)

    def test_tolerances_follow_the_electrical_period(self):
        early, late = hm.tolerances(0.8)
        self.assertAlmostEqual(late, 0.4)       # half a period: one click
        self.assertAlmostEqual(early, 1.2)
        early, late = hm.tolerances(0.4)        # 0.9 degree motor
        self.assertAlmostEqual(late, 0.2)
        self.assertAlmostEqual(early, 1.0)      # never under a millimetre


class Search(unittest.TestCase):
    def test_known_window_tmc2209(self):
        for seed in range(4):
            sc, ax, r = search(hm.SGTHRS, 120, 70, 55, seed=seed)
            self.assertEqual(r["status"], "ok")
            self.assertEqual((r["upper"], r["lower"]), (120, 70))
            self.assertEqual(r["width"], 50)
            self.assertEqual(r["recommended"], 70 + round(50 / 3.0))
            self.assertLess(len(r["trials"]), 60)

    def test_known_window_sgt_counts_the_other_way(self):
        # steps 62..70 of 127 work: SGT -7 (most sensitive) .. 1
        sc, ax, r = search(hm.SGT, 70, 62, 58)
        self.assertEqual(r["status"], "ok")
        self.assertEqual((r["upper"], r["lower"]), (sc.value(70), sc.value(62)))
        self.assertEqual((r["upper"], r["lower"]), (-7, 1))
        self.assertLess(r["upper"], r["recommended"])
        self.assertLessEqual(r["recommended"], r["lower"])
        self.assertEqual(r["recommended"], sc.value(62 + round(8 / 3.0)))

    def test_most_trials_reach_the_end_and_pushes_are_few(self):
        sc, ax, r = search(hm.SGTHRS, 120, 70, 55)
        c = r["counts"]
        # most trials end at the end of travel, as a sensorless home does
        self.assertGreater(c["wall"] + c["end"] + c["late"] + c["none"],
                           len(r["trials"]) / 2.0)
        self.assertGreater(c["wall"] + c["end"], 2 * c["early"])
        # values that never trigger or click are met only around the lower edge
        self.assertLessEqual(c["none"] + c["late"], 8)
        self.assertGreater(c["early"], c["none"] + c["late"])
        self.assertEqual(sum(c.values()), len(r["trials"]))
        self.assertEqual(ax.moves, len(r["trials"]))

    def test_every_stretch_of_the_scale(self):
        for false_above, touch_from, none_below in ((250, 240, 236), (30, 6, 2),
                                                    (128, 127, 120), (200, 20, 10)):
            sc, ax, r = search(hm.SGTHRS, false_above, touch_from, none_below)
            self.assertEqual((r["upper"], r["lower"]), (false_above, touch_from),
                             (false_above, touch_from, r["upper"], r["lower"]))

    def test_narrow_window_is_named(self):
        sc, ax, r = search(hm.SGTHRS, 90, 87, 84)
        self.assertEqual(r["status"], "narrow")
        self.assertEqual(r["width"], 3)
        word, text = hm.grade(r)
        self.assertEqual(word, "narrow")
        self.assertIn("unstable", text)

    def test_empty_window_stops_at_once(self):
        # below the false triggers nothing ever triggers
        sc, ax, r = search(hm.SGTHRS, 60, 80, 75)
        self.assertEqual(r["status"], "empty")
        self.assertIsNone(r["recommended"])
        self.assertEqual(hm.grade(r)[0], "none")
        # found without wandering through the dead part of the scale
        self.assertLessEqual(r["counts"]["none"], 3)

    def test_noisy_edges(self):
        for seed in range(6):
            sc, ax, r = search(hm.SGTHRS, 120, 70, 55, jitter=1.0, seed=seed)
            self.assertIn(r["status"], ("ok",), seed)
            self.assertLessEqual(abs(r["upper"] - 120), 4, (seed, r["upper"]))
            self.assertLessEqual(abs(r["lower"] - 70), 4, (seed, r["lower"]))
            self.assertTrue(72 <= r["recommended"] <= 116, r["recommended"])

    def test_a_value_that_clicks_once_does_not_survive_the_repeats(self):
        # below `touch_from` every step adds 0.35 period: one step down is
        # 0.55 period past contact, which is one click
        sc, ax, r = search(hm.SGTHRS, 120, 70, 40, per_step=0.35)
        self.assertEqual(r["lower"], 70)
        # with a single repeat the search has less to go on, but stays close
        sc, ax, r1 = search(hm.SGTHRS, 120, 70, 40, per_step=0.35, repeats=1)
        self.assertLessEqual(abs(r1["lower"] - 70), 2)

    def test_wiring_faults_are_named(self):
        sc = hm.scale_of(hm.SGTHRS)
        dead = hm.SimAxis(sc, 300, 290, 280)            # never triggers
        with self.assertRaises(hm.HomingError) as e:
            hm.Session(sc, P, 3.2, dead.trial, name="SGTHRS").run()
        self.assertIn("did not stop even at the most sensitive value (SGTHRS 255)",
                      str(e.exception))
        self.assertEqual(dead.moves, 1)                 # one push, then stop
        stuck = hm.SimAxis(sc, -1, -5, -9)              # triggers at once, always
        with self.assertRaises(hm.HomingError) as e:
            hm.Session(sc, P, 3.2, stuck.trial).run()
        self.assertIn("stops at once at every value", str(e.exception))
        self.assertEqual(stuck.pushes, 0)

    def test_window_reaching_the_top_of_the_scale(self):
        sc, ax, r = search(hm.SGTHRS, 400, 200, 190)
        self.assertEqual(r["upper"], 255)
        self.assertEqual(r["lower"], 200)
        self.assertTrue(any("most sensitive value reached the end" in n
                            for n in r["notes"]))

    def test_a_runaway_search_gives_up(self):
        sc = hm.scale_of(hm.SGTHRS)
        ax = hm.SimAxis(sc, 120, 70, 55)
        with self.assertRaises(hm.HomingError):
            hm.Session(sc, P, 3.2, ax.trial, max_trials=10).run()

    def test_trial_log_holds_what_the_report_needs(self):
        seen = []
        sc = hm.scale_of(hm.SGT)
        ax = hm.SimAxis(sc, 70, 62, 58)
        r = hm.Session(sc, P, 3.2, ax.trial, log=seen.append).run()
        self.assertEqual(seen, r["trials"])
        t = r["trials"][0]
        self.assertEqual(set(t), {"n", "value", "kind", "delta_mm", "why",
                                  "rel_mm", "reference"})
        self.assertEqual(t["value"], -64)               # starts most sensitive
        self.assertTrue(any(x["reference"] for x in r["trials"]))


# ------------------------------------------------------------------ configs
def info(kin="corexy", steps=200, rd=40.0):
    st = {"rotation_distance": rd, "full_steps_per_rotation": steps,
          "microsteps": 32, "gear_ratio": 1.0,
          "electrical_period_mm": 4.0 * rd / steps}
    return {"kinematics": kin, "steppers": {"stepper_x": dict(st), "stepper_y": dict(st)},
            "axes": {"x": {"min": 0.0, "max": 120.0}, "y": {"min": 0.0, "max": 120.0},
                     "z": {"min": -1.5, "max": 120.0}},
            "limits": {"max_velocity": 400.0, "max_accel": 10000.0}}


def voron02():
    """Both axes sensorless on TMC2209, TMC autotune on both (Voron 0.2)."""
    s = {}
    for a in "xy":
        s["stepper_" + a] = {"endstop_pin": "tmc2209_stepper_%s:virtual_endstop" % a,
                             "rotation_distance": 40.0, "homing_speed": 40.0,
                             "homing_retract_dist": 0.0, "position_endstop": 120.0,
                             "position_min": 0.0, "position_max": 120.0}
        s["tmc2209 stepper_" + a] = {"run_current": 0.7, "hold_current": 2.0,
                                     "driver_sgthrs": 90, "diag_pin": "^PA1"}
        s["autotune_tmc stepper_" + a] = {"motor": "some-motor"}
    s["homing_override"] = {"gcode": "..."}
    return s


def voron24():
    """X sensorless on TMC5160, Y on a switch (Voron 2.4)."""
    return {
        "stepper_x": {"endstop_pin": "tmc5160_stepper_x:virtual_endstop",
                      "rotation_distance": 40.0, "homing_speed": 20.0,
                      "homing_retract_dist": 5.0, "position_endstop": 300.0,
                      "position_min": 0.0, "position_max": 300.0},
        "tmc5160 stepper_x": {"run_current": 0.9, "hold_current": 0.5,
                              "driver_sgt": 1, "diag1_pin": "^!PG6"},
        "stepper_y": {"endstop_pin": "^PG9", "rotation_distance": 40.0,
                      "homing_speed": 40.0, "homing_retract_dist": 5.0,
                      "position_endstop": 305.0, "position_max": 305.0},
        "tmc5160 stepper_y": {"run_current": 0.9},
    }


class Plans(unittest.TestCase):
    def test_voron_02_both_axes(self):
        for a in "xy":
            p = hm.axis_plan(voron02(), info(steps=400), a)
            self.assertTrue(p["tunable"], p)
            self.assertEqual((p["driver"], p["field"], p["option"]),
                             ("tmc2209", "sgthrs", "driver_sgthrs"))
            self.assertEqual((p["most_sensitive"], p["least_sensitive"]), (255, 0))
            self.assertEqual(p["section"], "tmc2209 stepper_" + a)
            self.assertEqual(p["configured"], 90)
            self.assertAlmostEqual(p["period_mm"], 0.4)
            self.assertTrue(p["autotune"])
            self.assertEqual(p["autotune_option"], "sg4_thrs")
            self.assertTrue(p["corexy"])

    def test_voron_24_x_sensorless_y_on_a_switch(self):
        x = hm.axis_plan(voron24(), info(), "x")
        self.assertTrue(x["tunable"])
        self.assertEqual((x["field"], x["most_sensitive"], x["least_sensitive"]),
                         ("sgt", -64, 63))
        self.assertFalse(x["autotune"])
        y = hm.axis_plan(voron24(), info(), "y")
        self.assertFalse(y["tunable"])
        self.assertTrue(y["switch"])
        self.assertIn("homes on a switch", y["reason"])
        self.assertIn("^PG9", y["reason"])

    def test_drivers_without_a_usable_stall_signal(self):
        for drv, word in (("tmc2208", "no StallGuard"), ("tmc2660", "TMC2660"),
                          ("tmc5262", "tmc5262")):
            s = {"stepper_x": {"endstop_pin": "%s_stepper_x:virtual_endstop" % drv}}
            p = hm.axis_plan(s, info(), "x")
            self.assertFalse(p["tunable"])
            self.assertIn(word, p["reason"])

    def test_tmc2240_uses_sg4_only_when_it_is_switched_on(self):
        s = {"stepper_x": {"endstop_pin": "^tmc2240_stepper_x:virtual_endstop",
                           "position_endstop": 0.0, "position_max": 300.0},
             "tmc2240 stepper_x": {"driver_sgt": 2, "driver_sg4_thrs": 0}}
        p = hm.axis_plan(s, info(), "x")
        self.assertEqual((p["field"], p["autotune_option"]), ("sgt", "sgt"))
        s["tmc2240 stepper_x"]["driver_sg4_thrs"] = 70
        p = hm.axis_plan(s, info(), "x")
        self.assertEqual((p["field"], p["lo"], p["hi"]), ("sg4_thrs", 1, 255))

    def test_other_axes_and_kinematics(self):
        self.assertIn("only X and Y", hm.axis_plan(voron02(), info(), "z")["reason"])
        p = hm.axis_plan(voron02(), info(kin="delta"), "x")
        self.assertFalse(p["tunable"])
        self.assertIn("delta", p["reason"])
        self.assertIn("no [stepper_x]", hm.axis_plan({}, info(), "x")["reason"])


class Findings(unittest.TestCase):
    def texts(self, plan, **kw):
        f = hm.findings(plan, **kw)
        return {lvl: " | ".join(x["text"] for x in f if x["level"] == lvl)
                for lvl in ("ok", "note", "warn")}, f

    def test_voron_02(self):
        p = hm.axis_plan(voron02(), info(steps=400), "x")
        t, f = self.texts(p)
        self.assertIn("homing_retract_dist is 0", t["ok"])
        self.assertNotIn("hold_current", t["warn"])     # 2.0 is Klipper's default
        self.assertIn("TMC autotune is set up for stepper_x", t["note"])
        self.assertIn("sg4_thrs in [autotune_tmc stepper_x]", t["note"])
        self.assertIn("[homing_override]", t["note"])
        self.assertIn("CoreXY", t["note"])
        self.assertTrue(all(x["source"] for x in f))

    def test_voron_24(self):
        p = hm.axis_plan(voron24(), info(), "x")
        t, f = self.texts(p)
        self.assertIn("homing_retract_dist is 5; it must be 0", t["warn"])
        self.assertIn("hold_current (0.50 A) is below run_current (0.90 A)", t["warn"])
        self.assertIn("near Klipper's starting point of 20 mm/s", t["ok"])
        self.assertEqual(hm.findings(hm.axis_plan(voron24(), info(), "y")), [])

    def test_speed_hints_and_the_stall_signal_cut_off(self):
        p = hm.axis_plan(voron02(), info(), "x")
        t, _ = self.texts(p, speed=5.0)
        self.assertIn("cannot sense a stall reliably", t["warn"])
        t, _ = self.texts(p, speed=90.0)
        self.assertIn("well above", t["note"])
        # TCOOLTHRS (here from autotune) keeps the stall output off below 30 mm/s
        t, _ = self.texts(p, speed=25.0, coolstep_speed=30.0)
        self.assertIn("stall signal switched off below about 30 mm/s", t["warn"])
        self.assertIn("set by TMC autotune", t["warn"])
        t, _ = self.texts(p, speed=45.0, coolstep_speed=30.0)
        self.assertNotIn("stall signal", t["warn"])


class Results(unittest.TestCase):
    def result(self, **over):
        sc, ax, r = search(hm.SGT, 70, 62, 58)
        h = dict(r, axis="x", field_name="SGT", lo=-64, hi=63, more=-1,
                 speed=20.0, original=1)
        h.update(over)
        return h

    def test_analysis_headline_and_bar(self):
        a = hm.analyze({"homing": {"x": self.result()}})["x"]
        # 9 values, the recommended one 3 counts from the less sensitive
        # edge: "moderate" from 0.40.3 on (it was "comfortable" before)
        self.assertEqual(a["grade"], "moderate")
        self.assertEqual(a["margins"], {"less": 3, "more": 5})
        self.assertEqual(a["headline"],
                         "X: SGT -2 recommended (works from 1 to -7, moderate)")
        self.assertIn("MotionCal's own choice", a["verdict"])
        self.assertIsNone(a["beside"])
        self.assertEqual(a["label"], "")
        b = a["bar"]
        self.assertEqual(b["n"], 127)
        self.assertEqual([s["kind"] for s in b["segments"]], ["none", "end", "early"])
        self.assertEqual([(s["from"], s["to"]) for s in b["segments"]],
                         [(0, 62), (62, 70), (70, 127)])
        self.assertEqual(b["recommended"], 65)
        self.assertEqual(b["original"], 62)
        self.assertEqual((b["least"], b["most"]), (63, -64))
        self.assertEqual(hm.summary_lines({"homing": {"x": a}}),
                         ["Sensorless homing " + a["headline"]])
        self.assertIsNone(hm.analyze({}))

    def test_empty_and_broken_off_runs_still_report(self):
        sc, ax, r = search(hm.SGTHRS, 60, 80, 75)
        h = dict(r, axis="y", field_name="SGTHRS", lo=0, hi=255, more=1, speed=40.0)
        a = hm.analyze({"homing": {"y": h}})["y"]
        self.assertEqual(a["headline"], "Y: no working value found at 40 mm/s")
        self.assertEqual([s["kind"] for s in a["bar"]["segments"]], ["none", "early"])
        h = {"axis": "x", "field_name": "SGT", "lo": -64, "hi": 63, "more": -1,
             "speed": 20.0, "trials": [], "error": "the axis did not stop"}
        a = hm.analyze({"homing": {"x": h}})["x"]
        self.assertEqual(a["headline"], "X: stopped: the axis did not stop")
        self.assertNotIn("bar", a)


# ------------------------------------------------------------------ Klipper stand-in
class Err(Exception):
    pass


class Gcmd:
    error = Err

    def __init__(self, line):
        self.line = line
        parts = line.split()
        self.cmd = parts[0]
        self.params = dict(p.split("=", 1) for p in parts[1:])
        self.said = []

    def get(self, k, default=Err):
        if k in self.params:
            return self.params[k]
        if default is Err:
            raise Err("missing " + k)
        return default

    def get_int(self, k, default=Err, minval=None, maxval=None):
        v = self.get(k, default)
        if v is None:
            return None
        v = int(v)
        if (minval is not None and v < minval) or (maxval is not None and v > maxval):
            raise Err("%s out of range" % k)
        return v

    def get_float(self, k, default=Err, minval=None, maxval=None, above=None,
                  below=None):
        v = self.get(k, default)
        if v is None:
            return None
        v = float(v)
        if (minval is not None and v < minval) or (maxval is not None and v > maxval) \
                or (above is not None and v <= above):
            raise Err("%s out of range" % k)
        return v

    def get_command_parameters(self): return self.params
    def get_commandline(self): return self.line
    def get_command(self): return self.cmd
    def respond_info(self, m): self.said.append(m)


class World:
    """One axis with a wall at its end. `lag` is how far the carriage trails
    the commanded position; a click adds one electrical period to it."""

    def __init__(self, wall, sign, scale, model, period):
        self.wall, self.sign, self.sc, self.period = wall, sign, scale, period
        self.false_above, self.touch_from, self.none_below = model
        self.lag = 0.13
        self.crashes = self.pushes = self.clicks = self.homing_moves = 0
        self.field = None
        self.model_at = None    # model from the other axis' position (0.42.0)

    def free(self, cmd):
        return cmd - self.sign * self.lag

    def phys(self, cmd):
        f = self.free(cmd)
        return self.wall if (f - self.wall) * self.sign > 0 else f

    def rebase(self, old, new):
        self.lag += self.sign * (new - old)

    def plain_move(self, new):
        if (self.free(new) - self.wall) * self.sign > 0.5:
            self.crashes += 1

    def homing(self, start, target, value):
        """-> commanded position where the move stops, triggered"""
        self.homing_moves += 1
        length = (target - start) * self.sign
        s = self.sc.index(value)
        gap = (self.wall - self.free(start)) * self.sign
        if s > self.false_above:
            t = min(0.3 * length, max(0.0, gap - 2.0))
            return start + self.sign * t, True
        over = None
        if s >= self.none_below:
            over = (0.2 + max(0, self.touch_from - s) * 0.35) * self.period
        self.pushes += 1
        if over is None or gap + over > length:
            push, hit = length - gap, False
        else:
            push, hit = over, True
        k = int(push / self.period + 0.5)
        self.clicks += k
        self.lag += k * self.period
        return start + self.sign * (gap + push), hit


class StockHomingMove:
    """Stand-in for klippy/extras/homing.py HomingMove (same arguments)."""
    made = []

    def __init__(self, printer, endstops, toolhead=None):
        self.printer, self.endstops, self.toolhead = printer, endstops, toolhead
        if toolhead.ml.break_make:
            raise Err("cannot build a homing move")
        toolhead.events.append(("hmove",))
        StockHomingMove.made.append(self)

    def homing_move(self, movepos, speed, probe_pos=False, triggered=True,
                    check_triggered=True):
        th = self.toolhead
        assert probe_pos and not check_triggered
        a = th.axis
        if th.ml.break_move is not None and th.world.homing_moves >= th.ml.break_move:
            raise Err("Communication timeout during homing")
        th.events.append(("homing_move", round(movepos[a], 3), speed, th.accel))
        th.path.append(("trial",) + tuple(th.pos[:2]))
        if th.world.model_at:
            w = th.world
            w.false_above, w.touch_from, w.none_below = w.model_at(th.pos[1 - a])
        stop, hit = th.world.homing(th.pos[a], movepos[a], th.ml.tmc.field_value())
        th.pos[a] = stop
        out = list(th.pos)
        return out


class KalicoHomingMove(StockHomingMove):
    def __init__(self, printer, endstops, toolhead, gcmd):
        StockHomingMove.__init__(self, printer, endstops, toolhead)
        self.gcmd = gcmd


HomingMove = StockHomingMove       # what exp_homing finds beside the homing object


class Homing:
    pass


class Fields:
    def __init__(self, vals): self.vals = dict(vals)
    def lookup_register(self, f, default=Err):
        return "REG" if f in self.vals else default
    def get_field(self, f): return self.vals[f]


class McuTmc:
    def get_tmc_frequency(self): return 12000000.


class Tmc:
    def __init__(self, vals, run=0.7):
        self.fields, self.mcu_tmc, self.run = Fields(vals), McuTmc(), run
        self.name = None
    def field_value(self): return self.fields.vals[self.name]
    def get_status(self, t=None): return {"run_current": self.run, "hold_current": 2.0}


class Stepper:
    def __init__(self, name, grad): self.name, self.grad = name, grad
    def get_name(self): return self.name
    def calc_position_from_coord(self, c): return sum(g * x for g, x in zip(self.grad, c))


HomingInfo = collections.namedtuple("HomingInfo", "speed position_endstop retract_dist positive_dir")


class Rail:
    def __init__(self, stepper, hi, rng): self.s, self.hi, self.rng = stepper, hi, rng
    def get_steppers(self): return [self.s]
    def get_homing_info(self): return self.hi
    def get_range(self): return self.rng
    log = None
    def get_endstops(self): return [(Endstop(self), self.s.name)]


class Endstop:
    def __init__(self, rail): self.rail = rail
    def query_endstop(self, t):
        if self.rail.log is not None:
            self.rail.log.append(("query", self.rail.s.name))
        return 0


class OldKin:
    """Kinematics without clear_homing_state."""
    th = None
    def __init__(self, rails, steppers): self.rails, self.steppers = rails, steppers
    def get_steppers(self): return self.steppers


class Kin(OldKin):
    def clear_homing_state(self, axes):     # a string of axes, as in Klipper
        self.th.homed = "".join(c for c in self.th.homed if c not in axes)
        self.th.events.append(("clear", axes))


class Toolhead:
    def __init__(self, ml, axis, world, kin, pos):
        self.ml, self.axis, self.world, self.kin = ml, axis, world, kin
        self.pos = list(pos) + [0.0]
        self.homed = "xyz"
        self.events = []
        self.path = []          # ("move" | "trial" | "g28 X", x, y): both axes
        self.accel = 10000.0
        self.others_moved = 0
        kin.th = self
        for r in kin.rails:
            r.log = self.events

    def get_position(self): return list(self.pos)
    def get_kinematics(self): return self.kin
    def get_last_move_time(self): return 1.0
    def wait_moves(self): pass
    def dwell(self, t): self.events.append(("dwell", t))
    def get_status(self, t=None): return {"homed_axes": self.homed}

    def set_position(self, newpos, homing_axes=""):
        self.world.rebase(self.pos[self.axis], newpos[self.axis])
        self.pos[:3] = list(newpos[:3])
        for c in homing_axes:
            if c not in self.homed:
                self.homed += c
        self.events.append(("set_position", round(newpos[self.axis], 3), homing_axes))

    def manual_move(self, xyz, speed):
        for i in range(3):
            if i != self.axis and abs(xyz[i] - self.pos[i]) > 1e-9:
                self.others_moved += 1
        self.world.plain_move(xyz[self.axis])
        self.pos[:3] = list(xyz)
        self.path.append(("move",) + tuple(self.pos[:2]))
        self.events.append(("move", round(xyz[self.axis], 3), speed, self.accel))


class Web:
    task = None
    moving = False
    def __init__(self): self.stages, self.stop_at = [], None
    def _moving(self): return self.moving
    def progress(self, f, stage=None): self.stages.append((f, stage))
    def note(self, m): pass


class Printer:
    def __init__(self, ml): self.ml = ml
    def lookup_object(self, name, default=Err):
        o = self.ml.objects.get(name, default)
        if o is Err:
            raise Err("no " + name)
        return o


class GcodeSide:
    def __init__(self, ml): self.ml, self.scripts = ml, []

    def run_script_from_command(self, script):
        ml = self.ml
        self.scripts.append(script)
        p = script.split()
        kv = dict(x.split("=", 1) for x in p[1:] if "=" in x)
        if p[0] == "SET_TMC_FIELD":
            if ml.refuse_field:
                raise Err("refused")
            ml.tmc.fields.vals[kv["FIELD"]] = int(kv["VALUE"])
        elif p[0] == "SET_TMC_CURRENT":
            if ml.refuse_current == kv["STEPPER"]:
                ml.refuse_current = None        # once
                raise Err("Unable to write tmc spi")
            ml.objects.get("%s %s" % (ml.driver, kv["STEPPER"]),
                           ml.tmc).run = float(kv["CURRENT"])
        elif p[0] == "G28":
            th = ml.th
            a = th.axis
            if ml.refuse_g28:
                raise Err("No trigger on x after full movement")
            th.events.append(("g28", p[1]))
            th.path.append(("g28 " + p[1],) + tuple(th.pos[:2]))
            if p[1].lower() != "xyz"[a]:        # the other axis: on its own endstop
                if p[1].lower() not in th.homed:
                    th.homed += p[1].lower()
                return
            end = ml.plan_end
            far = th.pos[a] + ml.world.sign * 1.5 * abs(ml.span)
            stop, hit = ml.world.homing(th.pos[a], far, ml.tmc.field_value())
            ml.rehomes.append((ml.tmc.field_value(), hit))
            th.pos[a] = stop
            th.set_position(th.pos[:a] + [end] + th.pos[a + 1:3])
        elif p[0] == "M84":
            ml.th.homed = ""
        elif p[0] == "SAVE_CONFIG":
            if ml.refuse_save:
                raise Err("option conflicts with included value")

    def create_gcode_command(self, command, commandline, params):
        g = Gcmd(commandline)
        g.params = dict(params)
        return g


class Configfile:
    def __init__(self): self.sets = []
    def set(self, sec, opt, val): self.sets.append((sec, opt, val))


class ML:
    """The parts of the MotionCal Klipper object that exp_homing uses."""

    def __init__(self, settings, inf, axis="x", model=(120, 70, 55), field="sgthrs",
                 value=90, wall_offset=0.0, live=None):
        self.settings, self.info = settings, inf
        self.data_dir = tempfile.mkdtemp()
        a = "xy".index(axis)
        sec = settings["stepper_" + axis]
        plan = hm.axis_plan(settings, inf, axis)
        end, lo, hi = sec["position_endstop"], sec["position_min"], sec["position_max"]
        positive = abs(end - hi) < abs(end - lo)
        sign = 1.0 if positive else -1.0
        self.plan_end, self.span = end, hi - lo
        spec = {"sgthrs": hm.SGTHRS, "sgt": hm.SGT, "sg4_thrs": hm.SG4}[field]
        period = inf["steppers"]["stepper_" + axis]["electrical_period_mm"]
        self.world = World(end + wall_offset, sign, hm.scale_of(spec), model, period)
        vals = {"sgthrs": 0, "tcoolthrs": 0, "mres": 3} if plan["driver"] == "tmc2209" \
            else {"sgt": 0, "sg4_thrs": 0, "tcoolthrs": 0, "mres": 3}
        vals[field] = value
        vals.update(live or {})         # what else the driver holds (semin ...)
        self.tmc = Tmc(vals)
        self.tmc.name = field
        corexy = inf["kinematics"] in hm.COREXY
        sx = Stepper("stepper_x", (1, 1, 0) if corexy else (1, 0, 0))
        sy = Stepper("stepper_y", (1, -1, 0) if corexy else (0, 1, 0))
        rails = []
        for i, s in enumerate((sx, sy)):
            if i == a:
                rails.append(Rail(s, HomingInfo(sec["homing_speed"], end,
                                                sec["homing_retract_dist"], positive),
                                  (lo, hi)))
            else:
                rails.append(Rail(s, HomingInfo(40.0, 0.0, 0.0, False), (0.0, 120.0)))
        mid = [60.0, 60.0, 10.0]
        mid[a] = (lo + hi) / 2.0
        self.th = Toolhead(self, a, self.world, Kin(rails, [sx, sy]), mid)
        self.center = list(mid)
        self.printer = Printer(self)
        self.gcode = GcodeSide(self)
        self.cfg = Configfile()
        self.objects = {"homing": Homing(), plan["section"]: self.tmc,
                        "configfile": self.cfg}
        for n in ("stepper_x", "stepper_y"):
            inf["steppers"][n]["driver"] = {"section": "%s %s" % (plan["driver"], n)}
        self.web = Web()
        self.travel_speed = 150.0
        self.msgs, self.limits, self.rehomes = [], [], []
        self.refuse_field = self.refuse_save = self.refuse_g28 = False
        self.refuse_current = None
        self.break_make, self.break_move = False, None
        self.driver = plan["driver"]
        self.stop_after = None
        self.saved_meta = 0
        self.executed = None
        self._cfg_cache = self._pending_cache = "stale"
        self.includes = []

    def close(self): shutil.rmtree(self.data_dir, ignore_errors=True)
    def _toolhead(self): return self.th
    def _now(self): return 0.0
    def _settings_now(self): return self.settings
    def _cfg_limits(self): return 400.0, 10000.0
    def _set_limits(self, velocity=None, accel=None):
        if accel is not None:
            self.th.accel = accel
    def _move(self, xyz, speed): self.th.manual_move(xyz, speed)
    def _msg(self, gcmd, text): self.msgs.append(text)
    def _save_meta(self, run_dir, meta): self.saved_meta += 1
    def _need_info(self, gcmd): pass
    def _apply_guard(self, gcmd): pass
    def _config_files(self): return ["printer.cfg"]
    def _in_includes(self, files, section, options): return list(self.includes)

    def _stop_point(self):
        if self.stop_after is not None and self.world.homing_moves >= self.stop_after:
            raise webapi.Stopped("stop")

    def _guard(self, gcmd, moves=True):
        if moves and not all(c in self.th.homed for c in "xyz"):
            raise gcmd.error("home all axes first (G28)")
        return True

    def _execute(self, gcmd, tests):
        self.executed = (gcmd, tests)
        self.meta = {"errors": [], "warnings": []}
        # as MotionCal's run does: go to the test point first
        c = list(self.center)
        for i, n in enumerate("XYZ"):
            if n in gcmd.params:
                c[i] = float(gcmd.params[n])
        self.th.manual_move(c, self.travel_speed)
        return hm.tune(self, gcmd, "/nowhere", c, self.meta)


def run_tune(ml, line="MOTIONCAL_TUNE_HOMING AXIS=X CONFIRM=1"):
    meta = {"errors": [], "warnings": []}
    g = Gcmd(line)
    res = hm.tune(ml, g, "/nowhere", ml.center, meta)
    return res, meta, g


class Runner(unittest.TestCase):
    def setUp(self):
        self._hm = globals()["HomingMove"]
        self.made = []

    def tearDown(self):
        globals()["HomingMove"] = self._hm
        for m in self.made:
            m.close()

    def ml(self, *a, **kw):
        m = ML(*a, **kw)
        self.made.append(m)
        return m

    def test_voron_02_x_finds_the_window_and_leaves_things_as_they_were(self):
        ml = self.ml(voron02(), info(steps=400))
        res, meta, g = run_tune(ml)
        self.assertEqual((res["upper"], res["lower"], res["recommended"]), (120, 70, 87))
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["field_name"], "SGTHRS")
        # 0.40.3: no label on any path; the key stays
        self.assertEqual(res["label"], "")
        # the sensitivity is back, read from the driver
        self.assertEqual(ml.tmc.fields.vals["sgthrs"], 90)
        self.assertEqual(res["original"], 90)
        self.assertEqual(meta["errors"], [])
        # homed again by the printer's own G28, with the original value
        self.assertEqual(ml.rehomes, [(90, True)])
        self.assertEqual(res["rehomed"], "X and Y")     # CoreXY: both
        self.assertEqual(ml.th.homed, "xyz")
        # and the commanded position is true again to within a click
        th, w = ml.th, ml.world
        self.assertAlmostEqual(th.pos[0], ml.center[0])
        self.assertLess(abs(w.phys(th.pos[0]) - th.pos[0]), 0.5 * 0.4 + 0.01)
        # no ordinary move ever ran into the end of travel
        self.assertEqual(w.crashes, 0)
        self.assertEqual(th.others_moved, 0)        # Y and Z never moved
        self.assertIn("nothing was changed in printer.cfg", ml.msgs[-1])
        self.assertIn("SGTHRS 87 recommended", ml.msgs[-1])
        self.assertFalse(any("real printer" in m.lower() for m in ml.msgs), ml.msgs)
        self.assertTrue(any("Keep the emergency stop in reach" in m for m in ml.msgs))

    def test_every_trial_is_a_limited_move_from_the_same_start(self):
        ml = self.ml(voron02(), info(steps=400))
        res, meta, g = run_tune(ml)
        ev = ml.th.events
        hmoves = [e for e in ev if e[0] == "homing_move"]
        self.assertEqual(len(hmoves), len(res["trials"]))
        self.assertTrue(all(e[1] == 120.0 for e in hmoves))     # never past the limit
        self.assertTrue(all(e[2] == 40.0 for e in hmoves))      # homing_speed
        self.assertTrue(all(e[3] == 10000.0 for e in hmoves))   # the accel G28 uses
        self.assertEqual(res["distance"], 60.0)
        self.assertEqual(res["margin"], 3.0)
        # before each trial: at the start point, then shifted by the margin
        for i, e in enumerate(ev):
            if e[0] != "homing_move":
                continue
            self.assertEqual(ev[i - 1][:2], ("set_position", 57.0))
            back = [x for x in ev[:i] if x[0] == "move"][-1]
            self.assertEqual(back[1], 60.0)
            self.assertLessEqual(back[2], 100.0)                # gently
            self.assertLessEqual(back[3], 3000.0)
        # the driver's stall flag gets its two seconds every time
        # (and once more before each of the two closing homes)
        self.assertEqual(sum(1 for e in ev if e == ("dwell", 2.0)), len(hmoves) + 2)
        # the homing move is built before the position is shifted for it
        for i, e in enumerate(ev):
            if e[0] == "homing_move":
                self.assertEqual(ev[i - 2], ("hmove",))
        # a value that never triggers costs the margin, not a long grind
        ml = self.ml(voron02(), info(steps=400), model=(120, 70, 69))
        res, meta, g = run_tune(ml)
        none = [t for t in res["trials"] if t["kind"] == "none"]
        self.assertTrue(none and all(t["delta_mm"] == 3.0 for t in none))
        self.assertEqual((res["upper"], res["lower"]), (120, 70))
        self.assertTrue(all(e[1] == 120.0 for e in ml.th.events if e[0] == "homing_move"))

    def test_position_bookkeeping_after_each_kind_of_stop(self):
        ml = self.ml(voron02(), info(steps=400))
        res, meta, g = run_tune(ml)
        ev = ml.th.events
        k = 0
        for i, e in enumerate(ev):
            if e[0] != "homing_move":
                continue
            t = res["trials"][k]
            k += 1
            after = ev[i + 1]
            self.assertEqual(after[0], "set_position")
            if t["kind"] == "early":
                self.assertLess(after[1], 119.0)        # where it really stopped
            else:
                self.assertEqual(after[1], 120.0)       # resting against the end

    def test_voron_24_x_counts_down_and_homes_toward_max(self):
        ml = self.ml(voron24(), info(), model=(70, 62, 58), field="sgt", value=1)
        res, meta, g = run_tune(ml)
        self.assertEqual((res["upper"], res["lower"], res["recommended"]), (-7, 1, -2))
        # 0.40.3: the SGT path has run on a real printer too; no label, and
        # no console line mentions one, but the safety advice stays
        self.assertEqual(res["label"], "")
        self.assertFalse(any("real printer" in m.lower() for m in ml.msgs), ml.msgs)
        self.assertTrue(any("Keep the emergency stop in reach" in m for m in ml.msgs),
                        ml.msgs)
        self.assertEqual(ml.tmc.fields.vals["sgt"], 1)
        self.assertEqual(res["distance"], 60.0)
        self.assertAlmostEqual(res["margin"], 3.2)
        self.assertEqual(ml.world.crashes, 0)
        warn = [f["text"] for f in res["findings"] if f["level"] == "warn"]
        self.assertTrue(any("homing_retract_dist" in w for w in warn))
        self.assertTrue(any(m.startswith("check: ") for m in ml.msgs))

    def test_homing_toward_the_minimum(self):
        s = voron02()
        s["stepper_x"].update(position_endstop=0.0)
        ml = self.ml(s, info(steps=400))
        res, meta, g = run_tune(ml)
        self.assertEqual((res["upper"], res["lower"]), (120, 70))
        hmoves = [e for e in ml.th.events if e[0] == "homing_move"]
        self.assertTrue(all(e[1] == 0.0 for e in hmoves))
        self.assertEqual(ml.world.crashes, 0)
        self.assertLess(abs(ml.world.phys(ml.th.pos[0]) - ml.th.pos[0]), 0.21)

    def test_cartesian_printer(self):
        ml = self.ml(voron02(), info(kin="cartesian", steps=400))
        res, meta, g = run_tune(ml, "MOTIONCAL_TUNE_HOMING AXIS=X CURRENT=0.5 CONFIRM=1")
        self.assertEqual((res["upper"], res["lower"]), (120, 70))
        self.assertFalse(res["corexy"])
        # only the X motor turns for an X move here
        cur = [s for s in ml.gcode.scripts if s.startswith("SET_TMC_CURRENT")]
        self.assertEqual(len(cur), 2)
        self.assertFalse(any("CoreXY" in f["text"] for f in res["findings"]))

    def test_search_outcomes_are_reported_not_raised(self):
        ml = self.ml(voron02(), info(steps=400), model=(-1, -5, -9))    # wiring
        res, meta, g = run_tune(ml)
        self.assertIn("stops at once at every value", res["error"])
        self.assertEqual(ml.tmc.fields.vals["sgthrs"], 90)
        self.assertEqual(ml.world.pushes, 0)        # nothing ever reached the end
        # 0.44.1 (audit S2 D1): the stall signal never stopped the axis at
        # the end, so no closing home (it would stop at once and take the
        # wrong place for the end); X and Y are no longer marked as homed
        self.assertEqual(ml.rehomes, [])
        self.assertIs(res["rehomed"], False)
        self.assertNotIn("x", ml.th.homed)
        self.assertNotIn("y", ml.th.homed)
        self.assertIn("no result", ml.msgs[-1])
        self.assertIn("did not home again", ml.msgs[-1])
        a = hm.analyze({"homing": {"x": res}})["x"]
        self.assertIn("stops at once", a["headline"])
        ml = self.ml(voron02(), info(steps=400), model=(60, 80, 75))    # no window
        res, meta, g = run_tune(ml)
        self.assertEqual(res["status"], "empty")
        self.assertNotIn("error", res)
        self.assertIn("no working value found", ml.msgs[-1])
        # 0.44.1: no trial stopped at the end on the signal here either
        self.assertEqual(ml.rehomes, [])
        self.assertIn("did not home again", ml.msgs[-1])

    def test_stop_from_the_dashboard_restores_and_reports(self):
        ml = self.ml(voron02(), info(steps=400))
        ml.stop_after = 7
        meta = {"errors": [], "warnings": []}
        with self.assertRaises(webapi.Stopped):
            hm.tune(ml, Gcmd("MOTIONCAL_TUNE_HOMING AXIS=X CONFIRM=1"), "/nowhere",
                    ml.center, meta)
        self.assertEqual(ml.tmc.fields.vals["sgthrs"], 90)
        h = meta["homing"]["x"]
        self.assertIn("stopped from the dashboard", h["error"])
        self.assertEqual(len(h["trials"]), 7)
        self.assertEqual(ml.rehomes, [])            # asked to stop: no more motion
        self.assertIn("stopped", hm.analyze(meta)["x"]["headline"])

    def test_a_driver_that_does_not_take_the_value_back_is_reported(self):
        ml = self.ml(voron02(), info(steps=400), value=3)   # 3 is never a trial value
        orig = ml.gcode.run_script_from_command
        seen = [0]

        def flaky(script):
            if script.startswith("SET_TMC_FIELD") and script.endswith("VALUE=3"):
                seen[0] += 1
                raise Err("timeout")
            return orig(script)
        ml.gcode.run_script_from_command = flaky
        res, meta, g = run_tune(ml)
        # 0.44.0 (finding 18): tried twice; then no closing home, axes not
        # homed, and the message says so
        self.assertEqual(seen[0], 2)
        self.assertEqual(meta["errors"],
                         ["tmc2209 stepper_x SGTHRS NOT restored to 3; restart Klipper"])
        self.assertFalse(res["restored"])
        self.assertFalse(res["rehomed"])
        self.assertEqual(ml.rehomes, [])
        self.assertTrue(any("could NOT be put back" in w for w in meta["warnings"]))

    def test_stop_with_a_failed_restore_says_so_and_unhomes(self):
        # R1 finding 1: on the Stop path too
        ml = self.ml(voron02(), info(steps=400), value=3)
        ml.stop_after = 7
        orig = ml.gcode.run_script_from_command

        def flaky(script):
            if script.startswith("SET_TMC_FIELD") and script.endswith("VALUE=3"):
                raise Err("timeout")
            return orig(script)
        ml.gcode.run_script_from_command = flaky
        meta = {"errors": [], "warnings": []}
        with self.assertRaises(webapi.Stopped):
            hm.tune(ml, Gcmd("MOTIONCAL_TUNE_HOMING AXIS=X CONFIRM=1"), "/nowhere",
                    ml.center, meta)
        h = meta["homing"]["x"]
        self.assertFalse(h["restored"])
        self.assertTrue(h.get("unhomed"))
        self.assertTrue(any("NOT restored" in m for m in ml.msgs))
        self.assertFalse(any("put back to 3 now" in m for m in ml.msgs))

    def test_one_failed_restore_is_tried_again(self):
        ml = self.ml(voron02(), info(steps=400), value=3)
        orig = ml.gcode.run_script_from_command
        seen = [0]

        def flaky(script):
            if script.startswith("SET_TMC_FIELD") and script.endswith("VALUE=3"):
                seen[0] += 1
                if seen[0] == 1:
                    raise Err("timeout")
            return orig(script)
        ml.gcode.run_script_from_command = flaky
        res, meta, g = run_tune(ml)
        self.assertEqual(seen[0], 2)
        self.assertEqual(meta["errors"], [])
        self.assertNotIn("restored", res)
        self.assertTrue(ml.rehomes)

    def test_options(self):
        ml = self.ml(voron02(), info(steps=400))
        res, meta, g = run_tune(ml, "MOTIONCAL_TUNE_HOMING AXIS=X SPEED=60 ACCEL=4000 "
                                    "DIST=30 MARGIN=2 REPEATS=2 PAUSE=1 CURRENT=0.5 CONFIRM=1")
        hmoves = [e for e in ml.th.events if e[0] == "homing_move"]
        self.assertTrue(all(e[2] == 60.0 and e[3] == 4000.0 for e in hmoves))
        self.assertTrue(res["speed_differs"])
        self.assertEqual((res["distance"], res["margin"], res["repeats"]), (30.0, 2.0, 2))
        self.assertEqual(res["current"], "0.50 A (CURRENT=)")
        cur = [s for s in ml.gcode.scripts if s.startswith("SET_TMC_CURRENT")]
        # CoreXY: both motors turn for an X move; the first one's driver is known here
        self.assertEqual(cur[0], "SET_TMC_CURRENT STEPPER=stepper_x CURRENT=0.5000")
        self.assertEqual(cur[-1], "SET_TMC_CURRENT STEPPER=stepper_x CURRENT=0.7000")
        self.assertEqual(ml.tmc.run, 0.7)
        with self.assertRaises(hm.HomingError):
            run_tune(self.ml(voron02(), info(steps=400)),
                     "MOTIONCAL_TUNE_HOMING AXIS=X DIST=500 CONFIRM=1")

    def test_not_tunable_axes_are_refused_before_anything_moves(self):
        ml = self.ml(voron24(), info(), model=(70, 62, 58), field="sgt", value=1)
        with self.assertRaises(hm.HomingError) as e:
            run_tune(ml, "MOTIONCAL_TUNE_HOMING AXIS=Y CONFIRM=1")
        self.assertIn("homes on a switch", str(e.exception))
        self.assertEqual(ml.th.events, [])

    def test_kalico_homing_move_takes_the_command_too(self):
        ml = self.ml(voron02(), info(steps=400))
        globals()["HomingMove"] = KalicoHomingMove
        res, meta, g = run_tune(ml)
        self.assertEqual((res["upper"], res["lower"]), (120, 70))
        self.assertIs(StockHomingMove.made[-1].gcmd, g)


class AfterReview(unittest.TestCase):
    """One test per finding of the independent review that can be tested
    without a printer (numbers as in docs/build040/homing.md)."""

    def setUp(self):
        self._hm = globals()["HomingMove"]
        self.made = []

    def tearDown(self):
        globals()["HomingMove"] = self._hm
        for m in self.made:
            m.close()

    def ml(self, *a, **kw):
        m = ML(*a, **kw)
        self.made.append(m)
        return m

    def broken(self, ml, line="MOTIONCAL_TUNE_HOMING AXIS=X CONFIRM=1", exc=Err):
        meta = {"errors": [], "warnings": []}
        with self.assertRaises(exc):
            hm.tune(ml, Gcmd(line), "/nowhere", ml.center, meta)
        return meta["homing"]["x"], meta

    # -- 2: the closing home
    def test_2_closing_home_starts_away_from_the_end_after_the_pause(self):
        ml = self.ml(voron02(), info(steps=400))
        res, meta, g = run_tune(ml)
        ev = ml.th.events
        i = ev.index(("g28", "X"))
        self.assertEqual(ev[i - 2:i], [("dwell", 2.0), ("query", "stepper_x")])
        back = ev[i - 3]
        self.assertEqual(back[:2], ("move", 60.0))      # the trial start point
        self.assertLessEqual(back[2], 100.0)
        self.assertLessEqual(back[3], 3000.0)
        # exactly what a trial does before its homing move
        k = [n for n, e in enumerate(ev) if e[0] == "homing_move"][0]
        self.assertEqual([e[0] for e in ev[k - 5:k - 2]], ["move", "dwell", "query"])

    def test_2_a_failed_closing_home_unhomes_and_says_so(self):
        ml = self.ml(voron02(), info(steps=400))
        ml.refuse_g28 = True
        res, meta, g = run_tune(ml)
        self.assertIs(res["rehomed"], False)
        self.assertEqual(res["recommended"], 87)        # the result is kept
        self.assertEqual(ml.th.homed, "z")
        self.assertIn("Homing again after the test failed (No trigger on x",
                      res["after"])
        self.assertIn("X and Y are no longer marked as homed", res["after"])
        self.assertEqual(meta["warnings"], [res["after"]])
        self.assertTrue(any(m.startswith("warning: Homing again") for m in ml.msgs))
        self.assertEqual(ml.tmc.fields.vals["sgthrs"], 90)

    # -- 3: a trial that breaks
    def test_3_a_failed_trial_move_unhomes_instead_of_guessing(self):
        ml = self.ml(voron02(), info(steps=400))
        ml.break_move = 5
        h, meta = self.broken(ml)
        ev = ml.th.events
        self.assertIn("the test broke off: Communication timeout", h["error"])
        self.assertEqual(len(h["trials"]), 5)
        # the last thing done to the position was the shift for the move that
        # failed; nothing was set after it
        last = max(n for n, e in enumerate(ev) if e[0] == "set_position")
        self.assertEqual(ev[last][:2], ("set_position", 57.0))
        self.assertEqual(ev[-1], ("clear", "xy"))
        self.assertEqual(ml.th.homed, "z")
        self.assertEqual(h["unhomed"], "X and Y are no longer marked as homed")
        self.assertIn("must be homed again before anything else moves", h["after"])
        self.assertEqual(ml.rehomes, [])                # and no G28 was tried
        self.assertFalse(any(x.startswith("G28") for x in ml.gcode.scripts))
        self.assertNotIn("M84", ml.gcode.scripts)
        self.assertEqual(ml.tmc.fields.vals["sgthrs"], 90)      # still restored
        self.assertIn("must be homed again", ml.msgs[-1])

    def test_3_cartesian_only_the_tuned_axis_is_unhomed(self):
        ml = self.ml(voron02(), info(kin="cartesian", steps=400))
        ml.break_move = 3
        h, meta = self.broken(ml)
        self.assertEqual(ml.th.homed, "yz")
        self.assertEqual(h["unhomed"], "X is no longer marked as homed")

    def test_3_without_clear_homing_state_the_motors_stay_on(self):
        # 0.44.1 (review R1-8): never M84 (a belted Z would sink); the
        # message says the axes still show as homed but must be homed
        ml = self.ml(voron02(), info(steps=400))
        old = OldKin(ml.th.kin.rails, ml.th.kin.steppers)
        ml.th.kin = old
        ml.break_move = 5
        h, meta = self.broken(ml)
        self.assertEqual(ml.gcode.scripts[-1], "SET_TMC_FIELD STEPPER=stepper_x "
                                               "FIELD=sgthrs VALUE=90")
        self.assertNotIn("M84", ml.gcode.scripts)
        self.assertEqual(ml.th.homed, "xyz")
        self.assertIn("X and Y still show as homed", h["unhomed"])
        self.assertIn("position is lost: home them (G28)", h["unhomed"])

    def test_3_the_homing_move_is_built_before_the_position_is_shifted(self):
        ml = self.ml(voron02(), info(steps=400))
        ml.break_make = True
        h, meta = self.broken(ml)
        # it failed before anything was shifted: the position is still true
        self.assertFalse(any(e[0] == "set_position" for e in ml.th.events))
        self.assertEqual(ml.th.homed, "xyz")
        self.assertNotIn("unhomed", h)
        self.assertIn("still homed", h["after"])
        self.assertEqual(ml.tmc.fields.vals["sgthrs"], 90)

    # -- 4: a current change that fails half way
    def test_4_a_current_change_that_fails_half_way_is_put_back(self):
        ml = self.ml(voron02(), info(steps=400))
        other = Tmc({"sgthrs": 90}, run=0.7)
        ml.objects["tmc2209 stepper_y"] = other
        ml.refuse_current = "stepper_y"     # CoreXY: X moves both motors
        h, meta = self.broken(ml, "MOTIONCAL_TUNE_HOMING AXIS=X CURRENT=0.5 CONFIRM=1")
        cur = [x for x in ml.gcode.scripts if x.startswith("SET_TMC_CURRENT")]
        self.assertEqual(cur, ["SET_TMC_CURRENT STEPPER=stepper_x CURRENT=0.5000",
                               "SET_TMC_CURRENT STEPPER=stepper_y CURRENT=0.5000",
                               "SET_TMC_CURRENT STEPPER=stepper_x CURRENT=0.7000",
                               # the one that failed too: it may have taken it
                               "SET_TMC_CURRENT STEPPER=stepper_y CURRENT=0.7000"])
        self.assertEqual((ml.tmc.run, other.run), (0.7, 0.7))
        self.assertEqual(meta["errors"], [])
        self.assertEqual(ml.th.homed, "xyz")            # nothing had moved
        self.assertEqual(ml.th.events, [])
        # making the object changes nothing by itself
        ml2 = self.ml(voron02(), info(steps=400))
        hm._Current(ml2, "x", None, hm.live_plan(ml2, "x"), 0.5)
        self.assertEqual(ml2.gcode.scripts, [])

    # -- 5 is in Command.test_speed_and_current_out_of_bounds_are_refused
    def test_5_bounds(self):
        p = {"homing_speed": 40.0, "current_max": 0.7}
        hm.check_inputs(p)
        hm.check_inputs(p, 20.0, 0.7)
        hm.check_inputs(p, 80.0, 0.1)
        for sp in (19.0, 81.0, 2000.0):
            with self.assertRaises(hm.HomingError):
                hm.check_inputs(p, sp, None)
        with self.assertRaises(hm.HomingError):
            hm.check_inputs(p, None, 0.75)
        # twice the homing speed is capped at 150 mm/s
        p = {"homing_speed": 100.0, "current_max": 1.0}
        hm.check_inputs(p, 150.0)
        with self.assertRaises(hm.HomingError) as e:
            hm.check_inputs(p, 160.0)
        self.assertIn("from 50 to 150 mm/s", str(e.exception))
        # an axis that homes faster than that is not tested at all
        with self.assertRaises(hm.HomingError) as e:
            hm.check_inputs({"homing_speed": 200.0})
        self.assertIn("Lower homing_speed first", str(e.exception))
        # the lowest configured current of the motors that turn counts
        s = voron02()
        s["tmc2209 stepper_y"]["run_current"] = 0.6
        ml = self.ml(s, info(steps=400))
        pl = hm.live_plan(ml, "x")
        self.assertEqual(pl["current_max"], 0.6)
        self.assertEqual((pl["speed_min"], pl["speed_max"]), (20.0, 80.0))
        self.assertEqual(hm.info(ml)["speed_top"], 150.0)

    # -- 6: CoreXY, the other axis
    def test_6_corexy_homes_the_other_axis_too(self):
        ml = self.ml(voron02(), info(steps=400))
        res, meta, g = run_tune(ml)
        ev = ml.th.events
        i, j = ev.index(("g28", "X")), ev.index(("g28", "Y"))
        self.assertLess(i, j)
        between = ev[i + 1:j]
        # X is homed and set, moved to mid-travel, then a pause, Y's endstop asked
        self.assertEqual([e[0] for e in between],
                         ["set_position", "move", "dwell", "query"])
        self.assertEqual(between[1][1], ml.center[0])
        self.assertEqual(between[3], ("query", "stepper_y"))
        self.assertEqual(ev[j + 1][0], "move")
        self.assertEqual(res["rehomed"], "X and Y")
        self.assertEqual([x for x in ml.gcode.scripts if x.startswith("G28")],
                         ["G28 X", "G28 Y"])

    def test_6_cartesian_homes_only_the_tuned_axis(self):
        ml = self.ml(voron02(), info(kin="cartesian", steps=400))
        res, meta, g = run_tune(ml)
        self.assertEqual(res["rehomed"], "X")
        self.assertEqual([x for x in ml.gcode.scripts if x.startswith("G28")],
                         ["G28 X"])

    def test_6_stop_on_corexy_clears_both_axes(self):
        ml = self.ml(voron02(), info(steps=400))
        ml.stop_after = 7
        h, meta = self.broken(ml, exc=webapi.Stopped)
        self.assertEqual(ml.th.homed, "z")
        self.assertEqual(h["unhomed"], "X and Y are no longer marked as homed")
        self.assertIn("shifts the other axis as well", h["after"])
        self.assertIn("move it away from the end by hand, then home again", h["after"])
        self.assertEqual(ml.rehomes, [])
        self.assertEqual(ml.tmc.fields.vals["sgthrs"], 90)

    def test_10_stop_on_a_cartesian_printer_says_what_to_do(self):
        ml = self.ml(voron02(), info(kin="cartesian", steps=400))
        ml.stop_after = 7
        h, meta = self.broken(ml, exc=webapi.Stopped)
        # 0.44.1 (audit S2 S4): the tuned axis is no longer marked as homed
        self.assertEqual(ml.th.homed, "yz")
        self.assertEqual(h["unhomed"], "X is no longer marked as homed")
        self.assertIn("move it away from the end, wait a few seconds, then home "
                      "again", h["after"])
        self.assertTrue(any("stopped. X is no longer marked as homed. The "
                            "carriage may be resting against the end"
                            in m for m in ml.msgs))
        # stopped before the first trial: nothing to do
        ml = self.ml(voron02(), info(steps=400))
        ml.stop_after = 0
        h, meta = self.broken(ml, exc=webapi.Stopped)
        self.assertEqual(ml.th.homed, "xyz")
        self.assertIn("still homed", h["after"])

    # -- 7: what is offered for use
    def test_7_a_result_at_another_current_or_acceleration_is_not_offered(self):
        ml = self.ml(voron02(), info(steps=400))
        res, meta, g = run_tune(ml)
        self.assertEqual(res["not_offered"], [])
        ml = self.ml(voron02(), info(steps=400))
        res, meta, g = run_tune(ml, "MOTIONCAL_TUNE_HOMING AXIS=X CURRENT=0.5 "
                                    "ACCEL=4000 SPEED=60 CONFIRM=1")
        b = res["not_offered"]
        self.assertEqual(len(b), 3)
        self.assertIn("tested at 60 mm/s, but the printer homes at 40 mm/s", b[0])
        self.assertIn("tested at 0.50 A, but nothing in printer.cfg shows this axis "
                      "homing at another current than 0.70 A", b[1])
        self.assertIn("tested at 4000 mm/s², but nothing in printer.cfg shows this "
                      "axis homing at another acceleration than 10000 mm/s²", b[2])
        self.assertEqual([m for m in ml.msgs if m.startswith("not offered for use: ")],
                         ["not offered for use: " + x for x in b])
        # the same current and acceleration as real homing: offered
        ml = self.ml(voron02(), info(steps=400))
        res, meta, g = run_tune(ml, "MOTIONCAL_TUNE_HOMING AXIS=X CURRENT=0.7 "
                                    "ACCEL=10000 CONFIRM=1")
        self.assertEqual(res["not_offered"], [])

    def test_7_what_the_homing_macro_changes(self):
        s = voron02()
        s["homing_override"] = {"gcode": "_HOME_X\nG28 Y\n"}
        s["gcode_macro _home_x"] = {"gcode": "SET_TMC_CURRENT STEPPER=stepper_x "
                                             "CURRENT={cur}\n_SLOW\nG28 X"}
        s["gcode_macro _slow"] = {"gcode": "SET_VELOCITY_LIMIT ACCEL=1000"}
        s["gcode_macro unrelated"] = {"gcode": "SET_TMC_CURRENT STEPPER=extruder CURRENT=0.3"}
        m = hm.macro_changes(s)
        self.assertEqual(m, {"override": True, "current": ["gcode_macro _home_x"],
                             "accel": ["gcode_macro _slow"]})
        self.assertEqual(hm.macro_changes(voron24()),
                         {"override": False, "current": [], "accel": []})
        self.assertEqual(hm.macro_changes({"gcode_macro g28": {"gcode": "M204 S500\nG28.1"}}),
                         {"override": True, "current": [], "accel": ["gcode_macro G28"]})
        p = hm.axis_plan(s, info(steps=400), "x")
        # the macro lowers the current: a test at the run current is not offered ...
        b = hm.offer_blocks(p, 40.0, None, None, 10000.0)
        self.assertEqual(len(b), 2)
        self.assertIn("the homing macro changes the motor current (gcode_macro "
                      "_home_x)", b[0])
        self.assertIn("the homing macro changes the acceleration", b[1])
        # ... and one at the current and acceleration it was told is
        self.assertEqual(hm.offer_blocks(p, 40.0, 0.5, 1000.0, 10000.0), [])
        warn = [f["text"] for f in hm.findings(p) if f["level"] == "warn"]
        self.assertTrue(any("SET_TMC_CURRENT in gcode_macro _home_x" in w for w in warn))
        self.assertTrue(any("changes the acceleration" in w for w in warn))
        # Kalico's own home_current is what real homing uses
        k = dict(hm.axis_plan(voron02(), info(steps=400), "x"), home_current=0.5)
        self.assertEqual(hm.offer_blocks(k, 40.0, None, None, 10000.0), [])
        self.assertEqual(hm.offer_blocks(k, 40.0, 0.5, None, 10000.0), [])
        self.assertEqual(len(hm.offer_blocks(k, 40.0, 0.7, None, 10000.0)), 1)

    def test_7_retract_distance_finding_knows_the_firmware(self):
        s = voron24()
        stock = hm.findings(hm.axis_plan(s, info(), "x"))
        self.assertTrue(any(f["level"] == "warn" and "must be 0" in f["text"]
                            for f in stock))
        s["stepper_x"]["use_sensorless_homing"] = True
        kal = hm.findings(hm.axis_plan(s, info(), "x"))
        self.assertFalse(any("must be 0" in f["text"] for f in kal))
        f = [x for x in kal if "homing_retract_dist" in x["text"]][0]
        self.assertEqual(f["level"], "ok")
        self.assertIn("on Kalico a sensorless axis only moves that far off the end",
                      f["text"])
        self.assertIn("Kalico source", f["source"])
        s["stepper_x"]["use_sensorless_homing"] = "False"
        self.assertTrue(any("must be 0" in x["text"]
                            for x in hm.findings(hm.axis_plan(s, info(), "x"))))
        # and from the running printer: Kalico's homing info says so itself
        ml = self.ml(voron24(), info(), model=(70, 62, 58), field="sgt", value=1)
        KHI = collections.namedtuple("KHI", HomingInfo._fields + ("use_sensorless_homing",))
        r = ml.th.kin.rails[0]
        r.hi = KHI(*(tuple(r.hi) + (True,)))
        self.assertTrue(hm.live_plan(ml, "x")["retract_only"])

    def cool(self, f):
        return [x for x in f if x.get("topic") == "coolstep"]

    def test_7_the_coolstep_line_follows_what_the_driver_holds(self):
        # 0.40.3: the fixed sentence "CoolStep, which TMC autotune switches
        # on" is gone; the line follows the live state of the driver
        acting = {"semin": 2, "seimin": 1, "tcoolthrs": 156, "thigh": 7,
                  "en_pwm_mode": 0, "tpwmthrs": 0xfffff, "mres": 4}
        s = voron24()
        s["autotune_tmc stepper_x"] = {"motor": "some-motor"}
        ml = self.ml(s, info(), model=(70, 62, 58), field="sgt", value=1, live=acting)
        p = hm.live_plan(ml, "x")
        self.assertEqual(p["coolstep"]["state"], "active")
        self.assertEqual(p["coolstep"]["by"], "TMC autotune")
        self.assertTrue(p["coolstep"]["affects_saving"])
        # 12 MHz * (0.8 mm period / 4 / 256) / 156 = 60.1 mm/s
        self.assertAlmostEqual(p["coolstep"]["speed"], 12e6 * (0.8 / 4 / 256) / 156,
                               places=2)
        f = hm.findings(p)
        self.assertFalse(any("CoolStep, which" in x["text"] for x in f))
        note = self.cool(f)
        self.assertEqual(len(note), 1)
        self.assertEqual(note[0]["level"], "note")
        self.assertIn("CoolStep is on for this motor (set by TMC autotune)",
                      note[0]["text"])
        self.assertIn("from a motor speed of about 60 mm/s", note[0]["text"])
        self.assertIn("saving a homing value changes how far the current is "
                      "lowered while printing", note[0]["text"])
        self.assertIn("AN-002", note[0]["source"])
        # the same driver without TMC autotune: set in printer.cfg
        ml = self.ml(voron24(), info(), model=(70, 62, 58), field="sgt", value=1,
                     live=acting)
        p = hm.live_plan(ml, "x")
        self.assertEqual(p["coolstep"]["by"], "printer.cfg")
        self.assertIn("(set by printer.cfg)", self.cool(hm.findings(p))[0]["text"])
        # switched off (semin 0): one "ok" line, no warning about saving
        ml = self.ml(s, info(), model=(70, 62, 58), field="sgt", value=1,
                     live=dict(acting, semin=0))
        p = hm.live_plan(ml, "x")
        self.assertEqual((p["coolstep"]["state"], p["coolstep"]["by"]), ("off", None))
        line = self.cool(hm.findings(p))
        self.assertEqual([(x["level"], x["text"]) for x in line],
                         [("ok", "CoolStep is off for this motor (semin 0).")])
        self.assertFalse(any("lowered while printing" in x["text"]
                             for x in hm.findings(p)))
        # set but unable to act (no threshold): "ok", with the reason
        ml = self.ml(s, info(), model=(70, 62, 58), field="sgt", value=1,
                     live=dict(acting, tcoolthrs=0))
        p = hm.live_plan(ml, "x")
        self.assertEqual(p["coolstep"]["state"], "idle")
        line = self.cool(hm.findings(p))
        self.assertEqual(line[0]["level"], "ok")
        self.assertIn("CoolStep is set for this motor (semin 2, by TMC autotune) "
                      "but cannot act: no CoolStep threshold is set", line[0]["text"])
        self.assertFalse(any("lowered while printing" in x["text"]
                             for x in hm.findings(p)))
        # a TMC2209 in SpreadCycle (the Voron 0.2): set, cannot act
        ml = self.ml(voron02(), info(steps=400),
                     live={"semin": 2, "tcoolthrs": 156, "tpwmthrs": 0xfffff,
                           "en_spreadcycle": 1})
        p = hm.live_plan(ml, "x")
        self.assertEqual(p["coolstep"]["state"], "idle")
        self.assertIn("runs in SpreadCycle", self.cool(hm.findings(p))[0]["text"])
        # a TMC2209 in StealthChop with CoolStep acting: said, but SGTHRS is
        # not what CoolStep reads, so no warning about saving
        ml = self.ml(voron02(), info(steps=400),
                     live={"semin": 2, "tcoolthrs": 156, "tpwmthrs": 20,
                           "en_spreadcycle": 0})
        p = hm.live_plan(ml, "x")
        self.assertEqual(p["coolstep"]["state"], "active")
        self.assertFalse(p["coolstep"]["affects_saving"])
        line = self.cool(hm.findings(p))[0]
        self.assertEqual(line["level"], "note")
        self.assertIn("saving it does not change what CoolStep does", line["text"])
        self.assertNotIn("lowered while printing", line["text"])

    def test_7_without_live_fields_nothing_is_claimed_about_coolstep(self):
        # from the configuration alone the driver's state is not known
        s = voron24()
        s["autotune_tmc stepper_x"] = {"motor": "some-motor"}
        for plan in (hm.axis_plan(s, info(), "x"),
                     hm.axis_plan(voron02(), info(steps=400), "x")):
            self.assertEqual(self.cool(hm.findings(plan)), [])
            self.assertFalse(any("CoolStep, which" in x["text"]
                                 for x in hm.findings(plan)))
        # a driver that does not report semin, homing value SGT: said plainly,
        # with what would follow if CoolStep acts
        ml = self.ml(s, info(), model=(70, 62, 58), field="sgt", value=1)
        p = hm.live_plan(ml, "x")
        self.assertEqual(p["coolstep"]["state"], "unknown")
        line = self.cool(hm.findings(p))
        self.assertEqual(line[0]["level"], "note")
        self.assertIn("CoolStep may or may not act on this motor; MotionCal "
                      "cannot tell: the driver reports no CoolStep setting (semin).",
                      line[0]["text"])
        self.assertIn("If it does", line[0]["text"])
        # ... and on SGTHRS nothing rides on it: no line
        ml = self.ml(voron02(), info(steps=400))
        self.assertEqual(self.cool(hm.findings(hm.live_plan(ml, "x"))), [])

    # -- 10: small things
    def test_10_a_window_of_one_value_reads_correctly(self):
        sc, ax, r = search(hm.SGTHRS, 90, 90, 80)
        self.assertEqual((r["upper"], r["lower"], r["recommended"]), (90, 90, 90))
        self.assertEqual((r["width"], r["values"], r["status"]), (0, 1, "narrow"))
        word, text = hm.grade(r)
        self.assertEqual(word, "narrow")
        # 0.40.3: not "the only value that works", as if every other failed
        self.assertTrue(text.startswith(
            "90 is the one value that stopped at the end with a single clean "
            "touch every time in this test (it reached the end in "), text)
        self.assertNotIn("only value that works", text)
        self.assertNotIn("Only one value works", text)
        self.assertIn("a range under about 5 may give unstable homing", text)
        h = dict(r, axis="x", field_name="SGTHRS", speed=40.0)
        b = hm.beside(h)
        self.assertEqual((b["value"], b["counts"], b["is_original"]), (89, 1, False))
        # the value beside it stopped on time twice and late once: said so,
        # and it is not put forward as an alternative
        self.assertEqual(b["kinds"], ["end", "end", "late"])
        self.assertEqual(b["trials"], 3)
        self.assertIn("89 was tried 3 times: it stopped at the end on time twice "
                      "and stopped 1.08 mm late once.", b["text"])
        self.assertFalse(b["alternative"])
        self.assertNotIn("safer", b["text"])
        self.assertEqual(hm.headline(h), "X: SGTHRS 90 is the one value that "
                                         "homed cleanly every time (narrow)")
        # a stored result without its trials: still no "only value that works"
        bare = dict(h, trials=None)
        self.assertIsNone(hm.beside(bare))
        self.assertEqual(hm.headline(bare), "X: SGTHRS 90 is the one value that "
                                            "homed cleanly every time (narrow)")
        self.assertTrue(hm.grade(bare)[1].startswith(
            "SGTHRS 90 is the one value that stopped at the end with a single "
            "clean touch every time in this test. "))
        sc, ax, r = search(hm.SGTHRS, 92, 90, 80)
        self.assertTrue(hm.grade(r)[1].startswith(
            "Only 3 values in a row (90 to 92) stopped at the end with a single "
            "clean touch. "), hm.grade(r)[1])
        sc, ax, r = search(hm.SGTHRS, 120, 70, 55)
        self.assertEqual(r["values"], 51)
        # the ends were found by search; the values between were not each tried
        self.assertTrue(hm.grade(r)[1].startswith(
            "51 values work (70 to 120: both ends were found by search, the "
            "values between them were not each tried); the recommended one "
            "sits a third of the way up"), hm.grade(r)[1])
        self.assertTrue(hm.grade(r)[1].endswith(
            "It has 17 counts of room on the less sensitive side and 33 counts "
            "on the more sensitive side."), hm.grade(r)[1])

    def test_10_info_reads_no_file_while_the_printer_moves(self):
        ml = self.ml(voron02(), info(steps=400))
        calls = []
        ml._config_files = lambda: calls.append("files") or ["printer.cfg"]
        ml.includes = ["tmc.cfg"]
        cfgsave.pending_store(ml.data_dir, [{"key": "homing:stepper_x", "value": 91}])
        first = hm.info(ml)
        self.assertFalse(first["stale"])
        self.assertEqual(first["axes"]["x"]["queued"], 91)
        self.assertTrue(first["axes"]["x"]["include_conflicts"])
        n = len(calls)
        self.assertGreater(n, 0)
        # moving: nothing is read; the last answer for those parts is served
        ml.web.moving = True
        real = cfgsave.pending_load
        cfgsave.pending_load = lambda d: calls.append("pending") or []
        try:
            cfgsave.pending_store(ml.data_dir, [])
            ml.includes = []
            again = hm.info(ml)
        finally:
            cfgsave.pending_load = real
        self.assertEqual(len(calls), n)
        self.assertTrue(again["stale"])
        self.assertEqual(again["axes"]["x"]["queued"], 91)
        self.assertEqual(again["axes"]["x"]["include_conflicts"],
                         first["axes"]["x"]["include_conflicts"])
        self.assertEqual(again["axes"]["x"]["now"], 90)     # live values still are
        # standing again: read afresh
        ml.web.moving = False
        self.assertIsNone(hm.info(ml)["axes"]["x"]["queued"])


class Command(unittest.TestCase):
    def setUp(self):
        self._hm = globals()["HomingMove"]
        self.ml = ML(voron02(), info(steps=400))

    def tearDown(self):
        globals()["HomingMove"] = self._hm
        self.ml.close()

    def test_without_confirm_it_only_explains(self):
        g = Gcmd("MOTIONCAL_TUNE_HOMING AXIS=X")
        hm.command(self.ml, g)
        self.assertIsNone(self.ml.executed)
        text = self.ml.msgs[-1]
        self.assertIn("drives the X carriage into the end of its travel on purpose", text)
        # no label on any path (0.40.3), and the real move counts
        self.assertNotIn("real printer", text)
        self.assertNotIn("about 40", text)
        self.assertIn("20 to 84 trial moves in the real runs so far (it gives up "
                      "after 160), many of which reach the end at homing speed",
                      text)
        self.assertNotIn("most of which", text)
        self.assertIn("the motor may click. Stay at the printer with the emergency stop in reach", text)
        self.assertIn("CONFIRM=1", text)
        self.assertEqual(self.ml.th.events, [])

    def test_without_confirm_an_sgt_axis_carries_no_label_either(self):
        # 0.40.3 (it was labelled "not run on a real printer" until 0.40.2)
        ml = ML(voron24(), info(), model=(70, 62, 58), field="sgt", value=1)
        try:
            hm.command(ml, Gcmd("MOTIONCAL_TUNE_HOMING AXIS=X"))
            self.assertIsNone(ml.executed)
            self.assertNotIn("real printer", ml.msgs[-1].lower())
            self.assertIn("to find the SGT value at which the driver notices",
                          ml.msgs[-1])
            self.assertIn("the motor may click. Stay at the printer with the "
                          "emergency stop in reach", ml.msgs[-1])
            self.assertEqual(ml.th.events, [])
        finally:
            ml.close()

    def test_refusals(self):
        with self.assertRaises(Err) as e:
            hm.command(self.ml, Gcmd("MOTIONCAL_TUNE_HOMING AXIS=Z CONFIRM=1"))
        self.assertIn("AXIS must be X or Y", str(e.exception))
        self.ml.th.homed = "z"
        with self.assertRaises(Err) as e:
            hm.command(self.ml, Gcmd("MOTIONCAL_TUNE_HOMING AXIS=X CONFIRM=1"))
        self.assertIn("home all axes first", str(e.exception))
        self.assertIn("already works", str(e.exception))
        self.assertNotIn("AT_END", str(e.exception))
        ml = ML(voron24(), info(), model=(70, 62, 58), field="sgt", value=1)
        try:
            with self.assertRaises(Err) as e:
                hm.command(ml, Gcmd("MOTIONCAL_TUNE_HOMING AXIS=Y CONFIRM=1"))
            self.assertIn("Y cannot be tuned: this axis homes on a switch", str(e.exception))
        finally:
            ml.close()

    def test_normal_run_goes_through_motioncal(self):
        hm.command(self.ml, Gcmd("MOTIONCAL_TUNE_HOMING AXIS=X CONFIRM=1"))
        g, tests = self.ml.executed
        self.assertEqual(tests, ["drivers", "homing"])
        self.assertEqual(self.ml.meta["homing"]["x"]["recommended"], 87)
        self.assertNotIn("M84", self.ml.gcode.scripts)

    def test_first_time_setup_is_refused(self):
        ml = self.ml
        for homed in ("", "xyz"):
            ml.th.homed = homed
            with self.assertRaises(Err) as e:
                hm.command(ml, Gcmd("MOTIONCAL_TUNE_HOMING AXIS=X AT_END=1 CONFIRM=1"))
            self.assertIn("first-time setup is not part of this version; the axis "
                          "must already home", str(e.exception))
        self.assertIsNone(ml.executed)
        self.assertEqual(ml.th.events, [])
        self.assertEqual(ml.gcode.scripts, [])
        with self.assertRaises(hm.HomingError) as e:        # and the run itself
            run_tune(ml, "MOTIONCAL_TUNE_HOMING AXIS=X AT_END=1 CONFIRM=1")
        self.assertIn("first-time setup", str(e.exception))
        self.assertEqual(ml.th.events, [])
        self.assertFalse(hasattr(hm, "_assume_at_end"))

    def test_refused_from_the_console_while_another_test_runs(self):
        self.ml.web.task = "run 20261221-190000: phase"
        with self.assertRaises(Err) as e:
            hm.command(self.ml, Gcmd("MOTIONCAL_TUNE_HOMING AXIS=X CONFIRM=1"))
        self.assertIn("refused while run 20261221-190000: phase is running",
                      str(e.exception))
        self.assertIsNone(self.ml.executed)
        self.assertEqual(self.ml.th.events, [])

    def test_speed_and_current_out_of_bounds_are_refused(self):
        ml = self.ml                         # homing_speed 40, run_current 0.7
        for line, word in (("SPEED=100", "SPEED must be from 20 to 80 mm/s"),
                           ("SPEED=10", "SPEED must be from 20 to 80 mm/s"),
                           ("SPEED=2000", "SPEED must be"),
                           ("CURRENT=7", "CURRENT may not be above the run_current "
                                         "in printer.cfg (0.70 A)"),
                           ("CURRENT=0.8", "CURRENT may not be above")):
            for confirm in ("", " CONFIRM=1"):
                with self.assertRaises(Err) as e:
                    hm.command(ml, Gcmd("MOTIONCAL_TUNE_HOMING AXIS=X %s%s"
                                        % (line, confirm)))
                self.assertIn(word, str(e.exception))
                self.assertIn("nothing was started", str(e.exception))
            with self.assertRaises(hm.HomingError):          # and the run itself
                run_tune(ml, "MOTIONCAL_TUNE_HOMING AXIS=X %s CONFIRM=1" % line)
        self.assertIsNone(ml.executed)
        self.assertEqual(ml.th.events, [])
        self.assertEqual(ml.gcode.scripts, [])
        # inside the bounds it runs
        hm.command(ml, Gcmd("MOTIONCAL_TUNE_HOMING AXIS=X SPEED=80 CURRENT=0.7 CONFIRM=1"))
        self.assertIsNotNone(ml.executed)


class Apply(unittest.TestCase):
    def setUp(self):
        self._hm = globals()["HomingMove"]
        self.ml = ML(voron02(), info(steps=400))

    def tearDown(self):
        globals()["HomingMove"] = self._hm
        self.ml.close()

    def test_use_now_save_later(self):
        ml = self.ml
        hm.apply(ml, Gcmd("MOTIONCAL_HOMING_APPLY AXIS=X VALUE=87 QUEUE=1 REQ=r1"))
        self.assertEqual(ml.tmc.fields.vals["sgthrs"], 87)
        rec = cfgsave.load(ml.data_dir)
        self.assertEqual((rec["kind"], rec["state"], rec["req"]), ("homing", "applied", "r1"))
        self.assertTrue(rec["queued"])
        self.assertEqual(rec["title"], "X homing sensitivity: SGTHRS 87")
        item = cfgsave.pending_load(ml.data_dir)[0]
        self.assertEqual((item["key"], item["kind"], item["before"], item["value"]),
                         ("homing:stepper_x", "homing", 90, 87))
        # TMC autotune is on: the value has to go to its section as well
        self.assertEqual(item["want"], {"tmc2209 stepper_x": {"driver_sgthrs": 87},
                                        "autotune_tmc stepper_x": {"sg4_thrs": 87}})
        self.assertEqual(ml.cfg.sets, [])           # nothing handed to SAVE_CONFIG yet
        self.assertIsNone(ml._pending_cache)
        # the common save
        want = hm.pending_commit(ml, item)
        self.assertEqual(sorted(ml.cfg.sets), [("autotune_tmc stepper_x", "sg4_thrs", "87"),
                                               ("tmc2209 stepper_x", "driver_sgthrs", "87")])
        self.assertEqual(want, item["want"])
        # or: put it back
        hm.pending_discard(ml, item)
        self.assertEqual(ml.tmc.fields.vals["sgthrs"], 90)

    def test_until_restart_and_save_now(self):
        ml = self.ml
        hm.apply(ml, Gcmd("MOTIONCAL_HOMING_APPLY AXIS=X VALUE=80"))
        self.assertEqual(cfgsave.pending_load(ml.data_dir), [])
        self.assertIn("until the next restart", ml.msgs[-1])
        hm.apply(ml, Gcmd("MOTIONCAL_HOMING_APPLY AXIS=X VALUE=85 SAVE=1"))
        rec = cfgsave.load(ml.data_dir)
        self.assertEqual(rec["state"], "saving")
        self.assertEqual(rec["want"]["tmc2209 stepper_x"], {"driver_sgthrs": 85})
        self.assertTrue(rec["notes"] and "autotune" in rec["notes"][0])
        self.assertEqual(ml.gcode.scripts[-1], "SAVE_CONFIG")

    def test_refusals_change_nothing_or_say_what_stayed(self):
        ml = self.ml
        with self.assertRaises(Err):
            hm.apply(ml, Gcmd("MOTIONCAL_HOMING_APPLY AXIS=X VALUE=300 QUEUE=1"))
        self.assertEqual(ml.tmc.fields.vals["sgthrs"], 90)
        ml.includes = ["driver_sgthrs (in drivers.cfg)"]
        with self.assertRaises(Err) as e:
            hm.apply(ml, Gcmd("MOTIONCAL_HOMING_APPLY AXIS=X VALUE=87 QUEUE=1"))
        self.assertIn("included file", str(e.exception))
        self.assertEqual(ml.tmc.fields.vals["sgthrs"], 90)
        ml.includes = []
        ml.refuse_save = True
        with self.assertRaises(Err) as e:
            hm.apply(ml, Gcmd("MOTIONCAL_HOMING_APPLY AXIS=X VALUE=87 SAVE=1"))
        self.assertIn("NOT saved", str(e.exception))
        self.assertIn("in use until the next restart", str(e.exception))
        self.assertEqual(cfgsave.load(ml.data_dir)["state"], "failed")
        with self.assertRaises(Err) as e:
            hm.apply(ml, Gcmd("MOTIONCAL_HOMING_APPLY AXIS=Q VALUE=1"))
        self.assertIn("AXIS must be X or Y", str(e.exception))

    def test_there_is_no_label_on_any_driver_path(self):
        # 0.40.3: label_for stays importable and answers "" for everything
        for f in ("sgthrs", "SGTHRS", "sgt", "sg4_thrs", "", None, "something_new"):
            self.assertEqual(hm.label_for(f), "", f)
        paths = {d: hm.label_for(spec["field"]) for d, spec in hm.STALL.items()}
        self.assertEqual(paths, {"tmc2209": "", "tmc2130": "",
                                 "tmc5160": "", "tmc2240": ""})
        self.assertEqual(hm.label_for(hm.SG4["field"]), "")
        self.assertFalse(hasattr(hm, "LABEL"))
        self.assertFalse(hasattr(hm, "RUN_ON_PRINTER"))

    def test_info_on_a_tmc2209_printer_carries_no_label(self):
        ml = ML(voron02(), info(steps=400))
        try:
            d = hm.info(ml)
            self.assertEqual(d["label"], "")
            self.assertEqual(d["axes"]["x"]["label"], "")
            self.assertTrue(d["axes"]["x"]["tunable"])
        finally:
            ml.close()

    def test_info_for_the_page(self):
        ml = ML(voron24(), info(), model=(70, 62, 58), field="sgt", value=1)
        try:
            d = hm.info(ml)
            x, y = d["axes"]["x"], d["axes"]["y"]
            # 0.40.3: the keys stay, the label is gone on SGT as well
            self.assertEqual(d["label"], "")
            self.assertEqual((x["label"], y["label"]), ("", ""))
            self.assertNotIn("real printer", json.dumps(d).lower())
            # what a run takes, for the page (the tunable axis only)
            self.assertEqual(x["expect"]["moves_typical"], [20, 84])
            self.assertEqual(x["expect"]["moves_max"], 160)
            self.assertNotIn("expect", y)
            self.assertEqual(x["coolstep"]["state"], "unknown")   # no semin here
            self.assertTrue(x["tunable"])
            self.assertEqual((x["now"], x["field_name"], x["homing_speed"]), (1, "SGT", 20.0))
            self.assertTrue(x["positive_dir"])
            self.assertIsNone(x["coolstep_speed"])
            self.assertEqual(x["include_conflicts"], [])
            self.assertTrue(any(f["level"] == "warn" for f in x["findings"]))
            self.assertFalse(y["tunable"])
            self.assertIn("switch", y["reason"])
            # the speed below which the stall signal is off, from the register:
            # 12 MHz * (40 mm / 200 / 32 / 8) / 400 = 23.4 mm/s
            ml.tmc.fields.vals["tcoolthrs"] = 400
            x = hm.info(ml)["axes"]["x"]
            self.assertAlmostEqual(x["coolstep_speed"], 12e6 * (40. / 200 / 32 / 8) / 400)
            self.assertTrue(any("stall signal switched off" in f["text"]
                                for f in x["findings"]))
        finally:
            ml.close()


# ------------------------------------------------------------------ real runs
FIXTURES = os.path.join(os.path.dirname(__file__), "..", "test", "web", "fixtures")


def fixture(name):
    """One real run as 0.40.2 stored it: (fixture, axis, meta for analyze).
    The meta is what 0.40.3 stores: the run's temperatures, and the live
    driver fields with the result."""
    with open(os.path.join(FIXTURES, "homing_0402_%s.json" % name)) as f:
        fx = json.load(f)
    axis = sorted(fx["meta_homing"])[0]
    h = dict(fx["meta_homing"][axis], driver_fields=dict(fx["driver_fields"]))
    return fx, axis, {"temps": fx["temps"], "homing": {axis: h}}


def analysed(name):
    fx, axis, meta = fixture(name)
    return hm.analyze(meta)[axis]


RUNS = ("v24_sgt_narrow", "v24_sgt_narrow_accel2000", "v02_x", "v02_y")


class RealRuns(unittest.TestCase):
    """The four runs made on real printers on 2026-12-22 under 0.40.2."""

    def test_voron_02_x_is_moderate(self):
        r = analysed("v02_x")
        self.assertEqual((r["lower"], r["upper"], r["recommended"]), (124, 134, 127))
        self.assertEqual(r["grade"], "moderate")
        self.assertEqual(r["margins"], {"less": 3, "more": 7})
        self.assertEqual(r["headline"],
                         "X: SGTHRS 127 recommended (works from 124 to 134, moderate)")
        v = r["verdict"]
        # (note 14) the ends were searched; the values between were not each
        # tried: 5 of the 11 were
        self.assertIn("11 values work (124 to 134: both ends were found by "
                      "search, the values between them were not each tried).", v)
        self.assertEqual(len({t["value"] for t in r["trials"]
                              if 124 <= t["value"] <= 134}), 5)
        self.assertIn("3 counts of room on the less sensitive side and 7 counts "
                      "on the more sensitive side", v)
        # the middle grade is MotionCal's own, and says so
        self.assertIn("fewer than 5 counts to the nearer edge (MotionCal's own "
                      "choice", v)
        self.assertIsNone(r["beside"])
        self.assertEqual((r["repeat_mm"], r["repeat_n"]), (0.0032, 3))
        self.assertEqual(r["moves"], 84)

    def test_voron_02_y_is_comfortable(self):
        r = analysed("v02_y")
        self.assertEqual((r["lower"], r["upper"], r["recommended"]), (114, 146, 125))
        self.assertEqual(r["grade"], "comfortable")
        self.assertEqual(r["margins"], {"less": 11, "more": 21})
        self.assertEqual(r["headline"],
                         "Y: SGTHRS 125 recommended (works from 114 to 146, comfortable)")
        self.assertIn("33 values work", r["verdict"])
        self.assertIsNone(r["beside"])
        self.assertEqual((r["repeat_mm"], r["repeat_n"]), (0.0036, 3))

    def test_voron_24_one_clean_value_and_the_value_beside_it(self):
        r = analysed("v24_sgt_narrow")
        self.assertEqual(r["grade"], "narrow")
        self.assertEqual((r["lower"], r["upper"], r["recommended"]), (-1, -1, -1))
        self.assertEqual(r["margins"], {"less": 0, "more": 0})
        b = r["beside"]
        self.assertEqual(b["value"], 0)
        self.assertAlmostEqual(b["late_mm"], 0.40, places=2)
        self.assertTrue(b["is_original"])
        self.assertEqual((b["trials"], b["kinds"], b["counts"]), (1, ["late"], 1))
        self.assertAlmostEqual(b["periods"], 0.3971 / 0.4006, places=2)
        self.assertTrue(0.8 <= b["periods"] < 1.5)
        self.assertEqual((b["clicks"], b["judged"]), (1, 1))
        self.assertTrue(b["alternative"])
        # (finding 8) the text is stored: "when the test ran", never "now"
        self.assertEqual(
            b["text"],
            "0 (the value set when the test ran) reached the end and stopped "
            "0.40 mm late, one motor step period, in 1 of 1 tries. It did not "
            "trigger falsely in this test. If it has been homing reliably for "
            "you it is the safer of the two: -1 homes with a single clean touch "
            "but sits one count from values that trigger falsely.")
        # "sits one count from values that trigger falsely" is in the data
        self.assertTrue(any(t["value"] == -2 and t["kind"] == "early"
                            for t in r["trials"]))
        # six repeats were measured at the one value; 0.40.2 left this empty
        self.assertNotIn("repeat_mm", fixture("v24_sgt_narrow")[0]["result"]["x"])
        self.assertEqual(r["repeat_n"], 6)
        self.assertAlmostEqual(r["repeat_mm"], 0.0016, places=4)
        for text in (r["verdict"], r["headline"], b["text"]):
            self.assertNotIn("the only value that works", text)
            self.assertNotIn("Only one value works", text)
        self.assertEqual(r["headline"], "X: SGT -1 homes cleanly; 0 (set at test "
                                        "time) stops 0.40 mm late (narrow)")
        for text in (r["verdict"], r["headline"], b["text"]):
            self.assertNotIn("set now", text)
        self.assertIn("SGT -1 is the one value that stopped at the end with a "
                      "single clean touch every time in this test (it reached the "
                      "end in 8 of 8 tries)", r["verdict"])
        self.assertIn("The value beside it, 0 (the value set when the test ran), "
                      "stopped 0.40 mm late: that is not always a failing value.",
                      r["verdict"])
        self.assertEqual(hm.summary_lines({"homing": {"x": r}}),
                         ["Sensorless homing " + r["headline"]])
        self.assertEqual(r["bar"]["recommended"], 64)

    def test_voron_24_second_run_half_a_millimetre_late(self):
        r = analysed("v24_sgt_narrow_accel2000")
        b = r["beside"]
        self.assertEqual((r["grade"], b["value"], b["is_original"]), ("narrow", 0, True))
        self.assertAlmostEqual(b["late_mm"], 0.50, places=2)
        self.assertAlmostEqual(b["periods"], 1.25, places=2)
        # 1.25 periods: still "one step period", but only "about"
        self.assertIn("stopped 0.50 mm late, about one motor step period, in 1 of "
                      "1 tries", b["text"])
        self.assertEqual(b["clicks"], 1)
        self.assertTrue(b["alternative"])
        self.assertIn("it is the safer of the two", b["text"])
        self.assertNotIn("more than one", b["text"])
        self.assertEqual(r["repeat_n"], 6)
        self.assertAlmostEqual(r["repeat_mm"], 0.0853, places=4)
        # (finding 6) repeat_mm is a standard deviation; the six stops lie
        # 0.207 mm apart, and that is the number for "within ... of each other"
        stops = [t["rel_mm"] for t in r["trials"] if t["value"] == -1
                 and t["kind"] == "end" and t["why"].endswith("repeat")]
        self.assertEqual(len(stops), 6)
        self.assertAlmostEqual(max(stops) - min(stops), 0.2070, places=4)
        self.assertAlmostEqual(r["repeat_range_mm"], 0.2070, places=4)
        self.assertGreater(r["repeat_range_mm"], 2 * r["repeat_mm"])
        # what kept it from being offered is still there
        self.assertEqual(len(r["not_offered"]), 1)

    def test_thermal_cold(self):
        for name, bed in (("v24_sgt_narrow", 24.1), ("v24_sgt_narrow_accel2000", 23.7),
                          ("v02_x", 24.2), ("v02_y", 24.3)):
            t = analysed(name)["thermal"]
            self.assertEqual((t["state"], t["bed"], t["chamber"]), ("cold", bed, None))
            self.assertEqual(
                t["text"],
                "This run was made with the printer cold (bed 24 \u00b0C). Stall "
                "detection can shift as the motors and the frame warm up; repeat "
                "it after a long print and tag that run hot before you rely on a "
                "narrow or moderate window.")
            self.assertIn("MotionCal's own thresholds", t["rule"])
            self.assertIn("bed below 40 \u00b0C", t["rule"])
            self.assertNotRegex(t["text"] + t["rule"], r"\d C\b")

    def test_thermal_states(self):
        warm = hm.thermal({"heater_bed": 100.2, "chamber": 48.0, "extruder": 250.0})
        self.assertEqual((warm["state"], warm["bed"], warm["chamber"]),
                         ("warm", 100.2, 48.0))
        self.assertIn("printer warm (bed 100 \u00b0C, chamber 48 \u00b0C)",
                      warm["text"])
        self.assertIn("make a run with the printer cold as well and compare",
                      warm["text"])
        # a warm chamber alone is enough; a warm electronics bay is not
        self.assertEqual(hm.thermal({"heater_bed": 25.0,
                                     "Enclosure_top": 36.0})["state"], "warm")
        self.assertEqual(hm.thermal({"heater_bed": 25.0, "chamber": 34.9,
                                     "bay_fan": 42.0, "raspberry_pi": 55.0})["state"],
                         "cold")
        self.assertEqual(hm.thermal({"heater_bed": 40.0})["state"], "warm")
        self.assertEqual(hm.thermal({"heater_bed": 39.9})["state"], "cold")
        self.assertEqual(hm.thermal({"chamber": 22.0})["state"], "cold")
        for nothing in (None, {}, {"extruder": 25.0}, "x"):
            t = hm.thermal(nothing)
            self.assertEqual((t["state"], t["bed"], t["chamber"]),
                             ("unknown", None, None))
            self.assertIn("cannot tell whether the printer was cold or warm",
                          t["text"])
        # no state ever puts a size on the shift
        for t in (warm, hm.thermal({}), hm.thermal({"heater_bed": 20.0})):
            self.assertNotRegex(t["text"], r"\d+(\.\d+)? (mm|count)")

    def test_coolstep_active_off_and_idle(self):
        r = analysed("v24_sgt_narrow")
        c = r["coolstep"]
        self.assertEqual((c["state"], c["by"], c["why"], c["semin"]),
                         ("active", "TMC autotune", None, 2))
        # tcoolthrs 156 on 0.9 degree motors: about 30 mm/s
        self.assertAlmostEqual(c["speed"], 12e6 * (0.4006 / 4 / 256) / 156, places=2)
        self.assertAlmostEqual(c["speed"], 30.1, places=1)
        self.assertTrue(c["affects_saving"])
        self.assertIn("acts from a motor speed of about 30 mm/s", c["text"])
        cool = [f for f in r["findings"] if f.get("topic") == "coolstep"]
        self.assertEqual([(f["level"], f["text"]) for f in cool], [("note", c["text"])])
        self.assertIn("saving a homing value changes how far the current is "
                      "lowered while printing", c["text"])
        # the sentence 0.40.2 stored with the run is gone
        stored = fixture("v24_sgt_narrow")[0]["meta_homing"]["x"]["findings"]
        self.assertTrue(any("CoolStep, which TMC autotune switches on" in f["text"]
                            for f in stored))
        self.assertFalse(any("CoolStep, which TMC autotune switches on" in f["text"]
                             for f in r["findings"]))
        self.assertEqual(len(r["findings"]), len(stored))
        # semin 0: off, an "ok" line, no warning about saving
        r = analysed("v24_sgt_narrow_accel2000")
        c = r["coolstep"]
        self.assertEqual((c["state"], c["by"], c["speed"], c["affects_saving"]),
                         ("off", None, None, False))
        cool = [f for f in r["findings"] if f.get("topic") == "coolstep"]
        self.assertEqual([(f["level"], f["text"]) for f in cool],
                         [("ok", "CoolStep is off for this motor (semin 0).")])
        self.assertFalse(any("lowered while printing" in f["text"]
                             or "CoolStep, which" in f["text"] for f in r["findings"]))
        # Voron 0.2: semin 2 on a TMC2209 in SpreadCycle cannot act
        for name in ("v02_x", "v02_y"):
            r = analysed(name)
            c = r["coolstep"]
            self.assertEqual((c["state"], c["by"], c["speed"], c["affects_saving"]),
                             ("idle", "TMC autotune", None, False))
            self.assertIn("runs in SpreadCycle", c["why"])
            cool = [f for f in r["findings"] if f.get("topic") == "coolstep"]
            self.assertEqual([f["level"] for f in cool], ["ok"])
            self.assertIn("but cannot act", cool[0]["text"])
            self.assertFalse(any("lowered while printing" in f["text"]
                                 for f in r["findings"]))
        # analysing twice changes nothing more
        fx, axis, meta = fixture("v24_sgt_narrow")
        once = hm.analyze(meta)[axis]
        again = hm.analyze({"temps": meta["temps"], "homing": {axis: once}})[axis]
        self.assertEqual(again["findings"], once["findings"])

    def test_coolstep_from_the_driver_snapshot_of_an_older_run(self):
        # a run stored by 0.40.2 has no driver_fields with the result, but
        # every run starts with a snapshot of the drivers' registers
        fx, axis, meta = fixture("v24_sgt_narrow")
        del meta["homing"][axis]["driver_fields"]
        fl = fx["driver_fields"]
        meta["drivers"] = {"stepper_x": {"section": fx["driver_section"], "registers": {
            "COOLCONF": {"raw": 0, "fields": {"semin": fl["semin"], "seimin": fl["seimin"],
                                              "sgt": fl["sgt"]}},
            "TCOOLTHRS": {"raw": 156, "fields": {"tcoolthrs": fl["tcoolthrs"]}},
            "THIGH": {"raw": 7, "fields": {"thigh": fl["thigh"]}},
            "GCONF": {"raw": 0, "fields": {"en_pwm_mode": fl["en_pwm_mode"]}},
            "CHOPCONF": {"raw": 0, "fields": {"mres": fl["mres"], "toff": fl["toff"]}}}}}
        c = hm.analyze(meta)[axis]["coolstep"]
        self.assertEqual((c["state"], c["by"]), ("active", "TMC autotune"))
        self.assertAlmostEqual(c["speed"], 30.1, places=1)
        self.assertEqual(hm.driver_fields_of(meta["homing"][axis], meta["drivers"]),
                         {"semin": 2, "seimin": 1, "tcoolthrs": 156, "thigh": 7,
                          "en_pwm_mode": 0, "mres": 4})

    def test_expect_covers_what_the_real_runs_took(self):
        took = {"v24_sgt_narrow": (20, 2.0), "v24_sgt_narrow_accel2000": (20, 2.0),
                "v02_x": (84, 7.7), "v02_y": (50, 4.4)}     # moves, minutes
        for name in RUNS:
            r = analysed(name)
            e = r["expect"]
            moves, minutes = took[name]
            self.assertEqual(len(r["trials"]), moves)
            self.assertEqual(e["moves_typical"], [20, 84])
            self.assertEqual(e["moves_max"], 160)
            self.assertEqual(e["moves_max"], hm.MAX_TRIALS)
            self.assertTrue(e["moves_typical"][0] <= moves <= e["moves_typical"][1])
            self.assertLess(moves, e["moves_max"])
            self.assertTrue(e["minutes"][0] <= minutes <= e["minutes"][1],
                            (name, e["minutes"]))
            self.assertGreater(e["minutes_max"], e["minutes"][1])
            self.assertNotIn("about 40", e["text"])
            self.assertNotIn("60 at most", e["text"])
        e = analysed("v02_x")["expect"]
        self.assertEqual((e["minutes"], e["minutes_max"]), ([2, 8], 15))
        self.assertEqual(
            e["text"],
            "Expect 20 to 84 trial moves (what the real runs so far took), about "
            "2 to 8 minutes with these settings. The test gives up after 160 "
            "moves (about 15 minutes) if no clear result comes out.")
        # the per-move time against the two runs that were timed (within 10 %)
        for moves, minutes, speed in ((84, 7.7, 50.0), (50, 4.4, 55.0)):
            e = hm.expect(speed, 10000.0, 60.0)
            early = hm.EARLY_SEEN
            est = ((moves - early) * e["seconds_per_move"]
                   + early * (2.0 + hm.MOVE_OVERHEAD_S)) / 60.0
            self.assertLess(abs(est - minutes) / minutes, 0.10, (moves, est))
        # other settings, other minutes; more repeats, said
        self.assertGreater(hm.expect(20.0, 3000.0, 150.0)["minutes"][1], 8)
        self.assertIn("Those runs made 3 repeats; with 5 expect more moves.",
                      hm.expect(50.0, 10000.0, 60.0, repeats=5)["text"])
        self.assertIsNone(hm.expect(None, None, None)["minutes"])

    def test_the_search_replays_every_real_run_within_its_bound(self):
        """Fed the stops the real printers gave, in order, the search asks
        for the same values, judges them the same and ends on the same
        window: the bound on trial moves cuts none of them short."""
        for name in RUNS:
            fx, axis, meta = fixture(name)
            h = meta["homing"][axis]
            real = h["trials"]
            asked = []

            def trial(value):
                t = real[len(asked)]
                asked.append(value)
                return t["kind"] != "none", t["delta_mm"]
            out = hm.Session(hm.scale_of(h), h["period_mm"], h["margin"], trial,
                             h["repeats"], name=h["field_name"]).run()
            self.assertEqual(asked, [t["value"] for t in real], name)
            self.assertEqual(len(out["trials"]), len(real))
            for got, t in zip(out["trials"], real):
                self.assertEqual([got[k] for k in ("n", "value", "kind", "why",
                                                   "reference", "delta_mm")],
                                 [t[k] for k in ("n", "value", "kind", "why",
                                                 "reference", "delta_mm")], name)
                # the stored stops are rounded to 0.0001 mm, and a chain of
                # them adds up: the last digit may differ
                if t["rel_mm"] is None:
                    self.assertIsNone(got["rel_mm"])
                else:
                    self.assertAlmostEqual(got["rel_mm"], t["rel_mm"], places=3)
            self.assertEqual((out["lower"], out["upper"], out["recommended"],
                              out["status"]),
                             (h["lower"], h["upper"], h["recommended"], h["status"]))
            self.assertLess(len(asked), hm.MAX_TRIALS)

    def test_the_search_never_makes_more_than_the_bound(self):
        # an axis whose upper edge gives way one count at a time: two good
        # stops, then a false trigger, for ever. Nothing but the bound ends it.
        sc = hm.scale_of(hm.SGTHRS)
        made = []

        def trial(value):
            made.append(value)
            if len(made) == 1:
                return True, -50.0              # the most sensitive value: early
            if value > 240:
                return True, -50.0
            return (True, -50.0) if len(made) % 3 == 0 else (True, 0.0)
        with self.assertRaises(hm.HomingError) as e:
            hm.Session(sc, 0.4, 3.0, trial).run()
        self.assertIn("gave up after 160 trial moves", str(e.exception))
        self.assertEqual(len(made), hm.MAX_TRIALS)
        self.assertEqual(hm.expect(50.0, 10000.0, 60.0)["moves_max"], len(made))
        # the same with eight repeats: the bound does not move
        made[:] = []
        with self.assertRaises(hm.HomingError):
            hm.Session(sc, 0.4, 3.0, trial, repeats=8).run()
        self.assertEqual(len(made), 160)

    def test_no_label_and_no_such_wording_anywhere(self):
        for name in RUNS:
            fx, axis, meta = fixture(name)
            r = hm.analyze(meta)[axis]
            self.assertEqual(r["label"], "")        # also where 0.40.2 stored one
            text = json.dumps(r).lower()
            self.assertNotIn("real printer", text)
            self.assertNotIn("not run on", text)
        self.assertEqual(fixture("v24_sgt_narrow")[0]["meta_homing"]["x"]["label"],
                         "not run on a real printer yet")
        doc = hm.__doc__.lower()
        self.assertNotIn("not run on a real printer", doc)
        self.assertNotIn("have not been run", doc)

    def test_an_old_result_without_temps_or_driver_fields_still_analyses(self):
        for name in RUNS:
            fx = fixture(name)[0]
            axis = sorted(fx["meta_homing"])[0]
            old = hm.analyze({"homing": fx["meta_homing"]})[axis]     # as 0.40.2 had it
            new = analysed(name)
            self.assertEqual(old["thermal"]["state"], "unknown")
            self.assertEqual((old["thermal"]["bed"], old["thermal"]["chamber"]),
                             (None, None))
            c = old["coolstep"]
            self.assertEqual((c["state"], c["speed"], c["by"]), ("unknown", None, None))
            self.assertIn("not stored with this run", c["why"])
            for k in ("grade", "margins", "beside", "repeat_mm", "headline",
                      "verdict", "expect", "bar"):
                self.assertEqual(old[k], new[k], (name, k))
            self.assertEqual(old["label"], "")
        # as little as a result can hold
        bare = {"axis": "x", "field_name": "SGT", "status": "narrow", "width": 0,
                "lower": -1, "upper": -1, "recommended": -1, "speed": 50.0}
        a = hm.analyze({"homing": {"x": bare}})["x"]
        self.assertEqual((a["grade"], a["beside"], a["repeat_mm"]), ("narrow", None, None))
        self.assertEqual(a["margins"], {"less": 0, "more": 0})
        self.assertEqual(a["coolstep"], None)
        self.assertNotIn("expect", a)
        self.assertEqual(a["headline"],
                         "X: SGT -1 is the one value that homed cleanly every time (narrow)")
        # a run that broke off keeps reporting, with the new keys it can have
        broke = {"axis": "x", "field_name": "SGT", "field": "sgt", "driver": "tmc5160",
                 "lo": -64, "hi": 63, "more": -1, "speed": 20.0, "trials": [],
                 "error": "the axis did not stop", "label": "not run on a real "
                 "printer yet"}
        a = hm.analyze({"homing": {"x": broke}})["x"]
        self.assertEqual((a["label"], a["moves"]), ("", 0))
        self.assertNotIn("grade", a)
        self.assertEqual(a["coolstep"]["state"], "unknown")
        # no window: nothing beside it, no margins
        sc, ax, r = search(hm.SGTHRS, 60, 80, 75)
        a = hm.analyze({"homing": {"y": dict(r, axis="y", field_name="SGTHRS", lo=0,
                                             hi=255, more=1, speed=40.0)}})["y"]
        self.assertEqual((a["grade"], a["margins"], a["beside"], a["repeat_mm"]),
                         ("none", None, None, None))


class Grades(unittest.TestCase):
    def res(self, lower, upper, more=1, **kw):
        width = abs(upper - lower)
        rec = lower + more * int(round(width / 3.0))
        return dict({"status": "narrow" if width < hm.NARROW else "ok", "width": width,
                     "values": width + 1, "lower": lower, "upper": upper,
                     "recommended": rec, "field_name": "SGTHRS", "axis": "x",
                     "speed": 40.0, "more": more}, **kw)

    def test_where_moderate_begins_and_ends(self):
        # narrow below 5 (Klipper's rule); moderate while the recommended
        # value has fewer than 5 counts to its nearer edge (MotionCal's own)
        self.assertEqual(hm.ROOM, 5)
        want = {0: "narrow", 4: "narrow", 5: "moderate", 10: "moderate",
                13: "moderate", 14: "comfortable", 32: "comfortable"}
        for width, word in sorted(want.items()):
            r = self.res(100, 100 + width)
            self.assertEqual(hm.grade(r)[0], word, width)
            m = hm.margins(r)
            self.assertEqual(m["less"] + m["more"], width)
            self.assertEqual(word == "comfortable", min(m.values()) >= 5 and width >= 5)
        # the other register direction counts the same way
        r = self.res(10, -4, more=-1)           # SGT: 10 least, -4 most sensitive
        self.assertEqual(r["recommended"], 5)
        self.assertEqual(hm.margins(r), {"less": 5, "more": 9})
        self.assertEqual(hm.grade(r)[0], "comfortable")
        self.assertIsNone(hm.margins({"status": "empty"}))

    def trials(self, *rows):
        return [{"n": i + 1, "value": v, "kind": k, "delta_mm": 0.0, "why": why,
                 "rel_mm": rel, "reference": False}
                for i, (v, k, rel, why) in enumerate(rows)]

    def narrow(self, beside_rows, original=None, period=0.4, more=1, lower=90,
               upper=90, above="early"):
        up = upper + more
        rows = [(up, above, None, "upper edge")] + [
            (upper, "end", 0.0, "upper edge, repeat")] * 3 + list(beside_rows)
        return self.res(lower, upper, more=more, trials=self.trials(*rows),
                        original=original, period_mm=period, margin=3.0)

    def test_beside_says_only_what_the_trials_show(self):
        # one period late, not the value in use: no "safer", no "set ..."
        b = hm.beside(self.narrow([(89, "late", 0.41, "lower edge, coarse")]))
        self.assertEqual((b["value"], b["is_original"], b["alternative"]),
                         (89, False, True))
        self.assertIn("89 reached the end and stopped 0.41 mm late, one motor step "
                      "period, in 1 of 1 tries.", b["text"])
        self.assertNotIn("safer", b["text"])
        self.assertNotIn("the value set", b["text"])
        self.assertIn("Neither value has much room: 90 homes with a single clean "
                      "touch but sits one count from values that trigger falsely, "
                      "and 89 stops one step period late.", b["text"])
        # nothing is claimed about the value above when it did not trigger
        # falsely in the trials
        b = hm.beside(self.narrow([(89, "late", 0.41, "lower edge, coarse")],
                                  above="end"))
        self.assertNotIn("sits one count from values that trigger falsely", b["text"])
        # two and a half periods: clicking, no "one step period", no advice
        b = hm.beside(self.narrow([(89, "late", 1.0, "lower edge, coarse")], original=89))
        self.assertAlmostEqual(b["periods"], 2.5)
        self.assertNotIn("one motor step period", b["text"])
        self.assertIn("stopped 1.00 mm late, about 2.5 motor step periods, in 1 of 1",
                      b["text"])
        self.assertIn("more than one click", b["text"])
        self.assertFalse(b["alternative"])
        self.assertNotIn("safer", b["text"])
        # never triggered: said, with the push; no lateness to report
        r = self.narrow([(89, "none", None, "lower edge, coarse")], original=89)
        b = hm.beside(r)
        self.assertEqual((b["late_mm"], b["periods"], b["kinds"]), (None, None, ["none"]))
        self.assertIn("89 (the value set when the test ran) was tried once: it "
                      "did not trigger at all (the motor pushed against the end "
                      "for the 3.0 mm the test allows).", b["text"])
        self.assertEqual(hm.headline(r), "X: SGTHRS 90 homes cleanly; 89 (set at "
                                         "test time) does not trigger (narrow)")
        # a value that triggered falsely itself is not called free of it
        b = hm.beside(self.narrow([(89, "early", None, "lower edge, coarse"),
                                   (89, "late", 0.4, "lower edge, coarse")]))
        self.assertNotIn("did not trigger falsely", b["text"])
        self.assertIn("triggered falsely before the end once", b["text"])
        # the period is not known: the lateness alone
        b = hm.beside(self.narrow([(89, "late", 0.41, "lower edge")], period=None))
        self.assertIsNone(b["periods"])
        self.assertIn("stopped 0.41 mm late in 1 of 1 tries", b["text"])
        self.assertNotIn("step period", b["text"])
        # two late stops of different size: the span, and the larger one kept
        b = hm.beside(self.narrow([(89, "late", 0.40, "lower edge"),
                                   (89, "late", 0.51, "lower edge, repeat")]))
        self.assertEqual((b["late_mm"], b["trials"]), (0.51, 2))
        self.assertIn("stopped 0.40 to 0.51 mm late, about one motor step period, "
                      "in 2 of 2 tries", b["text"])
        # the nearest value tried is not next to the window: said
        b = hm.beside(self.narrow([(86, "late", 0.4, "lower edge, coarse")]))
        self.assertEqual((b["value"], b["counts"], b["alternative"]), (86, 4, False))
        self.assertIn("The nearest less sensitive value that was tried is 86, 4 "
                      "counts from the window.", b["text"])
        # SGT counts the other way: the less sensitive side is the larger value
        b = hm.beside(self.narrow([(0, "late", 0.4, "lower edge, coarse")],
                                  more=-1, lower=-1, upper=-1, original=0))
        self.assertEqual((b["value"], b["is_original"]), (0, True))
        # only for a narrow window, and only with something tried below it
        self.assertIsNone(hm.beside(self.res(100, 120)))
        self.assertIsNone(hm.beside(self.narrow([])))

    def test_a_narrow_window_of_several_values(self):
        r = self.narrow([(86, "late", 0.4, "lower edge")], lower=87, upper=90)
        self.assertEqual(hm.grade(r)[0], "narrow")
        self.assertIn("Only 4 values in a row (87 to 90)", hm.grade(r)[1])
        self.assertEqual(hm.headline(r),
                         "X: SGTHRS 88 recommended (works from 87 to 90, narrow)")
        self.assertEqual(hm.beside(r)["value"], 86)

    def test_repeat_spread_counts_the_repeats_at_an_edge(self):
        r = self.narrow([(89, "late", 0.4, "lower edge, coarse"),
                         (90, "end", 0.0, "reference"),
                         (90, "end", 0.01, "lower edge, repeat"),
                         (90, "end", -0.01, "lower edge, repeat"),
                         (90, "end", 0.0, "lower edge, repeat")])
        mm, n = hm.repeat_spread(r)
        self.assertEqual(n, 6)              # the plain reference stop is left out
        self.assertAlmostEqual(mm, 0.0063, places=4)
        self.assertEqual(hm.repeat_spread(self.res(100, 120)), (None, 0))
        self.assertEqual(hm.repeat_spread({"status": "empty"}), (None, 0))


class RunCarriesTheNewFields(unittest.TestCase):
    """What a 0.40.3 run stores with its result, through the stand-in."""

    def setUp(self):
        self._hm = globals()["HomingMove"]
        self.made = []

    def tearDown(self):
        globals()["HomingMove"] = self._hm
        for m in self.made:
            m.close()

    def ml(self, *a, **kw):
        m = ML(*a, **kw)
        self.made.append(m)
        return m

    def test_result_and_console(self):
        live = {"semin": 2, "seimin": 1, "tcoolthrs": 156, "thigh": 7,
                "en_pwm_mode": 0, "tpwmthrs": 0xfffff, "mres": 4}
        ml = self.ml(voron24(), info(), model=(70, 62, 58), field="sgt", value=1,
                     live=live)
        res, meta, g = run_tune(ml)
        self.assertEqual(res["label"], "")
        self.assertEqual(res["driver_fields"], live)
        self.assertEqual(res["driver_clock"], 12000000.0)
        self.assertEqual(res["coolstep"]["state"], "active")
        self.assertEqual(res["expect"]["moves_max"], 160)
        self.assertLess(len(res["trials"]), res["expect"]["moves_max"])
        start = ml.msgs[0]
        self.assertIn(res["expect"]["text"], start)
        self.assertIn("Expect 20 to 84 trial moves (what the real runs so far took)",
                      start)
        # (note 13) 9 of 20 moves ran into the end on the Voron 2.4: "many"
        self.assertIn("Many trial moves run into the end of travel", start)
        self.assertNotIn("Most trial moves", start)
        self.assertNotIn("about 40", start)
        self.assertTrue(start.endswith("Keep the emergency stop in reach"))
        self.assertFalse(any("real printer" in m.lower() for m in ml.msgs))
        # the stored result analyses with the stored fields
        meta["temps"] = {"heater_bed": 61.0, "chamber": 41.5}
        a = hm.analyze(meta)["x"]
        self.assertEqual(a["coolstep"], res["coolstep"])
        self.assertEqual(a["expect"], res["expect"])
        self.assertEqual(a["thermal"]["state"], "warm")
        self.assertEqual(a["moves"], len(res["trials"]))
        cool = [f for f in a["findings"] if f.get("topic") == "coolstep"]
        self.assertEqual(len(cool), 1)
        # every state's line begins with the word, for the page
        for st in ({"semin": 0}, {"semin": 2, "tcoolthrs": 0}, live, {}):
            c = hm.coolstep_info({"driver": "tmc5160", "field": "sgt",
                                  "field_name": "SGT", "period_mm": 0.4,
                                  "driver_fields": st})
            self.assertTrue(c["text"].startswith("CoolStep "), c["text"])
            self.assertTrue(c["source"])

    def test_a_one_value_window_names_the_value_beside_it_on_the_console(self):
        # step 64 only: SGT -1 works, -2 triggers falsely, and 0 (the value
        # in use) stops on time twice and late once on this stand-in
        ml = self.ml(voron24(), info(steps=400), model=(64, 64, 40), field="sgt",
                     value=0)
        res, meta, g = run_tune(ml)
        self.assertEqual((res["lower"], res["upper"], res["original"]), (-1, -1, 0))
        b = hm.beside(res)
        self.assertEqual((b["value"], b["is_original"], b["kinds"]),
                         (0, True, ["end", "end", "late"]))
        self.assertEqual(
            b["text"], "0 (the value set when the test ran) was tried 3 times: it "
            "stopped at the end on time twice and stopped 0.54 mm late (about "
            "one motor step period) once. It did not trigger falsely in this "
            "test.")
        # judged on time twice: not put forward as a value to keep
        self.assertEqual((b["judged"], b["clicks"], b["alternative"]),
                         (3, 1, False))
        self.assertIn("sensorless homing X: SGT -1 is the one value that homed "
                      "cleanly every time (narrow). SGT -1 is the one value that "
                      "stopped at the end with a single clean touch every time",
                      ml.msgs[-2])
        self.assertNotIn("only value that works", ml.msgs[-2])
        self.assertEqual(ml.msgs[-1], "the value beside it: " + b["text"])
        self.assertEqual(ml.tmc.fields.vals["sgt"], 0)
        # a wide window: no such line
        ml = self.ml(voron02(), info(steps=400))
        run_tune(ml)
        self.assertFalse(any(m.startswith("the value beside it") for m in ml.msgs))


# ------------------------------------------------------------------ fix round
def old_run(name, run_id=None):
    """A run folder's two files as 0.40.2 stored them, from a fixture: (run
    id, meta, results). The meta holds the driver snapshot every run starts
    with; the results hold none of the 0.40.3 fields."""
    with open(os.path.join(FIXTURES, "homing_0402_%s.json" % name)) as f:
        fx = json.load(f)
    run_id = run_id or fx["run_id"]
    axis = sorted(fx["meta_homing"])[0]
    stepper = fx["meta_homing"][axis]["driver_stepper"]
    meta = {"run_id": run_id, "version": "0.40.2", "created": 1.0,
            "tests": ["drivers", "homing"], "done": ["drivers", "homing"],
            "warnings": [], "errors": [], "temps": dict(fx["temps"]),
            "homing": json.loads(json.dumps(fx["meta_homing"])),
            "drivers": {stepper: {"section": fx["driver_section"], "registers": {
                "ALL": {"raw": 0, "fields": dict(fx["driver_fields"])}}}}}
    homing = json.loads(json.dumps(fx["result"]))
    results = {"run_id": run_id, "analysis_version": "0.40.2",
               "experimental": {"homing": homing}, "errors": [],
               "summary": ["Driver %s (x): run_current 0.90 A" % stepper]
               + ["Sensorless homing " + h["headline"]
                  for _, h in sorted(homing.items())]}
    return run_id, meta, results


class FixRound(unittest.TestCase):
    """The findings of the independent review of 0.40.3 (review-hom.md)."""

    def setUp(self):
        self._hm = globals()["HomingMove"]
        self.made, self.dirs = [], []

    def tearDown(self):
        globals()["HomingMove"] = self._hm
        for m in self.made:
            m.close()
        for d in self.dirs:
            shutil.rmtree(d, ignore_errors=True)

    def narrow(self, rows, **kw):
        return Grades("test_where_moderate_begins_and_ends").narrow(rows, **kw)

    # -- 1: a stop that was never judged is not "on time"
    def test_1_the_voron_24_picture_moved_by_one_count(self):
        """The review's s2/wall.py: the same motor with the window one count
        over. The coarse grid of SGT then meets the value in use once in
        plain mode ("wall"), before it is judged late."""
        fx, axis, meta = fixture("v24_sgt_narrow")
        sc = hm.scale_of(hm.SGT)
        state = {"resid": 0.0}

        def trial(v):
            i = sc.index(v)
            if i >= 66:
                return True, -58.4              # false trigger
            over = 0.0 if i == 65 else 0.4006   # -2 clean, -1 and up a period late
            d = over - state["resid"]
            state["resid"] = over
            return True, d
        out = hm.Session(sc, 0.4006, 3.0, trial, 3, name="SGT").run()
        h = dict(meta["homing"][axis])
        h.update(out)
        h["original"] = -1
        r = hm.analyze(dict(meta, homing={axis: h}))[axis]
        self.assertEqual((r["lower"], r["upper"], r["recommended"]), (-2, -2, -2))
        b = r["beside"]
        self.assertEqual((b["value"], b["kinds"], b["trials"], b["judged"]),
                         (-1, ["wall", "late"], 2, 1))
        self.assertNotIn("on time", b["text"])
        self.assertTrue(b["text"].startswith(
            "-1 (the value set when the test ran) was tried twice: it reached "
            "the end once (not judged: that move only checked whether the value "
            "triggers before the end) and stopped 0.40 mm late (one motor step "
            "period) once. It did not trigger falsely in this test."), b["text"])
        # ... and gets what the real run got
        self.assertTrue(b["alternative"])
        self.assertIn("If it has been homing reliably for you it is the safer of "
                      "the two: -2 homes with a single clean touch but sits one "
                      "count from values that trigger falsely.", b["text"])
        self.assertEqual(r["headline"], "X: SGT -2 homes cleanly; -1 (set at test "
                                        "time) stops 0.40 mm late (narrow)")
        self.assertIn("is not always a failing value", r["verdict"])

    def test_1_judged_tries_decide(self):
        late = (89, "late", 0.41, "lower edge")
        wall = (89, "wall", None, "upper edge, coarse")
        # never judged: nothing is claimed either way
        b = hm.beside(self.narrow([wall], original=89))
        self.assertEqual((b["judged"], b["late_mm"], b["alternative"]),
                         (0, None, False))
        self.assertIn("89 (the value set when the test ran) was tried once: it "
                      "reached the end (not judged: that move only checked "
                      "whether the value triggers before the end).", b["text"])
        self.assertNotIn("on time", b["text"])
        r = self.narrow([wall], original=89)
        self.assertEqual(hm.headline(r), "X: SGTHRS 90 is the one value that homed "
                                         "cleanly every time (narrow)")
        self.assertNotIn("not always a failing value", hm.grade(r)[1])
        # judged on time once and late once: not put forward, wall or no wall
        for rows in ([wall, (89, "end", 0.0, "lower edge"), late],
                     [(89, "end", 0.0, "lower edge"), late]):
            b = hm.beside(self.narrow(rows, original=89))
            self.assertFalse(b["alternative"])
            self.assertIn("stopped at the end on time once", b["text"])
            self.assertNotIn("safer", b["text"])
        # two walls and two lates
        b = hm.beside(self.narrow([wall, wall, late, late], original=89))
        self.assertEqual((b["judged"], b["alternative"]), (2, True))
        self.assertIn("reached the end twice (not judged", b["text"])
        self.assertIn("stopped 0.41 mm late (one motor step period) twice",
                      b["text"])
        # the recommended value's own count speaks of reaching the end
        r = self.narrow([late])
        r["trials"].append({"n": 9, "value": 90, "kind": "late", "rel_mm": 0.5,
                            "delta_mm": 0.5, "why": "upper edge, repeat",
                            "reference": False})
        self.assertIn("(3 of its 4 tries reached the end and were not judged "
                      "late)", hm.grade(r)[1])
        self.assertNotIn("on time", hm.grade(r)[1])

    # -- 2: results stored by an earlier version
    def test_2_an_old_stored_result_is_worked_out_again_when_read(self):
        rid, meta, res = old_run("v24_sgt_narrow")
        old = res["experimental"]["homing"]["x"]
        self.assertFalse(hm.is_current(old))
        self.assertEqual(old["headline"],
                         "X: SGT -1 is the only value that works (narrow)")
        self.assertTrue(old["verdict"].startswith("Only one value works."))
        self.assertEqual(old["label"], "not run on a real printer yet")
        m0, r0 = json.dumps(meta, sort_keys=True), json.dumps(res, sort_keys=True)
        out = hm.refresh(meta, res)
        # neither argument is changed
        self.assertEqual(json.dumps(meta, sort_keys=True), m0)
        self.assertEqual(json.dumps(res, sort_keys=True), r0)
        new = out["experimental"]["homing"]["x"]
        self.assertTrue(hm.is_current(new))
        self.assertEqual(new, hm.analyze(meta)["x"])
        self.assertEqual((new["grade"], new["label"]), ("narrow", ""))
        self.assertEqual(new["margins"], {"less": 0, "more": 0})
        self.assertEqual((new["beside"]["value"], new["beside"]["alternative"]),
                         (0, True))
        self.assertEqual(new["thermal"]["state"], "cold")
        # CoolStep from the driver snapshot of the run
        self.assertEqual(new["coolstep"]["state"], "active")
        self.assertFalse(any("CoolStep, which TMC autotune switches on" in f["text"]
                             for f in new["findings"]))
        self.assertNotIn("only value that works", json.dumps(out))
        self.assertNotIn("Only one value works", json.dumps(out))
        # the summary line History prints, in the place of the old one
        self.assertEqual(out["summary"], [
            res["summary"][0],
            "Sensorless homing X: SGT -1 homes cleanly; 0 (set at test time) "
            "stops 0.40 mm late (narrow)"])
        self.assertEqual(out["analysis_version"], "0.40.2")     # the rest stays
        # a result that has the fields is left alone
        self.assertIsNone(hm.refresh(meta, out))
        # the other three real runs
        for name, grade in (("v24_sgt_narrow_accel2000", "narrow"),
                            ("v02_x", "moderate"), ("v02_y", "comfortable")):
            rid, meta, res = old_run(name)
            out = hm.refresh(meta, res)
            ax = sorted(meta["homing"])[0]
            new = out["experimental"]["homing"][ax]
            self.assertEqual(new["grade"], grade, name)
            self.assertEqual(out["summary"][-1], "Sensorless homing " + new["headline"])
            self.assertIn(grade, out["summary"][-1])
            self.assertFalse(any("usually widens" in f["text"]
                                 for f in new["findings"]), name)

    def test_2_what_cannot_be_worked_out_again_is_shown_as_stored(self):
        rid, meta, res = old_run("v24_sgt_narrow")
        self.assertIsNone(hm.refresh(None, res))
        self.assertIsNone(hm.refresh({}, res))                  # no meta.json
        self.assertIsNone(hm.refresh(dict(meta, homing=None), res))
        self.assertIsNone(hm.refresh(meta, None))
        self.assertIsNone(hm.refresh(meta, {"experimental": None}))
        # a run without a homing part in its results and no failed analysis
        self.assertIsNone(hm.refresh(meta, {"experimental": {"tune": {}}}))
        # the analysis fails: None, and nothing is raised
        import logging
        logging.disable(logging.CRITICAL)
        try:
            bad = {"axis": "x", "field_name": "SGT", "status": "ok",
                   "width": "wide", "recommended": 1}
            with self.assertRaises(TypeError):
                hm.analyze({"homing": {"x": bad}})
            self.assertIsNone(hm.refresh(dict(meta, homing={"x": bad}), res))
            self.assertIsNone(hm.refresh(dict(meta, homing={"x": "?"}), res))
        finally:
            logging.disable(logging.NOTSET)

    def store(self, *names):
        from motioncal import rundata
        data = tempfile.mkdtemp()
        self.dirs.append(data)
        ids = []
        for i, name in enumerate(names):
            rid, meta, res = old_run(name, "20261222-19240%d" % i)
            d = os.path.join(data, "runs", rid)
            os.makedirs(d)
            for n, obj in (("meta.json", meta), ("results.json", res)):
                with open(os.path.join(d, n), "w") as f:
                    json.dump(obj, f)
            ids.append(rid)
        return rundata.RunStore(data, None), data, ids

    def files(self, data):
        out = {}
        for root, _, names in os.walk(data):
            for n in names:
                with open(os.path.join(root, n), "rb") as f:
                    out[os.path.join(root, n)] = f.read()
        return out

    def test_2_the_page_and_history_get_the_new_result(self):
        st, data, ids = self.store("v24_sgt_narrow", "v02_x")
        before = self.files(data)
        runs_ = {e["id"]: e for e in st.list()["runs"]}
        self.assertEqual(
            runs_[ids[0]]["summary"][-1],
            "Sensorless homing X: SGT -1 homes cleanly; 0 (set at test time) "
            "stops 0.40 mm late (narrow)")
        self.assertEqual(
            runs_[ids[1]]["summary"][-1],
            "Sensorless homing X: SGTHRS 127 recommended (works from 124 to 134, "
            "moderate)")
        d = st.read(ids[0])
        h = d["results"]["experimental"]["homing"]["x"]
        self.assertEqual((h["grade"], h["label"], h["beside"]["value"]),
                         ("narrow", "", 0))
        self.assertEqual(h["coolstep"]["state"], "active")
        self.assertEqual(h["thermal"]["state"], "cold")
        self.assertEqual(d["results"]["summary"], runs_[ids[0]]["summary"])
        self.assertNotIn("drivers", d["meta"])      # still dropped for the page
        self.assertEqual(st.read(ids[1])["results"]["experimental"]["homing"]["x"]
                         ["grade"], "moderate")
        # nothing was written into the run folders
        self.assertEqual(self.files(data), before)
        # the analysis failing leaves the stored result and its line
        real = hm.analyze
        hm.analyze = lambda meta: 1 / 0
        import logging
        logging.disable(logging.CRITICAL)
        try:
            from motioncal import rundata
            again = rundata.RunStore(data, None)
            d = again.read(ids[0])
            self.assertEqual(d["results"]["experimental"]["homing"]["x"]["headline"],
                             "X: SGT -1 is the only value that works (narrow)")
            self.assertEqual(again.list()["runs"][-1]["summary"][-1],
                             "Sensorless homing X: SGT -1 is the only value that "
                             "works (narrow)")
        finally:
            hm.analyze = real
            logging.disable(logging.NOTSET)

    # -- 3
    def test_3_no_excuse_for_a_value_that_clicked_more_than_once(self):
        fx, axis, meta = fixture("v24_sgt_narrow")
        t = [x for x in meta["homing"][axis]["trials"] if x["value"] == 0]
        self.assertEqual(len(t), 1)
        t[0]["rel_mm"] = 0.93               # 2.3 periods
        r = hm.analyze(meta)[axis]
        self.assertFalse(r["beside"]["alternative"])
        self.assertIn("more than one click", r["beside"]["text"])
        self.assertNotIn("not always a failing value", r["verdict"])
        self.assertNotIn("The value beside it", r["verdict"])
        # the real run keeps the sentence
        self.assertIn("that is not always a failing value",
                      analysed("v24_sgt_narrow")["verdict"])

    # -- 4
    def test_4_one_click_up_to_one_and_a_half_periods(self):
        self.assertEqual(hm.ONE_PERIOD, (0.8, 1.5))
        self.assertEqual([hm.clicks(p) for p in (0.6, 0.99, 1.25, 1.49, 1.5, 2.3,
                                                 2.5, None)],
                         [1, 1, 1, 1, 2, 2, 3, None])
        want = {0.30: ("0.75 of a motor step period", False),
                0.32: ("about one motor step period", True),
                0.40: ("one motor step period", True),
                0.50: ("about one motor step period", True),
                0.52: ("about one motor step period", True),
                0.53: ("about one motor step period", True),
                0.596: ("about one motor step period", True),
                0.60: ("about 1.5 motor step periods", False),
                0.80: ("about 2 motor step periods", False),
                0.93: ("about 2.3 motor step periods", False)}
        for mm, (words, alt) in sorted(want.items()):
            b = hm.beside(self.narrow([(89, "late", mm, "lower edge")], original=89))
            self.assertIn("stopped %.2f mm late, %s, in 1 of 1 tries" % (mm, words),
                          b["text"], mm)
            self.assertEqual(b["alternative"], alt, mm)
            self.assertEqual("safer of the two" in b["text"], alt, mm)
            self.assertEqual("more than one click" in b["text"], mm >= 0.6, mm)
            self.assertEqual(b["clicks"] >= 2, mm >= 0.6, mm)
        # the real run that sat 0.02 mm from the old edge of the band
        fx, axis, meta = fixture("v24_sgt_narrow_accel2000")
        late = [t for t in meta["homing"][axis]["trials"] if t["kind"] == "late"]
        self.assertEqual([t["rel_mm"] for t in late], [0.4999])
        for mm in (0.4999, 0.52, 0.53, 0.59):
            late[0]["rel_mm"] = mm
            b = hm.analyze(meta)[axis]["beside"]
            self.assertTrue(b["alternative"], mm)
            self.assertIn("about one motor step period", b["text"])
            self.assertIn("safer of the two", b["text"])
        # that the band is MotionCal's own choice is said where it is defined
        import inspect
        src = inspect.getsource(hm)
        at = src.index("ONE_PERIOD = (0.8, 1.5)")
        self.assertIn("MotionCal's own choice", src[at - 600:at])

    # -- 5
    def test_5_a_faster_speed_may_widen_the_window(self):
        for hs in (35.0, 70.0):             # 1.75 and 3.5 times the start point
            s = voron02()
            s["stepper_x"]["homing_speed"] = hs
            texts = [f["text"] for f in hm.findings(hm.axis_plan(s, info(steps=400), "x"))]
            line = [t for t in texts if t.startswith("The homing speed")]
            self.assertEqual(len(line), 1)
            self.assertIn("Klipper's documentation says a faster homing speed may "
                          "widen the working window", line[0])
            self.assertNotIn("usually", " ".join(texts))
        # the line stored with a run of 0.40.2 reads the same after analysis
        fx, axis, meta = fixture("v24_sgt_narrow")
        self.assertTrue(any("usually widens" in f["text"]
                            for f in meta["homing"][axis]["findings"]))
        r = hm.analyze(meta)[axis]
        self.assertFalse(any("usually" in f["text"] for f in r["findings"]))
        self.assertTrue(any("may widen the working window" in f["text"]
                            for f in r["findings"]))
        self.assertNotIn("usually", r["verdict"])

    # -- 7
    def test_7_the_real_runs_took_20_to_84_moves(self):
        self.assertEqual(hm.MOVES_SEEN, (20, 84))
        self.assertEqual(sorted(len(fixture(n)[2]["homing"][fixture(n)[1]]["trials"])
                                for n in RUNS), [20, 20, 50, 84])
        self.assertNotIn("85", hm.expect(50.0, 10000.0, 60.0)["text"])

    # -- 10
    def test_10_a_value_measured_at_another_speed_is_refused(self):
        ml = ML(voron02(), info(steps=400))         # homes at 40 mm/s
        self.made.append(ml)
        with self.assertRaises(Err) as e:
            hm.apply(ml, Gcmd("MOTIONCAL_HOMING_APPLY AXIS=X VALUE=87 TESTED_AT=75 "
                              "QUEUE=1 REQ=r1"))
        self.assertIn("tested at 75 mm/s, but the printer homes at 40 mm/s: the "
                      "sensitivity that works changes with speed", str(e.exception))
        self.assertIn("nothing changed", str(e.exception))
        self.assertEqual(ml.tmc.fields.vals["sgthrs"], 90)
        self.assertEqual(cfgsave.pending_load(ml.data_dir), [])
        self.assertFalse(cfgsave.load(ml.data_dir))
        self.assertEqual(ml.cfg.sets, [])
        with self.assertRaises(Err):
            hm.apply(ml, Gcmd("MOTIONCAL_HOMING_APPLY AXIS=X VALUE=87 TESTED_AT=75 "
                              "SAVE=1"))
        self.assertEqual(ml.tmc.fields.vals["sgthrs"], 90)
        # measured at the speed the printer homes with: applied
        hm.apply(ml, Gcmd("MOTIONCAL_HOMING_APPLY AXIS=X VALUE=87 TESTED_AT=40.0 "
                          "QUEUE=1 REQ=r2"))
        self.assertEqual(ml.tmc.fields.vals["sgthrs"], 87)
        # the dashboard may send it
        self.assertIn("TESTED_AT", webapi.COMMANDS["homing_apply"][1])
        self.assertTrue(webapi.safe_value("TESTED_AT", "75"))
        self.assertTrue(webapi.safe_value("TESTED_AT", "62.5"))

    # -- 11
    def test_11_a_run_that_never_came_to_its_end(self):
        fx, axis, meta = fixture("v24_sgt_narrow")
        h = meta["homing"][axis]
        for k in ("status", "upper", "lower", "recommended", "width", "values",
                  "counts"):
            h.pop(k, None)
        h["trials"] = h["trials"][:10]          # the meta is saved every 5 trials
        self.assertNotIn("error", h)
        r = hm.analyze(meta)[axis]              # KeyError 'width' until 0.40.3
        self.assertTrue(r["error"].startswith("the test broke off before it "
                                              "finished"))
        self.assertTrue(r["broke_off"])
        self.assertEqual(r["moves"], 10)
        self.assertEqual(r["headline"], "X: stopped: " + hm.BROKE_OFF)
        for k in ("grade", "verdict", "margins", "beside", "bar"):
            self.assertNotIn(k, r)
        self.assertEqual((r["label"], r["thermal"]["state"]), ("", "cold"))
        self.assertEqual(hm.grade(h), ("none", hm.BROKE_OFF[0].upper()
                                       + hm.BROKE_OFF[1:] + "."))
        # as 0.40.2 left such a run: no homing part, the error in its place
        rid, meta2, res = old_run("v24_sgt_narrow")
        meta2["homing"] = {axis: h}
        res["experimental"] = {"errors": ["homing: 'width'"]}
        res["summary"] = res["summary"][:1]
        out = hm.refresh(meta2, res)
        self.assertEqual(out["experimental"]["homing"][axis]["error"], hm.BROKE_OFF)
        self.assertNotIn("errors", out["experimental"])
        self.assertEqual(out["summary"][-1],
                         "Sensorless homing X: stopped: " + hm.BROKE_OFF)
        # a result that ended with a reason keeps its own
        h2 = dict(h, error="stopped from the dashboard before it finished")
        r = hm.analyze(dict(meta, homing={axis: h2}))[axis]
        self.assertEqual(r["error"], "stopped from the dashboard before it finished")
        self.assertNotIn("broke_off", r)

    # -- 17
    def test_17_degrees(self):
        t = hm.thermal({"heater_bed": 39.9, "chamber": 34.96})
        self.assertEqual(t["state"], "cold")
        # a reading is not rounded across the limit it is judged by
        self.assertIn("(bed 39.9 \u00b0C, chamber 35.0 \u00b0C)", t["text"])
        self.assertIn("(bed 24 \u00b0C)", hm.thermal({"heater_bed": 24.1})["text"])

    # -- 21
    def test_21_a_window_at_the_top_of_the_scale(self):
        sc = hm.scale_of(hm.SGTHRS)
        state = {"resid": 0.0}

        def trial(v):
            over = 0.0 if sc.index(v) == 255 else 0.4
            d = over - state["resid"]
            state["resid"] = over
            return True, d
        out = hm.Session(sc, 0.4, 3.0, trial, 3, name="SGTHRS").run()
        h = dict({"axis": "x", "field": "sgthrs", "field_name": "SGTHRS", "lo": 0,
                  "hi": 255, "more": 1, "period_mm": 0.4, "margin": 3.0,
                  "speed": 50.0, "accel": 10000.0, "distance": 60.0,
                  "driver": "tmc2209", "driver_stepper": "stepper_x",
                  "original": 254}, **out)
        r = hm.analyze({"homing": {"x": h}})["x"]
        self.assertEqual((r["lower"], r["upper"]), (255, 255))
        self.assertFalse(any(t["kind"] == "early" for t in r["trials"]))
        b = r["beside"]
        self.assertEqual((b["value"], b["alternative"]), (254, True))
        self.assertNotIn("values that trigger", b["text"])
        self.assertNotIn("safer", b["text"])
        self.assertTrue(b["text"].endswith(
            "255 homes with a single clean touch, and no value triggered falsely "
            "in this test. If 254 has been homing reliably for you, a stop one "
            "step period late is no reason by itself to change it."), b["text"])
        # not the value in use
        b = hm.analyze({"homing": {"x": dict(h, original=100)}})["x"]["beside"]
        self.assertTrue(b["text"].endswith(
            "255 homes with a single clean touch, and no value triggered falsely "
            "in this test; 254 stops one step period late."), b["text"])


class StartPlaces(unittest.TestCase):
    """0.42.0: where the other axis is parked (PARK) and where the tuned one
    starts (DIST without the 10 mm minimum, START)."""

    setUp, tearDown, ml = Runner.setUp, Runner.tearDown, Runner.ml

    def v02(self, axis="y", kin="corexy", **kw):
        return self.ml(voron02(), info(kin=kin, steps=400), axis=axis, **kw)

    def go(self, ml, opts, axis="Y"):
        return run_tune(ml, "MOTIONCAL_TUNE_HOMING AXIS=%s %s CONFIRM=1" % (axis, opts))[0]

    def test_nothing_entered_is_as_before(self):
        ml = self.v02()
        res = self.go(ml, "")
        self.assertEqual(ml.th.others_moved, 0)
        self.assertEqual((res["park_axis"], res["park"], res["park_set"]), ("x", 60.0, False))
        self.assertEqual((res["distance"], res["start"]), (60.0, 60.0))
        self.assertEqual(hm.headline(res), "Y: SGTHRS 87 recommended (works from 70 "
                                           "to 120, comfortable)")
        self.assertFalse(any("parked" in m and "check: " not in m for m in ml.msgs), ml.msgs)
        p = hm.analyze({"homing": {"y": res}})["y"]["place"]
        self.assertEqual(p["short"], "X at 60, Y from 60")
        self.assertIn("X parked at 60 (the middle of its travel)", p["text"])
        self.assertIsNone(p["short_run"])

    def test_every_trial_and_repeat_uses_the_parking_position(self):
        # near X's end this Y needs another value than with X in the middle
        ml = self.v02()
        ml.world.model_at = lambda x: (120, 70, 55) if x < 100 else (90, 40, 25)
        res = self.go(ml, "PARK=115 DIST=5")
        self.assertEqual((res["upper"], res["lower"], res["recommended"]), (90, 40, 57))
        trials = [p for p in ml.th.path if p[0] == "trial"]
        self.assertEqual(len(trials), len(res["trials"]))
        self.assertEqual(set(round(p[1], 6) for p in trials), {115.0})
        self.assertEqual(set(round(p[2], 6) for p in trials), {112.0})   # 115 less the margin
        self.assertEqual(sum(1 for t in res["trials"] if t["value"] == 57), 3)
        self.assertEqual(sum(1 for t in res["trials"] if "recommended" in t["why"]), 3)
        self.assertGreater(res["counts"]["early"], 5)
        self.assertEqual(ml.world.crashes, 0)
        # stored, and said wherever the result is read
        self.assertEqual((res["park"], res["park_set"], res["start"], res["distance"]),
                         (115.0, True, 115.0, 5.0))
        h = hm.analyze({"homing": {"y": res}})["y"]
        self.assertIn(", with X at 115", h["headline"])
        self.assertIn("Found with X parked at 115 (5 mm from the nearer end", h["place"]["text"])
        self.assertIn("started at Y 115, 5 mm before the end", h["place"]["text"])
        self.assertIn("If your homing leaves X somewhere else", h["place"]["advice"])
        self.assertIn("only 5 mm long", h["place"]["short_run"])
        said = " ".join(ml.msgs)
        self.assertIn("with X parked at 115", said)
        self.assertIn("only 5 mm long", said)

    def test_the_way_out_and_back(self):
        ml = self.v02()
        self.go(ml, "PARK=115 DIST=5")
        path = ml.th.path
        # out: X alone while Y is mid-travel, then Y; from then on X stays
        self.assertEqual(path[:2], [("move", 115.0, 60.0), ("move", 115.0, 115.0)])
        i = [n for n, p in enumerate(path) if p[0] == "trial"][-1]
        # back: Y off its end first, further than the short start, then X,
        # and only then the homing, each axis from where it always was homed
        self.assertEqual(path[i + 1:], [
            ("move", 115.0, 60.0), ("move", 60.0, 60.0), ("g28 Y", 60.0, 60.0),
            ("move", 60.0, 60.0), ("g28 X", 60.0, 60.0), ("move", 60.0, 60.0)])
        self.assertEqual(ml.rehomes, [(90, True)])
        self.assertEqual(ml.th.homed, "xyz")

    def test_the_homing_position_of_the_run_is_kept_apart(self):
        # X= still says where the run stands before and after; PARK only the trials
        ml = self.v02()
        g = Gcmd("MOTIONCAL_TUNE_HOMING AXIS=Y X=40 PARK=5 CONFIRM=1")
        res = ml._execute(g, ["homing"])
        self.assertEqual(set(p[1] for p in ml.th.path if p[0] == "trial"), {5.0})
        self.assertEqual(ml.th.path[-1][1], 40.0)
        ml = self.v02()
        res = ml._execute(Gcmd("MOTIONCAL_TUNE_HOMING AXIS=Y X=40 CONFIRM=1"), ["homing"])
        self.assertEqual((res["park"], res["park_set"]), (40.0, False))
        self.assertEqual(set(p[1] for p in ml.th.path if p[0] == "trial"), {40.0})

    def test_cartesian_goes_back_and_homes_one_axis(self):
        ml = self.v02(kin="cartesian")
        res = self.go(ml, "PARK=0")
        self.assertEqual(ml.th.path[-3:], [("move", 60.0, 60.0), ("g28 Y", 60.0, 60.0),
                                           ("move", 60.0, 60.0)])
        self.assertEqual(res["rehomed"], "Y")
        self.assertIsNone(hm.place(res)["advice"])

    def test_stop_failure_and_a_failed_closing_home(self):
        for kin in ("corexy", "cartesian"):
            ml = self.v02(kin=kin)
            ml.stop_after = 7
            meta = {"errors": [], "warnings": []}
            with self.assertRaises(webapi.Stopped):
                hm.tune(ml, Gcmd("MOTIONCAL_TUNE_HOMING AXIS=Y PARK=115 DIST=5"),
                        "/nowhere", ml.center, meta)
            h = meta["homing"]["y"]
            self.assertEqual(ml.th.path[-1][0], "trial")    # no motion after the stop
            self.assertEqual(ml.rehomes, [])
            self.assertEqual(ml.tmc.fields.vals["sgthrs"], 90)
            # 0.44.1 (audit S2 S4): Cartesian too: Y is no longer homed
            self.assertEqual(ml.th.homed, "z" if kin == "corexy" else "xz")
            self.assertIn("Tested with X parked at 115", hm.place(h)["text"])
            if kin == "corexy":
                self.assertIn("to the middle of both axes by hand", h["after"])
        # stopped before the first trial: nothing has moved, X is not parked yet
        ml = self.v02()
        ml.stop_after = 0
        with self.assertRaises(webapi.Stopped):
            self.go(ml, "PARK=115 DIST=5")
        self.assertEqual((ml.th.path, ml.th.homed), ([], "xyz"))
        # a trial that breaks: no guess, no further motion
        ml = self.v02()
        ml.break_move = 5
        with self.assertRaises(Err):
            self.go(ml, "PARK=115 DIST=5")
        self.assertEqual((ml.th.homed, ml.rehomes), ("z", []))
        self.assertEqual(ml.th.path[-1][:2], ("move", 115.0))
        # the closing home fails: X is away from its end by then
        ml = self.v02()
        ml.refuse_g28 = True
        res = self.go(ml, "PARK=115 DIST=5")
        self.assertIs(res["rehomed"], False)
        self.assertEqual(ml.th.path[-1], ("move", 60.0, 60.0))
        self.assertEqual(ml.th.homed, "z")

    def test_the_shortest_start(self):
        # 1 mm counts as "at the end", 4 periods of 0.4 mm, 0.125 mm to get to speed
        self.assertAlmostEqual(hm.least_start(0.4, 50.0, 10000.0, 3.0), 2.8)
        self.assertLess(hm.least_start(0.8, 50.0, 3000.0, 3.2), 5.0)
        # a slow start needs more, never more than the old minimum
        self.assertAlmostEqual(hm.least_start(0.4, 50.0, 500.0, 3.0), 5.1)
        self.assertEqual(hm.least_start(0.4, 100.0, 500.0, 3.0), 10.0)
        # where the margin is shorter than the slowing down, the start makes up for it
        self.assertAlmostEqual(hm.least_start(0.4, 60.0, 1000.0, 1.0), 1.0 + 1.6 + 2.6)
        # at that start a false trigger is told from the end, homing either way
        for end in (120.0, 0.0):
            s = voron02()
            s["stepper_y"].update(position_endstop=end)
            ml = self.ml(s, info(steps=400), axis="y")
            res = self.go(ml, "DIST=2.8")
            self.assertEqual((res["upper"], res["lower"]), (120, 70))
            self.assertAlmostEqual(res["start"], abs(end - 2.8))
            self.assertEqual(ml.world.crashes, 0)

    def test_a_false_trigger_close_to_the_end_is_not_the_end(self):
        """From a short start a value that triggers after 2 mm stops inside
        the last millimetre and looks like the end. The next stop is then
        short of it: the test ends and says to start further away."""
        class Early(World):
            after = 2.0

            def homing(self, start, target, value):
                gap = (self.wall - self.free(start)) * self.sign
                if self.sc.index(value) > 120 and self.after < gap:
                    self.homing_moves += 1
                    return start + self.sign * self.after, True
                return World.homing(self, start, target, value)
        for dist, after, ok in (("2.8", 2.0, False), ("5", 4.5, False),
                                ("10", 2.0, True)):
            ml = self.ml(voron02(), info(kin="corexy", steps=400), axis="y")
            ml.world.__class__ = Early
            ml.world.after, ml.world.false_above = after, 256
            res = run_tune(ml, "MOTIONCAL_TUNE_HOMING AXIS=Y DIST=%s "
                           "CONFIRM=1" % dist)[0]
            if ok:
                self.assertEqual((res["lower"], res["upper"]), (70, 120))
            else:
                self.assertIsNone(res.get("recommended"))
                self.assertIn("start further from the end", res["error"])

    def test_start_as_a_coordinate(self):
        res = self.go(self.v02(), "START=115")
        self.assertEqual((res["distance"], res["start"]), (5.0, 115.0))
        s = voron02()
        s["stepper_y"].update(position_endstop=0.0)
        res = self.go(self.ml(s, info(steps=400), axis="y"), "START=30")
        self.assertEqual((res["distance"], res["start"]), (30.0, 30.0))

    def test_refusals_say_why_before_anything_moves(self):
        for opts, words in (
                ("DIST=2", "at least 2.7 mm is needed here (Y 117.3)"),
                ("START=119", "would start 1 mm before the end of travel"),
                ("START=121", "START must be a position on Y from 0 to 120"),
                ("DIST=5 START=115", "give one of them"),
                ("DIST=nan", "at least"),
                ("DIST=118", "at most 115 mm is possible"),
                ("PARK=121", "PARK must be a position on X from 0 to 120"),
                ("PARK=-1", "where X stands while Y is tuned"),
                ("PARK=nan", "PARK must be")):
            ml = self.v02()
            line = "MOTIONCAL_TUNE_HOMING AXIS=Y %s CONFIRM=1" % opts
            with self.assertRaises(hm.HomingError) as e:
                run_tune(ml, line)
            self.assertIn(words, str(e.exception), opts)
            with self.assertRaises(Err) as e:           # the command: no run begins
                hm.command(ml, Gcmd(line))
            self.assertIn("nothing was started", str(e.exception))
            self.assertIsNone(ml.executed)
            self.assertEqual(ml.th.events, [])

    def test_what_the_form_is_told(self):
        p = hm.live_plan(self.v02(), "y")
        self.assertEqual((p["other"], p["other_min"], p["other_max"]), ("x", 0.0, 120.0))
        self.assertEqual((p["usual_distance"], p["usual_margin"], p["start_cap"]),
                         (60.0, 3.0, 10.0))
        self.assertAlmostEqual(p["start_base"], 2.6)
        self.assertIn("PARK", webapi.COMMANDS["tune_homing"][1])
        self.assertIn("START", webapi.COMMANDS["tune_homing"][1])
        notes = [f["text"] for f in hm.findings(p) if f["text"].startswith("A value fits")]
        self.assertIn("if your homing moves Y while X is near an end, tune Y with X "
                      "parked there, or let your homing move X to the middle first",
                      notes[0])

    def test_without_confirm_the_parking_move_is_announced(self):
        ml = self.v02()
        hm.command(ml, Gcmd("MOTIONCAL_TUNE_HOMING AXIS=Y PARK=115 DIST=5"))
        self.assertIn("X is moved to 115 first", ml.msgs[-1])
        self.assertIsNone(ml.executed)

    def test_a_result_stored_before_has_no_place(self):
        h = analysed("v02_y")
        self.assertNotIn("place", h)
        self.assertNotIn(", with X", h["headline"])
        self.assertIsNone(hm.place({"axis": "y", "distance": 60.0}))


if __name__ == "__main__":
    unittest.main()
