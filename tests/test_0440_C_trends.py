"""0.44.0, finding 13, I.md 9 / J.md 8: trends follow the main belt pair in
its finer reading, keep belt modes apart, skip "Runs disagree", use the right
t limit, survive an odd results file, and forget a deleted run."""
import json
import os
import shutil
import tempfile
import unittest

from motioncal import trends


class Store(object):
    def __init__(self, root):
        self.root = root


def belt(main_gap, mode="pulse", verdict="Excellent", fine=True):
    small = {"a_hz": 31.0, "b_hz": 31.0, "diff_hz": 0.0, "a_psd": 10.,
             "b_psd": 10., "a_fine_hz": 31.0, "b_fine_hz": 31.0}
    main = {"a_hz": 60.0, "b_hz": 60.0 + round(main_gap / 1.5625) * 1.5625,
            "diff_hz": round(main_gap / 1.5625) * 1.5625, "a_psd": 100.,
            "b_psd": 100.}
    if fine:
        main.update(a_fine_hz=60.0, b_fine_hz=60.0 + main_gap)
    return {"similarity": 0.95, "verdict": verdict, "pairs": [small, main],
            "sweep": {"mode": mode}, "rating": {"score": 90. - main_gap}}


class Trends(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="mc0440c-tr-")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def run_(self, i, results, meta=None):
        d = os.path.join(self.root, "20261225-%06d" % i)
        os.makedirs(d)
        with open(os.path.join(d, "meta.json"), "w") as f:
            json.dump(meta if meta is not None else {"created": 1000. + i}, f)
        with open(os.path.join(d, "results.json"), "w") as f:
            json.dump(results, f)
        return d

    def series(self):
        return {(s["series"], s.get("mode")): s
                for s in trends.TrendCache().get(Store(self.root))["series"]}

    def test_belt_series_follows_the_main_pair_in_the_finer_reading(self):
        for i, g in enumerate((0., 1., 2., 3., 4.)):
            self.run_(i, {"belts": {"adxl345": belt(g)}})
        s = self.series()[("belt_pair_diff", "pulse")]
        self.assertEqual([p["value"] for p in s["points"]], [0., 1., 2., 3., 4.])
        self.assertTrue(s["change"]["significant"])
        self.assertIn(("belt_rating", "pulse"), self.series())

    def test_modes_apart_and_runs_disagree_skipped(self):
        for i in range(6):
            self.run_(i, {"belts": {"adxl345": belt(0.5 if i % 2 else 3.0,
                                                    "sweep" if i % 2 else "pulse")}})
        self.run_(9, {"belts": {"adxl345": belt(9., verdict="Runs disagree")}})
        s = self.series()
        self.assertEqual([p["value"] for p in s[("belt_pair_diff", "pulse")]["points"]],
                         [3.0] * 3)
        self.assertEqual([p["value"] for p in s[("belt_pair_diff", "sweep")]["points"]],
                         [0.5] * 3)

    def test_t_limit_by_number_of_runs(self):
        pts = lambda v: [{"value": x} for x in v]
        self.assertFalse(trends.change(pts([58.6, 58.6, 60.2, 60.2]))["significant"])
        c = trends.change(pts([60., 59., 58., 57.]))
        self.assertTrue(c["significant"])
        json.dumps(c)
        self.assertFalse(trends.change(pts([60., 60., 60., 60.]))["significant"])
        self.assertAlmostEqual(trends.t_limit(4), 4.303)
        self.assertAlmostEqual(trends.t_limit(40), 2.2)

    def test_an_odd_results_file_keeps_the_others(self):
        for i in range(4):
            self.run_(i, {"belts": {"adxl345": belt(1.)}})
        self.run_(10, None)
        self.run_(11, [1, 2])
        self.run_(12, {"shaper": {"tests": None}, "belts": {"x": {"pairs": [None]}}})
        self.run_(13, {"shaper": "text"})
        self.run_(14, {}, meta=[])
        s = self.series()
        self.assertEqual(len(s[("belt_pair_diff", "pulse")]["points"]), 4)

    def test_a_deleted_run_disappears(self):
        cache = trends.TrendCache()
        ds = [self.run_(i, {"belts": {"adxl345": belt(1.)}}) for i in range(4)]
        n = lambda: len([p for s in cache.get(Store(self.root))["series"]
                         if s["series"] == "belt_pair_diff" for p in s["points"]])
        self.assertEqual(n(), 4)
        shutil.rmtree(ds[0])
        self.assertEqual(n(), 3)


if __name__ == "__main__":
    unittest.main()


class BeltChangeTip(unittest.TestCase):
    """I.md 3: two peaks of similar height that swap rank are no change."""
    def b(self, h_low, h_high):
        return {"adxl345": {"verdict": "Excellent", "sweep": {"mode": "pulse"},
                            "pairs": [
            {"a_hz": 59.4, "b_hz": 59.4, "a_psd": h_low, "b_psd": h_low},
            {"a_hz": 104.7, "b_hz": 104.7, "a_psd": h_high, "b_psd": h_high}]}}

    def test_swapped_rank_gives_no_tip(self):
        from motioncal import tips
        self.assertEqual(tips.belt_changes(self.b(1.0, 0.95), self.b(1.0, 1.05),
                                           "20261220-010101"), [])
        self.assertEqual(tips.belt_changes(self.b(1.0, 1.05), self.b(1.0, 0.95),
                                           "20261220-010101"), [])
