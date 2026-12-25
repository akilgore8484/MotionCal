"""0.44.1, helper C: the belt rating's words and shown points (no rating
number changes). The sentence at 100, the sum line that adds up, the gap
term that says why a measured gap cost little, the three gap fields and a
pair named the same way every time."""
import re
import unittest

import numpy as np

from motioncal.analysis import belts

import test_0440_T_belt_props as T

F, curve = T.F, T.curve


def cmp_(ma, mb, fmax=135.):
    return belts.compare(F, curve(ma), curve(mb), fmin=5., fmax=fmax)


def rat(ma, mb, fmax=135.):
    return cmp_(ma, mb, fmax)["rating"]


def term(r, name):
    return {t["name"]: t for t in r["terms"]}[name]


SUM = re.compile(r"^100((?: - \d+\.\d \([^)]*\))*) = (-?\d+(?:\.\d)?)"
                 r"(?:, rounded to (\d+)|, which counts as (\d+))?$")


def check_sum(tc, r):
    """The sum line: its terms are the table's points, they add up to the
    total shown, and that total rounds (half up) to the score."""
    m = SUM.match(r["sum"])
    tc.assertIsNotNone(m, r["sum"])
    shown = [float(x) for x in re.findall(r" - (\d+\.\d) ", m.group(1))]
    table = [-t["effect"] for t in r["terms"]
             if not t["shown_only"] and t["effect"]]
    tc.assertEqual(shown, table, r["sum"])
    total = float(m.group(2))
    tc.assertAlmostEqual(100. - sum(shown), total, places=6, msg=r["sum"])
    if total < 0:
        tc.assertEqual(r["score"], 0, r["sum"])
        tc.assertEqual(int(m.group(4)), 0)
        return
    tc.assertEqual(int(np.floor(total + 0.5 + 1e-9)), r["score"], r["sum"])
    if m.group(3) is not None:
        tc.assertEqual(int(m.group(3)), r["score"])
    else:
        tc.assertEqual(total, float(r["score"]), r["sum"])


class SentenceAt100(unittest.TestCase):
    def test_a_cause_that_costs_nothing_is_not_named_at_100(self):
        # B responds 1.26x as strongly: 0.2 point, still 100
        r = rat([(62., 1.), (95., .4)], [(62., 1.26), (95., .4)])
        self.assertEqual(r["score"], 100)
        self.assertEqual(r["main"], "level")       # the cause stays recorded
        self.assertIsNone(r["lead"])
        self.assertTrue(r["text"].startswith("The two belts match"), r["text"])
        self.assertNotIn("1.26x", r["text"])
        self.assertNotIn("It is small", r["text"])
        self.assertEqual(r["sum"], "100 - 0.2 (level 1.26x) = 99.8, rounded to 100")

    def test_a_point_lost_names_its_cause(self):
        r = rat([(62., 1.), (95., .4)], [(62., 1.30), (95., .4)])
        self.assertEqual(r["score"], 99)
        self.assertEqual(r["lead"], "level")
        self.assertTrue(r["text"].startswith("One belt's path responds"))

    def test_all_exactly_zero_keeps_the_old_sentence(self):
        r = rat([(62., 1.), (95., .4)], [(62., 1.), (95., .4)])
        self.assertEqual((r["score"], r["main"], r["lead"]), (100, None, None))
        self.assertEqual(r["sum"], "100 = 100")
        self.assertIn("the paired peaks line up in frequency and level", r["text"])

    def test_small_causes_alone_never_lead(self):
        """No sentence leads with a term that shows under half a point, and
        at 100 none leads at all."""
        seen = set()
        for k in np.arange(1.0, 1.6, 0.02):
            for gap in (0., .6, .8, 1.0, 1.2, 1.5, 2.):
                r = rat([(62., 1.), (100., .4)],
                        [(62. + gap, float(k)), (100., .4)])
                pts = {t["name"]: t["points_exact"] for t in r["terms"]
                       if not t["shown_only"]}
                if r["score"] >= 100 or max(pts.values()) < 0.5:
                    self.assertIsNone(r["lead"], r["sum"])
                    self.assertTrue(r["text"].startswith("The two belts match"),
                                    (r["sum"], r["text"]))
                    seen.add("match")
                else:
                    self.assertGreaterEqual(pts[r["lead"]], 0.5, r["sum"])
                    seen.add("cause")
                check_sum(self, r)
        self.assertEqual(seen, {"match", "cause"})

    def test_the_match_sentence_below_100_says_what_it_cost(self):
        r = {"score": 99, "main": "level", "verdict": "Excellent",
             "terms": [{"name": n, "effect": -0.4, "shown_only": False,
                        "text": ""} for n in ("similarity", "frequency_gap",
                                              "level", "unpaired")]}
        r["lead"] = belts._lead(r)
        self.assertIsNone(r["lead"])
        self.assertIn("cost 1 point in all, none of them more than half a "
                      "point", belts._rating_text(r))


