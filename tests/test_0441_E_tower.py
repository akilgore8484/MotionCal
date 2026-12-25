"""0.44.1 (helper E, audit S3 C2-C6): the shaper tower and the square file.

C2: a nozzle, bed or chamber temperature closer than 5 C to max_temp is
    refused (Klipper shuts down when the reading passes max_temp); the limit
    is given to the page (limits.nozzle_top / bed_top / chamber_top).
C3: EXCLUDE_OBJECT_END stands before the final retract and lift.
C4: the service's check uses the generator's own ranges.
C5: the tower's nozzle and filament diameter are the config's.
C6: the square warns about a high volumetric flow.

This file may be distributed under the terms of the GNU GPLv3 license."""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

from motioncal import tower_print as tp, tower                    # noqa: E402
from motioncal.tower import options as gen, errors                # noqa: E402
from motioncal.mech import square as sq                           # noqa: E402
from test_tower_print import kinfo, request                       # noqa: E402

REAL = [p for p in (
    os.environ.get("MOTIONCAL_RINGING_TOWER", ""),
    "/home/claude/ref/klipper/docs/prints/ringing_tower.stl",
    os.path.expanduser("~/klipper/docs/prints/ringing_tower.stl"),
) if p and os.path.isfile(p)]


def refused(test, k=None, **kw):
    with test.assertRaises(tp.Refused) as c:
        tp.check_request(request(**kw), k or kinfo())
    return str(c.exception)


class Temperatures(unittest.TestCase):
    """kinfo(): nozzle max_temp 285, bed max_temp 115."""

    def test_nozzle(self):
        self.assertEqual(tp.check_request(request(nozzle_temp=280),
                                          kinfo())["nozzle_temp"], 280.0)
        for t in (280.5, 285, 290):
            why = refused(self, nozzle_temp=t)
            self.assertIn("max_temp of 285", why)
            self.assertIn("At most 280 C", why)
            self.assertIn("Klipper shuts down", why)

    def test_the_ender_3_case(self):
        # stock Ender-3 configs: max_temp 250, and the PETG preset is 250
        k = kinfo()
        k["limits"] = dict(k["limits"], nozzle_max=250.0)
        self.assertIn("At most 245 C", refused(self, k=k, nozzle_temp=250))
        tp.check_request(request(nozzle_temp=245), k)

    def test_bed(self):
        tp.check_request(request(bed_temp=110), kinfo())
        self.assertIn("At most 110 C", refused(self, bed_temp=115))
        k = kinfo()
        k["limits"] = dict(k["limits"], bed_max=4.0)
        self.assertEqual(tp.check_request(request(bed_temp=0), k)["bed_temp"], 0.0)

    def test_chamber(self):
        line = ["PRINT_START BED_TEMP={bed} EXTRUDER_TEMP={nozzle} CHAMBER={chamber}"]
        k = kinfo()
        k["limits"] = dict(k["limits"], chamber_max=60.0)
        tp.check_request(request(start=line, chamber_temp=55), k)
        self.assertIn("outside 0 to 55", refused(self, k=k, start=line,
                                                 chamber_temp=60))

    def test_square_too(self):
        k = kinfo(gcode_dir=tempfile.mkdtemp())
        req = {"material": "pla", "nozzle_temp": "285", "bed_temp": "60",
               "fan": "100", "confirmed": True}
        with self.assertRaises(tp.Refused) as c:
            sq.make_file(k, {}, req, "0.44.1")
        self.assertIn("At most 280 C", str(c.exception))
        req.update(nozzle_temp="220", bed_temp="115")
        with self.assertRaises(tp.Refused) as c:
            sq.make_file(k, {}, req, "0.44.1")
        self.assertIn("At most 110 C", str(c.exception))

    def test_the_page_gets_the_limits(self):
        lim = tp.setup_info(kinfo(), {})["limits"]
        self.assertEqual((lim["nozzle_top"], lim["bed_top"], lim["temp_margin"]),
                         (280.0, 110.0, 5.0))
        self.assertEqual(lim["chamber_top"], tp.CHAMBER_CEILING)
        self.assertEqual(lim["nozzle_max"], 285.0)          # kept as it was
        lim = sq._setup(kinfo(gcode_dir=tempfile.mkdtemp()), {})["limits"]
        self.assertEqual(lim["nozzle_top"], 280.0)
        k = kinfo()
        k["limits"] = dict(k["limits"], bed_max=None, chamber_max=70.0)
        lim = tp.setup_info(k, {})["limits"]
        self.assertIsNone(lim["bed_top"])
        self.assertEqual(lim["chamber_top"], 65.0)
        # no preset asks for more than a common printer allows
        for p in tp.PRESETS:
            self.assertLessEqual(p.get("nozzle", 0), 280, p)


class Diameters(unittest.TestCase):
    def test_a_filament_diameter_that_differs_from_the_config(self):
        why = refused(self, k=kinfo(filament=2.85), filament=1.75)
        self.assertIn("[extruder] filament_diameter: 2.85 mm", why)
        self.assertIn("change filament_diameter in printer.cfg", why)
        s = tp.check_request(request(filament=2.85), kinfo(filament=2.85))
        self.assertEqual(s["filament"], 2.85)

    def test_a_nozzle_that_differs_from_the_config(self):
        why = refused(self, nozzle=0.6)
        self.assertIn("[extruder] nozzle_diameter: 0.4 mm", why)
        # rounding on the page is not a difference
        self.assertEqual(tp.check_request(request(nozzle=0.401), kinfo())["nozzle"], 0.4)

    def test_nothing_typed_takes_the_config(self):
        s = tp.check_request(request(nozzle="", filament=None),
                             kinfo(nozzle=0.6, filament=2.85))
        self.assertEqual((s["nozzle"], s["filament"]), (0.6, 2.85))

    def test_config_unknown_keeps_the_typed_value(self):
        s = tp.check_request(request(nozzle=0.4, filament=1.75),
                             kinfo(nozzle=None, filament=None))
        self.assertEqual((s["nozzle"], s["filament"]), (0.4, 1.75))


