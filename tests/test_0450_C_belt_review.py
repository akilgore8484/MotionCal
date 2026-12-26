"""0.45.0 (helper C), the review's wording items F1-F8 (review045/notes/RC.md):
the alignment evidence stays out of the card's sentence, small moves are not
named, the flags follow what is shown, and a flat run's diagonal match is
that run's. Words and fields only: no score, verdict or `rated` moves."""
import unittest

import numpy as np

from motioncal import runs
from motioncal.analysis import belts
from test_0450_C_belt_details import F, curve, spec, terms


class CardSentence(unittest.TestCase):
    def test_F1_evidence_only_in_the_term_not_on_the_card(self):
        a = curve([(112.63, .36), (94.61, .40)])
        b = curve([(110.63, .32), (96.78, .58)])
        r = belts.compare(F, a, b, fmin=5., fmax=135.)
        rt = r["rating"]
        self.assertEqual(rt["lead"], "similarity")
        t = terms(r)["similarity"]
        self.assertTrue(t["align_used"])
        self.assertIn("the curves were moved", t["text"])
        self.assertNotIn("moved", rt["text"])
        self.assertNotIn("less sure", rt["text"])
        self.assertNotIn("peak pair", rt["text"])
        # the card's sentence is as it was: one level of brackets
        self.assertIn("which is scored on its own)).", rt["text"])


class SmallMoves(unittest.TestCase):
    def test_F2_a_move_that_reads_0_0_Hz_is_not_named(self):
        ev = belts._align_evidence([-0.04], True)
        self.assertEqual(belts._align_words(-0.04, ev), "")
        self.assertEqual(belts._align_words(0.049, ev), "")
        self.assertIn("moved 0.1 Hz", belts._align_words(0.05, ev))
        rt = {"terms": [dict(ev, name="similarity", raw=80., aligned=82.,
                             shift_hz=-0.04)]}
        self.assertIsNone(belts.alignment_note(rt))

    def test_corrupt_term_does_not_break_the_console(self):
        rt = {"score": 90, "verdict": "Excellent", "text": "x",
              "terms": [{"name": "similarity", "align_used": True,
                         "align_pairs": 2, "align_gaps_hz": None,
                         "raw": 80., "aligned": 90., "shift_hz": 1.}]}
        self.assertIsNone(belts.alignment_note(rt))
        runs.summary_lines({}, {"belts": {"c": {"rating": rt}}})


class ShiftOffTheCountedPairs(unittest.TestCase):
    def test_F3_flagged_when_the_median_leans_on_pairs_of_no_weight(self):
        ev = belts._align_evidence([1.0, 1.2], True, [1., 1.], 2.0)
        self.assertEqual(ev["align_reason"], "small_pairs")
        self.assertTrue(ev["align_low_confidence"])
        self.assertIn("leans on smaller peak pairs, so the second figure is "
                      "less sure", belts._align_words(2.0, ev))
        ev = belts._align_evidence([1.0, 1.2], True, [1., 1.], 1.3)
        self.assertIsNone(ev["align_reason"])
        # one pair and pairs both ways keep their own reason
        self.assertEqual(belts._align_evidence([1.], True, [1.], 3.)
                         ["align_reason"], "one_pair")
        self.assertEqual(belts._align_evidence([-1., 2.], True, [1., 1.], 3.)
                         ["align_reason"], "conflicting")

    def test_F3_in_the_rating_the_flag_matches_the_counted_pairs(self):
        rng = np.random.default_rng(3)
        for _ in range(300):
            k = int(rng.integers(2, 5))
            ma = [(float(rng.uniform(25, 120)), float(rng.uniform(.05, 1)))
                  for _ in range(k)]
            mb = [(f + float(rng.normal(0, 1.5)), h * float(rng.uniform(.5, 1.5)))
                  for f, h in ma]
            t = terms(belts.compare(F, curve(ma), curve(mb), fmin=5.,
                                    fmax=135.))["similarity"]
            if t["align_reason"] is None and t["align_pairs"] > 1:
                lo, hi = t["align_gaps_hz"]
                self.assertLessEqual(lo - .51, t["shift_hz"])
                self.assertLessEqual(t["shift_hz"], hi + .51)


class PeakWords(unittest.TestCase):
    def rat(self, peak):
        rat = {"terms": [{"name": "repeatability", "text": "; shown, not scored",
                          "value": None}]}
        belts.set_repeatability(rat, {"r": .99, "level_ratio": 1.,
                                      "peak_ratio": peak},
                                {"r": .99, "level_ratio": 1.}, 2)
        return rat

    def test_F4_flag_from_the_ratio_as_shown(self):
        self.assertTrue(belts.peak_unsure(1.4951))
        self.assertFalse(belts.peak_unsure(1.4949))
        rat = self.rat({"ratio": 1.4951, "hz": 80., "runs": [2, 1]})
        t = rat["terms"][0]
        self.assertIn("1.50x", t["text"])
        self.assertTrue(t["peak_unsure"])
        self.assertIn("less sure", t["text"])

    def test_F5_runs_that_read_alike_name_no_stronger_run(self):
        r1 = curve([(60., 1.), (100., .4)])
        c = belts.combine([(F, r1), (F, r1.copy())], [(F, r1), (F, r1.copy())],
                          fmin=5., fmax=135.)
        t = terms(c)["repeatability"]
        self.assertNotIn("the stronger", t["text"])
        self.assertNotIn("peak_runs", t)
        self.assertIsNone(belts.peak_stability_note(c["rating"]))
        self.assertFalse(any("single peak" in l for l in
                             runs.summary_lines({}, {"belts": {"c": c}})))
        rat = self.rat({"ratio": 1.2, "hz": 80., "runs": [1, 1]})
        self.assertNotIn("run 1 the stronger", rat["terms"][0]["text"])

    def test_F7_stored_0441_rating_says_less_sure(self):
        rt = {"terms": [{"name": "repeatability", "peak_ratio": 1.6,
                         "peak_hz": 61., "peak_belt": "B", "text": "x"}]}
        self.assertIn("less sure", belts.peak_stability_note(rt))
        rt["terms"][0]["peak_ratio"] = 1.3
        self.assertNotIn("less sure", belts.peak_stability_note(rt))


class FlatRun(unittest.TestCase):
    def test_F8_directional_from_the_flat_run(self):
        m = curve([(60., 1.)])
        c = belts.combine([(F, m), (F, np.zeros(len(F)))], [(F, m), (F, m)],
                          fmin=5., fmax=135., ids_a=[3, 5], ids_b=[3, 5])
        self.assertEqual(c["flat_run"], 5)
        self.assertFalse(c["rated"])
        a = [spec(F, m, 3), spec(F, np.zeros(len(F)), 5)]
        b = [spec(F, m, 3), spec(F, m, 5)]
        d = runs._directional(belts, c, a, b, 5., 135.)
        self.assertEqual((d["runs"], d["basis"]), ([5], "flat_run"))
        self.assertEqual(d["similarity"], 0.)


if __name__ == "__main__":
    unittest.main()
