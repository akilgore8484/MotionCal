"""0.45.0 (helper C): belt rating details, shown only.

B1 the evidence behind the shape term's alignment, B2 the single-peak change
between a belt's own runs (run ids, band, a less-sure flag), B3 the
directional similarity from the main comparison's runs on one shared grid.
Nothing here may change a score, verdict or `rated` (RATING_VERSION 2)."""
import json
import math
import unittest

import numpy as np

from motioncal import report_sections, runs
from motioncal.analysis import belts

F = np.arange(0., 250., 1.5625)


def curve(peaks, f=F, floor=1e-3, w=2.5):
    p = np.full(len(f), floor)
    for f0, h in peaks:
        x = (f - f0) / w
        p = p + h / (1. + x * x)
    return p


def terms(r):
    return {t["name"]: t for t in r["rating"]["terms"]}


# -- B1 ---------------------------------------------------------------------------
class AlignmentEvidence(unittest.TestCase):
    def test_counts_spread_and_flags(self):
        ev = belts._align_evidence([1.2], True)
        self.assertEqual((ev["align_pairs"], ev["align_reason"]), (1, "one_pair"))
        self.assertTrue(ev["align_low_confidence"] and ev["align_used"])
        self.assertEqual(ev["align_spread_hz"], 0.)
        ev = belts._align_evidence([0.9, 1.5, 1.2], True)
        self.assertEqual(ev["align_gaps_hz"], [0.9, 1.5])
        self.assertAlmostEqual(ev["align_spread_hz"], 0.6)
        self.assertFalse(ev["align_low_confidence"])
        self.assertIsNone(ev["align_reason"])
        ev = belts._align_evidence([-1.0, 2.0], False)
        self.assertEqual(ev["align_reason"], "conflicting")
        self.assertTrue(ev["align_low_confidence"])
        self.assertFalse(ev["align_used"])
        # within the reading's own uncertainty either way is not a conflict
        self.assertIsNone(belts._align_evidence([-0.3, 2.0], True)["align_reason"])
        ev = belts._align_evidence([], False)
        self.assertEqual((ev["align_pairs"], ev["align_gaps_hz"],
                          ev["align_low_confidence"], ev["align_used"]),
                         (0, None, False, False))

    def test_one_shifted_pair_is_flagged_in_fields_text_and_console(self):
        a = curve([(60., 1.)])
        b = curve([(62., 1.)])
        r = belts.compare(F, a, b, fmin=5., fmax=135.)
        t = terms(r)["similarity"]
        self.assertEqual(t["align_pairs"], 1)
        self.assertEqual(t["align_reason"], "one_pair")
        self.assertTrue(t["align_low_confidence"])
        self.assertTrue(t["align_used"])
        self.assertGreater(t["aligned"], t["raw"] + 1)
        self.assertAlmostEqual(t["shift_hz"], 2., delta=.3)
        self.assertIn("as one peak pair shows (%+.1f Hz); one pair only, so "
                      "the second figure is less sure" % t["align_gaps_hz"][0],
                      t["text"])
        self.assertAlmostEqual(t["align_gaps_hz"][0], 2., delta=.3)
        note = belts.alignment_note(r["rating"])
        self.assertIn("one pair only", note)
        self.assertIn("with the gap taken out", note)
        # console
        lines = runs.summary_lines({}, {"belts": {"chip": r}})
        self.assertTrue(any(l.startswith("Belts (chip), curve match with the "
                                         "gap taken out: ") for l in lines),
                        lines)
        # report: the term's text, inside the closed toggle
        html = report_sections._belt_rating_html(r)
        i = html.index("<details>")
        self.assertIn("one pair only", html[i:])
        self.assertNotIn("one pair only", html[:i])

    def test_pairs_moved_the_same_way(self):
        a = curve([(45., 1.), (90., .8)])
        b = curve([(46.5, 1.), (91.5, .8)])
        t = terms(belts.compare(F, a, b, fmin=5., fmax=135.))["similarity"]
        self.assertEqual(t["align_pairs"], 2)
        self.assertFalse(t["align_low_confidence"])
        self.assertTrue(t["align_used"])
        self.assertIn("as 2 peak pairs show (each +1.5 Hz)", t["text"])
        self.assertNotIn("less sure", t["text"])

    def test_pairs_moved_different_ways(self):
        a = curve([(45., 1.), (90., .9)])
        b = curve([(47., 1.), (88.5, .9)])
        t = terms(belts.compare(F, a, b, fmin=5., fmax=135.))["similarity"]
        self.assertEqual(t["align_pairs"], 2)
        self.assertEqual(t["align_reason"], "conflicting")
        self.assertTrue(t["align_low_confidence"])
        self.assertEqual(t["align_gaps_hz"][0] < 0 < t["align_gaps_hz"][1], True)
        if t["align_used"]:
            self.assertIn("disagree in direction", t["text"])

    def test_nothing_said_when_no_alignment_is_credited(self):
        a = curve([(60., 1.), (100., .5)])
        r = belts.compare(F, a, a.copy(), fmin=5., fmax=135.)
        t = terms(r)["similarity"]
        self.assertFalse(t["align_used"])
        self.assertNotIn("moved", t["text"])
        self.assertIsNone(belts.alignment_note(r["rating"]))
        self.assertFalse(any("curve match with the gap" in l for l in
                             runs.summary_lines({}, {"belts": {"c": r}})))

    def test_a_rating_stored_before_045_has_no_note(self):
        rt = {"terms": [{"name": "similarity", "raw": 80., "aligned": 90.,
                         "shift_hz": 2., "text": "x"}]}
        self.assertIsNone(belts.alignment_note(rt))
        self.assertIsNone(belts.peak_stability_note(rt))
        self.assertIsNone(belts.alignment_note({}))

    def test_stored_curves_get_the_fields_too(self):
        a = curve([(60., 1.)])
        b = curve([(62., 1.)])
        r = belts.compare(F, a, b, fmin=5., fmax=135.)
        r = json.loads(json.dumps(r, default=runs._json_default))
        want = r.pop("rating")
        got = belts.stored_rating(r)
        self.assertEqual(got["score"], want["score"])
        self.assertIn("align_pairs", {t["name"]: t for t in got["terms"]}
                      ["similarity"])


