"""0.44.1, helper C: tips, hints and the trend chart follow the belt rating
(no tension advice against the rating's verdict; one main-pair rule for
the trend and the tips; a change of resonance flagged, not connected)."""
import json
import os
import shutil
import tempfile
import unittest

from motioncal import runs, tips, trends
from motioncal.analysis import belts, hints

import test_0440_T_belt_props as T

F, curve = T.F, T.curve


def result(ma, mb):
    r = belts.compare(F, curve(ma), curve(mb), fmin=5., fmax=135.)
    return json.loads(json.dumps(runs.clean(r), default=runs._json_default))


# the old peak finder pairs 132 / 125 Hz (7.4 Hz apart); the rating reads 99
SMALL_GAP = ([(62.0, 1.0), (132.21, .30)], [(62.94, 1.0), (124.84, .25)])
TENSION = ([(60., 1.), (100., .4)], [(66., 1.), (100., .4)])


class TipsFollowTheRating(unittest.TestCase):
    def test_no_tension_advice_beside_an_excellent_rating(self):
        r = result(*SMALL_GAP)
        self.assertIn(r["rating"]["verdict"], ("Excellent", "Good"))
        self.assertTrue(any(abs(p["diff_hz"]) > 3 for p in r["pairs"]))
        st = tips.belt_state({"adxl345": r})
        self.assertEqual(st["state"], "match")
        self.assertNotIn("even them out", tips._belt_words(st, "this run"))

    def test_a_tension_rating_says_differ_with_the_lower_belt(self):
        r = result(*TENSION)
        self.assertEqual(r["rating"]["verdict"], "Check tension")
        st = tips.belt_state({"adxl345": r})
        self.assertEqual((st["state"], st["lower"]), ("differ", "A"))
        self.assertAlmostEqual(st["apart"], 6., delta=.3)
        self.assertIn("belt A is the lower one", tips._belt_words(st, "this run"))

    def test_sensors_that_disagree_say_nothing(self):
        st = tips.belt_state({"a": result(*SMALL_GAP), "b": result(*TENSION)})
        self.assertEqual(st["state"], "unclear")
        self.assertEqual(tips._belt_words(st, "this run"), "")

    def test_check_the_belts_is_not_tension(self):
        r = result([(60., 1.)], [(60., 1.), (95., 1.)])     # a lone peak
        self.assertEqual(r["rating"]["verdict"], "Check the belts")
        self.assertEqual(tips.belt_state({"x": r})["state"], "unclear")

    def test_a_result_without_a_rating_is_read_as_before(self):
        old = {"verdict": "Acceptable", "unpaired_a": [], "unpaired_b": [],
               "pairs": [{"a_hz": 62., "b_hz": 70., "a_psd": 1.}]}
        self.assertEqual(tips.belt_state({"x": old})["state"], "differ")

    def test_belt_changes_use_the_shared_main_pair(self):
        now = result([(55., 1.), (100., .5)], [(55.5, 1.), (100.5, .5)])
        was = result([(60., 1.), (105., .5)], [(60.5, 1.), (105.5, .5)])
        out = tips.belt_changes({"x": now}, {"x": was}, "20261218-072517")
        self.assertEqual(len(out), 1)
        self.assertIn("lower than on 2026-12-18", out[0]["text"])
        self.assertIn("belt A 55.0 Hz, was 60.0", out[0]["text"])
        # two peaks that swapped rank are not a moved peak
        swap = result([(60., .7), (105., 1.)], [(60.5, .7), (105.5, 1.)])
        self.assertEqual(tips.belt_changes({"x": swap}, {"x": was}, "x"), [])


class HintsFollowTheRating(unittest.TestCase):
    def test_no_frequency_first_hint_beside_a_rating(self):
        r = result(*SMALL_GAP)
        r["pairs"][-1]["height_diff_pct"] = 40.     # what used to trigger it
        self.assertFalse(any(h.startswith(hints.FREQ_FIRST)
                             for h in hints.belt_peaks(r)))
        r.pop("rating")
        self.assertTrue(any(h.startswith(hints.FREQ_FIRST)
                            for h in hints.belt_peaks(r)))

    def test_a_lone_peak_hint_only_where_the_rating_has_one(self):
        # the old finder sees 133 Hz on belt A only; the rating pairs it
        r = result([(62.0, 1.0), (132.21, .17)], [(62.94, 1.0), (124.84, .11)])
        self.assertEqual(r["rating"]["lone"], [])
        self.assertTrue(r["unpaired_a"] or r["unpaired_b"])
        self.assertEqual(hints.belt_peaks(r), [])
        r2 = result([(60., 1.)], [(60., 1.), (125., .8)])
        self.assertTrue(r2["rating"]["lone"])
        self.assertTrue(any("on one belt only" in h for h in hints.belt_peaks(r2)))

    def test_stored_hints_are_filtered_for_showing(self):
        r = result([(62.0, 1.0), (132.21, .17)], [(62.94, 1.0), (124.84, .11)])
        old = [hints.FREQ_FIRST + ": the frequencies show tension, while x",
               "A peak at 133 Hz on one belt only. In this range that is x",
               "The signal is weak"]
        r["hints"] = list(old)
        self.assertEqual(hints.belt_hints_shown(r), ["The signal is weak"])
        r["rating"]["lone"] = [{"belt": "A", "hz": 132.2, "rel": .2}]
        self.assertEqual(hints.belt_hints_shown(r), old[1:])
        r["rating"] = {"score": None, "verdict": "Runs disagree"}
        self.assertEqual(hints.belt_hints_shown(r), old)


