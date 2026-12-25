"""0.44.0: a belt result stored by an earlier version gets the new rating
from its stored curves when it is served, reported or trended, in memory
only (the file is not rewritten). With real result files of earlier versions
where they are at hand."""
import copy
import glob
import hashlib
import json
import os
import shutil
import tempfile
import unittest

import numpy as np

from motioncal import report, rundata, runs, trends
from motioncal.analysis import belts

from test_0440_C_belt_rating import F, curve, two

OLD_RUNS = "/tmp/mock4/config/MotionCal/runs"


def stored(base=60., d=0., strip=("rating",), reps=2):
    ma, mb = two(base, d)
    r = belts.combine([(F, curve(ma, seed=10 + k)) for k in range(reps)],
                      [(F, curve(mb, seed=20 + k)) for k in range(reps)],
                      fmin=5., fmax=135.)
    r = json.loads(json.dumps(runs.clean(r), default=runs._json_default))
    for k in strip:
        r.pop(k, None)
    return r


class FromStoredCurves(unittest.TestCase):
    def test_same_rating_as_the_analysis_gave(self):
        for d in (0., 2., 3.5, 6.):
            full = stored(d=d, strip=())
            old = copy.deepcopy(full)
            old.pop("rating")
            rt = belts.stored_rating(old)
            self.assertTrue(rt["from_stored"])
            self.assertAlmostEqual(rt["score"], full["rating"]["score"], delta=2)
            self.assertEqual(rt["verdict"], belts.rating_verdict(
                rt["score"], "frequency_gap"), d)
            # version 2: the plain sentence, nothing about where it is from
            self.assertNotIn("stored", rt["text"])
            self.assertNotIn("rating", old)          # nothing changed in place

    def test_what_is_missing_is_said(self):
        old = stored(d=3.)
        for p in old["pairs"]:
            p.pop("a_fine_hz"), p.pop("b_fine_hz")
        old.pop("stability")
        rt = belts.stored_rating(old)
        self.assertNotIn("not stored", rt["text"])       # version 2, rule 12
        self.assertIn("finer peak reading", " ".join(rt["stored_lacks"]))
        self.assertIn("run-to-run agreement", " ".join(rt["stored_lacks"]))
        t = {x["name"]: x for x in rt["terms"]}
        self.assertAlmostEqual(t["frequency_gap"]["value"], 3., delta=0.4)

    def test_curves_made_the_older_way_get_a_note_not_a_rating(self):
        old = stored(d=3.)
        old.pop("scoring")                     # a result from before 0.22.0
        self.assertIsNone(belts.stored_rating(old))
        res = {"run_id": "20261218-072517", "belts": {"adxl345": old}}
        belts.add_stored_ratings(res)
        self.assertNotIn("rating", old)
        self.assertEqual(old["rating_note"], "This run's stored curves were "
                         "made the older way; MOTIONCAL_ANALYZE "
                         "RUN=20261218-072517 gives the new rating.")
        self.assertEqual([p for p in trends._points(res, []) or []], [])
        pts = []
        trends._points(res, pts)
        self.assertNotIn("belt_rating", [p["series"] for p in pts])

    def test_unrated_and_missing(self):
        old = stored()
        old.update(verdict="Runs disagree", health=None)
        self.assertEqual(belts.stored_rating(old)["verdict"], "Runs disagree")
        for bad in ({}, {"freqs": [1, 2], "psd_a": [1, 2], "psd_b": [1, 2]},
                    {"verdict": "Good", "health": 60}, None, [],
                    {"freqs": "x", "psd_a": None, "psd_b": 3}):
            self.assertIsNone(belts.stored_rating(bad))
        flat = stored()
        flat["psd_b"] = [0.] * len(flat["psd_b"])
        self.assertEqual(belts.stored_rating(flat)["verdict"], belts.NO_SIGNAL)

    def test_a_result_with_a_rating_keeps_it(self):
        full = stored(strip=())
        self.assertIs(belts.stored_rating(full), full["rating"])


