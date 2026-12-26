"""Rail drag map (0.43.0): what is read from which driver, the verdicts, and
the whole test against a pretend printer whose drivers report a load that
depends on where the toolhead is, which way it moves and how fast (a lower
StallGuard number for a higher load, with noise), and take a few
milliseconds per read while the toolhead keeps moving.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import json
import math
import os
import random
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from motioncal import mech                                # noqa: E402
from motioncal.mech import drag                           # noqa: E402

REGS = {
    "tmc2209": {"GCONF": ["en_spreadcycle"], "TPWMTHRS": ["tpwmthrs"],
                "TCOOLTHRS": ["tcoolthrs"], "CHOPCONF": ["mres"], "COOLCONF": ["semin"],
                "SG_RESULT": ["sg_result"], "IHOLD_IRUN": ["irun"]},
    "tmc2208": {"GCONF": ["en_spreadcycle"], "TPWMTHRS": ["tpwmthrs"],
                "CHOPCONF": ["mres"], "IHOLD_IRUN": ["irun"]},
    "tmc5160": {"GCONF": ["en_pwm_mode"], "TPWMTHRS": ["tpwmthrs"],
                "TCOOLTHRS": ["tcoolthrs"], "THIGH": ["thigh"], "CHOPCONF": ["mres"],
                "COOLCONF": ["semin", "sgt", "sfilt"],
                "DRV_STATUS": ["sg_result", "stealth", "cs_actual"],
                "IHOLD_IRUN": ["irun"]},
    "tmc2240": {"GCONF": ["en_pwm_mode"], "TPWMTHRS": ["tpwmthrs"],
                "TCOOLTHRS": ["tcoolthrs"], "THIGH": ["thigh"], "CHOPCONF": ["mres"],
                "COOLCONF": ["semin", "sgt", "sfilt"],
                "DRV_STATUS": ["sg_result", "stealth", "cs_actual"],
                "SG4_RESULT": ["sg4_result"], "IHOLD_IRUN": ["irun"]},
}
REGS["tmc2130"] = {k: [f for f in v if f != "stealth"] for k, v in REGS["tmc5160"].items()}
SHIFT = {"stealth": 14, "cs_actual": 16}


class Fields:
    def __init__(self, kind, **values):
        self.kind = kind
        self.field_to_register = {f: r for r, fs in REGS[kind].items() for f in fs}
        self.values = {f: 0 for f in self.field_to_register}
        self.values.update(mres=4, irun=20)
        self.values.update(values)

    def lookup_register(self, name, default=None):
        return self.field_to_register.get(name, default)

    def get_field(self, name, reg_value=None, reg_name=None):
        if reg_value is None:
            return self.values[name]
        sh = SHIFT.get(name, 0)
        mask = 0x1 if name == "stealth" else 0x1f if name == "cs_actual" else 0x3ff
        return (reg_value >> sh) & mask

    def set_field(self, name, value):
        self.values[name] = value


class Helper:
    """Klipper's current helper of one driver, as far as the test asks it."""
    def __init__(self, drv):
        self.drv, self.max = drv, 2.0

    def get_current(self):
        st = self.drv.get_status()
        return (st["run_current"], st["hold_current"], 2.0, self.max)


class KalicoHelper(Helper):
    """Kalico's: it also remembers the run current that was asked for, and
    shuts Klipper down when the scaler for a current comes out below 32."""
    def __init__(self, drv, req, cs=None):
        Helper.__init__(self, drv)
        self.req_run_current = self.actual_current = req
        self.cs = cs
        self.shutdown = False


class CmdHelper:
    def __init__(self, helper):
        self.current_helper = helper

    def cmd_SET_TMC_CURRENT(self, gcmd):
        pass


class Driver:
    """A driver whose load reading follows the printer: `load(axis, pos,
    direction, time)` gives the extra load as a share (0.3 = 30 % harder),
    and the StallGuard number goes DOWN by that share. A read takes
    `read_s` of the printer's time."""
    def __init__(self, kind, sim, load=None, base=None, noise=3.0, read_s=0.004,
                 answers=True, **fields):
        start = {"tmc2209": {"en_spreadcycle": 1, "tpwmthrs": 0},
                 "tmc2208": {"en_spreadcycle": 1}}.get(kind, {"en_pwm_mode": 0})
        self.fields = Fields(kind, **dict(start, **fields))
        self.kind, self.sim, self.mcu_tmc = kind, sim, self
        self.load = load or (lambda axis, pos, d, t: 0.0)
        self.base = base if base is not None else (200.0 if kind == "tmc2209" else 400.0)
        self.noise, self.read_s, self.answers = noise, read_s, answers
        self.reads, self.rng, self.sgt_gain = 0, random.Random(7), 60.
        # the run current: 32 steps up to 1.6 A; 0.8 A to begin with
        self.fields.field_to_register.update(irun="IHOLD_IRUN", ihold="IHOLD_IRUN")
        self.fields.values.update(irun=15, ihold=15)
        self.amps0 = 0.8
        self.drift = False       # a current handed back lands one step lower
        self.can_set_current = True
        self.helper = Helper(self)
        self.cmd = CmdHelper(self.helper)
        self.history = []        # (time, field, value) of every write

    def get_tmc_frequency(self):
        return 12000000.

    def amps(self):
        return (self.fields.values["irun"] + 1) * 1.6 / 32

    def get_status(self, eventtime=None):
        if not self.can_set_current:
            return {"drv_status": None}
        return {"run_current": self.amps(), "hold_current": (self.fields.values["ihold"] + 1) * 1.6 / 32}

    def set_current(self, amps):
        """As Klipper's helper: the nearest step, hold current never above it."""
        irun = int(amps * 32 / 1.6 + (0.5 if not self.drift else -0.01)) - 1
        irun = max(0, min(31, irun))
        self.fields.values.update(irun=irun, ihold=irun)

    def stealth_now(self):
        f = self.fields.values
        if "en_spreadcycle" in f:
            on = not f["en_spreadcycle"]
        else:
            on = bool(f["en_pwm_mode"])
        return on and f.get("tpwmthrs", 0) == 0      # the tests use 0 or the maximum

    def value(self):
        pos, vel, axis, d = self.sim.th.state(self.sim.now)
        if vel <= 0:
            return 0
        # friction is a fixed load: with less current it is a larger share
        f = self.load(axis, pos, d, self.sim.now) * self.amps0 / self.amps()
        # StallGuard2: a higher SGT lifts the whole reading
        base = self.base + self.sgt_gain * self.fields.values.get("sgt", 0)
        return int(max(0, min(1023, round(base * (1.0 - f) + self.rng.gauss(0, self.noise)))))

    def get_register(self, reg):
        self.reads += 1
        self.sim.now += self.read_s / 2.0
        if not self.answers:
            raise Exception("Unable to read tmc uart register %s" % reg)
        try:
            stealth = self.stealth_now()
            if reg == "SG_RESULT":                  # TMC2209: StealthChop only
                return self.value() if stealth else 0
            if reg == "SG4_RESULT":
                return self.value() if stealth else 0
            if reg == "DRV_STATUS":                 # StallGuard2: SpreadCycle only
                flag = (1 << 14) if (stealth and self.kind != "tmc2130") else 0
                return (0 if stealth else self.value()) | flag | (16 << 16)
            raise Exception("no register %s" % reg)
        finally:
            self.sim.now += self.read_s / 2.0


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
    """Moves with a trapezoid speed profile in the printer's own time, and
    keeps every move, like Klipper's record of them."""
    def __init__(self, sim):
        self.sim, self.pos, self.moves = sim, [0., 0., 20.], []
        self.print_time, self.accel, self.vmax = 0., 10000., 400.
        self.max_seen, self.fail_at = 0., None
        self.lazy, self.flushes, self.flushed_to = False, 0, 0.

    def get_kinematics(self):
        return self

    def get_steppers(self):
        return list(self.sim.steppers.values())

    def get_position(self):
        return list(self.pos) + [0.]

    def manual_move(self, xyz, speed):
        new = [float(x) for x in xyz]
        if self.fail_at is not None and len(self.moves) >= self.fail_at:
            raise RuntimeError("Move out of range")
        d = math.sqrt(sum((a - b) ** 2 for a, b in zip(new, self.pos)))
        if d <= 0:
            return
        v = min(float(speed), self.vmax, math.sqrt(d * self.accel))
        self.max_seen = max(self.max_seen, v)
        ta = v / self.accel
        tc = (d - v * ta) / v
        t0 = max(self.print_time, self.sim.now + 0.25)
        self.moves.append({"t0": t0, "t1": t0 + 2 * ta + tc, "a": list(self.pos), "b": new,
                           "v": v, "ta": ta, "tc": tc, "d": d, "accel": self.accel})
        self.print_time = t0 + 2 * ta + tc
        self.pos = new

    def get_last_move_time(self):
        self.print_time = max(self.print_time, self.sim.now + 0.25)
        return self.print_time

    def wait_moves(self):
        self.sim.now = max(self.sim.now, self.print_time)

    def dwell(self, s):
        self.print_time = max(self.print_time, self.sim.now) + s

    def _at(self, t):
        mv = None
        for m in self.moves:
            if m["t0"] <= t:
                mv = m
        if mv is None:
            return None, 0., None
        rel = min(t - mv["t0"], mv["t1"] - mv["t0"])
        ta, tc, v, acc = mv["ta"], mv["tc"], mv["v"], mv["accel"]
        if rel < ta:
            dist, vel = 0.5 * acc * rel * rel, acc * rel
        elif rel < ta + tc:
            dist, vel = 0.5 * acc * ta * ta + v * (rel - ta), v
        else:
            r = rel - ta - tc
            dist, vel = 0.5 * acc * ta * ta + v * tc + v * r - 0.5 * acc * r * r, v - acc * r
        if t >= mv["t1"] - 1e-9 or vel < 1e-6:
            vel = 0.
        pos = [a + (b - a) * dist / mv["d"] for a, b in zip(mv["a"], mv["b"])]
        return pos, max(0., vel), mv

    def flush_step_generation(self):
        self.flushes += 1
        self.flushed_to = self.print_time

    def extract_trapq(self, start, end):                # the "toolhead" of motion_report
        """The pieces of the moves, as Kalico and older Klipper hand them
        out: only moves that are over."""
        out = []
        for m in self.moves:
            if m["t1"] > self.sim.now + 1e-9 or m["t1"] < start or m["t0"] > end:
                continue
            if self.lazy and m["t1"] > self.flushed_to + 1e-9:
                continue                # not in the record before a flush
            r = [(b - a) / m["d"] for a, b in zip(m["a"], m["b"])]
            ta, tc, v, acc = m["ta"], m["tc"], m["v"], m["accel"]
            da = 0.5 * acc * ta * ta

            def at(dist, a=m["a"], r=r):
                return [x + q * dist for x, q in zip(a, r)]
            for pt, mt, sv, ac, st in ((m["t0"], ta, 0., acc, at(0.)),
                                       (m["t0"] + ta, tc, v, 0., at(da)),
                                       (m["t0"] + ta + tc, ta, v, -acc, at(da + v * tc))):
                out.append(Obj(print_time=pt, move_t=mt, start_v=sv, accel=ac,
                               start_x=st[0], start_y=st[1], start_z=st[2],
                               x_r=r[0], y_r=r[1], z_r=r[2]))
        return out, None

    def state(self, t):
        """(position along the moving axis, speed, axis, direction)."""
        pos, vel, mv = self._at(t)
        if mv is None or vel <= 0:
            return 0., 0., None, 0
        i = 0 if abs(mv["b"][0] - mv["a"][0]) >= abs(mv["b"][1] - mv["a"][1]) else 1
        return pos[i], vel, "xy"[i], 1 if mv["b"][i] > mv["a"][i] else -1