class LoneTermWords(unittest.TestCase):
    """R3-6: the lone-peak term never says every peak has a partner while
    it shows points; it names the peak the points come from."""
    def test_points_without_a_listed_lone_peak_are_explained(self):
        ma = [(130.46675396974, 0.11675480428567121, 2.5285907745093237),
              (96.84133258807722, 0.4496414227259301, 3.172275064709483),
              (126.81655055273679, 0.1264447768431514, 4.529423062986652)]
        mb = [(134.4946244138544, 0.14824048346925434, 2.5285907745093237),
              (95.13188905932077, 0.43306963043472096, 3.172275064709483),
              (127.89385337430153, 0.17009268551437823, 4.529423062986652)]
        r = rat(ma, mb)
        t = term(r, "unpaired")
        self.assertLess(t["effect"], 0.)
        self.assertEqual(r["lone"], [])
        self.assertNotIn("every peak has a partner", t["text"])
        self.assertIn("the peak at 128 Hz on belt B", t["text"])
        self.assertEqual(t["value"], 45.)

    def test_never_contradicts_its_points(self):
        rng = np.random.default_rng(7)
        for _ in range(250):
            k = int(rng.integers(1, 4))
            ma = [(rng.uniform(20, 134), rng.uniform(.1, 1.), rng.uniform(1.5, 5))
                  for _ in range(k)]
            mb = [(f + rng.normal(0, 2.5), h * rng.uniform(.5, 1.8), w)
                  for f, h, w in ma]
            if rng.random() < .3:
                mb.append((rng.uniform(20, 134), rng.uniform(.1, 1.)))
            r = rat(ma, mb)
            if r["score"] is None:
                continue
            t = term(r, "unpaired")
            if t["effect"]:
                self.assertNotIn("every peak has a partner", t["text"], r["sum"])


