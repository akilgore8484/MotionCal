"""Lost-steps check (0.43.0, motioncal/mech/steps.py): the arithmetic, the
reading of a print file and of a homing macro, and the command against a
stand-in printer of its own: motors that keep a step count, a toolhead that
can be pushed out of place without the count noticing (lost steps, a jumped
belt), and homing that finds the real position again with a little scatter.

This file may be distributed under the terms of the GNU GPLv3 license."""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from motioncal import webapi                         # noqa: E402
from motioncal.mech import MechError                 # noqa: E402
from motioncal.mech import steps                     # noqa: E402

try:
    import jinja2
except ImportError:                                  # pragma: no cover
    jinja2 = None

COREXY = {"stepper_x": (1., 1., 0.), "stepper_y": (1., -1., 0.), "stepper_z": (0., 0., 1.)}
CART = {"stepper_x": (1., 0., 0.), "stepper_y": (0., 1., 0.), "stepper_z": (0., 0., 1.)}
SD = 0.0125         # mm per microstep: 40 mm, 200 full steps, 16 microsteps


def motors(kin="corexy", full4=0.8, tooth=2.):
    g = COREXY if kin == "corexy" else CART
    return {n: {"step_dist": SD, "gradient": list(g[n][:2]), "full4_mm": full4,
                "tooth_mm": tooth} for n in ("stepper_x", "stepper_y")}


def raw(shift_a=0., shift_b=0., scat_a=0., scat_b=0., kin="corexy", **over):
    """What a check records, from motor shifts in mm."""
    c0 = {"stepper_x": 10000, "stepper_y": -4000}
    c1 = {"stepper_x": c0["stepper_x"] - round(shift_a / SD),
          "stepper_y": c0["stepper_y"] - round(shift_b / SD)}
    c2 = {"stepper_x": c1["stepper_x"] - round(scat_a / SD),
          "stepper_y": c1["stepper_y"] - round(scat_b / SD)}
    out = {"time": 1., "tolerance": 0.1, "kinematics": kin, "state": "done",
           "motors": motors(kin), "counts": [c0, c1, c2]}
    out.update(over)
    return out


class Arithmetic(unittest.TestCase):
    def test_corexy_and_cartesian(self):
        g = {n: v[:2] for n, v in COREXY.items() if n != "stepper_z"}
        # motor A alone moved 0.8 mm: the toolhead moved along the diagonal
        x, y = steps.to_xy(g, {"stepper_x": 0.8, "stepper_y": 0.})
        self.assertAlmostEqual(x, 0.4)
        self.assertAlmostEqual(y, 0.4)
        x, y = steps.to_xy(g, {"stepper_x": 2., "stepper_y": -2.})
        self.assertAlmostEqual(x, 0.)
        self.assertAlmostEqual(y, 2.)
        g = {n: v[:2] for n, v in CART.items() if n != "stepper_z"}
        self.assertEqual(tuple(round(v, 6) for v in steps.to_xy(
            g, {"stepper_x": 0.3, "stepper_y": -1.})), (0.3, -1.))
        # two motors on one belt (AWD) count as one
        g = {"stepper_x": (1., 1.), "stepper_x1": (1., 1.), "stepper_y": (1., -1.)}
        x, y = steps.to_xy(g, {"stepper_x": 2., "stepper_x1": 2., "stepper_y": 0.})
        self.assertAlmostEqual(x, 1.)
        self.assertAlmostEqual(y, 1.)
        with self.assertRaises(MechError):
            steps.to_xy({"a": (1., 1.), "b": (1., 1.)}, {"a": 1., "b": 1.})

    def test_fit_and_belt_pitch(self):
        self.assertEqual(steps.fit(2.03, 2., 0.1), 1)
        self.assertEqual(steps.fit(-4.05, 2., 0.1), 2)
        self.assertEqual(steps.fit(0.4, 2., 0.1), 0)
        self.assertEqual(steps.fit(2.4, 0.8, 0.1), 3)
        self.assertEqual(steps.fit(2.0, 0.8, 0.1), 0)
        self.assertEqual(steps.belt_pitch(40.), 2.)
        self.assertEqual(steps.belt_pitch(32), 2.)
        self.assertIsNone(steps.belt_pitch(8.))        # a lead screw
        self.assertIsNone(steps.belt_pitch(39.86))
        self.assertIsNone(steps.belt_pitch(None))