class Obj:
    def __init__(self, **kv):
        self.__dict__.update(kv)


class Stopped(Exception):
    pass


class Gcmd:
    def __init__(self, **kv):
        self.kv, self.out = {k.upper(): str(v) for k, v in kv.items()}, []

    class error(Exception):
        pass

    def get(self, k, default=None):
        return self.kv.get(k, default)

    def get_int(self, k, default=None, minval=None, maxval=None):
        if k not in self.kv:
            return default
        v = int(self.kv[k])
        if (minval is not None and v < minval) or (maxval is not None and v > maxval):
            raise self.error("%s out of range" % k)
        return v

    def get_float(self, k, default=None, above=None, minval=None, maxval=None):
        if k not in self.kv:
            return default
        v = float(self.kv[k])
        if above is not None and v <= above:
            raise self.error("%s must be above %s" % (k, above))
        if (minval is not None and v < minval) or (maxval is not None and v > maxval):
            raise self.error("%s out of range" % k)
        return v

    def respond_info(self, m):
        self.out.append(m)


class Sim:
    """What drag.py uses of the Klipper part. corexy: both motors turn for
    X and for Y. Otherwise one motor per axis."""
    UNSUPPORTED_KIN = ("delta",)

    def __init__(self, kind="tmc2209", corexy=True, load=None, drivers=None, vmax=400.,
                 x=(0., 300.), y=(0., 305.), autotune=(), rotation=40., **dkw):
        sd = rotation / (200 * 16)
        if corexy:
            self.steppers = {"stepper_x": Stepper("stepper_x", (1., 1., 0.), sd),
                             "stepper_y": Stepper("stepper_y", (1., -1., 0.), sd)}
        else:
            self.steppers = {"stepper_x": Stepper("stepper_x", (1., 0., 0.), sd),
                             "stepper_y": Stepper("stepper_y", (0., 1., 0.), sd)}
        self.steppers["stepper_z"] = Stepper("stepper_z", (0., 0., 1.), 8. / 3200)
        self.now = 100.
        self.th = Toolhead(self)
        self.th.vmax = vmax
        self.drivers = drivers if drivers is not None else {
            n: Driver(kind, self, load, **dkw) for n in ("stepper_x", "stepper_y")}
        for d in self.drivers.values():
            d.sim = self
        self.info = {
            "kinematics": "corexy" if corexy else "cartesian",
            "steppers": {n: {"microsteps": 16, "full_steps_per_rotation": 200,
                             "rotation_distance": rotation,
                             "driver": ({"section": "%s %s" % (self.drivers[n].kind, n),
                                         "run_current": 0.8} if n in self.drivers else {})}
                         for n in self.steppers},
            "axes": {"x": {"min": x[0], "max": x[1]}, "y": {"min": y[0], "max": y[1]},
                     "z": {"min": 0., "max": 250.}},
            "limits": {"max_velocity": vmax, "max_accel": 10000.}}
        self.settings = {"autotune_tmc " + n: {} for n in autotune}
        # the run starts with the toolhead at its test point
        self.th.pos = [(x[0] + x[1]) / 2., (y[0] + y[1]) / 2., 20.]
        self.travel_speed = min(150., vmax)
        self.printer = self.gcode = self.reactor = self.web = self.motion_report = self
        self.dtrapqs = {"toolhead": self.th}
        self.scripts, self.msgs, self.limits, self.progress_said = [], [], [], []
        self.task, self.last, self.stop_after, self.stops = None, None, None, 0
        self.executed, self.homed, self.printing = [], True, False
        self.refuse = None          # (stepper, field, value): this write fails
        self.homings, self.home_fail = [], None     # G28 asked for; make it fail

    @property
    def mux_commands(self):         # of Klipper's gcode object
        return {"SET_TMC_CURRENT": ("STEPPER", {n: d.cmd.cmd_SET_TMC_CURRENT
                                                 for n, d in self.drivers.items()})}

    # reactor / mcu
    def monotonic(self):
        return self.now

    def pause(self, t):
        self.now = max(self.now, t)
        return self.now

    def estimated_print_time(self, t):
        return t

    # printer / gcode / web
    def lookup_object(self, name, default=None):
        if name == "mcu":
            return self
        for n, d in self.drivers.items():
            if name == "%s %s" % (d.kind, n):
                return d
        return default

    def get_start_args(self):
        return {}

    def run_script_from_command(self, script):
        self.scripts.append(script)
        if script.split()[0] == "G28":
            # (0.45.1: the drag map may home X and Y again) the printer's own
            # homing: the toolhead ends at the X and Y maximum, standing
            assert self.th.state(self.now)[1] == 0, "homing while the toolhead moves"
            self.homings.append((script, snapshot(self)))
            if self.home_fail:
                raise Exception(self.home_fail)
            ax = self.info["axes"]
            self.th.print_time = max(self.th.print_time, self.now) + 2.0
            self.now = self.th.print_time
            self.th.pos = [ax["x"]["max"], ax["y"]["max"], self.th.pos[2]]
            if hasattr(self, "homed_axes"):
                self.homed_axes = "xyz"
            return
        kv = dict(p.split("=") for p in script.split()[1:])
        # a driver is only written while the motors stand
        assert self.th.state(self.now)[1] == 0 and self.now >= self.th.print_time - 1e-9, \
            "driver written while the toolhead moves"
        d = self.drivers[kv["STEPPER"]]
        if script.startswith("SET_TMC_CURRENT"):
            assert set(kv) == {"STEPPER", "CURRENT"}, script      # the hold current is not given
            if self.refuse == (kv["STEPPER"], "current", "back") and d.history and \
                    any(h[1] == "@current" for h in d.history):
                raise Exception("Unable to write tmc uart 'stepper_x' register IHOLD_IRUN")
            amps = float(kv["CURRENT"])
            if amps > d.helper.max:
                raise Exception("Error on 'SET_TMC_CURRENT': CURRENT must have maximum of %s" % d.helper.max)
            if hasattr(d.helper, "req_run_current"):
                if "globalscaler" in d.fields.values:          # Kalico: a scaler below 32 is fatal
                    g = int(d.scaler0 * amps / d.amps0)
                    d.helper.shutdown = d.helper.shutdown or g < 32
                    d.fields.values["globalscaler"] = g
                d.helper.req_run_current = d.helper.actual_current = amps
            d.set_current(amps)
            d.history.append((self.now, "@current", round(d.amps(), 3)))
            return
        if self.refuse == (kv["STEPPER"], kv["FIELD"], int(kv["VALUE"])):
            raise Exception("Unable to write tmc uart 'stepper_x' register GCONF")
        assert script.startswith("SET_TMC_FIELD"), script
        d.fields.set_field(kv["FIELD"], int(kv["VALUE"]))
        d.history.append((self.now, kv["FIELD"], int(kv["VALUE"])))

    def progress(self, frac, text=None):
        self.progress_said.append((frac, text))

    # the MotionCal object
    def _toolhead(self):
        return self.th

    def _settings_now(self):
        return self.settings

    def _inline_work(self):
        return False

    def _cfg_limits(self):
        return self.info["limits"]["max_velocity"], self.info["limits"]["max_accel"]

    def _set_limits(self, velocity=None, accel=None):
        self.limits.append((velocity, accel))
        self.th.accel = accel

    def _move(self, xyz, speed):
        ax = self.info["axes"]
        assert ax["x"]["min"] + 9.99 <= xyz[0] <= ax["x"]["max"] - 9.99, xyz
        assert ax["y"]["min"] + 9.99 <= xyz[1] <= ax["y"]["max"] - 9.99, xyz
        assert speed <= self.info["limits"]["max_velocity"] + 1e-9
        self.th.manual_move(xyz, speed)

    def _stop_point(self):
        self.stops += 1
        if self.stop_after is not None and self.stops > self.stop_after:
            raise Stopped("stop asked from the dashboard")

    def _msg(self, gcmd, text):
        self.msgs.append(text)

    def _need_info(self, gcmd):
        pass

    def _guard(self, gcmd, moves=True):
        if self.printing:
            raise gcmd.error("MotionCal: refused while a print is active")
        if not self.homed:
            raise gcmd.error("MotionCal: home all axes first (G28)")
        if not gcmd.get_int("CONFIRM", 0):
            self._msg(gcmd, "repeat the command with CONFIRM=1")
            return False
        return True

    def _execute(self, gcmd, tests):
        self.executed.append(list(tests))


def snapshot(sim):
    return {n: dict(d.fields.values) for n, d in sim.drivers.items()}


def spot(axis, at, width, extra):
    """A tight spot on one axis: `extra` more load at `at`, about `width` wide."""
    def f(ax, pos, d, t):
        return extra * math.exp(-0.5 * ((pos - at) / (width / 2.355)) ** 2) if ax == axis else 0.0
    return f


class Whole:
    """Runs the test and its analysis the way a run does."""
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.dir, "raw"))

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def go(self, sim, expect=None, **kv):
        self.meta = {"errors": [], "warnings": [], "tests": ["drivers", "drag"]}
        # (the tests written for 0.43.0 run with the current left alone; the
        # class Current below is about the reduction)
        kv = dict({"CONFIRM": 1, "CURRENT_CUT": 0}, **kv)
        self.gcmd = Gcmd(**{k: v for k, v in kv.items() if v is not None})
        before = snapshot(sim)
        try:
            drag.run(sim, self.gcmd, self.dir, list(sim.th.pos), self.meta)
        except Exception as e:
            if expect is None or not isinstance(e, expect):
                raise
        self.assertEqual(snapshot(sim), before, "a driver was not put back")
        return drag.analyze(self.dir, self.meta)


