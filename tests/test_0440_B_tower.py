"""0.44.0 helper B, ringing tower: Kalico's per-axis acceleration limits
(finding 23), {purge_line} refused in the end lines (finding 24), plain start
and end lines tied to the bed and Z travel (G.md 3), Klipper's default
cross-section on Kalico (G.md 4), an oversized number and a damping ratio of
1 are plain refusals."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_tower_print import kinfo, request  # noqa: E402

from motioncal import tower_print as tp  # noqa: E402


class Requests(unittest.TestCase):
    def test_purge_line_in_end_refused(self):
        with self.assertRaises(tp.Refused) as cm:
            tp.check_request(request(end=["{purge_line}", "PRINT_END"]), kinfo())
        self.assertIn("start lines only", str(cm.exception))

    def test_per_axis_accel_caps(self):
        s = tp.check_request(request(accel=9000), kinfo(axis_accel={"x": 10000., "y": 4000.}))
        self.assertEqual(s["accel"], 4000.)
        self.assertTrue(any("max_y_accel" in n for n in s["notes"]))
        s = tp.check_request(request(accel=3000), kinfo(axis_accel={"x": 10000., "y": 4000.}))
        self.assertEqual(s["accel"], 3000.)
        s = tp.check_request(request(accel=9000), kinfo())
        self.assertEqual(s["accel"], 9000.)

    def test_overflow_is_a_refusal(self):
        with self.assertRaises(tp.Refused):
            tp.check_request(request(speed=10 ** 400), kinfo())

    def test_damping_one_refused(self):
        picks = {"x": [{"type": "mzv", "freq": 60., "damping": 1.0}], "y": []}
        with self.assertRaises(tp.Refused):
            tp.check_request(request(picks=picks), kinfo(shaper_max_damping={}))


class Info(unittest.TestCase):
    def test_cross_section_default(self):
        self.assertAlmostEqual(tp._xsec({"nozzle_diameter": "0.4"}), 0.64)
        self.assertAlmostEqual(tp._xsec({"nozzle_diameter": "0.4",
                                         "max_extrude_cross_section": "1.0"}), 1.0)

    def test_axis_accel(self):
        class Kin:
            max_accels = [10000., 4000., 100.]

        class TH:
            def get_kinematics(self):
                return Kin()
        self.assertEqual(tp.axis_accel(TH(), {"kinematics": "limited_corexy"}),
                         {"x": 10000., "y": 4000.})
        self.assertEqual(tp.axis_accel(TH(), {"kinematics": "corexy"}), {})

    def test_plain_lines_follow_the_bed(self):
        k = kinfo(start_macro=None, end_macro=None)
        h = tp.line_hash(None, k)
        st = {"end": {"macro": "", "hash": h, "lines": ["G1 Z10 F600"]}}
        self.assertTrue(tp.setup_info(k, st)["end"]["confirmed"])
        k2 = kinfo(start_macro=None, end_macro=None,
                   bed={"x": [0.0, 220.0], "y": [0.0, 220.0]})
        out = tp.setup_info(k2, st)["end"]
        self.assertFalse(out["confirmed"])
        self.assertIn("changed", out["notes"][0])


if __name__ == "__main__":
    unittest.main()
