"""Verification: the headline's 95 % interval, a harmonic made worse, and
which MotionCal version built a table (0.41.0).

tests/data/phase_verify_20261219.json: the passes of verification
20261219-234018 stepper_x as its phase.json stores them (motor harmonics and
the 1st harmonic per direction, with their noise), rounded to 5 digits. The
table it checked was built by MotionCal 0.21.2, whose rule for the 1st
harmonic was later found wrong (see calibrate.CONSTANT_HARMONICS).
"""
import json
import math
import os
import tempfile
import unittest

from motioncal.phase import calibrate as cal
from motioncal.phase import runner, tables
from motioncal.phase import verify as ver

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "data", "phase_verify_20261219.json")) as f:
    REAL = json.load(f)


def real_rows():
    rows = []
    for r in REAL["rows"]:
        dirs = {}
        for k, d in enumerate(("pos", "neg")):
            harm, hn, h1, n1 = r[3 + 4 * k:7 + 4 * k]
            dirs[d] = {"harm_um": harm, "harm_noise_um": hn,
                       "per_h": {"1": h1}, "noise_um": {"1": n1}}
        rows.append({"speed": r[0], "repeat": r[1],
                     "arm": "on" if r[2] else "off", "dirs": dirs})
    return rows


def rows_from(levels):
    """levels: {repeat: (off, on)} the same at every speed."""
    rows = []
    for v in (10., 20., 40., 80.):
        for k, (off, on) in levels.items():
            for arm, x in (("off", off), ("on", on)):
                rows.append({"speed": v, "repeat": k, "arm": arm,
                             "dirs": {"pos": {"m": x, "n": 0.01},
                                      "neg": {"m": x, "n": 0.01}}})
    return rows


class HeadlineInterval(unittest.TestCase):
    def test_the_headline_itself_is_untouched(self):
        s = ver.summarize(real_rows(), "harm_um", "harm_noise_um")
        self.assertAlmostEqual(s["total"], REAL["stored_total"], places=4)
        self.assertEqual(round(100 * s["total"]), -77)

    def test_the_real_run(self):
        s = ver.summarize(real_rows(), "harm_um", "harm_noise_um")
        lo, hi = s["total_ci"]
        self.assertEqual((round(100 * lo), round(100 * hi)), (-79, -74))
        self.assertEqual(s["total_repeats"], 3)
        self.assertLess(lo, s["total"])
        self.assertLess(s["total"], hi)

    def test_by_hand(self):
        # the same ratio at every speed: 0.20, 0.25, 0.3125 in three repeats
        s = ver.summarize(rows_from({0: (2., .4), 1: (2., .5), 2: (2., .625)}), "m")
        per = [0.2, 0.25, 0.3125]
        self.assertAlmostEqual(s["total"], sum(per) / 3 - 1., places=9)
        lr = [math.log(x) for x in per]
        mean = sum(lr) / 3
        se = math.sqrt(sum((x - mean) ** 2 for x in lr) / 2) / math.sqrt(3)
        self.assertAlmostEqual(s["total_se"], se, places=9)
        m = math.log(1 + s["total"])
        self.assertAlmostEqual(s["total_ci"][0], math.exp(m - 4.303 * se) - 1, places=9)
        self.assertAlmostEqual(s["total_ci"][1], math.exp(m + 4.303 * se) - 1, places=9)
        self.assertAlmostEqual(s["off_mean"], 2.0, places=9)
        self.assertAlmostEqual(s["on_mean"], (0.4 + 0.5 + 0.625) / 3, places=9)

    def test_more_repeats_narrow_it(self):
        three = ver.summarize(rows_from({k: (2., .4 + .05 * (k % 3))
                                         for k in range(3)}), "m")
        nine = ver.summarize(rows_from({k: (2., .4 + .05 * (k % 3))
                                        for k in range(9)}), "m")
        w = lambda s: s["total_ci"][1] - s["total_ci"][0]
        self.assertLess(w(nine), 0.4 * w(three))

    def test_no_interval_when_it_cannot_be_worked_out(self):
        # one repeat; and a run stopped after one speed
        one = ver.summarize(rows_from({0: (2., .4)}), "m")
        self.assertNotIn("total_ci", one)
        self.assertIsNotNone(one["total"])
        rows = [r for r in rows_from({0: (2., .4), 1: (2., .5)})
                if r["speed"] == 10.]
        s = ver.summarize(rows, "m")
        self.assertIsNone(s["total"])
        self.assertNotIn("total_ci", s)
        self.assertEqual(ver.total_interval(None, [0.1, 0.2]), (None, None))
        self.assertEqual(ver.total_interval(-0.5, [-0.5]), (None, None))

    def test_a_repeat_missing_a_speed_still_counts(self):
        rows = rows_from({0: (2., .4), 1: (2., .5), 2: (2., .6)})
        rows = [r for r in rows if not (r["repeat"] == 2 and r["speed"] == 80.
                                        and r["arm"] == "on")]
        s = ver.summarize(rows, "m")
        self.assertEqual(s["total_repeats"], 3)

    def test_old_fields_are_all_still_there(self):
        s = ver.summarize(real_rows(), "harm_um", "harm_noise_um")
        for k in ("speeds", "total", "worst"):
            self.assertIn(k, s)
        for k in ("speed", "off", "on", "change", "ci", "repeats", "noise",
                  "floor"):
            self.assertIn(k, s["speeds"][0])