class Judge(unittest.TestCase):
    def test_nothing_lost_and_the_summary_line(self):
        r = steps.judge(raw(shift_a=0.0125, shift_b=0.0125, scat_a=0.025, scat_b=0.0125))
        self.assertEqual(r["verdict"], "none")
        self.assertEqual(steps.summary_lines(r), [
            "Lost-steps check: none (X 0.01 mm, Y 0.00 mm; homing repeats to 0.02 mm)"])
        self.assertIn("Nothing lost", r["headline"])
        self.assertEqual(r["cause"], [])
        self.assertTrue(r["next"])

    def test_one_motor_lost_four_full_steps_on_corexy(self):
        r = steps.judge(raw(shift_a=0.8))
        self.assertEqual(r["verdict"], "shift")
        self.assertAlmostEqual(r["shift"]["x"], 0.4)
        self.assertAlmostEqual(r["shift"]["y"], 0.4)
        m = r["motors"]["stepper_x"]
        self.assertEqual((m["periods"], m["teeth"], m["moved"]), (1, 0, True))
        self.assertFalse(r["motors"]["stepper_y"]["moved"])
        text = " ".join(r["cause"])
        self.assertIn("stepper_x is off by 0.80 mm", text)
        self.assertIn("one jump of four full steps", text)
        self.assertIn("Rule of thumb", text)
        self.assertIn("diagonal", text)
        self.assertNotIn("stepper_y", text)
        self.assertEqual(steps.summary_lines(r), [
            "Lost-steps check: position lost (X +0.40 mm, Y +0.40 mm; "
            "homing repeats to 0.00 mm)"])

    def test_a_jumped_belt_tooth_on_a_cartesian_printer(self):
        r = steps.judge(raw(shift_b=-2.0, scat_b=0.025, kin="cartesian"))
        self.assertEqual(r["verdict"], "shift")
        self.assertEqual(r["axes"]["x"]["state"], "none")
        self.assertEqual(r["axes"]["y"]["state"], "shift")
        self.assertAlmostEqual(r["shift"]["y"], -2.0)
        m = r["motors"]["stepper_y"]
        self.assertEqual((m["teeth"], m["periods"]), (1, 0))
        self.assertIn("about 1 belt tooth", r["cause"][0])
        self.assertIn("the belt jumped on a pulley", r["cause"][0])
        self.assertEqual(len(r["cause"]), 1)            # no diagonal sentence

    def test_a_size_that_fits_both(self):
        # 0.9 degree motors: four full steps are 0.4 mm, and 2 mm is five of them
        d = raw(shift_b=2.0, kin="cartesian")
        d["motors"] = motors("cartesian", full4=0.4)
        r = steps.judge(d)
        m = r["motors"]["stepper_y"]
        self.assertEqual((m["teeth"], m["periods"]), (1, 5))
        self.assertIn("does not tell a jumped belt from lost steps", r["cause"][0])

    def test_a_size_that_fits_neither(self):
        r = steps.judge(raw(shift_a=1.3, kin="cartesian"))
        self.assertIn("neither a whole number of belt teeth", r["cause"][0])
        self.assertIn("set screw", r["cause"][0])

    def test_small_against_coarse_homing_is_unclear_or_none(self):
        # sensorless homing that repeats to 0.2 mm: 0.3 mm is not clearly more
        r = steps.judge(raw(shift_a=0.3, scat_a=0.2, kin="cartesian"))
        self.assertEqual(r["verdict"], "unclear")
        self.assertIn("Unclear", r["headline"])
        self.assertIn("0.60 mm", r["headline"])         # a shift counts above this
        self.assertIn("unclear", steps.summary_lines(r)[0])
        # inside the scatter: nothing lost
        r = steps.judge(raw(shift_a=0.15, scat_a=0.2, kin="cartesian"))
        self.assertEqual(r["verdict"], "none")
        # clearly above: counted, and the cause still found
        r = steps.judge(raw(shift_a=0.8, scat_a=0.2, kin="cartesian"))
        self.assertEqual(r["verdict"], "shift")
        self.assertEqual(r["motors"]["stepper_x"]["periods"], 1)

    def test_earlier_checks_scatter_counts(self):
        d = raw(shift_a=0.3, scat_a=0., kin="cartesian")
        self.assertEqual(steps.judge(d)["verdict"], "shift")
        d["scatter_before"] = {"x": [0.02, 0.2], "y": []}
        r = steps.judge(d)
        self.assertEqual(r["verdict"], "unclear")
        self.assertAlmostEqual(r["axes"]["x"]["repeat"], 0.2)
        self.assertAlmostEqual(r["repeat"], 0.)         # what this check measured

    def test_stopped_before_the_repeat_and_before_anything(self):
        d = raw(shift_a=0.8, kin="cartesian", state="stopped")
        d["counts"] = d["counts"][:2]
        r = steps.judge(d)
        self.assertEqual(r["verdict"], "shift")
        self.assertIsNone(r["repeat"])
        self.assertIn("homing was not repeated", r["headline"])
        self.assertIn("homing not repeated", steps.summary_lines(r)[0])
        d["counts"] = d["counts"][:1]
        r = steps.judge(d)
        self.assertEqual(r["verdict"], "incomplete")
        self.assertEqual(steps.summary_lines(r), ["Lost-steps check: not finished"])
        self.assertIsNone(steps.analyze("", {}))
        self.assertEqual(steps.analyze("", {"stepcheck": d})["verdict"], "incomplete")


END = """MOTIONCAL_STEP_CHECK IN_PRINT=1
G1 E-2 F1800 ; retract
G91
G1 Z10 F600
G90
G1 X10 Y200 F6000 ; park
M104 S0
M140 S0
M84
; filament used = 1234
"""