class WhereItIsShown(unittest.TestCase):
    def setUp(self):
        self.data = tempfile.mkdtemp(prefix="mc0440c-bs-")
        self.rid = "20261220-010101"
        d = os.path.join(self.data, "runs", self.rid)
        os.makedirs(d)
        self.res = {"run_id": self.rid, "belts": {"adxl345": stored(d=3.5)},
                    "summary": []}
        with open(os.path.join(d, "meta.json"), "w") as f:
            json.dump({"run_id": self.rid, "created": 1000., "tests": ["belts"]}, f)
        self.path = os.path.join(d, "results.json")
        with open(self.path, "w") as f:
            json.dump(self.res, f)
        self.sum = hashlib.md5(open(self.path, "rb").read()).hexdigest()

    def tearDown(self):
        shutil.rmtree(self.data, ignore_errors=True)

    def test_run_store_report_summary_trends(self):
        store = rundata.RunStore(self.data)
        out = store.read(self.rid)
        rt = out["results"]["belts"]["adxl345"]["rating"]
        self.assertTrue(rt["from_stored"])
        self.assertIsNotNone(rt["score"])
        json.dumps(out)
        html = report.render({"run_id": self.rid}, copy.deepcopy(self.res))
        self.assertIn("rating %.0f of 100" % rt["score"], html)
        self.assertNotIn("ld compatibility score", html)
        self.assertNotIn("How the score comes about", html)
        lines = runs.summary_lines({}, copy.deepcopy(self.res))
        self.assertTrue([x for x in lines if "rating %.0f of 100" % rt["score"] in x])
        s = {x["series"]: x for x in trends.TrendCache().get(store)["series"]}
        self.assertAlmostEqual(s["belt_rating"]["points"][0]["value"], rt["score"])
        self.assertEqual(hashlib.md5(open(self.path, "rb").read()).hexdigest(),
                         self.sum)


@unittest.skipUnless(os.path.isdir(OLD_RUNS), "no result files of earlier versions here")
class RealOldFiles(unittest.TestCase):
    def test_every_old_belt_result_is_rated_and_no_file_changes(self):
        data = tempfile.mkdtemp(prefix="mc0440c-old-")
        try:
            n = 0
            for d in sorted(glob.glob(os.path.join(OLD_RUNS, "*"))):
                rp = os.path.join(d, "results.json")
                if not os.path.exists(rp):
                    continue
                with open(rp) as f:
                    if not (json.load(f) or {}).get("belts"):
                        continue
                dst = os.path.join(data, "runs", os.path.basename(d))
                os.makedirs(dst)
                for name in ("meta.json", "results.json"):
                    shutil.copyfile(os.path.join(d, name), os.path.join(dst, name))
                n += 1
            self.assertGreater(n, 0)
            store = rundata.RunStore(data)
            old_way = 0
            for e in store.list()["runs"]:
                p = os.path.join(store.root, e["id"], "results.json")
                before = hashlib.md5(open(p, "rb").read()).hexdigest()
                out = store.read(e["id"])
                for chip, b in out["results"]["belts"].items():
                    if not b.get("scoring"):       # curves made the older way
                        self.assertNotIn("rating", b)
                        self.assertIn(e["id"], b["rating_note"])
                        old_way += 1
                        continue
                    rt = b["rating"]
                    self.assertTrue(rt["from_stored"], (e["id"], chip))
                    self.assertIn(rt["verdict"], (
                        "Excellent", "Good", "Acceptable", "Check tension",
                        "Check the belts", "Runs disagree", "No usable signal"))
                    self.assertEqual(len(rt["terms"]), 6 if rt["score"] is not None
                                     else len(rt["terms"]))
                with open(os.path.join(store.root, e["id"], "meta.json")) as f:
                    meta = json.load(f)
                with open(p) as f:
                    html = report.render(meta, json.load(f))
                self.assertEqual(hashlib.md5(open(p, "rb").read()).hexdigest(), before)
            s = [x for x in trends.TrendCache().get(store)["series"]
                 if x["series"] == "belt_rating"]
            self.assertEqual(sum(len(x["points"]) for x in s), n - old_way)
            self.assertGreater(n - old_way, 0)
        finally:
            shutil.rmtree(data, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