class DriverTable(unittest.TestCase):
    SD = 40. / 3200

    def plan(self, section, v=60., **f):
        return drag.motor_plan(section, dict({"mres": 4}, **f), 12e6, self.SD, v)

    def test_2209_in_spreadcycle_is_switched_to_stealthchop(self):
        p = self.plan("tmc2209 stepper_x", en_spreadcycle=1, tpwmthrs=0, semin=0)
        self.assertTrue(p["ok"])
        self.assertEqual((p["reg"], p["field"], p["source"]), ("SG_RESULT", "sg_result", "StealthChop"))
        self.assertEqual(p["changes"], [["en_spreadcycle", 0]])
        self.assertEqual(p["mode_now"], "SpreadCycle")
        self.assertIn("back afterwards", p["switch"])

    def test_2209_with_a_stealthchop_threshold_below_the_test_speed(self):
        # stealthchop_threshold 30 mm/s: Klipper's tpwmthrs for it
        thr = int(12e6 * self.SD / 16 / 30. + .5)
        p = self.plan("tmc2209 stepper_x", en_spreadcycle=0, tpwmthrs=thr)
        self.assertEqual(p["mode_now"], "SpreadCycle")
        self.assertEqual(p["changes"], [["tpwmthrs", 0]])
        # threshold far above the test speed: nothing to change
        thr = int(12e6 * self.SD / 16 / 300. + .5)
        p = self.plan("tmc2209 stepper_x", en_spreadcycle=0, tpwmthrs=thr)
        self.assertEqual((p["mode_now"], p["changes"], p["switch"]), ("StealthChop", [], ""))
        # stealthchop_threshold: 0 -> the register at its maximum: SpreadCycle
        p = self.plan("tmc2209 stepper_x", en_spreadcycle=0, tpwmthrs=0xfffff)
        self.assertEqual(p["changes"], [["tpwmthrs", 0]])

    def test_stallguard2_drivers_are_read_in_spreadcycle(self):
        for sec in ("tmc5160 stepper_x", "tmc2130 stepper_x"):
            p = self.plan(sec, en_pwm_mode=1, tpwmthrs=0, tcoolthrs=500, semin=0)
            self.assertEqual((p["reg"], p["field"], p["source"]), ("DRV_STATUS", "sg_result", "SpreadCycle"))
            self.assertEqual(p["changes"], [["en_pwm_mode", 0]])
            self.assertIn("SpreadCycle", p["switch"])
            p = self.plan(sec, en_pwm_mode=0, tpwmthrs=0, tcoolthrs=500, semin=0)
            self.assertEqual((p["changes"], p["switch"]), ([], ""))
        # no CoolStep threshold set: opened for the measurement, as Klipper
        # does for a sensorless homing move
        p = self.plan("tmc5160 stepper_x", en_pwm_mode=0, tcoolthrs=0)
        self.assertEqual(p["changes"], [["tcoolthrs", 0xfffff]])

    def test_2240_reads_what_belongs_to_its_mode_and_switches_nothing(self):
        p = self.plan("tmc2240 stepper_x", en_pwm_mode=1, tpwmthrs=0, tcoolthrs=5)
        self.assertEqual((p["reg"], p["field"], p["changes"]), ("SG4_RESULT", "sg4_result", []))
        p = self.plan("tmc2240 stepper_x", en_pwm_mode=0, tpwmthrs=0, tcoolthrs=5)
        self.assertEqual((p["reg"], p["field"], p["changes"]), ("DRV_STATUS", "sg_result", []))
        thr = int(12e6 * self.SD / 16 / 30. + .5)       # StealthChop below 30 mm/s only
        p = self.plan("tmc2240 stepper_x", en_pwm_mode=1, tpwmthrs=thr, tcoolthrs=5)
        self.assertEqual((p["reg"], p["mode_now"]), ("DRV_STATUS", "SpreadCycle"))

    def test_coolstep_is_switched_off_for_the_measurement(self):
        p = self.plan("tmc2209 stepper_x", en_spreadcycle=0, tpwmthrs=0, semin=5)
        self.assertIn(["semin", 0], p["changes"])
        self.assertTrue(p["coolstep_off"])
        self.assertTrue(any("CoolStep" in n for n in p["notes"]))

    def test_drivers_without_a_reading_say_why(self):
        for sec, word in (("tmc2208 stepper_x", "no StallGuard"), (None, "no Trinamic"),
                          ("tmc2660 stepper_x", "TMC2660"), ("tmc5262 stepper_x", "TMC5262")):
            p = self.plan(sec, en_spreadcycle=1)
            self.assertFalse(p["ok"])
            self.assertIn(word, p["why"])

    def test_above_the_high_speed_threshold_there_is_no_reading(self):
        thigh = int(12e6 * self.SD / 16 / 40. + .5)     # THIGH at 40 mm/s
        p = self.plan("tmc5160 stepper_x", v=60., en_pwm_mode=0, thigh=thigh, tcoolthrs=5)
        self.assertFalse(p["ok"])
        self.assertIn("THIGH", p["why"])

    def test_locate_reads_position_and_speed_from_the_pieces_of_a_move(self):
        # 0..0.04 s speeding up at 1500 mm/s^2 to 60 mm/s, then 60 mm/s, along -Y from 290
        segs = [(10., 0.04, 0., 1500., (150., 290., 20.), (0., -1., 0.)),
                (10.04, 4.0, 60., 0., (150., 288.8, 20.), (0., -1., 0.)),
                (14.04, 0.04, 60., -1500., (150., 48.8, 20.), (0., -1., 0.))]
        pos, v = drag.locate(segs, 10.02, 1)
        self.assertAlmostEqual(pos, 290. - 0.5 * 1500. * 0.02 ** 2)
        self.assertAlmostEqual(v, 30.)
        pos, v = drag.locate(segs, 12.04, 1)
        self.assertAlmostEqual(pos, 288.8 - 120.)
        self.assertAlmostEqual(v, 60.)
        self.assertEqual(drag.locate(segs, 12.04, 0), (150., 60.))
        self.assertAlmostEqual(drag.locate(segs, 14.06, 1)[1], 30.)
        self.assertEqual(drag.locate(segs, 9.9, 1), (None, None))      # before the move
        self.assertEqual(drag.locate(segs, 15.0, 1), (None, None))     # after it
        self.assertEqual(drag.locate([], 12., 1), (None, None))

    def test_default_speed_is_100_mm_per_second(self):
        self.assertAlmostEqual(drag.default_speed([(40., 1.), (40., 1.)], 400.), 100.)
        self.assertAlmostEqual(drag.default_speed([(40., 1.)], 50.), 50.)       # max_velocity
        self.assertAlmostEqual(drag.default_speed([(32., 1.)], 400.), 100.)


class Verdicts(Whole, unittest.TestCase):
    def test_even_axes(self):
        sim = Sim()
        res = self.go(sim)
        for a in "xy":
            r = res["axes"][a]
            self.assertEqual((r["status"], r["verdict"]), ("ok", "even"), r["text"])
            self.assertLess(r["scatter"], 3.)
            self.assertIn("rule of thumb", " ".join(r["text"]))
            self.assertEqual(r["passes"], 3)
            self.assertEqual(sorted(r["motors"]), ["stepper_x", "stepper_y"])
        self.assertEqual(mech.summary_lines({"drag": res})[0][:18], "Rail drag X: even ")
        self.assertRegex(drag.summary_lines(res)[1], r"^Rail drag Y: even \(scatter \d+ %\)$")
        self.assertTrue(res["restored"])

    def test_a_tight_spot_is_found_where_it_is(self):
        sim = Sim(load=spot("x", 180., 30., 0.30))
        res = self.go(sim)
        r = res["axes"]["x"]
        self.assertEqual(r["verdict"], "tight_spot", r["text"])
        f = [f for f in r["findings"] if f["kind"] == "tight"]
        self.assertEqual(len(f), 1)
        self.assertAlmostEqual(f[0]["at"], 180., delta=8.)
        self.assertGreater(f[0]["rise"], 15.)
        self.assertFalse(f[0]["wide"])
        self.assertIn("X = 18", r["headline"])
        self.assertIn("in all 3 passes and in both directions", r["text"][0])
        self.assertTrue(any("rail" in c for c in r["check"]))
        self.assertEqual(res["axes"]["y"]["verdict"], "even")
        # up means harder, and the driver's own numbers are kept
        b = min(range(len(r["bins"])), key=lambda i: abs(r["bins"][i] - 180.))
        m = r["motors"]["stepper_x"]
        self.assertGreater(r["load"]["fwd"][b], 15.)
        self.assertLess(m["raw"]["fwd"][b], m["median_raw"] - 20)
        self.assertAlmostEqual(m["median_raw"], 200., delta=8.)

    def test_a_small_bump_below_the_limit_is_not_called_a_tight_spot(self):
        # (0.45.0, D4: the limit comes from the noise, at least 3 %: a 4 % bump on a
        # quiet reading is found now, and called small; 2 % stays under the limit)
        sim = Sim(load=spot("x", 180., 30., 0.02))
        res = self.go(sim)
        self.assertEqual(res["axes"]["x"]["verdict"], "even")
        sim = Sim(load=spot("x", 180., 30., 0.06))
        res = self.go(sim)
        r = res["axes"]["x"]
        self.assertEqual(r["verdict"], "tight_spot", r["text"])
        self.assertEqual(r["findings"][0]["size"], "small")
        self.assertIn("a small tight spot", r["headline"])

    def test_a_rail_that_binds_toward_one_end(self):
        sim = Sim(load=lambda ax, pos, d, t: 0.25 * (pos - 10.) / 280. if ax == "y" else 0.)
        res = self.go(sim)
        r = res["axes"]["y"]
        self.assertEqual(r["verdict"], "rises", r["text"])
        f = [f for f in r["findings"] if f["kind"] == "rises"][0]
        self.assertEqual(f["toward"], "max")
        self.assertAlmostEqual(f["rise"], 25., delta=7.)
        self.assertIn("rises toward the high end of Y", r["text"][0])
        self.assertFalse([f for f in r["findings"] if f["kind"] == "tight"])
        self.assertEqual(res["axes"]["x"]["verdict"], "even")

    def test_the_two_directions_differ(self):
        sim = Sim(load=lambda ax, pos, d, t: 0.2 if (ax == "x" and d > 0) else 0.)
        res = self.go(sim, AXIS="X")
        r = res["axes"]["x"]
        self.assertEqual(r["verdict"], "directions_differ", r["text"])
        f = r["findings"][0]
        self.assertEqual((f["kind"], f["harder"]), ("directions", "fwd"))
        self.assertIn("toward +X", r["text"][0])
        self.assertIn("a hint to look", r["text"][0])
        # a difference of 9 % is above the limit for a spot, but too small to name
        sim = Sim(load=lambda ax, pos, d, t: 0.09 if (ax == "x" and d > 0) else 0.)
        res = self.go(sim, AXIS="X")
        self.assertEqual(res["axes"]["x"]["verdict"], "even")
        self.assertEqual(list(res["axes"]), ["x"])

    def test_a_bump_in_one_direction_only(self):
        one = spot("x", 100., 30., 0.35)
        sim = Sim(load=lambda ax, pos, d, t: one(ax, pos, d, t) if d < 0 else 0.)
        res = self.go(sim, AXIS="X")
        r = res["axes"]["x"]
        self.assertEqual(r["verdict"], "one_way", r["text"])
        f = r["findings"][0]
        self.assertEqual((f["kind"], f["dir"]), ("one_way", "back"))
        self.assertAlmostEqual(f["at"], 100., delta=10.)
        self.assertIn("toward -X", r["text"][0])

    def test_passes_that_do_not_agree_give_no_verdict(self):
        # the reading wanders by a third within a minute: nothing repeats
        # 0.44.1 (RDM-06): the level each stroke reads as a whole no longer counts
        # as scatter; what is left still raises the limit well above 8 %, and the
        # result says that nothing smaller can be seen (never "even")
        sim = Sim(load=lambda ax, pos, d, t: 0.3 * math.sin(t / 3.1))
        res = self.go(sim, AXIS="X")
        r = res["axes"]["x"]
        self.assertIn(r["verdict"], ("no_verdict", "nothing_found"), r["text"])
        self.assertGreater(r["threshold"], 12.)
        self.assertNotIn("even", drag.summary_lines(res)[0])
        self.assertEqual(r["findings"], [])
        # passes whose shape differs (a ripple that lies elsewhere every stroke): no verdict
        sim = Sim(load=lambda ax, pos, d, t: 0.2 * math.sin(pos / 15. + t * 1.3))
        res = self.go(sim, AXIS="X")
        r = res["axes"]["x"]
        self.assertEqual((r["status"], r["verdict"]), ("unsure", "no_verdict"), r["text"])
        self.assertIn("do not agree", r["text"][0])
        self.assertIn("no verdict", drag.summary_lines(res)[0])
        self.assertEqual(r["findings"], [])

    def test_one_pass_is_called_a_first_look(self):
        sim = Sim(load=spot("x", 180., 30., 0.30))
        res = self.go(sim, AXIS="X", PASSES=1)
        r = res["axes"]["x"]
        self.assertIsNone(r["scatter"])
        # 0.44.1 (R3): one pass confirms nothing: seen, not a verdict
        self.assertEqual((r["verdict"], r["verdict_seen"]), ("unconfirmed", "tight_spot"))
        self.assertIn("seen in 1 pass, not confirmed", r["headline"])
        self.assertIn("one pass", r["headline"])
        self.assertIn("first look", r["text"][-1])

    def test_a_tight_spot_on_one_belt_path_names_the_motor(self):
        sp = spot("x", 180., 30., 0.5)
        sim = Sim()
        sim.drivers["stepper_x"].load = sp
        res = self.go(sim, AXIS="X")
        f = [f for f in res["axes"]["x"]["findings"] if f["kind"] == "tight"]
        self.assertEqual(f[0].get("mainly"), "stepper_x")
        # (0.45.0, R2-1: told with that motor's own size, named in the headline)
        t = res["axes"]["x"]["text"][0]
        self.assertIn("on stepper_x: the load of stepper_x is about", t)
        self.assertIn("look at stepper_x's belt path first", t)
        self.assertIn("on stepper_x", res["axes"]["x"]["headline"])
        self.assertGreater(f[0]["rise"], f[0]["mean_rise"] * 1.6)