class PrintFile(unittest.TestCase):
    def test_end_gcode_has_no_printing_move(self):
        self.assertEqual(steps.printing_moves(END, absolute_e=False), 0)
        self.assertEqual(steps.printing_moves(END, absolute_e=True, last_e=500.), 0)

    def test_printing_moves_are_seen(self):
        rel = "G1 X10 Y10 E0.5\nG1 X20 Y10 E0.4\n" + END
        self.assertEqual(steps.printing_moves(rel, absolute_e=False), 2)
        self.assertEqual(steps.printing_moves(rel, absolute_e=False, enough=1), 1)
        ab = "G1 X10 Y10 E500.5\nG1 X5 Y5 E499.0 ; wipe\nG1 X6 Y6\n"
        self.assertEqual(steps.printing_moves(ab, absolute_e=True, last_e=500.), 1)
        # a wipe (filament pulled back while moving) and a travel are not printing
        self.assertEqual(steps.printing_moves("G1 X5 Y5 E-0.4\nG0 X50 Y50 F9000\n",
                                              absolute_e=False), 0)
        # the mode changes inside the text
        self.assertEqual(steps.printing_moves("M83\nG1 X1 E0.1\n", absolute_e=True,
                                              last_e=900.), 1)
        self.assertEqual(steps.printing_moves("G92 E0\nG1 X1 Y2 E0.1\n",
                                              absolute_e=True, last_e=900.), 1)
        self.assertEqual(steps.printing_moves("g1x10y10e0.3\nG2 X1 Y1 I2 J2 E.1\n",
                                              absolute_e=False), 2)
        self.assertEqual(steps.printing_moves("; G1 X10 Y10 E5\nSET_PRESSURE_ADVANCE "
                                              "ADVANCE=0.03\n", absolute_e=False), 0)


VORON = """
{% set home_all = 'X' not in params and 'Y' not in params and 'Z' not in params %}
{% if home_all or 'X' in params %}
  _HOME_X
{% endif %}
{% if home_all or 'Y' in params %}
  _HOME_Y
{% endif %}
{% if home_all or 'Z' in params %}
  G90
  G1 X175 Y175 F6000
  G28 Z
  G1 Z10
{% endif %}
"""
HOME_X = """
SET_TMC_CURRENT STEPPER=stepper_x CURRENT=0.5
G4 P500
G28 X
G91
G1 X-10 F1200
G90
SET_TMC_CURRENT STEPPER=stepper_x CURRENT=1.0
{action_respond_info("homed X")}
"""


class Template:
    """A G-code template as Klipper hands it out: a context and render()."""
    def __init__(self, text):
        self.t = jinja2.Environment("{%", "%}", "{", "}").from_string(text)
        self.said = []

    def create_template_context(self, eventtime=None):
        return {"printer": {"toolhead": {"homed_axes": "xyz"}},
                "action_respond_info": self.said.append,
                "action_raise_error": self._raise}

    def _raise(self, msg):
        raise RuntimeError(msg)

    def render(self, context=None):
        return self.t.render(context or self.create_template_context())


class Macro:
    def __init__(self, text, rename=None, **variables):
        self.template, self.variables, self.rename_existing = Template(text), variables, rename


class Override:
    def __init__(self, text, axes="XYZ", start=(None, None, None)):
        self.template, self.axes, self.start_pos = Template(text), axes, list(start)


class PlanPrinter:
    def __init__(self, override=None, macros=None):
        self.override, self.macros = override, macros or {}

    def lookup_object(self, name, default=None):
        return self.override if name == "homing_override" else default

    def lookup_objects(self, module=None):
        return [("gcode_macro", object())] + [("gcode_macro " + n, m)
                                             for n, m in self.macros.items()]


class Holder:
    def __init__(self, printer):
        self.printer = printer


@unittest.skipIf(jinja2 is None, "needs jinja2 (Klipper has it)")
class HomingMacro(unittest.TestCase):
    def plan(self, override=None, **macros):
        return steps.homing_plan(Holder(PlanPrinter(override, macros)))

    def test_plain_homing(self):
        self.assertEqual(self.plan(), {"macro": False, "z": ""})

    def test_the_usual_sensorless_override_leaves_z_alone_for_x_and_y(self):
        hx = Macro(HOME_X)
        p = self.plan(Override(VORON), _HOME_X=hx, _HOME_Y=Macro(HOME_X.replace("X", "Y")))
        self.assertEqual(p, {"macro": True, "z": ""})
        self.assertEqual(hx.template.said, [])          # nothing was run or said

    def test_an_override_that_homes_or_moves_z(self):
        p = self.plan(Override("G90\nG0 Z5 F600\nG28 X Y\nG28 Z\n"))
        self.assertIn("moves Z", p["z"])
        p = self.plan(Override("G28 X Y\nG28 Z\n"))
        self.assertIn("homes Z", p["z"])
        p = self.plan(Override("G28\n"))
        self.assertIn("homes Z", p["z"])
        p = self.plan(Override("G28 X Y\n", start=(None, None, 0.)))
        self.assertIn("set_position_z", p["z"])
        p = self.plan(Override("G28 X Y\nATTACH_PROBE\n"))
        self.assertIn("ATTACH_PROBE", p["z"])
        p = self.plan(Override("_LIFT\nG28 X Y\n"), _LIFT=Macro("SET_KINEMATIC_POSITION Z=0\n"))
        self.assertIn("sets the Z position", p["z"])
        p = self.plan(Override("G28 X Y\nRESTORE_GCODE_STATE NAME=h MOVE=1\n"))
        self.assertIn("saved position", p["z"])

    def test_an_override_for_z_only_does_not_apply(self):
        self.assertEqual(self.plan(Override("G28 Z\n", axes="Z")),
                         {"macro": False, "z": ""})

    def test_a_g28_macro(self):
        p = self.plan(G28=Macro("STATUS_HOMING\nG28.1 {rawparams}\n", rename="G28.1"),
                      STATUS_HOMING=Macro("SET_LED LED=a RED=1\n"))
        self.assertEqual(p, {"macro": True, "z": ""})
        p = self.plan(G28=Macro("BASE_HOME\n", rename="BASE_HOME"))
        self.assertIn("homes Z", p["z"])                # every axis, whatever was asked

    def test_a_macro_that_cannot_be_read(self):
        p = self.plan(Override("{action_raise_error('no')}\n_X\n"),
                      _X=Macro("{% if a.b.c %}{% endif %}"))
        self.assertIn("could not be read", p["z"])
        p = self.plan(Override("_A\n"), _A=Macro("_A\n"))
        self.assertIn("too deeply", p["z"])