class MadeWorse(unittest.TestCase):
    def per_dir(self):
        rows = real_rows()
        return {"1": {d: ver.summarize(ver.harmonic_rows(rows, 1, d), "x", "n")
                      for d in ("pos", "neg")}}

    def test_the_real_case(self):
        f = ver.harmonic_findings(self.per_dir())
        self.assertEqual([(x["h"], x["dir"], x["kind"]) for x in f],
                         [(1, "pos", "worse")])
        self.assertEqual(round(100 * f[0]["change"]), 48)
        self.assertEqual([round(100 * x) for x in f[0]["ci"]], [-3, 125])
        # the sentence gives the range that belongs to the rule (twice the
        # scatter between the repeats), whose lower end is above zero, not
        # the 95 % interval, which reaches below zero with three repeats and
        # read as a contradiction (0.41.0 review)
        self.assertEqual([round(100 * x) for x in f[0]["range"]], [21, 80])
        self.assertEqual(f[0]["text"], "1st harmonic, forward: larger with the "
                         "correction on than off, +48 % (between +21 % and "
                         "+80 % after allowing for twice the scatter between "
                         "the repeats)")
        self.assertNotIn("-3 %", f[0]["text"])
        # both directions together it is +15 %, inside its scatter: the
        # direction has to be looked at on its own
        both = ver.summarize(ver.harmonic_rows(real_rows(), 1), "x", "n")
        self.assertAlmostEqual(both["total"], REAL["stored_h1_total"], places=3)
        self.assertEqual(round(100 * both["total"]), 15)
        self.assertLess(math.log(1 + both["total"]), ver.WORSE_SE * both["total_se"])

    def test_harmonic_rows(self):
        rows = real_rows()
        one = ver.harmonic_rows(rows, 1, "neg")
        self.assertEqual(set(one[0]["dirs"]), {"neg"})
        self.assertEqual(one[0]["dirs"]["neg"]["x"],
                         rows[0]["dirs"]["neg"]["per_h"]["1"])
        self.assertEqual(set(ver.harmonic_rows(rows, 1)[0]["dirs"]),
                         {"pos", "neg"})

    def summary(self, levels, noise=0.01):
        rows = rows_from(levels)
        for r in rows:
            for d in r["dirs"].values():
                d["n"] = noise
        return ver.summarize(rows, "m", "n")

    def test_worse_needs_to_clear_the_scatter(self):
        clear = self.summary({0: (1., 1.5), 1: (1., 1.45), 2: (1., 1.55)})
        noisy = self.summary({0: (1., 2.4), 1: (1., 0.8), 2: (1., 1.3)})
        better = self.summary({0: (1., .2), 1: (1., .25), 2: (1., .22)})
        f = ver.harmonic_findings({"2": {"pos": clear, "neg": better}})
        self.assertEqual([(x["dir"], x["kind"]) for x in f], [("pos", "worse")])
        f = ver.harmonic_findings({"2": {"pos": noisy, "neg": better}})
        self.assertEqual([(x["dir"], x["kind"]) for x in f], [("pos", "no gain")])
        self.assertIn("not reduced", f[0]["text"])
        self.assertIn("no clear effect either way", f[0]["text"])
        self.assertEqual(ver.harmonic_findings({"2": {"pos": better,
                                                      "neg": better}}), [])

    def test_both_directions_are_named_together(self):
        a = self.summary({0: (1., 1.5), 1: (1., 1.45), 2: (1., 1.55)})
        b = self.summary({0: (1., 1.3), 1: (1., 1.35), 2: (1., 1.25)})
        both = self.summary({0: (1., 1.4), 1: (1., 1.4), 2: (1., 1.41)})
        f = ver.harmonic_findings({"4": {"pos": a, "neg": b}}, both={"4": both})
        self.assertEqual(len(f), 1)
        self.assertEqual((f[0]["dir"], f[0]["kind"]), ("both", "worse"))
        self.assertAlmostEqual(f[0]["change"], both["total"])
        self.assertTrue(f[0]["text"].startswith("4th harmonic, both directions"))
        # without the figures for both: the mean of the two
        f = ver.harmonic_findings({"4": {"pos": a, "neg": b}})
        self.assertAlmostEqual(f[0]["change"], (a["total"] + b["total"]) / 2)

    def test_at_the_noise_floor_nothing_is_said(self):
        s = self.summary({0: (.01, .012), 1: (.01, .013), 2: (.01, .012)},
                         noise=0.01)
        self.assertTrue(all(x["floor"] for x in s["speeds"]))
        self.assertEqual(ver.harmonic_findings({"1": {"pos": s, "neg": s}}), [])

    def test_a_harmonic_the_table_does_not_correct_is_left_out(self):
        worse = self.summary({0: (1., 1.5), 1: (1., 1.45), 2: (1., 1.55)})
        f = ver.harmonic_findings({"2": {"pos": worse, "neg": worse}},
                                  corrected=lambda h, d: d == "neg")
        self.assertEqual([x["dir"] for x in f], ["neg"])

    def test_results_without_the_statistics_do_not_break_it(self):
        old = {"speeds": [], "total": None, "worst": None}
        self.assertEqual(ver.harmonic_findings({"1": {"pos": old, "neg": old}}), [])
        self.assertEqual(ver.harmonic_findings({"1": {}}), [])
        one = self.summary({0: (1., 1.5)})          # one repeat: no scatter
        f = ver.harmonic_findings({"1": {"pos": one, "neg": one}})
        self.assertEqual([x["kind"] for x in f], ["no gain"])
        self.assertNotIn("likely", f[0]["text"])

    def test_advice(self):
        worse = [{"kind": "worse"}]
        self.assertEqual(ver.findings_advice([], "0.21.2", "0.41.0"), "")
        self.assertEqual(ver.findings_advice([{"kind": "no gain"}], "0.21.2",
                                             "0.41.0"), "")
        a = ver.findings_advice(worse, "0.21.2", "0.41.0")
        self.assertIn("built by MotionCal 0.21.2", a)
        self.assertIn("ACTION=REBUILD", a)
        self.assertIn("Run the verification again first", a)
        for built in ("0.41.0", "0.42.1", None, "", "dev"):
            a = ver.findings_advice(worse, built, "0.41.0")
            self.assertNotIn("REBUILD", a, built)
            self.assertIn("calibrate again", a)

    def test_older(self):
        self.assertTrue(ver._older("0.21.2", "0.41.0"))
        self.assertTrue(ver._older("0.9.0", "0.10.0"))
        self.assertFalse(ver._older("0.41.0", "0.41.0"))
        self.assertFalse(ver._older("1.0.0", "0.41.0"))
        self.assertFalse(ver._older("x", "0.41.0"))