class SameRangesAsTheGenerator(unittest.TestCase):
    def test_the_audit_cases(self):
        self.assertIn("layer height", refused(self, layer_height=0.05))
        self.assertIn("layer height", refused(self, layer_height=0.07))
        self.assertIn("line width", refused(self, line_width=0.4 * 1.8))
        self.assertIn("line width", refused(self, line_width=0.4 * 2.0))
        k = kinfo()
        k["limits"] = dict(k["limits"], max_velocity=2000.0)
        self.assertIn("10 to 1000 mm/s", refused(self, k=k, speed=1200))

    def test_what_the_service_accepts_the_generator_accepts(self):
        for nozzle in (0.2, 0.4, 0.6, 1.0, 1.2):
            k = kinfo(nozzle=nozzle)
            k["limits"] = dict(k["limits"], max_extrude_cross_section=100.0,
                               max_velocity=5000.0)
            for f in (0.08, 0.3, 0.5, 0.8, 1.0):
                for r in (0.9, 1.125, 1.5, 1.75, 2.0):
                    for speed in (10, 100, 1000, 1001):
                        layer = round(f * nozzle, 3)
                        width = round(r * nozzle, 3)
                        try:
                            s = tp.check_request(request(
                                nozzle=nozzle, layer_height=layer,
                                line_width=width, speed=speed), k)
                        except tp.Refused:
                            continue
                        o = tp.gen_opts(s, k)
                        o.pop("start"), o.pop("end")
                        try:
                            gen.check(dict(o, start=[], end=[]))
                        except errors.TowerError as e:
                            self.fail("service accepted, generator refused "
                                      "(nozzle %s layer %s width %s speed %s): %s"
                                      % (nozzle, layer, width, speed, e))


class ObjectEndBeforeTheLift(unittest.TestCase):
    def tail_order(self, text, name):
        lines = text.splitlines()
        end = lines.index("EXCLUDE_OBJECT_END NAME=%s" % name)
        # the last printed line comes before it, the final retract and lift
        # after it
        last_e = max(i for i, l in enumerate(lines)
                     if l.startswith("G1 ") and " E" in l and " E-" not in l)
        retract = max(i for i, l in enumerate(lines) if l.startswith("G1 E-"))
        lift = max(i for i, l in enumerate(lines)
                   if l.startswith("G1 Z") and i < len(lines) - 1)
        self.assertLess(last_e, end)
        self.assertLess(end, retract)
        self.assertLess(end, lift)

    @unittest.skipUnless(REAL, "the ringing tower model is not here")
    def test_tower(self):
        k = kinfo()
        s = tp.check_request(request(), k)
        o = tp.gen_opts(s, k)
        res = tower.build(REAL[0], o)
        g, _ = tp.finish_gcode(res["gcode"], res["summary"], s, k)
        self.tail_order(g, tp.OBJECT_NAME)
        self.assertEqual(g.count("EXCLUDE_OBJECT_END"), 1)

    def test_square(self):
        k = kinfo(gcode_dir=tempfile.mkdtemp())
        req = {"material": "pla", "nozzle_temp": "220", "bed_temp": "60",
               "fan": "100", "confirmed": True}
        text, plan, _ = sq.make_file(k, {}, req, "0.44.1")
        self.tail_order(text, sq.OBJECT_NAME)
        self.assertEqual(text.count("EXCLUDE_OBJECT_END"), 1)
        # without [exclude_object]: none at all
        text, plan, _ = sq.make_file(dict(k, exclude_object=False), {}, req, "0.44.1")
        self.assertNotIn("EXCLUDE_OBJECT", text)


class SquareFlow(unittest.TestCase):
    def make(self, nozzle):
        k = kinfo(gcode_dir=tempfile.mkdtemp(), nozzle=nozzle)
        k["limits"] = dict(k["limits"], max_extrude_cross_section=100.0)
        req = {"material": "pla", "nozzle_temp": "220", "bed_temp": "60",
               "fan": "100", "confirmed": True}
        return sq.make_file(k, {}, req, "0.44.1")[1]

    def test_a_large_nozzle_gets_a_warning(self):
        plan = self.make(1.0)
        self.assertAlmostEqual(plan["summary"]["flow_mm3_s"], 17.3, delta=0.2)
        self.assertTrue(any("mm3 of plastic per second" in n and "about 12 mm3/s" in n
                            for n in plan["notes"]), plan["notes"])

    def test_a_standard_nozzle_does_not(self):
        plan = self.make(0.4)
        self.assertLess(plan["summary"]["flow_mm3_s"], sq.FLOW_HINT)
        self.assertFalse(any("plastic per second" in n for n in plan["notes"]))

    def test_same_rule_of_thumb_as_the_tower(self):
        from motioncal.tower import plan
        self.assertEqual(sq.FLOW_HINT, plan.FLOW_HINT)


if __name__ == "__main__":
    unittest.main()