# ------------------------------------------------------------------ a stand-in printer
class Err(Exception):
    pass


class Gcmd:
    error = Err

    def __init__(self, line):
        self.line = line
        parts = line.split()
        self.params = dict(p.split("=", 1) for p in parts[1:])
        self.said = []

    def get(self, k, default=Err):
        if k in self.params:
            return self.params[k]
        if default is Err:
            raise Err("missing " + k)
        return default

    def get_int(self, k, default=Err, minval=None, maxval=None):
        return int(self.get(k, default))

    def get_float(self, k, default=Err, minval=None, maxval=None, above=None,
                  below=None):
        try:
            v = float(self.get(k, default))
        except ValueError:
            raise Err("%s must be a number" % k)
        if (minval is not None and v < minval) or (maxval is not None and v > maxval):
            raise Err("%s out of range" % k)
        return v

    def get_commandline(self): return self.line
    def respond_info(self, m): self.said.append(m)


class Stepper:
    """Keeps the board's step count. A commanded move changes it; a push on
    the toolhead (lost steps) does not."""
    def __init__(self, name, grad):
        self.name, self.grad, self.count = name, grad, 0.

    def get_name(self): return self.name
    def get_step_dist(self): return SD
    def calc_position_from_coord(self, c): return sum(g * x for g, x in zip(self.grad, c))
    def get_mcu_position(self): return int(round(self.count))

    def travel(self, a, b):
        self.count += (self.calc_position_from_coord(b)
                       - self.calc_position_from_coord(a)) / SD


class Kin:
    def __init__(self, steppers): self.steppers = steppers
    def get_steppers(self): return self.steppers


class Toolhead:
    def __init__(self, world):
        self.w = world

    def get_position(self): return list(self.w.pos) + [0.]
    def get_kinematics(self): return self.w.kin
    def wait_moves(self): pass

    def get_status(self, t):
        return {"homed_axes": self.w.homed}

    def manual_move(self, coord, speed):
        w = self.w
        new = [w.pos[i] if c is None else float(c) for i, c in enumerate(coord)]
        for i, a in enumerate("xyz"):
            if new[i] != w.pos[i] and a not in w.homed:
                raise Err("Must home axis first")
        if new[2] > w.zmax + 1e-9 or not (0 <= new[0] <= 300 and 0 <= new[1] <= 300):
            raise Err("Move out of range")
        assert speed <= w.vmax + 1e-9
        w.moves.append((tuple(w.pos), tuple(new), speed))
        w.low = min(w.low, new[2])
        for s in w.kin.steppers:
            s.travel(w.pos, new)
        w.pos = new


class Stats:
    def __init__(self, world): self.w = world
    def get_status(self, t): return {"state": self.w.state}


class Sdcard:
    def __init__(self, world):
        self.w = world

    @property
    def file_position(self): return self.w.file_pos

    @property
    def file_size(self): return os.path.getsize(self.w.file) if self.w.file else 0

    def file_path(self): return self.w.file
    def is_cmd_from_sd(self): return self.w.from_file


class GcodeMove:
    def get_status(self, t):
        return {"absolute_extrude": False, "gcode_position": [0., 0., 0., 0.]}


class Printer:
    command_error = Err

    def __init__(self, world): self.w = world
    def is_shutdown(self): return False

    def lookup_object(self, name, default=None):
        w = self.w
        return {"print_stats": Stats(w), "virtual_sdcard": Sdcard(w) if w.sd else None,
                "gcode_move": GcodeMove(), "homing_override": w.override,
                "toolhead": w.th}.get(name, default) or default

    def lookup_objects(self, module=None):
        return []


class Gcode:
    def __init__(self, world): self.w = world

    def run_script_from_command(self, script):
        w = self.w
        w.scripts.append(script)
        assert script == "G28 X Y"
        if w.homing_fails:
            w.homed = ""        # Klipper and Kalico switch all motors off
            raise Err("No trigger on x after full movement")
        # the carriage really travels to the switch: from where it really is
        s = w.scatter.pop(0) if w.scatter else (0., 0.)
        real = [w.pos[0] + w.off[0], w.pos[1] + w.off[1], w.pos[2]]
        end = [w.home[0] + s[0], w.home[1] + s[1], w.pos[2] + w.homing_z]
        for st in w.kin.steppers:
            st.travel(real, end)
        w.pos = [w.home[0], w.home[1], w.pos[2] + w.homing_z]
        w.low = min(w.low, w.pos[2])
        w.off = [s[0], s[1]]
        if w.homing_unhomes_z:
            w.homed = "xy"
        if w.homing_sets_z is not None:
            # a homing macro that sets or re-homes Z: the same height, but
            # Klipper now calls it something else
            w.pos[2] = w.homing_sets_z