# -- B2 ---------------------------------------------------------------------------
class PeakStability(unittest.TestCase):
    def test_run_ids_band_and_flag(self):
        r1 = curve([(60., 1.0), (100., .30)])
        r2 = curve([(60., .85), (100., .45)])
        rep = belts.repeatability([(F, r1), (F, r2)], 5., 135., ids=[3, 5])
        pr = rep["peak_ratio"]
        self.assertEqual(pr["runs"], [5, 3])
        lo, hi = pr["band_hz"]
        self.assertAlmostEqual(lo, pr["hz"] - 5., delta=.15)   # 5 % of 100 Hz
        self.assertAlmostEqual(hi, pr["hz"] + 5., delta=.15)
        self.assertFalse(pr["unsure"])                  # 1.48x < 1.5x
        c = belts.combine([(F, r1), (F, r2)], [(F, r1), (F, r2)], fmin=5.,
                          fmax=135., ids_a=[3, 5], ids_b=[3, 5])
        self.assertTrue(c["rated"])
        t = terms(c)["repeatability"]
        self.assertEqual(t["peak_runs"], [5, 3])
        self.assertEqual(t["peak_band_hz"], [lo, hi])
        self.assertFalse(t["peak_unsure"])
        self.assertIn("run 5 the stronger, run 3 the weaker", t["text"])
        self.assertIn("%.0f-%.0f Hz" % (lo, hi), t["text"])
        self.assertTrue(t["text"].endswith("; shown, not scored"))
        self.assertNotIn("less sure", t["text"])
        note = belts.peak_stability_note(c["rating"])
        self.assertIn("run 5 the stronger", note)
        lines = runs.summary_lines({}, {"belts": {"chip": c}})
        self.assertTrue(any(l.startswith("Belts (chip), run against run at a "
                                         "single peak: ") for l in lines))

    def test_a_large_single_peak_change_is_flagged_and_scores_nothing(self):
        r1 = curve([(60., 1.0), (100., .25)])
        r2 = curve([(60., .85), (100., .45)])
        c = belts.combine([(F, r1), (F, r2)], [(F, r1), (F, r2)], fmin=5.,
                          fmax=135.)
        t = terms(c)["repeatability"]
        self.assertGreaterEqual(t["peak_ratio"], belts.PEAK_UNSURE_RATIO)
        self.assertTrue(t["peak_unsure"])
        self.assertEqual(t["effect"], 0.)
        self.assertTrue(t["shown_only"])
        self.assertIn("makes the level read there less sure", t["text"])
        self.assertIn("less sure", belts.peak_stability_note(c["rating"]))
        # within one belt only: the scored level term (between the belts)
        # carries none of it
        lev = terms(c)["level"]
        self.assertFalse([k for k in lev if k.startswith("peak_")])
        self.assertNotIn("between its runs", lev["text"])

    def test_stored_peak_ratio_without_the_new_fields(self):
        rat = {"terms": [{"name": "repeatability", "text": "; shown, not scored",
                          "value": None}]}
        st = {"r": .99, "level_ratio": 1.02,
              "peak_ratio": {"ratio": 1.6, "hz": 61.}}
        belts.set_repeatability(rat, st, {"r": .98, "level_ratio": 1.}, 2)
        t = rat["terms"][0]
        self.assertNotIn("peak_runs", t)
        self.assertNotIn("peak_band_hz", t)
        self.assertTrue(t["peak_unsure"])
        self.assertIn("1.60x between its runs (belt A at 61 Hz)", t["text"])
        self.assertIn("(belt A at 61 Hz)", belts.peak_stability_note(rat))