class SumAddsUp(unittest.TestCase):
    def test_shown_points_round_to_a_total_that_gives_the_score(self):
        # four terms each rounded up (0.351 -> 0.4): 98.4 would read 98,
        # the score is 99; one term shows 0.3
        shown, total = belts._shown_tenths((.351, .351, .351, .351), 99)
        self.assertEqual(sum(shown), 15)
        self.assertEqual(total, 985)
        self.assertTrue(all(k in (3, 4) for k in shown), shown)
        # rounded down: 0.249 x 4 = 0.996 -> 99.0 (score 99), plain 0.2 x 4
        # would give 99.2, which is fine as it is
        shown, total = belts._shown_tenths((.249, .249, .249, .249), 99)
        self.assertEqual((shown, total), ([2, 2, 2, 2], 992))
        # plain rounding that already fits stands
        self.assertEqual(belts._shown_tenths((.94, .46, 2.45, 0.), 96)[0],
                         [9, 5, 25, 0])
        # nothing to take
        self.assertEqual(belts._shown_tenths((0., 0., 0., 0.), 100),
                         ([0, 0, 0, 0], 1000))

    def test_below_zero_is_said(self):
        terms = [dict(belts._term(n, n, v, "", p, ""))
                 for n, v, p in (("similarity", 40., 50.),
                                 ("frequency_gap", 9., 85.),
                                 ("level", 1., 0.), ("unpaired", 0., 0.))]
        self.assertEqual(belts._rating_sum(0, terms),
                         "100 - 50.0 (curves 40 % alike) - 85.0 (9.0 Hz gap) "
                         "= -35.0, which counts as 0")

    def test_many_cases(self):
        rng = np.random.default_rng(4401)
        n = 0
        for _ in range(160):
            ga, gb = rng.uniform(0., 4., 2)
            lv = rng.uniform(1., 2.2)
            h2 = rng.uniform(.1, .9)
            ma = [(55., 1.), (90., h2), (120., rng.uniform(.05, .6))]
            mb = [(55. + ga, lv), (90. + gb, h2 * rng.uniform(.6, 1.6))]
            r = rat(ma, mb)
            if r["score"] is None:
                continue
            check_sum(self, r)
            n += 1
        self.assertGreater(n, 100)


class GapWords(unittest.TestCase):
    # the brief's own figures: main pair 62.0 / 62.94 Hz, a small pair at
    # 132.21 Hz (17 %) and 124.84 Hz (11 %), sweep end 135 Hz
    def test_a_gap_that_costs_nothing_for_its_weights_says_why(self):
        r = rat([(62.0, 1.0), (132.21, .17)], [(62.94, 1.0), (124.84, .11)])
        t = term(r, "frequency_gap")
        self.assertEqual(r["score"], 100)
        self.assertAlmostEqual(t["value"], 0.85, delta=.05)    # the main pair
        self.assertAlmostEqual(t["largest_hz"], 0.85, delta=.05)
        self.assertAlmostEqual(t["largest_measured_hz"], 7.39, delta=.05)
        self.assertIsNone(t["costliest_hz"])
        self.assertEqual(t["effect"], 0.)
        self.assertIn("the largest gap measured is 7.4 Hz", t["text"])
        self.assertIn("which costs nothing", t["text"])
        self.assertIn("too small to read a gap from", t["text"])
        self.assertNotRegex(t["text"], r"7\.4 Hz apart \(a gap this small")

    def test_a_gap_that_costs_little_says_why(self):
        r = rat([(62.0, 1.0), (132.21, .30)], [(62.94, 1.0), (124.84, .25)])
        t = term(r, "frequency_gap")
        self.assertAlmostEqual(t["costliest_hz"], 7.39, delta=.05)
        self.assertEqual(t["value"], t["costliest_hz"])
        self.assertLess(t["effect"], 0.)
        self.assertIn("it costs less:", t["text"])
        self.assertIn("near the sweep's end", t["text"])
        self.assertIn("smaller of its two peaks is 25 %", t["text"])

    def test_a_small_gap_still_reads_as_small(self):
        r = rat([(60., 1.)], [(60.3, 1.)])
        t = term(r, "frequency_gap")
        self.assertIn("(a gap this small costs nothing)", t["text"])
        self.assertIsNone(t["costliest_hz"])

    def test_a_tension_gap_is_unchanged(self):
        r = rat([(60., 1.), (100., .4)], [(66., 1.), (100., .4)])
        t = term(r, "frequency_gap")
        self.assertEqual(r["verdict"], "Check tension")
        self.assertAlmostEqual(t["costliest_hz"], 6., delta=.3)
        self.assertIn("tension", r["text"])

    def test_equal_gaps_name_the_lower_pair(self):
        for _ in range(3):
            r = rat([(50., 1.), (100., 1.)], [(50., 1.), (100., 1.)])
            t = term(r, "frequency_gap")
            self.assertTrue(t["text"].startswith("peak pair 1 is"), t["text"])


if __name__ == "__main__":
    unittest.main()