class Web:
    def __init__(self):
        self.task, self.stop_requested, self.stages = None, False, []

    def progress(self, frac, stage=None): self.stages.append(stage)
    def _moving(self): return False

    def check_stop(self):
        if self.stop_requested:
            raise webapi.Stopped("stopped from the dashboard")


class World:
    """The printer: where Klipper thinks the toolhead is (pos) and how far
    it really is from there (off)."""
    UNSUPPORTED_KIN = ("delta", "polar")

    def __init__(self, kin="corexy", pos=(150., 120., 30.), zmax=250.):
        g = COREXY if kin == "corexy" else CART
        self.kin = Kin([Stepper(n, g[n]) for n in sorted(g)])
        self.pos, self.off, self.home = list(pos), [0., 0.], [300., 300.]
        self.zmax, self.vmax, self.homed, self.state = zmax, 300., "xyz", "standby"
        self.scatter, self.moves, self.scripts, self.low = [], [], [], pos[2]
        self.homing_fails = self.homing_unhomes_z = False
        self.homing_z = 0.
        self.homing_sets_z = None
        self.sd, self.file, self.file_pos, self.from_file = True, None, 0, False
        self.override = None
        self.th = Toolhead(self)
        self.printer, self.gcode, self.web = Printer(self), Gcode(self), Web()
        self.travel_speed, self.said, self.executed = 150., [], []
        self.data_dir = tempfile.mkdtemp()
        self.settings = {"stepper_x": {"endstop_pin": "tmc2209_stepper_x:virtual_endstop"},
                         "stepper_y": {"endstop_pin": "^PG9"}}
        st = {"microsteps": 16, "rotation_distance": 40., "full_steps_per_rotation": 200}
        self.info = {"kinematics": kin, "steppers": {"stepper_x": st, "stepper_y": st},
                     "axes": {"x": {"min": 0, "max": 300}, "y": {"min": 0, "max": 300},
                              "z": {"min": 0, "max": zmax}}}
        self.meta = None

    def push(self, dx, dy):
        """The toolhead is moved without the motors' count noticing."""
        self.off = [self.off[0] + dx, self.off[1] + dy]

    # what MotionCal's own object offers
    def _need_info(self, gcmd): pass
    def _toolhead(self): return self.th
    def _now(self): return 0.
    def _move(self, xyz, speed): self.th.manual_move(xyz, speed)
    def _msg(self, gcmd, text): self.said.append(text)

    def _stop_point(self): self.web.check_stop()

    def _guard(self, gcmd, moves=True):
        if self.state in ("printing", "paused"):
            raise gcmd.error("MotionCal: refused while a print is active")
        if not all(a in self.homed for a in "xyz"):
            raise gcmd.error("MotionCal: home all axes first (G28)")
        if not gcmd.get_int("CONFIRM", 0):
            self._msg(gcmd, "repeat the command with CONFIRM=1")
            return False
        return True

    def _execute(self, gcmd, tests):
        self.executed.append(list(tests))
        self.meta = {"run_id": "20270101-000000"}
        try:
            steps.run(self, gcmd, "", None, self.meta)
        except webapi.Stopped:
            pass
        except MechError as e:
            raise gcmd.error("MotionCal: %s" % e)

    def go(self, line="MOTIONCAL_STEP_CHECK CONFIRM=1"):
        steps.command(self, Gcmd(line))
        return steps.judge(self.meta["stepcheck"]) if self.meta else None

    def print_file(self, text, at="MOTIONCAL_STEP_CHECK"):
        self.file = os.path.join(self.data_dir, "print.gcode")
        with open(self.file, "w") as f:
            f.write(text)
        self.file_pos = text.index(at)
        self.state, self.from_file = "printing", True


