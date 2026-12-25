"""0.44.1 (helper E, audit S3 C1): Z backlash checks where the PROBE stands.

The reference probe is an ordinary probe: Z comes down until the probe sees
the bed. A probe past the bed edge may never see it, and Z keeps coming down
with the nozzle over the bed. The probe point (toolhead + probe offset) must
lie inside the [bed_mesh] area when that section exists, else inside the X/Y
travel; the toolhead itself must stay inside the travel. Default place,
"another place" from the dashboard and console arguments all go through
zlash.options().

This file may be distributed under the terms of the GNU GPLv3 license."""
import os
import sys
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

from motioncal import mech                            # noqa: E402
from motioncal.mech import zlash                      # noqa: E402
import test_mech_zlash as Z                           # noqa: E402


def opts(ml, **params):
    p = zlash.find_probe(ml.printer)
    return zlash.options(ml, Z.Gcmd("CMD", dict((k, str(v))
                                                for k, v in params.items())), p)


def refused(test, ml, **params):
    with test.assertRaises(mech.MechError) as c:
        opts(ml, **params)
    return str(c.exception)


class WithoutBedMesh(unittest.TestCase):
    """No [bed_mesh]: the probe must be inside the X/Y travel."""

    def test_the_audit_case_is_refused(self):
        # Beacon 20 mm behind the nozzle, Y travel -5..305
        ml = Z.ML(probe="beacon")
        for y in (305, 300, 286):
            why = refused(self, ml, X=150, Y=y)
            self.assertIn("the probe would stand at X150 Y%g" % (y + 20), why)
            self.assertIn("travel of the X and Y axes", why)
            self.assertIn("nozzle over the bed", why)
        self.assertEqual(opts(ml, X=150, Y=285)["y"], 285.0)

    def test_negative_offset_at_the_low_end(self):
        ml = Z.ML(probe="eddy")             # offsets -20, 0
        why = refused(self, ml, X=10, Y=150)
        self.assertIn("probe would stand at X-10", why)
        self.assertEqual(opts(ml, X=20, Y=150)["x"], 20.0)

    def test_the_nozzle_is_still_checked(self):
        ml = Z.ML(probe="beacon")
        self.assertIn("X=301 is outside the travel",
                      refused(self, ml, X=301, Y=100))
        self.assertIn("outside the travel", refused(self, ml, X="nan", Y=100))

    def test_default_is_accepted(self):
        o = opts(Z.ML(probe="beacon"))
        self.assertEqual((o["x"], o["y"]), (150.0, 130.0))

    def test_a_default_the_clamp_cannot_bring_over_the_area_is_refused(self):
        ml = Z.ML(probe="beacon")
        ml.probe.offsets = (0.0, 400.0)
        self.assertIn("probe would stand", refused(self, ml))