class WhoBuiltTheTable(unittest.TestCase):
    def profile(self, source, meta=None):
        return tables.MotorProfile("stepper_x", [1], 0.8,
                                   {"pos": {1: [[10., .01, 0.]]}, "neg": {}},
                                   source=source, meta=meta)

    def test_a_new_table_says_so_itself(self):
        p = self.profile("MotionCal calibration 20270101-120000",
                         {"built_by": "0.41.0"})
        self.assertEqual(runner.built_by(p, "/nonexistent"), "0.41.0")

    def test_an_old_table_takes_it_from_its_calibration_run(self):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "20261219-232642"))
            with open(os.path.join(root, "20261219-232642", "meta.json"), "w") as f:
                json.dump({"version": "0.21.2"}, f)
            for src in ("MotionCal calibration 20261219-232642",
                        "MotionLab calibration 20261219-232642"):
                self.assertEqual(runner.built_by(self.profile(src), root),
                                 "0.21.2", src)
            # rebuilt later by an unrecorded version: not known
            p = self.profile("MotionCal calibration 20261219-232642",
                             {"rebuilt": True})
            self.assertIsNone(runner.built_by(p, root))
            # the run is gone, the record unreadable, or no calibration
            self.assertIsNone(runner.built_by(self.profile(
                "MotionCal calibration 20261218-000000"), root))
            with open(os.path.join(root, "20261219-232642", "meta.json"), "w") as f:
                f.write("{")
            self.assertIsNone(runner.built_by(self.profile(
                "MotionCal calibration 20261219-232642"), root))
            self.assertIsNone(runner.built_by(self.profile("manual constant"), root))
            self.assertIsNone(runner.built_by(self.profile(None), root))

    def test_a_rebuilt_table_records_this_version(self):
        from motioncal import __version__
        points = {d: [{"speed": 20., "dir": d, "passes": 6, "harmonics": {"1": {
            "status": "accepted", "c": [0.01, 0.], "freq": 25.,
            "response": [1000., 0.], "before_um": 1., "after_um": .1}}}]
            for d in ("pos", "neg")}
        old = self.profile("MotionCal calibration 20261219-232642", {"chip": "a"})
        new = cal.rebuild(old, {"period_mm": 0.8, "harmonics": [1],
                                "points": points})
        self.assertEqual(new.meta["built_by"], __version__)
        self.assertTrue(new.meta["rebuilt"])
        self.assertEqual(runner.built_by(new, "/nonexistent"), __version__)
        # an older MotionCal reads the table: unknown meta keys are carried
        again = tables.MotorProfile.from_dict(json.loads(json.dumps(new.to_dict())))
        self.assertEqual(again.meta["built_by"], __version__)
        again.validate()


if __name__ == "__main__":
    unittest.main()