class Readings(Whole, unittest.TestCase):
    def test_a_reading_at_zero_gives_no_map_and_says_why(self):
        # 0.44.1 (R1-1): zero from the start cannot be told from a motor stalled from the
        # first acceleration: the test stops after the first stroke and says why
        sim = Sim(base=0., noise=0.)
        res = self.go(sim, expect=mech.MechError, AXIS="X")
        self.assertEqual(len([m for m in sim.th.moves if abs(m["b"][0] - m["a"][0]) > 200.]), 1)
        self.assertEqual(self.meta["drag"]["fault"]["kind"], "unchecked")
        r = res["axes"]["x"]
        self.assertEqual((r["status"], r["headline"]), ("no_data", "no map"))
        self.assertEqual(drag.summary_lines(res), ["Rail drag X: no map"])

    def test_a_reading_at_the_top_of_its_scale(self):
        sim = Sim(base=600., noise=30.)          # a TMC2209's scale ends at 510
        sim.drivers["stepper_x"].fields.values["en_spreadcycle"] = 0
        for d in sim.drivers.values():           # (as if the driver held it there)
            d.value = lambda d=d: 510 if d.rng.random() < 0.8 else 500
        res = self.go(sim, AXIS="X")
        self.assertIn("top of its scale", res["axes"]["x"]["text"][0])
        self.assertIn("lower speed", res["axes"]["x"]["text"][0])
        self.assertIn("stepper_x and stepper_y:", res["axes"]["x"]["text"][0])

    def test_sgt_step(self):
        v = [60.] * 40
        self.assertEqual(drag.sgt_step([0] * 40, v, 0), 4)         # at zero
        self.assertEqual(drag.sgt_step([20] * 40, v, 1), 3)        # close to zero
        self.assertEqual(drag.sgt_step([120] * 40, v, 1), 3)       # still too close: noise would touch zero
        self.assertIsNone(drag.sgt_step([150] * 40, v, 1))
        self.assertIsNone(drag.sgt_step([200] * 40, v, 1))         # in range
        self.assertEqual(drag.sgt_step([1023] * 40, v, 0), -4)     # at the top
        self.assertEqual(drag.sgt_step([1000] * 40, v, 0), -2)
        self.assertIsNone(drag.sgt_step([0] * 40, v, 63))          # nowhere to go
        self.assertEqual(drag.sgt_step([0] * 40, v, 61), 63)
        self.assertIsNone(drag.sgt_step([0] * 4, v[:4], 0))        # too few to tell
        # only the readings at full speed count
        self.assertIsNone(drag.sgt_step([0] * 10 + [300] * 30, [5.] * 10 + [60.] * 30, 0))

    def test_stallguard2_reading_at_zero_is_lifted_by_sgt_for_the_measurement(self):
        # 0.44.1 (R1-1): a reading AT zero cannot be told from a stall, so SGT is not
        # searched from there: the test stops. 0.45.0 (D6): it says what was read and
        # suggests a lower speed or a smaller cut, never driver_SGT in printer.cfg
        # 0.45.1: on a slow stroke of the search SGT is raised from there instead,
        # and X and Y are homed again (that stroke was unchecked) before going faster
        sim = Sim(kind="tmc5160", corexy=False, base=-150., tcoolthrs=40)
        res = self.go(sim, AXIS="X")
        self.assertEqual([h[0] for h in sim.homings], ["G28 X Y"])
        self.assertEqual(res["axes"]["x"]["status"], "ok")
        self.assertTrue(res["axes"]["x"]["rehomed"])
        self.assertIn("stepper_x read 0 in all", " ".join(res["axes"]["x"]["text"]))
        # a reading low but clear of its noise is lifted: 60 -> 180 with SGT 2, and
        # (0.45.0) on the slow strokes before the test speed to 300 with SGT 4, as the
        # reading of a real driver falls as the speed rises
        sim = Sim(kind="tmc5160", corexy=False, base=60., tcoolthrs=40,
                  load=spot("x", 180., 30., 0.3))
        res = self.go(sim, AXIS="X")                 # (go() checks that SGT is back)
        r = res["axes"]["x"]
        self.assertEqual(r["verdict"], "tight_spot", r["text"])
        m = r["motors"]["stepper_x"]
        self.assertEqual((m["sgt_was"], m["sgt"]), (0, 4))
        self.assertGreaterEqual(m["median_raw"], drag.SG_LOW)
        self.assertTrue(any("SGT was set from 0 to 4" in n and "same SGT" in n for n in r["notes"]))
        self.assertEqual([h[1:] for h in sim.drivers["stepper_x"].history],
                         [("sgt", 2), ("sgt", 4), ("sgt", 0)])
        self.assertEqual(sim.drivers["stepper_y"].history, [])
        strokes = [mv for mv in sim.th.moves if abs(mv["b"][0] - mv["a"][0]) > 200.]
        # slow strokes 40 mm/s x 3 (two SGT changes) and 63 mm/s x 1, then the
        # warm-up at 100 mm/s (2) and the 6 measured strokes
        self.assertEqual([round(mv["v"]) for mv in strokes],
                         [40, 40, 40, 63, 100, 100] + [100] * 6)

    def test_sgt_is_left_alone_when_the_reading_is_in_range(self):
        sim = Sim(kind="tmc5160", corexy=False, tcoolthrs=40, sgt=2)
        res = self.go(sim, AXIS="X")
        m = res["axes"]["x"]["motors"]["stepper_x"]
        self.assertEqual((m["sgt_was"], m["sgt"]), (2, 2))
        self.assertEqual(sim.scripts, [])
        self.assertFalse(any("SGT" in n for n in res["axes"]["x"]["notes"]))

    def test_sgt_search_gives_up_and_says_so(self):
        # a low reading that SGT hardly moves: SGT_TRIES changes, then the map as it is
        sim = Sim(kind="tmc5160", corexy=False, base=60., tcoolthrs=40)
        sim.drivers["stepper_x"].sgt_gain = 1.
        res = self.go(sim, AXIS="X")
        self.assertEqual(sim.drivers["stepper_x"].fields.values["sgt"], 0)
        self.assertEqual(len([h for h in sim.drivers["stepper_x"].history if h[1] == "sgt"]),
                         drag.SGT_TRIES + 1)
        self.assertTrue(any("SGT was set from 0 to 20" in n for n in res["axes"]["x"]["notes"]))

    def test_sgt_search_can_be_switched_off(self):
        sim = Sim(kind="tmc5160", corexy=False, base=60., tcoolthrs=40)
        drag.AUTO_SGT = False
        try:
            res = self.go(sim, AXIS="X")
        finally:
            drag.AUTO_SGT = True
        self.assertEqual(res["axes"]["x"]["motors"]["stepper_x"]["median_raw"], 60.)
        self.assertEqual(sim.scripts, [])

    def test_a_driver_that_does_not_answer(self):
        # 0.44.1 (R1-1): a motor that turns and gives no reading cannot be checked for a
        # stall: the test stops after the first stroke, nothing more moves
        sim = Sim()
        sim.drivers["stepper_y"].answers = False
        res = self.go(sim, expect=mech.MechError, AXIS="X")
        self.assertIn("stepper_y", self.meta["drag"]["axes"]["x"]["broke_off"])
        self.assertEqual(self.meta["drag"]["fault"]["kind"], "unchecked")
        self.assertEqual(len([m for m in sim.th.moves if abs(m["b"][0] - m["a"][0]) > 200.]), 1)
        self.assertIn("x", res["axes"])

    def test_only_the_constant_speed_part_is_used(self):
        sim = Sim()
        self.go(sim, AXIS="X")
        with open(os.path.join(self.dir, "raw", "drag.json")) as fh:
            raw = json.load(fh)["x"]["motors"]["stepper_x"]
        self.assertGreater(len(raw["raw"]), 300)
        self.assertEqual(sorted(set(raw["stroke"])), [0, 1, 2, 3, 4, 5])   # no warm-up
        self.assertTrue(any(v < 99. for v in raw["v"]))     # ramps are recorded ...
        res = drag.analyze(self.dir, self.meta)
        r = res["axes"]["x"]
        self.assertLess(r["motors"]["stepper_x"]["samples"], len(raw["raw"]))  # ... not used
        self.assertGreater(r["bins"][0], 10. + 5.)
        self.assertLess(r["bins"][-1], 290. - 5.)

    def test_a_record_of_moves_that_lags_is_waited_for(self):
        # the record holds a move only after Klipper was asked to finish it
        sim = Sim(load=spot("x", 120., 30., 0.4))
        sim.th.lazy = True
        res = self.go(sim, AXIS="X")
        self.assertEqual(res["axes"]["x"]["verdict"], "tight_spot")
        self.assertGreater(res["axes"]["x"]["motors"]["stepper_x"]["samples"], 400)
        # once per stroke: 0.44.1 reads the 2 warm-up strokes too (stall check)
        self.assertEqual(sim.th.flushes, 8)
        # without a lag Klipper is not asked for anything extra
        sim = Sim()
        self.go(sim, AXIS="X")
        self.assertEqual(sim.th.flushes, 0)

    def test_the_reading_is_placed_where_the_toolhead_was(self):
        # slow drivers (12 ms a read) at a high speed: the spot stays put
        sim = Sim(load=spot("x", 120., 30., 0.4), read_s=0.012)
        res = self.go(sim, AXIS="X", SPEED=150)
        f = [f for f in res["axes"]["x"]["findings"] if f["kind"] == "tight"]
        self.assertAlmostEqual(f[0]["at"], 120., delta=8.)
        self.assertFalse([f for f in res["axes"]["x"]["findings"] if f["kind"] == "one_way"])