class Check(unittest.TestCase):
    def world(self, *a, **kw):
        w = World(*a, **kw)
        self.addCleanup(shutil.rmtree, w.data_dir, True)
        return w

    def test_asks_first_and_needs_a_homed_printer(self):
        w = self.world()
        self.assertIsNone(w.go("MOTIONCAL_STEP_CHECK"))
        self.assertIn("CONFIRM=1", w.said[-1])
        self.assertEqual((w.moves, w.scripts), ([], []))
        w.homed = "z"
        with self.assertRaises(Err):
            w.go()
        self.assertEqual((w.moves, w.scripts), ([], []))

    def test_nothing_lost(self):
        w = self.world()
        w.scatter = [(0.0125, 0.), (0.025, 0.0125)]
        r = w.go()
        self.assertEqual(w.executed, [["drivers", "stepcheck"]])
        self.assertEqual(w.scripts, ["G28 X Y", "G28 X Y"])
        self.assertEqual(r["verdict"], "none")
        self.assertAlmostEqual(r["shift"]["x"], -0.0125, places=3)
        self.assertAlmostEqual(r["repeat"], 0.0125, places=3)
        # lifted 5 mm first, never lower than the start, and back at the start
        self.assertEqual(w.moves[0][1], (150., 120., 35.))
        self.assertEqual(w.pos, [150., 120., 30.])
        self.assertEqual(w.low, 30.)
        self.assertTrue(all(sp <= 150. for _, _, sp in w.moves))
        self.assertTrue(any(s.startswith("Lost-steps check: none") for s in w.said))
        self.assertEqual(steps.load(w.data_dir)[-1]["verdict"], "none")
        self.assertEqual(steps.load(w.data_dir)[-1]["run"], "20270101-000000")

    def test_lost_steps_are_found_on_corexy(self):
        w = self.world()
        w.push(0.4, 0.4)                    # motor A lost four full steps
        r = w.go()
        self.assertEqual(r["verdict"], "shift")
        self.assertAlmostEqual(r["shift"]["x"], 0.4, places=3)
        self.assertAlmostEqual(r["shift"]["y"], 0.4, places=3)
        self.assertEqual(r["motors"]["stepper_x"]["periods"], 1)
        self.assertEqual(r["motors"]["stepper_x"]["full4_mm"], 0.8)
        self.assertTrue(any("position lost (X +0.40 mm, Y +0.40 mm" in s for s in w.said))
        self.assertTrue(any("one jump of four full steps" in s for s in w.said))
        # homing put the position right: a second check finds nothing
        r = w.go()
        self.assertEqual(r["verdict"], "none")

    def test_a_jumped_belt_on_a_cartesian_printer(self):
        w = self.world("cartesian")
        w.push(0., -4.)
        r = w.go("MOTIONCAL_STEP_CHECK CONFIRM=1 TOLERANCE=0.05")
        self.assertEqual((r["axes"]["x"]["state"], r["axes"]["y"]["state"]),
                         ("none", "shift"))
        self.assertEqual(r["motors"]["stepper_y"]["teeth"], 2)
        self.assertEqual(r["tolerance"], 0.05)

    def test_no_room_above_and_z_put_back(self):
        w = self.world(pos=(100., 100., 246.), zmax=250.)
        r = w.go()
        self.assertEqual(r["lift"], 2.)                 # 2 mm stay free below the top
        self.assertTrue(any("instead of 5.0 mm" in n for n in r["notes"]))
        self.assertEqual(w.pos, [100., 100., 246.])
        w = self.world(pos=(100., 100., 249.5), zmax=250.)
        r = w.go()
        self.assertEqual(r["lift"], 0.)
        self.assertEqual(w.low, 249.5)

    def test_stop_after_the_first_homing(self):
        w = self.world()
        w.push(2., 0.)
        w.web.stop_requested = True
        r = w.go()
        self.assertEqual(w.scripts, ["G28 X Y"])
        self.assertEqual(r["verdict"], "shift")
        self.assertIsNone(r["repeat"])
        self.assertEqual(w.pos, [150., 120., 30.])       # put back all the same
        self.assertEqual(len(steps.load(w.data_dir)), 1)

    def test_homing_fails(self):
        w = self.world()
        w.homing_fails = True
        with self.assertRaises(Err):
            w.go()
        self.assertEqual(steps.judge(w.meta["stepcheck"])["verdict"], "incomplete")
        self.assertTrue(any("not homed" in n for n in w.meta["stepcheck"]["notes"]))
        self.assertEqual(steps.load(w.data_dir), [])

    def test_a_homing_macro_that_changes_what_z_means(self):
        # [homing_override] with set_position_z and a lift: after it Klipper
        # calls the toolhead's height 10, wherever it really is. 0.44.1: how
        # far the nozzle is above the bed is then not known, so nothing more
        # is moved (no travel back across the bed, no second homing)
        w = self.world()
        w.homing_sets_z = 10.
        with self.assertRaises(Err) as cm:
            w.go()
        self.assertIn("homing moved Z", str(cm.exception))
        self.assertEqual(w.scripts, ["G28 X Y"])
        self.assertEqual(w.pos[:2], w.home)             # left where homing put it
        z_moves = [m for m in w.moves if m[0][2] != m[1][2]]
        self.assertEqual(z_moves, [((150., 120., 30.), (150., 120., 35.), 10.)])
        self.assertEqual(len(w.moves), 1)                # the lift, nothing after
        self.assertEqual(steps.judge(w.meta["stepcheck"])["verdict"], "incomplete")
        # homing that lifts Z further (safe_z_home's z_hop) is left there too
        w = self.world()
        w.homing_z = 4.
        r = w.go()
        self.assertEqual(w.pos, [150., 120., 43.])
        self.assertTrue(any("not moved back down" in n for n in r["notes"]))
        # and untouched Z still comes back down
        w = self.world()
        w.go()
        self.assertEqual(w.pos, [150., 120., 30.])

    def test_a_homing_that_leaves_z_unhomed(self):
        # 0.44.1: Z not homed after homing X and Y: no travel back
        w = self.world()
        w.homing_unhomes_z = True
        with self.assertRaises(Err) as cm:
            w.go()
        self.assertIn("Z is not homed after homing X and Y", str(cm.exception))
        self.assertEqual(w.scripts, ["G28 X Y"])
        self.assertEqual(w.pos[:2], w.home)
        self.assertEqual(len(w.moves), 1)                # the lift only

    # ---- at the end of a print
    def test_end_of_print(self):
        w = self.world()
        w.print_file("G1 X10 Y10 E0.5\nG1 X20 Y10 E0.4\n" + END)
        w.push(-2., 0.)
        r = w.go("MOTIONCAL_STEP_CHECK IN_PRINT=1")      # no CONFIRM
        self.assertEqual(w.executed, [["stepcheck"]])
        self.assertEqual(r["verdict"], "shift")
        self.assertTrue(r["in_print"])
        self.assertAlmostEqual(r["shift"]["x"], -2., places=3)
        # lifted, never lower than the print, and left lifted above the same spot
        self.assertEqual(w.pos, [150., 120., 35.])
        self.assertEqual(w.low, 30.)
        self.assertTrue(steps.load(w.data_dir)[-1]["in_print"])
        self.assertTrue(any("left lifted by 5.0 mm" in n for n in r["notes"]))

    def test_middle_of_a_print_is_refused_without_an_error(self):
        w = self.world()
        w.print_file("G1 X10 Y10 E0.5\nMOTIONCAL_STEP_CHECK IN_PRINT=1\nG1 X20 Y10 E0.4\n" + END.split("\n", 1)[1])
        self.assertIsNone(w.go("MOTIONCAL_STEP_CHECK IN_PRINT=1"))
        self.assertIn("middle of a print", w.said[-1])
        self.assertIn("lay down plastic", w.said[-1])
        self.assertIn("Nothing was moved", w.said[-1])
        self.assertEqual((w.moves, w.scripts, w.executed), ([], [], []))
        # a long way from the end: not even read
        w.print_file("MOTIONCAL_STEP_CHECK IN_PRINT=1\n" + "G1 X1 Y1 E1\n" * 100000)
        self.assertIsNone(w.go("MOTIONCAL_STEP_CHECK IN_PRINT=1"))
        self.assertIn("still to come", w.said[-1])
        self.assertEqual((w.moves, w.scripts), ([], []))

    def test_other_refusals_in_a_print_are_messages(self):
        w = self.world()
        w.print_file(END)
        for change, word in (({"state": "paused"}, "paused"),
                             ({"from_file": False}, "did not come from the print file"),
                             ({"homed": "z"}, "not homed"),
                             ({"sd": False}, "no print file"),
                             ({"override": Override("G28 X Y\nG28 Z\n") if jinja2 else None},
                              "homes Z")):
            if change.get("override", 1) is None:
                continue
            old = {k: getattr(w, k) for k in change}
            for k, v in change.items():
                setattr(w, k, v)
            self.assertIsNone(w.go("MOTIONCAL_STEP_CHECK IN_PRINT=1"), change)
            self.assertIn(word, w.said[-1])
            self.assertEqual((w.moves, w.scripts, w.executed), ([], [], []), change)
            for k, v in old.items():
                setattr(w, k, v)
        # without IN_PRINT=1 a print is never touched, and nothing is raised
        self.assertIsNone(w.go("MOTIONCAL_STEP_CHECK CONFIRM=1"))
        self.assertIn(steps.END_LINE, w.said[-1])
        # a wrong option is said, not raised
        self.assertIsNone(w.go("MOTIONCAL_STEP_CHECK IN_PRINT=1 TOLERANCE=abc"))
        self.assertIn("TOLERANCE", w.said[-1])
        w.web.task = "run 1"
        self.assertIsNone(w.go("MOTIONCAL_STEP_CHECK IN_PRINT=1"))
        self.assertIn("something else", w.said[-1])
        self.assertEqual((w.moves, w.scripts, w.executed), ([], [], []))

    def test_a_failed_homing_in_a_print_does_not_raise(self):
        w = self.world()
        w.print_file(END)
        w.homing_fails = True
        w.go("MOTIONCAL_STEP_CHECK IN_PRINT=1")          # does not raise
        self.assertIn("No trigger on x", w.said[-1])
        # the motors are off now: the end G-code will not get past its next move
        self.assertEqual(w.homed, "")
        self.assertIn("not homed now", w.said[-1])
        self.assertIn("will stop with an error at its next move", w.said[-1])
        self.assertNotIn("goes on", w.said[-1])

    def test_another_failure_in_a_print_leaves_the_end_gcode_running(self):
        w = self.world()
        w.print_file(END)
        w.vmax = 1.                                     # the stand-in refuses the travel
        w.go("MOTIONCAL_STEP_CHECK IN_PRINT=1")
        self.assertEqual(w.homed, "xyz")
        self.assertIn("The rest of the end G-code goes on", w.said[-1])

    def test_no_printer_information_in_a_print_is_a_message(self):
        w = self.world()
        w.print_file(END)
        w.info = None
        w._need_info = lambda gcmd: (_ for _ in ()).throw(
            gcmd.error("MotionCal: discovery failed: no [stepper_x]"))
        self.assertIsNone(w.go("MOTIONCAL_STEP_CHECK IN_PRINT=1"))      # no error
        self.assertIn("discovery failed", w.said[-1])
        self.assertEqual((w.moves, w.scripts, w.executed), ([], [], []))
        # without a print it is the usual error
        w.state = "standby"
        with self.assertRaises(Err):
            w.go()

    def test_homing_that_lowers_z_in_a_print_stops_the_check(self):
        w = self.world()
        w.print_file(END)
        w.homing_z = -8.
        w.go("MOTIONCAL_STEP_CHECK IN_PRINT=1")
        self.assertEqual(w.scripts, ["G28 X Y"])
        self.assertIn("homing moved Z", w.said[-1])
        # no travel back across the bed at that height
        self.assertEqual(len(w.moves), 1)
        self.assertEqual(w.pos[:2], w.home)

    def test_in_print_without_a_print_follows_the_usual_rule(self):
        w = self.world()
        self.assertIsNone(w.go("MOTIONCAL_STEP_CHECK IN_PRINT=1"))
        self.assertIn("CONFIRM=1", w.said[-1])
        r = w.go("MOTIONCAL_STEP_CHECK IN_PRINT=1 CONFIRM=1")
        self.assertEqual(r["verdict"], "none")
        self.assertEqual(w.pos, [150., 120., 35.])       # stays lifted, as asked

    # ---- for the dashboard
    def test_info_and_the_last_ten(self):
        w = self.world()
        i = steps.info(w)
        self.assertTrue(i["available"])
        self.assertEqual(i["end_line"], "MOTIONCAL_STEP_CHECK IN_PRINT=1")
        self.assertEqual(i["sensorless"], {"x": True, "y": False})
        self.assertEqual(i["motors"]["stepper_x"]["full4_mm"], 0.8)
        self.assertEqual(i["motors"]["stepper_x"]["tooth_mm"], 2.)
        self.assertEqual(i["history"], [])
        for k in range(12):
            w.push(0.1 * k, 0.)
            w.go()
        i = steps.info(w)
        self.assertEqual(len(i["history"]), 10)
        self.assertAlmostEqual(i["history"][0]["x"], 1.1, places=3)     # newest first
        self.assertEqual(i["history"][0]["verdict"], "shift")
        self.assertTrue(i["history"][0]["cause"])
        for k in range(steps.KEEP):
            steps.add(w.data_dir, {"time": k})
        self.assertEqual(len(steps.load(w.data_dir)), steps.KEEP)
        # a new Klipper start reads the file again
        del w._mech_steps_checks
        self.assertEqual(len(steps.info(w)["history"]), 10)

    def test_earlier_scatter_is_handed_to_the_next_check(self):
        w = self.world("cartesian")
        w.scatter = [(0., 0.), (0.2, 0.)]
        self.assertAlmostEqual(w.go()["repeat"], 0.2, places=3)
        w.push(0.3, 0.)
        w.scatter = [(0.2, 0.), (0.2, 0.)]              # this time homing repeats exactly
        r = w.go()
        self.assertEqual(r["verdict"], "unclear")
        self.assertAlmostEqual(r["axes"]["x"]["repeat"], 0.2, places=3)

    def test_printers_that_are_not_covered(self):
        w = self.world()
        w.info["kinematics"] = "delta"
        i = steps.info(w)
        self.assertFalse(i["available"])
        self.assertIn("delta", i["why"])
        with self.assertRaises(Err):
            w.go()
        w = self.world()
        w.settings["dual_carriage"] = {}
        self.assertIn("IDEX", steps.info(w)["why"])
        w = self.world()
        w.info = None
        with self.assertRaises(ValueError):
            steps.info(w)


