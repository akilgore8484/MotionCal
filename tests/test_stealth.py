"""StealthChop self-tuning (0.40.0): the planning, the judging, the driver
limits, and the whole test against a pretend driver that tunes the way the
datasheets describe (the gradient moves 1 per 8 full steps while the motor
turns; switching pwm_autograd off puts it back to the configured value).

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import math
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from motioncal import cfgsave, exp_stealth as es          # noqa: E402


def step_dist(rotation_distance, full_steps, microsteps, gear=1.0):
    return rotation_distance / (full_steps * microsteps * gear)


class Planning(unittest.TestCase):
    def test_at1_time_is_the_datasheet_figure(self):
        # 2^20 + 2*2^18 clock cycles: "<= 130 ms" on the 12 MHz internal clock
        self.assertEqual(es.AT1_CLOCKS, 1572864)
        self.assertAlmostEqual(es.at1_seconds(12e6), 0.131, places=3)
        self.assertGreater(es.at1_hold(12e6), 2 * 0.131)

    def test_voron_24_z(self):
        # rotation_distance 40, gear_ratio 80:16, 200 steps: 8 mm per motor turn
        sd = step_dist(40., 200, 16, 5.)
        p = es.plan(sd, 16, 200, speed_cap=15., room_mm=235., accel=350.)
        self.assertAlmostEqual(p["rev_mm"], 8.0)
        self.assertAlmostEqual(p["fullstep_mm"], 0.04)
        self.assertAlmostEqual(p["speed"], 15.0)            # held by max_z_velocity
        self.assertAlmostEqual(p["rpm"], 112.5)
        self.assertAlmostEqual(p["cruise_fullsteps"], 600.)
        self.assertAlmostEqual(p["cruise_mm"], 24.0)
        self.assertTrue(any("axis speed limit" in n for n in p["notes"]))
        self.assertTrue(60 <= p["rpm"] <= 300)

    def test_mercury_z_leadscrew(self):
        # rotation_distance 2: 2 mm per turn, 100 full steps per mm
        sd = step_dist(2., 200, 32)
        p = es.plan(sd, 32, 200, speed_cap=15., room_mm=200., accel=350.)
        self.assertAlmostEqual(p["rpm"], es.RPM_TARGET, places=3)
        self.assertAlmostEqual(p["speed"], es.RPM_TARGET / 60. * 2., places=6)
        self.assertAlmostEqual(p["cruise_mm"], 6.0)
        self.assertEqual(p["notes"], [])

    def test_voron_02_xy_motor_short_travel(self):
        # 0.9 degree motor on a 20-tooth GT2 pulley, 120 mm bed: the stroke
        # is shorter than 600 full steps, so more passes are planned
        sd = step_dist(40., 400, 32)
        p = es.plan(sd, 32, 400, speed_cap=400., room_mm=50., accel=2000. * math.sqrt(2))
        self.assertAlmostEqual(p["fullstep_mm"], 0.1)
        self.assertLess(p["stroke_mm"], 50.0001)
        self.assertLess(p["cruise_fullsteps"], 600.)
        self.assertGreaterEqual(p["passes_min"] * p["cruise_fullsteps"], 600. - 1e-6)

    def test_asked_rpm_and_threshold(self):
        sd = step_dist(40., 200, 16)
        p = es.plan(sd, 16, 200, 300., 200., 2000., rpm=200.)
        self.assertAlmostEqual(p["rpm"], 200.)
        # StealthChop ends at 60 mm/s: the move stays 20 % below it
        p = es.plan(sd, 16, 200, 300., 200., 2000., below=60., rpm=200.)
        self.assertAlmostEqual(p["speed"], 48.)
        self.assertTrue(any("StealthChop ends" in n for n in p["notes"]))

    def test_refused_when_hopeless(self):
        sd = step_dist(40., 200, 16)
        with self.assertRaises(es.StealthError) as c:     # StealthChop only below 1 mm/s
            es.plan(sd, 16, 200, 300., 200., 2000., below=1.0)
        self.assertIn("RPM", str(c.exception))
        with self.assertRaises(es.StealthError) as c:     # 5 mm of travel
            es.plan(sd, 16, 200, 300., 5., 2000.)
        self.assertIn("not enough travel", str(c.exception))

    def test_below_the_typical_band_is_said(self):
        sd = step_dist(8., 200, 16)                       # 8 mm per turn
        p = es.plan(sd, 16, 200, speed_cap=5., room_mm=200., accel=100.)
        self.assertAlmostEqual(p["rpm"], 37.5)
        self.assertTrue(any("below the 60-300 RPM" in n for n in p["notes"]))

    def test_threshold_speed_is_klippers_formula_backwards(self):
        # Klipper: tpwmthrs = int(f_clk * step_dist / 2^mres / velocity + .5)
        sd, mres, f = step_dist(40., 200, 16), 4, 12e6
        for v in (20., 80., 250.):
            thr = int(f * sd / (1 << mres) / v + .5)
            self.assertAlmostEqual(es.threshold_speed(thr, f, sd, mres), v, delta=v * 0.02)
        self.assertTrue(math.isinf(es.threshold_speed(0, f, sd, mres)))

    def test_mode(self):
        sd = step_dist(40., 200, 16)
        self.assertFalse(es.mode({"en_spreadcycle": 1, "tpwmthrs": 0xfffff}, 12e6, sd)["stealthchop"])
        m = es.mode({"en_spreadcycle": 0, "tpwmthrs": 0, "mres": 4}, 12e6, sd)
        self.assertTrue(m["stealthchop"] and m["below"] is None)
        m = es.mode({"en_pwm_mode": 1, "tpwmthrs": 200, "mres": 4}, 12e6, sd)
        self.assertTrue(m["stealthchop"] and m["below"] > 0)
        m = es.mode({"en_pwm_mode": 0, "tpwmthrs": 0xfffff, "mres": 4}, 12e6, sd)
        self.assertIn("SpreadCycle", m["why"])

    def test_threshold_zero_is_spreadcycle_not_stealthchop(self):
        # stealthchop_threshold: 0 -> Klipper switches StealthChop on with the
        # threshold register at its maximum: the motor turns in SpreadCycle
        sd = step_dist(40., 200, 16)
        for f in ({"en_pwm_mode": 1, "tpwmthrs": 0xfffff, "mres": 4},
                  {"en_spreadcycle": 0, "tpwmthrs": 0xfffff, "mres": 4}):
            m = es.mode(f, 12e6, sd)
            self.assertFalse(m["stealthchop"])
            self.assertIsNone(m["below"])
            self.assertIn("runs SpreadCycle", m["why"])
            self.assertIn("stealthchop_threshold is 0", m["why"])
            self.assertNotIn("0.00", m["why"])


class DriverLimits(unittest.TestCase):
    ALL = es.NEEDED_FIELDS + ("irun",)

    def test_supported_sections_name_their_datasheet(self):
        for sec in ("tmc2208 stepper_z", "tmc2209 stepper_z", "tmc5160 stepper_x", "tmc2240 stepper_x"):
            ok, src = es.support(sec, self.ALL)
            self.assertTrue(ok, sec)
            self.assertIn("datasheet", src)

    def test_unsupported_sections_say_why(self):
        ok, why = es.support("tmc2130 stepper_z", ("pwm_ampl", "pwm_grad", "pwm_autoscale"))
        self.assertFalse(ok)
        self.assertIn("PWM_OFS_AUTO", why)
        ok, why = es.support("tmc5262 stepper_x", ())
        self.assertFalse(ok)
        self.assertIn("SpreadCycle", why)
        ok, why = es.support("tmc2660 stepper_x", ())
        self.assertFalse(ok)
        self.assertIn("no StealthChop", why)
        self.assertFalse(es.support(None, ())[0])
        # a known section whose Klipper module lacks a field
        ok, why = es.support("tmc2209 stepper_z", ("pwm_ofs", "pwm_grad"))
        self.assertFalse(ok)
        self.assertIn("pwm_ofs_auto", why)

    def test_lower_current_limit_is_the_datasheet_example(self):
        # 5 ohm, 24 V, TBL=1 (24 clocks), PWM_FREQ=0 (2/1024): 225 mA, all four sheets
        for sec in ("tmc2209 a", "tmc2208 a", "tmc5160 a", "tmc2240 a"):
            self.assertAlmostEqual(es.lower_limit(sec, 1, 0, 24., 5.), 0.225, places=3)
        # other TBL / PWM_FREQ figures were read for the tmc5160 section only
        self.assertIsNone(es.lower_limit("tmc2209 a", 2, 0, 24., 5.))
        self.assertIsNone(es.lower_limit("tmc2240 a", 1, 2, 24., 5.))
        self.assertAlmostEqual(es.lower_limit("tmc5160 a", 2, 2, 24., 1.5), 36 * 2. / 512 * 16., places=6)
        self.assertIsNone(es.lower_limit("tmc5160 a", 1, 0, 24., None))

    def test_current_checks(self):
        self.assertEqual(es.current_checks("tmc2209 z", 20, 0.8, 1, 0, 24., 2.0, 20), [])
        out = es.current_checks("tmc2209 z", 6, 0.2)
        self.assertEqual(len(out), 1)
        self.assertIn("8 or more", out[0])
        self.assertEqual(es.current_checks("tmc2208 z", 6, 0.2), [])       # TMC22xx: not below 6
        self.assertTrue(es.current_checks("tmc2208 z", 5, 0.2))
        # 0.1 A (0.14 A at the peak) with a 2 ohm motor at 24 V: floor is 0.5625 A
        out = es.current_checks("tmc5160 x", 16, 0.1, 1, 0, 24., 2.0)
        self.assertTrue(any("below the 0.56 A" in s for s in out))
        self.assertTrue(any("TPOWERDOWN" in s for s in es.current_checks("tmc2240 x", 20, tpowerdown=1)))

    def test_scale_sum_width(self):
        self.assertEqual(es.scale_sum8(200, 0xff), 200)
        self.assertEqual(es.scale_sum8(800, 0x3ff), 200)       # TMC2240: bits 9..2
        self.assertEqual(es.scale_sum8(1023, 0x3ff), 255)

    def test_at2_condition(self):
        # OFS 40, IRUN 23: 1.5*40*24/32 = 45 < SUM < 4*40*24/32 = 120
        self.assertEqual(es.at2_condition(40, 23, 80), "ok")
        self.assertEqual(es.at2_condition(40, 23, 45), "low")
        self.assertEqual(es.at2_condition(40, 23, 120), "high")
        self.assertEqual(es.at2_condition(200, 31, 255), "high")
        self.assertIsNone(es.at2_condition(None, 23, 80))
        self.assertIsNone(es.at2_condition(40, 23, None))


class Judging(unittest.TestCase):
    @staticmethod
    def rnd(ofs, grad, settled=True, cond="ok"):
        return {"ofs": ofs, "grad": grad, "settled": settled, "condition": cond}

    def test_agreeing_rounds_give_the_median(self):
        j = es.judge([self.rnd(41, 22), self.rnd(42, 23), self.rnd(41, 21)])
        self.assertTrue(j["ok"])
        self.assertEqual((j["pwm_ofs"], j["pwm_grad"]), (41, 22))
        self.assertEqual((j["ofs_spread"], j["grad_spread"]), (1, 2))

    def test_disagreeing_rounds_give_no_value(self):
        j = es.judge([self.rnd(41, 22), self.rnd(42, 40), self.rnd(41, 21)])
        self.assertFalse(j["ok"])
        self.assertIsNone(j["pwm_grad"])
        self.assertTrue(any("disagree on the gradient" in p for p in j["problems"]))
        j = es.judge([self.rnd(41, 22), self.rnd(70, 22), self.rnd(41, 22)])
        self.assertTrue(any("disagree on the offset" in p for p in j["problems"]))

    def test_other_reasons_for_no_value(self):
        self.assertTrue(any("still changing" in p for p in es.judge(
            [self.rnd(41, 22), self.rnd(41, 22, settled=False)])["problems"]))
        self.assertTrue(any("too slow" in p for p in es.judge(
            [self.rnd(41, 22, cond="low"), self.rnd(41, 22, cond="low")])["problems"]))
        self.assertTrue(any("too fast" in p for p in es.judge(
            [self.rnd(41, 22, cond="high"), self.rnd(41, 22)])["problems"]))
        self.assertTrue(any("one round only" in p for p in es.judge([self.rnd(41, 22)])["problems"]))
        j = es.judge([{"ofs": None, "grad": None}, {"ofs": None, "grad": None}])
        self.assertEqual(j["problems"], ["the driver gave no reading"])
        j = es.judge([self.rnd(0, 0, cond=None), self.rnd(0, 0, cond=None)])   # batch mode / no answer
        self.assertFalse(j["ok"])
        self.assertTrue(any("read 0 every time" in p for p in j["problems"]))

    def test_condition_not_judged_does_not_block(self):
        j = es.judge([self.rnd(41, 22, cond=None), self.rnd(41, 23, cond=None)])
        self.assertTrue(j["ok"])

    def test_summary_lines(self):
        meta = {"stealth": {"motors": {"stepper_z": {"rounds": [self.rnd(41, 22), self.rnd(41, 22)],
                                                     "config": {"pwm_ofs": 36, "pwm_grad": 14}}},
                            "skipped": {"stepper_x": "this motor runs SpreadCycle; nothing to tune"}}}
        lines = es.summary_lines({"stealth": es.analyze(meta)})
        self.assertIn("pwm_ofs 41, pwm_grad 22", lines[0])
        self.assertIn("36 / 14", lines[0])
        self.assertIn("skipped", lines[1])
        self.assertIsNone(es.analyze({}))


class Geometry(unittest.TestCase):
    COREXY = {"stepper_x": (1., 1., 0.), "stepper_y": (1., -1., 0.),
              "stepper_z": (0., 0., 1.), "stepper_z1": (0., 0., 1.),
              "stepper_z2": (0., 0., 1.), "stepper_z3": (0., 0., 1.)}

    def test_z_motors_move_together_and_xy_alone(self):
        u, tied = es.direction(self.COREXY, "stepper_z2")
        self.assertEqual(sorted(tied), ["stepper_z", "stepper_z1", "stepper_z2", "stepper_z3"])
        self.assertAlmostEqual(u[2], 1.)
        self.assertAlmostEqual(u[0], 0.)
        u, tied = es.direction(self.COREXY, "stepper_x")
        self.assertEqual(tied, ["stepper_x"])
        self.assertAlmostEqual(u[0], .5)
        self.assertAlmostEqual(u[1], .5)
        self.assertAlmostEqual(u[2], 0.)

    def test_z_stroke_only_goes_up(self):
        axes = {"x": {"min": 0, "max": 300}, "y": {"min": 0, "max": 300}, "z": {"min": -5, "max": 260}}
        start, room = es.stroke([150., 150., 20.], (0., 0., 1.), axes, 24.6)
        self.assertEqual(start, 0.)
        self.assertAlmostEqual(room, 260 - 5 - 20)
        start, room = es.stroke([150., 150., 20.], (0., 0., -1.), axes, 24.6)   # a reversed axis
        self.assertAlmostEqual(start, -24.6)
        self.assertGreaterEqual(20. - 1. * (start + 24.6), 20. - 1e-9)        # ends where it began
        # almost at the top: the stroke is as long as fits
        start, room = es.stroke([150., 150., 250.], (0., 0., 1.), axes, 24.6)
        self.assertAlmostEqual(room, 5.)

    def test_xy_stroke_is_centred_inside_the_margins(self):
        axes = {"x": {"min": 0, "max": 120}, "y": {"min": 0, "max": 120}, "z": {"min": 0, "max": 120}}
        start, room = es.stroke([60., 50., 20.], (.5, .5, 0.), axes, 40.)
        self.assertAlmostEqual(start, -20.)                   # centred on the test point
        # Y is the tighter axis: 40 mm down to its margin, 60 mm up; X has 50 each way
        self.assertAlmostEqual(room, (50. - es.XY_MARGIN) / .5 + (120. - es.XY_MARGIN - 60.) / .5)
        # near a corner the stroke shifts instead of leaving the margins
        start, room = es.stroke([20., 20., 20.], (.5, .5, 0.), axes, 40.)
        self.assertAlmostEqual(start, -20.)
        self.assertGreaterEqual(20. + .5 * start, es.XY_MARGIN - 1e-9)


# ---------------------------------------------------------------- a pretend printer
class Fields:
    def __init__(self, sum_mask=0xff, switch="en_spreadcycle", drop=()):
        self.all_fields = {
            "PWMCONF": {"pwm_ofs": 0xff, "pwm_grad": 0xff << 8, "pwm_freq": 3 << 16,
                        "pwm_autoscale": 1 << 18, "pwm_autograd": 1 << 19},
            "PWM_AUTO": {"pwm_ofs_auto": 0xff, "pwm_grad_auto": 0xff << 16},
            "PWM_SCALE": {"pwm_scale_sum": sum_mask, "pwm_scale_auto": 0x1ff << 16},
            "CHOPCONF": {"toff": 0xf, "hstrt": 7 << 4, "hend": 0xf << 7, "tbl": 3 << 15, "mres": 0xf << 24},
            "GCONF": {switch: 1 << 2},
            "IHOLD_IRUN": {"irun": 0x1f << 8},
            "TPWMTHRS": {"tpwmthrs": 0xfffff},
            "TPOWERDOWN": {"tpowerdown": 0xff}}
        for reg in drop:
            del self.all_fields[reg]
        self.field_to_register = {f: r for r, fs in self.all_fields.items() for f in fs}
        self.registers = {}

    def lookup_register(self, f, default=None):
        return self.field_to_register.get(f, default)

    @staticmethod
    def _shift(mask):
        return (mask & -mask).bit_length() - 1

    def get_field(self, name, reg_value=None, reg_name=None):
        reg_name = reg_name or self.field_to_register[name]
        if reg_value is None:
            reg_value = self.registers.get(reg_name, 0)
        mask = self.all_fields[reg_name][name]
        return (reg_value & mask) >> self._shift(mask)

    def set_field(self, name, value):
        reg = self.field_to_register[name]
        mask = self.all_fields[reg][name]
        self.registers[reg] = (self.registers.get(reg, 0) & ~mask) | ((value << self._shift(mask)) & mask)


class Driver:
    """Tunes as the datasheets describe: the offset at standstill, the
    gradient by 1 per 8 full steps turned; pwm_autograd off puts the
    gradient back to the configured PWM_GRAD."""
    def __init__(self, optimum_ofs=41, optimum_grad=27, answers=True, stealth=True, fields=None, **fset):
        self.fields = fields or Fields()
        self.mcu_tmc = self
        sw = ({"en_pwm_mode": 1 if stealth else 0} if "en_pwm_mode" in self.fields.field_to_register
              else {"en_spreadcycle": 0 if stealth else 1})
        for k, v in dict({"pwm_ofs": 36, "pwm_grad": 14, "pwm_autoscale": 1, "pwm_autograd": 1,
                          "tpwmthrs": 0, "mres": 4, "irun": 20,
                          "tbl": 1, "pwm_freq": 0, "tpowerdown": 20}, **dict(sw, **fset)).items():
            if k in self.fields.field_to_register:
                self.fields.set_field(k, v)
        self.opt = (optimum_ofs, optimum_grad)
        self.ofs_auto, self.grad_auto = 36, 14.0
        self.answers = answers
        self.reads = 0

    def get_tmc_frequency(self):
        return 12000000.

    def get_register(self, reg):
        self.reads += 1
        if not self.answers:
            raise Exception("Unable to read tmc uart register %s" % reg)
        if reg == "PWM_AUTO":
            return int(self.ofs_auto) | (int(round(self.grad_auto)) << 16)
        if reg == "PWM_SCALE":
            return 80                       # inside 45..120 for OFS 41, IRUN 20 -> "ok"
        return self.fields.registers.get(reg, 0)

    def written(self, field, value):
        self.fields.set_field(field, value)
        if field == "pwm_autograd" and not value:
            self.grad_auto = float(self.fields.get_field("pwm_grad"))

    def stood_still(self):
        self.ofs_auto = self.opt[0]

    def turned(self, fullsteps):
        if self.fields.get_field("pwm_autograd"):
            d = self.opt[1] - self.grad_auto
            step = min(abs(d), fullsteps / 8.)
            self.grad_auto += math.copysign(step, d)


class Stepper:
    def __init__(self, name, grad, sd):
        self.name, self.grad, self.sd = name, grad, sd

    def get_name(self):
        return self.name

    def get_step_dist(self):
        return self.sd

    def calc_position_from_coord(self, p):
        return sum(g * x for g, x in zip(self.grad, p))


class Toolhead:
    def __init__(self, ml):
        self.ml, self.pos, self.moves, self.t = ml, [150., 150., 20.], [], 0.

    def get_kinematics(self):
        return self

    max_z_velocity, max_z_accel = 15., 350.

    def get_steppers(self):
        return list(self.ml.steppers.values())

    def get_position(self):
        return list(self.pos) + [0.]

    def manual_move(self, xyz, speed):
        new = [float(x) for x in xyz]
        self.moves.append((list(self.pos), new, speed))
        for name, s in self.ml.steppers.items():
            d = abs(s.calc_position_from_coord(new) - s.calc_position_from_coord(self.pos))
            drv = self.ml.drivers.get(name)
            if drv and d > 0:
                drv.turned(d / (s.get_step_dist() * 16))
        self.pos = new
        self.t += 1.

    def get_last_move_time(self):
        return self.t

    def wait_moves(self):
        pass

    def dwell(self, s):
        if s >= 0.2:
            for d in self.ml.drivers.values():
                d.stood_still()


class Gcmd:
    def __init__(self, **kv):
        self.kv, self.out = {k.upper(): str(v) for k, v in kv.items()}, []

    class error(Exception):
        pass

    def get(self, k, default=None):
        return self.kv.get(k, default)

    def get_int(self, k, default=None, minval=None, maxval=None):
        if k not in self.kv:
            if default is None and minval is not None:
                raise self.error("missing " + k)
            return default
        return int(self.kv[k])

    def get_float(self, k, default=None, above=None, maxval=None):
        return float(self.kv[k]) if k in self.kv else default

    def respond_info(self, m):
        self.out.append(m)


class Obj:
    pass


class ML:
    """What exp_stealth uses of the Klipper part, with a Voron 2.4's Z (four
    motors behind 80:16 belts) and CoreXY X/Y."""
    def __init__(self, data_dir, z_drivers=None, autotune=()):
        zsd = step_dist(40., 200, 16, 5.)
        xsd = step_dist(40., 200, 16)
        self.steppers = {"stepper_x": Stepper("stepper_x", (1., 1., 0.), xsd),
                         "stepper_y": Stepper("stepper_y", (1., -1., 0.), xsd)}
        for n in ("stepper_z", "stepper_z1", "stepper_z2", "stepper_z3"):
            self.steppers[n] = Stepper(n, (0., 0., 1.), zsd)
        self.drivers = dict(z_drivers if z_drivers is not None else
                            {n: Driver() for n in self.steppers if "z" in n})
        self.drivers.setdefault("stepper_x", Driver(stealth=False))
        self.drivers.setdefault("stepper_y", Driver(stealth=False))
        self.info = {"steppers": {n: {"microsteps": 16, "full_steps_per_rotation": 200,
                                      "driver": {"section": "tmc2209 " + n, "run_current": 0.8}}
                                  for n in self.steppers},
                     "axes": {"x": {"min": 0., "max": 300.}, "y": {"min": 0., "max": 305.},
                              "z": {"min": -5., "max": 260.}},
                     "limits": {"max_velocity": 400., "max_accel": 10000., "max_z_velocity": 15.}}
        self.settings = {"autotune_tmc " + n: {} for n in autotune}
        self.data_dir, self.travel_speed = data_dir, 150.
        self.th = Toolhead(self)
        self.cfg_set, self.scripts, self.msgs, self.limits = [], [], [], []
        self.printer = self.gcode = self.reactor = self.web = self
        self._cfg_cache = self._pending_cache = 1
        self.task, self.last, self.moving, self.start_args, self.file_reads = None, None, False, {}, 0

    def _moving(self):
        return self.moving

    def get_start_args(self):
        return self.start_args

    # printer / gcode / reactor / web
    def lookup_object(self, name, default=None):
        if name == "configfile":
            return self
        if name == "mcu":
            return self
        if name.startswith("tmc"):
            return self.drivers.get(name.split()[1], default)
        return default

    def set(self, section, option, value):
        self.cfg_set.append((section, option, value))

    def estimated_print_time(self, t):
        return self.th.t

    def monotonic(self):
        return 0.

    def pause(self, t):
        pass

    def run_script_from_command(self, script):
        self.scripts.append(script)
        w = script.split()
        if w[0] == "SET_TMC_FIELD":
            kv = dict(x.split("=") for x in w[1:])
            self.drivers[kv["STEPPER"]].written(kv["FIELD"], int(kv["VALUE"]))
        elif w[0] == "SAVE_CONFIG":
            pass
        else:
            raise AssertionError("unexpected command " + script)

    def progress(self, frac, text=None):
        assert 0. <= frac <= 1.0001, frac

    # the Klipper part's helpers
    def _toolhead(self):
        return self.th

    def _cfg_limits(self):
        return 400., 10000.

    def _set_limits(self, v=None, a=None):
        self.limits.append((v, a))

    def _move(self, xyz, speed):
        self.th.manual_move(xyz, speed)

    def _msg(self, gcmd, text):
        self.msgs.append(text)

    def _stop_point(self):
        pass

    def _apply_guard(self, gcmd):
        pass

    def _settings_now(self):
        return self.settings

    def _config_files(self):
        self.file_reads += 1
        return []

    def _in_includes(self, files, section, options):
        self.file_reads += 1
        return list(getattr(self, "clash", []))


class WholeTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def run_it(self, ml, **kv):
        meta = {"errors": []}
        es.run(ml, Gcmd(**kv), self.dir, [150., 150., 20.], meta)
        return meta, es.analyze(meta)

    def test_four_z_motors_tuned_in_one_move(self):
        ml = ML(self.dir)
        meta, res = self.run_it(ml)
        self.assertEqual(sorted(res["motors"]), ["stepper_z", "stepper_z1", "stepper_z2", "stepper_z3"])
        for n, m in res["motors"].items():
            self.assertTrue(m["result"]["ok"], m["result"])
            self.assertEqual((m["result"]["pwm_ofs"], m["result"]["pwm_grad"]), (41, 27))
            self.assertEqual(len(m["rounds"]), 3)
            self.assertTrue(m["reset_works"])              # every round began at 14 again
            self.assertEqual(len(m["moved_with"]), 3)
            self.assertEqual([r["condition"] for r in m["rounds"]], ["ok"] * 3)
        # X/Y run SpreadCycle: left out without a fuss
        self.assertEqual(res["skipped"], {})
        # Z never went below where it started, never past the limits, and ended there
        zs = [p[2] for mv in ml.th.moves for p in mv[:2]]
        self.assertGreaterEqual(min(zs), 20. - 1e-9)
        self.assertLessEqual(max(zs), 255.)
        self.assertEqual(ml.th.pos, [150., 150., 20.])
        self.assertTrue(all(mv[0][0] == 150. and mv[0][1] == 150. for mv in ml.th.moves))
        # the tuning passes ran at the planned speed, inside max_z_velocity
        self.assertEqual({mv[2] for mv in ml.th.moves} - {150.}, {15.})
        # pwm_autograd is back on for every driver, and nothing else was written
        fields = {s.split()[2] for s in ml.scripts}
        self.assertEqual(fields, {"FIELD=pwm_autograd"})
        for d in ml.drivers.values():
            self.assertEqual(d.fields.get_field("pwm_autograd"), 1)
        self.assertEqual(meta["errors"], [])
        self.assertEqual(ml.cfg_set, [])

    def test_no_label_is_handed_out_any_more(self):
        # 0.40.3: "not run on a real printer yet" is gone from the result,
        # the run's meta, the dashboard's status, the console and the summary;
        # the "label" keys stay and are empty
        import json
        ml = ML(self.dir)
        meta, res = self.run_it(ml)
        info = es.info(ml)
        self.assertEqual(es.LABEL, "")
        self.assertEqual((res["label"], meta["stealth"]["label"], info["label"]),
                         ("", "", ""))
        self.assertEqual({m["label"] for m in info["motors"]}, {""})
        said = " ".join(ml.msgs + es.summary_lines({"stealth": res}))
        self.assertTrue(ml.msgs)
        for text in (said, json.dumps(res, default=str), json.dumps(info, default=str),
                     json.dumps(meta, default=str)):
            self.assertNotIn("real printer", text.lower())

    def test_one_motor_asked_for_still_reports_only_that_one(self):
        ml = ML(self.dir)
        _, res = self.run_it(ml, STEPPER="stepper_z1", ROUNDS=2)
        self.assertEqual(list(res["motors"]), ["stepper_z1"])
        self.assertEqual(len(res["motors"]["stepper_z1"]["rounds"]), 2)

    def test_a_driver_that_does_not_answer_gives_no_value(self):
        ml = ML(self.dir, {n: Driver(answers=(n != "stepper_z2"))
                           for n in ("stepper_z", "stepper_z1", "stepper_z2", "stepper_z3")})
        _, res = self.run_it(ml)
        self.assertFalse(res["motors"]["stepper_z2"]["result"]["ok"])
        self.assertIn("no reading", res["motors"]["stepper_z2"]["result"]["problems"][0])
        self.assertTrue(res["motors"]["stepper_z"]["result"]["ok"])

    def test_spreadcycle_motor_asked_for_is_refused_before_moving(self):
        ml = ML(self.dir)
        with self.assertRaises(Gcmd.error) as c:
            es.precheck(ml, Gcmd(STEPPER="stepper_x"))
        self.assertIn("SpreadCycle", str(c.exception))
        self.assertEqual(ml.th.moves, [])
        es.precheck(ml, Gcmd())                              # the Z motors qualify
        ml2 = ML(self.dir, {n: Driver(stealth=False) for n in
                            ("stepper_z", "stepper_z1", "stepper_z2", "stepper_z3")})
        with self.assertRaises(Gcmd.error) as c:
            es.precheck(ml2, Gcmd())
        self.assertIn("no motor runs in StealthChop", str(c.exception))

    def test_low_irun_and_switched_off_tuning_are_named(self):
        ml = ML(self.dir, {"stepper_z": Driver(irun=5), "stepper_z1": Driver(pwm_autograd=0),
                           "stepper_z2": Driver(tpowerdown=1), "stepper_z3": Driver()})
        st = {m["stepper"]: m for m in es.info(ml)["motors"]}
        self.assertIn("IRUN is 5", st["stepper_z"]["why"])
        self.assertIn("driver_PWM_AUTOGRAD", st["stepper_z1"]["why"])
        self.assertIn("TPOWERDOWN", st["stepper_z2"]["why"])
        self.assertTrue(st["stepper_z3"]["ok"])
        self.assertIn("SpreadCycle", st["stepper_x"]["why"])
        self.assertTrue(es.info(ml)["any"])

    def test_a_tmc2130_in_stealthchop_is_named_with_its_own_reason(self):
        old = Driver(fields=Fields(switch="en_pwm_mode", drop=("PWM_AUTO",)))
        ml = ML(self.dir, {"stepper_z": old, "stepper_z1": old, "stepper_z2": old, "stepper_z3": old})
        for n in ("stepper_z", "stepper_z1", "stepper_z2", "stepper_z3"):
            ml.info["steppers"][n]["driver"]["section"] = "tmc2130 " + n
        st = es.motor_state(ml, "stepper_z")
        self.assertTrue(st["stealthchop"])                   # it is in StealthChop ...
        self.assertFalse(st["ok"])                           # ... but cannot be read back
        self.assertIn("PWM_OFS_AUTO", st["why"])
        with self.assertRaises(Gcmd.error) as c:
            es.precheck(ml, Gcmd())
        self.assertIn("TMC2130", str(c.exception))
        self.assertNotIn("no motor runs in StealthChop", str(c.exception))
        with self.assertRaises(ValueError):                  # and nothing can be saved for it
            es.commit(ml, {"stepper": "stepper_z", "values": {"pwm_ofs": 1, "pwm_grad": 1}})

    def test_threshold_zero_motor_is_reported_as_spreadcycle(self):
        # stealthchop_threshold 0 on a tmc5160: the switch is on, the motor turns in SpreadCycle
        d = Driver(fields=Fields(switch="en_pwm_mode"), tpwmthrs=0xfffff)
        ml = ML(self.dir, {n: d for n in ("stepper_z", "stepper_z1", "stepper_z2", "stepper_z3")})
        st = es.motor_state(ml, "stepper_z")
        self.assertFalse(st["ok"])
        self.assertFalse(st["stealthchop"])
        self.assertIn("runs SpreadCycle", st["why"])
        self.assertNotIn("0.00 mm/s", st["why"])
        with self.assertRaises(Gcmd.error) as c:             # and nothing is in StealthChop
            es.precheck(ml, Gcmd())
        self.assertIn("no motor runs in StealthChop", str(c.exception))

    def test_stealthchop_only_at_a_crawl_is_refused_with_a_readable_figure(self):
        d = Driver(tpwmthrs=200000)                          # StealthChop below about 0.009 mm/s
        ml = ML(self.dir, {n: d for n in ("stepper_z", "stepper_z1", "stepper_z2", "stepper_z3")})
        st = es.motor_state(ml, "stepper_z")
        self.assertFalse(st["ok"])
        self.assertTrue(st["stealthchop"])
        self.assertIn("only below 0.00937 mm/s", st["why"])
        self.assertIn("SpreadCycle above", st["why"])
        self.assertNotIn("0.00 mm/s", st["why"])

    def test_refused_while_a_test_runs_or_right_behind_one(self):
        ml = ML(self.dir)
        ml.task = "run 20261221-190051: shaper_x"
        with self.assertRaises(Gcmd.error) as c:
            es.precheck(ml, Gcmd(CONFIRM=1))
        self.assertIn("refused while run 20261221-190051", str(c.exception))
        ml.task = None
        # a command that starts 0.4 s after a test ended was typed while it ran
        ml.last = {"task": "run 20261221-190051: shaper_x", "finished": 1000.0}
        with self.assertRaises(Gcmd.error) as c:
            es.refuse_if_busy(ml, Gcmd(), now=1000.4)
        self.assertIn("waited behind it", str(c.exception))
        self.assertIn("Nothing moved", str(c.exception))
        es.refuse_if_busy(ml, Gcmd(), now=1000.0 + es.QUEUED_WINDOW + 0.1)    # later: fine
        import time
        ml.last["finished"] = time.time()
        with self.assertRaises(Gcmd.error):
            es.precheck(ml, Gcmd(CONFIRM=1))                 # precheck applies it
        self.assertEqual(ml.th.moves, [])
        # Klipper's batch mode never waits: commands follow one another at once there
        ml.start_args = {"debugoutput": "/dev/null"}
        es.precheck(ml, Gcmd(CONFIRM=1))

    def test_status_reads_no_files_while_the_printer_is_busy(self):
        ml = ML(self.dir)
        ml.task = "run x"                                    # busy, nothing answered before
        first = es.info(ml)
        self.assertEqual(ml.file_reads, 0)
        self.assertTrue(first["any"])
        z = next(m for m in first["motors"] if m["stepper"] == "stepper_z")
        self.assertIsNone(z["can_save"])
        self.assertIn("not checked while the printer is moving", z["save_why"])
        ml.task = None                                       # idle: the full answer, files read
        full = es.info(ml)
        self.assertGreater(ml.file_reads, 0)
        self.assertFalse(full["held"])
        self.assertTrue(next(m for m in full["motors"] if m["stepper"] == "stepper_z")["can_save"])
        n = ml.file_reads
        ml.moving = True                                     # printing or moving: the last answer again
        held = es.info(ml)
        self.assertEqual(ml.file_reads, n)
        self.assertTrue(held["held"])
        self.assertEqual(held["motors"], full["motors"])
        ml.moving = False
        es.info(ml)
        self.assertGreater(ml.file_reads, n)

    def test_passes_accelerate_gently_and_z_asks_for_levelling_afterwards(self):
        ml = ML(self.dir)
        meta, res = self.run_it(ml)
        self.assertEqual(ml.limits[-1], (400., es.Z_ACCEL))  # 50 mm/s^2, not max_z_accel 350
        self.assertLess(es.Z_ACCEL, ml.th.max_z_accel)
        for m in res["motors"].values():
            self.assertIn("QUAD_GANTRY_LEVEL", m["after"])
            self.assertIn("Home Z", m["after"])
        self.assertTrue(any("QUAD_GANTRY_LEVEL" in t for t in ml.msgs))
        lines = es.summary_lines({"stealth": res})
        self.assertTrue(any(l.startswith("After StealthChop tuning: home Z") for l in lines), lines)
        ml = ML(self.dir, {"stepper_x": Driver(), "stepper_z": Driver(stealth=False),
                           "stepper_z1": Driver(stealth=False), "stepper_z2": Driver(stealth=False),
                           "stepper_z3": Driver(stealth=False)})
        _, res = self.run_it(ml, STEPPER="stepper_x")
        self.assertEqual(ml.limits[-1], (400., es.XY_ACCEL))
        self.assertIsNone(res["motors"]["stepper_x"]["after"])

    def test_xy_motor_in_stealthchop_moves_alone_on_its_diagonal(self):
        ml = ML(self.dir, {"stepper_x": Driver(), "stepper_z": Driver(stealth=False),
                           "stepper_z1": Driver(stealth=False), "stepper_z2": Driver(stealth=False),
                           "stepper_z3": Driver(stealth=False)})
        _, res = self.run_it(ml, STEPPER="stepper_x")
        self.assertTrue(res["motors"]["stepper_x"]["result"]["ok"])
        y = ml.steppers["stepper_y"]
        for a, b, _ in ml.th.moves:                          # stepper_y never turns
            self.assertAlmostEqual(y.calc_position_from_coord(a), y.calc_position_from_coord(b))
            self.assertEqual(a[2], b[2])
        self.assertTrue(ml.limits)                           # gentle acceleration was set


class Saving(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_queue_then_put_back(self):
        ml = ML(self.dir)
        es.apply(ml, Gcmd(STEPPER="stepper_z", PWM_OFS=41, PWM_GRAD=27, QUEUE=1, REQ="r1"))
        d = ml.drivers["stepper_z"]
        self.assertEqual((d.fields.get_field("pwm_ofs"), d.fields.get_field("pwm_grad")), (41, 27))
        items = cfgsave.pending_load(self.dir)
        self.assertEqual(items[0]["key"], "stealth:stepper_z")
        self.assertEqual(items[0]["before"], {"pwm_ofs": 36, "pwm_grad": 14})
        rec = cfgsave.load(self.dir)
        self.assertEqual((rec["kind"], rec["state"], rec["queued"]), ("stealth", "applied", True))
        self.assertEqual(ml.cfg_set, [])                     # nothing handed to SAVE_CONFIG yet
        es.put_back(ml, items[0])
        self.assertEqual((d.fields.get_field("pwm_ofs"), d.fields.get_field("pwm_grad")), (36, 14))

    def test_commit_hands_both_options_to_save_config(self):
        ml = ML(self.dir)
        sec, want = es.commit(ml, {"stepper": "stepper_z1", "values": {"pwm_ofs": 41, "pwm_grad": 27}})
        self.assertEqual(sec, "tmc2209 stepper_z1")
        self.assertEqual(want, {"driver_pwm_ofs": 41, "driver_pwm_grad": 27})
        self.assertEqual(sorted(ml.cfg_set), [("tmc2209 stepper_z1", "driver_pwm_grad", "27"),
                                              ("tmc2209 stepper_z1", "driver_pwm_ofs", "41")])

    def test_direct_save(self):
        ml = ML(self.dir)
        es.apply(ml, Gcmd(STEPPER="stepper_z", PWM_OFS=41, PWM_GRAD=27, SAVE=1))
        rec = cfgsave.load(self.dir)
        self.assertEqual(rec["state"], "saving")
        self.assertEqual(rec["want"], {"tmc2209 stepper_z": {"driver_pwm_ofs": 41, "driver_pwm_grad": 27}})
        self.assertEqual(ml.scripts[-1], "SAVE_CONFIG")

    def test_autotune_blocks_saving_until_it_is_going(self):
        ml = ML(self.dir, autotune=("stepper_z",))
        with self.assertRaises(Gcmd.error) as c:
            es.apply(ml, Gcmd(STEPPER="stepper_z", PWM_OFS=41, PWM_GRAD=27, QUEUE=1))
        self.assertIn("TMC Autotune", str(c.exception))
        self.assertIn("nothing changed", str(c.exception))
        self.assertEqual(ml.scripts, [])
        st = es.motor_state(ml, "stepper_z")
        self.assertTrue(st["ok"] and not st["can_save"])     # the test itself may still run
        # trying it until the restart is allowed
        es.apply(ml, Gcmd(STEPPER="stepper_z", PWM_OFS=41, PWM_GRAD=27))
        self.assertEqual(cfgsave.pending_load(self.dir), [])
        # a waiting change that switches autotune off for this motor unblocks it
        cfgsave.pending_add(self.dir, {"key": "driver:stepper_z", "kind": "driver",
                                       "stepper": "stepper_z", "autotune_off": True, "title": "x"})
        es.apply(ml, Gcmd(STEPPER="stepper_z", PWM_OFS=41, PWM_GRAD=27, QUEUE=1))
        self.assertTrue(es.motor_state(ml, "stepper_z")["can_save"])

    def test_included_file_blocks_saving(self):
        ml = ML(self.dir)
        ml.clash = ["driver_pwm_ofs (in drivers.cfg)"]
        with self.assertRaises(Gcmd.error) as c:
            es.apply(ml, Gcmd(STEPPER="stepper_z", PWM_OFS=41, PWM_GRAD=27, SAVE=1))
        self.assertIn("included file", str(c.exception))


if __name__ == "__main__":
    unittest.main()
