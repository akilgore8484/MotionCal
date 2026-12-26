"""0.44.1 helper B: the drag map's analysis. RDM-03 (a feature much higher
in one direction is two-way with the weaker side named, never "even"),
RDM-02 (the finding test per motor), RDM-01 (features narrower than a
bin), RDM-06 (scatter after each stroke's own level; low-sensitivity
wording), the resolution in the result, and the help texts.

The readings are made here from a load function per motor, as the drivers
would give them at constant speed (a higher load gives a lower number).

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import json
import math
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from motioncal.mech import drag                           # noqa: E402


def make(loads, noise=2.0, seed=1, passes=3, base=200., lo=10., hi=290., speed=100.,
         period=0.025, top=510):
    """loads: {motor: f(pos, direction +1/-1, stroke) -> share of extra load}."""
    rng = random.Random(seed)
    rec = {"lo": lo, "hi": hi, "speed": speed, "passes": passes, "current_cut": 0.,
           "motors": {}}
    for name, fn in loads.items():
        m = {"driver": "tmc2209", "source": "StealthChop", "top": top, "ok": True,
             "stepper": name, "stroke": [], "pos": [], "v": [], "raw": [], "failed": 0}
        for s in range(2 * passes):
            d = 1 if s % 2 == 0 else -1
            x = rng.random() * speed * period
            while x <= hi - lo:
                pos = lo + x if d > 0 else hi - x
                val = base * (1.0 - fn(pos, d, s)) + rng.gauss(0, noise)
                m["stroke"].append(s)
                m["pos"].append(round(pos, 3))
                m["v"].append(speed)
                m["raw"].append(int(round(max(0, min(top, val)))))
                x += speed * period
        rec["motors"][name] = m
    return rec


def flat(p, d, s):
    return 0.0


def setUpModule():
    # These tests were written for the fixed 8 % floor of 0.44.1 and test the
    # classifier against that limit; 0.45.0 (D4) lowered the floor to 3 % (the
    # limit now follows the noise: tests/test_0450_B_analysis.py)
    drag.LIMITS["floor"] = 8.0


def tearDownModule():
    drag.LIMITS["floor"] = 3.0


def box(at, width, extra, dirs=(1, -1), strokes=None):
    def f(p, d, s):
        if strokes is not None and s not in strokes:
            return 0.0
        return extra if (abs(p - at) <= width / 2.0 and d in dirs) else 0.0
    return f


def both(fn):
    return {"stepper_x": fn, "stepper_y": fn}


def kinds(out):
    return [f["kind"] for f in out["findings"]]


class Directions(unittest.TestCase):
    """RDM-03"""
    def test_much_higher_one_way_is_two_way_with_the_weaker_side_named(self):
        for fwd, back in ((0.15, 0.06), (0.30, 0.07)):
            fn = lambda p, d, s, fwd=fwd, back=back: (fwd if d > 0 else back) if abs(p - 150.) <= 20 else 0.
            out = drag.analyze_axis("x", make(both(fn)))
            self.assertEqual(out["verdict"], "tight_spot", out["text"])
            f = out["findings"][0]
            self.assertEqual((f["kind"], f["weaker"]), ("tight", "back"))
            self.assertAlmostEqual(f["rise_dir"]["fwd"], 100 * fwd, delta=2.)
            self.assertAlmostEqual(f["rise_dir"]["back"], 100 * back, delta=2.)
            t = out["text"][0]
            self.assertIn("in both directions but much less toward -X", t)
            self.assertIn("about %.0f %% above the rest of the travel there while moving "
                          "toward +X" % (100 * fwd), t)
            self.assertNotIn("even", out["headline"])
            self.assertTrue(any("pushes or pulls one way" in c for c in out["check"]))

    def test_the_other_side_under_half_is_one_way(self):
        fn = lambda p, d, s: (0.15 if d > 0 else 0.03) if abs(p - 150.) <= 20 else 0.
        out = drag.analyze_axis("x", make(both(fn)))
        self.assertEqual(out["verdict"], "one_way")
        self.assertEqual(kinds(out), ["one_way"])

    def test_even_both_ways_has_no_weaker_side(self):
        out = drag.analyze_axis("x", make(both(box(150., 40., 0.2))))
        f = out["findings"][0]
        self.assertEqual(f["kind"], "tight")
        self.assertNotIn("weaker", f)
        self.assertIn("in all 3 passes and in both directions", out["text"][0])

    def test_a_feature_cut_by_a_bin_edge_stays_one_finding(self):
        # 7.5 mm wide: the bin edge cuts it differently in the two directions
        out = drag.analyze_axis("x", make(both(box(150., 7.5, 0.375)), noise=0.))
        self.assertEqual(kinds(out), ["tight"])


class PerMotor(unittest.TestCase):
    """RDM-02"""
    def test_a_feature_on_one_motor_alone_is_found_and_named(self):
        for b in (0.0, -0.2):
            out = drag.analyze_axis("x", make({"stepper_x": box(150., 40., 0.14 if not b else 0.2),
                                               "stepper_y": box(150., 40., b)}))
            self.assertEqual(out["verdict"], "tight_spot", out["text"])
            f = out["findings"][0]
            self.assertEqual((f["kind"], f["motor"]), ("tight", "stepper_x"))
            self.assertIn("on stepper_x only", out["text"][0])
            self.assertRegex(out["text"][0], r"The average of the motors shows (only about [1-9]|nothing)")
            self.assertIn("on stepper_x", out["headline"])
            self.assertLess(f["mean_rise"], 8.)
            for n in ("stepper_x", "stepper_y"):
                self.assertIn("threshold", out["motors"][n])
                self.assertIn("scatter", out["motors"][n])
                self.assertEqual(len(out["motors"][n]["load"]["fwd"]), len(out["bins"]))

    def test_a_feature_the_average_finds_is_not_told_twice(self):
        out = drag.analyze_axis("x", make({"stepper_x": box(150., 40., 0.2), "stepper_y": flat}))
        self.assertEqual(kinds(out), ["tight"])
        self.assertEqual(out["findings"][0].get("mainly"), "stepper_x")
        self.assertNotIn("motor", out["findings"][0])

    def test_one_motor_one_way(self):
        out = drag.analyze_axis("x", make({"stepper_x": box(100., 40., 0.15, dirs=(-1,)),
                                           "stepper_y": flat}))
        self.assertEqual(out["verdict"], "one_way", out["text"])
        f = out["findings"][0]
        # (here the average just reaches the limit too: then it is the average's
        # finding, named after the motor that carries it)
        self.assertEqual((f["dir"], f.get("motor") or f.get("mainly")), ("back", "stepper_x"))
        self.assertTrue("of stepper_x alone" in out["text"][0] or
                        "load of stepper_x is" in out["text"][0], out["text"])
        out = drag.analyze_axis("x", make({"stepper_x": box(100., 40., 0.12, dirs=(-1,)),
                                           "stepper_y": flat}))
        f = out["findings"][0]
        self.assertEqual((f["kind"], f["dir"], f["motor"]), ("one_way", "back", "stepper_x"))
        self.assertIn("of stepper_x alone", out["text"][0])

    def test_not_with_fewer_than_3_passes(self):
        out = drag.analyze_axis("x", make({"stepper_x": box(150., 40., 0.14), "stepper_y": flat},
                                          passes=2))
        self.assertFalse([f for f in out["findings"] if f.get("motor")])


class Narrow(unittest.TestCase):
    """RDM-01"""
    def test_a_dip_narrower_than_a_bin_is_found(self):
        for w in (2.5, 5.0):
            out = drag.analyze_axis("x", make(both(box(150., w, 0.375)), noise=0.))
            self.assertEqual(out["verdict"], "tight_spot", (w, out["text"]))
            f = out["findings"][0]
            self.assertEqual(f["kind"], "narrow")
            self.assertAlmostEqual(f["at"], 150., delta=3.)
            self.assertGreater(f["rise"], 25.)
            self.assertEqual(f["strokes"], [6, 6])
            self.assertIn("narrow tight spot at about X = 150 mm", out["headline"])
            self.assertIn("narrower than one point of the chart (10 mm)", out["text"][0])
            b = min(range(len(out["bins"])), key=lambda i: abs(out["bins"][i] - 150.))
            self.assertGreater(max(out["narrow"]["fwd"][b - 1:b + 2]), 25.)

    def test_with_noise_too(self):
        out = drag.analyze_axis("x", make(both(box(150., 3.0, 0.35)), noise=4., seed=5))
        self.assertIn("narrow", kinds(out), out["text"])

    def test_on_one_motor_alone(self):
        out = drag.analyze_axis("x", make({"stepper_x": box(200., 3.0, 0.4), "stepper_y": flat},
                                          noise=1.))
        f = [f for f in out["findings"] if f["kind"] == "narrow"]
        self.assertTrue(f, out["text"])
        self.assertAlmostEqual(f[0]["at"], 200., delta=3.)
        self.assertEqual(f[0].get("motor") or f[0].get("mainly"), "stepper_x")
        self.assertIn("stepper_x", out["text"][0])

    def test_only_in_one_pass_is_not_a_finding(self):
        out = drag.analyze_axis("x", make(both(box(150., 3.0, 0.4, strokes=(2, 3))), noise=1.))
        self.assertNotIn("narrow", kinds(out))

    def test_in_one_direction_only_is_not_a_narrow_finding(self):
        out = drag.analyze_axis("x", make(both(box(150., 3.0, 0.4, dirs=(1,))), noise=1.))
        self.assertNotIn("narrow", kinds(out))

    def test_wide_features_and_trends_do_not_leak_into_narrow(self):
        rises = lambda p, d, s: 0.25 * (p - 10.) / 280.
        for fn in (box(150., 40., 0.25), rises, box(200., 140., 0.2)):
            out = drag.analyze_axis("x", make(both(fn), noise=2.))
            self.assertNotIn("narrow", kinds(out), out["findings"])
        # a wide feature with pass-to-pass wobble that splits it
        wob = lambda p, d, s: 0.095 * (s // 2 - 1) * math.sin(p / 17.0 + s // 2)
        fn = lambda p, d, s: wob(p, d, s) + box(150., 40., 0.25)(p, d, s)
        out = drag.analyze_axis("x", make(both(fn), noise=0.))
        self.assertNotIn("narrow", kinds(out), out["findings"])

    def test_one_pass_has_no_narrow_test(self):
        out = drag.analyze_axis("x", make(both(box(150., 3.0, 0.4)), noise=1., passes=1))
        self.assertNotIn("narrow", kinds(out))
        self.assertIsNone(out["narrow"])


class FlatRailsStayQuiet(unittest.TestCase):
    def test_no_finding_from_noise_alone(self):
        for noise in (2., 6., 12.):
            for seed in range(12):
                out = drag.analyze_axis("x", make(both(flat), noise=noise, seed=100 + seed))
                self.assertEqual(out["findings"], [], (noise, seed, out["findings"]))
                self.assertIn(out["verdict"], ("even", "nothing_found"))


class Sensitivity(unittest.TestCase):
    """RDM-06"""
    def test_a_level_that_drifts_from_pass_to_pass_does_not_raise_the_limit(self):
        for step in (0.03, 0.05):
            fn = lambda p, d, s, step=step: box(150., 40., 0.12)(p, d, s) + step * (s // 2 - 1)
            out = drag.analyze_axis("x", make(both(fn)))
            self.assertLess(out["scatter"], 1.)
            self.assertEqual(out["threshold"], 8.)
            self.assertEqual(out["verdict"], "tight_spot", out["text"])

    def test_a_high_limit_says_what_cannot_be_seen(self):
        wob = lambda p, d, s: 0.14 * (s // 2 - 1) * math.sin(p / 17.0 + s // 2)
        fn = lambda p, d, s: wob(p, d, s) + box(150., 40., 0.25)(p, d, s)
        out = drag.analyze_axis("x", make(both(fn), noise=0.))
        self.assertEqual(out["verdict"], "nothing_found", out["text"])
        self.assertTrue(out["low_sensitivity"])
        t = out["text"][0]
        self.assertIn("No repeatable variation above %.0f %%" % out["threshold"], t)
        self.assertIn("smaller changes cannot be seen in this run", t)
        self.assertNotIn("Nothing to do", " ".join(out["check"]))
        self.assertEqual(out["check"], drag.CHECK["unsure"])
        self.assertIn("nothing found above", out["headline"])
        self.assertNotIn("even", drag.summary_lines({"axes": {"x": out}})[0])

    def test_one_pass(self):
        out = drag.analyze_axis("x", make(both(flat), passes=1))
        self.assertEqual(out["verdict"], "nothing_found")
        self.assertIn("Nothing above 12 % was seen in the one pass made; that is not "
                      "confirmed: run 3 or more passes", out["text"][0])
        self.assertIn("first look", out["text"][-1])

    def test_at_the_usual_limit_even_stays(self):
        out = drag.analyze_axis("x", make(both(flat)))
        self.assertEqual((out["verdict"], out["threshold"], out["low_sensitivity"]),
                         ("even", 8.0, False))
        self.assertIn("Nothing to do", out["check"][0])


class Resolution(unittest.TestCase):
    def test_what_the_map_resolves_is_in_the_result(self):
        out = drag.analyze_axis("x", make(both(flat)))
        r = out["resolution"]
        self.assertEqual((r["bin_mm"], r["bins"], r["per_bin"], r["coverage"]), (10.0, 26, 4, 1.0))
        self.assertAlmostEqual(r["spacing_mm"]["median"], 2.5, delta=0.01)
        self.assertLessEqual(r["spacing_mm"]["worst"], 2.6)
        # (where the readings used begin and end: within a reading of 20 and 280 mm)
        self.assertAlmostEqual(r["from"], 20.0, delta=2.6)
        self.assertAlmostEqual(r["to"], 280.0, delta=2.6)
        self.assertAlmostEqual(r["ends_mm"], 10.0, delta=2.6)
        self.assertEqual(len(r["strokes"]), 6)
        self.assertEqual(r["strokes"][1]["dir"], "back")
        self.assertIn("median of about 4 readings per stroke over 10 mm", r["caption"])
        self.assertIn("a reading every 2.5 mm", r["caption"])
        self.assertIn("first and last 10 mm", r["caption"])
        self.assertEqual(r["caption"].count("\n"), 0)

    def test_slow_reads_show_as_coarser_spacing_and_gaps(self):
        rec = make(both(flat), period=0.06)
        m = rec["motors"]["stepper_x"]
        keep = [k for k in range(len(m["pos"])) if not (m["stroke"][k] == 2 and 100 < m["pos"][k] < 130)]
        for key in ("stroke", "pos", "v", "raw"):
            m[key] = [m[key][k] for k in keep]
        r = drag.analyze_axis("x", rec)["resolution"]
        self.assertAlmostEqual(r["spacing_mm"]["median"], 6.0, delta=0.1)
        self.assertGreater(r["spacing_mm"]["worst"], 25.)
        self.assertLess(r["coverage"], 1.0)
        self.assertIn("lack a reading in some stroke", r["caption"])


class StoredRuns(unittest.TestCase):
    def test_an_old_run_still_displays_and_the_result_is_plain_json(self):
        import shutil
        import tempfile
        d = tempfile.mkdtemp()
        try:
            rec = make({"stepper_x": box(150., 3., 0.4), "stepper_y": box(80., 40., 0.2)})
            os.makedirs(os.path.join(d, "raw"))
            with open(os.path.join(d, "raw", "drag.json"), "w") as fh:
                json.dump({"x": {"motors": {n: {k: m[k] for k in ("stroke", "pos", "v", "raw", "failed")}
                                            for n, m in rec["motors"].items()}}}, fh)
            # the meta of a 0.44.0 run: no fault, no unhomed
            meta = {"drag": {"axes": {"x": {"lo": 10., "hi": 290., "speed": 100., "passes": 3,
                                            "motors": [{"stepper": n, "ok": True, "driver": "tmc2209",
                                                        "source": "StealthChop", "top": 510}
                                                       for n in rec["motors"]]}},
                             "passes": 3, "restored": True, "current_cut": 0.}}
            res = drag.analyze(d, meta)
            json.dumps(res)
            x = res["axes"]["x"]
            self.assertIsNone(res["fault"])
            self.assertNotIn("fault", x)
            self.assertIn("resolution", x)
            self.assertEqual(sorted(kinds(x)), ["narrow", "tight"])
            for key in ("verdict", "headline", "text", "findings", "check", "scatter",
                        "threshold", "bins", "load", "motors"):
                self.assertIn(key, x)
        finally:
            shutil.rmtree(d, ignore_errors=True)


class HelpText(unittest.TestCase):
    def test_the_current_cut_default_is_told_right(self):
        name, _fn, text = drag.COMMANDS[0]
        self.assertNotIn("CURRENT_CUT=25]", text)
        self.assertIn("default 0 on TMC2209/2226 and TMC2240 in StealthChop, else 25", text)
        self.assertNotIn("25 by default", drag.__doc__)
        self.assertIn("0 when a\nmotor is read in StealthChop", drag.__doc__)
        self.assertNotIn("CURRENT_CUT=25]", drag.cmd_test_drag.__doc__)


if __name__ == "__main__":
    unittest.main()


class RoundedWording(unittest.TestCase):
    """No sentence may present equal rounded numbers as a difference."""
    def test_near_equal_directions_are_told_plainly(self):
        import re
        for fwd, back in ((0.085, 0.076), (0.082, 0.078), (0.15, 0.06), (0.30, 0.07)):
            fn = lambda p, d, s, fwd=fwd, back=back: (fwd if d > 0 else back) if abs(p - 150.) <= 20 else 0.
            out = drag.analyze_axis("x", make(both(fn), noise=0.5))
            for t in out["text"]:
                m = re.search(r"much less while moving toward \S+ \(about (\d+) %\) than toward "
                              r"\S+ \(about (\d+) %\)", t)
                if m:
                    self.assertLess(int(m.group(1)), int(m.group(2)), t)
            for f in out["findings"]:
                if f.get("weaker"):
                    lo_, hi_ = sorted(f["rise_dir"].values())
                    self.assertLess(round(lo_), round(hi_))
                m = re.search(r"only just above the limit of (\d+) %", " ".join(out["text"]))
                if m and f.get("rise") is not None:
                    self.assertGreater(round(max(f.get("rise_dir", {}).values() or [f["rise"]])),
                                       int(m.group(1)) - 1)

    def test_limits_and_averages_read_right(self):
        import re
        for amp in (0.04, 0.05, 0.06, 0.07):
            wob = lambda p, d, s, amp=amp: amp * (s // 2 - 1) * math.sin(p / 17.0 + s // 2)
            out = drag.analyze_axis("x", make(both(wob), noise=0.))
            t = " ".join(out["text"])
            m = re.search(r"No repeatable variation above (\d+(?:\.\d)?) %", t)
            if out["verdict"] == "nothing_found":
                self.assertGreater(float(m.group(1)), 8, t)
            else:
                self.assertNotIn("No repeatable", t)
        out = drag.analyze_axis("x", make({"stepper_x": box(150., 40., 0.2),
                                           "stepper_y": box(150., 40., -0.2)}))
        self.assertIn("The average of the motors shows nothing there", out["text"][0])
        self.assertNotIn("about 0 %", " ".join(out["text"]))



class ReviewR3(unittest.TestCase):
    def test_r3_1_one_or_two_passes_confirm_nothing(self):
        for passes in (1, 2):
            out = drag.analyze_axis("x", make(both(box(150., 40., 0.25)), passes=passes))
            self.assertEqual(out["verdict"], "unconfirmed", out["text"])
            self.assertFalse(out["confirmed"])
            self.assertTrue(all(f["confirmed"] is False for f in out["findings"]))
            self.assertIn("not confirmed: run 3 or more passes", out["text"][0])
            self.assertIn("not confirmed", out["headline"])
            self.assertNotIn("Nothing to do", " ".join(out["check"]))
            self.assertTrue(out["check"][0].startswith("Run the test again with 3 passes"))
            self.assertIn("drawn but not judged", " ".join(out["text"]))
            self.assertFalse(out["motor_lines_judged"])
            out = drag.analyze_axis("x", make(both(box(150., 3., 0.4)), noise=1., passes=passes))
            self.assertNotIn("narrow", kinds(out))
            out = drag.analyze_axis("x", make(both(flat), passes=passes))
            self.assertEqual(out["verdict"], "nothing_found")
            self.assertNotIn("Nothing to do", " ".join(out["check"]))
        out = drag.analyze_axis("x", make(both(flat)))
        self.assertTrue(out["confirmed"] and out["motor_lines_judged"])

    def test_r3_2_a_dip_narrower_than_the_spacing_counts_in_most_strokes(self):
        # 2 mm, 50 %: a reading lands in it in only part of the strokes
        hits = 0
        for seed in range(20):
            out = drag.analyze_axis("x", make(both(box(200., 2., 0.5)), noise=6., seed=seed))
            f = [g for g in out["findings"] if g["kind"] == "narrow"]
            if f:
                hits += 1
                k, m = f[0]["strokes"]
                self.assertGreaterEqual(k, max(2, -(-2 * m // 3)))
                self.assertAlmostEqual(f[0]["at"], 200., delta=3.)
        self.assertGreaterEqual(hits, 15)
        self.assertIn("a dip narrower than the reading spacing (about 2.5 mm) can be missed",
                      out["resolution"]["caption"])

    def test_r3_2_stray_readings_are_no_narrow_spot(self):
        for share, passes in ((0.02, 3), (0.03, 3), (0.05, 3), (0.03, 5)):
            for seed in range(30):
                rng = random.Random(seed)
                stray = lambda p, d, s: rng.uniform(0.2, 0.7) if rng.random() < share else 0.0
                out = drag.analyze_axis("x", make(both(stray), noise=6., seed=seed, passes=passes))
                self.assertNotIn("narrow", kinds(out), (share, passes, seed))

    def test_r3_4_no_size_under_the_limit(self):
        fn = lambda p, d, s: (0.10 if d > 0 else 0.045) if abs(p - 150.) <= 20 else 0.
        out = drag.analyze_axis("x", make(both(fn), noise=0.5))
        f = out["findings"][0]
        self.assertGreaterEqual(f["rise"], out["threshold"])
        self.assertRegex(out["text"][0], r"about 10 % above the rest of the travel there while "
                                         r"moving toward \+X and about [45] % while moving toward -X")

    def test_r3_5_stored_fault_uses_its_own_kind(self):
        rec = make(both(flat))
        rec["fault"] = {"kind": "stall", "motor": "stepper_x", "at": 120., "low": True,
                        "during": "during the warm-up"}
        t = drag.analyze_axis("x", rec)["text"][0]
        self.assertIn("fell to near zero (under 15 % of its usual reading) at about X = 120 mm", t)
        rec["fault"] = {"kind": "stall", "motor": "stepper_x", "at": 12., "low": True,
                        "whole": True, "during": "in pass 1 of 3, there"}
        out = drag.analyze_axis("x", rec)
        self.assertIn("for the whole stroke", out["text"][0])
        self.assertNotIn("X = 12", out["text"][0])
        self.assertNotIn("X = 12", out["headline"])

    def test_r3_10_one_rounding_of_the_limit(self):
        for amp in (0.05, 0.07, 0.09, 0.11):
            wob = lambda p, d, s, amp=amp: amp * (s // 2 - 1) * math.sin(p / 17.0 + s // 2)
            out = drag.analyze_axis("x", make(both(wob), noise=0.))
            # (0.45.0, R2-8: the limit printed as used, one decimal under 10 %)
            self.assertEqual(out["limit_pct"], float(drag._fmt_lim(out["threshold"])))
            if out["verdict"] == "nothing_found":
                self.assertIn("above %s %%" % drag._fmt_lim(out["threshold"]), out["text"][0])
                self.assertIn("above %s %%" % drag._fmt_lim(out["threshold"]), out["headline"])

    def test_r3_12_ends_left_out_follow_the_speed(self):
        rec = make(both(flat), speed=300.)
        for m in rec["motors"].values():        # speeding up over the first and last 45 mm
            m["v"] = [150. if (p < 55. or p > 245.) else 300. for p in m["pos"]]
        r = drag.analyze_axis("x", rec)["resolution"]
        self.assertGreaterEqual(r["ends_mm"], 44.)
        self.assertIn("the first and last %.0f mm" % r["ends_mm"], r["caption"])