class Safety(Whole, unittest.TestCase):
    def test_2209_spreadcycle_motors_are_switched_and_put_back(self):
        sim = Sim(semin=5, tcoolthrs=80)
        before = snapshot(sim)
        self.go(sim)
        for n, d in sim.drivers.items():
            fields = [h[1] for h in d.history]
            # per axis: StealthChop on and CoolStep off, then both back, in reverse
            self.assertEqual(fields, ["en_spreadcycle", "semin", "semin", "en_spreadcycle"] * 2)
            self.assertEqual([h[2] for h in d.history][:4], [0, 0, 5, 1])
        self.assertEqual(snapshot(sim), before)
        self.assertTrue(self.meta["drag"]["restored"])
        self.assertEqual(self.meta["errors"], [])
        self.assertTrue(any("switched to StealthChop" in m for m in sim.msgs))

    def test_klippers_default_for_a_spreadcycle_2209(self):
        # no stealthchop_threshold in printer.cfg: en_spreadcycle 1, tpwmthrs at its maximum
        sim = Sim(tpwmthrs=0xfffff, load=spot("x", 180., 30., 0.3))
        res = self.go(sim, AXIS="X")                # (go() checks that all is back)
        self.assertEqual(res["axes"]["x"]["verdict"], "tight_spot")
        for d in sim.drivers.values():
            self.assertEqual([h[1:] for h in d.history],
                             [("en_spreadcycle", 0), ("tpwmthrs", 0),
                              ("tpwmthrs", 0xfffff), ("en_spreadcycle", 1)])
        self.assertEqual(self.meta["drag"]["axes"]["x"]["stealth_tuned_first"],
                         ["stepper_x", "stepper_y"])

    def test_a_fresh_stealthchop_is_given_its_tuning_before_the_strokes(self):
        sim = Sim()
        self.go(sim, AXIS="X", PASSES=1)
        t_sw = sim.drivers["stepper_x"].history[0][0]
        mv = [m for m in sim.th.moves if m["t0"] >= t_sw]
        hold = 2 * (2 ** 20 + 2 * 2 ** 18) / 12e6 + 0.1     # exp_stealth.at1_hold: 0.36 s
        # stands after the switch, then a short slow move there and back
        self.assertGreaterEqual(mv[0]["t0"] - t_sw, hold - 1e-6)
        self.assertEqual([(round(m["d"], 3), m["v"]) for m in mv[:2]], [(2., 5.), (2., 5.)])
        # stands again at run current before the first warm-up stroke, and after each
        self.assertGreaterEqual(mv[2]["t0"] - mv[1]["t1"], hold - 1e-6)
        self.assertGreater(mv[2]["d"], 200.)
        self.assertGreaterEqual(mv[3]["t0"] - mv[2]["t1"], hold - 1e-6)
        self.assertGreaterEqual(mv[4]["t0"] - mv[3]["t1"], hold - 1e-6)
        # moderate acceleration, and a speed inside the datasheets' 60-300 RPM
        self.assertTrue(all(m["accel"] <= 1000. for m in mv[:6]))
        self.assertTrue(60. <= mv[2]["v"] / 40. * 60. <= 300.)
        # a driver that is in StealthChop anyway gets none of this
        sim = Sim(en_spreadcycle=0)
        self.go(sim, AXIS="X", PASSES=1)
        self.assertFalse([m for m in sim.th.moves if m["v"] == 5.])
        self.assertNotIn("stealth_tuned_first", self.meta["drag"]["axes"]["x"])

    def test_a_restore_that_fails_for_one_motor(self):
        sim = Sim(semin=5, tcoolthrs=80)
        before = snapshot(sim)
        sim.refuse = ("stepper_x", "en_spreadcycle", 1)     # only the way back fails
        meta = {"errors": [], "warnings": [], "tests": ["drivers", "drag"]}
        # 0.44.1 (RDM-07): a failed put-back raises a clear error once every
        # put-back was tried, and nothing moves after it (no return to the centre)
        with self.assertRaises(mech.MechError) as cm:
            drag.run(sim, Gcmd(CONFIRM=1, AXIS="X"), self.dir, list(sim.th.pos), meta)
        self.assertIn("not put back", str(cm.exception))
        self.assertIn("Nothing else was moved", str(cm.exception))
        self.assertNotEqual(sim.th.pos[:2], [150., 152.5])
        now = snapshot(sim)
        self.assertEqual(now["stepper_y"], before["stepper_y"])        # fully put back
        self.assertEqual(now["stepper_x"]["semin"], 5)                 # what could be, was
        self.assertEqual(now["stepper_x"]["en_spreadcycle"], 0)
        self.assertIs(meta["drag"]["restored"], False)
        self.assertEqual(len(meta["errors"]), 1)
        self.assertIn("stepper_x: en_spreadcycle was not put back to 1", meta["errors"][0])
        self.assertIn("restart Klipper", meta["errors"][0])
        res = drag.analyze(self.dir, meta)
        self.assertIs(res["restored"], False)
        self.assertEqual(res["axes"]["x"]["verdict"], "even")           # the readings are kept

    def test_5160_in_stealthchop_on_a_cartesian_printer(self):
        sim = Sim(kind="tmc5160", corexy=False, en_pwm_mode=1, tcoolthrs=0,
                  load=spot("y", 60., 30., 0.3))
        res = self.go(sim)
        self.assertEqual(sorted(res["axes"]["x"]["motors"]), ["stepper_x"])
        self.assertEqual(sorted(res["axes"]["y"]["motors"]), ["stepper_y"])
        self.assertEqual(res["axes"]["y"]["verdict"], "tight_spot")
        self.assertEqual(res["axes"]["x"]["verdict"], "even")
        # only the motor of the axis that moves is touched
        self.assertEqual([h[1:] for h in sim.drivers["stepper_x"].history],
                         [("en_pwm_mode", 0), ("tcoolthrs", 0xfffff),
                          ("tcoolthrs", 0), ("en_pwm_mode", 1)])
        self.assertEqual(res["axes"]["x"]["motors"]["stepper_x"]["reading"],
                         "sg_result (SpreadCycle)")

    def test_2240_is_read_in_the_mode_it_is_in(self):
        for mode, reading in ((1, "SG4_RESULT (StealthChop)"), (0, "sg_result (SpreadCycle)")):
            # (a usual reading of 700: above the 510 a TMC2209 ends at)
            sim = Sim(kind="tmc2240", en_pwm_mode=mode, tcoolthrs=10, base=700.)
            res = self.go(sim, AXIS="Y")
            self.assertEqual(res["axes"]["y"]["verdict"], "even")
            self.assertEqual(res["axes"]["y"]["motors"]["stepper_x"]["reading"], reading)
            self.assertEqual(sim.scripts, [])

    def test_stop_from_the_dashboard_puts_everything_back(self):
        sim = Sim()
        sim.stop_after = 5              # during the X passes
        res = self.go(sim, expect=Stopped)
        self.assertEqual(sim.th.state(sim.now)[1], 0.)
        self.assertTrue(os.path.exists(os.path.join(self.dir, "raw", "drag.json")))
        self.assertEqual(sorted(res["axes"]), ["x"])
        self.assertIn(res["axes"]["x"]["status"], ("ok", "unsure"))
        self.assertEqual(sim.th.pos, [150., 152.5, 20.])    # back where the run stands

    def test_stopped_in_the_first_pass_gives_no_verdict(self):
        sim = Sim(load=spot("x", 180., 30., 0.3))
        sim.stop_after = 3              # after the first measured stroke
        res = self.go(sim, expect=Stopped)
        r = res["axes"]["x"]
        self.assertEqual((r["status"], r["verdict"]), ("unsure", "no_verdict"))
        self.assertIn("ended before one whole pass of X, there and back, was measured",
                      r["text"][0])
        self.assertEqual(r["findings"], [])
        self.assertTrue(any(v is not None and v > 15. for v in r["load"]["fwd"]))   # still charted
        self.assertTrue(all(v is None for v in r["load"]["back"]))
        json.dumps(res)

    def test_a_failing_move_puts_everything_back(self):
        sim = Sim(semin=3)
        sim.th.fail_at = 4
        # (0.45.0, M3: the move back to the centre fails as well: that is said too)
        self.go(sim, expect=mech.MechError)
        self.assertTrue(self.meta["drag"]["restored"])
        self.assertEqual(self.meta["drag"]["fault"]["kind"], "return")

    def test_inside_the_limits_and_never_above_max_velocity(self):
        sim = Sim(vmax=45., x=(-5., 120.), y=(0., 130.))
        res = self.go(sim)                       # (_move checks every target)
        self.assertLessEqual(sim.th.max_seen, 45.)
        self.assertEqual(res["axes"]["x"]["speed"], 45.)
        self.assertEqual(res["axes"]["x"]["range"], [5., 110.])
        self.assertTrue(any("max_velocity" in n for n in res["axes"]["x"]["notes"]))
        # the other axis stands in the middle of its travel
        xs = [m for m in sim.th.moves if abs(m["b"][0] - m["a"][0]) > 50.]
        self.assertTrue(all(abs(m["b"][1] - 65.) < 1e-6 for m in xs))

    def test_a_speed_the_printer_holds_lower_is_reported_as_it_was(self):
        sim = Sim()
        sim.th.vmax = 48.                # (a limit Klipper applies by itself)
        res = self.go(sim, AXIS="X", SPEED=80)
        r = res["axes"]["x"]
        self.assertEqual(r["speed"], 48.)
        self.assertEqual(r["verdict"], "even")
        self.assertTrue(any("held the speed at 48 mm/s (80 mm/s was asked for)" in n
                            for n in r["notes"]))

    def test_a_speed_too_low_for_the_reading_is_said(self):
        sim = Sim()
        res = self.go(sim, AXIS="X", SPEED=20)
        self.assertTrue(any("0.5 turns per second" in n and "rule of thumb" in n
                            for n in res["axes"]["x"]["notes"]))

    def test_the_command_refuses_before_anything_moves(self):
        sim = Sim()
        for kv, word in (({"SPEED": 900}, "max_velocity"), ({"AXIS": "Z"}, "AXIS"),
                         ({"SPEED": 2}, "at least"), ({"PASSES": 40}, "PASSES")):
            with self.assertRaises(Gcmd.error) as c:
                drag.cmd_test_drag(sim, Gcmd(CONFIRM=1, **kv))
            self.assertIn(word, str(c.exception))
        drag.cmd_test_drag(sim, Gcmd())                 # not confirmed
        self.assertEqual(sim.executed, [])
        sim.printing = True
        with self.assertRaises(Gcmd.error):
            drag.cmd_test_drag(sim, Gcmd(CONFIRM=1))
        sim.printing, sim.task = False, "run 1: belts"
        with self.assertRaises(Gcmd.error) as c:
            drag.cmd_test_drag(sim, Gcmd(CONFIRM=1))
        self.assertIn("refused while", str(c.exception))
        sim.task = None
        drag.cmd_test_drag(sim, Gcmd(CONFIRM=1))
        self.assertEqual(sim.executed, [["drivers", "drag"]])
        self.assertEqual(sim.th.moves, [])

    def test_no_usable_driver_is_refused_with_the_reason(self):
        sim = Sim(kind="tmc2208")
        with self.assertRaises(Gcmd.error) as c:
            drag.cmd_test_drag(sim, Gcmd(CONFIRM=1))
        self.assertIn("no StallGuard", str(c.exception))
        self.assertEqual(sim.executed, [])
        with self.assertRaises(mech.MechError):
            drag.run(sim, Gcmd(CONFIRM=1), self.dir, list(sim.th.pos),
                     {"errors": [], "warnings": []})
        self.assertEqual(sim.th.moves, [])