class WithBedMesh(unittest.TestCase):

    def ml(self, probe="beacon", raw=None, parsed=None):
        ml = Z.ML(probe=probe)
        if raw is not None:
            ml.settings = raw
        if parsed is not None:
            ml._settings_now = lambda: parsed
        return ml

    def test_mesh_area_from_printer_cfg_text(self):
        ml = self.ml(raw={"bed_mesh": {"mesh_min": "30, 30",
                                       "mesh_max": "270,270"}})
        self.assertEqual(zlash.mesh_area(ml), {
            "kind": "rect", "x_min": 30.0, "x_max": 270.0,
            "y_min": 30.0, "y_max": 270.0})
        # the toolhead may go to Y=285, but the probe would be past the mesh
        why = refused(self, ml, X=150, Y=255)
        self.assertIn("probe would stand at X150 Y275", why)
        self.assertIn("bed mesh area of [bed_mesh] (X 30 to 270, Y 30 to 270)",
                      why)
        self.assertEqual(opts(ml, X=150, Y=250)["y"], 250.0)
        self.assertIn("probe would stand at X20", refused(self, ml, X=20, Y=100))

    def test_default_puts_the_probe_over_the_middle_of_the_mesh(self):
        ml = self.ml(raw={"bed_mesh": {"mesh_min": "40, 20",
                                       "mesh_max": "200, 180"}})
        o = opts(ml)
        self.assertEqual((o["x"], o["y"]), (120.0, 80.0))   # probe 120, 100
        i = zlash.info(ml)
        self.assertEqual((i["x"], i["y"]), (120.0, 80.0))
        self.assertEqual(i["probe_area"]["from"], "bed_mesh")
        self.assertEqual(i["probe_area"]["y_max"], 180.0)

    def test_klippers_parsed_settings_come_first(self):
        ml = self.ml(raw={"bed_mesh": {"mesh_min": "0,0", "mesh_max": "300,300"}},
                     parsed={"bed_mesh": {"mesh_min": (50.0, 50.0),
                                          "mesh_max": (250.0, 250.0)}})
        self.assertEqual(zlash.mesh_area(ml)["x_min"], 50.0)
        refused(self, ml, X=40, Y=100)

    def test_parsed_settings_that_fail_fall_back_to_the_text(self):
        ml = self.ml(raw={"bed_mesh": {"mesh_min": "50,50",
                                       "mesh_max": "250,250"}})

        def broken():
            raise RuntimeError("no configfile")
        ml._settings_now = broken
        self.assertEqual(zlash.mesh_area(ml)["x_min"], 50.0)

    def test_round_bed(self):
        ml = self.ml(raw={"bed_mesh": {"mesh_radius": "100",
                                       "mesh_origin": "150, 150"}})
        area = zlash.mesh_area(ml)
        self.assertEqual(area, {"kind": "round", "x": 150.0, "y": 150.0,
                                "radius": 100.0})
        self.assertEqual(opts(ml)["y"], 130.0)         # probe on the origin
        why = refused(self, ml, X=230, Y=210)          # probe 230, 230
        self.assertIn("within 100 mm of X150 Y150", why)
        self.assertEqual(opts(ml, X=200, Y=130)["x"], 200.0)

    def test_unreadable_mesh_falls_back_to_the_travel(self):
        ml = self.ml(raw={"bed_mesh": {"mesh_min": "junk"}})
        self.assertIsNone(zlash.mesh_area(ml))
        self.assertEqual(zlash.probe_area(ml)["from"], "travel")
        refused(self, ml, X=150, Y=300)

    def test_section_name_case(self):
        ml = self.ml(raw={"Bed_Mesh": {"MESH_MIN": "30,30", "mesh_max": "270,270"}})
        self.assertEqual(zlash.mesh_area(ml)["x_max"], 270.0)


class Paths(unittest.TestCase):
    """Every way in refuses before anything moves."""

    def test_console_and_dashboard_command(self):
        ml = Z.ML(probe="beacon")
        for line in ("MOTIONCAL_TEST_Z_BACKLASH X=150 Y=300 CONFIRM=1",
                     "MOTIONCAL_TEST_Z_BACKLASH X=150 Y=300"):
            with self.assertRaises(Z.Err) as c:
                zlash.command(ml, Z.Gcmd(line))
            self.assertIn("probe would stand", str(c.exception))
            self.assertIn("nothing was started", str(c.exception))
        self.assertIsNone(ml.executed)
        self.assertEqual(ml.th.moves, [])

    def test_a_command_that_waited_behind_another_test_is_refused(self):
        import time
        ml = Z.ML(probe="beacon")
        ml.web.last = {"finished": time.time(), "task": "the drag map"}
        with self.assertRaises(Z.Err) as c:
            zlash.command(ml, Z.Gcmd("MOTIONCAL_TEST_Z_BACKLASH CONFIRM=1"))
        self.assertIn("waited behind it", str(c.exception))
        self.assertIsNone(ml.executed)

    def test_the_run_itself_refuses_too(self):
        ml = Z.ML(probe="beacon")
        ml.meta = {"tests": ["drivers", "zlash"], "errors": [], "warnings": []}
        with self.assertRaises(mech.MechError):
            zlash.run(ml, Z.Gcmd("MOTIONCAL_TEST_Z_BACKLASH X=150 Y=300"),
                      "/nowhere", [100.0, 100.0, 20.0], ml.meta)
        self.assertEqual(ml.th.moves, [])

    def test_unknown_probe_offsets_are_refused(self):
        ml = Z.ML(probe="beacon")

        def broken():
            raise RuntimeError("no offsets")
        ml.probe.get_offsets = broken
        self.assertIn("could not read the X and Y offset", refused(self, ml))

    def test_a_good_place_still_runs(self):
        ml = Z.ML(probe="beacon")
        ml.settings = {"bed_mesh": {"mesh_min": "30,30", "mesh_max": "270,270"}}
        res = Z.run(ml, "MOTIONCAL_TEST_Z_BACKLASH X=150 Y=200 CONFIRM=1")
        self.assertEqual(res["probe_y"], 220.0)
        self.assertEqual(res["status"], "none")


if __name__ == "__main__":
    unittest.main()