class Store(object):
    def __init__(self, root):
        self.root = root


class TrendPair(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="mc0441c-tr-")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def run_(self, i, b):
        d = os.path.join(self.root, "20261225-%06d" % i)
        os.makedirs(d)
        with open(os.path.join(d, "meta.json"), "w") as f:
            json.dump({"created": 1000. + i}, f)
        with open(os.path.join(d, "results.json"), "w") as f:
            json.dump({"belts": {"adxl345": b}}, f)

    def test_main_pair_from_the_rating_both_belts(self):
        # belt A's tallest is at 100 Hz, but at 100 Hz belt B is small: the
        # pair standing tallest on both belts is 55 Hz
        r = result([(55., .8), (100., 1.)], [(55., 1.), (102.5, .45)])
        p = belts.main_pair(r)
        self.assertEqual(p["source"], "rating")
        self.assertAlmostEqual(p["hz"], 55., delta=.5)
        self.assertEqual(trends.belt_main_pair(r), p)      # one rule
        self.assertAlmostEqual(trends.belt_gap(p), 0., delta=.1)
        r.pop("rating")
        q = belts.main_pair(r)
        self.assertEqual(q["source"], "pairs")
        self.assertAlmostEqual(q["hz"], 55., delta=1.)

    def test_a_swapped_main_pair_is_flagged_and_the_trend_restarts(self):
        tall = [(55., 1.), (100., .8)]
        swap = [(55., .8), (100., 1.)]
        k = 0
        for a, gap in ((tall, 0.), (tall, .4), (tall, .8)):
            self.run_(k, result(a, [(55. + gap, 1.), (100., .8)]))
            k += 1
        for gap in (2.5, 2.5, 2.5, 2.5):
            self.run_(k, result(swap, [(55., .8), (100. + gap, 1.)]))
            k += 1
        s = [x for x in trends.TrendCache().get(Store(self.root))["series"]
             if x["series"] == "belt_pair_diff"][0]
        flags = [bool(p.get("pair_changed")) for p in s["points"]]
        self.assertEqual(flags, [False, False, False, True, False, False, False])
        self.assertEqual(s["segment_from"], 3)
        self.assertEqual(s["change"]["runs"], 4)       # from the change on
        self.assertAlmostEqual(s["points"][3]["pair_hz"], 101.2, delta=.6)

    def test_a_tension_change_is_not_a_new_resonance(self):
        prev = {"pair_hz": 60., "pair_others": [60., 100.]}
        self.assertFalse(trends.pair_changed(prev, {"pair_hz": 66.}))
        self.assertTrue(trends.pair_changed(prev, {"pair_hz": 99.}))
        one = {"pair_hz": 60., "pair_others": [60.]}
        self.assertFalse(trends.pair_changed(one, {"pair_hz": 64.}))
        self.assertFalse(trends.pair_changed(one, {"pair_hz": 70.}))
        self.assertTrue(trends.pair_changed(one, {"pair_hz": 80.}))
        # R3-8: a retension moves every peak by the same ratio, 12 %
        two = {"pair_hz": 60., "pair_others": [60., 70.]}
        self.assertFalse(trends.pair_changed(
            two, {"pair_hz": 67.2, "pair_others": [67.2, 78.4]}))
        self.assertFalse(trends.pair_changed(
            {"pair_hz": 70., "pair_others": [60., 70.]},
            {"pair_hz": 78.4, "pair_others": [67.2, 78.4]}))
        # a new small pair appeared, the rest moved together: still the same
        self.assertFalse(trends.pair_changed(
            two, {"pair_hz": 67.2, "pair_others": [40., 67.2, 78.4]}))
        # different counts, nothing moved together, main swapped: changed
        self.assertTrue(trends.pair_changed(
            {"pair_hz": 60., "pair_others": [60., 100.]},
            {"pair_hz": 100., "pair_others": [45., 61., 100.]}))
        self.assertFalse(trends.pair_changed({}, {"pair_hz": 70.}))

    def test_a_rating_from_stored_curves_is_marked(self):
        r = belts.combine([(F, curve([(60., 1.)], noise=.01, seed=s))
                           for s in (1, 2)],
                          [(F, curve([(61., 1.)], noise=.01, seed=s))
                           for s in (3, 4)], fmin=5., fmax=135.)
        r = json.loads(json.dumps(runs.clean(r), default=runs._json_default))
        fresh = dict(r)
        r.pop("rating")
        self.run_(0, r)
        self.run_(1, fresh)
        s = [x for x in trends.TrendCache().get(Store(self.root))["series"]
             if x["series"] == "belt_rating"][0]
        self.assertEqual([bool(p.get("from_stored")) for p in s["points"]],
                         [True, False])


if __name__ == "__main__":
    unittest.main()
