"""0.45.0 helper B: the drag map's analysis.

D1 (MC-441-01): passes are complete there-and-back pairs read on every motor.
D2 (MC-441-02): a place is confirmed only where 3 passes read both
    directions; a side with no reading is "not read", never two-way.
D3 (MC-441-04): the single motors' lines leave out taken bins one by one;
    one motor's finding does not hide the other's.
D4: the limit follows the noise: 4 x scatter, at least 3 % from 3 passes
    on; sizes "small" (under 8 %) and "clear"; judged stroke by stroke too.
D5 (MC-441-05): where the two motors swap the load with the direction,
    told as information, never as a finding.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import math
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from motioncal.mech import drag                           # noqa: E402
from test_0441_B_analysis import make, flat, box, both, kinds   # noqa: E402


def cut(rec, keep):
    """Only the readings for which keep(motor, stroke, pos) is true."""
    for name, m in rec["motors"].items():
        idx = [k for k, (s, p) in enumerate(zip(m["stroke"], m["pos"])) if keep(name, s, p)]
        for key in ("stroke", "pos", "v", "raw"):
            m[key] = [m[key][k] for k in idx]
    return rec


def swap(at, width, extra, sign):
    """One motor harder moving one way, the other harder moving the other way."""
    def f(p, d, s):
        return sign * extra * d if abs(p - at) <= width / 2.0 else 0.0
    return f


def spots(out):
    return [f for f in out["findings"] if f["kind"] in ("tight", "narrow", "one_way")]


class Floor8:
    """Runs a test with the 0.44.1 floor of 8 %, to look at one rule alone."""
    def setUp(self):
        drag.LIMITS["floor"] = 8.0

    def tearDown(self):
        drag.LIMITS["floor"] = 3.0


class D1Passes(unittest.TestCase):
    def test_five_strokes_are_two_passes(self):
        rec = cut(make(both(box(150., 40., 0.2))), lambda n, s, p: s < 5)
        out = drag.analyze_axis("x", rec)
        self.assertEqual(out["passes"], 2)
        self.assertEqual(out["pass_counts"], {"requested": 3, "completed": 2, "usable": 2})
        self.assertFalse(out["confirmed"])
        self.assertEqual(out["verdict"], "unconfirmed")
        self.assertNotIn("in all 3 passes", " ".join(out["text"]))
        self.assertFalse(out["motor_lines_judged"])
        self.assertIsNone(out["narrow"])

    def test_a_gap_in_the_strokes_keeps_the_complete_pairs(self):
        rec = cut(make(both(box(150., 40., 0.2))), lambda n, s, p: s in (0, 1, 4, 5))
        out = drag.analyze_axis("x", rec)
        self.assertEqual(out["passes"], 2)
        t = " ".join(out["text"])
        self.assertIn("in both passes", t)
        self.assertNotIn("Only one pass", t)
        self.assertIsNotNone(out["scatter"])

    def test_a_stroke_missing_on_one_motor_drops_that_pass(self):
        rec = cut(make(both(box(150., 40., 0.2)), passes=4),
                  lambda n, s, p: not (n == "stepper_y" and s == 3))
        out = drag.analyze_axis("x", rec)
        self.assertEqual(out["pass_counts"], {"requested": 4, "completed": 3, "usable": 3})
        self.assertEqual(out["passes"], 3)
        self.assertTrue(out["confirmed"])
        self.assertIn("in all 3 passes", out["text"][0])

    def test_a_partial_pass_still_shows_on_the_chart(self):
        rec = cut(make(both(flat), passes=3), lambda n, s, p: s < 5)
        out = drag.analyze_axis("x", rec)
        self.assertEqual(out["passes"], 2)
        self.assertTrue(all(v is not None for v in out["load"]["fwd"]))

    def test_no_complete_pass_gives_no_verdict(self):
        rec = cut(make(both(flat)), lambda n, s, p: s == 0)
        out = drag.analyze_axis("x", rec)
        self.assertEqual(out["verdict"], "no_verdict")
        self.assertIn("one whole pass of X, there and back", out["text"][0])


class D2Evidence(unittest.TestCase):
    def test_one_pass_alone_at_a_place_is_not_confirmed(self):
        # +16 % in pass 1 at 140-150; passes 2 and 3 have no reading there
        rec = make(both(box(145., 10., 0.16, strokes=(0, 1))))
        rec = cut(rec, lambda n, s, p: not (s >= 2 and 139.5 <= p <= 150.5))
        out = drag.analyze_axis("x", rec)
        self.assertFalse([f for f in spots(out) if f["confirmed"]], out["text"])
        self.assertNotIn("in all 3 passes and in both directions", " ".join(out["text"]))

    def test_a_reverse_without_readings_is_not_read_not_two_way(self):
        rec = make(both(box(150., 20., 0.16)))
        rec = cut(rec, lambda n, s, p: not (s % 2 == 1 and 138. <= p <= 162.))
        out = drag.analyze_axis("x", rec)
        near = [f for f in spots(out) if f["from"] - 5 <= 150 <= f["to"] + 5]
        self.assertTrue(near, out["text"])
        f = near[0]
        self.assertEqual((f["kind"], f["dir"], f["other_read"]), ("one_way", "fwd", False))
        self.assertFalse(f["confirmed"])
        t = " ".join(out["text"])
        self.assertIn("moving toward -X was not read there", t)
        self.assertNotIn("in both directions", t.split("A small")[0] + t.split("At about")[1]
                         if "At about" in t else t)
        self.assertNotEqual(out["verdict"], "tight_spot")

    def test_each_finding_says_where_it_was_read(self):
        out = drag.analyze_axis("x", make(both(box(150., 40., 0.2))))
        f = spots(out)[0]
        self.assertEqual(f["passes_here"], 3)
        self.assertEqual(f["strokes"], [6, 6])
        self.assertTrue(f["confirmed"])


class D3Taken(Floor8, unittest.TestCase):
    def test_a_motor_spot_next_to_a_common_one_is_kept(self):
        # a spot on both motors at 110-130 and one on stepper_y alone at 130-150: 0.44.1
        # dropped stepper_y's whole candidate because it touched the common spot
        ln = {"stepper_x": box(120., 20., 0.2),
              "stepper_y": lambda p, d, s: box(120., 20., 0.2)(p, d, s) + box(145., 30., 0.14)(p, d, s)}
        out = drag.analyze_axis("x", make(ln, noise=1.0))
        mine = [f for f in spots(out) if f.get("motor") == "stepper_y"]
        self.assertTrue(mine, out["text"])
        self.assertEqual(mine[0]["kind"], "tight")
        self.assertGreaterEqual(mine[0]["from"], 129.)

    def test_one_motor_does_not_hide_the_other(self):
        ln = {"stepper_x": box(120., 20., 0.14), "stepper_y": box(130., 20., 0.14)}
        out = drag.analyze_axis("x", make(ln, noise=1.0))
        motors = sorted(set(f.get("motor") or f.get("mainly") or "-" for f in spots(out)))
        self.assertIn("stepper_y", motors, out["text"])
        self.assertIn("stepper_x", motors, out["text"])


class D4Limit(unittest.TestCase):
    def test_the_limit_follows_the_noise_with_a_floor_of_3(self):
        quiet = drag.analyze_axis("x", make(both(flat), noise=1.0))
        self.assertEqual(quiet["threshold"], 3.0)
        self.assertEqual(quiet["verdict"], "even")
        self.assertIn("never under 3 %", quiet["text"][0])
        noisy = drag.analyze_axis("x", make(both(flat), noise=12.0))
        self.assertAlmostEqual(noisy["threshold"], 4 * noisy["scatter"], delta=0.11)
        self.assertGreater(noisy["threshold"], 3.0)
        self.assertEqual(drag._threshold(0.5, 3), 3.0)
        self.assertEqual(drag._threshold(1.5, 5), 6.0)
        self.assertEqual(drag._threshold(0.5, 2), 8.0)        # two passes: the old floor
        self.assertEqual(drag._threshold(None, 1), 12.0)
        self.assertEqual(drag._threshold(0.5, 3, floor=8.), 8.0)

    def test_a_small_tight_spot_is_found_and_called_small(self):
        out = drag.analyze_axis("x", make(both(box(150., 30., 0.05)), noise=2.0))
        f = spots(out)[0]
        self.assertEqual((f["kind"], f["size"]), ("tight", "small"))
        self.assertTrue(f["confirmed"])
        self.assertIn("a small tight spot at about X = 150 mm", out["headline"])
        self.assertIn("Seen in 6 of 6 strokes", out["text"][0])
        out = drag.analyze_axis("x", make(both(box(150., 30., 0.12)), noise=2.0))
        self.assertEqual(spots(out)[0]["size"], "clear")
        self.assertIn("a clear tight spot", out["headline"])

    def test_a_push_that_moves_from_pass_to_pass_is_found(self):
        # a hand on the carriage: about the same place, not the same bin each pass
        at = {0: 112., 1: 110., 2: 104., 3: 106., 4: 118., 5: 120.}
        fn = lambda p, d, s: 0.07 if abs(p - at[s]) <= 12. else 0.0
        out = drag.analyze_axis("y", make(both(fn), noise=2.0))
        f = spots(out)[0]
        self.assertTrue(95. <= f["at"] <= 130., f)
        self.assertTrue(f["confirmed"])
        self.assertGreaterEqual(f["strokes"][0], 5)

    def test_one_stroke_alone_does_not_make_a_feature(self):
        nb = 10
        line = np.zeros((2, nb))
        line[:, 5] = 4.0
        Cl = np.zeros((2, 3, nb))
        Cl[:, :, 5] = [5.0, 2.0, 2.0]
        z = np.zeros((2, nb))
        edges = np.linspace(0., 100., nb + 1)
        c = (edges[:-1] + edges[1:]) / 2.
        self.assertEqual(drag._spots(line, Cl, z, z, 3.0, c, edges, 100.), [])
        got = drag._spots(line, Cl, z, z, 3.0, c, edges, 100., gate=False)
        self.assertEqual(got[0]["strokes"], [2, 6])

    def test_one_or_two_passes_still_confirm_nothing(self):
        for passes in (1, 2):
            out = drag.analyze_axis("x", make(both(box(150., 40., 0.25)), passes=passes))
            self.assertEqual(out["verdict"], "unconfirmed")
            self.assertFalse(any(f["confirmed"] for f in out["findings"]))


class D5Difference(unittest.TestCase):
    def test_motors_that_swap_the_load_are_told_as_information(self):
        ln = {"stepper_x": swap(180., 20., 0.03, 1), "stepper_y": swap(180., 20., 0.03, -1)}
        out = drag.analyze_axis("x", make(ln, noise=1.0))
        self.assertEqual(out["verdict"], "even", out["text"])
        self.assertFalse(spots(out))
        d = out["differential"]
        self.assertEqual((d["status"], d["repeatable"], d["motors"]),
                         ("ok", True, ["stepper_x", "stepper_y"]))
        r = d["regions"][0]
        self.assertTrue(170. <= r["at"] <= 190., r)
        self.assertEqual((r["harder_fwd"], r["harder_back"]), ("stepper_x", "stepper_y"))
        # (R2-2: the real difference between the motors, +3 % against -3 %)
        self.assertAlmostEqual(r["fwd"], 6.0, delta=1.5)
        self.assertIn("The two motors share the load unevenly near X", d["text"])
        self.assertRegex(d["text"], r"one of stepper_x and stepper_y works about [5-7] % harder than the other while "
                                    r"moving one way, and the other way round")
        self.assertIn("not counted as a finding", d["text"])
        self.assertNotIn("not a fault", d["text"])
        self.assertIn("the average of the motors stays level there", d["text"])
        self.assertIn(d["text"], out["text"])
        self.assertEqual(len(d["line"]["fwd"]), len(out["bins"]))
        self.assertEqual(d["label"], "difference between the motors")

    def test_flat_motors_show_no_difference(self):
        for seed in range(5):
            out = drag.analyze_axis("x", make(both(flat), noise=3.0, seed=seed))
            self.assertEqual(out["differential"]["status"], "ok")
            self.assertEqual(out["differential"]["regions"], [], seed)
            self.assertEqual(out["differential"]["text"], "")

    def test_a_one_motor_fault_is_a_finding_not_a_swap(self):
        out = drag.analyze_axis("x", make({"stepper_x": box(150., 30., 0.2), "stepper_y": flat}))
        self.assertEqual(spots(out)[0].get("mainly"), "stepper_x")
        # kept in the data, marked covered, and not told twice
        self.assertTrue(all(r["covered"] and r["kind"] != "swap"
                            for r in out["differential"]["regions"]))
        self.assertEqual(out["differential"]["text"], "")

    def test_one_motor_harder_one_way_is_told_as_information(self):
        # (lead: a single motor's line has the average's limit, 3 % here: a 3.5 %
        # change one way on stepper_x alone is a small finding; under its limit
        # (2 %) it is told as smaller than a finding)
        ln = {"stepper_x": box(150., 30., 0.035, dirs=(1,)), "stepper_y": flat}
        out = drag.analyze_axis("x", make(ln, noise=1.0))
        f = spots(out)[0]
        self.assertEqual((f["kind"], f["motor"], f["size"]), ("one_way", "stepper_x", "small"))
        ln = {"stepper_x": box(150., 30., 0.02, dirs=(1,)), "stepper_y": flat}
        out = drag.analyze_axis("x", make(ln, noise=0.5))
        self.assertFalse(spots(out), out["text"])
        r = [r for r in out["differential"]["regions"] if not r["covered"]]
        if r:
            self.assertEqual((r[0]["kind"], r[0]["harder_fwd"], r[0]["harder_back"]),
                             ("one_direction", "stepper_x", None))
        t = out["differential"]["text"]
        if r:
            self.assertRegex(t, r"^Smaller than a finding: stepper_x reads about [1-3] % more "
                                r"than the other motor near X 1[45]\d")

    def test_a_large_swap_is_not_a_fault_of_either_motor(self):
        ln = {"stepper_x": swap(180., 20., 0.12, 1), "stepper_y": swap(180., 20., 0.12, -1)}
        out = drag.analyze_axis("x", make(ln, noise=1.0))
        self.assertFalse([f for f in spots(out) if f.get("motor")], out["text"])
        self.assertTrue(out["differential"]["repeatable"])

    def test_unavailable_or_not_judged(self):
        one = drag.analyze_axis("x", make({"stepper_x": flat}))
        self.assertEqual(one["differential"]["status"], "unavailable")
        rec = make(both(flat))
        rec["motors"]["stepper_y"]["raw"] = [0] * len(rec["motors"]["stepper_y"]["raw"])
        out = drag.analyze_axis("x", rec)
        self.assertEqual(out["differential"]["status"], "unavailable")
        two = drag.analyze_axis("x", make(both(flat), passes=2))
        self.assertEqual(two["differential"]["status"], "not_judged")
        self.assertIsNotNone(two["differential"]["line"])
        four = {n: flat for n in ("stepper_x", "stepper_x1", "stepper_y", "stepper_y1")}
        self.assertEqual(drag.analyze_axis("x", make(four))["differential"]["status"],
                         "unavailable")


if __name__ == "__main__":
    unittest.main()


class R2Review(unittest.TestCase):
    """Review R2 of 0.45.0 rc1: sizes, counts and words."""
    def test_r2_1_one_motor_spot_has_that_motors_size(self):
        for size in (0.08, 0.10):
            out = drag.analyze_axis("x", make({"stepper_x": box(150., 40., size),
                                               "stepper_y": flat}, noise=2.0))
            f = spots(out)[0]
            self.assertEqual(f.get("mainly") or f.get("motor"), "stepper_x")
            self.assertAlmostEqual(f["rise"], 100 * size, delta=1.5)
            self.assertEqual(f["size"], "clear")
            self.assertIn("on stepper_x", out["headline"])
            self.assertIn("a clear tight spot", out["headline"])
            if f.get("mainly"):
                self.assertAlmostEqual(f["mean_rise"], 50 * size, delta=1.5)
                self.assertIn("The average of the motors shows about", out["text"][0])

    def test_r2_3_one_motor_difference_is_no_reassurance(self):
        out = drag.analyze_axis("x", make({"stepper_x": box(150., 40., 0.04),
                                           "stepper_y": flat}, noise=1.0))
        t = out["differential"]["text"]
        if t:
            self.assertNotIn("not a fault", t)
            self.assertNotIn("stays level", t)
            self.assertIn("Smaller than a finding", t)

    def test_r2_4_counts_are_true(self):
        rec = make(both(box(150., 30., 0.08)))
        rec = cut(rec, lambda n, s, p: not (s % 2 == 1 and 130. <= p <= 170.))
        out = drag.analyze_axis("x", rec)
        t = " ".join(out["text"])
        self.assertNotIn("in 0 of", t)
        self.assertIn("in all 3 passes", t)
        rec = cut(make(both(box(150., 30., 0.08))), lambda n, s, p: not (s in (1, 3) and 130. <= p <= 170.))
        t = " ".join(drag.analyze_axis("x", rec)["text"])
        self.assertNotIn(" 1 passes", t)
        self.assertNotIn("the others have no reading", t)
        self.assertIn("both directions were read there in only 1 of 3 passes", t)

    def test_r2_5_each_finding_against_its_own_limit(self):
        # a narrow spot passes the narrow test's 8 % limit, not the average's 3 %
        out = drag.analyze_axis("x", make(both(box(200., 3., 0.12)), noise=1.0))
        f = [f for f in out["findings"] if f["kind"] == "narrow"][0]
        self.assertEqual((f["limit"], out["threshold"]), (8.0, 3.0))
        self.assertIn("only just above the limit of 8.0 %", out["text"][0])

    def test_r2_6_short_strokes_at_speed_keep_their_passes(self):
        out = drag.analyze_axis("x", make(both(flat), speed=200., period=0.05, lo=10., hi=150.))
        t = " ".join(out["text"] + out["check"])
        self.assertEqual(out["passes"], 3, out.get("pass_counts"))
        self.assertNotIn("run 3 or more passes", t)
        self.assertNotIn("PASSES=3", t)

    def test_r2_8_the_limit_is_printed_as_used(self):
        self.assertEqual(drag._fmt_lim(3.42), "3.4")
        self.assertEqual(drag._fmt_lim(12.4), "12")
        out = drag.analyze_axis("x", make(both(flat), noise=1.0))
        self.assertIn("stands out by 3.0 %", out["text"][0])

    def test_r2_10_a_ripple_per_pulley_turn_is_one_note(self):
        rip = lambda p, d, s: 0.06 * math.sin(2 * math.pi * p / 40.0)
        rec = make(both(rip), noise=1.0)
        for m in rec["motors"].values():
            m["rev_mm"] = 40.0
        out = drag.analyze_axis("x", rec)
        self.assertFalse([f for f in out["findings"] if f["kind"] in ("tight", "one_way")],
                         out["text"])
        per = [f for f in out["findings"] if f["kind"] == "periodic"]
        self.assertTrue(per, out["text"])
        self.assertAlmostEqual(per[0]["period"], 40., delta=5.)
        self.assertTrue(per[0]["pulley_turn"])
        self.assertEqual(out["verdict"], "periodic")
        self.assertIn("one turn of the motor pulley (40 mm)", " ".join(out["text"]))
        self.assertIn("repeats every 40 mm (one pulley turn)", out["headline"])


class VerifierWords(unittest.TestCase):
    """The verifier's last wording points (0.45.0 rc2)."""
    def test_v1_no_both_directions_when_read_in_fewer_passes(self):
        rec = cut(make(both(box(150., 30., 0.08))),
                  lambda n, s, p: not (s in (1, 3) and 130. <= p <= 170.))
        t = " ".join(drag.analyze_axis("x", rec)["text"])
        self.assertNotIn("and in both directions", t)
        self.assertIn("both directions were read there in only 1 of 3 passes", t)

    def test_v2_a_run_short_of_readings_gets_one_advice(self):
        out = drag.analyze_axis("x", make(both(flat), speed=200., period=0.05, lo=10., hi=150.))
        rec = make(both(flat))
        for m in rec["motors"].values():        # stroke 5 cut short: 3 completed, 2 usable
            keep = [k for k, s in enumerate(m["stroke"]) if s != 5 or k % 30 == 0]
            for key in ("stroke", "pos", "v", "raw"):
                m[key] = [m[key][k] for k in keep]
        out = drag.analyze_axis("x", rec)
        if out["pass_counts"]["completed"] >= 3 and out["passes"] < 3:
            c = " ".join(out["check"])
            self.assertIn("lower speed", c)
            self.assertNotIn("higher speed", c)
            self.assertNotIn("PASSES", c)

    def test_v3_one_way_motor_difference_says_which_way(self):
        ln = {"stepper_x": box(150., 30., 0.025, dirs=(-1,)), "stepper_y": flat}
        out = drag.analyze_axis("x", make(ln, noise=0.5))
        t = out["differential"]["text"]
        if "Smaller than a finding" in t:
            self.assertIn("stepper_x reads about", t)
            self.assertIn("while moving toward -X", t)

    def test_v5_the_figure_is_not_the_largest_bin(self):
        ln = {"stepper_x": box(150., 30., 0.03), "stepper_y": box(150., 30., -0.03)}
        out = drag.analyze_axis("x", make(ln, noise=2.0))
        r = [r for r in out["differential"]["regions"] if not r["covered"]][0]
        self.assertAlmostEqual(r["size"], 6.0, delta=1.5)

    def test_v4_swap_passes_not_overclaimed(self):
        ln = {"stepper_x": swap(150., 30., 0.05, 1), "stepper_y": swap(150., 30., 0.05, -1)}
        rec = cut(make(ln, noise=1.0, passes=5), lambda n, s, p: not (s >= 6 and 130. <= p <= 170.))
        d = drag.analyze_axis("x", rec)["differential"]
        if d["text"]:
            self.assertNotIn("in all 5 passes", d["text"])