# -- B3 ---------------------------------------------------------------------------
def spec(f, along, rep):
    return (f, along, along, {"_repeat": rep})


class Directional(unittest.TestCase):
    def setUp(self):
        self.fa = np.arange(0., 250., 1.5625)
        self.fb = np.arange(0., 240., 1.5625 * 3066. / 3200.)   # another rate

    def test_no_common_run_is_null_with_a_reason(self):
        a = [spec(self.fa, curve([(60., 1.)], self.fa), 1)]
        b = [spec(self.fa, curve([(60., 1.)], self.fa), 2)]
        d = runs._directional(belts, {"repeat_ids": []}, a, b, 5., 135.)
        self.assertIsNone(d["similarity"])
        self.assertIn("no run of belt A has a partner", d["reason"])
        self.assertEqual(d["runs"], [])
        d = runs._directional(belts, {}, a, b, 5., 135.)
        self.assertIsNone(d["similarity"])
        self.assertIn("different settings", d["reason"])
        json.dumps(d, default=runs._json_default)

    def test_shared_grid_inside_both_ranges(self):
        pk = [(60., 1.), (100., .6)]
        a = [spec(self.fa, curve(pk, self.fa), 1)]
        b = [spec(self.fb, curve(pk, self.fb), 1)]
        d = runs._directional(belts, {"repeat_ids": [1]}, a, b, 5., 135.)
        self.assertGreater(d["similarity"], .999)
        # by index (as before 0.45.0) the same curves read far apart
        n = min(len(self.fa), len(self.fb))
        sel = (self.fa[:n] >= 5.) & (self.fa[:n] <= 135.)
        self.assertLess(belts.similarity(a[0][2][:n][sel], b[0][2][:n][sel]), .95)
        self.assertGreaterEqual(d["range_hz"][0], 5.)
        self.assertLessEqual(d["range_hz"][1], min(135., self.fb[-1]))
        self.assertEqual(len(d["freqs"]), len(d["psd_a"]))
        self.assertEqual(len(d["psd_b"]), len(d["psd_a"]))
        self.assertEqual((d["runs"], d["basis"], d["reason"]), ([1], "mean", None))

    def test_runs_of_the_main_comparison(self):
        f = self.fa
        a = [spec(f, curve([(60., 1.)], f), 1), spec(f, curve([(60., 1.)], f), 2),
             spec(f, curve([(80., 1.)], f), 4)]
        b = [spec(f, curve([(60., 1.)], f), 2), spec(f, curve([(60., 1.)], f), 1),
             spec(f, curve([(30., 1.)], f), 4)]
        # mean of the common runs, matched by number, not position
        d = runs._directional(belts, {"repeat_ids": [1, 2],
                                      "stability": {"stable": True}}, a, b,
                              5., 135.)
        self.assertEqual((d["runs"], d["basis"]), ([1, 2], "mean"))
        self.assertGreater(d["similarity"], .999)
        # runs that disagree: the first common pair, as the main comparison
        d = runs._directional(belts, {"repeat_ids": [4, 1],
                                      "stability": {"stable": False}}, a, b,
                              5., 135.)
        self.assertEqual((d["runs"], d["basis"]), ([4], "first_pair"))
        self.assertLess(d["similarity"], .2)

    def test_end_to_end_key_kept(self):
        import os, tempfile
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, runs.RAW))
        rate, n = 3200., 64000
        t = np.arange(n) / rate
        rng = np.random.default_rng(1)
        for axis in ("a", "b"):
            x = np.sin(2 * np.pi * 60 * t) + .01 * rng.standard_normal(n)
            xyz = np.stack([x, x if axis == "a" else -x,
                            .01 * rng.standard_normal(n)], 1)
            runs.save_npz(os.path.join(d, runs.RAW, "shaper_%s_chip.npz" % axis),
                          {"t": t, "xyz": xyz},
                          {"chip": "chip", "axis": axis, "fmin": 5., "fmax": 135.})
        r = runs.analyze_belts(d, {}, "/nonexistent")["chip"]
        self.assertTrue(r["directional"])
        self.assertEqual(r["directional"]["runs"], [1])
        self.assertGreater(r["directional"]["similarity"], .99)
        json.dumps(r, default=runs._json_default)

    def test_report_with_a_null_directional(self):
        a = curve([(60., 1.)])
        r = belts.compare(F, a, a.copy(), fmin=5., fmax=135.)
        r.pop("rating")         # a result shown by its stored score's lines
        r["directional"] = {"similarity": None, "reason": "x"}
        html = report_sections.sec_belts({"belts": {"chip": r}})
        self.assertNotIn("diagonal only", html)
        r["directional"] = {"similarity": 0.5}
        html = report_sections.sec_belts({"belts": {"chip": r}})
        self.assertIn("diagonal only: 50 %", html)


if __name__ == "__main__":
    unittest.main()
