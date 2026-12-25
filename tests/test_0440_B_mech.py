"""0.44.0 helper B, Mechanics tab: a stall that persists stops the drag map
and is called a stall (finding 17); the lost-steps line with IN_PRINT=1
never raises, and reads the print file on Kalico's bleeding edge
(finding 16)."""
import unittest

from motioncal.mech import MechError
from motioncal.mech import drag
from motioncal.mech import steps


def stroke_rec(stall_from=None, strokes=4, n=40):
    rec = {"stroke": [], "pos": [], "v": [], "raw": []}
    k = 0
    for s in range(strokes):
        for i in range(n):
            x = 10. + i * 5. if s % 2 == 0 else 205. - i * 5.
            rec["stroke"].append(s)
            rec["pos"].append(x)
            rec["v"].append(100.)
            rec["raw"].append(0 if stall_from is not None and k >= stall_from else 300)
            k += 1
    return rec


class Stall(unittest.TestCase):
    def test_tail_found_and_placed_at_the_first_zero(self):
        r = stroke_rec(stall_from=50)
        hit = drag.stall_tail(r["raw"], r["v"], r["pos"])
        self.assertEqual(hit[0], 50)
        self.assertEqual(hit[1], r["pos"][50])

    def test_short_dip_is_no_tail(self):
        r = stroke_rec()
        for i in (20, 21, 22):
            r["raw"][i] = 0
        self.assertIsNone(drag.stall_tail(r["raw"], r["v"], r["pos"]))

    def test_all_zero_is_no_tail(self):
        r = stroke_rec(stall_from=0)
        self.assertIsNone(drag.stall_tail(r["raw"], r["v"], r["pos"]))

    def test_check_after_a_stroke_stops(self):
        r = stroke_rec(stall_from=50, strokes=2)
        with self.assertRaises(MechError) as cm:
            drag._stop_on_stall({"stepper_x": r}, "X")
        self.assertIn("possible stall", str(cm.exception))
        self.assertIn("stepper_x", str(cm.exception))
        drag._stop_on_stall({"stepper_x": stroke_rec(strokes=2)}, "X")   # no stall: quiet

    def test_analysis_calls_a_long_stall_a_stall(self):
        # stalled in stroke 1 of 6: 0.43.1 said "even" (over 30 % zeros)
        rec = {"lo": 10., "hi": 205., "speed": 100., "passes": 3, "current_cut": 25.,
               "motors": {}}
        for name, stall in (("stepper_x", 45), ("stepper_y", None)):
            m = stroke_rec(stall_from=stall, strokes=6)
            m.update(driver="tmc2209", source="StealthChop", top=510, ok=True,
                     stepper=name)
            rec["motors"][name] = m
        out = drag.analyze_axis("x", rec)
        self.assertEqual(out["verdict"], "stall")
        self.assertIn("stayed there", out["text"][0])


class FakeGcmd:
    def __init__(self, **kw):
        self.kw = {k: str(v) for k, v in kw.items()}

    def get(self, k, default=None):
        return self.kw.get(k, default)

    def get_float(self, k, default=None, **kw):
        return float(self.kw[k]) if k in self.kw else default

    def error(self, text):
        return RuntimeError(text)


class FakePrinter:
    def __init__(self, objs):
        self.objs = objs

    def lookup_object(self, name, default=None):
        return self.objs.get(name, default)

    def is_shutdown(self):
        return False


class FakeML:
    UNSUPPORTED_KIN = ("delta",)

    def __init__(self, objs=None):
        self.printer = FakePrinter(objs or {})
        self.said = []
        self.info = {"kinematics": "corexy", "axes": {"x": {}, "y": {}}}
        self.settings = {}

        class Web:
            task = None
        self.web = Web()

    def _now(self):
        return 0.

    def _need_info(self, gcmd):
        pass

    def _guard(self, gcmd):
        raise gcmd.error("MotionCal: home all axes first (G28)")

    def _msg(self, gcmd, text):
        self.said.append(text)


class StepCheck(unittest.TestCase):
    def test_in_print_idle_never_raises(self):
        ml = FakeML()
        orig = steps._cannot
        steps._cannot = lambda ml: ""
        try:
            steps.command(ml, FakeGcmd(IN_PRINT=1))
            self.assertTrue(any("not made" in s and "goes on" in s for s in ml.said))
            with self.assertRaises(RuntimeError):
                steps.command(ml, FakeGcmd())          # without IN_PRINT it is refused
            steps.command(ml, FakeGcmd(IN_PRINT=1, TOLERANCE="abc"))
        finally:
            steps._cannot = orig

    def test_bleeding_edge_provider(self):
        import os
        import tempfile
        d = tempfile.mkdtemp()
        path = os.path.join(d, "x.gcode")
        with open(path, "w") as f:
            f.write("G1 X1\nMOTIONCAL_STEP_CHECK IN_PRINT=1\nM84\n")

        class Prov:
            file_position = 10
            file_size = os.path.getsize(path)

            def file_path(self):
                return path

        class VSD:
            def is_cmd_from_sd(self):
                return True

            def get_gcode_provider(self):
                return Prov()
        why = steps._file_left(FakeML({"virtual_sdcard": VSD()}))
        self.assertNotIn("could not see", why)


if __name__ == "__main__":
    unittest.main()