class Current(Whole, unittest.TestCase):
    """The lower motor current for the measurement (0.43.1)."""

    def test_current_plan(self):
        p = drag.current_plan(0.8, 0.8, 25)
        self.assertEqual((p["ok"], p["target"], p["floor"], p["back"]), (True, 0.6, 0.36, 0.8))
        self.assertTrue(drag.current_plan(0.8, 0.8, 50)["ok"])            # 0.40 A >= 0.36 A
        # the driver reports the nearest step: printer.cfg's value is handed back
        self.assertEqual(drag.current_plan(0.795, 0.8, 25)["back"], 0.8)
        # a current changed while Klipper runs: what the driver reports is handed back
        self.assertEqual(drag.current_plan(0.6, 0.8, 10)["back"], 0.6)
        # the floor: a share of the configured current ...
        p = drag.current_plan(0.6, 0.8, 50)
        self.assertFalse(p["ok"])
        self.assertIn("would set 0.30 A", p["why"])
        self.assertIn("0.36 A", p["why"])
        self.assertIn("smaller reduction", p["why"])
        # ... and an absolute one
        p = drag.current_plan(0.4, 0.4, 50)
        self.assertEqual((p["ok"], p["floor"]), (False, 0.25))
        self.assertTrue(drag.current_plan(0.4, 0.4, 25)["ok"])
        self.assertTrue(drag.current_plan(0.1, 0.1, 0)["ok"])              # no cut: nothing to refuse

    def test_default_is_a_quarter_less_and_it_is_put_back(self):
        # 0.44.0: a quarter less on drivers read in SpreadCycle (TMC5160);
        # none on a TMC2209 (test_default_none_in_stealthchop)
        sim = Sim(kind="tmc5160", load=spot("x", 180., 30., 0.2))
        res = self.go(sim, CURRENT_CUT=None)                  # (go() checks that all is back)
        self.assertEqual(self.meta["drag"]["current_cut"], 25.)
        self.assertEqual(res["current_cut"], 25.)
        for ax in "xy":
            r = res["axes"][ax]
            self.assertEqual(r["current_cut"], 25.)
            for n in ("stepper_x", "stepper_y"):
                self.assertEqual(r["motors"][n]["current"], {"run": 0.8, "test": 0.6, "cut": 25.})
        self.assertEqual(res["axes"]["x"]["verdict"], "tight_spot")
        self.assertEqual(res["axes"]["y"]["verdict"], "even")
        self.assertTrue(any("stepper_x: run current 0.80 A, 0.60 A for the measurement (25 % less)" in m
                            for m in sim.msgs))
        self.assertEqual(self.meta["errors"], [])
        self.assertTrue(self.meta["drag"]["restored"])
        cur = [sc for sc in sim.scripts if sc.startswith("SET_TMC_CURRENT")]
        self.assertEqual(cur[:2], ["SET_TMC_CURRENT STEPPER=stepper_x CURRENT=0.600000",
                                   "SET_TMC_CURRENT STEPPER=stepper_y CURRENT=0.600000"])
        # these motors go back to SpreadCycle: no StealthChop tuning move at the end
        self.assertNotIn("stealth_tuned_after", self.meta["drag"]["axes"]["x"])
        self.assertEqual(len(cur), 8)                   # two motors, two axes, there and back

    def test_default_none_in_stealthchop(self):
        # 0.44.0 (finding 44): TMC2209 reads in StealthChop: no reduction
        sim = Sim(load=spot("x", 180., 30., 0.2))
        res = self.go(sim, AXIS="X", CURRENT_CUT=None)
        self.assertEqual(self.meta["drag"]["current_cut"], 0.)
        self.assertTrue(self.meta["drag"]["current_cut_default"])
        self.assertIn("StealthChop", self.meta["drag"]["current_cut_why"])
        self.assertFalse([sc for sc in sim.scripts if "CURRENT" in sc])
        info = drag.info(sim)
        self.assertEqual(info["cut_defaults"], {"X": 0, "Y": 0, "XY": 0})
        self.assertIn("StealthChop", info["cut_why"]["XY"])
        info = drag.info(Sim(kind="tmc5160"))
        self.assertEqual(info["cut_defaults"], {"X": 25, "Y": 25, "XY": 25})
        self.assertIn("25 % less", info["cut_why"]["X"])

    def test_no_cut_makes_no_current_call_at_all(self):
        sim = Sim()
        res = self.go(sim, AXIS="X", CURRENT_CUT=0)
        self.assertFalse([sc for sc in sim.scripts if "CURRENT" in sc])
        self.assertFalse([h for d in sim.drivers.values() for h in d.history if h[1] == "@current"])
        m = res["axes"]["x"]["motors"]["stepper_x"]
        self.assertEqual(m["current"], {"run": 0.8, "test": 0.8, "cut": 0.})
        self.assertEqual(res["current_cut"], 0.)

    def test_order_for_a_switched_2209(self):
        sim = Sim(semin=5, tcoolthrs=80)
        self.go(sim, AXIS="X", PASSES=1, CURRENT_CUT=25)
        d = sim.drivers["stepper_x"]
        self.assertEqual([h[1:] for h in d.history],
                         [("en_spreadcycle", 0), ("semin", 0), ("@current", 0.6),
                          ("@current", 0.8), ("semin", 5), ("en_spreadcycle", 1)])
        t_cur = d.history[2][0]
        mv = [m for m in sim.th.moves if m["t0"] >= d.history[0][0]]
        hold = 2 * (2 ** 20 + 2 * 2 ** 18) / 12e6 + 0.1
        # the current is lowered before the standstill, the short move and the warm-up:
        # the driver tunes its StealthChop for the current of the measurement
        self.assertGreaterEqual(mv[0]["t0"] - t_cur, hold - 1e-6)
        self.assertEqual([round(m["d"], 3) for m in mv[:2]], [2., 2.])
        self.assertGreater(mv[2]["d"], 200.)
        # and it is put back only when the last stroke is over
        self.assertGreaterEqual(d.history[3][0], max(m["t1"] for m in mv if m["d"] > 200.) - 1e-6)

    def test_a_driver_already_in_stealthchop_tunes_again_at_the_lower_current(self):
        sim = Sim(en_spreadcycle=0)
        self.go(sim, AXIS="X", PASSES=1, CURRENT_CUT=25)
        ax = self.meta["drag"]["axes"]["x"]
        self.assertEqual(ax["stealth_tuned_first"], ["stepper_x", "stepper_y"])
        # ... and once more at its own current when the test is over: it stays in StealthChop
        self.assertEqual(ax["stealth_tuned_after"], ["stepper_x", "stepper_y"])
        d = sim.drivers["stepper_x"]
        t_back = [h[0] for h in d.history if h[1] == "@current"][-1]
        slow = [m for m in sim.th.moves if m["v"] == 5.]
        self.assertEqual(len(slow), 4)
        hold = 2 * (2 ** 20 + 2 * 2 ** 18) / 12e6 + 0.1
        self.assertGreaterEqual(slow[2]["t0"] - t_back, hold - 1e-6)      # stands, then the short move
        after = [m for m in sim.th.moves if m["t0"] > slow[3]["t1"]]
        self.assertGreaterEqual(after[0]["t0"] - slow[3]["t1"], hold - 1e-6)   # stands again
        self.assertEqual(d.amps(), 0.8)
        # with the current left alone there is nothing to tune again
        sim = Sim(en_spreadcycle=0)
        self.go(sim, AXIS="X", PASSES=1, CURRENT_CUT=0)
        self.assertNotIn("stealth_tuned_after", self.meta["drag"]["axes"]["x"])
        self.assertFalse([m for m in sim.th.moves if m["v"] == 5.])

    def test_order_for_an_sgt_search(self):
        # StallGuard2: at the lower current the reading is higher by itself (less loss in the
        # motor); the search must see it as it will be measured, so the current comes first
        sim = Sim(kind="tmc5160", corexy=False, base=60., tcoolthrs=0, en_pwm_mode=1)
        res = self.go(sim, AXIS="X", CURRENT_CUT=25)
        d = sim.drivers["stepper_x"]
        self.assertEqual([h[1:] for h in d.history],
                         [("en_pwm_mode", 0), ("tcoolthrs", 0xfffff), ("@current", 0.6), ("sgt", 2),
                          ("sgt", 4), ("sgt", 0), ("@current", 0.8), ("tcoolthrs", 0),
                          ("en_pwm_mode", 1)])
        self.assertEqual(res["axes"]["x"]["motors"]["stepper_x"]["sgt"], 4)
        self.assertEqual(sim.drivers["stepper_y"].history, [])      # the other axis's motor is not touched

    def test_the_floor_refuses_before_anything_moves(self):
        sim = Sim()
        for d in sim.drivers.values():
            d.set_current(0.4)
            d.amps0 = 0.4
        for n in ("stepper_x", "stepper_y"):
            sim.info["steppers"][n]["driver"]["run_current"] = 0.4
        with self.assertRaises(Gcmd.error) as c:
            drag.cmd_test_drag(sim, Gcmd(CONFIRM=1, CURRENT_CUT=50))
        msg = str(c.exception)
        self.assertIn("CURRENT_CUT=50 refused", msg)
        self.assertIn("would set 0.20 A", msg)
        self.assertIn("never under 0.25 A", msg)
        self.assertIn("Nothing moved", msg)
        self.assertEqual((sim.executed, sim.scripts, sim.th.moves), ([], [], []))
        with self.assertRaises(mech.MechError):
            drag.run(sim, Gcmd(CONFIRM=1, CURRENT_CUT=50), self.dir, list(sim.th.pos),
                     {"errors": [], "warnings": []})
        self.assertEqual((sim.scripts, sim.th.moves), ([], []))
        drag.cmd_test_drag(sim, Gcmd(CONFIRM=1, CURRENT_CUT=25))       # 0.30 A: allowed
        self.assertEqual(sim.executed, [["drivers", "drag"]])
        for bad in (60, -5):
            with self.assertRaises(Gcmd.error):
                drag.cmd_test_drag(sim, Gcmd(CONFIRM=1, CURRENT_CUT=bad))

    def test_stop_puts_the_current_back(self):
        sim = Sim()
        sim.stop_after = 4
        self.go(sim, expect=Stopped, CURRENT_CUT=40)
        self.assertEqual([d.amps() for d in sim.drivers.values()], [0.8, 0.8])
        self.assertEqual(self.meta["drag"]["axes"]["x"]["ended"], "stopped")
        self.assertNotIn("broke_off", self.meta["drag"]["axes"]["x"])

    def test_a_failing_move_puts_the_current_back_and_is_reported(self):
        sim = Sim()
        sim.th.fail_at = 6
        res = self.go(sim, expect=mech.MechError, AXIS="X", CURRENT_CUT=40)
        self.assertEqual([d.amps() for d in sim.drivers.values()], [0.8, 0.8])
        self.assertTrue(self.meta["drag"]["restored"])
        t = " ".join(res["axes"]["x"]["text"])
        self.assertIn("The test broke off during a stroke (Move out of range)", t)
        self.assertIn("home the printer again", t)
        self.assertIn("40 % lower than usual", t)
        self.assertIn("smaller reduction", t)

    def test_a_field_that_cannot_be_put_back_does_not_keep_the_current_from_going_back(self):
        sim = Sim(semin=5, tcoolthrs=80)
        before = snapshot(sim)
        sim.refuse = ("stepper_x", "semin", 5)
        meta = {"errors": [], "warnings": [], "tests": ["drivers", "drag"]}
        # 0.44.1 (RDM-07): a failed put-back raises a clear error once every
        # put-back was tried, and nothing moves after it (no return to the centre)
        with self.assertRaises(mech.MechError) as cm:
            drag.run(sim, Gcmd(CONFIRM=1, AXIS="X", CURRENT_CUT=25), self.dir, list(sim.th.pos), meta)
        self.assertIn("not put back", str(cm.exception))
        self.assertIn("Nothing else was moved", str(cm.exception))
        self.assertNotEqual(sim.th.pos[:2], [150., 152.5])
        now = snapshot(sim)
        self.assertEqual(now["stepper_y"], before["stepper_y"])
        self.assertEqual((now["stepper_x"]["irun"], now["stepper_x"]["ihold"]), (15, 15))
        self.assertEqual(now["stepper_x"]["en_spreadcycle"], 1)
        self.assertEqual(now["stepper_x"]["semin"], 0)
        self.assertIs(meta["drag"]["restored"], False)
        self.assertEqual(len(meta["errors"]), 1)

    def test_a_refused_current_still_leaves_the_driver_as_it_was(self):
        # Klipper refuses the command on the way back: the driver's current fields are
        # written back all the same, so it does not stay at the lower current
        sim = Sim(semin=5, tcoolthrs=80)
        before = snapshot(sim)
        sim.refuse = ("stepper_x", "current", "back")
        meta = {"errors": [], "warnings": [], "tests": ["drivers", "drag"]}
        drag.run(sim, Gcmd(CONFIRM=1, AXIS="X", CURRENT_CUT=25), self.dir, list(sim.th.pos), meta)
        self.assertEqual(snapshot(sim), before)
        h = [x[1:] for x in sim.drivers["stepper_x"].history]
        self.assertEqual(h[3:5], [("irun", 15), ("ihold", 15)])
        self.assertIs(meta["drag"]["restored"], True)
        self.assertEqual(meta["errors"], [])

    def test_a_current_that_cannot_be_put_back_for_one_motor(self):
        # the command is refused and the driver cannot be written either
        sim = Sim(semin=5, tcoolthrs=80)
        before = snapshot(sim)
        sim.refuse = ("stepper_x", "current", "back")
        real = sim.run_script_from_command

        def run_script(script):
            if script.startswith("SET_TMC_FIELD STEPPER=stepper_x FIELD=irun"):
                sim.scripts.append(script)
                raise Exception("Unable to write tmc uart 'stepper_x' register IHOLD_IRUN")
            real(script)
        sim.run_script_from_command = run_script
        meta = {"errors": [], "warnings": [], "tests": ["drivers", "drag"]}
        # 0.44.1 (RDM-07): a failed put-back raises a clear error once every
        # put-back was tried, and nothing moves after it (no return to the centre)
        with self.assertRaises(mech.MechError) as cm:
            drag.run(sim, Gcmd(CONFIRM=1, AXIS="X", CURRENT_CUT=25), self.dir, list(sim.th.pos), meta)
        self.assertIn("not put back", str(cm.exception))
        self.assertIn("Nothing else was moved", str(cm.exception))
        self.assertNotEqual(sim.th.pos[:2], [150., 152.5])
        now = snapshot(sim)
        self.assertEqual(now["stepper_y"], before["stepper_y"])        # fully put back
        self.assertEqual(now["stepper_x"]["irun"], 11)                 # still at 0.60 A
        self.assertEqual((now["stepper_x"]["semin"], now["stepper_x"]["en_spreadcycle"]), (5, 1))
        self.assertIs(meta["drag"]["restored"], False)
        self.assertEqual(len(meta["errors"]), 1)
        self.assertIn("stepper_x: the run current was not put back to 0.80 A", meta["errors"][0])
        self.assertIn("restart Klipper", meta["errors"][0])
        self.assertIs(drag.analyze(self.dir, meta)["restored"], False)

    def test_kalico_a_refused_current_is_reported_because_kalico_remembers_one(self):
        sim = Sim()
        for d in sim.drivers.values():
            d.helper = KalicoHelper(d, 0.8)
            d.cmd = CmdHelper(d.helper)
        before = snapshot(sim)
        sim.refuse = ("stepper_x", "current", "back")
        meta = {"errors": [], "warnings": [], "tests": ["drivers", "drag"]}
        # 0.44.1 (RDM-07): a failed put-back raises a clear error once every
        # put-back was tried, and nothing moves after it (no return to the centre)
        with self.assertRaises(mech.MechError) as cm:
            drag.run(sim, Gcmd(CONFIRM=1, AXIS="X", CURRENT_CUT=25), self.dir, list(sim.th.pos), meta)
        self.assertIn("not put back", str(cm.exception))
        self.assertIn("Nothing else was moved", str(cm.exception))
        self.assertNotEqual(sim.th.pos[:2], [150., 152.5])
        self.assertEqual(snapshot(sim), before)                         # the driver itself is as it was
        self.assertEqual(sim.drivers["stepper_x"].helper.req_run_current, 0.6)
        self.assertEqual(sim.drivers["stepper_y"].helper.req_run_current, 0.8)
        self.assertIs(meta["drag"]["restored"], False)
        self.assertIn("stepper_x: the run current was not put back", meta["errors"][0])

    def test_the_current_handed_back_is_never_above_what_klipper_accepts(self):
        # at the top of the driver's range the reported current can lie half a step above
        # the most SET_TMC_CURRENT takes: handed back as it is, it would be refused
        sim = Sim()
        for n, d in sim.drivers.items():
            d.fields.values.update(irun=31, ihold=31)      # 1.60 A, set while Klipper ran
            d.amps0 = 1.6
            d.helper.max = 1.58
        self.go(sim, AXIS="X", CURRENT_CUT=25)              # (go() compares every field)
        back = [sc for sc in sim.scripts if sc.startswith("SET_TMC_CURRENT STEPPER=stepper_x")][-1]
        self.assertEqual(back, "SET_TMC_CURRENT STEPPER=stepper_x CURRENT=1.580000")
        self.assertEqual(self.meta["errors"], [])
        self.assertEqual(sim.drivers["stepper_x"].amps(), 1.6)

    def test_kalico_gets_its_remembered_run_current_back(self):
        sim = Sim()
        for d in sim.drivers.values():
            d.helper = KalicoHelper(d, 0.8123456)      # run_current: 0.8123456 in printer.cfg
            d.cmd = CmdHelper(d.helper)
        self.go(sim, AXIS="X", CURRENT_CUT=25)
        back = [sc for sc in sim.scripts if sc.startswith("SET_TMC_CURRENT STEPPER=stepper_x")][-1]
        self.assertEqual(back, "SET_TMC_CURRENT STEPPER=stepper_x CURRENT=0.812346")
        self.assertAlmostEqual(sim.drivers["stepper_x"].helper.req_run_current, 0.8123456, places=6)

    def test_kalico_a_cut_that_would_shut_klipper_down_is_refused(self):
        # driver_CS fixed: Kalico scales the current with GLOBALSCALER alone and stops
        # Klipper when that comes out below 32. Here it is 60 at 0.8 A.
        def kalico():
            sim = Sim(kind="tmc5160", corexy=False, tcoolthrs=40)
            d = sim.drivers["stepper_x"]
            d.fields.field_to_register["globalscaler"] = "GLOBALSCALER"
            d.fields.values["globalscaler"] = d.scaler0 = 60
            d.helper = KalicoHelper(d, 0.8, cs=15)
            d.cmd = CmdHelper(d.helper)
            return sim, d
        sim, d = kalico()
        with self.assertRaises(Gcmd.error) as c:
            drag.cmd_test_drag(sim, Gcmd(CONFIRM=1, AXIS="X", CURRENT_CUT=50))
        msg = str(c.exception)
        self.assertIn("CURRENT_CUT=50 refused", msg)
        self.assertIn("GLOBALSCALER of about 30", msg)
        self.assertIn("Kalico shuts Klipper down below 32", msg)
        self.assertIn("driver_CS is fixed", msg)
        self.assertIn("Nothing moved", msg)
        self.assertEqual((sim.executed, sim.scripts, sim.th.moves), ([], [], []))
        with self.assertRaises(mech.MechError):
            drag.run(sim, Gcmd(CONFIRM=1, AXIS="X", CURRENT_CUT=50), self.dir, list(sim.th.pos),
                     {"errors": [], "warnings": []})
        self.assertFalse(d.helper.shutdown)
        # 25 % less: 45, allowed, and nothing shuts down on the way
        sim, d = kalico()
        self.go(sim, AXIS="X", CURRENT_CUT=25)
        self.assertFalse(d.helper.shutdown)
        self.assertEqual(d.fields.values["globalscaler"], 60)
        # the same driver without a fixed CS: Kalico holds the scaler at 32 itself
        p = drag.current_plan(0.8, 0.8, 50, {"scaler_risk": False, "scaler": 60, "ref": 0.8})
        self.assertTrue(p["ok"])
        f = drag.helper_facts(KalicoHelper(d, 0.8), {"globalscaler": 60}, "tmc5160 stepper_x")
        self.assertFalse(f["scaler_risk"])
        f = drag.helper_facts(KalicoHelper(d, 0.8), {"globalscaler": 60}, "tmc2240 stepper_x")
        self.assertTrue(f["scaler_risk"])                   # a TMC2240 on Kalico: always checked
        self.assertFalse(drag.helper_facts(Helper(d), {"globalscaler": 60}, "tmc5160 stepper_x")["scaler_risk"])

    def test_a_current_handed_back_one_step_off_is_set_right_field_by_field(self):
        sim = Sim()
        for n in ("stepper_x", "stepper_y"):
            del sim.info["steppers"][n]["driver"]["run_current"]       # not known from printer.cfg
            sim.drivers[n].drift = True
        self.go(sim, AXIS="X", CURRENT_CUT=25)              # (go() compares every field)
        h = [x[1:] for x in sim.drivers["stepper_x"].history]
        self.assertEqual(h[-4:-1], [("@current", 0.75), ("irun", 15), ("ihold", 15)])
        self.assertEqual(sim.drivers["stepper_x"].amps(), 0.8)

    def test_a_driver_whose_current_cannot_be_set(self):
        sim = Sim()
        sim.drivers["stepper_y"].can_set_current = False
        res = self.go(sim, AXIS="X", CURRENT_CUT=25)
        self.assertFalse([sc for sc in sim.scripts if sc.startswith("SET_TMC_CURRENT STEPPER=stepper_y")])
        self.assertEqual(len([sc for sc in sim.scripts if sc.startswith("SET_TMC_CURRENT STEPPER=stepper_x")]), 2)
        r = res["axes"]["x"]
        self.assertTrue(any("stepper_y: Klipper cannot set this driver's current" in n for n in r["notes"]))
        self.assertNotIn("current", r["motors"]["stepper_y"])
        self.assertEqual(r["motors"]["stepper_x"]["current"]["test"], 0.6)

    def test_a_reading_that_falls_to_zero_is_called_a_possible_stall(self):
        # a spot that takes 60 % of the motor at full current: at half the current it stalls
        # 0.44.1 (RDM-07): the stall stops the test in the stroke it happens in (here
        # the first warm-up stroke), nothing moves after it, and the result says so
        sim = Sim(load=spot("x", 180., 30., 0.6))
        res = self.go(sim, expect=mech.MechError, AXIS="X", CURRENT_CUT=50)
        r = res["axes"]["x"]
        self.assertEqual(r["verdict"], "stall", r["text"])
        f = r["findings"][0]
        self.assertEqual(f["kind"], "stall")
        self.assertAlmostEqual(f["at"], 180., delta=10.)
        self.assertRegex(r["text"][0], r"fell to (near )?zero.* at about X = 1")
        self.assertIn("may have lost steps", r["text"][0])
        self.assertIn("50 % lower than usual", r["text"][0])
        self.assertIn("smaller reduction", r["text"][0])
        self.assertTrue(any("moved nothing after that" in t for t in r["text"]))
        self.assertIn("possible stall at about X = 1", drag.summary_lines(res)[0])
        self.assertIn("home again", drag.summary_lines(res)[0])
        self.assertTrue(r["check"][0].startswith("Home the printer again"))
        # the same rail at the usual current: a tight spot, no stall
        sim = Sim(load=spot("x", 180., 30., 0.6))
        res = self.go(sim, AXIS="X", CURRENT_CUT=0)
        self.assertEqual(res["axes"]["x"]["verdict"], "tight_spot")
        # a driver that reports nothing at all (always 0) is not called a stall (0.44.1:
        # but the test stops, as it cannot tell)
        sim = Sim(base=0., noise=0.)
        res = self.go(sim, expect=mech.MechError, AXIS="X", CURRENT_CUT=25)
        self.assertEqual(res["axes"]["x"]["verdict"], "none")

    def test_scattered_zeros_on_a_low_reading_are_not_a_stall(self):
        # StallGuard2, usual reading 45 with 20 counts of noise: zeros here and there.
        # 0.44.1 (R1-1): not called a stall, but such a reading cannot show one either,
        # so the test stops after the first stroke (without the SGT search; 0.45.1:
        # with it SGT is raised on the slow strokes, see test_0451_B_rehome)
        for auto in (False,):
            drag.AUTO_SGT = auto
            try:
                sim = Sim(kind="tmc5160", corexy=False, base=45., noise=20., tcoolthrs=40)
                res = self.go(sim, expect=mech.MechError, AXIS="X", CURRENT_CUT=0)
            finally:
                drag.AUTO_SGT = True
            r = res["axes"]["x"]
            self.assertNotEqual(r["verdict"], "stall", r["text"])
            self.assertFalse([f for f in r["findings"] if f["kind"] == "stall"])
            self.assertEqual(self.meta["drag"]["fault"]["kind"], "unchecked")
            self.assertIn("cannot be told apart", self.meta["drag"]["axes"]["x"]["broke_off"])
            self.assertFalse([h for h in sim.drivers["stepper_x"].history if h[1] == "sgt"])

    def test_a_tight_spot_stands_out_more_at_the_lower_current(self):
        rise = {}
        for cut in (0, 25):
            sim = Sim(load=spot("x", 180., 30., 0.12))
            res = self.go(sim, AXIS="X", CURRENT_CUT=cut)
            rise[cut] = [f for f in res["axes"]["x"]["findings"] if f["kind"] == "tight"][0]["rise"]
        self.assertGreater(rise[25], rise[0] * 1.2)

    def test_phase_correction_sees_the_changed_current_and_its_return(self):
        from motioncal.phase import engine
        table = {"irun": 15, "en_spreadcycle": 1, "tpwmthrs": 0, "mres": 4}
        self.assertTrue(engine.fingerprint_diff(table, dict(table, irun=11)))     # muted
        self.assertEqual(engine.fingerprint_diff(table, dict(table)), [])         # back

    def test_info_carries_what_the_dashboard_needs_for_the_drop_down(self):
        sim = Sim()
        out = drag.info(sim)
        self.assertEqual((out["current_cuts"], out["current_cut_default"], out["speed_default"]),
                         ([0, 10, 25, 40, 50], 25., 100.))
        c = out["axes"]["x"]["motors"][0]["current"]
        self.assertEqual((c["can"], c["now"], c["floor"]), (True, 0.8, 0.36))
        self.assertEqual(sim.scripts, [])
        json.dumps(out)


