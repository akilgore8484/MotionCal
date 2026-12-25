"""0.44.1 helper A: the lost-steps check (motioncal/mech/steps.py).

MC-01: with a print on the bed (IN_PRINT=1) the check is made only when Z is
homed, the top of Z is known and the nozzle can first be lifted at least
MIN_LIFT clear of the print; otherwise it is a message and nothing moves.
MC-02: the homing macro is read the way Klipper reads G-code (G28 XZ is one
parameter and homes every axis, G28 X0Z0 homes Z), and every command that is
not known to leave Z alone counts as possible Z motion.
Audit: after a failure, or when homing changed Z, nothing more is moved.

This file may be distributed under the terms of the GNU GPLv3 license."""
import os
import shutil
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from motioncal.mech import MechError                 # noqa: E402
from motioncal.mech import steps                     # noqa: E402
import test_mech_steps as T                          # noqa: E402

try:
    import jinja2
except ImportError:                                  # pragma: no cover
    jinja2 = None

MACROS = {"PARK": ["G1 X10 Y10"], "MY_Z": ["G1 Z5"]}


def why(*lines, macros=MACROS, **kw):
    return steps.touches_z(list(lines), lambda c, p: macros.get(c), **kw)


class ReadLine(unittest.TestCase):
    def test_klipper_reading_of_classic_and_extended_lines(self):
        self.assertEqual(steps.read_line("G28 X Y"), ("G28", {"X": "", "Y": ""}))
        self.assertEqual(steps.read_line("G28 XZ"), ("G28", {"XZ": ""}))
        self.assertEqual(steps.read_line("G28 X0Z0"), ("G28", {"X": "0", "Z": "0"}))
        self.assertEqual(steps.read_line("g28x"), ("G28", {"X": ""}))
        self.assertEqual(steps.read_line("N12 G28 Y ; home"), ("G28", {"Y": ""}))
        self.assertEqual(steps.read_line("G28.1 X Y")[0], "G28.1")
        self.assertEqual(steps.read_line("SET_GCODE_OFFSET Z_ADJUST=-2 MOVE=1"),
                         ("SET_GCODE_OFFSET", {"Z_ADJUST": "-2", "MOVE": "1"}))
        self.assertEqual(steps.read_line("  ; only a comment"), ("", {}))
        self.assertEqual(steps.read_line("_HOME_X")[0], "_HOME_X")


class TouchesZ(unittest.TestCase):
    def test_g28_as_klipper_parses_it(self):
        self.assertEqual(why("G28 X Y"), "")
        self.assertEqual(why("G28 X0 Y0"), "")
        self.assertEqual(why("G28 Y"), "")
        for line in ("G28", "G28 Z", "G28 XZ", "G28 X0Z0", "G28 X0 Z0", "G28XZ",
                     "G28 X Y Z", "g28 xz", "N5 G28", "G0028 Z"):
            self.assertIn("homes Z", why(line), line)

    def test_offsets_and_positions(self):
        self.assertIn("G-code offset", why("SET_GCODE_OFFSET Z_ADJUST=-2 MOVE=1"))
        self.assertIn("G-code offset", why("SET_GCODE_OFFSET Z=-2 MOVE=1"))
        self.assertEqual(why("SET_GCODE_OFFSET Z=0"), "")
        self.assertEqual(why("SET_GCODE_OFFSET Z=0 MOVE=0"), "")
        self.assertEqual(why("SET_GCODE_OFFSET X=1 MOVE=1"), "")
        self.assertIn("takes Z to be", why("G92 Z0"))
        self.assertIn("takes Z to be", why("G92"))
        self.assertEqual(why("G92 E0"), "")
        self.assertIn("sets the Z position", why("SET_KINEMATIC_POSITION X=1 CLEAR=z"))
        self.assertIn("sets the Z position", why("SET_KINEMATIC_POSITION Z=0"))
        self.assertEqual(why("SET_KINEMATIC_POSITION X=10"), "")
        self.assertIn("saved position", why("RESTORE_GCODE_STATE NAME=a MOVE=1"))
        self.assertEqual(why("RESTORE_GCODE_STATE NAME=a"), "")

    def test_motors_off_and_unknown_commands(self):
        self.assertIn("motors off", why("M84"))
        self.assertIn("motors off", why("M18"))
        self.assertIn("Z motor off", why("SET_STEPPER_ENABLE STEPPER=stepper_z ENABLE=0"))
        self.assertEqual(why("SET_STEPPER_ENABLE STEPPER=stepper_z ENABLE=1"), "")
        self.assertIn("Z motor", why("FORCE_MOVE STEPPER=stepper_z1 DISTANCE=-5 VELOCITY=5"))
        self.assertEqual(why("FORCE_MOVE STEPPER=stepper_x DISTANCE=5 VELOCITY=5"), "")
        # not judged by name: a command that is neither known nor a readable
        # macro may move Z, whatever it is called
        for cmd in ("G29", "TESTZ Z=-5", "UNKNOWN_PLUGIN_CMD", "T1", "LOWER_BED",
                    "SDCARD_PRINT_FILE FILENAME=x", "G10"):
            self.assertIn("not a macro MotionCal can read", why(cmd), cmd)
        self.assertIn("moves Z", why("MY_Z"))
        self.assertEqual(why("PARK"), "")

    def test_a_typical_sensorless_homing_macro_is_harmless(self):
        lines = ["SAVE_GCODE_STATE NAME=home", "SET_VELOCITY_LIMIT ACCEL=3000",
                 "M204 S3000", "SET_TMC_CURRENT STEPPER=stepper_x CURRENT=0.5",
                 "SET_TMC_FIELD STEPPER=stepper_x FIELD=sgthrs VALUE=90",
                 "G4 P500", "G28 X", "G91", "G1 X-10 F1200", "G90", "M400",
                 "SET_KINEMATIC_POSITION X=290", "RESPOND MSG=done", "M117 homed",
                 "SET_GCODE_VARIABLE MACRO=a VARIABLE=b VALUE=1",
                 "RESTORE_GCODE_STATE NAME=home", "BED_MESH_CLEAR", "G92 E0"]
        self.assertEqual(why(*lines), "")

    def test_renamed_commands(self):
        al = {"G28.1": "G28", "M84.1": "M84", "M400.1": "M400"}
        self.assertEqual(why("G28.1 X Y", aliases=al), "")
        self.assertIn("homes Z", why("G28.1", aliases=al))
        self.assertIn("motors off", why("M84.1", aliases=al))
        # a renamed M400 is M400, not a homing command
        self.assertEqual(why("M400.1", aliases=al), "")

    def test_a_macro_without_lines_to_read(self):
        def res(c, p):
            if c == "_HIDDEN":
                raise ValueError("MotionCal cannot see its lines")
            return None
        self.assertIn("could not be read", steps.touches_z(["_HIDDEN"], res))


