"""0.45.0 helper B: Alan's own drag map runs of 25 Dec 2026 (MotionCal
0.44.1), re-analysed (tests/data/real_0441):

20261225-161112  Mercury One.1 (limited_corexy, TMC5160 SpreadCycle), XY, 100 mm/s, 25 % cut
20261225-161758  the same, 50 % cut
20261225-161656  the same, X at 200 mm/s, 50 % cut: stopped in its first warm-up stroke
20261225-162849  SecKit (CoreXY, TMC2240 SpreadCycle), XY, 100 mm/s, 50 % cut; Alan pushed
                 hard on the carriage near Y 125 in every pass of Y

0.44.1 called all of them "even" (fixed 8 % floor, pass averaging).

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from motioncal.mech import drag                           # noqa: E402

DATA = os.path.join(os.path.dirname(__file__), "data", "real_0441")
MERC25, MERC50, MERC200, SECKIT = ("20261225-161112", "20261225-161758",
                                   "20261225-161656", "20261225-162849")
_cache = {}


def run(name):
    if name not in _cache:
        d = os.path.join(DATA, name)
        with open(os.path.join(d, "meta.json")) as fh:
            meta = json.load(fh)
        _cache[name] = drag.analyze(d, meta)
    return _cache[name]


def stored(name):
    with open(os.path.join(DATA, name, "results.json")) as fh:
        return json.load(fh)["experimental"]["drag"]


def spots(a):
    return [f for f in a["findings"] if f["kind"] in ("tight", "narrow", "one_way")]


class SecKitPush(unittest.TestCase):
    def test_the_push_near_y_100_130_is_found_and_small(self):
        a = run(SECKIT)["axes"]["y"]
        self.assertEqual(stored(SECKIT)["axes"]["y"]["verdict"], "even")   # 0.44.1
        self.assertEqual(a["verdict"], "tight_spot", a["text"])
        f = spots(a)[0]
        self.assertEqual((f["kind"], f["size"], f["confirmed"]), ("tight", "small", True))
        self.assertTrue(100. <= f["at"] <= 130., f)
        self.assertLessEqual(f["from"], 115.)
        self.assertGreaterEqual(f["to"], 120.)
        self.assertTrue(3.0 <= f["rise"] < 8.0, f)
        self.assertGreaterEqual(f["strokes"][0], 5)
        self.assertEqual(f["strokes"][1], 6)
        self.assertEqual(len(spots(a)), 1)
        self.assertIn("a small tight spot at about Y = ", a["headline"])
        self.assertLess(a["threshold"], 8.0)
        self.assertIn("Seen in", a["text"][0])

    def test_seckit_x_has_no_finding(self):
        a = run(SECKIT)["axes"]["x"]
        self.assertFalse(spots(a), a["text"])
        self.assertEqual(a["verdict"], "even")


class MercuryDifference(unittest.TestCase):
    def check_x(self, name):
        a = run(name)["axes"]["x"]
        self.assertEqual(a["verdict"], "even", a["text"])
        self.assertFalse(spots(a))
        d = a["differential"]
        self.assertTrue(d["repeatable"], d)
        self.assertEqual(d["motors"], ["stepper_x", "stepper_y"])
        near = lambda lo, hi: [r for r in d["regions"] if r["from"] <= hi and r["to"] >= lo]
        r = near(178., 192.)
        self.assertTrue(r, d["regions"])
        self.assertEqual((r[0]["harder_fwd"], r[0]["harder_back"]), ("stepper_x", "stepper_y"))
        r = near(330., 350.)
        self.assertTrue(r, d["regions"])
        self.assertEqual(r[0]["harder_fwd"], "stepper_y")
        self.assertIn("share the load unevenly", d["text"])
        self.assertIn(d["text"], a["text"])
        # (lead: one or two sentences on a healthy axis; the list stays in the data)
        self.assertLessEqual(d["text"].count(". "), 1, d["text"])
        self.assertNotIn("not a fault", d["text"])
        return d

    def test_mercury_x_shows_the_motor_difference_pattern(self):
        d25 = self.check_x(MERC25)
        d50 = self.check_x(MERC50)
        # larger with the larger current cut
        self.assertGreater(max(r["size"] for r in d50["regions"]),
                           max(r["size"] for r in d25["regions"]))

    def test_mercury_y_shows_nothing(self):
        for name in (MERC25, MERC50):
            a = run(name)["axes"]["y"]
            self.assertEqual(a["verdict"], "even", a["text"])
            self.assertFalse(spots(a))
            self.assertEqual(a["differential"]["status"], "ok")
            self.assertEqual(a["differential"]["regions"], [])

    def test_the_limit_is_low_on_these_quiet_readings(self):
        for name in (MERC25, MERC50, SECKIT):
            for ax, a in run(name)["axes"].items():
                self.assertLessEqual(a["threshold"], 4.0, (name, ax))
                self.assertEqual(a["pass_counts"], {"requested": 3, "completed": 3,
                                                    "usable": 3})


class Mercury200(unittest.TestCase):
    def test_the_fault_run_still_analyses(self):
        res = run(MERC200)
        a = res["axes"]["x"]
        self.assertEqual((a["status"], a["headline"]), ("no_data", "no map"))
        t = " ".join(a["text"])
        self.assertNotIn("the driver gave no reading", t)
        self.assertIn("no measured stroke was made before the test stopped", t)
        self.assertEqual(a["fault"]["kind"], "unchecked")
        self.assertEqual(a["warmup_strokes"], [])          # (0.44.1 kept none)
        self.assertEqual(drag.summary_lines(res), ["Rail drag X: no map"])
        # (R2-9: the advice 0.44.1 stored is not repeated)
        self.assertNotIn("driver_SGT", t)
        self.assertIn("at a lower speed or with a smaller current reduction", t)


class OldResultsStillRead(unittest.TestCase):
    def test_every_key_0441_wrote_is_still_there(self):
        for name in (MERC25, MERC50, MERC200, SECKIT):
            old, new = stored(name), run(name)
            self.assertLessEqual(set(old), set(new), name)
            for ax in old["axes"]:
                missing = set(old["axes"][ax]) - set(new["axes"][ax])
                self.assertEqual(missing, set(), (name, ax))
                for m in old["axes"][ax]["motors"]:
                    self.assertLessEqual(set(old["axes"][ax]["motors"][m]),
                                         set(new["axes"][ax]["motors"][m]), (name, ax, m))


if __name__ == "__main__":
    unittest.main()