class Info(unittest.TestCase):
    def test_info_says_what_is_read_and_what_is_switched(self):
        sim = Sim(autotune=("stepper_x",), semin=4)
        out = drag.info(sim)
        json.dumps(out)
        self.assertTrue(out["available"])
        x = out["axes"]["x"]
        self.assertEqual((x["ok"], x["speed"], x["lo"], x["hi"]), (True, 100., 10., 290.))
        self.assertEqual([m["stepper"] for m in x["motors"]], ["stepper_x", "stepper_y"])
        m = x["motors"][0]
        self.assertEqual((m["driver"], m["mode_now"], m["source"]), ("tmc2209", "SpreadCycle", "StealthChop"))
        self.assertIn("StealthChop", m["switch"])
        self.assertTrue(m["autotune"] and m["coolstep_off"])
        self.assertTrue(any("TMC Autotune" in n for n in m["notes"]))
        self.assertEqual(m["turns_per_s"], 2.5)
        self.assertEqual(sim.scripts, [])           # asking changes nothing
        self.assertEqual(mech.info(sim)["drag"]["available"], True)

    def test_info_when_nothing_can_be_read(self):
        sim = Sim(kind="tmc2208")
        out = drag.info(sim)
        self.assertFalse(out["available"])
        self.assertIn("no StallGuard", out["why"])
        sim = Sim(drivers={})
        out = drag.info(sim)
        self.assertFalse(out["available"])
        self.assertIn("no Trinamic driver", out["why"])

    def test_one_axis_can_be_measured_when_the_other_cannot(self):
        sim = Sim(corexy=False)
        sim.drivers["stepper_y"] = Driver("tmc2208", sim)
        sim.info["steppers"]["stepper_y"]["driver"]["section"] = "tmc2208 stepper_y"
        out = drag.info(sim)
        self.assertTrue(out["available"])
        self.assertTrue(out["axes"]["x"]["ok"])
        self.assertFalse(out["axes"]["y"]["ok"])
        self.assertIn("no StallGuard", out["axes"]["y"]["why"])

    def test_a_short_axis_is_refused(self):
        sim = Sim(x=(0., 60.))
        out = drag.info(sim)
        self.assertFalse(out["axes"]["x"]["ok"])
        self.assertIn("too short", out["axes"]["x"]["why"])