@unittest.skipIf(jinja2 is None, "needs jinja2 (Klipper has it)")
class HomingPlan(unittest.TestCase):
    def plan(self, override=None, **macros):
        return steps.homing_plan(T.Holder(T.PlanPrinter(override, macros)))

    def test_g28_macro_whose_renamed_g28_runs_the_override(self):
        # [gcode_macro G28] calls G28.1, which is [homing_override]'s G28:
        # the override's lines count too
        p = self.plan(T.Override("G28 X Y\nG1 Z-3\n"),
                      G28=T.Macro("G28.1 {rawparams}\n", rename="G28.1"))
        self.assertIn("moves Z", p["z"])
        p = self.plan(T.Override("G28 X Y\n", start=(None, None, 0.)),
                      G28=T.Macro("G28.1 X Y\n", rename="G28.1"))
        self.assertIn("set_position_z", p["z"])
        # an override for Z only is not run by G28.1 X Y
        p = self.plan(T.Override("G1 Z-3\nG28 Z\n", axes="Z"),
                      G28=T.Macro("G28.1 X Y\n", rename="G28.1"))
        self.assertEqual(p, {"macro": True, "z": ""})

    def test_override_lines_klipper_reads_differently(self):
        self.assertIn("homes Z", self.plan(T.Override("G28 XZ\n"))["z"])
        self.assertIn("homes Z", self.plan(T.Override("G28 X0Z0\n"))["z"])
        self.assertIn("G-code offset", self.plan(T.Override(
            "G28 X Y\nSET_GCODE_OFFSET Z_ADJUST=-1 MOVE=1\n"))["z"])
        self.assertIn("SOME_PLUGIN", self.plan(T.Override("SOME_PLUGIN\nG28 X Y\n"))["z"])

    def test_a_renamed_builtin_elsewhere_is_not_homing(self):
        # (0.44.0 took every rename_existing for a homing command)
        p = self.plan(T.Override("_HX\nG28 X Y\n"),
                      _HX=T.Macro("M400.1\n"), M400=T.Macro("M400.1\n", rename="M400.1"))
        self.assertEqual(p, {"macro": True, "z": ""})

    def test_macro_object_without_template(self):
        class Bare:
            rename_existing = None
        p = self.plan(T.Override("_BARE\nG28 X Y\n"), _BARE=Bare())
        self.assertIn("could not be read", p["z"])