class Wiring(unittest.TestCase):
    """The places outside this module that the check relies on."""
    ROOT = os.path.join(os.path.dirname(__file__), "..")

    def test_the_run_does_not_move_to_the_test_point_first(self):
        # every other moving test starts at the test point; this one compares
        # the place the toolhead stands at (a print may be right under it)
        with open(os.path.join(self.ROOT, "klippy_extras", "motioncal.py")) as f:
            src = f.read()
        i = src.index('if moving != ["stepcheck"]:')
        self.assertIn("self._move(center, self.travel_speed)", src[i:i + 400])
        # and it is the move of _execute_tests, before the tests of a run
        j = src.index("def _execute_tests")
        self.assertTrue(j < i < src.index("for i, t in enumerate(moving):", j))

    def test_command_and_test_name(self):
        from motioncal import mech
        self.assertEqual(mech.TESTS["stepcheck"], "steps")
        self.assertEqual([c[0] for c in steps.COMMANDS], ["STEP_CHECK"])
        cmd, allowed, moves = webapi.COMMANDS["step_check"]
        self.assertEqual(cmd, "MOTIONCAL_STEP_CHECK")
        self.assertTrue(moves)                          # the dashboard adds CONFIRM=1
        self.assertTrue({"TOLERANCE", "Z_HOP"} <= set(allowed))
        self.assertNotIn("IN_PRINT", allowed)           # only the end G-code says that
        self.assertEqual(mech.summary_lines({"stepcheck": steps.judge(raw())}),
                         ["Lost-steps check: none (X 0.00 mm, Y 0.00 mm; "
                          "homing repeats to 0.00 mm)"])


if __name__ == "__main__":
    unittest.main()