class LiveLoop:
    """The reading loop on Klipper's own reactor (and Kalico's when a
    checkout is there), in real time: it must come round often enough and
    never hold the loop (tests/test_main_loop.py: 0.45 s is fatal, 0.15 s the
    limit here)."""
    module = None

    def test_reading_while_a_move_runs_leaves_the_loop_free(self):
        from test_main_loop import run_on_loop
        reactor = self.module.Reactor()
        try:
            base = reactor.monotonic()

            class Host:
                def lookup_object(self, name, default=None):
                    return self

                def estimated_print_time(self, eventtime):
                    return eventtime - base

                def _inline_work(self):
                    return False

            class Chip:
                """A driver on a UART: a read takes 6 ms, during which the
                loop runs."""
                reads = 0

                def __init__(self):
                    self.mcu_tmc, self.fields = self, Fields("tmc2209")

                def get_register(self, reg):
                    Chip.reads += 1
                    reactor.pause(reactor.monotonic() + 0.006)
                    return 180

            ml = Host()
            ml.printer, ml.reactor = ml, reactor
            motors = [{"stepper": n, "reg": "SG_RESULT", "field": "sg_result"}
                      for n in ("stepper_x", "stepper_y")]
            objs = {m["stepper"]: Chip() for m in motors}
            t0 = (reactor.monotonic() - base) + 0.35
            t1 = t0 + 1.2
            res, got, took = run_on_loop(
                reactor, lambda: drag._sample_stroke(ml, motors, objs, t0, t1))
        finally:
            try:
                reactor.finalize()
            except Exception:
                pass
        self.assertLess(res["worst_s"], 0.15)
        for n in ("stepper_x", "stepper_y"):
            g = got[n]
            # a round of two reads takes 12 ms, then the rest of the 25 ms period
            self.assertGreater(len(g["raw"]), 30)
            self.assertLessEqual(len(g["raw"]), 49)
            self.assertGreaterEqual(min(g["t"]), t0)        # nothing before the move
            self.assertLess(max(g["t"]), t1 + 0.02)
            self.assertEqual(g["failed"], 0)
            gaps = [b - a for a, b in zip(g["t"], g["t"][1:])]
            self.assertLess(max(gaps), 0.12)
        self.assertLess(took, 1.2 + 0.35 + 0.5)


def _live_classes():
    try:
        from test_autostart import CHECKOUTS, load_reactor
    except Exception:
        return
    for path in CHECKOUTS:
        mod = load_reactor(path)
        if mod is None:
            continue
        name = "LiveLoop_" + "".join(c if c.isalnum() else "_" for c in path)
        globals()[name] = type(name, (LiveLoop, unittest.TestCase), {"module": mod})


_live_classes()


if __name__ == "__main__":
    unittest.main()