class InPrint(unittest.TestCase):
    def world(self, *a, **kw):
        w = T.World(*a, **kw)
        self.addCleanup(shutil.rmtree, w.data_dir, True)
        w.print_file("G1 X10 Y10 E0.5\n" + T.END)
        return w

    def nothing_moved(self, w):
        self.assertEqual((w.moves, w.scripts, w.executed), ([], [], []))

    def test_no_room_above_the_print(self):
        w = self.world(pos=(100., 100., 249.5), zmax=250.)
        self.assertIsNone(w.go("MOTIONCAL_STEP_CHECK IN_PRINT=1"))     # no error
        self.assertIn("room above the nozzle", w.said[-1])
        self.assertIn("at least 1 mm", w.said[-1])
        self.assertIn("print goes on", w.said[-1])
        self.nothing_moved(w)

    def test_z_not_homed_says_so(self):
        w = self.world()
        w.homed = "xy"
        self.assertIsNone(w.go("MOTIONCAL_STEP_CHECK IN_PRINT=1"))
        self.assertIn("Z is not homed", w.said[-1])
        self.assertNotIn("homing moved Z", w.said[-1])
        self.nothing_moved(w)

    def test_small_or_zero_z_hop(self):
        for hop in ("0", "0.5"):
            w = self.world()
            self.assertIsNone(w.go("MOTIONCAL_STEP_CHECK IN_PRINT=1 Z_HOP=" + hop))
            self.assertIn("Z_HOP=%g is too small" % float(hop), w.said[-1])
            self.nothing_moved(w)

    def test_top_of_z_unknown(self):
        w = self.world()
        del w.info["axes"]["z"]
        self.assertIsNone(w.go("MOTIONCAL_STEP_CHECK IN_PRINT=1"))
        self.assertIn("top of the Z axis is not known", w.said[-1])
        self.nothing_moved(w)

    def test_just_enough_room(self):
        w = self.world(pos=(100., 100., 247.), zmax=250.)
        r = w.go("MOTIONCAL_STEP_CHECK IN_PRINT=1")
        self.assertEqual(r["lift"], 1.)
        self.assertEqual(w.low, 247.)
        self.assertEqual(w.pos, [100., 100., 248.])     # left lifted above the print

    def test_in_print_line_after_a_cancel(self):
        # the end macro run with no print active: the print may still be on
        # the bed, so the same rule, said as a message
        w = self.world(pos=(100., 100., 249.5), zmax=250.)
        w.state, w.from_file = "standby", False
        self.assertIsNone(w.go("MOTIONCAL_STEP_CHECK IN_PRINT=1 CONFIRM=1"))
        self.assertIn("room above the nozzle", w.said[-1])
        self.assertIn("macro goes on", w.said[-1])
        self.assertEqual((w.moves, w.scripts), ([], []))

    def test_the_run_itself_refuses_before_any_move(self):
        w = self.world(pos=(100., 100., 249.5), zmax=250.)
        meta = {}
        with self.assertRaises(MechError):
            steps.run(w, T.Gcmd("MOTIONCAL_STEP_CHECK IN_PRINT=1"), "", None, meta)
        self.assertEqual((w.moves, w.scripts), ([], []))
        self.assertEqual(meta["stepcheck"]["state"], "failed")

    def test_dashboard_check_without_room_still_runs(self):
        # idle behaviour unchanged: the user is at the printer
        w = T.World(pos=(100., 100., 249.5), zmax=250.)
        self.addCleanup(shutil.rmtree, w.data_dir, True)
        r = w.go()
        self.assertEqual(r["lift"], 0.)
        self.assertEqual(r["verdict"], "none")


class NoMotionAfterAFault(unittest.TestCase):
    def world(self, *a, **kw):
        w = T.World(*a, **kw)
        self.addCleanup(shutil.rmtree, w.data_dir, True)
        return w

    def test_homing_macro_error_with_xy_still_homed(self):
        # the homing macro stops with an error after homing X and Y: X and Y
        # stay homed, but MotionCal does not travel back
        w = self.world()
        run0 = w.gcode.run_script_from_command

        def run(script):
            run0(script)
            raise T.Err("macro error after homing")
        w.gcode.run_script_from_command = run
        with self.assertRaises(T.Err):
            w.go()
        self.assertEqual(w.homed, "xyz")
        self.assertEqual(len(w.moves), 1)               # the lift only
        self.assertEqual(w.pos[:2], w.home)
        self.assertTrue(any("moved nothing more" in n
                            for n in w.meta["stepcheck"]["notes"]))

    def test_refused_travel_is_not_tried_again(self):
        w = self.world()
        calls = []
        move0 = w._move

        def move(xyz, speed):
            calls.append(list(xyz))
            if len(calls) > 1:
                raise T.Err("Move out of range")
            move0(xyz, speed)
        w._move = move
        with self.assertRaises(T.Err):
            w.go()
        self.assertEqual(len(calls), 2)                 # the lift, the refused travel

    def test_dashboard_check_homing_that_lowers_z(self):
        w = self.world()
        w.homing_z = -8.
        with self.assertRaises(T.Err):
            w.go()
        self.assertEqual(w.scripts, ["G28 X Y"])
        self.assertEqual(len(w.moves), 1)
        self.assertEqual(w.pos[:2], w.home)

    def test_stop_from_the_dashboard_still_goes_back(self):
        w = self.world()
        w.web.stop_requested = True
        w.go()
        self.assertEqual(w.pos, [150., 120., 30.])


if __name__ == "__main__":
    unittest.main()
